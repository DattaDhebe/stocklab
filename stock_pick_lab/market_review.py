"""Historical market-filter comparisons on the predeclared funding scenarios."""

from collections import Counter
from datetime import date
from math import ulp
from sys import float_info

from .feedback_review import _both

_COUNTS = ("allowed", "refused", "unavailable")
_CASES = (("earlier", "normal"), ("earlier", "doubled"), ("later", "normal"))


def _date(value):
    if type(value) is str:
        try:
            day = date.fromisoformat(value)
            if value == str(day):
                return day
        except ValueError:
            pass
    return None


def _count(n):
    return type(n) is int and n >= 0


def _number(value):
    return type(value) in (int, float) and -float_info.max <= value <= float_info.max


def _balanced(a, b, total):
    # Each amount is rounded separately for display. Exact decisions come
    # from the account ledger, including a difference below display precision.
    return abs(a + b - total) <= ulp(a) + ulp(b) + ulp(total)


def _settled(book, due, initial):
    if (not isinstance(book, dict) or book.get("complete") is not True or book.get("halt") is not None
            or book.get("last_valued") != due or any(type(book.get(k)) is not int or book[k] != 0
                                                     for k in ("open_positions", "pending_orders", "unresolved"))):
        return None
    sales, reasons = book.get("sales"), book.get("reasons")
    if (not isinstance(sales, dict) or not isinstance(reasons, dict) or not all(map(_count, reasons.values()))
            or not all(_count(book.get(k)) for k in ("considered", "reserved", "unfilled"))
            or not all(_count(sales.get(k)) for k in ("completed", "wins", "losses", "breakeven", "sale_rises"))):
        return None
    n, cash, risk = sales["completed"], book.get("ending_cash"), book.get("max_drawdown_pct")
    if (n != sales["wins"] + sales["losses"] + sales["breakeven"] or sales["sale_rises"] > n
            or book["reserved"] != n + book["unfilled"] or book["reserved"] > book["considered"]
            or book["considered"] != n + sum(reasons.values()) or not _number(cash) or cash <= 0
            or not _number(risk) or not 0 <= risk <= 100
            or not all(_number(sales.get(k)) for k in ("net_pnl", "gross_pnl", "charges"))
            or sales["charges"] < 0 or not _balanced(initial, sales["net_pnl"], cash)
            or not _balanced(sales["net_pnl"], sales["charges"], sales["gross_pnl"])):
        return None
    net, mean, factor = sales["net_pnl"], sales.get("mean_net_pnl"), sales.get("profit_factor")
    if (not sales["wins"] and (net > 0 or bool(sales["losses"]) != (net < 0))
            or not sales["losses"] and (net < 0 or bool(sales["wins"]) != (net > 0))
            or n and (not _number(mean) or not _balanced(mean, 0, net / n))
            or not n and mean is not None
            or sales["losses"] and (not _number(factor) or factor < 0 or bool(factor) != bool(sales["wins"])
                                    or factor < 1 and net >= 0 or factor > 1 and net <= 0)
            or not sales["losses"] and factor is not None):
        return None
    return sales


def _verdicts(case, name, before, after):
    change = case.get(name + "_vs_original")
    raw = change.get("checks") if isinstance(change, dict) else None
    if not isinstance(raw, dict):
        return {}, "missing_comparison"
    # Rounded ties can hide a strict improvement. Reject visible reversals
    # without substituting a rounded comparison for a missing exact flag.
    fields = {
        "positive_net": (after["net_pnl"], 0),
        "higher_net": (after["net_pnl"], before["net_pnl"]),
        "positive_expectancy": (after.get("mean_net_pnl"), 0),
        "profit_factor_above_1_5": (after.get("profit_factor") if after["losses"] else None, 1.5),
        "no_higher_drawdown": (case["original"]["max_drawdown_pct"], case[name]["max_drawdown_pct"]),
    }
    checks = {}
    for key, (a, b) in fields.items():
        if _number(a) and type(raw.get(key)) is bool:
            # Sale totals and means already reject nonzero amounts rounded
            # to zero. A reported zero cannot be a positive outcome.
            if (a != b or key in ("positive_net", "positive_expectancy")) and raw[key] != (a > b):
                return {}, "inconsistent_comparison"
            checks[key] = raw[key]
    return checks, None


def _compare(case, name, cohort, split, initial):
    if not split:
        return {}, {"reason": "missing_or_invalid_split"}
    if not case:
        return {}, {"reason": "missing_or_ambiguous_scenario"}
    signals = case.get("planned_dates")
    first, last, due = (_date(case.get(k)) for k in ("first_signal", "last_signal", "due"))
    if (not first or not last or not due or not first <= last < due
            or not (last < split if cohort == "earlier" else first >= split)
            or not _count(signals) or not 1 <= signals <= (last - first).days + 1
            or (first == last) != (signals == 1)):
        return {}, {"reason": "missing_or_invalid_dates"}
    info = case.get("market_checks")
    counts = info.get(name) if isinstance(info, dict) else None
    if not isinstance(counts, dict) or not all(_count(counts.get(k)) for k in _COUNTS):
        return {}, {"reason": "missing_market_counts"}
    summary = {k: counts[k] for k in _COUNTS}
    summary.update(first_signal=str(first), last_signal=str(last), planned_dates=signals, due=str(due))
    before, after = (_settled(case.get(k), case["due"], initial) for k in ("original", name))
    if before is None or after is None:
        return {}, dict(summary, reason="incomplete_or_inconsistent_account")
    old, new = case["original"], case[name]
    vetoes = ("issuer_notice", "original_rejection")
    eligible = old["considered"] - sum(old["reasons"].get(k, 0) for k in vetoes)
    summary.update(original_sales=before["completed"], market_sales=after["completed"])
    if (not old["considered"] == new["considered"] <= signals * 3 or old["reserved"] > eligible
            or any(old["reasons"].get(k, 0) != new["reasons"].get(k, 0) for k in vetoes)
            or eligible != sum(counts[k] for k in _COUNTS) or new["reserved"] > counts["allowed"]
            or "proposals" in counts and (not _count(counts["proposals"]) or counts["proposals"] != eligible)
            or any(new["reasons"].get("market_" + k, 0) != counts[k] for k in ("refused", "unavailable"))):
        return {}, dict(summary, reason="inconsistent_market_counts")
    if counts["unavailable"]:
        return {}, dict(summary, reason="market_evidence_unavailable")
    if not before["completed"] or not after["completed"]:
        return {}, dict(summary, reason="idle_account")
    audit = counts.get("attribution")
    decisions = audit.get("decisions") if isinstance(audit, dict) else None
    if (not isinstance(decisions, dict) or audit.get("reconciled") is not True
            or audit.get("original") != before or audit.get("filtered") != after
            or decisions.get("total") != eligible or any(decisions.get(k) != counts[k] for k in _COUNTS)):
        return {}, dict(summary, reason="unreconciled_market_attribution")
    checks, reason = _verdicts(case, name, before, after)
    return checks, dict(summary, reason=reason)


def _score(cases, name, horizon, review, split, initial):
    accounts, verdicts = {}, {}
    for cohort, cost in _CASES:
        matches = [c for c in cases if isinstance(c, dict) and c.get("horizon") == horizon
                   and c.get("cohort") == cohort and c.get("costs") == cost and c.get("review") == review
                   and c.get("allocation") == "rank" and c.get("stop") == "standard"]
        key = cohort + "_" + cost
        case = matches[0] if len(matches) == 1 else None
        verdicts[key], accounts[key] = _compare(case, name, cohort, split, initial)
    # Fees can affect sizing and fills. They cannot change the signal dates
    # or the market decisions for the same original proposals.
    normal, stress = accounts["earlier_normal"], accounts["earlier_doubled"]
    common = ("first_signal", "last_signal", "planned_dates", "due", *_COUNTS)
    if not normal["reason"] and not stress["reason"] and any(normal[k] != stress[k] for k in common):
        for key in ("earlier_normal", "earlier_doubled"):
            accounts[key]["reason"] = "different_market_inputs"
            verdicts[key] = {}
    primary = verdicts["earlier_normal"]
    checks = {
        "higher_positive_net": _both(primary.get("positive_net"), primary.get("higher_net")),
        "no_higher_drawdown": primary.get("no_higher_drawdown"),
        "positive_expectancy": primary.get("positive_expectancy"),
        "profit_factor_above_1_5": primary.get("profit_factor_above_1_5"),
        "doubled_positive_net": verdicts["earlier_doubled"].get("positive_net"),
        "follow_up_positive_net": verdicts["later_normal"].get("positive_net"),
    }
    counts = Counter(checks.values())
    return {"status": "failed" if counts[False] else "insufficient_evidence" if counts[None] else "met_in_sample",
            "checks": checks, "passed": counts[True], "failed": counts[False], "unknown": counts[None],
            "accounts": accounts}


def market_review(funded):
    """Review prior-session evidence and same-close sensitivity without selecting a winner."""
    data = funded if isinstance(funded, dict) else {}
    split, initial = _date(data.get("split_on")), data.get("initial_cash")
    cases, notices = data.get("scenarios"), data.get("notice_input_supplied")
    if not isinstance(cases, (list, tuple)) or not _number(initial) or initial <= 0 or type(notices) is not bool:
        cases = ()
    review = "first_close" if notices else "none"
    return {
        "primary": "prior_market", "sensitivity": "same_market", "review": review, "exploratory": True,
        "split_on": str(split) if split else None,
        **{name: {h: _score(cases, name, h, review, split, initial) for h in ("swing", "positional")}
           for name in ("prior_market", "same_market")},
        "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        "limitations": [
            "Only rank allocation and standard protection enter these historical checks.",
            "These checks describe the supplied periods and notice coverage. They do not certify a study protocol.",
            "Both timing assumptions depend on the supplied closes and receipt history.",
            "Overlapping accounts share observations. A historical pass cannot establish independent performance.",
            "Missing conditions, outstanding positions and idle accounts withhold the affected comparisons.",
        ],
    }
