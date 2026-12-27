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
    _common_horizon,
    _Portfolio,
    _terms,
)
from .evidence import EvidenceMarket, _require
from .profit_metrics import reconcile_sales, sales_report
from .replay import _path
from .validation import paired_uncertainty

_SCORES = ("profit_probability", "sale_rise_probability")
_PRIORS = ("profit_prior", "sale_rise_prior")


def _probability(p):
    return type(p) in (int, float) and 0 <= p <= 1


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
    _require(scores.keys() == {r["ticker"] for r in watch}, "Expected exactly the original WATCH population")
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


class _Case:
    def __init__(self, capital, terms):
        self.terms = terms
        self.accounts = {name: _Portfolio(capital) for name in ("original", "filtered")}
        self.sales = {name: [] for name in self.accounts}
        self.benchmark = []

    def step(self, market, index, period, offers, scores, history, vintage, benchmark_view):
        day = market.sessions[index]
        self.benchmark.append(self.terms.benchmark_return(benchmark_view, period) if market.benchmark else None)
        for name, account in self.accounts.items():
            if name == "filtered" and scores is None:
                _missed(account, day, period)
                continue
            rows = offers[name]
            fills = account.step(market, index, period, rows, self.terms, history, vintage)
            for row, fill in zip(rows, fills, strict=True):
                if fill.status == "completed":
                    pair = dict(scores[row["ticker"]]) if scores is not None else dict.fromkeys(_SCORES)
                    self.sales[name].append((day, row["issuer"], fill, pair))

    def report(self, reference, missing):
        original, filtered = self.accounts["original"], self.accounts["filtered"]
        common = _common_horizon(original, filtered, ("original", "filtered"))
        count = common["common_windows"]
        reconciliation = None
        if count:
            last = original.marks[count - 1].signal
            prefix = {name: [sale for sale in sales if sale[0] <= last] for name, sales in self.sales.items()}
            reconciliation = {
                "through": common["last_common_end"], "windows": count, "complete": common["status"] == "complete",
                "bridge": reconcile_sales(prefix["original"], prefix["filtered"], reference),
            }
        cash = [0.0] * len(self.benchmark)
        paired = {"filtered_vs_original": paired_uncertainty(filtered.stats.windows, original.stats.windows)}
        for name, account in self.accounts.items():
            paired[name + "_vs_cash"] = paired_uncertainty(account.stats.windows, cash)
            paired[name + "_vs_benchmark"] = paired_uncertainty(account.stats.windows, self.benchmark)
        filtered_report = filtered.report()
        if missing:
            filtered_report["selection_frequency_pct"] = None
        return {
            **self.terms.report(), "original": original.report(), "filtered": filtered_report,
            "benchmark": _path(self.benchmark), "cash": _path(cash), "paired": paired,
            "common_horizon": common, "reconciliation": reconciliation,
            "sales": {name: _sales(rows, reference, missing) for name, rows in self.sales.items()},
        }


@research_arithmetic()
def audit_funding(market: EvidenceMarket, schedule: dict, *, capital, reference: dict,
                  open_dates=frozenset()) -> dict:
    """Replay caller-verified reservations, anchored on the first scheduled signal."""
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
    cases = {"normal": _Case(capital, terms), "doubled": _Case(capital, replace(terms, multiple=2))}
    dates, pending, missing, missed, gaps = [], [], [], [], []
    counts = dict.fromkeys(("original_offers", "filtered_offers", "abstained", "at_or_below_prior",
                            "missing_offers"), 0)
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
        if terms.bps is None:
            continue
        offers = {"original": original, "filtered": filtered}
        period = market.sessions[i + 1:next_signal + 1]
        history, vintage = market.signal_series(i), market.at(next_signal)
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
    return {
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
            "Offer counts cover mature disjoint windows. Both accounts retain original rank order.",
            "Original offers are reconstructed from dated evidence, including days without forecasts.",
            "Classifier coverage counts all completed sales, including missing reservations.",
            "Only net-profit scores filter offers. Sale direction and later outcomes never select stocks.",
            "Sales describe completed fills. Reconciliation ends at the last jointly valued window.",
            "These hypothetical window-end values can miss intraperiod drawdowns.",
        ],
    }
