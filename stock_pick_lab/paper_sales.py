"""Reconcile a local book of simulated fills against a dated venue snapshot."""

import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from zoneinfo import ZoneInfo

from .arithmetic import research_arithmetic
from .data import _identity
from .demo import _END, _PROFILES, _TERMS, _generate
from .economics import _raw_quote
from .evidence import EvidenceMarket, _clock, _label, _require
from .provenance import implementation_pin
from .replay import _wilson
from .sale_labels import _plain, _reported, reconcile_price, sale_labels
from .validation import _digest, _read

_HEADER = {"format", "kind", "exchange", "source_id", "calendar_id", "currency", "unit_scale", "synthetic", "lots"}
_FILL = {"id", "filled_at", "received_at", "price", "quantity", "fee"}
_CHAIN_EXIT = {"execution_id", "reported_price_pnl", "reported_price_return_pct"}
_ZERO = Decimal(0)


def _book(market, path):
    doc = _read(Path(path))
    _require(isinstance(doc, dict) and type(doc.get("format")) is int and doc["format"] in (1, 2, 3),
             "Expected a version 1, 2 or 3 paper sales book")
    linked = doc["format"] == 2 or doc["format"] == 3 and "study_id" in doc
    header = _HEADER | {"study_id", "decisions"} if linked else _HEADER
    if doc["format"] == 3:
        header = header | {"positions", "executions"}
        if "holding_events" in doc:
            header.add("holding_events")
            _require(type(doc["holding_events"]) is list and len(doc["holding_events"]) <= 20000,
                     "Invalid holding event inventory")
        if "holding_shortages" in doc:
            header.add("holding_shortages")
            _require(type(doc["holding_shortages"]) is list and len(doc["holding_shortages"]) <= 20000,
                     "Invalid holding shortage inventory")
        if "purchase_checks" in doc:
            header.add("purchase_checks")
            _require(isinstance(doc["purchase_checks"], list) and len(doc["purchase_checks"]) <= 20000,
                     "Invalid purchase inventory")
        _require(all(isinstance(doc.get(k), list) and len(doc[k]) <= 20000 for k in ("positions", "executions")),
                 "Invalid position or execution inventory")
    _require(set(doc) == header and doc["kind"] == "paper_sales" and type(doc["synthetic"]) is bool
             and isinstance(doc["lots"], list) and len(doc["lots"]) <= 10000, "Invalid paper sales book")
    if linked:
        _require(isinstance(doc["decisions"], list) and len(doc["decisions"]) <= 20000,
                 "Invalid paper decision inventory")
    profile = market.evidence._source.profile
    _require(type(doc["unit_scale"]) in (int, float) and all(doc[k] == profile[k] for k in
             ("source_id", "calendar_id", "exchange", "currency", "unit_scale")), "Book differs from dated evidence")
    return doc


def _amount(text, *, price=False):
    value = _reported(text)
    _require(value.as_tuple().exponent >= -60 and 0 <= value <= Decimal("1e18")
             and (not price or value > 0), "Expected a bounded decimal price or fee")
    return value


def _receipt(row, source, seen, *, sale=False, chain=False):
    extra = _CHAIN_EXIT if chain else {"reported_price_pnl"} if sale else set()
    _require(isinstance(row, dict) and _FILL <= row.keys() <= _FILL | extra,
             "Unexpected paper fill fields")
    key = _label(row["id"])
    _require(key not in seen, "Duplicate fill identifier")
    seen.add(key)
    filled, receipt = _clock(row["filled_at"]), _clock(row["received_at"])
    day = filled.astimezone(source.zone).date()
    session = source.calendar.get(day)
    _require(session and session.opening <= filled <= session.close and filled <= receipt,
             "Invalid paper fill or receipt time")
    _require(type(row["quantity"]) is int and 0 < row["quantity"] <= 2**31-1, "Invalid simulated share count")
    _amount(row["price"], price=True)
    _amount(row["fee"])
    # Version 3 keeps invalid claims alongside the other disputed sales.
    if not chain and "reported_price_pnl" in row:
        _reported(row["reported_price_pnl"])
    return day


def _visible(market, entries, *, chain=False):
    evidence = market.evidence
    source = evidence._source
    lots, used = {}, set()
    for row in entries:
        if _clock(row["entry"]["received_at"]) > evidence.cutoff:
            _require(row["exit"] is None or _clock(row["exit"]["received_at"]) > evidence.cutoff,
                     "Paper fill order reversed")
            continue
        _require(row.keys() == {"id", "ticker", "issuer", "entry", "exit"}, "Unexpected paper lot fields")
        code, issuer = _label(row["id"]), _label(row["issuer"])
        _require(code not in lots, "Duplicate lot identifier")
        venue, symbol = _identity(*row["ticker"].split(":"))
        _require(venue == market.exchange and row["ticker"] == f"{venue}:{symbol}", "Wrong venue or noncanonical symbol")
        buy, sale = row["entry"], row["exit"]
        first = _receipt(buy, source, used)
        last = None
        if sale is not None and _clock(sale["received_at"]) <= evidence.cutoff:
            last = _receipt(sale, source, used, sale=True, chain=chain)
            _require(_clock(buy["filled_at"]) < _clock(sale["filled_at"])
                     and _clock(buy["received_at"]) <= _clock(sale["received_at"]), "Paper fill order reversed")
        else:
            sale = None
        lots[code] = (first, last, {"id": code, "issuer": issuer, "ticker": row["ticker"], "entry": buy, "exit": sale})
    return sorted(lots.values(), key=lambda item: (_clock((item[2]["exit"] or item[2]["entry"])["received_at"]),
                                                   item[2]["id"]))


def _income(market, ticker, first, last, shares, scale):
    """Apply share changes and cash entitlements in ex-date order after the purchase."""
    try:
        events = market.actions_between(ticker, first, last)
    except ValueError:
        return None, None, "actions_unknown"
    # The interval excludes the purchase session. A bonus on that date
    # still leaves the opening share basis unverified.
    if any(a["ex_date"] == first and a["kind"] not in ("split", "dividend")
           for a in market.evidence.actions.get(ticker, ())):
        return None, None, "unsupported_action"
    paid = _ZERO
    pending = False
    for event in events:
        if event["kind"] == "split":
            shares, odd = divmod(shares * event["numerator"], event["denominator"])
            if odd or not 0 < shares <= 2**31-1:
                return None, None, "unsupported_split"
        elif event["kind"] == "dividend":
            if not event["settled"] or not event.get("pay_date") or event["pay_date"] > market.as_of:
                pending = True
            else:
                paid += shares * Decimal(str(event["amount"])) * scale
        else:
            return None, None, "unsupported_action"
    return shares, None if pending else paid, None


def _inspect(market, first, last, lot, totals, link=None, chain_issue=None):
    ticker, issuer = lot["ticker"], lot["issuer"]
    buy, sale = lot["entry"], lot["exit"]
    row = {"id": lot["id"], "ticker": ticker, "issuer": issuer, "entry": first.isoformat(),
           "exit": last.isoformat() if last else None, "status": "unavailable", "reason": None,
           "reconciliation": None, "sale_labels": None}
    if link is not None:
        row["forecast"], row["reason"] = link
        if row["reason"]:
            return row
    if chain_issue:
        return dict(row, reason=chain_issue)
    # Preserve the closed lot if a ticker was unambiguously reassigned after sale.
    # Later corrections about its own holding period still belong to the audit.
    if last:
        market = market._outcome_market(last)
    evidence = market.evidence
    if (evidence.issuers.get(ticker) != issuer or "ambiguous_listing" in evidence.blocked.get(ticker, ())
            or first < evidence.first[ticker] or (last or first) > evidence._end[ticker]):
        return dict(row, reason="issuer_unknown")
    for day, fill in ((first, buy), (last, sale)):
        if fill is None:
            break
        if not evidence.calendar_allows_fill(day):
            return dict(row, reason="calendar_unavailable")
        bar, issue = _raw_quote(market, ticker, day)
        if issue:
            return dict(row, reason=issue)
        if not Decimal(str(bar.low)) <= Decimal(fill["price"]) <= Decimal(str(bar.high)):
            return dict(row, reason="outside_bar")
        if totals[ticker, day] > bar.volume or fill["quantity"] % evidence.lots[ticker]:
            return dict(row, reason="volume_or_lot")
    if first not in evidence._inventory or (ticker, first) in evidence._unresolved_actions:
        return dict(row, reason="actions_unknown")
    scale = Decimal(str(evidence.unit_scale))
    # An unseen exit cannot certify the purchase share basis. Validate
    # only the entry session in that case, without inferring any sale.
    shares, income, reason = _income(market, ticker, first, last or first, buy["quantity"], scale)
    if reason:
        return dict(row, reason=reason)
    if sale is None:
        return dict(row, status="open", reason="no_visible_exit")
    if shares != sale["quantity"]:
        return dict(row, reason="share_mismatch")
    opening, closing = Decimal(buy["price"]), Decimal(sale["price"])
    debit, credit = opening * buy["quantity"] * scale, closing * shares * scale
    buy_fee, sell_fee = Decimal(buy["fee"]), Decimal(sale["fee"])
    if sell_fee > credit:
        return dict(row, reason="charges_exceed_proceeds")
    labels = sale_labels(buy_gross=debit, sell_gross=credit, buy_cost=buy_fee,
                         sell_cost=sell_fee, settled_income=income)
    match = "not_supplied"
    if "reported_price_pnl" in sale:
        reported = sale["reported_price_pnl"]
        if _reported(reported) == Decimal(labels["price"]["net_pnl"]):
            match = "exact"
        elif buy["quantity"] != shares:
            return dict(row, reason="price_pnl_conflict")
        else:
            try:
                match = reconcile_price(labels, reported, buy_price=opening, sell_price=closing, quantity=shares,
                                        scale=scale, buy_cost=buy_fee, sell_cost=sell_fee)
            except ValueError:
                return dict(row, reason="price_pnl_conflict")
    return dict(row, status="pending_income" if income is None else "completed",
                reason="unsettled_dividend" if income is None else None, reconciliation=match, sale_labels=labels,
                entry_quantity=buy["quantity"], exit_quantity=shares)


def _check_grade(row):
    """Unsettled income permits a price grade alone. Other open states permit neither."""
    state, reason, labels = row["status"], row["reason"], row["sale_labels"]
    if state in ("completed", "pending_income"):
        settled = state == "completed"
        _require(row["exit"] is not None and reason == (None if settled else "unsettled_dividend")
                 and isinstance(labels, dict) and isinstance(labels.get("price"), dict)
                 and (isinstance(labels.get("economic"), dict) if settled else labels.get("economic") is None),
                 "Paper sale grade disagrees with its settlement")
    else:
        _require(labels is None and (state == "unavailable" and bool(reason)
                 or state == "open" and reason == "no_visible_exit" and row["exit"] is None),
                 "Unexpected grade on an open or unavailable paper sale")


def _summary(rows, kind):
    outcomes = [r["sale_labels"][kind] for r in rows if r["sale_labels"] and r["sale_labels"][kind]]
    n = len(outcomes)
    count = Counter(item["result"] for item in outcomes)
    return {
        "completed": n, "without_result": len(rows) - n, "wins": count["win"], "losses": count["loss"],
        "breakeven": count["breakeven"], "win_rate_pct": 100 * count["win"] / n if n else None,
        "wilson_95_pct": _wilson(count["win"], n),
        "net_pnl": _plain(sum((Decimal(item["net_pnl"]) for item in outcomes), _ZERO)) if n else None,
    }


@research_arithmetic()
def review_sales(market: EvidenceMarket, path: Path, *, detail_limit: int = 20, history=None,
                 allow_unlinked=False) -> dict:
    """Price-only and distribution-inclusive outcomes, conditional on supplied paper lots."""
    _require(isinstance(market, EvidenceMarket), "Use --evidence for paper sales")
    _require(type(detail_limit) is int and 0 <= detail_limit <= 100, "Choose 0 to 100 sale details")
    market = market.reproject()
    _require(market.evidence.cutoff <= datetime.now(UTC), "Cannot review a future cutoff")
    source = _book(market, path)
    _require(history is None or "study_id" in source or allow_unlinked is True,
             "Use a version 2 or linked version 3 sales book to review original forecasts")
    links, decisions = {}, None
    try:
        lots = _visible(market, source["lots"], chain=source["format"] == 3)
        if "study_id" in source:
            from .forecast_sales import match_decisions
            links, decisions, visible = match_decisions(market, history, source, lots)
            source["decisions"] = visible
    except (TypeError, AttributeError, KeyError, OverflowError):
        raise ValueError("Invalid paper lot or receipt") from None
    totals = Counter()
    for first, last, lot in lots:
        totals[lot["ticker"], first] += lot["entry"]["quantity"]
        if last:
            totals[lot["ticker"], last] += lot["exit"]["quantity"]
    pin = implementation_pin()
    context = market.context()
    issues, purchases, chain, inspected = {}, {}, {}, {}
    with localcontext(prec=600):
        if source["format"] == 3:
            from .sale_chain import reconcile_chain

            def settled(first, last, lot):
                # A matched execution can still fail the issuer, economic or
                # forecast review. Its reading cannot constrain another lot.
                code = lot["id"]
                inspected[code] = _inspect(market, first, last, lot, totals, links.get(code))
                return inspected[code]["status"] == "completed"

            issues, purchases, chain["chain"] = reconcile_chain(market, source, lots, settled=settled)
        visible_id = _digest({**source, "lots": [lot for _, _, lot in lots]})
        rows = [inspected.get(lot["id"]) or
                _inspect(market, first, last, lot, totals, links.get(lot["id"]), issues.get(lot["id"]))
                for first, last, lot in lots]
        for row in rows:
            if row["id"] in purchases:
                row.update(purchases[row["id"]])
            _check_grade(row)
        summaries = {name: _summary(rows, name) for name in ("price", "economic")}
    return {
        "kind": "paper_sales_review", "version": source["format"], "implementation": pin, "context": context,
        "review_id": _digest([pin, context["input_id"], visible_id, decisions, rows]), "visible_book_id": visible_id,
        "decisions": decisions, **chain,
        "synthetic": market.synthetic or source["synthetic"], "visible_lots": len(rows),
        "states": dict(Counter(r["status"] for r in rows)), **summaries,
        "reasons": dict(Counter(r["reason"] for r in rows if r["reason"])),
        "reconciliation": dict(Counter(r["reconciliation"] for r in rows if r["reconciliation"])),
        "details": rows[-detail_limit:] if detail_limit else [], "details_omitted": max(0, len(rows) - detail_limit),
        "verified_accuracy": False, "verified_forward": False, "trading_authority": False, "automatic_promotion": False,
        "limitations": [
            "Conditional on the supplied simulated lots. A price rise can still lose money.",
            *(["Purchase checks compare supplied receipts only. They cannot authenticate an approval."]
              if "purchase_checks" in source else []),
            ("Forecast links check local consistency only. Paper exits can differ from the five-session policy."
             if decisions else "No original forecast or decision is required for this book."),
            "Daily ranges cannot prove fills, tariff accuracy or a complete trade history.",
            "Overlapping lots may narrow Wilson intervals. The sums do not model shared cash or drawdown.",
        ],
    }


def _demo_book(venue, *, disputed=False):
    timezone, opening, closing, currency, scale, lot, _ = _TERMS[venue]
    zone = ZoneInfo(timezone)
    start, end = (datetime.combine(_END, t, zone) for t in (opening, closing))
    lots = []
    bars = [b for b in _generate(venue) if b.date == _END and b.exchange != "INDEX"]
    # Pick three rising examples to isolate the effect of different fees.
    for i, bar in enumerate(sorted(bars, key=lambda b: b.open >= b.close)[:5 if disputed else 4]):
        price = Decimal(str(bar.open))
        amount = abs(Decimal(str(bar.close)) - price)
        change = amount * lot * Decimal(str(scale))
        fee = change / 2
        buy = {"id": f"entry-{i}", "filled_at": start.isoformat(), "received_at": start.isoformat(),
               "quantity": lot, "price": str(price), "fee": str(fee)}
        sale = {"id": f"exit-{i}", "filled_at": end.isoformat(), "received_at": (end + timedelta(minutes=1)).isoformat(),
                "quantity": lot, "price": str(bar.close), "fee": str(fee * (1, 0, 2, 1, 1)[i])}
        lots.append({"id": f"sample-{i}", "ticker": bar.key, "issuer": f"demo-{venue}-{bar.symbol}",
                     "entry": buy, "exit": sale if i != 3 else None})
    return {"format": 1, "kind": "paper_sales", "synthetic": True, "exchange": _PROFILES[venue][0],
            "source_id": f"demo-{venue}-v1", "calendar_id": "fictional-weekdays-v1",
            "currency": currency, "unit_scale": scale, "lots": lots}


@research_arithmetic()
def write_sales_demo(output: Path, venue: str) -> dict:
    """Make four fictional receipts that use the same units and bars as the evidence example."""
    from .study import _outside_forecast_book

    _outside_forecast_book(output)
    data = _demo_book(venue)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
    return {"format": "sales", "market": venue, "synthetic": True, "as_of": str(_END), "output": str(output)}
