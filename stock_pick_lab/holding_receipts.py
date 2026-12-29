"""Reconcile independent paper purchase records with a frozen current-unit inventory."""

from datetime import date

from .evidence import _clock, _label, _require
from .quotes import _listing

_FILL = {"lot_id", "ticker", "issuer", "quantity", "opened_at", "received_at"}
_SOURCES = {"proposal", "decision", "evaluation"}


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


def reconcile(data, evidence, first):
    """Require exactly one surviving position or full sale for each distinct purchase."""
    journal = data["purchase_history"]
    _require(type(journal) is dict and journal.keys() == {"fills", "sales"}
             and all(type(rows) is list for rows in journal.values())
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
                    _require(row.keys() == _FILL | {"source"} and row["source"] in _SOURCES,
                             "Invalid fill receipt")
                    copy = key, row["source"]
                    if copy in copies:
                        issues.add("purchase_duplicate")
                    copies.add(copy)
                else:
                    if kind == "sales":
                        _require(row.keys() == _FILL | {"sold_at"}, "Invalid sale receipt")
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
    return {"status": "withheld" if issues else "consistent", "reasons": sorted(issues),
            "receipts": len(journal["fills"]), "purchases": len(purchases),
            "holdings": len(holdings), "sales": len(sales)}
