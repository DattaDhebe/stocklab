"""Shared-cash replay of original offers with a frozen net-profit hurdle."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from itertools import pairwise

from .arithmetic import research_arithmetic
from .coverage import decision_coverage, decision_gap
from .economics import (
    FUNDED_POLICY,
    HORIZON,
    POLICY,
    _cash_arithmetic,
    _check_fill,
    _common_horizon,
    _Portfolio,
    _terms,
)
from .evidence import EvidenceMarket, _require
from .profit_metrics import reconcile_sales, sales_report
from .replay import _matched, _path
from .validation import paired_uncertainty

_SCORES = ("profit_probability", "sale_rise_probability")
_PRIORS = ("profit_prior", "sale_rise_prior")
_BASELINES = ("original", "filtered")
_VERDICTS = ("missing_both", "missing_profit", "missing_sale_rise", "below_prior", "at_prior",
             "below_half", "profit_above_sale_rise", "kept")


def _probability(p):
    return type(p) in (int, float) and 0 <= p <= 1


def joint_verdict(profit_probability, sale_rise_probability, profit_prior) -> str:
    """Classify one original offer before sizing. Only 'kept' enters the joint account."""
    p, q = profit_probability, sale_rise_probability
    _require(_probability(profit_prior) and all(value is None or _probability(value) for value in (p, q)),
             "Expected a profit prior and two probabilities or explicit abstentions")
    if p is None:
        return "missing_both" if q is None else "missing_profit"
    if q is None:
        return "missing_sale_rise"
    if p <= profit_prior:
        return "at_prior" if p == profit_prior else "below_prior"
    if q < .5:
        return "below_half"
    return "profit_above_sale_rise" if p > q else "kept"


def _joint_offers(original, scores, prior, coverage):
    kept = []
    if scores is None:
        return kept
    for row in original:
        pair = scores[row["ticker"]]
        p, q = pair["profit_probability"], pair["sale_rise_probability"]
        verdict = joint_verdict(p, q, prior)
        coverage["verdicts"][verdict] += 1
        # These diagnostics can overlap. The verdict is one mutually exclusive outcome.
        coverage["profit_prior_ties"] += p == prior
        coverage["sale_half_ties"] += q == .5
        if p is not None and q is not None:
            coverage["equal_scores"] += p == q
            coverage["profit_above_sale_rise"] += p > q
        if verdict == "kept":
            kept.append(row)
    return kept


def _indexes(market, schedule):
    _require(isinstance(schedule, dict) and len(schedule) <= 2000,
             "Supply at most 2000 elapsed forecast dates")
    positions = {d: i for i, d in enumerate(market.sessions)}
    _require(all(type(d) is date and d in positions for d in schedule),
             "Expected a visible signal session")
    indexes = sorted(positions[d] for d in schedule)
    intervals = {j - i for i, j in pairwise(indexes)}
    _require(not intervals or intervals in ({1}, {HORIZON}), "Expected a complete one or five session schedule")
    for scores in schedule.values():
        _require(scores is None or isinstance(scores, dict), "Expected a forecast mapping or missing date")
    _require(sum(len(scores) for scores in schedule.values() if scores is not None) <= 1_200_000,
             "Too many submitted forecasts")
    return indexes


def _check_scores(scores, watch):
    if scores is None:
        return
    _require(len(scores) == len(watch) and scores.keys() == {r["ticker"] for r in watch},
             "Expected exactly the original WATCH population")
    for row in scores.values():
        _require(isinstance(row, dict) and row.keys() == set(_SCORES)
                 and all(p is None or _probability(p) for p in row.values()),
                 "Supply both forecasts as probabilities or explicit abstentions")


def _missed(book, day, period):
    """A missing reservation supplies neither a cash return nor an abstention."""
    if book.first_halt is None:
        book.first_halt = {"signal": day.isoformat(), "assessed_on": period[-1].isoformat(),
                           "reason": "missing_reservation", "unresolved": []}
    book.block = "unknown_exposure"
    book.stats.windows.append(None)
    book.stats.hit_rates.append(None)
    book._record_mark(day, period)


def _sales(rows, reference, missing):
    report = sales_report(rows, reference)
    # The original account may close a position on an unrecorded signal.
    # Retain that sale in the coverage denominator and the cash calculation.
    count = sum(day.isoformat() in missing for day, *_ in rows)
    for name in ("profit", "sale_rise"):
        report[name]["missing"] = count
        report[name]["abstained"] -= count
    return report


@_cash_arithmetic()
def _reconcile_windows(account, sales):
    """Check every account mark before using the sales to evaluate a model."""
    cash = account.initial
    wins = completed = 0
    for mark in account.marks:
        while completed < len(sales) and sales[completed][0] == mark.signal:
            profit = sales[completed][2].profit
            cash += profit
            wins += profit > 0
            completed += 1
        if ((completed, wins) != (mark.completed, mark.wins)
                or mark.cash is not None and mark.cash != cash):
            raise ValueError("Completed sales do not reconcile with the funded window")
    if completed != len(sales):
        raise ValueError("Unmatched sales cannot reconcile with the funded schedule")


@_cash_arithmetic()
def _funded_window(account, market, index, period, rows, terms, history, vintage, number):
    """Match the sale ledger to the signal, the recorded refusals and the cash return."""
    day = market.sessions[index]
    identities = [(r["ticker"], r["issuer"]) for r in rows]
    stats = account.stats
    states, reasons = stats.states.copy(), stats.reasons.copy()
    cash, block = account.cash, account.block
    abstentions = stats.abstentions + (not rows)
    fills = account.step(market, index, period, rows, terms, history, vintage)
    completed = []
    for (ticker, issuer), fill in zip(identities, fills, strict=True):
        _check_fill(fill, day, period=period, ticker=ticker, terms=terms, allow_notice=False)
        _require(fill.status == "skipped" or fill._receipt is not None,
                 "Cannot reconcile a funded execution without the original simulation record")
        if block and (fill.status, fill.reason) != ("skipped", block):
            raise ValueError("Funded offer contradicts the earlier portfolio halt")
        states[fill.status] += 1
        reasons[fill.reason] += 1
        if fill.status == "completed":
            # Even an early stop is a five-session label in this study.
            _require(fill.label_available_at == vintage.standard_decision,
                     "Expected a label at the original fifth decision")
            completed.append((issuer, fill))
    known = block != "unknown_exposure" and not states["unresolved"]
    rate = sum(f.profit > 0 for _, f in completed) / len(completed) if known and completed else None
    # Use the account's running addition order on every supported Python version.
    change = 0. if known else None
    if known:
        for _, fill in completed:
            change += float(fill.profit / cash)
    _require(len(account.marks) == len(stats.windows) == len(stats.hit_rates) == number,
             "Funded observations do not reconcile with the mature schedule")
    mark = account.marks[-1]
    _require(mark.signal == day and mark.sessions == tuple(period)
             and known == (account.block != "unknown_exposure")
             and mark.cash == (account.cash if known else None)
             and mark.wins == stats.wins and mark.completed == states["completed"]
             and mark.skipped == states["skipped"] and mark.unfilled == states["unfilled"]
             and mark.abstentions == stats.abstentions == abstentions
             and states == stats.states and reasons == stats.reasons
             and stats.windows[-1] == change and stats.hit_rates[-1] == rate,
             "Funded offers and cash returns do not reconcile with the recorded window")
    return completed


class _Case:
    def __init__(self, capital, terms, joint):
        self.terms = terms
        self.accounts = {name: _Portfolio(capital) for name in _BASELINES}
        if joint:
            self.accounts["joint"] = _Portfolio(capital)
        self.sales = {name: [] for name in self.accounts}
        self.benchmark = []

    def step(self, market, index, period, offers, scores, history, vintage, benchmark_view):
        day = market.sessions[index]
        self.benchmark.append(self.terms.benchmark_return(benchmark_view, period) if market.benchmark else None)
        for name, account in self.accounts.items():
            if name != "original" and scores is None:
                _missed(account, day, period)
                continue
            sales = _funded_window(account, market, index, period, offers[name], self.terms,
                                   history, vintage, len(self.benchmark))
            for issuer, fill in sales:
                pair = scores[fill.ticker] if scores is not None else dict.fromkeys(_SCORES)
                self.sales[name].append((day, issuer, fill, pair))

    def _compare(self, before, after, reference):
        baseline, alternative = self.accounts[before], self.accounts[after]
        common = _common_horizon(baseline, alternative, (before, after))
        count = common["common_windows"]
        reconciliation = None
        if count:
            last = baseline.marks[count - 1].signal
            prefix = [[sale for sale in self.sales[name] if sale[0] <= last] for name in (before, after)]
            reconciliation = {
                "through": common["last_common_end"], "windows": count, "complete": common["status"] == "complete",
                "bridge": reconcile_sales(*prefix, reference),
            }
        return {"common_horizon": common, "reconciliation": reconciliation}

    def report(self, reference, missing):
        for name, account in self.accounts.items():
            _reconcile_windows(account, self.sales[name])
        original, filtered = self.accounts["original"], self.accounts["filtered"]
        cash = [0.0] * len(self.benchmark)
        paired = {"filtered_vs_original": paired_uncertainty(filtered.stats.windows, original.stats.windows)}
        for name in _BASELINES:
            account = self.accounts[name]
            paired[name + "_vs_cash"] = paired_uncertainty(account.stats.windows, cash)
            paired[name + "_vs_benchmark"] = paired_uncertainty(account.stats.windows, self.benchmark)
        filtered_report = filtered.report()
        if missing:
            filtered_report["selection_frequency_pct"] = None
        return {
            **self.terms.report(), "original": original.report(), "filtered": filtered_report,
            "benchmark": _path(self.benchmark), "cash": _path(cash), "paired": paired,
            **self._compare("original", "filtered", reference),
            "sales": {name: _sales(self.sales[name], reference, missing) for name in _BASELINES},
        }

    def joint_report(self, reference, missing):
        joint = self.accounts["joint"]
        account = joint.report()
        if missing:
            account["selection_frequency_pct"] = None
        windows = joint.stats.windows
        result = {
            "account": account, "sales": _sales(self.sales["joint"], reference, missing),
            "paired_vs_cash": paired_uncertainty(windows, [0.] * len(windows)),
            "paired_vs_benchmark": paired_uncertainty(windows, self.benchmark),
        }
        for name in _BASELINES:
            baseline = self.accounts[name].stats.windows
            result["vs_" + name] = {
                **self._compare(name, "joint", reference),
                "matched": _matched(windows, baseline), "paired": paired_uncertainty(windows, baseline),
            }
        return result


def _joint_study(cases, reports, coverage, counts, priors, missed, blockers):
    issues = list(blockers)
    coverage.update(original_offers=counts["original_offers"], missing_offers=counts["missing_offers"],
                    survivors=coverage["verdicts"]["kept"])
    result = {
        "rule": "profit_probability > profit_prior and sale_rise_probability >= 0.5 "
                "and profit_probability <= sale_rise_probability",
        "coverage": coverage, "blocked_by": issues,
        "scope": "A separate third account uses both frozen forecasts on the original three offers. "
                 "The profit-only rule remains the filtered baseline.",
        "verified_accuracy": False, "verified_forward": False, "automatic_promotion": False,
        "limitations": [
            "Experimental exclusion only. Dividends can support a profit without a rise in sale price.",
            "Verdicts cover recorded original offers on mature disjoint dates. Boundary counts can overlap.",
            "Both comparisons subtract the named baseline from the joint account. Each uses its own common end.",
            "In each reconciliation bridge, original means the named baseline and filtered means joint.",
        ],
    }
    for cost, case in cases.items():
        outcome = case.joint_report(priors, missed) if reports[cost] is not None else None
        result[cost] = outcome
        for name in _BASELINES:
            if outcome and outcome["vs_" + name]["common_horizon"]["status"] != "complete":
                issues.append(f"incomplete_{cost}_joint_vs_{name}")
    return result


@research_arithmetic()
def audit_funding(market: EvidenceMarket, schedule: dict, *, capital, reference: dict,
                  open_dates=frozenset(), joint: bool = False) -> dict:
    """Replay caller-verified reservations, anchored on the first scheduled signal."""
    _require(type(joint) is bool, "Expected a boolean joint study flag")
    _require(isinstance(market, EvidenceMarket) and market.sessions[-1] == market.as_of
             and market.evidence.cutoff == market.evidence.standard_decision,
             "Use the configured decision on a completed session")
    _require(isinstance(reference, dict) and all(_probability(reference.get(k)) for k in _PRIORS),
             "Supply the two frozen training rates")
    priors = {k: reference[k] for k in _PRIORS}
    market = market.reproject()
    indexes = _indexes(market, schedule)
    _require(isinstance(open_dates, (set, frozenset)) and
             all(type(d) is date and d == market.as_of and d in schedule and schedule[d] is None
                 for d in open_dates), "Only the pending current reservation can be open")
    opened = {day.isoformat() for day in open_dates}
    terms = _terms(market, None, capital)
    cases = {"normal": _Case(capital, terms, joint), "doubled": _Case(capital, replace(terms, multiple=2), joint)}
    joint_counts = {"verdicts": dict.fromkeys(_VERDICTS, 0), "profit_prior_ties": 0, "sale_half_ties": 0,
                    "equal_scores": 0, "profit_above_sale_rise": 0}
    dates, pending, missing, missed, gaps = [], [], [], [], []
    counts = dict.fromkeys(("original_offers", "filtered_offers", "abstained", "at_or_below_prior",
                            "missing_offers"), 0)
    reservations = []
    next_signal = 0
    for i in indexes:
        day = market.sessions[i]
        scores = schedule[day]
        if scores is None and day not in open_dates:
            missing.append(day.isoformat())
        if scores is None and i < next_signal:
            continue
        rows = market.candidates(i)
        watch = [r for r in rows if r["status"] == "WATCH"]
        _check_scores(scores, watch)
        if i < next_signal:
            continue
        next_signal = i + HORIZON
        dates.append(day.isoformat())
        original = watch[:3]
        if gap := decision_gap(market, i, rows, len(original) if scores is not None else None):
            gaps.append(gap)
        if next_signal >= len(market.sessions):
            pending.append(day.isoformat())
            continue
        counts["original_offers"] += len(original)
        filtered = []
        if scores is None:
            missed.append(day.isoformat())
            counts["missing_offers"] += len(original)
        else:
            for row in original:
                p = scores[row["ticker"]]["profit_probability"]
                if p is None:
                    counts["abstained"] += 1
                elif p > priors["profit_prior"]:
                    filtered.append(row)
                else:
                    counts["at_or_below_prior"] += 1
        counts["filtered_offers"] += len(filtered)
        offers = {"original": original, "filtered": filtered}
        if joint:
            offers["joint"] = _joint_offers(original, scores, priors["profit_prior"], joint_counts)
        if terms.bps is not None:
            # Keep at most three pairs per disjoint signal. No outcome should
            # be seen before the final eligible forecast has been frozen.
            frozen = None if scores is None else {r["ticker"]: dict(scores[r["ticker"]]) for r in original}
            reservations.append((i, offers, frozen))

    for i, offers, scores in reservations:
        period = market.sessions[i + 1:i + HORIZON + 1]
        history, vintage = market.signal_series(i), market.at(i + HORIZON)
        # Freeze the comparator at the same decision as each funded account.
        benchmark_view = vintage.market(market.min_turnover, selector=market.selector)
        for case in cases.values():
            case.step(market, i, period, offers, scores, history, vintage, benchmark_view)

    mature = len(dates) - len(pending)
    blockers = []
    if not mature:
        blockers.append("no_mature_windows")
    if terms.bps is None:
        blockers.append("missing_cost_assumptions")
    reports = {}
    missed_set = set(missed)
    for name, case in cases.items():
        case.terms.check(market, None, capital)
        reports[name] = case.report(priors, missed_set) if not blockers else None
    if missed:
        blockers.append("missing_mature_reservation")
    if gaps:
        blockers.append("incomplete_decision_coverage")
    for name, report in reports.items():
        if report is None:
            continue
        if report["common_horizon"]["status"] != "complete":
            blockers.append(f"incomplete_{name}_funding")
        if report["benchmark"]["total_return_pct"] is None:
            blockers.append(f"incomplete_{name}_benchmark")
    result = {
        "kind": "funded_profit_hurdle", "policy": POLICY, "funding": FUNDED_POLICY,
        "rule": "profit_probability > profit_prior", "reference": priors, "horizon_sessions": HORIZON,
        "capital": capital, "currency": market.evidence.currency, "blocked_by": blockers,
        "coverage": {
            "scheduled": len(indexes), "overlapping": len(indexes) - len(dates), "disjoint": len(dates),
            "mature": mature, "pending": len(pending), "disjoint_dates": dates, "pending_dates": pending,
            "pending_scheduled": sum(i + HORIZON >= len(market.sessions) for i in indexes),
            "open_dates": sorted(opened),
            "missing_dates": missing, "missing_mature_dates": missed, **counts,
        },
        "decision_coverage": decision_coverage(len(dates), gaps, open_dates=opened), **reports,
        "verified_accuracy": False, "verified_forward": False, "automatic_promotion": False,
        "warnings": [
            "Offer counts cover mature disjoint windows. All accounts retain original rank order.",
            "Original offers are reconstructed from dated evidence, including days without forecasts.",
            "Classifier coverage counts all completed sales, including missing reservations.",
            "Only net-profit scores filter the profit-only account. No selection uses later outcomes.",
            "Sales describe completed fills. Reconciliation ends at the last jointly valued window.",
            "These hypothetical window-end values can miss intraperiod drawdowns.",
        ],
    }
    if joint:
        result["joint"] = _joint_study(cases, reports, joint_counts, counts, priors, missed_set, blockers)
    return result
