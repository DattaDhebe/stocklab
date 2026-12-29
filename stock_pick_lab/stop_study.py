"""A fixed annual comparison of stop distance and six closing-price measurements."""

from __future__ import annotations

import hashlib
from collections import Counter
from datetime import UTC, date, datetime
from fractions import Fraction
from itertools import groupby
from pathlib import Path

from .arithmetic import research_arithmetic
from .coverage import decision_coverage, decision_gap
from .economics import (
    HORIZON,
    _check_fill,
    _common_horizon,
    _decimal,
    _fill,
    _Portfolio,
    _size,
    _terms,
)
from .evidence import EvidenceMarket, _day, _require
from .funding import _reconcile_windows, joint_verdict
from .profit_metrics import sales_report
from .replay import _path
from .research import stop_distance
from .snapshot import _encode
from .stable_input import publish_new, read_snapshot
from .stop_attribution import attribute_accounts
from .stop_metrics import stop_scores
from .stop_model import fit_pair, predict_pair, support
from .stop_reference import matched_scores, reference_control
from .study import _STUDY_LIMIT, _hex, _load_plan, _plan, _plan_bytes
from .validation import _digest, paired_uncertainty

_POLICY = "annual-stop-distance-v1"
_MODELS = ("control", "with_stop")
_BUCKETS = ("top_1", "top_3", "eligible_pool")
_LIMIT = 200_000


def _inputs(row):
    distance = stop_distance(row)
    if distance is None:
        return None
    f, price = row["features"], row["close"]
    momentum = f["volatility_adjusted_momentum"]
    if momentum is None:
        return None
    values = ((price / f["sma_200"] - 1) / .25, (price / f["sma_50"] - 1) / .10,
              f["momentum_63_pct"] / 20, f["log_volatility_20_pct"] / 2.5,
              f["drawdown_from_63_high_pct"] / 10, momentum / 2)
    return (*(max(-4., min(4., v)) for v in values), distance["capped_input"])


def _annual_plan(market, windows, holdout_start, capital, reference_id=None, reference_set_id=None):
    plan = _plan(market, windows, capital)
    if reference_id is not None:
        _hex(reference_id, 64)
        plan["reference_id"] = reference_id
    if reference_set_id is not None:
        _require(reference_id is not None, "A reservation set requires its forecast plan")
        _hex(reference_set_id, 64)
        plan["reference_set_id"] = reference_set_id
    first = _day(plan["first_signal"])
    last = list(market.evidence._source.calendar)[len(market.sessions) + (windows - 1) * HORIZON]
    _require(first.year == market.as_of.year + 1,
             "Use the last supplied session of the preceding year")
    _require(type(holdout_start) is date and _day(plan["last_exit"]) < holdout_start,
             "Protect the holdout by ending every exit strictly before it")
    return {**plan, "experiment": _POLICY, "year": first.year, "last_signal_year": last.year,
            "holdout_start": holdout_start.isoformat(),
            "primary_metric": "sale_rise_brier_per_completed_sale", "cadence": HORIZON,
            "ridge": 25, "conditional_profit": True, "gate": "top-three-above-prior-sale-half-ordered-v1"}


def prepare_stops(market: EvidenceMarket, output: Path, windows: int, holdout_start: date,
                  capital=100000.0, *, reference_book: Path | None = None, reference_id: str | None = None,
                  reference_set_id: str | None = None) -> dict:
    """Freeze the original base evidence, policy and forward calendar. Do no fitting."""
    _require(isinstance(market, EvidenceMarket), "Supply a dated evidence file")
    market = market.reproject()
    plan = _annual_plan(market, windows, holdout_start, capital, reference_id, reference_set_id)
    sources = market._publication_inputs()
    if reference_book is not None and reference_id is not None:
        from .forecasts import _PLAN

        _, receipt = read_snapshot(Path(reference_book) / _PLAN, _STUDY_LIMIT)
        _require(receipt.sha256 == reference_id, "Changed stop study reference plan")
        sources += (receipt,)
    reference_control(market, plan, reference_book)
    raw = _plan_bytes(plan, output)
    publish_new(output, raw, sources)
    return {"plan": plan, "study_id": hashlib.sha256(raw).hexdigest(), "registered": False}


def _open(market, path, study_id):
    plan, digest = _load_plan(path)
    _require(digest == study_id and plan.get("experiment") == _POLICY, "Use the original stop study and its ID")
    _require(isinstance(market, EvidenceMarket), "Supply a dated evidence file")
    market = market.reproject()
    _require(market.as_of == market.sessions[-1]
             and market.evidence.cutoff == market.evidence.standard_decision
             and market.evidence.cutoff <= datetime.now(UTC), "Use a completed, standard session decision")
    try:
        holdout = _day(plan["holdout_start"])
        _require(_day(plan["through"]) <= market.as_of < holdout, "Review date outside study or in holdout")
        position = market.sessions.index(_day(plan["through"]))
        base = market.at(position).market(market.min_turnover, selector=market.selector)
        expected = _annual_plan(base, plan["windows"], holdout, plan["settings"]["capital"],
                                plan.get("reference_id"), plan.get("reference_set_id"))
        _require(_encode(plan) == _encode(expected), "Study settings, training inputs or calendar changed")
        return plan, base, market
    except (KeyError, IndexError, TypeError, AttributeError, OverflowError):
        raise ValueError("Malformed stop study") from None


def _window(market, index, terms, budget, counts, gaps, model=None):
    """Freeze every eligible row and both scores before reading any execution data."""
    signal = market.sessions[index]
    dates = market.sessions[index + 1:index + HORIZON + 1]
    candidates = market.candidates(index)
    watch = [r for r in candidates if r["status"] == "WATCH"]
    # Training resumes from the date count. Advance it only after every fill checks out.
    window = Counter(dates=1, candidates=len(candidates), rejected=len(candidates) - len(watch), eligible=len(watch))
    _require(counts["eligible"] + len(watch) <= _LIMIT, "Expected at most 200000 eligible rows per partition")
    gap = decision_gap(market, index, candidates, min(3, len(watch)))
    history = market.signal_series(index) if model is not None else None
    frozen = []
    for row in watch:
        features = _inputs(row)
        scores = predict_pair(model, features) if model is not None and features is not None else None
        plan = _size(market, row, signal, terms, budget)
        frozen.append((row, features, scores, plan))
    vintage = market.at(index + HORIZON)
    observations = []
    for row, features, scores, plan in frozen:
        fill = _fill(market, plan, signal, dates, terms, vintage=vintage)
        _check_fill(fill, signal, period=dates, ticker=row["ticker"], terms=terms, allow_notice=False)
        window[fill.status] += 1
        if features is None:
            window["feature_abstentions"] += 1
        if fill.status == "completed":
            _require(fill.label_available_at is not None and fill.label_available_at <= vintage.cutoff,
                     "Sale label not available at the fifth decision")
            if features is None:
                window["completed_without_features"] += 1
        observations.append((row, features, scores, fill))
    counts.update(window)
    if gap:
        gaps.append(gap)
    return observations, history, vintage


def _coverage(counts, gaps):
    keys = ("dates", "candidates", "rejected", "eligible", "feature_abstentions", "completed_without_features",
            "unfilled", "skipped", "unresolved", "completed")
    return {**{key: counts[key] for key in keys}, "decisions": decision_coverage(counts["dates"], gaps)}


class _History:
    """Append matured signal dates once. Never replace a previous year's labels."""

    def __init__(self):
        self.counts = Counter()
        self.gaps = []
        self.records = []

    def extend(self, base, capital):
        terms, budget = _terms(base, None, capital), _decimal(capital) / 10
        start = base.lookback - 1 + self.counts["dates"] * HORIZON
        # Even a same-day stop is unknown to the fit until the complete window ends.
        purged = []
        for i in range(start, len(base.sessions), HORIZON):
            if i + HORIZON >= len(base.sessions):
                purged.append(base.sessions[i].isoformat())
                continue
            observations, _, _ = _window(base, i, terms, budget, self.counts, self.gaps)
            for _, features, _, fill in observations:
                if fill.status == "completed" and features is not None:
                    self.records.append((base.sessions[i], features, fill.sale_above_entry, fill.profit > 0))
        review = support(self.records)
        blocks = list(review["blocked_by"])
        if self.counts["unresolved"]:
            blocks.append("unresolved_training_sales")
        if self.gaps:
            blocks.append("incomplete_training_decisions")
        terms.check(base, None, capital)
        return {"support": review, "coverage": _coverage(self.counts, self.gaps.copy()),
                "through": base.as_of.isoformat(), "input_id": base.evidence.input_id,
                "purged_dates": purged, "blocked_by": blocks}


def _prior(records):
    groups = [list(rows) for _, rows in groupby(records, key=lambda row: row[0])]
    return {key: float(sum(Fraction(sum(row[index] for row in g), len(g)) for g in groups) / len(groups))
            for key, index in (("profit_probability", 3), ("sale_rise_probability", 2))}


class _Accounts:
    def __init__(self, terms, capital, recorded):
        self.terms = terms
        self.books = {k: _Portfolio(capital) for k in ("original", *_MODELS)}
        self.recorded = recorded
        if recorded:
            self.books["recorded"] = _Portfolio(capital)
        self.sales = {k: [] for k in self.books}
        self.benchmark = []

    def step(self, market, index, offers, history, vintage, benchmark):
        period = market.sessions[index + 1:index + HORIZON + 1]
        self.benchmark.append(self.terms.benchmark_return(benchmark, period))
        for name, account in self.books.items():
            pairs = offers[name]
            rows = [row for row, _ in pairs]
            fills = account.step(market, index, period, rows, self.terms, history, vintage)
            for (row, pair), fill in zip(pairs, fills, strict=True):
                if fill.status == "completed":
                    self.sales[name].append((market.sessions[index], row["issuer"], fill, pair))

    def _attribute(self, before, after):
        return attribute_accounts(self.books[before], self.books[after], self.sales[before], self.sales[after])

    def report(self, prior, cost):
        reference = {"profit_prior": prior["profit_probability"], "sale_rise_prior": prior["sale_rise_probability"]}
        result = {"costs": self.terms.report(), "fixed_reference": reference, "benchmark": _path(self.benchmark),
                  "cash": _path([0.] * len(self.benchmark))}
        for name, account in self.books.items():
            _reconcile_windows(account, self.sales[name])
            ref = self.recorded.report["reference"] if name == "recorded" else reference
            result[name] = {"account": account.report(), "sales": sales_report(self.sales[name], ref)}
            series = account.stats.windows
            result[name]["vs_benchmark"] = paired_uncertainty(series, self.benchmark)
            result[name]["vs_cash"] = paired_uncertainty(series, [0.] * len(series))
            if name != "original":
                result[name]["vs_original"] = _common_horizon(self.books["original"], account, ("original", name))
        result["with_stop_vs_control"] = _common_horizon(self.books["control"], self.books["with_stop"], _MODELS)
        result["attribution"] = self._attribute("control", "with_stop")
        if self.recorded:
            self.recorded.compare(cost, result)
            for name in _MODELS:
                result[name]["vs_recorded"] = self._attribute("recorded", name)
                result[name]["vs_recorded"]["paired"] = paired_uncertainty(
                    self.books[name].stats.windows, self.books["recorded"].stats.windows)
        result["paired"] = paired_uncertainty(self.books["with_stop"].stats.windows,
                                              self.books["control"].stats.windows)
        return result


def _evaluate(market, start, windows, capital, recorded=None):
    training, annual = _History(), {}
    counts, gaps = Counter(), []
    accounts = {cost: _Accounts(_terms(market, None, capital, mult), capital, recorded)
                for cost, mult in (("normal", 1), ("doubled", 2))}
    pairs = {group: [] for group in _BUCKETS}
    matched = {group: [] for group in _BUCKETS}
    states = {group: Counter() for group in _BUCKETS}
    verdicts = {name: Counter() for name in _MODELS}
    signals = []
    first_prior = initial = None
    schedule = range(start, start + windows * HORIZON, HORIZON)
    for year, dates in groupby(schedule, key=lambda i: market.sessions[i].year):
        # A window can cross January. Fit strictly before the first session of
        # this calendar year, even if its first scheduled signal is later.
        cutoff = next(i for i, day in enumerate(market.sessions) if day.year == year) - 1
        base = market.at(cutoff).market(market.min_turnover, selector=market.selector)
        training_report = training.extend(base, capital)
        if initial is None:
            initial = training_report
        entry = annual[str(year)] = {"training": training_report}
        if training_report["blocked_by"]:
            return {"status": "insufficient_evidence", "blocked_by": training_report["blocked_by"],
                    "annual": annual, "training": initial}
        model = fit_pair(training.records)
        prior = _prior(training.records)
        entry["prior"] = prior
        if first_prior is None:
            first_prior = prior
        offset, first = len(pairs["top_3"]), len(signals)
        for i in dates:
            observations, history, vintage = _window(market, i, accounts["normal"].terms, _decimal(capital) / 10,
                                                      counts, gaps, model)
            day = market.sessions[i]
            offers = {name: [] for name in accounts["normal"].books}
            previous = recorded.schedule[day] if recorded else None
            signals.append([day.isoformat(), [[r["ticker"], r["issuer"], scores] for r, _, scores, _ in observations]])
            for rank, (row, _, scores, fill) in enumerate(observations, 1):
                earlier = previous[row["ticker"]] if recorded else None
                for group, limit in zip(_BUCKETS, (1, 3, _LIMIT), strict=True):
                    if rank <= limit:
                        states[group][fill.status] += 1
                        if scores is not None and fill.status == "completed":
                            outcome = day, fill.sale_above_entry, fill.profit > 0
                            predictions = {**scores, "prior": prior}
                            pairs[group].append((*outcome, predictions))
                            if earlier is not None and None not in earlier.values():
                                matched[group].append((*outcome, {**predictions, "recorded": earlier}))
                if rank <= 3:
                    offers["original"].append((row, dict.fromkeys(prior)))
                    if recorded:
                        hurdle = recorded.report["reference"]["profit_prior"]
                        if joint_verdict(**earlier, profit_prior=hurdle) == "kept":
                            offers["recorded"].append((row, earlier))
                    for name in _MODELS:
                        pair = scores[name] if scores else dict.fromkeys(prior)
                        verdict = joint_verdict(**pair, profit_prior=prior["profit_probability"])
                        verdicts[name][verdict] += 1
                        if verdict == "kept":
                            offers[name].append((row, pair))
            benchmark = vintage.market(market.min_turnover, selector=market.selector)
            for accounts_at_cost in accounts.values():
                accounts_at_cost.step(market, i, offers, history, vintage, benchmark)
        entry.update(windows=len(signals) - first, forecast_id=_digest(signals[first:]),
                     top_3=stop_scores(pairs["top_3"][offset:]))
    results = {}
    for key, rows in pairs.items():
        ledger = states[key]
        results[key] = {**stop_scores(rows), "offered": ledger.total(),
                        "completed_without_scores": ledger["completed"] - len(rows),
                        **{k: ledger[k] for k in ("completed", "unresolved", "skipped", "unfilled")}}
    funded = {}
    for cost, case in accounts.items():
        case.terms.check(market, None, capital)
        funded[cost] = case.report(first_prior, cost)
    if recorded:
        recorded.report.update(reproduced=True, comparison={
            key: matched_scores(matched[key], len(pairs[key])) for key in _BUCKETS})
    return {"comparison": results, "coverage": _coverage(counts, gaps), "annual": annual, "training": initial,
            "verdicts": {k: dict(v) for k, v in verdicts.items()}, "forecast_id": _digest(signals), "funded": funded}


@research_arithmetic()
def review_stops(market: EvidenceMarket, study: Path, study_id: str, *, reference_book: Path | None = None) -> dict:
    """Fit only a supported pre-test cohort, then report aggregate diagnostics without exporting predictions."""
    plan, base, market = _open(market, study, study_id)
    capital = plan["settings"]["capital"]
    result = {"kind": "stop_distance_study", "study_id": study_id, "year": plan["year"],
              "last_signal_year": plan["last_signal_year"],
              "implementation": plan["implementation"], "training_input_id": plan["base_input_id"],
              "first_signal": plan["first_signal"], "last_exit": plan["last_exit"],
              "planned_windows": plan["windows"], "holdout_start": plan["holdout_start"],
              "context": market.context(), "primary": "top_3.sale_rise.with_stop_minus_control.brier",
              "training": None, "comparison": None, "funded": None, "probability_available": False,
              "automatic_promotion": False, "verified_accuracy": False, "verified_forward": False,
              "calibration_verified": False, "holdout_evaluated": False, "registration_witnessed": False,
              "limitations": [
                  "Historical five-session experiment with fixed thresholds and uncalibrated models.",
                  "Negative Brier differences favor the added input. Account outcomes use different denominators.",
                  "A dividend can produce a net win without a higher sale. Inspect outcomes outside the model.",
                  "Training expands at each January boundary. Earlier test sales can enter later fits after maturity.",
                  "Matched reference rates update annually. Funded sales use the initial rates as fixed comparisons.",
                  "Block intervals require at least 80 paired dates, beyond a single signal year.",
                  "Local evidence and study dates cannot prove independent data, completeness or timing.",
              ]}
    if market.as_of < _day(plan["last_exit"]):
        reference_control(base, plan, reference_book)
        return {**result, "status": "pending", "blocked_by": ["study_in_progress"]}
    # Reproject both partitions. Later prices and corrections must not repair earlier outcomes.
    end = market.sessions.index(_day(plan["last_exit"]))
    test = market.at(end).market(market.min_turnover, selector=market.selector)
    result["evaluation_input_id"] = test.evidence.input_id
    recorded = reference_control(test, plan, reference_book, inspect_scores=True)
    if recorded:
        result["recorded"] = recorded.report
        if recorded.report["missing_dates"]:
            return {**result, "status": "insufficient_evidence", "blocked_by": ["missing_recorded_forecasts"]}
    result.update(_evaluate(test, len(base.sessions), plan["windows"], capital, recorded))
    if result["comparison"] is None:
        return result
    blocked = []
    if result["coverage"]["unresolved"]:
        blocked.append("unresolved_test_sales")
    if result["coverage"]["decisions"]["dates_with_gaps"]:
        blocked.append("incomplete_test_decisions")
    if not result["comparison"]["top_3"]["sales"]:
        blocked.append("no_matched_top_three_sales")
    if recorded and not recorded.report["comparison"]["top_3"]["sales"]:
        blocked.append("no_matched_recorded_sales")
    if result["comparison"]["eligible_pool"]["wins_without_rise"]:
        blocked.append("win_without_rise")
    for name, case in result["funded"].items():
        if case["benchmark"]["total_return_pct"] is None:
            blocked.append(f"incomplete_{name}_benchmark")
        if any(case[k]["account"]["ending_cash"] is None for k in ("original", *_MODELS, "recorded") if k in case):
            blocked.append(f"incomplete_{name}_account")
    return {**result, "status": "diagnostic_only", "blocked_by": blocked}
