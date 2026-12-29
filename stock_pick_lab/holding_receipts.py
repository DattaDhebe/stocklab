"""Reconcile independent paper purchase records with a frozen current-unit inventory."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from .evidence import _clock, _label, _require
from .quotes import _listing

_FILL = {"lot_id", "ticker", "issuer", "quantity", "opened_at", "received_at"}
_SOURCES = {"proposal", "decision", "evaluation", "step", "archive"}
_CASH_FIELDS = {"cash_before", "entry_debit", "equity_check"}


def _time(value, *, opening=False):
    _require(type(value) is str and len(value) <= 64 and not value.endswith("-00:00"),
             "Expected a known offset for the purchase history")
    if opening:
        # Legacy opening dates can use ISO week or compact calendar notation.
        # Validate the whole time before conversion, including subsecond precision.
        day, _, rest = value.partition("T")
        value = date.fromisoformat(day).isoformat() + "T" + rest
    return _clock(value)


def _session(evidence, instant):
    source = evidence._source
    day = instant.astimezone(source.zone).date()
    session = source.calendar.get(day)
    _require(session and session.opening <= instant <= session.close and session.valid_at(instant),
             "Unverified purchase session")
    return day


def _identity(row, evidence, first, *, holding=False):
    ticker, issuer = _listing(row, evidence.exchange)
    key = _label(row["lot_id"])
    quantity = row["quantity"]
    _require(type(quantity) is int and 1 <= quantity <= 10**12, "Invalid restored quantity")
    carried = holding and "carried_from" in row
    _require(not carried or "opened_at" not in row, "Conflicting holding openings")
    when = _time(row["carried_from"] if carried else row["opened_at"], opening=True)
    day = _session(evidence, when)
    _require(when <= first and (not holding or carried == (day < evidence.as_of)),
             "Invalid opening for the reviewed holdings")
    return key, (ticker, issuer, when, quantity)


def _amount(value, *, positive=False):
    _require(type(value) in (int, Decimal) and 0 <= value <= 10**30 and (not positive or value > 0),
             "Expected an amount in settlement currency")
    return Decimal(value)


def _original_cash(check, quantity, active, scale):
    """Require the saved exposure and both original equity checks to agree."""
    _require(type(check) is dict and check.keys() == {
        "approved", "quantity", "loss_equity", "sizing_equity", "marked", "prices"}
        and check["approved"] is True and type(check["quantity"]) is int and check["quantity"] == quantity,
        "Invalid purchase approval")
    prices = check["prices"]
    _require(type(prices) is dict and prices.keys() == active.keys(), "Incomplete original marks")
    marked = sum((_amount(prices[key], positive=True) * count * scale for key, count in active.items()), Decimal(0))
    equity = _amount(check["loss_equity"])
    _require(marked == _amount(check["marked"]) and marked <= equity == _amount(check["sizing_equity"]),
             "Inconsistent original equity evidence")
    return equity - marked


def _dividends(journal, first, credits):
    rows = journal.get("dividends", [])
    _require(type(rows) is list and len(rows) + len(journal["fills"]) + len(journal["sales"]) <= 10000,
             "Invalid income history")
    seen = set()
    for row in rows:
        _require(type(row) is dict and row.keys() == {"id", "amount", "received_at", "settled_at"}
                 and _label(row["id"]) not in seen, "Invalid or repeated dividend")
        seen.add(row["id"])
        amount = _amount(row["amount"], positive=True)
        received = _time(row["received_at"])
        _require(received <= first, "Dividend receipt unavailable")
        if row["settled_at"] is not None:
            paid = _time(row["settled_at"])
            _require(paid <= received, "Dividend not yet settled")
            credits[paid] += amount


def _purchase_amounts(fills, quantity, position, scale, active):
    """Combine independent copies without charging a purchase twice."""
    balances, debits = set(), set()
    if position and position["entry"] is not None and position["entry_cost"] is not None:
        debits.add(position["entry"] * scale * quantity + position["entry_cost"])
    for fill in fills:
        if fill.get("cash_before") is not None:
            balances.add(_amount(fill["cash_before"]))
        if "entry_debit" in fill:
            debits.add(_amount(fill["entry_debit"], positive=True))
        if "equity_check" in fill:
            _require(fill["source"] == "evaluation", "Expected the original purchase evaluation")
            if active is not None:
                balances.add(_original_cash(fill["equity_check"], quantity, active, scale))
    return balances, debits


def _cash_issue(data, purchases, first, scale):
    """Bound spendable cash after each purchase using only surviving dated receipts."""
    journal = data["purchase_history"]
    _require(type(journal.get("cash_disputed", False)) is bool, "Invalid retained cash dispute")
    if journal.get("cash_disputed"):
        return "cash_dispute_retained"
    if ("dividends" not in journal and not any(_CASH_FIELDS & row.keys() for row in journal["fills"])
            and not any("gross_proceeds" in row for row in journal["sales"])):
        return None  # Legacy quantity-only receipts.

    credits = defaultdict(Decimal)
    _dividends(journal, first, credits)
    by_lot, openings, closings = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in journal["fills"]:
        by_lot[row["lot_id"]].append(row)
    for key, (_, _, when, _) in purchases.items():
        openings[when].append(key)
    for row in journal["sales"]:
        closings[_time(row["sold_at"])].append(row)
    held = {item["lot_id"]: item for item in data["positions"]}
    active = {}
    ceiling = None
    for at in sorted(openings.keys() | closings.keys() | credits.keys()):
        # At a tied instant the other holdings cannot be reconstructed uniquely.
        can_infer = (not data["unpaid_income"] and not journal.get("dividends")
                     and not closings[at] and len(openings[at]) == 1)
        credit = credits[at]
        for sale in closings[at]:
            if "gross_proceeds" in sale:
                credit += _amount(sale["gross_proceeds"])
            elif ceiling is not None or openings[at]:
                return "cash_evidence_missing"
            del active[sale["lot_id"]]
        if ceiling is not None:
            ceiling += credit
        # Orders sharing an opening have no reliable internal sequence. Apply
        # all known debits to an earlier bound, only the matching debit to each
        # same-time balance. A simultaneous credit could follow any one order.
        bounds, spent = [], Decimal(0)
        for key in openings[at]:
            quantity = purchases[key][3]
            fills = by_lot[key]
            balances, debits = _purchase_amounts(fills, quantity, held.get(key), scale, active if can_infer else None)
            expected = any("cash_before" in f or "equity_check" in f for f in fills)
            if len(balances) > 1 or len(debits) > 1:
                return "cash_receipt_conflict"
            if (expected and not balances) or ((expected or ceiling is not None) and not debits):
                return "cash_evidence_missing"
            debit = debits.pop() if debits else Decimal(0)
            spent += debit
            if balances:
                before = balances.pop()
                if debit > before or ceiling is not None and before > ceiling:
                    return "cash_debit_shortfall"
                bounds.append(before - debit + credit)
            active[key] = quantity
        if ceiling is not None:
            bounds.append(ceiling - spent)
        if bounds:
            ceiling = min(bounds)
            if ceiling < 0:
                return "cash_debit_shortfall"
    if ceiling is None:
        return "cash_evidence_missing"
    return "cash_debit_shortfall" if data["cash"] > ceiling else None


def reconcile(data, evidence, first):
    """Require exactly one surviving position or full sale for each distinct purchase."""
    journal = data["purchase_history"]
    _require(type(journal) is dict and {"fills", "sales"} <= journal.keys()
             <= {"fills", "sales", "dividends", "cash_disputed"}
             and all(type(journal[k]) is list for k in ("fills", "sales"))
             and len(journal["fills"]) + len(journal["sales"]) <= 10000, "Invalid purchase history")
    issues = set()
    purchases, holdings, sales, opened = {}, {}, {}, {}
    copies = set()
    for kind, rows, index in (("fills", journal["fills"], purchases),
                              ("sales", journal["sales"], sales), ("positions", data["positions"], holdings)):
        for row in rows:
            try:
                key, item = _identity(row, evidence, first, holding=kind == "positions")
                ticker, _, when, _ = item
                if opened.setdefault((ticker, when), key) != key:
                    issues.add("purchase_conflict")
                if kind != "positions":
                    received = _time(row["received_at"])
                    _require(when <= received <= first, "Unavailable purchase receipt")
                if kind == "fills":
                    _require(row.keys() - _CASH_FIELDS == _FILL | {"source"} and row["source"] in _SOURCES,
                             "Invalid fill receipt")
                    copy = key, row["source"]
                    if copy in copies:
                        issues.add("purchase_duplicate")
                    copies.add(copy)
                else:
                    if kind == "sales":
                        _require(row.keys() - {"gross_proceeds"} == _FILL | {"sold_at"}, "Invalid sale receipt")
                        sale = _time(row["sold_at"])
                        _require(when < sale <= received, "Invalid sale order")
                        _session(evidence, sale)
                    if key in index:
                        issues.add("purchase_duplicate")
                if index.setdefault(key, item) != item:
                    issues.add("purchase_conflict")
            except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
                issues.add("purchase_receipt_invalid")
    if not purchases:
        issues.add("purchase_unmatched")
    for key in purchases.keys() | holdings.keys() | sales.keys():
        if key not in purchases or key not in holdings and key not in sales:
            issues.add("purchase_unmatched")
        elif key in holdings and key in sales or purchases[key] != holdings.get(key, sales.get(key)):
            issues.add("purchase_conflict")
    # The proposal history may also contain a surviving fill outside the
    # inventory journal. An approval alone does not establish a purchase.
    history = data.get("proposal", {}).get("entry_history", {})
    for name in ("steps", "decisions"):
        for event in history.get(name, ()):
            if event["kind"] == "fill" and event["accepted"]:
                item = purchases.get(event["proposal_id"])
                if item is None or item[:2] != (event["ticker"], event["issuer"]):
                    issues.add("purchase_unmatched")
                elif item[2] > _time(event["observed_at"]):
                    issues.add("purchase_conflict")
    if not issues:
        try:
            reason = _cash_issue(data, purchases, first, Decimal(str(evidence.unit_scale)))
            if reason:
                issues.add(reason)
        except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
            issues.add("cash_receipt_invalid")
    return {"status": "withheld" if issues else "consistent", "reasons": sorted(issues),
            "receipts": len(journal["fills"]), "purchases": len(purchases),
            "holdings": len(holdings), "sales": len(sales)}
