"""Fixed historical comparisons of probability corrections against the unmodified refit."""

from copy import deepcopy
from datetime import date
from itertools import pairwise

_SPACED_TRIALS = ("recent", "breadth")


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
    capture = comparison[period].get("normal", {}).get("winner_capture")
    if capture is not None:
        summary["winner_capture"] = deepcopy(capture)
    return summary, sample.get("feedback_minus_refit", {}) if supported else {}


def _funded(funding, cohort, costs, start, end, *, name="feedback", schedule=None):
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
    if schedule is not None:
        days = [day for day in schedule if start <= day.year <= end]
        if (not days or type(case.get("planned_dates")) is not int or case["planned_dates"] != len(days)
                or case["first_signal"] != str(days[0]) or case["last_signal"] != str(days[-1])):
            return {}, dict(span, reason="different_signal_schedule")
    control = "spaced" if name in _SPACED_TRIALS else "refit"
    # An idle but complete trial account fails the positive-profit test
    # even when the control also had no purchases. Other checks need both.
    for side in ((name, control) if name in _SPACED_TRIALS else (control, name)):
        book = case.get(side, {})
        completed = book.get("sales", {}).get("completed", 0)
        span[side + "_sales"] = completed
        if (side in _SPACED_TRIALS and type(completed) is int and completed == 0 and "completed" in book.get("sales", {})
                and book.get("complete") is True and book.get("halt") is None
                and not any(book.get(k, 0) for k in ("pending_orders", "open_positions", "unresolved"))):
            return {"positive_net": False}, dict(span, reason="idle_account")
        if not book.get("complete") or book.get("halt") or not completed:
            return {}, dict(span, reason="unfinished_or_no_sales")
        if name in ("deviation", "spaced", *_SPACED_TRIALS) and (
            book["complete"] is not True or type(completed) is not int or completed < 0
            or any(book.get(k, 0) != 0 for k in ("pending_orders", "open_positions", "unresolved"))
        ):
            return {}, dict(span, reason="unfinished_or_no_sales")
    checks = (case.get(f"{name}_vs_{control}") or {}).get("checks", {})
    return checks, dict(span, reason=None if checks else "missing_pair")


def _both(left, right):
    if left is False or right is False:
        return False
    return True if left is True and right is True else None


def _accounts(funding, first, last, checks, *, name="feedback", schedule=None):
    accounts = {}
    end = first + 2 if first else None
    primary, accounts["earlier_normal"] = _funded(funding, "earlier", "normal", first, end,
                                                 name=name, schedule=schedule)
    stress, accounts["earlier_doubled"] = _funded(funding, "earlier", "doubled", first, end,
                                                 name=name, schedule=schedule)
    later, accounts["later_normal"] = _funded(funding, "later", "normal", last, last,
                                             name=name, schedule=schedule)
    checks.update(
        higher_positive_net=_both(primary.get("positive_net"), primary.get("higher_net")),
        positive_expectancy=primary.get("positive_expectancy"),
        profit_factor_above_1_5=primary.get("profit_factor_above_1_5"),
        no_higher_drawdown=primary.get("no_higher_drawdown"),
        doubled_positive_net=stress.get("positive_net"), follow_up_positive_net=later.get("positive_net"),
    )
    return accounts


def _summary(data, checks, isolated, accounts, limitations):
    checks = {k: v if type(v) is bool else None for k, v in checks.items()}
    failed, unknown = sum(v is False for v in checks.values()), sum(v is None for v in checks.values())
    return {
        "status": "failed" if failed else "insufficient_evidence" if unknown else "met_in_sample",
        "horizon": "swing", "warmup_year": data["warmup_year"], "main_years": list(data["main_years"]),
        "follow_up_year": data["follow_up_year"],
        "checks": checks, "failed": failed, "unknown": unknown, "passed": len(checks) - failed - unknown,
        "isolated": isolated, "accounts": accounts,
        "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        "limitations": limitations,
    }


def decision_review(report, *, schedule=None):
    """Read full-precision verdicts, never re-grade differences rounded for display."""
    data = report["swing"]["positive_feedback"]
    first, last = data["warmup_year"], data["follow_up_year"]
    comparison, funding = data["comparison"], _annual_funding(report, first, schedule)
    isolated, checks = {}, {}
    for name, years in (("main", data["main_years"]), ("follow_up", [last])):
        isolated[name], delta = _isolated(comparison, name, years)
        for key in ("lower_profit_brier", "no_higher_sale_rise_brier"):
            checks[name + "_" + key] = delta.get(key)
    accounts = _accounts(funding, first, last, checks)
    return _summary(data, checks, isolated, accounts, [
        "Development comparison on annual positives. Months, issuers and overlapping sales can be dependent.",
        "Winner capture describes which separately simulated net gains passed confirmation. It adds no verdict.",
        "Inspect unresolved outcome bounds and same-purchase comparisons before interpreting a difference.",
        "A missing check cannot pass. Even ten passes require independent evaluation.",
    ])


def _comparison_sample(comparison, period, years, group, name):
    """A pooled gain cannot fill in a year with no adjusted, settled predictions."""
    sample = comparison.get(period, {}).get("normal", {}).get(group, {})
    annual = comparison.get("by_signal_year", {})
    rows = {str(y): annual.get(str(y), {}).get("normal", {}).get(group, {}) for y in years}
    fields = ("completed", "adjusted", "unresolved", "unfilled", "skipped")
    supported = bool(rows)
    for item in (sample, *rows.values()):
        if (type(item.get("completed")) is not int or type(item.get("adjusted")) is not int
                or not 0 < item["adjusted"] <= item["completed"]):
            supported = False
    for field in fields:
        values = [row.get(field, 0) for row in rows.values()]
        if (any(type(n) is not int or n < 0 for n in values)
                or type(sample.get(field, 0)) is not int or sum(values) != sample.get(field, 0)):
            supported = False
    delta = name + ("_minus_spaced" if name in _SPACED_TRIALS else "_minus_refit")
    summary = {key: deepcopy(sample.get(key)) for key in (*fields, delta)}
    summary.update(completed_by_year={year: row.get("completed", 0) for year, row in rows.items()},
                   adjusted_by_year={year: row.get("adjusted", 0) for year, row in rows.items()},
                   supported=supported)
    return summary, (sample.get(delta) or {}) if supported else {}


def _comparison_gaps(report, data, schedule):
    first = data["warmup_year"]
    blocked = []
    if (not schedule or any(a >= b for a, b in pairwise(schedule))
            or type(first) is not int or {day.year for day in schedule} != set(range(first, first + 4))
            or list(data["main_years"]) != [first + 1, first + 2] or data["follow_up_year"] != first + 3):
        blocked.append("different_or_missing_signal_years")
    swing = report["swing"]
    for source, key in ((report, "planned_dates"), (report, "elapsed_dates"), (report, "recorded_dates"),
                        (swing, "elapsed_recorded_dates"), (data, "signal_dates")):
        if key in source and (type(source[key]) is not int or source[key] != len(schedule)):
            blocked.append(key + "_mismatch")
    for key in ("missed_dates", "open_dates", "pending", "outside_calendar"):
        if (report if key.endswith("_dates") else swing).get(key):
            blocked.append(key)
    coverage = report.get("decision_coverage", {})
    if coverage.get("dates_with_gaps") or coverage.get("gaps"):
        blocked.append("decision_gaps")
    return blocked


def deviation_review(report, *, schedule=None):
    """Review the predeclared swing test. Only full-precision normal-cost Brier flags enter it."""
    return _review_comparison(report, schedule, "forecast_deviation", "deviation", "Historical diagnostic only.")


def spacing_review(report, *, schedule=None):
    """Use the original refit as the control. Delay attribution cannot rescue a failed comparison."""
    return _review_comparison(report, schedule, "training_spacing", "spaced",
                              "Training spacing is a historical diagnostic. The delayed account explains "
                              "activation timing and has no vote in the fixed checks.")


def recency_review(report, *, schedule=None):
    """Compare date weights with identical activation, scoring and issuer spacing."""
    return _review_comparison(report, schedule, "recency", "recent",
                              "The historical recency comparison changes only the date weights.")


def breadth_review(report, *, schedule=None):
    """Compare one extra prior-session breadth term against the spaced correction."""
    return _review_comparison(report, schedule, "breadth_gap", "breadth",
                              "This historical comparison changes only the prior participation term.")


def _review_comparison(report, schedule, section, name, scope):
    data = report["swing"][section]
    first, last = data["warmup_year"], data["follow_up_year"]
    if not isinstance(schedule, (list, tuple)) or any(type(day) is not date for day in schedule):
        schedule = ()
    blockers = _comparison_gaps(report, data, schedule)
    isolated, checks = {}, {}
    for period, years in (("main", data["main_years"]), ("follow_up", [last])):
        groups = isolated[period] = {}
        groups["all"], overall = _comparison_sample(data["comparison"], period, years, "all", name)
        groups["annual_positive"], positive = _comparison_sample(data["comparison"], period, years,
                                                                 "annual_positive", name)
        for key in ("lower_profit_brier", "no_higher_sale_rise_brier"):
            checks[period + "_" + key] = overall.get(key)
        checks[period + "_annual_positive_no_higher_profit_brier"] = positive.get("no_higher_profit_brier")
    split = report.get("funded", {}).get("split_on")
    try:
        valid_split = str(date.fromisoformat(split)) == split
    except (TypeError, ValueError):
        valid_split = False
    funding = (_annual_funding(report, first, schedule)
               if valid_split and "different_or_missing_signal_years" not in blockers else {})
    accounts = _accounts(funding, first, last, checks, name=name, schedule=schedule)
    if blockers:
        # Incomplete follow-up can withhold a pass but never erase a measured failure.
        checks = {key: False if flag is False else None for key, flag in checks.items()}
    return {
        **_summary(data, checks, isolated, accounts, [
            scope + (" The spaced model is the control." if name in _SPACED_TRIALS else
                     " The fixed swing comparison uses the refit as its control."),
            "Review unresolved sales separately. Every tested year needs completed, adjusted forecasts.",
            "Incomplete schedules cannot pass. Even twelve passes require independent evaluation.",
        ]),
        "scheduled_signal_years": sorted({day.year for day in schedule}), "blocked_by": blockers,
    }
