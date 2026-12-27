"""Predeclared historical review of the opening cap. No variant selection."""

from collections import Counter
from datetime import date
from itertools import pairwise
from math import isfinite

from .feedback_review import _both

_DIMENSIONS = {
    "cohort": ("earlier", "later"), "costs": ("normal", "doubled"),
    "horizon": ("swing", "positional"), "stop": ("standard", "adverse"),
    "review": ("first_close", "second_close"),
}


def _periods(funded, schedule):
    """A registered signal may fall on either side of a non-session split date."""
    if (not isinstance(schedule, (list, tuple)) or not schedule or any(type(d) is not date for d in schedule)
            or any(a >= b for a, b in pairwise(schedule))):
        return None, {}, "missing_or_invalid_schedule"
    first = schedule[0].year
    if {d.year for d in schedule} != set(range(first, first + 4)):
        return first, {}, "different_signal_years"
    raw = funded.get("split_on")
    try:
        split = date.fromisoformat(raw)
    except (TypeError, ValueError):
        return first, {}, "missing_or_invalid_split"
    if raw != str(split) or any((d < split) != (d.year < first + 3) for d in schedule):
        return first, {}, "split_changes_signal_years"
    if funded.get("notice_input_supplied") is not True:
        return first, {}, "missing_notice_input"
    return first, {"earlier": [d for d in schedule if d < split],
                   "later": [d for d in schedule if d >= split]}, None


def _book(case, name):
    book = case.get(name)
    if (not isinstance(book, dict) or book.get("complete") is not True or book.get("halt") is not None
            or any(book.get(k, 0) != 0 for k in ("unresolved", "pending_orders", "open_positions"))):
        return None
    sales = book.get("sales")
    if not isinstance(sales, dict) or type(sales.get("completed")) is not int or sales["completed"] < 0:
        return None
    n = sales["completed"]
    outcomes = ("wins", "losses", "breakeven")
    for source, fields in ((book, ("considered", "reserved", "unfilled")), (sales, outcomes)):
        if any(type(source[k]) is not int or source[k] < 0 for k in fields if k in source):
            return None
    counted = sum(sales.get(k, 0) for k in outcomes)
    if counted > n or (all(k in sales for k in outcomes) and counted != n):
        return None
    minimum = n + book.get("unfilled", 0)
    reserved = book.get("reserved", minimum)
    if (reserved < minimum or book.get("considered", reserved) < reserved
            or "unfilled" in book and reserved != minimum):
        return None
    return sales


def _conflicts(case, initial, checks):
    """Rounding can hide a difference but cannot reverse a strict ordering."""
    before, after = case["refit"], case["capped"]
    sales = after["sales"]
    cash = after.get("ending_cash")
    comparisons = (
        ("positive_net", cash, initial),
        ("positive_net", sales.get("net_pnl"), 0),
        ("positive_expectancy", sales.get("mean_net_pnl"), 0),
        ("higher_net", cash, before.get("ending_cash")),
        ("higher_net", sales.get("net_pnl"), before["sales"].get("net_pnl")),
        ("profit_factor_above_1_5", sales.get("profit_factor"), 1.5),
        ("no_higher_drawdown", before.get("max_drawdown_pct"), after.get("max_drawdown_pct")),
    )
    for name, left, right in comparisons:
        if left is None or right is None or checks.get(name) is None:
            continue
        if any(type(x) is not int and (type(x) is not float or not isfinite(x)) for x in (left, right)):
            return True
        if left != right and checks[name] != (left > right):
            return True
    return False


def _direction(before, after, flag):
    """Compare counts by cross multiplication, independent of displayed percentages."""
    for sales in (before, after):
        rises = sales.get("sale_rises")
        if type(rises) is not int or not 0 <= rises <= sales["completed"] or not sales["completed"]:
            return None
    observed = after["sale_rises"] * before["completed"] >= before["sale_rises"] * after["completed"]
    return observed if flag is observed else None


def _case(cases, horizon, cohort, costs, periods, blocker, initial):
    if blocker:
        return {}, {"reason": blocker}
    expected = (cohort, costs, horizon, "standard", "first_close")
    matches = [item for key, item in cases if key == expected]
    if len(matches) != 1:
        return {}, {"reason": "missing_or_ambiguous_scenario"}
    case, days = matches[0], periods[cohort]
    span = {"first_signal": str(days[0]), "last_signal": str(days[-1]), "planned_dates": len(days)}
    if type(case.get("planned_dates")) is not int or any(case.get(k) != v for k, v in span.items()):
        return {}, dict(span, reason="different_signal_schedule")
    old, new = _book(case, "refit"), _book(case, "capped")
    if old is None or new is None:
        return {}, dict(span, reason="unfinished_or_missing_account")
    summary = dict(span, reason=None, refit_sales=old["completed"], capped_sales=new["completed"])
    change = case.get("capped_vs_refit")
    if not isinstance(change, dict) or not isinstance(change.get("checks"), dict):
        return {}, dict(summary, reason="missing_comparison")
    checks = {k: v for k, v in change["checks"].items() if type(v) is bool}
    checks["no_lower_rise_rate"] = _direction(old, new, checks.get("no_lower_rise_rate"))
    if not new["completed"]:
        # A completed cash-only path has exactly zero profit. It supplies
        # neither a sale return nor an expectancy or directional reading.
        checks.update(positive_net=False, positive_expectancy=None)
    losses = new.get("losses")
    if type(losses) is not int or not 0 < losses <= new["completed"]:
        checks["profit_factor_above_1_5"] = None
    if _conflicts(case, initial, checks):
        return {}, dict(summary, reason="inconsistent_comparison")
    return checks, summary


def _score(cases, horizon, periods, blocker, initial):
    accounts, checks = {}, {}
    for cost in ("normal", "doubled"):
        test, accounts["earlier_" + cost] = _case(cases, horizon, "earlier", cost, periods, blocker, initial)
        checks[cost + "_higher_positive_net"] = _both(test.get("positive_net"), test.get("higher_net"))
        checks[cost + "_no_higher_drawdown"] = test.get("no_higher_drawdown")
        if cost == "normal":
            for field in ("profit_factor_above_1_5", "positive_expectancy", "no_lower_rise_rate"):
                checks["normal_" + field] = test.get(field)
    follow, accounts["later_normal"] = _case(cases, horizon, "later", "normal", periods, blocker, initial)
    checks["follow_up_positive_net"] = follow.get("positive_net")
    counts = Counter(checks.values())
    return {
        "status": "failed" if counts[False] else "insufficient_evidence" if counts[None] else "met_in_sample",
        "horizon": horizon, "accounts": accounts, "checks": checks,
        "passed": counts[True], "unknown": counts[None], "failed": counts[False],
    }


def review_opening(report, *, schedule=None):
    """Use the registered signal calendar and exact cash verdicts from settled account pairs."""
    funded = report.get("funded")
    if not isinstance(funded, dict) or not isinstance(funded.get("scenarios"), (tuple, list)):
        funded = {}
    first, periods, blocker = _periods(funded, schedule)
    cases = [(tuple(case[k] for k in _DIMENSIONS), case) for case in funded.get("scenarios", [])
             if isinstance(case, dict) and case.get("allocation") == "rank"
             and all(case.get(k) in v for k, v in _DIMENSIONS.items())]
    counts = Counter(key for key, _ in cases)
    return {
        **_score(cases, "swing", periods, blocker, funded.get("initial_cash")),
        "warmup_year": first, "earlier_years": list(range(first, first + 3)) if first else [],
        "follow_up_year": first + 3 if first else None,
        "rank_cases": {"expected": 32, "supplied": len(counts), "duplicates": len(cases) - len(counts)},
        "positional": _score(cases, "positional", periods, blocker, funded.get("initial_cash")),
        "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        "limitations": [
            "Only the swing comparison determines the historical result. Positional checks are descriptive.",
            "Coverage follows the supplied signal schedule. Unregistered exchange dates cannot be verified here.",
            "Simulated opening prices cannot establish auction liquidity, independent accuracy or execution.",
        ],
    }
