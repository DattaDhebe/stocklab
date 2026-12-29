"""Separate coverage, predictive accuracy, realized cash and funded risk."""

from collections import Counter
from copy import deepcopy

from .account_calendar import checked_calendar
from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_metrics import _advantage_bounds, _positive_bounds
from .score_ordering import compact_ordering
from .validation import _digest

_STATES = ("completed", "unfilled", "skipped", "unresolved")


class OutcomeEvidence:
    """Count outcomes before detail truncation, including the stage of each gap."""

    def __init__(self):
        self.states = Counter()
        self.before = Counter()
        self.after = Counter()
        self.unknown_stage = 0

    def add(self, sale):
        status = sale["status"]
        _require(status in _STATES, "Unknown historical order status")
        self.states[status] += 1
        if status == "unresolved":
            # A compact statistical observation can omit execution fields.
            # It cannot prove when the evidence became unavailable.
            if "entry" not in sale:
                self.unknown_stage += 1
                return
            reasons = self.before if sale["entry"] is None else self.after
            reasons[sale["reason"]] += 1

    def report(self):
        return {
            **{k: self.states[k] for k in _STATES},
            "unresolved_before_entry": self.before.total(), "unresolved_after_entry": self.after.total(),
            "unresolved_stage_unknown": self.unknown_stage,
            "missing_opening_session": self.before["missing_session"],
            "before_entry_reasons": dict(self.before), "after_entry_reasons": dict(self.after),
        }


def _counts(row, keys):
    numbers = [row[key] for key in keys]
    _require(all(type(n) is int and n >= 0 for n in numbers), "Invalid historical benchmark count")
    return sum(numbers)


def _classification(row, completed, unresolved, *, positives):
    """Reconstruct the paired confusion matrix from the existing forecast grades."""
    n = row["scored"]
    actual, calls, hits = row["actual_positives"], row["positive_calls"], row["correct_positive_calls"]
    misses, wrong = actual - hits, calls - hits
    negatives = n - actual - wrong
    _counts(row, ("actual_positives", "positive_calls", "correct_positive_calls", "correct",
                  "always_negative_correct", "prior_correct", "unresolved_positive_calls",
                  "unresolved_prior_disagreements"))
    pending = row["unresolved_predictions"]
    positive = row["unresolved_positive_calls"]
    disagreements = row["unresolved_prior_disagreements"]
    _require(_counts(row, ("scored", "abstained")) == completed
             and _counts(row, ("unresolved_predictions", "unresolved_abstentions")) == unresolved
             and max(positive, disagreements) <= pending
             and actual <= positives <= actual + row["abstained"]
             and row["always_negative_correct"] == n - actual and row["prior_correct"] <= n
             and min(misses, wrong, negatives) >= 0 and hits + negatives == row["correct"],
             "Inconsistent paired forecast totals")
    margin = row["correct"] - row["prior_correct"]
    _require(row["advantage_over_prior_pp"] == (100 * margin / n if n else None)
             and row["advantage_over_prior_bounds_pp"] == _advantage_bounds(margin, n, pending, disagreements)
             and (row["precision_bounds"], row["recall_bounds"]) == _positive_bounds(
                 hits, calls, actual, positive, pending - positive),
             "Inconsistent forecast sensitivity")
    return {
        **{key: row[key] for key in ("scored", "abstained", "unresolved_predictions", "actual_positives",
                                    "unresolved_positive_calls", "unresolved_abstentions",
                                    "unresolved_prior_disagreements", "advantage_over_prior_pp",
                                    "advantage_over_prior_bounds_pp", "precision_bounds", "recall_bounds",
                                    "positive_calls", "correct_positive_calls", "correct", "accuracy_pct",
                                    "accuracy_bounds_pct", "prior_accuracy_pct", "always_negative_accuracy_pct",
                                    "paired_advantage_pp", "paired_advantage_bounds_pp", "precision", "recall",
                                    "brier", "prior_brier", "always_negative_brier")},
        "ranking": compact_ordering(row.get("ranking"), row, positives),
        "missed_positives": misses, "false_positives": wrong, "correct_negatives": negatives,
        "always_positive_accuracy_pct": 100 * actual / n if n else None,
        "balanced_accuracy_pct": 50 * (hits / actual + negatives / (n - actual)) if 0 < actual < n else None,
    }


def _coverage(row, states, total):
    _require(_counts(row, _STATES) == total and all(row[k] == states.get(k, 0) for k in _STATES)
             and _counts(row, ("unresolved_before_entry", "unresolved_after_entry",
                               "unresolved_stage_unknown")) == row["unresolved"]
             and row["missing_opening_session"] == row["before_entry_reasons"].get("missing_session", 0),
             "Inconsistent sale coverage")
    for stage in ("before_entry", "after_entry"):
        reasons = row[stage + "_reasons"]
        _require(_counts(reasons, reasons) == row["unresolved_" + stage], "Inconsistent unresolved sale counts")


def _sale_bounds(sales, unknown):
    """Give each ungraded offer at most one additional binary outcome."""
    total = sales["completed"] + unknown

    def limits(count):
        return [100 * count / total, 100 * (count + unknown) / total] if total else None

    return {"net_win_rate_bounds_pct": limits(sales["wins"]),
            "sale_rise_rate_bounds_pct": limits(sales["sale_rises"])}


def _results(section, cost, vintage):
    window = section[vintage]
    sample = window[cost]
    sales = sample["all"]
    counts = sample["outcome_evidence"]
    _require(_counts(window, ("complete_paths", "excluded_paths")) == section["mature"],
             "Historical observations differ from mature offers")
    _coverage(counts["included"], sales["states"], window["complete_paths"])
    _coverage(counts["excluded"], sample["excluded_states"], window["excluded_paths"])
    completed = sales["completed"]
    reference = sales["benchmark"]
    _require(_counts(sales, ("wins", "losses", "breakeven")) == completed == counts["included"]["completed"]
             and _counts(sales, ("sale_rises",)) <= completed
             and _counts(reference, ("matched", "unmatched")) == completed
             and _counts(reference, ("outperformed",)) <= reference["matched"], "Inconsistent benchmark sample")
    unknown = counts["included"]["unresolved"]
    # An exit before a data gap stays excluded, even if the simulator recorded
    # a label. A wider stress case drops that label and varies it both ways.
    ungraded = unknown + counts["excluded"]["unresolved"] + counts["excluded"]["completed"]
    observed = {k: sales[k] for k in ("completed", "wins", "losses", "breakeven", "sale_rises",
                                       "net_win_rate_pct", "wilson_95_pct", "mean_net_return_pct",
                                       "mean_net_pnl", "profit_factor", "conditional_coverage_pct")}
    return {
        "complete_paths": window["complete_paths"], "excluded_paths": window["excluded_paths"], **counts,
        "sales": {**observed, **_sale_bounds(sales, unknown),
                  "sale_rise_rate_pct": 100 * sales["sale_rises"] / completed if completed else None},
        "coverage_stress": {"ungraded": ungraded, **_sale_bounds(sales, ungraded)},
        "benchmark": reference,
        "direction": _classification(sales["sale_rise_forecast"], completed, unknown, positives=sales["sale_rises"]),
        "profit": _classification(sales["profit_forecast"], completed, unknown, positives=sales["wins"]),
        "profit_by_direction": compact_ordering(sales.get("profit_by_direction"), sales["sale_rise_forecast"],
                                               sales["wins"], transfer=True),
    }


def _cases(report):
    for horizon, length in (("swing", 15), ("positional", 90)):
        section = report[horizon]
        first = section["first_per_issuer"]
        for block in (section, first):
            _require(_counts(block, ("mature", "pending", "outside_calendar")) == block["reservations"],
                     "Invalid historical reservation total")
        _require(section["horizon_sessions"] == length
                 and _counts(first, ("reservations", "overlapping")) == section["reservations"],
                 "Invalid historical window or issuer count")
        for cost in ("normal", "doubled"):
            original = _results(section, cost, "original")
            latest = _results(section, cost, "latest")
            isolated = _results(first, cost, "original")
            yield {
                "horizon": horizon, "cost": cost, "horizon_sessions": length,
                **{k: section[k] for k in ("reservations", "mature", "pending", "outside_calendar",
                                           "changed_observations", "coverage_gained", "coverage_lost")},
                "original": original, "latest": latest,
                "first_per_issuer": {
                    **{k: first[k] for k in ("reservations", "overlapping", "issuers", "mature",
                                              "pending", "outside_calendar")},
                    **{k: isolated[k] for k in ("complete_paths", "excluded_paths", "sales", "benchmark",
                                               "coverage_stress")},
                },
            }


def _extension(review):
    if review is None:
        return None
    released = review["funded"]
    extra = released["window_extension"]
    _require(released["before"] == review["before"] and released["through"] == review["through"]
             and _digest([review["before"], extra]) == released["window_extension_id"],
             "Changed swing window comparison")
    brief = {k: extra[k] for k in ("status", "common_dates", "swing_dates", "extra_dates", "first_signal",
                                   "last_common_signal", "last_swing_signal", "through", "observed_through")}
    cases = brief["scenarios"] = []
    for scenario in extra["scenarios"]:
        row = {k: scenario[k] for k in ("costs", "allocation", "stop", "review", "benchmark_return_pct",
                                        "matched_closes", "complete", "distinct_extra_sales", "shared_extra_sales")}
        for method in ("original", "confirmed"):
            row[method] = {k: scenario[method][k] for k in ("complete", "extra_offers", "extra_reserved",
                                                            "extra_sales", "net_change", "max_drawdown_change_pp")}
        cases.append(row)
    return brief


def _accounts(funded, review):
    if funded is None:
        return None
    dates = "date_controls_id" in funded
    if dates:
        from .date_controls import controls_id
        _require(controls_id(funded["scenarios"]) == funded["date_controls_id"],
                 "Changed selection date controls")
    enabled = "stop_fill_id" in funded
    if enabled:
        from .horizon_funding import _stop_fill_id
        from .stop_fill_review import checked_stop_fill_review
        _require(_stop_fill_id(funded["scenarios"]) == funded["stop_fill_id"],
                 "Changed account stop comparisons")
    cases = []
    for case in funded["scenarios"]:
        # Include every configured cohort and cost variant. Never choose the best account.
        book = case["original"]
        cases.append({
            **{k: case[k] for k in ("cohort", "horizon", "costs", "allocation", "stop", "review",
                                     "first_signal", "last_signal", "due", "benchmark_return_pct")},
            **{k: book[k] for k in ("complete", "last_valued", "reserved", "unfilled", "unresolved",
                                     "return_pct", "max_drawdown_pct", "excess_vs_benchmark_pp")},
            **{k: book["sales"][k] for k in ("completed", "wins", "wilson_95_pct", "net_pnl", "profit_factor")},
            "calendar": checked_calendar(book),
        })
        if "stop_fill_review" in case:
            _require(enabled, "Unexpected stop fill review")
            cases[-1]["stop_fill_review"] = checked_stop_fill_review(case)["original"]
        if "date_controls" in case:
            _require(dates, "Unexpected selection date controls")
            cases[-1]["date_controls"] = case["date_controls"]
    return {"comparison_id": funded["comparison_id"], "initial_cash": funded["initial_cash"],
            "split_on": funded["split_on"], "policy": "original", "cases": cases,
            "window_extension": _extension(review)}


@research_arithmetic()
def benchmark_summary(replay):
    """Return a detached view with no individual positions or variable-length event histories."""
    flags = ("verified_accuracy", "verified_forward", "automatic_promotion", "trading_authority", "grading_enabled")
    _require(isinstance(replay, dict) and replay.get("kind") == "historical_horizon_replay"
             and all(replay.get(k) is False for k in flags), "Expected an ungraded historical horizon replay")
    result = {
        "kind": "historical_benchmarks", "synthetic": replay["context"]["data_kind"] == "synthetic_or_mixed",
        **{k: replay[k] for k in ("context", "study_id", "implementation", "evidence_id", "reservation_set_id",
                                   "capital_per_listing", "currency", "costs", "planned_dates", "elapsed_dates",
                                   "recorded_dates", *flags)},
        **{k: len(replay[k]) for k in ("missed_dates", "open_dates", "empty_dates")},
        "dates_with_gaps": replay["decision_coverage"]["dates_with_gaps"],
        "cases": list(_cases(replay)), "accounts": _accounts(replay.get("funded"), replay.get("release_review")),
        "cash": None,
        "limitations": [
            "Original outcomes use evidence at the scheduled close. Later corrections remain separate.",
            "Only completed sales on complete paths enter observed rates. Pending and excluded offers stay outside.",
            ("Sales bounds vary unresolved outcomes on complete paths. Coverage stress also varies excluded "
             "completed and unresolved offers. Both omit confirmed refusals and skips."),
            "Bounds describe possible outcomes with defined rates. They are separate from confidence intervals.",
            "Price rises, positive after-cost returns and correct forecasts measure different events.",
            "Ranking compares scored sales. Within-date AUC weights each signal date with both outcomes equally.",
            "Profit by direction tests the order of rise scores against wins. It cannot estimate net profit odds.",
            "Always negative predicts no rise or no profit for each scored sale. It never simulates an order.",
            "The index uses matched windows. Independent offers can overlap and narrow win intervals.",
            "Funded results follow the original account in each scenario. Completed sales can precede a halt.",
            "Calendar years use observed closes and include partial years. Sale net is assigned on exit.",
            "The extra swing dates are a coverage check on the same history. Never pool the two schedules.",
            "Historical results cannot establish future accuracy or authorize a trade.",
        ],
    }
    if "date_controls_id" in replay.get("funded", {}):
        result["limitations"].append(
            "Date effects compare the same original offers on retained days. Within-date changes include "
            "later funding effects. Shifted schedules use retrospective quarterly counts and can overlap.")
    if "stop_fill_id" in replay.get("funded", {}):
        result["limitations"].append(
            "Stop fill comparisons replay the original account. A session low is a stress assumption. "
            "Only completed comparisons can report changes to cash or drawdown.")
    if "two_stage_cash" in replay or "participation_cash" in replay:
        from .cash_replay import cash_summary
        cash = cash_summary(replay)
        result["synthetic"] = cash["synthetic"]
        result["cash"] = {k: cash[k] for k in ("method", "review_id", "control_id", "cash_from", "release_before")}
        result["cash"]["cases"] = [
            {**{k: case[k] for k in ("horizon", "period", "cost", "scored", "scored_dates", "missing_outcome",
                                       "missing_forecast", "date_rmse", "mse_change", "passed")},
             "cash_difference_per_date": case["difference"]["cash_per_date"]}
            for case in cash["cases"]]
        result["limitations"].append("Cash errors use sized proposals. Confirmed refusals contribute zero cash.")
    return deepcopy(result)
