"""Fixed, descriptive comparison of positive-call feedback against the unmodified refit."""

from copy import deepcopy


def _annual_funding(report, first, schedule):
    """Both cohorts must agree with the same planned boundary, even during a partial follow-up."""
    funded = report.get("funded", {})
    split = funded.get("split_on")
    if not split or not first:
        return {}
    if schedule is None:
        return funded if split == f"{first + 3:04}-01-01" else {}
    if any((day.isoformat() < split) != (day.year < first + 3) for day in schedule):
        return {}
    return funded


def _sample(period):
    return period.get("normal", {}).get("annual_positive", {})


def _isolated(comparison, period, years):
    sample = _sample(comparison[period])
    annual = comparison["by_signal_year"]
    counts = {str(y): _sample(annual.get(str(y), {})).get("completed", 0) for y in years}
    supported = (all(counts.values()) and sum(counts.values()) == sample.get("completed")
                 and sample.get("adjusted", 0) > 0)
    summary = {key: deepcopy(sample.get(key)) for key in
               ("completed", "adjusted", "unresolved", "unfilled", "skipped", "feedback_minus_refit")}
    summary.update(completed_by_year=counts, supported=supported)
    return summary, sample.get("feedback_minus_refit", {}) if supported else {}


def _funded(funding, cohort, costs, start, end):
    """Never choose among duplicates, substitute a control or use an unfinished account."""
    cases = [row for row in funding.get("scenarios", [])
             if row["cohort"] == cohort and row["costs"] == costs and row["horizon"] == "swing"
             and row["allocation"] == "rank" and row["stop"] == "standard" and row["review"] == "first_close"]
    if not funding.get("notice_input_supplied") or not funding.get("split_on") or len(cases) != 1:
        return {}, {"reason": "missing_or_ambiguous_scenario"}
    case = cases[0]
    span = {"first_signal": case["first_signal"], "last_signal": case["last_signal"]}
    if case["first_signal"][:4] != str(start) or case["last_signal"][:4] != str(end):
        return {}, dict(span, reason="different_signal_years")
    for name in ("refit", "feedback"):
        book = case.get(name, {})
        span[name + "_sales"] = book.get("sales", {}).get("completed", 0)
        if not book.get("complete") or book.get("halt") or not span[name + "_sales"]:
            return {}, dict(span, reason="unfinished_or_no_sales")
    checks = (case.get("feedback_vs_refit") or {}).get("checks", {})
    return checks, dict(span, reason=None if checks else "missing_pair")


def _both(left, right):
    if left is False or right is False:
        return False
    return True if left is True and right is True else None


def decision_review(report, *, schedule=None):
    """Read full-precision verdicts, never re-grade differences rounded for display."""
    data = report["swing"]["positive_feedback"]
    first, last = data["warmup_year"], data["follow_up_year"]
    comparison, funding = data["comparison"], _annual_funding(report, first, schedule)
    isolated, accounts, checks = {}, {}, {}
    for name, years in (("main", data["main_years"]), ("follow_up", [last])):
        isolated[name], delta = _isolated(comparison, name, years)
        for key in ("lower_profit_brier", "no_higher_sale_rise_brier"):
            checks[name + "_" + key] = delta.get(key)
    end = first + 2 if first else None
    primary, accounts["earlier_normal"] = _funded(funding, "earlier", "normal", first, end)
    stress, accounts["earlier_doubled"] = _funded(funding, "earlier", "doubled", first, end)
    later, accounts["later_normal"] = _funded(funding, "later", "normal", last, last)
    checks.update(
        higher_positive_net=_both(primary.get("positive_net"), primary.get("higher_net")),
        positive_expectancy=primary.get("positive_expectancy"),
        profit_factor_above_1_5=primary.get("profit_factor_above_1_5"),
        no_higher_drawdown=primary.get("no_higher_drawdown"),
        doubled_positive_net=stress.get("positive_net"), follow_up_positive_net=later.get("positive_net"),
    )
    checks = {k: v if type(v) is bool else None for k, v in checks.items()}
    failed, unknown = sum(v is False for v in checks.values()), sum(v is None for v in checks.values())
    return {
        "status": "failed" if failed else "insufficient_evidence" if unknown else "met_in_sample",
        "horizon": "swing", "warmup_year": first, "main_years": data["main_years"], "follow_up_year": last,
        "checks": checks, "failed": failed, "unknown": unknown, "passed": len(checks) - failed - unknown,
        "isolated": isolated, "accounts": accounts,
        "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        "limitations": [
            "Development comparison on annual positives. Months, issuers and overlapping sales can be dependent.",
            "Inspect unresolved outcome bounds and same-purchase comparisons before interpreting a difference.",
            "A missing check cannot pass. Even ten passes require independent evaluation.",
        ],
    }
