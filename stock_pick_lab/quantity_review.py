"""Predefined checks for a size-dependent probability on matched swing purchases."""

from copy import deepcopy

from .feedback_review import _annual_funding, _both


def _scenario(funded, cohort, costs, first, last):
    cases = [case for case in funded.get("scenarios", [])
             if case["cohort"] == cohort and case["horizon"] == "swing" and case["costs"] == costs
             and case["allocation"] == "rank" and case["stop"] == "standard" and case["review"] == "first_close"]
    if not funded.get("notice_input_supplied") or not funded.get("split_on") or len(cases) != 1:
        return {}, {"reason": "missing_or_ambiguous_scenario"}
    case = cases[0]
    summary = {k: case[k] for k in ("first_signal", "last_signal")}
    if case["first_signal"][:4] != str(first) or case["last_signal"][:4] != str(last):
        return {}, dict(summary, reason="different_signal_years")
    for name in ("refit", "quantity"):
        book = case.get(name, {})
        summary[name + "_sales"] = book.get("sales", {}).get("completed", 0)
        if not book.get("complete") or book.get("halt") or not summary[name + "_sales"]:
            summary["reason"] = "unfinished_or_no_sales"
    if case.get("quantity", {}).get("reasons", {}).get("quantity_unavailable"):
        summary["reason"] = "unsupported_proposal"
    return case, summary


def _cash(case, summary):
    checks = (case.get("quantity_vs_refit") or {}).get("checks")
    if not checks:
        summary.setdefault("reason", "missing_comparison")
    return {} if summary.get("reason") else checks


def _brier(case, summary, initial, period, key):
    """Both predictions must cover the same completed control purchases in every required year."""
    audit = case.get("quantity_audit", {}).get("refit", {})
    data = audit.get(period, {})
    years = audit.get("by_signal_year", {})
    required = range(initial + int(period == "main"), initial + 3)
    counts = {str(y): years.get(str(y), {}).get("completed", 0) for y in required}
    n = data.get("completed", 0)
    control = case.get("refit", {})
    supported = bool(control.get("complete") and not control.get("halt")
                     and type(n) is int and n > 0 and n == data.get("scored") and data.get("unsupported") == 0
                     and all(counts.values()) and sum(counts.values()) == n
                     and (period != "all" or n == control["sales"]["completed"]))
    summary[period] = {"supported": supported, "completed_by_year": counts, "completed": n,
                       "scored": data.get("scored", 0), "unsupported": data.get("unsupported", 0),
                       "brier": deepcopy(data.get("brier"))}
    return data.get(key) if supported else None


def review_quantity(report, *, schedule=None):
    """Use exact comparison flags supplied by the accounts. Never rank or select a winning variant."""
    first = report["quantity_model"]["warmup_year"]
    funded = _annual_funding(report, first, schedule)
    accounts, checks = {}, {}
    for cost in ("normal", "doubled"):
        case, summary = _scenario(funded, "earlier", cost, first, first + 2)
        accounts["earlier_" + cost] = summary
        for period, key in (("all", "lower_brier"), ("main", "no_higher_brier")):
            checks[cost + "_" + key] = _brier(case, summary, first, period, key)
        cash = _cash(case, summary)
        keys = ("at_least_control_net", "positive_expectancy", "profit_factor_above_1_5") if cost == "normal" else ()
        if cost == "doubled":
            checks["doubled_higher_positive_net"] = _both(cash.get("positive_net"), cash.get("higher_net"))
        for key in (*keys, "no_higher_drawdown"):
            checks[cost + "_" + key] = cash.get(key)
    later, accounts["later_normal"] = _scenario(funded, "later", "normal", first + 3, first + 3)
    checks["follow_up_positive_net"] = _cash(later, accounts["later_normal"]).get("positive_net")
    checks = {key: v if type(v) is bool else None for key, v in checks.items()}
    failed = sum(v is False for v in checks.values())
    unknown = sum(v is None for v in checks.values())
    return {
        "status": "failed" if failed else "insufficient_evidence" if unknown else "met_in_sample",
        "horizon": "swing", "warmup_year": first, "main_years": [first + 1, first + 2],
        "follow_up_year": first + 3, "accounts": accounts, "checks": checks,
        "passed": len(checks) - failed - unknown, "failed": failed, "unknown": unknown,
        "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        "limitations": [
            "Development comparison. Missing purchases or unsupported estimates cannot establish improvement.",
            "Compare probability errors on refit purchases and cash effects on separately financed accounts.",
            "Repricing a fill cannot establish its affordability or execution under different costs.",
        ],
    }
