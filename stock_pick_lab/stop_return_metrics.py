"""Matched gross price errors and predeclared checks for a stop-based correction."""

from copy import deepcopy
from datetime import date

from .evidence import _require
from .feedback_review import _both, _comparison_gaps, _summary
from .gross_metrics import GrossSample, _forecast, _value
from .opening_review import _book, _conflicts, _periods

_CONTROLS = ("spaced", "gross_fit")
_SHARED = ("positive_net", "positive_expectancy", "profit_factor_above_1_5")


class StopSample:
    """Compare the stop correction with both earlier estimates on identical sales.

    Inputs are fractional Decimal returns. The annual vote defines the positive
    subset. All three estimates must agree while the corrections are inactive.
    """

    def __init__(self):
        self._annual = GrossSample()
        self._percentage = GrossSample()

    def add(self, original, percentage, corrected, actual, *, positive, joint, active, status):
        # Validate the additional control before either pair accumulates a row.
        if original is None:
            _require(percentage is None, "Both controls must abstain together")
        else:
            _require(_value(original) and _value(percentage) and (active or percentage == original),
                     "Expected a matched percentage estimate or an unchanged fallback")
        flags = {"positive": positive, "joint": joint, "active": active, "status": status}
        self._annual.add(original, corrected, actual, **flags)
        self._percentage.add(percentage, corrected, actual, **flags)

    def report(self):
        groups = self._annual.report()
        for name, pair in self._percentage.report().items():
            groups[name].update(percentage=pair["original"],
                                corrected_minus_percentage=pair["corrected_minus_original"])
        return groups


def _isolated(data, checks):
    comparison = data["comparison"]
    isolated = {}
    for period, years in (("main", data["main_years"]), ("follow_up", [data["follow_up_year"]])):
        groups = isolated[period] = {}
        for group, flag, suffix in (("all", "lower_mse", "lower_mse"),
                                    ("annual_positive", "no_higher_mse", "annual_positive_no_higher_mse")):
            summary, original = _forecast(comparison, period, years, group)
            pooled = comparison.get(period, {}).get("normal", {}).get(group, {})
            percentage = pooled.get("corrected_minus_percentage")
            summary["corrected_minus_percentage"] = deepcopy(percentage)
            groups[group] = summary
            prefix = f"{period}_{suffix}_vs_"
            checks[prefix + "original"] = original.get(flag)
            checks[prefix + "percentage"] = (
                percentage.get(flag) if summary["supported"] and isinstance(percentage, dict) else None
            )
    return isolated


def _account(funding, periods, blocker, cohort, costs):
    if blocker:
        return {}, {"reason": blocker}
    fixed = {"cohort": cohort, "costs": costs, "horizon": "swing", "allocation": "rank",
             "stop": "standard", "review": "first_close"}
    cases = [case for case in funding.get("scenarios", []) if isinstance(case, dict)
             and all(case.get(k) == v for k, v in fixed.items())]
    if len(cases) != 1:
        return {}, {"reason": "missing_or_ambiguous_scenario"}
    case, days = cases[0], periods[cohort]
    summary = {"first_signal": str(days[0]), "last_signal": str(days[-1]), "planned_dates": len(days)}
    if type(case.get("planned_dates")) is not int or any(case.get(k) != v for k, v in summary.items()):
        return {}, dict(summary, reason="different_signal_schedule")
    for name in (*_CONTROLS, "stop_fit"):
        sales = _book(case, name)
        if sales is None:
            return {}, dict(summary, reason="unfinished_or_missing_account")
        summary[name + "_sales"] = sales["completed"]

    pairs = {}
    for control in _CONTROLS:
        change = case.get("stop_fit_vs_" + control)
        if not isinstance(change, dict) or not isinstance(change.get("checks"), dict):
            return {}, dict(summary, reason="missing_pair")
        flags = {k: v for k, v in change["checks"].items() if type(v) is bool}
        # A rounded tie is inconclusive. An opposite ordering rules out the
        # supplied comparison even when its unrounded flags claim a pass.
        books = {"refit": case[control], "capped": case["stop_fit"]}
        if _conflicts(books, funding.get("initial_cash"), flags):
            return {}, dict(summary, reason="inconsistent_comparison")
        pairs[control] = flags

    # The same stop account supplies each absolute test, independently of
    # either control. Never select the more favourable of conflicting flags.
    left, right = (pairs[name] for name in _CONTROLS)
    result = {k: left.get(k) if left.get(k) is right.get(k) else None for k in _SHARED}
    sales = case["stop_fit"]["sales"]
    if not sales["completed"]:
        # A settled idle account cannot have positive net profit. Require the
        # exact cash verdict from each pair before counting a failure.
        if result["positive_net"] is not False:
            return {}, dict(summary, reason="missing_or_inconsistent_cash_result")
        result["positive_expectancy"] = None
    if not sales.get("losses"):
        result["profit_factor_above_1_5"] = None
    for name, flags in pairs.items():
        result["higher_positive_net_vs_" + name] = _both(result["positive_net"], flags.get("higher_net"))
        result["no_higher_drawdown_vs_" + name] = flags.get("no_higher_drawdown")
    return result, dict(summary, reason=None)


def stop_review(report, *, schedule=None):
    """Read the fixed swing comparison using the original registered signals."""
    data = report["swing"]["stop_correction"]
    if not isinstance(schedule, (list, tuple)) or any(type(d) is not date for d in schedule):
        schedule = ()
    blockers = _comparison_gaps(report, data, schedule)
    checks = {}
    isolated = _isolated(data, checks)
    funding = report.get("funded") or {}
    _, periods, blocker = _periods(funding, schedule)
    if "different_or_missing_signal_years" in blockers:
        blocker = "different_or_missing_signal_years"
    accounts = {}
    main, accounts["earlier_normal"] = _account(funding, periods, blocker, "earlier", "normal")
    stress, accounts["earlier_doubled"] = _account(funding, periods, blocker, "earlier", "doubled")
    later, accounts["later_normal"] = _account(funding, periods, blocker, "later", "normal")
    for prefix in ("higher_positive_net_vs_", "no_higher_drawdown_vs_"):
        for control in _CONTROLS:
            checks[prefix + control] = main.get(prefix + control)
    checks.update(positive_expectancy=main.get("positive_expectancy"),
                  profit_factor_above_1_5=main.get("profit_factor_above_1_5"),
                  doubled_positive_net=stress.get("positive_net"), follow_up_positive_net=later.get("positive_net"))
    if blockers:
        checks = {k: False if v is False else None for k, v in checks.items()}
    return {
        **_summary(data, checks, isolated, accounts, [
            "Historical diagnostic against the original and percentage forecasts. Independent evaluation is required.",
            "Errors use paired completed sales. Each tested year needs active corrections on completed sales.",
            "Overlapping exposures and unresolved sales may affect the comparison.",
        ]),
        "scheduled_signal_years": sorted({d.year for d in schedule}), "blocked_by": blockers,
    }
