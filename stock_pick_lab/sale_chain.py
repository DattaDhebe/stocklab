"""Check independent holding and execution receipts for a simulated sale."""

import json
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

from .arithmetic import research_arithmetic
from .demo import _END
from .economics import _raw_quote
from .entry_history import session_volume
from .evidence import _clock, _label, _require
from .paper_sales import _amount, _demo_book, _income
from .purchase_checks import _fill_totals, purchase_issues
from .sale_labels import _plain, _reported
from .validation import _digest

_COMMON = {"id", "lot_id", "entry_id", "ticker", "issuer", "opened_at", "quantity", "received_at"}
_POSITION = _COMMON | {"entry_at", "entry_price", "entry_quantity", "entry_fee", "bar_at", "marked_at", "mark_price"}
_EXECUTION = _COMMON | {"position_id", "exit_id", "previous_event_at", "print_at", "price", "fee"}
_SHORTAGE = _COMMON | {"event_at", "session_volume"}
_EVENT = _COMMON | {"event_at", "kind", "price"}


def _holding_inventory(source, name, opened, cutoff):
    """Replay each lot's observations only through its sale receipt, if visible."""
    records = defaultdict(list)
    visible = []
    if name not in source:
        return records
    for row in source[name]:
        _require(type(row) is dict, "Invalid holding check")
        received = _clock(row.get("received_at"))
        if received > cutoff:
            continue
        recovered = _clock(row.get("recovered_at", row["received_at"]))
        if recovered > cutoff:
            continue
        _require(type(row.get("lot_id")) is str, "Expected a holding lot identifier")
        code = _label(row["lot_id"])
        sale = opened.get(code, {}).get("exit")
        if sale and max(received, recovered) > _clock(sale["received_at"]):
            continue
        records[code].append(row)
        visible.append(_digest(row))
    source[name] = sorted(visible)
    return records


def _holding_events(market, lot, first, checks, shortages, position, execution):
    """A retained hold or unfilled exit consumes a trade even after restoring an older position."""
    ticker, entry, sale = lot["ticker"], lot["entry"], lot["exit"]
    opened = _clock(entry["received_at"])
    bar_at = _clock(position["bar_at"]) if position else None
    if position and not sale:
        _require(position.keys() == _POSITION and position["entry_id"] == entry["id"]
                 and position["ticker"] == ticker and position["issuer"] == lot["issuer"]
                 and _clock(position["entry_at"]) == _clock(entry["filled_at"])
                 and _clock(position["opened_at"]) == opened
                 and bar_at <= _clock(position["marked_at"]) <= _clock(position["received_at"]),
                 "Inconsistent open holding")
    order = [(_clock(item["received_at"]), _clock(item["event_at"])) for item in shortages]
    ids, trades = set(), set()
    counts = {"hold": 0, "unfilled_exit": 0}
    for row in sorted(checks, key=_digest):
        _require(_EVENT <= row.keys() <= _EVENT | {"recovered_at"} and row["kind"] in counts
                 and row["entry_id"] == entry["id"] and row["ticker"] == ticker
                 and row["issuer"] == lot["issuer"] and _clock(row["opened_at"]) == opened
                 and _label(row["id"]) not in ids, "Invalid holding event")
        ids.add(row["id"])
        when, received = _clock(row["event_at"]), _clock(row["received_at"])
        _require(opened < when <= received <= _clock(row.get("recovered_at", row["received_at"]))
                 and when not in trades, "Invalid holding event clock")
        trades.add(when)
        order.append((received, when))
        if sale and (when >= _clock(sale["filled_at"]) or received > _clock(execution["received_at"])):
            return "holding_clock", None
        day = when.astimezone(market.evidence._source.zone).date()
        view = market._outcome_market(day)
        price = _amount(row["price"], price=True)
        scale = Decimal(str(view.evidence.unit_scale))
        quantity, _, reason = _income(view, ticker, first, day, entry["quantity"], scale)
        _require(not reason and view.evidence.issuers.get(ticker) == lot["issuer"] and _bar(view, ticker, when, price)
                 and type(row["quantity"]) is int and row["quantity"] == quantity, "Invalid retained price or shares")
        # A later sale can establish a new price. An open position cannot
        # continue to use a mark displaced by a retained observation.
        if bar_at == when and (type(position["quantity"]) is not int or position["quantity"] != quantity
                               or _amount(position["mark_price"], price=True) != price
                               or _clock(position["marked_at"]) < received):
            return "holding_mark", None
        if not sale and bar_at and (bar_at < when or _clock(position["marked_at"]) < received):
            return "holding_mark", None
        counts[row["kind"]] += 1
    # A repeated trigger must advance the exchange clock. Break ties
    # between simultaneous receipts by the original trade time.
    order.sort()
    if any(left[1] >= right[1] for left, right in pairwise(order)):
        return "holding_clock", None
    return None, counts


def _holding_volume(market, lot, first, last, checks, totals):
    """A short cumulative reading is evidence of a limit, never a price or fill."""
    ticker, entry = lot["ticker"], lot["entry"]
    opened = _clock(entry["received_at"])
    sold = _clock(lot["exit"]["filled_at"]) if last else None
    events, ids, counts = {}, set(), 0
    for row in sorted(checks, key=_digest):
        _require(_SHORTAGE <= row.keys() <= _SHORTAGE | {"recovered_at"}
                 and row["entry_id"] == entry["id"] and row["ticker"] == ticker
                 and row["issuer"] == lot["issuer"] and _clock(row["opened_at"]) == opened
                 and _label(row["id"]) not in ids, "Unmatched or duplicate holding check")
        ids.add(row["id"])
        when, received = _clock(row["event_at"]), _clock(row["received_at"])
        _require(opened <= when <= received <= _clock(row.get("recovered_at", row["received_at"]))
                 and when not in events, "Invalid holding receipt")
        day = when.astimezone(market.evidence._source.zone).date()
        _require(market.evidence.calendar_allows_fill(day), "Unconfirmed holding session")
        session = market.evidence._source.calendar[day]
        _require(session.opening <= when <= session.close, "Outside holding session")
        view = market._outcome_market(day)
        bar, issue = _raw_quote(view, ticker, day)
        scale = Decimal(str(view.evidence.unit_scale))
        quantity, _, reason = _income(view, ticker, first, day, entry["quantity"], scale)
        _require(not issue and not reason and view.evidence.issuers.get(ticker) == lot["issuer"]
                 and type(row["quantity"]) is int and row["quantity"] == quantity, "Invalid holding quantity")
        clocks, shares = totals.get((ticker, day), ([], [0]))
        # Never count the exit itself towards a check on a still-open lot.
        if sold is not None and when >= sold:
            return "holding_clock", None
        required = shares[bisect_right(clocks, when)] + quantity
        amount = session_volume(row["session_volume"])
        _require(amount is not None and amount < required and amount <= bar.volume, "Invalid holding volume")
        events[when] = required, amount
        counts += day == last
    latest = max(events)
    required, amount = events[latest]
    return None, {"checks": len(checks), "sale_session_checks": counts,
                  "last_required": required, "last_reported": amount}


def _keys(row, execution):
    for field in ("id", "entry_id", "lot_id", "position_id", "exit_id") if execution else ("id", "entry_id", "lot_id"):
        if isinstance(row.get(field), str):
            yield field, row[field]
    for field in ("opened_at", "print_at" if execution else "entry_at"):
        if isinstance(row.get("ticker"), str):
            try:
                yield field, row["ticker"], _clock(row.get(field))
            except ValueError:
                # Keep malformed visible claims in the identifier conflict checks.
                pass


def _inventory(source, name, cutoff, links):
    execution = name == "executions"
    by_lot, keys, visible = {}, Counter(), []
    unmatched = 0
    for row in source[name]:
        _require(isinstance(row, dict), "Expected a position or execution receipt")
        if _clock(row.get("received_at")) > cutoff:
            continue
        _require(isinstance(row.get("lot_id"), str), "Expected a receipt lot identifier")
        code = _label(row["lot_id"])
        keys.update(_keys(row, execution))
        by_lot[code] = row
        visible.append(_digest(row))
        expected = links.get(code)
        unmatched += (expected is None or row.get("entry_id") != expected["entry"]["id"]
                      or execution and row.get("exit_id") != expected["exit"]["id"])
    # Never choose between repeated claims, even when the amounts agree.
    ambiguous = {code for code, row in by_lot.items() if any(keys[key] > 1 for key in _keys(row, execution))}
    source[name] = sorted(visible)
    return by_lot, ambiguous, unmatched, keys


def _lot_keys(lot):
    for key in ("filled_at", "received_at"):
        yield key, lot["ticker"], _clock(lot["entry"][key])
    sale = lot["exit"]
    if sale:
        yield "sale", lot["ticker"], _clock(sale["filled_at"])
        if isinstance(sale.get("execution_id"), str):
            yield "execution", sale["execution_id"]


def _price_claims(entry, sale, scale):
    debit = Decimal(entry["price"]) * entry["quantity"] * scale + Decimal(entry["fee"])
    net = Decimal(sale["price"]) * sale["quantity"] * scale - Decimal(sale["fee"]) - debit
    numerator = net * 100
    with localcontext(prec=18):
        pct = numerator / debit
    return net, pct, debit


def _claims(entry, sale, scale):
    net, pct, debit = _price_claims(entry, sale, scale)
    try:
        if _reported(sale.get("reported_price_pnl")) != net:
            return "price_pnl_conflict"
    except ValueError:
        return "price_pnl_conflict"
    try:
        claim = _reported(sale.get("reported_price_return_pct"))
    except ValueError:
        return "price_return_conflict"
    if claim != pct and Fraction(claim) * Fraction(debit) != Fraction(net) * 100:
        return "price_return_conflict"
    return None


def _bar(market, ticker, instant, price):
    evidence = market.evidence
    day = instant.astimezone(evidence._source.zone).date()
    if not evidence.calendar_allows_fill(day):
        return None
    session = evidence._source.calendar[day]
    bar, _ = _raw_quote(market, ticker, day)
    if (not session.opening <= instant <= session.close or not bar or not bar.volume
            or not Decimal(str(bar.low)) <= price <= Decimal(str(bar.high))
            or instant == session.opening and price != Decimal(str(bar.open))
            or instant == session.close and price != Decimal(str(bar.close))):
        return None
    return bar


def _check(market, first, last, lot, position, execution):
    entry, sale, ticker = lot["entry"], lot["exit"], lot["ticker"]
    if (position.keys() != _POSITION or not _EXECUTION <= execution.keys() <= _EXECUTION | {"volume", "session_volume"}
            or any(row["entry_id"] != entry["id"] or row["issuer"] != lot["issuer"] or row["ticker"] != ticker
                   for row in (position, execution))
            or _label(position["id"]) != execution["position_id"] or _label(execution["id"]) != sale["execution_id"]
            or execution["exit_id"] != sale["id"]):
        return "chain_identity"
    bought, opened = _clock(entry["filled_at"]), _clock(entry["received_at"])
    prior, marked, held = (_clock(position[k]) for k in ("bar_at", "marked_at", "received_at"))
    sold, filled = _clock(sale["filled_at"]), _clock(execution["received_at"])
    # A quiet holding may be recorded after the sale print, but its last
    # exchange event must precede that print and its receipt must precede or
    # coincide with the execution receipt.
    if (_clock(position["entry_at"]) != bought or _clock(position["opened_at"]) != opened
            or _clock(execution["opened_at"]) != opened or _clock(execution["previous_event_at"]) != prior
            or _clock(execution["print_at"]) != sold or not bought <= prior < sold or opened > sold
            or not max(prior, opened) <= marked <= held <= filled <= _clock(sale["received_at"]) or sold > filled):
        return "chain_clock"
    opening = _amount(position["entry_price"], price=True)
    closing = _amount(execution["price"], price=True)
    mark = _amount(position["mark_price"], price=True)
    if (opening != Decimal(entry["price"]) or _amount(position["entry_fee"]) != Decimal(entry["fee"])
            or type(position["entry_quantity"]) is not int or position["entry_quantity"] != entry["quantity"]
            or prior == bought and mark != opening):
        return "position_mismatch"
    if (closing != Decimal(sale["price"]) or _amount(execution["fee"]) != Decimal(sale["fee"])
            or type(execution["quantity"]) is not int or execution["quantity"] != sale["quantity"]):
        return "execution_mismatch"
    market = market._outcome_market(last)
    previous = _bar(market, ticker, prior, mark)
    end = _bar(market, ticker, sold, closing)
    if not previous or not end or not _bar(market, ticker, bought, opening):
        return "chain_bar"
    if (sale["quantity"] > end.volume or "volume" in execution
            and (type(execution["volume"]) is not int or not sale["quantity"] <= execution["volume"] <= end.volume)):
        return "execution_volume"
    scale = Decimal(str(market.evidence.unit_scale))
    shares, _, reason = _income(market, ticker, first, previous.date, entry["quantity"], scale)
    if reason or type(position["quantity"]) is not int or position["quantity"] != shares:
        return reason or "position_quantity"
    shares, _, reason = _income(market, ticker, previous.date, last, shares, scale)
    if reason or shares != sale["quantity"]:
        return reason or "share_mismatch"
    return _claims(entry, sale, scale)


def reconcile_chain(market, source, lots, *, settled):
    """Project the local book to the cutoff and withhold every contested sale."""
    cutoff = market.evidence.cutoff
    opened = {lot["id"]: lot for _, _, lot in lots}
    closed = {lot["id"]: lot for _, last, lot in lots if last}
    fills, repeated_fills, extra_fills, claims = _inventory(source, "executions", cutoff, closed)
    # A restored position can retain the original purchase under a different
    # lot ID. Follow every visible holding named by an execution before reducing
    # duplicates. These links can dispute an open lot but cannot certify a sale.
    execution_links = claims.keys() | {
        key for row in source["positions"]
        if isinstance(row, dict) and isinstance(row.get("id"), str)
        and ("position_id", row["id"]) in claims and _clock(row.get("received_at")) <= cutoff
        for key in _keys(row, False)
    }
    holds, repeated_holds, extra_holds, _ = _inventory(source, "positions", cutoff, opened)
    counts = Counter(key for _, _, lot in lots for key in _lot_keys(lot))
    monitored = _holding_inventory(source, "holding_shortages", opened, cutoff)
    events = _holding_inventory(source, "holding_events", opened, cutoff)
    totals = _fill_totals(lots) if monitored else None
    reviews = {}

    def check_holding(first, last, lot):
        code = lot["id"]
        if code in events:
            if code in repeated_holds:
                return "ambiguous_chain"
            try:
                reason, counts = _holding_events(market, lot, first, events[code], monitored.get(code, ()),
                                                 holds.get(code), fills.get(code))
            except (ValueError, KeyError, TypeError, OverflowError):
                return "holding_unverified"
            if reason:
                return reason
            reviews.setdefault(code, {})["holding_events"] = counts
        if code not in monitored:
            return None
        try:
            reason, review = _holding_volume(market, lot, first, last, monitored[code], totals)
        except (ValueError, KeyError, TypeError, OverflowError):
            return "holding_unverified"
        if reason:
            return reason
        reviews.setdefault(code, {})["holding_volume"] = review
        if review["sale_session_checks"] and fills[code].get("session_volume") is None:
            return "sale_volume"
        return None

    def verify_sale(first, last, lot):
        # Defer adjustments until the corresponding purchase passes review.
        code = lot["id"]
        if code in repeated_holds or code in repeated_fills or any(counts[key] > 1 for key in _lot_keys(lot)):
            return "ambiguous_chain", None
        if code not in holds or code not in fills:
            return ("missing_position" if code not in holds else "missing_execution"), None
        try:
            issue = _check(market, first, last, lot, holds[code], fills[code])
            return issue or check_holding(first, last, lot), fills[code]
        except (ValueError, KeyError, TypeError, OverflowError):
            return "invalid_chain", None

    issues, details = purchase_issues(market, source, lots, verify_sale=verify_sale, settled=settled, totals=totals)
    conflicts = {}
    for first, last, lot in lots:
        code = lot["id"]
        if last:
            continue
        buy = lot["entry"]
        if code in issues:
            conflicts[code] = issues.pop(code)
        elif (("lot_id", code) in execution_links or ("entry_id", buy["id"]) in execution_links
              or ("opened_at", lot["ticker"], _clock(buy["received_at"])) in execution_links
              or ("entry_at", lot["ticker"], _clock(buy["filled_at"])) in execution_links):
            conflicts[code] = "execution_without_exit"
        elif issue := check_holding(first, last, lot):
            conflicts[code] = issue
    for code, review in reviews.items():
        details.setdefault(code, {}).update(review)
    disputes = Counter(item["purchase_conflict"] for item in details.values() if "purchase_conflict" in item)
    return issues | conflicts, details, {
        **({"purchase_conflicts": dict(disputes)} if disputes else {}),
        **({"holding_events": len(source["holding_events"]),
            "unmatched_holding_events": sum(len(v) for k, v in events.items() if k not in opened)}
           if "holding_events" in source else {}),
        **({"holding_shortages": len(source["holding_shortages"]),
            "unmatched_shortages": sum(len(v) for k, v in monitored.items() if k not in opened)}
           if "holding_shortages" in source else {}),
        "visible_positions": len(source["positions"]), "visible_executions": len(source["executions"]),
        "unmatched_positions": extra_holds, "unmatched_executions": extra_fills,
        "checked_sales": len(closed), "matched_sales": len(closed) - len(issues), "disputed_sales": len(issues),
        "conflicted_open_lots": len(conflicts), "reasons": dict(Counter(issues.values())),
    }


def _demo_checks(lots):
    checks = []
    for i, lot in enumerate(lots):
        entry = lot["entry"]
        earlier = (_clock(entry["filled_at"]) - timedelta(minutes=2)).isoformat()
        grant = {"id": f"grant-{i}", "proposal_id": f"demo-proposal-{i}", "kind": "approval",
                 "ticker": lot["ticker"], "issuer": lot["issuer"], "observed_at": earlier, "accepted": True}
        history = {"proposal_id": grant["proposal_id"], "recovered_at": entry["filled_at"],
                   "last_consumed_at": None, "steps": [grant], "decisions": [grant]}
        checks.append({"lot_id": lot["id"], "entry_id": entry["id"], "ticker": lot["ticker"],
                       "issuer": lot["issuer"], "received_at": entry["received_at"], "quantity": entry["quantity"],
                       "session_volume": None, "approval_id": grant["id"], "entry_history": history})
    # The open lot retains a decision about the apparently profitable lot.
    earlier = _clock(lots[1]["entry"]["filled_at"]) - timedelta(minutes=1)
    release = dict(checks[1]["entry_history"]["steps"][0], id="returned", kind="release",
                   observed_at=earlier.isoformat())
    checks[3]["entry_history"]["decisions"].append(release)
    return checks


@research_arithmetic()
def write_chain_demo(output: Path, venue: str, *, approvals=False) -> dict:
    """Create a fictional paper ledger with disputed evidence."""
    from .study import _outside_forecast_book

    _outside_forecast_book(output)
    data = _demo_book(venue, disputed=True)
    data.update(format=3, positions=[], executions=[])
    for i, lot in enumerate(data["lots"]):
        entry, sale = lot["entry"], lot["exit"]
        if sale is None:
            continue
        common = {"lot_id": lot["id"], "entry_id": entry["id"], "ticker": lot["ticker"], "issuer": lot["issuer"],
                  "opened_at": entry["received_at"], "quantity": entry["quantity"]}
        position = {**common, "id": f"hold-{i}", "entry_at": entry["filled_at"], "entry_price": entry["price"],
                    "entry_quantity": entry["quantity"], "entry_fee": entry["fee"], "bar_at": entry["filled_at"],
                    "mark_price": entry["price"], "marked_at": entry["received_at"], "received_at": entry["received_at"]}
        execution = {**common, "id": f"execution-{i}", "position_id": position["id"], "exit_id": sale["id"],
                     "previous_event_at": position["bar_at"], "print_at": sale["filled_at"],
                     "price": sale["price"], "fee": sale["fee"], "received_at": sale["received_at"]}
        if i != 1:
            execution["volume"] = sale["quantity"]
        data["positions"].append(position)
        data["executions"].append(execution)
        with localcontext(prec=600):
            net, pct, _ = _price_claims(entry, sale, Decimal(str(data["unit_scale"])))
        sale.update(execution_id=execution["id"], reported_price_pnl=_plain(net),
                    reported_price_return_pct=_plain(pct) if i != 4 else "0" if pct else "1")
    if approvals:
        data["purchase_checks"] = _demo_checks(data["lots"])
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
    return {"format": "sale-approvals" if approvals else "sale-chain", "market": venue,
            "synthetic": True, "as_of": str(_END), "output": str(output)}
