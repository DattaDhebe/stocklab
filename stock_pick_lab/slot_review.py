"""Evaluate just the prespecified historical shortlist comparisons on settled books."""

from collections import Counter
from fractions import Fraction

from .evidence import _require
from .horizons import HORIZONS
from .slot_screen import LISTS

_WINDOWS = (("earlier", "normal"), ("earlier", "doubled"), ("later", "normal"))


def _comparisons(pairs, horizon, review):
    samples, decisions = {}, {}
    for cohort, costs in _WINDOWS:
        key = cohort + "_" + costs
        picks = [(p, c) for p, c in pairs if c["horizon"] == horizon and c["cohort"] == cohort
                 and c["costs"] == costs and c["review"] == review and c["stop"] == "standard"
                 and c["allocation"] == "rank"]
        _require(len(picks) <= 1, "Duplicate slot comparison")
        if not picks:
            samples[key] = {"reason": "missing_scenario_or_split"}
            continue
        pair, case = picks[0]
        totals = {k: len(pair.books[k].sales) for k in LISTS}
        samples[key] = {"reason": None, "sales": totals, "due": case["due"],
                        "first_signal": case["first_signal"], "last_signal": case["last_signal"]}
        required = LISTS if key == "earlier_normal" else ("affordable",)
        if not all(case[k]["complete"] for k in required):
            samples[key]["reason"] = "incomplete_account"
        elif not all(totals[k] for k in required):
            samples[key]["reason"] = "idle_account"
        decisions[key] = pair, case
    return samples, decisions


def _assess(pairs, horizon, review):
    samples, decisions = _comparisons(pairs, horizon, review)
    controls = {"positive_net": None, "positive_expectancy": None, "profit_factor_above_1_5": None,
                "positive_without_best_listing": None}
    for name in ("original", "qualified"):
        controls["higher_net_vs_" + name] = controls["no_higher_drawdown_vs_" + name] = None
    if "earlier_normal" in decisions:
        pair, case = decisions["earlier_normal"]
        book = pair.books["affordable"]
        # Even an unfinished account can describe its completed sales, but
        # missing marks must not turn into a final net or drawdown.
        if book.sales:
            pnl = [Fraction(row["net_pnl"]) for row in book.sales]
            losses = -sum(v for v in pnl if v < 0)
            controls["positive_expectancy"] = sum(pnl) > 0
            if losses:
                controls["profit_factor_above_1_5"] = 2 * sum(v for v in pnl if v > 0) > 3 * losses
            if case["affordable"]["complete"]:
                controls["positive_net"] = book.cash > book.initial
                omitted = case["slot_sales"]["affordable"]["without_best_listing"]
                controls["positive_without_best_listing"] = omitted["positive_net"]
                for name in ("original", "qualified"):
                    comparison = case["affordable_vs_" + name]
                    if comparison is not None and pair.books[name].sales:
                        checks = comparison["checks"]
                        controls["higher_net_vs_" + name] = checks["higher_net"]
                        controls["no_higher_drawdown_vs_" + name] = checks["no_higher_drawdown"]
    for field, key in (("doubled_positive_net", "earlier_doubled"), ("follow_up_positive_net", "later_normal")):
        controls[field] = None
        if key in decisions and not samples[key]["reason"]:
            book = decisions[key][0].books["affordable"]
            controls[field] = book.cash > book.initial
    counts = Counter(controls.values())
    return {"checks": controls, "accounts": samples, "passed": counts[True], "failed": counts[False],
            "unknown": counts[None], "status": "failed" if counts[False] else
            "insufficient_evidence" if counts[None] else "met_in_sample"}


def slot_review(pairs, scenarios, split, notices):
    """Use both controls and one review schedule. Never search the grid for the best result."""
    matched = list(zip(pairs, scenarios, strict=True))
    review = "first_close" if notices else "none"
    return {
        "primary": "swing", "review": review, "split_on": split, "exploratory": True,
        **{name: _assess(matched, name, review) for name in HORIZONS},
        "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        "limitations": [
            "Only rank allocation, standard protection and the first review schedule enter the checks.",
            "Choose a split before examining results. Earlier and later signal cohorts can hold overlapping positions.",
            "Expectancy and profit factor use completed sales. Other checks need settled, active accounts.",
            "A missing loss denominator cannot establish a finite profit factor.",
            "Omitting the largest profitable listing keeps the other fills and quantities fixed.",
            "Slot marks use the last jointly valued close. Its date depends on later interruptions.",
            ("Matched cash assumes equal future receipts on identical unresolved holdings. It is a subset of partial "
             "comparisons and cannot establish a return."),
            "All scenarios reuse observed prices. No result validates a picking strategy.",
        ],
    }
