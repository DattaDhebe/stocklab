"""Paired error statistics and fixed historical checks for the gross return correction."""

from collections import Counter
from copy import deepcopy
from datetime import date
from decimal import Decimal, localcontext

from .arithmetic import research_arithmetic
from .evidence import _require
from .feedback_review import _both, _comparison_gaps, _summary
from .horizon_metrics import _ratio
from .opening_review import _book, _periods

_STATES = ("completed", "unfilled", "skipped", "unresolved")
_COUNTS = ("offers", "abstained", "completed_without_model", "adjusted", *_STATES)
_DELTA = "corrected_minus_original"


def _value(x):
    return type(x) is Decimal and x.is_finite() and x.adjusted() <= 308 and x.as_tuple().exponent >= -1300


class _Errors:
    def __init__(self):
        self.total = self.squared = self.absolute = self.signed = Decimal(0)

    def add(self, forecast, actual):
        error = forecast - actual
        self.total += forecast
        self.squared += error * error
        self.absolute += abs(error)
        self.signed += error

    def report(self, n):
        return {"mean": _ratio(self.total, n), "mse": _ratio(self.squared, n),
                "mae": _ratio(self.absolute, n), "bias": _ratio(self.signed, n)}


class _Group:
    def __init__(self):
        self.raw, self.scored = Counter(), Counter()
        self.adjusted = 0
        self.actual = Decimal(0)
        self.before, self.after = _Errors(), _Errors()

    def add(self, original, corrected, actual, status, active):
        self.raw[status] += 1
        if original is None:
            return
        self.scored[status] += 1
        if status == "completed":
            self.adjusted += active
            self.actual += actual
            self.before.add(original, actual)
            self.after.add(corrected, actual)

    def report(self):
        n = self.scored["completed"]
        before, after = self.before, self.after
        delta = after.squared - before.squared
        return {
            "offers": self.raw.total(), "raw_statuses": {s: self.raw[s] for s in _STATES},
            "abstained": self.raw.total() - self.scored.total(), "completed_without_model": self.raw["completed"] - n,
            **{s: self.scored[s] for s in _STATES}, "adjusted": self.adjusted,
            "actual_mean": _ratio(self.actual, n), "original": before.report(n), "corrected": after.report(n),
            _DELTA: {
                "mse": _ratio(delta, n), "mae": _ratio(after.absolute - before.absolute, n),
                "bias": _ratio(after.signed - before.signed, n),
                "lower_mse": delta < 0 if self.adjusted else None,
                "no_higher_mse": delta <= 0 if self.adjusted else None,
            },
        }


class GrossSample:
    """Score the same offers for both forecasts, including unchanged fallbacks.

    Return inputs and errors are fractions. Bias is forecast minus realization.
    Only a completed pair contributes to the means. The subsets can overlap.
    """

    def __init__(self):
        self._groups = {k: _Group() for k in ("all", "annual_positive", "joint_positive", "active")}

    @research_arithmetic()
    def add(self, original, corrected, actual, *, positive, joint, active, status):
        _require(type(status) is str and status in _STATES and all(type(v) is bool for v in (positive, joint, active))
                 and (not joint or positive), "Invalid gross forecast group or sale status")
        if original is None:
            _require(corrected is None and not (positive or active), "Invalid gross abstention")
        else:
            _require(_value(original) and _value(corrected) and (active or original == corrected),
                     "Expected matched gross estimates and unchanged inactive forecasts")
        if status == "completed":
            _require(_value(actual) and actual >= -1, "Expected the completed gross return")
        else:
            _require(actual is None, "No gross return before a completed sale")
        # Up to 1,300 fractional places and 309 whole digits, squared, with
        # headroom for summation. Preserve cancellation before any float output.
        with localcontext(prec=3300):
            self._groups["all"].add(original, corrected, actual, status, active)
            for name, included in (("annual_positive", positive), ("joint_positive", joint), ("active", active)):
                if included:
                    self._groups[name].add(original, corrected, actual, status, active)

    @research_arithmetic()
    def report(self):
        with localcontext(prec=3300):
            return {name: group.report() for name, group in self._groups.items()}


def _supported(row):
    raw = row.get("raw_statuses", {})
    if (not isinstance(raw, dict) or any(type(row.get(k)) is not int or row[k] < 0 for k in _COUNTS)
            or any(type(raw.get(s)) is not int or raw[s] < row[s] for s in _STATES)):
        return False
    return (0 < row["adjusted"] <= row["completed"]
            and sum(raw[s] for s in _STATES) == row["offers"]
            and sum(row[s] for s in _STATES) + row["abstained"] == row["offers"]
            and row["completed_without_model"] == raw["completed"] - row["completed"])


def _forecast(comparison, period, years, group):
    pooled = comparison.get(period, {}).get("normal", {}).get(group, {})
    annual = comparison.get("by_signal_year", {})
    rows = {str(y): annual.get(str(y), {}).get("normal", {}).get(group, {}) for y in years}
    supported = bool(rows) and all(_supported(r) for r in (pooled, *rows.values()))
    if supported:
        supported = (all(sum(r[k] for r in rows.values()) == pooled[k] for k in _COUNTS)
                     and all(sum(r["raw_statuses"][s] for r in rows.values()) == pooled["raw_statuses"][s]
                             for s in _STATES))
    summary = {k: deepcopy(pooled.get(k)) for k in (*_COUNTS, _DELTA)}
    summary.update(completed_by_year={k: row.get("completed", 0) for k, row in rows.items()},
                   adjusted_by_year={k: row.get("adjusted", 0) for k, row in rows.items()}, supported=supported)
    delta = pooled.get(_DELTA)
    return summary, delta if supported and isinstance(delta, dict) else {}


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
    for side in ("spaced", "gross_fit"):
        sales = _book(case, side)
        if not sales or not sales["completed"]:
            return {}, dict(summary, reason="unfinished_or_no_sales")
        summary[side + "_sales"] = sales["completed"]
    change = case.get("gross_fit_vs_spaced")
    if not isinstance(change, dict) or not isinstance(change.get("checks"), dict):
        return {}, dict(summary, reason="missing_pair")
    checks = {k: v for k, v in change["checks"].items() if type(v) is bool}
    if case["gross_fit"]["sales"].get("losses") == 0:
        checks["profit_factor_above_1_5"] = None
    return checks, dict(summary, reason=None)


def gross_review(report, *, schedule=None):
    """Read fixed, unrounded decisions for swing forecasts and the paired funded accounts."""
    data = report["swing"]["gross_correction"]
    if not isinstance(schedule, (list, tuple)) or any(type(d) is not date for d in schedule):
        schedule = ()
    blockers = _comparison_gaps(report, data, schedule)
    isolated, checks = {}, {}
    for period, years in (("main", data["main_years"]), ("follow_up", [data["follow_up_year"]])):
        groups = isolated[period] = {}
        for group, flag, suffix in (("all", "lower_mse", "lower_mse"),
                                    ("annual_positive", "no_higher_mse", "annual_positive_no_higher_mse")):
            groups[group], delta = _forecast(data["comparison"], period, years, group)
            checks[period + "_" + suffix] = delta.get(flag)

    funding = report.get("funded") or {}
    _, periods, blocker = _periods(funding, schedule)
    if "different_or_missing_signal_years" in blockers:
        blocker = "different_or_missing_signal_years"
    accounts = {}
    main, accounts["earlier_normal"] = _account(funding, periods, blocker, "earlier", "normal")
    stress, accounts["earlier_doubled"] = _account(funding, periods, blocker, "earlier", "doubled")
    later, accounts["later_normal"] = _account(funding, periods, blocker, "later", "normal")
    checks.update(higher_positive_net=_both(main.get("positive_net"), main.get("higher_net")),
                  no_higher_drawdown=main.get("no_higher_drawdown"), positive_expectancy=main.get("positive_expectancy"),
                  profit_factor_above_1_5=main.get("profit_factor_above_1_5"),
                  doubled_positive_net=stress.get("positive_net"), follow_up_positive_net=later.get("positive_net"))
    if blockers:
        checks = {k: False if v is False else None for k, v in checks.items()}
    return {
        **_summary(data, checks, isolated, accounts, [
            "Historical diagnostic only. The funded control uses the spaced forecast.",
            "Paired errors use completed sales. Each tested year needs active corrections on completed sales.",
            "Unresolved outcomes and shared market shocks can change interpretation. Independent evaluation is required.",
        ]),
        "scheduled_signal_years": sorted({d.year for d in schedule}), "blocked_by": blockers,
    }
