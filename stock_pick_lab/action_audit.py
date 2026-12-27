"""Explain a funded bonus halt using only the halted session and the last booked balance."""

from decimal import Decimal
from fractions import Fraction

from .action_scenario import action_scenario
from .economics import _bar_at, _decimal, _sensitivity_bill
from .evidence import _require
from .sale_labels import _plain
from .validation import _digest


def bonus_halt(book, view, slots):
    """Capture the first halt only. A reservation alone has no entitlement."""
    halt = book.halt
    if not halt or halt["date"] != str(view.as_of):
        return None
    ticker = halt["ticker"]
    actions = [a for a in view.evidence.actions.get(ticker, ()) if a["ex_date"] == view.as_of]
    held = [lot for lot in book.lots if lot.entered and lot.row["ticker"] == ticker]
    if not held or not any(a["kind"] == "bonus" for a in actions):
        return None
    lot = held[0]
    key = str(lot.signal), ticker, lot.row["issuer"]
    slot = slots.get(key)
    _require(slot and book.trail.get(key) == ("entry", "entry", slot["rank"])
             and lot.row["rank"] == slot["rank"], "Missing funded bonus purchase")
    record = {"signal_date": key[0], "ticker": ticker, "issuer": key[2], "rank": slot["rank"],
              "screen_rank": slot["screen_rank"], "ex_date": str(view.as_of),
              "credited": False, "execution_verified": False}

    def unavailable(reason):
        return dict(record, status="unavailable", reason=reason)

    # Account.close commits a whole session together. Another lot might
    # already have advanced without its cash movement being posted.
    if len(book.lots) != 1:
        return unavailable("other_open_orders_or_holdings")
    if len(actions) != 1 or not actions[0]["known_before_open"]:
        return unavailable("action_timing")
    if halt["reason"] != "unsupported_action":
        return unavailable(halt["reason"])
    action = actions[0]
    bars = view.series.get(ticker, {})
    previous = _bar_at(bars, ticker, book.last)
    current = _bar_at(bars, ticker, view.as_of)
    if previous is None or current is None or view.sessions[-2] != book.last:
        return unavailable("unavailable_prices")
    # The bonus halts before any unit mutation. Verify the last booked
    # value to avoid substituting a proposed quantity or a corrected bar.
    position = lot.position
    trade = position._lot
    entry = trade.result
    _require(position._signal == lot.signal and position._issuer == key[2] == view.evidence.issuers[ticker]
             and trade.ticker == ticker and trade.terms == book.terms and trade.lot == view.evidence.lots[ticker]
             and key[0] < entry["entry_day"] <= str(book.last) < str(view.as_of)
             and entry["quantity"] == lot.plan["quantity"] == trade.fixed_quantity
             and trade.buy_fee == _sensitivity_bill(book.terms, "buy", trade.buy).total
             and Fraction(position.cost) == Fraction(trade.buy) + Fraction(trade.buy_fee),
             "Changed funded bonus purchase")
    net = sum(Fraction(s["net_pnl"]) for s in book.sales)
    _require(Fraction(book.cash) + Fraction(position.cost) == Fraction(book.initial) + net,
             "Inconsistent bonus cash balance")
    mark = Fraction(_decimal(previous.close)) * trade.shares * Fraction(book.terms.scale)
    _require(Fraction(book.equity) == Fraction(book.cash) + mark + Fraction(position.distributions),
             "Inconsistent bonus holding value")
    return dict(record, entry_day=entry["entry_day"], entry_quantity=entry["quantity"],
                entry_cost=_plain(position.cost), quantity=trade.shares, lot_size=trade.lot,
                cash=_plain(book.cash), income=_plain(position.distributions),
                previous_close=previous.close, close=current.close, high=current.high,
                numerator=action["numerator"], denominator=action["denominator"],
                known_at=action["known_at"].isoformat(), previous_date=str(book.last))


def price_halt(record, terms, control):
    """Attach the finished original balance only after every account has stopped advancing."""
    if record.get("status") == "unavailable":
        return record
    values = {k: record[k] for k in ("quantity", "lot_size", "numerator", "denominator",
                                      "previous_close", "close", "high")}
    result = action_scenario(terms, **values, cash=Decimal(record["cash"]), income=Decimal(record["income"]),
                             control_cash=control)
    return dict(record, control_cash=None if control is None else _plain(control), **result)


def summarize_actions(scenarios):
    """Count distinct events independently of how often the scenario grid reuses them."""
    entries = [(i, name, row) for i, case in enumerate(scenarios)
               for name, row in case.get("action_audit", {}).items()]
    events = {(r["ticker"], r["issuer"], r["ex_date"]) for _, _, r in entries}
    decisions = [r.get("at_least_control") for _, _, r in entries]
    return {"policy": "bonus-high-v1", "digest": _digest(entries), "halts": len(entries),
            "distinct_events": len(events), "conditional": sum(r["status"] == "conditional" for _, _, r in entries),
            "compared": len(entries) - decisions.count(None), "below_control": decisions.count(False),
            "at_least_control": decisions.count(True), "execution_verified": False,
            "credited": False, "training_allowed": False}
