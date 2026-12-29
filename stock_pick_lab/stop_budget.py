"""Stop scenarios on frozen holdings and one candidate, in settlement currency."""

from decimal import Decimal

from .economics import _reservation_cost
from .evidence import _clock


def money(value):
    return format(value, "f").rstrip("0").rstrip(".") if value % 1 else str(int(value))


def _holding(mark, terms, *, opened_today):
    """Use the worse of entry and mark for open risk, only the mark for further loss."""
    price = Decimal(mark["raw_price"])
    units = terms.scale * mark["quantity"]
    paid = (None if mark["entry"] is None or mark["entry_cost"] is None
            else mark["entry"] * units + mark["entry_cost"])
    mark["entry_debit"] = None if paid is None else money(paid)
    session_bill = opened_today and terms.charges and terms.charges.session
    if mark["stop"] is None or (session_bill and mark["entry"] is None):
        mark.update(stop_proceeds=None, mark_to_stop=None, open_risk=None)
        return None, None
    value = price * units
    gross = min(price, mark["stop"]) * (1 - terms.slip) * units
    fee = (terms.charges.assess("sell", gross, terms.multiple).total
           if terms.charges else gross * terms.sell_cost)
    if session_bill:
        # Reserve the larger incremental bill if the stop could occur today.
        same_day = terms.charges.sale_after_buy(mark["entry"] * units, gross, terms.multiple)
        fee = max(fee, same_day.total)
    proceeds = gross - fee
    downside = max(0, value - proceeds)
    reserve = None if paid is None else max(downside, paid - proceeds)
    mark.update(stop_proceeds=money(proceeds), mark_to_stop=money(downside),
                open_risk=None if reserve is None else money(reserve))
    return reserve, downside


def valid_reservation(proposal, currency, first, lot):
    """A prior paper ceiling may only narrow today's size and spend limits."""
    saved = proposal["reservation"]
    if type(saved) is not dict or saved.keys() != {
            "ticker", "issuer", "stop", "currency",
            "max_exposure_bps", "cash", "equity", "marked", "max_debit", "quantity", "recorded_at"}:
        return False
    if (saved["currency"] != currency or type(saved["stop"]) not in (int, Decimal)
            or any(saved[k] != proposal[k] for k in ("ticker", "issuer", "stop"))):
        return False
    cap, quantity = saved["max_exposure_bps"], saved["quantity"]
    if not (type(cap) is int and 1 <= cap <= 8000
            and type(quantity) is int and 0 < quantity <= 10**12 and quantity % lot == 0):
        return False
    try:
        if _clock(saved["recorded_at"]) > first or saved["recorded_at"].endswith("-00:00"):
            return False
    except ValueError:
        return False
    if not all(type(saved[k]) in (int, Decimal) and 0 <= saved[k] <= 10**30
               for k in ("cash", "equity", "marked", "max_debit")):
        return False
    marked, cash = Decimal(saved["marked"]), Decimal(saved["cash"])
    equity = Decimal(saved["equity"])
    return marked + cash <= equity and 0 < saved["max_debit"] <= min(cash, equity * cap / 10000 - marked)


def _proposal(proposal, price, terms, limits, lot):
    quantity = proposal["quantity"]
    stop = Decimal(proposal["stop"])
    if price <= stop:
        return {"raw_price": money(price), "lot": lot, "check": "stop_reached",
                "cash_required": None, "loss_at_stop": None, "capacity": 0, "sized": None,
                "failed_limits": [], "next_lot_limits": []}
    slipped = price * (1 + terms.slip)

    def check(qty):
        cost, loss = _reservation_cost(terms, slipped, qty, stop)
        failed = [name for name, cap in limits.items()
                  if (cost if name in ("cash", "exposure", "reservation_debit") else loss) > cap]
        if "reservation" in proposal and qty > proposal["reservation"]["quantity"]:
            failed.append("reservation_quantity")
        return {"quantity": qty, "cash_required": money(cost), "loss_at_stop": money(loss),
                "failed_limits": failed}

    requested = check(quantity)
    sized = requested
    next_limits = []
    if requested["failed_limits"]:
        # Positive price spread and nondecreasing total invoices give a monotone test.
        # Compare a complete billed lot each time, including any fixed or rounded charge.
        low, high = 0, quantity // lot
        sized, next_limits = None, requested["failed_limits"]
        while high - low > 1:
            middle = (high + low) // 2
            trial = check(middle * lot)
            if trial["failed_limits"]:
                high, next_limits = middle, trial["failed_limits"]
            else:
                low, sized = middle, trial
    capacity = sized["quantity"] if sized else 0
    outcome = "within_limits" if capacity == quantity else "size_reduced" if capacity else "below_lot"
    return {**requested, "raw_price": money(price), "lot": lot, "check": outcome,
            "capacity": capacity, "sized": sized, "next_lot_limits": next_limits}


def stop_scenario(data, prices, balance, terms, lot, available, *, reservation=None):
    """Price all current stops first. Retain missing costs as an unknown reserve."""
    holdings = balance["positions"]
    reserve = downside = Decimal(0) if terms.bps is not None else None
    for mark, position in zip(holdings, data["positions"], strict=True):
        mark["stop_reached"] = None if mark["stop"] is None else prices[mark["ticker"]] <= mark["stop"]
        if terms.bps is not None:
            committed, further = _holding(mark, terms, opened_today="opened_at" in position)
            reserve = None if reserve is None or committed is None else reserve + committed
            downside = None if downside is None or further is None else downside + further
        for key in ("stop", "entry", "entry_cost"):
            if mark[key] is not None:
                mark[key] = money(mark[key])
    # An unknown opening prevents sizing even when every stop can be priced.
    balance.update(open_risk=money(reserve) if reserve is not None else None,
                   mark_to_stop=money(downside) if downside is not None else None, limits=None)
    if reserve is None or balance["daily_margin"] is None:
        return
    equity = Decimal(balance["equity"])
    marked = sum(Decimal(m["value"]) for m in holdings)
    cap = data["max_exposure_bps"]
    if reservation:
        cap = min(cap, reservation["max_exposure_bps"])
    ceiling = equity * cap / 10000
    limits = {
        "cash": Decimal(data["cash"]),
        "exposure": ceiling - marked,
        "trade_risk": equity * data["max_trade_risk_bps"] / 10000,
        "open_risk": equity * data["max_open_risk_bps"] / 10000 - reserve,
        "daily_loss": Decimal(balance["daily_margin"]) - downside,
        "drawdown": Decimal(balance["drawdown_margin"]) - downside,
    }
    if reservation:
        limits["reservation_debit"] = Decimal(reservation["max_debit"])
        balance["exposure"] = {"limit_bps": cap, "marked": money(marked), "ceiling": money(ceiling),
                               "remaining": money(ceiling - marked)}
    balance["limits"] = {k: money(v) for k, v in limits.items()}
    if available and (item := data.get("proposal")):
        balance["proposal"] = _proposal(item, prices[item["ticker"]], terms, limits, lot)


def joint_check(data, status, balances, protected, costs_known):
    """The joint quantity is a bound for both reports. Never infer a missing fill."""
    proposal = data.get("proposal")
    if proposal is None:
        return "not_requested", None
    if status != "clear":
        return status, None
    if protected:
        return "protection_unresolved", None
    if not costs_known:
        return "costs_unknown", None
    if "proposal" not in balances["primary"]:
        return "proposal_unavailable", None
    proposals = [b["proposal"] for b in balances.values()]
    qty = min(p["capacity"] for p in proposals)
    if len({p["check"] for p in proposals}) > 1:
        return "proposal_disagreement", qty
    return proposals[0]["check"], qty
