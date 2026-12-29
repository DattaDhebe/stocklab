"""Validate long-horizon sales and refusals against their simulated execution rules."""

from decimal import Decimal
from fractions import Fraction
from math import nextafter, ulp
from sys import float_info

from .arithmetic import research_arithmetic
from .economics import _GAP, _REFUSALS, _UNKNOWN, _sensitivity_bill, _Terms
from .evidence import _clock, _day, _require, share_factor
from .horizon_sale import _check_stop_mode
from .sale_labels import _reported, _same, sale_labels

_BLOCKERS = ("locked", "volume", "price_limit", "target_retry_not_yet_known")
_OFFER = {"ticker", "issuer", "rank", "signal_date"}
_RECEIPT = {
    "status", "reason", "day", "entry_day", "entry", "exit", "quantity", "exit_quantity", "outlay",
    "distributions", "costs", "buy_charges", "sell_charges", "charge_timing", "net_pnl", "net_return",
    "gross_return", "sale_rise", "win", "label_available_at", "target_trigger_day", "retry_days", "attempts",
    "adjustments", "initial_stop", "initial_target", "prior_volume_cap", "planned_quantity", "sale_labels",
}
_OPTIONAL = {"held_quantity", "target_refusal_received_at", "retry_opened_at"}
_INCOMPLETE = {
    "skipped": {"invalid_stop", "prior_volume", "size_below_lot"},
    "unfilled": {*_REFUSALS, "entry_at_target", "prior_volume", "above_signal_close"},
    "unresolved": {
        *_UNKNOWN, "target_retry_not_yet_known", "interrupted_holding", "interrupted_before_entry",
        "late_price_receipt", "late_action_review", "late_dividend_receipt", "reservation_exceeded",
        "opening_unknown", "sale_unknown", "calendar_unavailable", "listing_ineligible", "ambiguous_listing",
        "unknown", "unresolved", "open", "exit_blocked", "partial_exit",
    },
}
_ATTEMPT = {"date", "reason", "raw", "slipped", "opening", "stop", "target", "stop_gap_per_share",
            "target_capped", "target_cap_per_share", "available_shares", "required_shares", "blocked_by",
            "opened_at", "after_refusal"}
_ACTION = {"date", "kind", "shares_before", "shares_after", "stop", "target"}
with research_arithmetic():
    _SLIPS = tuple(Fraction(_Terms(None, Decimal(1), 1, 0, 0, m).slip) for m in (1, 2))


def _whole(value):
    return type(value) is int and value > 0


def _price(value):
    return type(value) in (int, float) and 0 < value <= float_info.max


def _nonnegative(value):
    return type(value) in (int, float) and 0 <= value <= float_info.max


def _bounds(value):
    """Enclose the rational price before rounding for display, including recurring ATRs."""
    center = Fraction(value)
    radius = Fraction(ulp(value)) / 2
    return center - radius, center + radius


def _matches(value, low, high):
    left, right = _bounds(value)
    return low <= right and left <= high


def check_price_direction(sale):
    """Compare the two share-adjusted turnovers. Cash distributions do not enter this label."""
    buy_low, buy_high = _bounds(sale["entry"])
    sell_low, sell_high = _bounds(sale["exit"])
    buy, sell = sale["quantity"], sale["exit_quantity"]
    _require(sell_high * sell >= buy_low * buy if sale["sale_rise"] else sell_low * sell <= buy_high * buy,
             "Sale direction conflicts with share-adjusted prices")
    if "gross_return" in sale:
        _require(_matches(sale["gross_return"], sell_low * sell / (buy_high * buy) - 1,
                          sell_high * sell / (buy_low * buy) - 1), "Gross return conflicts with execution prices")


def check_fixed_sale(row, gross, net, change):
    """Reconcile income-inclusive cash with the available purchase and sale evidence."""
    same = row["day"] == row["entry_day"]
    # Income is nonnegative and an ex-date at the opening precedes entry.
    _require((gross > 0 or not row["sale_rise"]) and (not same or (gross > 0) == row["sale_rise"]),
             "Gross cash conflicts with sale direction")
    if "exit_quantity" not in row:
        # Older records may omit split-adjusted quantities. A later sale
        # cannot be compared to the purchase per share in that case.
        if not same:
            return
        row = dict(row, exit_quantity=row["quantity"])
    _require(not same or row["quantity"] == row["exit_quantity"], "Share count changed on the entry session")
    check_price_direction(row)
    buy_low, buy_high = (v * row["quantity"] for v in _bounds(row["entry"]))
    sell_low, sell_high = (v * row["exit_quantity"] for v in _bounds(row["exit"]))
    # Both legs use one quote scale. For a nonzero return the inferred
    # debit includes between zero and the entire bill in purchase fees.
    small, large = Fraction(1, 10**9), Fraction(10**9)
    if net:
        low, high = _bounds(float(abs(change)))
        small = max(small, (abs(net) / high - (gross - net)) / buy_high)
        large = min(large, abs(net) / low / buy_low)
    delta_low, delta_high = sell_low - buy_high, sell_high - buy_low
    _require(small <= large and gross >= min(delta_low * small, delta_low * large)
             and (not same or gross <= max(delta_high * small, delta_high * large)),
             "Gross cash conflicts with booked prices and fees")
    if row["reason"] == "stop":
        # The stop starts strictly below the opening. Splits preserve its
        # total and a dividend reduces it by the amount of the credit.
        _require(gross < 0 and not row["sale_rise"] and sell_low * (1 + min(_SLIPS)) < buy_high * (1 - min(_SLIPS)),
                 "Fixed stop conflicts with the purchase")
    elif row["reason"] == "target":
        # Raw target exceeds the purchase. Slippage can still turn a narrow
        # target into a loss. The debit (net / change) includes buy charges,
        # so it gives a conservative bound even without the individual bills.
        _require(gross >= 0 or gross > -max(_SLIPS) * (net / change),
                 "Target loss exceeds the maximum sale slippage")
        if same:
            _require(sell_high > buy_low * (1 - max(_SLIPS)),
                     "Opening-session proceeds conflict with the target")


def check_incomplete(sale):
    """Preserve potential outcomes when entry or sale evidence remains incomplete."""
    # Statistical rows may carry just a status. If reasons or execution
    # metadata are supplied, they must agree with the simulator's decision.
    status = sale.get("status")
    _require(type(status) is str and status in _INCOMPLETE and sale.keys() <= _RECEIPT | _OPTIONAL | _OFFER
             and ("reason" not in sale and sale.keys() <= {"status", "day"} | _OFFER
                  or type(sale.get("reason")) is str and sale["reason"] in _INCOMPLETE[status]),
             "Conflicting incomplete sale reason or fields")
    _require(all(sale.get(k) is None for k in ("net_pnl", "net_return", "gross_return", "sale_rise", "win",
                                               "exit", "exit_quantity", "sale_labels", "label_available_at",
                                               "sell_charges", "charge_timing", "retry_opened_at", "costs")),
             "Unexpected outcome without a sale")
    if status in ("skipped", "unfilled"):
        adjustments = sale.get("adjustments", [])
        _require(all(sale.get(k) is None for k in ("entry", "entry_day", "outlay", "buy_charges", "distributions",
                                                  "target_trigger_day", "target_refusal_received_at"))
                 and all(_same(sale.get(k, 0), 0) for k in ("quantity", "held_quantity"))
                 and all(sale.get(k, []) == [] for k in ("attempts", "retry_days"))
                 and type(adjustments) is list and len(adjustments) <= 1,
                 "Execution without a purchase")
        if "planned_quantity" in sale or "prior_volume_cap" in sale:
            planned, cap = sale.get("planned_quantity"), sale.get("prior_volume_cap")
            _require(type(planned) is int and type(cap) is int and 0 <= planned <= cap
                     and (planned == 0) == (sale["reason"] == "size_below_lot"),
                     "Invalid proposed shares on a refusal")
        if adjustments or "initial_stop" in sale or "initial_target" in sale:
            _require(all(_price(sale.get(k)) for k in ("initial_stop", "initial_target"))
                     and sale["initial_stop"] < sale["initial_target"], "Invalid protection on a refusal")
        if adjustments:
            # A refused opening can still have an ex-date action. Reuse the
            # exact sale checks with zero shares, no credit and just that day.
            day = _date(sale.get("day"))
            _require(status == "unfilled", "Unexpected adjustment before a skipped purchase")
            _shares(dict(sale, quantity=0, exit_quantity=0), day, day, (1, 1), 0)


def _sum_bounds(values):
    """Enclose a sum of nonnegative amounts rounded separately for display."""
    low = high = 0
    for value in values:
        left, right = _bounds(value)
        low += max(0, left)
        high += right
    return low, high


def _bill(value):
    # Only the lines map permits custom names. Both invoices are also
    # verified against the original terms before releasing any cash.
    return (type(value) is dict and value.keys() == {"lines", "total"} and _nonnegative(value["total"])
            and type(value["lines"]) is dict
            and all(type(k) is str and k and _nonnegative(v)
                    for k, v in value["lines"].items())
            and _matches(value["total"], *_sum_bounds(value["lines"].values())))


def _date(value):
    _require(type(value) is str, "Missing exit receipt date")
    return _day(value)


def _return_matches(value, amount, base, rounding=0):
    """Check the cash implied by a displayed return and a positive debit interval."""
    low, high = _bounds(value)
    small, large = base
    return (low * (small if low >= 0 else large) <= amount + rounding
            and high * (large if high >= 0 else small) >= amount - rounding)


def _grade(sale):
    """Reconcile a detached receipt and bound the quote-to-currency conversion."""
    labels = sale["sale_labels"]
    _require(labels.keys() == {"version", "price_rise", "gross_price_pnl", "charges", "settled_income",
                               "price", "economic"} and _same(labels["version"], 1) and type(labels["price"]) is dict,
             "Missing price or economic grade")
    gross = Fraction(_reported(labels.get("gross_price_pnl")))
    fees = Fraction(_reported(labels.get("charges")))
    income = Fraction(_reported(labels.get("settled_income")))
    _require(min(fees, income) >= 0 and labels.get("price_rise") is sale["sale_rise"] is (gross > 0),
             "Inconsistent price grade or settlement")
    price = gross - fees
    net = price + income
    _require(sale["win"] is (net > 0), "Inconsistent economic grade")
    for key, amount in (("price", price), ("economic", net)):
        record = labels[key]
        state = "win" if amount > 0 else "loss" if amount < 0 else "breakeven"
        _require(record.keys() == {"result", "net_pnl", "net_return_pct"} and record["result"] == state
                 and _reported(record["net_pnl"]) == amount,
                 "Inconsistent settled sale label")
    for value, amount in ((sale["net_pnl"], net), (sale["net_return"], net), (sale["gross_return"], gross),
                          (labels["price"].get("net_return_pct"), price),
                          (labels["economic"].get("net_return_pct"), net)):
        _require(type(value) in (float, int) and -float_info.max <= value <= float_info.max
                 and (value > 0) == (amount > 0) and (value < 0) == (amount < 0), "Inconsistent sale return")
    buy, sell = sale["buy_charges"]["total"], sale["sell_charges"]["total"]
    low, high = _sum_bounds((buy, sell))
    _require(low <= fees <= high and sale["costs"] == float(fees) and sale["distributions"] == float(income),
             "Costs or distributions differ from the settled sale")

    debit = _bounds(sale["outlay"])
    fee_low, fee_high = _bounds(buy)
    entry_low, entry_high = _bounds(sale["entry"])
    quantity = sale["quantity"]
    # The receipt omits the venue scale. Bound the purchase using both the
    # original debit less its fee and the supported range of quote units.
    principal = (max(debit[0] - fee_high, entry_low * quantity / 10**9),
                 min(debit[1] - fee_low, entry_high * quantity * 10**9))
    proceeds = principal[1] + gross
    _require(principal[0] <= principal[1] and proceeds > 0 and proceeds >= _bounds(sell)[0],
             "Inconsistent purchase debit or sale proceeds")
    # Execution compares exact fractions. Billing a recurring sale price
    # rounds its turnover once at the research precision of 80 digits.
    rounding = proceeds / 10**79
    _require(_matches(sale["net_pnl"], net - rounding, net + rounding)
             and _return_matches(sale["gross_return"], gross, principal, rounding)
             and _return_matches(sale["net_return"], net, debit, rounding)
             and _return_matches(labels["price"]["net_return_pct"], 100 * price, debit)
             and _return_matches(labels["economic"]["net_return_pct"], 100 * net, debit),
             "Cash or returns differ from the settled sale")
    return (principal[0] / (entry_high * quantity), principal[1] / (entry_low * quantity)), income


def _level_range(value):
    """Exact values that round to this displayed stop or target, with even ties."""
    center = Fraction(value)
    _require(float(value) == center, "Invalid displayed protection")
    # The spacing below a power of two is half the spacing above it.
    low = (Fraction(nextafter(value, 0)) + center) / 2
    high = center + Fraction(ulp(value)) / 2
    # At an excluded midpoint, order the lower bound immediately above
    # that point, and the upper bound immediately below it.
    excluded = int(float(low) != center)
    return (low, excluded), (high, -excluded)


def _adjusted_range(prior, value, ratio, deduction):
    """Require one original price to explain every displayed ex-date adjustment."""
    left, right = (((price - deduction) / ratio, side) for price, side in prior)
    low, high = _level_range(value)
    result = max(left, low), min(right, high)
    _require(result[0] <= result[1], "Changed protection at ex-date")
    return result


def _shares(sale, purchase, exit_day, scale, income):
    """Follow protected prices at each ex-date and quantities after purchase."""
    changes = sale.get("adjustments")
    _require(type(changes) is list and len(changes) <= 90, "Invalid exit adjustments")
    previous, shares = None, sale["quantity"]
    stop, target = sale["initial_stop"], sale["initial_target"]
    _require(stop < target, "Invalid original protection")
    if changes:
        stops, targets = _level_range(stop), _level_range(target)
    adjustments = {}
    credits = []
    for item in changes:
        _require(type(item) is dict and _price(item.get("stop")) and _price(item.get("target")),
                 "Invalid exit adjustment")
        day = _date(item.get("date"))
        _require(purchase <= day <= exit_day and (not previous or day > previous),
                 "Out-of-order exit adjustments")
        previous = day
        before = 0 if day == purchase else shares
        _require(_same(item.get("shares_before"), before), "Inconsistent pre-action quantity")
        ratio, deduction = 1, 0
        if item.get("kind") == "split":
            ratio = share_factor(item)
            _require(item.keys() == _ACTION | {"numerator", "denominator"}
                     and before % ratio.denominator == 0, "Invalid split at exit")
            if before:
                shares = before * ratio.numerator // ratio.denominator
        else:
            _require(item.keys() == _ACTION | {"amount", "credit"} and item.get("kind") == "dividend"
                     and _price(item.get("amount")) and _nonnegative(item.get("credit")),
                     "Invalid sale distribution")
            deduction = Fraction(str(item["amount"]))
            amount = before * deduction
            _require(_matches(item["credit"], amount * scale[0], amount * scale[1]),
                     "Dividend credit differs from entitled shares")
            credits.append(item["credit"])
        stops = _adjusted_range(stops, item["stop"], ratio, deduction)
        targets = _adjusted_range(targets, item["target"], ratio, deduction)
        stop, target = item["stop"], item["target"]
        _require(_same(item.get("shares_after"), shares if before else 0), "Inconsistent post-action quantity")
        adjustments[day] = shares, stop, target
    _require(shares == sale["exit_quantity"], "Partial or inconsistent sale quantity")
    low, high = _sum_bounds(credits)
    _require(low <= income <= high, "Settled income differs from the dividend credits")
    return adjustments


def _entry_prices(entry, stop, target):
    """The initial two-risk target and stop imply the opening reference after ex-date actions."""
    low, high = _bounds(entry)
    stop_low, stop_high = _bounds(stop)
    target_low, target_high = _bounds(target)
    reference_low = (2 * stop_low + target_low) / 3
    reference_high = (2 * stop_high + target_high) / 3
    band = Fraction(_GAP)
    _require(high >= reference_low * (1 - band) and low <= reference_high * (1 + band)
             and low < target_high and low * 9 <= stop_high * 10,
             "Entry conflicts with the original stop, target or opening band")
    return [s for s in _SLIPS if high / (1 + s) > stop_low
            and high / (1 + s) >= reference_low * (1 - band)]


def _prices(attempt, slips, entry):
    """Check a raw opening and displayed levels, retaining one friction case across retries."""
    opening = Fraction(str(attempt["opening"]))
    stop_low, stop_high = _bounds(attempt["stop"])
    target_low, target_high = _bounds(attempt["target"])
    gap, cap = attempt["stop_gap_per_share"], attempt["target_cap_per_share"]
    _require(_matches(gap, max(0, stop_low - opening), max(0, stop_high - opening))
             and _matches(cap, max(0, opening - target_high), max(0, opening - target_low))
             and attempt["target_capped"] is (cap > 0), "Inconsistent opening gap or target cap")
    # A clear opening gap takes priority over any later high, low or closing price.
    reason = attempt["reason"]
    if reason in ("stop", "target", "time"):
        _require((reason == "target" or not cap) and (reason == "stop" or not gap),
                 "Opening crossed another protected level")
    low, high = _bounds(attempt["raw"])
    possible = [s for s in slips if _matches(attempt["slipped"], low * (1 - s), high * (1 - s))
                and (entry is None or not (gap or cap) and entry == float(opening * (1 + s)))]
    _require(possible, "Opening or slipped price differs from the execution")
    return possible


def _trail(sale, start, end, funded, adjustments):
    known = _clock(sale.get("label_available_at"))
    attempts = sale.get("attempts")
    _require(type(attempts) is list and 1 <= len(attempts) <= 90
             and all(type(a) is dict and a.keys() <= _ATTEMPT for a in attempts), "Missing or disputed exit attempts")
    target = attempts[0].get("reason") == "target"
    timed = "target_refusal_received_at" in sale or "retry_opened_at" in sale
    _require("target_trigger_day" in sale
             and sale["target_trigger_day"] == (attempts[0].get("date") if target else None)
             and (len(attempts) == 1 or target and sale["reason"] in ("target_retry", "issuer_notice_exit")),
             "Unexpected target exit trail")
    refusal = None
    if timed:
        _require("target_refusal_received_at" in sale and "retry_opened_at" in sale,
                 "Incomplete exit retry timing")
        if len(attempts) > 1:
            refusal = _clock(sale["target_refusal_received_at"])
            _require(refusal <= known, "Target refusal after the sale label")
        else:
            _require(sale["target_refusal_received_at"] is sale["retry_opened_at"] is None,
                     "Unexpected target retry clock")
    previous = previous_open = None
    retries = []
    initial = sale["quantity"], sale["initial_stop"], sale["initial_target"]
    _, stop, target = adjustments.get(start, initial)
    slips = _entry_prices(sale["entry"], stop, target)
    for index, attempt in enumerate(attempts):
        day = _date(attempt.get("date"))
        reason, raw, opening = attempt.get("reason"), attempt.get("raw"), attempt.get("opening")
        stop, limit = attempt.get("stop"), attempt.get("target")
        final = index == len(attempts) - 1
        block = attempt.get("blocked_by", False)
        needed, available = attempt.get("required_shares"), attempt.get("available_shares")
        _require(start <= day <= end and (previous is None or day > previous)
                 and all(_price(x) for x in (raw, opening, stop, limit, attempt.get("slipped")))
                 and type(attempt.get("target_capped")) is bool
                 and all(_nonnegative(attempt.get(k)) for k in ("stop_gap_per_share", "target_cap_per_share"))
                 and stop < limit and attempt["slipped"] < raw, "Invalid exit dates or prices")
        previous = day
        held, active_stop, active_target = next((q for d, q in reversed(adjustments.items()) if d <= day), initial)
        _require(stop == active_stop and limit == active_target, "Exit uses different protected levels")
        slips = _prices(attempt, slips, sale["entry"] if day == start else None)
        _require(_whole(needed) and needed == held and type(available) is int and available >= 0
                 and (block == "locked" or (block == "volume") == (available < needed)),
                 "Invalid exit capacity")
        if final:
            _require(block is None and needed == sale["exit_quantity"] and day == end
                     and reason == sale["reason"] and attempt["slipped"] == sale["exit"],
                     "Completed sale requires a matching unblocked exit")
        else:
            _require(block in _BLOCKERS and reason == ("target_retry" if index else "target"),
                     "Only a blocked target can precede another exit")
        if reason == "target_retry":
            _require(index > 0, "Missing target refusal before retry")
            retries.append(attempt["date"])
        if timed and reason == "target_retry":
            opened = _clock(attempt.get("opened_at"))
            _require(opened <= known and (previous_open is None or opened > previous_open)
                     and attempt.get("after_refusal") is (opened > refusal)
                     and (block != "target_retry_not_yet_known" or opened <= refusal)
                     and (not final or opened > refusal and sale["retry_opened_at"] == attempt["opened_at"]),
                     "Invalid target refusal or retry clock")
            previous_open = opened
        else:
            _require("opened_at" not in attempt and "after_refusal" not in attempt
                     and block != "target_retry_not_yet_known", "Unverified target retry")
        if reason == "target":
            valid = raw == limit
        elif reason == "stop":
            valid = raw <= min(opening, stop) if funded else raw == min(opening, stop)
        elif reason == "review_exit":
            valid = funded and raw == opening and stop <= raw <= limit and day > start
        elif reason in ("issuer_notice_exit", "target_retry"):
            valid = raw == min(opening, limit) and day > start and (funded or reason == "target_retry")
        else:
            valid = reason == "time" and stop <= raw <= limit and day > start
        _require(valid, "Exit violates its protected price")
    _require(sale.get("retry_days") == retries, "Missing or extra target retry dates")


def check_receipt(sale, *, funded=False):
    """Check the complete execution evidence before reading a simulator outcome."""
    _require(isinstance(sale, dict) and sale.get("status") == "completed" and type(sale.get("reason")) is str,
             "Expected a completed exit receipt")
    # Do not silently discard an approval, reservation, partial fill or
    # secondary execution state attached to an otherwise complete receipt.
    _require(_RECEIPT <= sale.keys() <= _RECEIPT | _OPTIONAL, "Incomplete or disputed exit receipt")
    start, end = _date(sale.get("entry_day")), _date(sale.get("day"))
    # At most one daily session per local date. Exact membership in the
    # chosen 15- or 90-session calendar is checked when replaying the lot.
    _require(sale["reason"] != "time" or (end - start).days >= 14, "Premature scheduled exit")
    _require(start <= end and all(_whole(sale.get(k)) for k in
                                 ("quantity", "exit_quantity", "planned_quantity", "prior_volume_cap"))
             and sale["quantity"] == sale["planned_quantity"] <= sale["prior_volume_cap"]
             and all(_price(sale.get(k)) for k in ("entry", "exit", "outlay", "initial_stop", "initial_target"))
             and _same(sale.get("held_quantity", 0), 0), "Invalid completed exit quantities or prices")
    _require(sale.get("charge_timing") == ("same_session" if start == end else "separate_sessions")
             and all(_bill(sale[k]) for k in ("buy_charges", "sell_charges"))
             and all(_nonnegative(sale[k]) for k in ("costs", "distributions"))
             and type(sale["sale_labels"]) is dict
             and type(sale["sale_labels"].get("economic")) is dict,
             "Unverified exit labels or billing")
    scale, income = _grade(sale)
    check_price_direction(sale)
    _trail(sale, start, end, funded, _shares(sale, start, end, scale, income))


def _execution(lot, sale, period, funded, adverse, *, intraday_stop=False):
    """Use exact protected levels, including recurring prices, for the final trigger."""
    start, end = _date(sale["entry_day"]), _date(sale["day"])
    reason = sale["reason"]
    _require(type(lot.entry_open) is Fraction and type(lot.executed_price) is Fraction
             and start == period[0] and end in period and (reason != "time" or end == period[-1])
             and sale["label_available_at"] == lot.known.isoformat()
             and reason == lot.exit_reason and sale["day"] == lot.result["day"],
             "Exit does not match the simulated session or maturity")
    _require(all(_same(sale[k], lot.result[k]) for k in ("entry_day", "initial_stop", "initial_target",
                                                        "prior_volume_cap", "quantity", "adjustments")),
             "Changed original entry or adjustment record")
    # The simulator can return a shallow copy of its result. Reconcile
    # protection against the independent trace and original exact levels.
    stop, target = lot.initial_levels
    _require(_same(sale["initial_stop"], float(stop)) and _same(sale["initial_target"], float(target))
             and len(sale["adjustments"]) == len(lot.adjustment_trace), "Changed original protection or adjustments")
    for item, observed in zip(sale["adjustments"], lot.adjustment_trace, strict=True):
        _require(_same(item, observed) and _date(item["date"]) in period, "Changed adjustment evidence")
        if item["kind"] == "split":
            ratio = Fraction(item["numerator"], item["denominator"])
            stop, target = stop / ratio, target / ratio
        else:
            amount = Fraction(str(item["amount"]))
            stop, target = stop - amount, target - amount
        _require(_same(item["stop"], float(stop)) and _same(item["target"], float(target)),
                 "Changed adjusted protection")
    _require(lot.stop == stop and lot.target == target, "Changed final protection")
    attempts = sale["attempts"]
    index = period.index(end) + 1
    _require(len(attempts) == len(lot.execution_trace) <= index
             and all(_same(a, b) and a["date"] == day.isoformat() for a, b, day in
                     zip(attempts, lot.execution_trace, period[index - len(attempts):index], strict=True)),
             "Unverified or discontinuous exit trail")
    if lot.retry_after_receipt:
        _require(sale.get("target_refusal_received_at") == (lot.refusal.isoformat() if lot.refusal else None)
                 and "retry_opened_at" in sale, "Unverified retry clock")
    else:
        _require("target_refusal_received_at" not in sale and "retry_opened_at" not in sale,
                 "Unexpected retry receipt")
    if not funded:
        evidence = lot.view.evidence
        _require(lot.known >= evidence._source.calendar[period[-1]].decision and lot.known <= evidence.cutoff
                 and lot.entry_open == Fraction(str(lot.view.series[lot.ticker][start].open)),
                 "Unavailable exit clock or changed opening price")
        if lot.retry_after_receipt and len(attempts) > 1:
            _require(lot.refusal == evidence.received[lot.ticker][_day(attempts[0]["date"])]
                     and all(a["opened_at"] == evidence._source.calendar[_day(a["date"])].opening.isoformat()
                             for a in attempts[1:]), "Changed receipt or retry session")

    slip = Fraction(lot.terms.slip)
    opening = lot.entry_open
    entry = opening * (1 + slip)
    band = lot.price * Fraction(_GAP)
    _require(0 < opening and abs(opening - lot.price) <= band and abs(entry - lot.price) <= band
             and (not lot.opening_cap or entry <= lot.price)
             and sale["entry"] == float(entry) and lot.buy == entry * sale["quantity"] * Fraction(lot.terms.scale)
             and sale["quantity"] % lot.lot == 0 and sale["quantity"] <= lot.capacity
             and (not funded or sale["quantity"] == lot.fixed_quantity)
             and sale["exit_quantity"] == lot.shares and lot.shares % lot.lot == 0,
             "Entry band or quantity differs from the simulated position")
    last = attempts[-1]
    raw = lot.executed_price / (1 - slip)
    at_open = Fraction(str(last["opening"]))
    _require(last["raw"] == float(raw) and sale["exit"] == float(lot.executed_price)
             and last["stop"] == float(lot.stop) and last["target"] == float(lot.target),
             "Exit prices differ from simulation")
    if reason == "target":
        valid = raw == lot.target
    elif reason == "stop":
        category, stop, observed, low = lot.stop_fill()
        expected = low if adverse or (intraday_stop and category == "intraday") else min(observed, stop)
        valid = at_open == observed and raw == expected
    elif reason == "review_exit":
        valid = (funded and len(period) >= 6 and lot.review_day == period[4] and end in period[5:]
                 and raw == at_open and lot.stop < raw < lot.target
                 and [d for d, _ in lot.review_blocks] == [str(d) for d in period[5:period.index(end)]])
    elif reason in ("target_retry", "issuer_notice_exit"):
        valid = raw == min(at_open, lot.target)
    else:
        valid = reason == "time" and lot.stop < raw < lot.target
    _require(valid, "Inconsistent protected exit")


@research_arithmetic()
def verify_sale(position, result, period, *, funded=False, adverse=False, intraday_stop=False):
    """Bind a receipt to its exact execution and recompute both bills before grading."""
    _check_stop_mode(adverse, intraday_stop)
    check_receipt(result, funded=funded)
    lot = position
    _execution(lot, result, period, funded, adverse, intraday_stop=intraday_stop)
    terms = lot.terms
    amount = lot.executed_price * lot.shares * Fraction(terms.scale)
    billed = Decimal(amount.numerator) / amount.denominator
    buy = _sensitivity_bill(terms, "buy", lot.buy)
    sell = (terms.charges.sale_after_buy(lot.buy, billed, terms.multiple)
            if result["entry_day"] == result["day"] and terms.charges
            else _sensitivity_bill(terms, "sell", billed))
    debit = Fraction(lot.buy) + Fraction(buy.total)
    net = amount - Fraction(sell.total) + Fraction(lot.paid) - debit
    labels = sale_labels(buy_gross=lot.buy, sell_gross=billed, buy_cost=buy.total,
                         sell_cost=sell.total, settled_income=lot.paid)
    _require(lot.buy_fee == buy.total and lot.sale_gross == billed and lot.sale_charges == sell.total
             and _same(result["buy_charges"], buy.report()) and _same(result["sell_charges"], sell.report())
             and _same(result["sale_labels"], labels) and labels["price_rise"] is result.get("sale_rise")
             and result.get("win") is (net > 0), "Exit labels or bills differ from the simulated sale")
    figures = {"outlay": debit, "net_pnl": net, "net_return": net / debit,
               "gross_return": amount / Fraction(lot.buy) - 1, "costs": buy.total + sell.total,
               "distributions": lot.paid}
    _require(all(_same(result.get(k), float(value)) for k, value in figures.items()),
             "Exit cash differs from the simulated ledger")


def verify_funded(position, result):
    """A daily account may release cash only on its actual completed exit."""
    _require(position._done and 0 < position._index <= len(position._period)
             and position.value == 0 and _same(result.get("held_quantity"), 0)
             and result.get("day") == position._period[position._index - 1].isoformat(),
             "Completed sale retains exposure or has a different settlement date")
    verify_sale(position._lot, result, position._period, funded=True, adverse=position._adverse,
                intraday_stop=position._intraday_stop)
    _require(position.cost == Fraction(position.buy_gross) + Fraction(position._lot.buy_fee)
             and position.proceeds == (Fraction(position.sale_gross) - Fraction(position.sale_charges)
                                       + Fraction(position.distributions)), "Changed exit cash ledger")
