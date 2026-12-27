"""Compare original funded offers with two hypothetical issuer review schedules."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from .arithmetic import research_arithmetic
from .coverage import decision_coverage, decision_gap
from .economics import (
    FUNDED_POLICY,
    HORIZON,
    _common_horizon,
    _mature_sessions,
    _Portfolio,
    _terms,
)
from .evidence import EvidenceMarket, _clock, _day, _label, _require
from .sectors import identity_changes
from .validation import _digest, _read, paired_uncertainty

_VERSION = "issuer-notice-study-v1"
_DELAYS = ("first_close", "second_close")


def _retained_dates(days, sessions, changes):
    """Suspend an active warning on dispute. Readmit it only at a valid close."""
    retained, skipped = [], 0
    active = False
    for day in days:
        session = sessions[day]
        if bisect_right(changes, session.close) % 2:
            active = False
            skipped += 1
        elif active or session.valid_at(session.close):
            active = True
            retained.append(day)
    return retained, skipped


def _schedule(market, path):
    source = _read(path)
    view = market.evidence
    keys = {"format", "exchange", "source_id", "calendar_id", "notices"}
    _require(isinstance(source, dict) and set(source) == keys and type(source["format"]) is int
             and source["format"] == 1 and isinstance(source["notices"], list),
             "Expected a version 1 notice list")
    for name in ("exchange", "source_id", "calendar_id"):
        _require(source[name] == view._source.profile[name], "Notice list does not match evidence")

    days = market.sessions
    sessions = view._source.calendar
    closes = [sessions[day].close for day in days]
    mappings = defaultdict(list)
    for ticker, issuer, known, start, end, *_ in view._listings:
        mappings[ticker].append((issuer, known, start, end))
    reviews = defaultdict(list)
    for record in view._source.sector_reviews:
        if record.reviewed_at <= view.cutoff:
            reviews[record.ticker].append(record)
    timelines = {}
    active = {name: defaultdict(set) for name in _DELAYS}
    items = {}
    fields = {"id", "ticker", "issuer", "published_at", "received_at", "through"}
    budget = 1_000_000
    for row in source["notices"]:
        received = _clock(row["received_at"])
        if received > view.cutoff:
            continue
        _require(len(items) < 10000, "Choose at most 10000 notices")
        _require(isinstance(row, dict) and set(row) == fields, "Invalid notice fields")
        published = _clock(row["published_at"])
        _require(published <= received, "Notice receipt precedes publication")
        identity = _label(row["id"])
        _require(identity not in items, "Duplicate notice ID")
        ticker, issuer = row["ticker"], _label(row["issuer"])
        local = published.astimezone(view._source.zone).date()
        end = _day(row["through"])
        matches = [m for m in mappings[ticker] if m[2] <= end and m[3] >= local]
        _require(len(matches) == 1 and matches[0][0] == issuer,
                 "Notice must identify an unambiguous listing and issuer")
        _, known, listed, last = matches[0]
        _require(max(days[0], listed) <= local <= end <= last,
                 "Notice interval outside supplied listing history")
        assignment = ticker, issuer, listed, last
        if assignment not in timelines:
            timelines[assignment] = identity_changes(reviews[ticker], issuer, listed, last, view._source.zone)
        changes = timelines[assignment]
        # The publication day never counts, even for an early morning announcement.
        start = bisect_right(days, local)
        available = bisect_left(closes, max(received, known))
        stop = bisect_right(days, end)
        item = dict(row)
        for lag, name in enumerate(_DELAYS):
            first = max(available, start + lag)
            while first < stop and not sessions[days[first]].valid_at(closes[first]):
                first += 1
            item[name] = None
            if first < stop:
                budget -= stop - first
                _require(budget >= 0, "Too many scheduled notice dates")
                # Recheck the issuer before carrying a warning forward. A
                # dispute on a later close cannot alter an earlier decision.
                applicable = days[first:stop]
                if changes:
                    applicable, skipped = _retained_dates(applicable, sessions, changes)
                    if skipped:
                        item.setdefault("identity_conflicts", {})[name] = skipped
                if applicable:
                    item[name] = applicable[0].isoformat()
                    active[name][ticker, issuer].update(applicable)
        items[identity] = item
    return [items[key] for key in sorted(items)], active


class _Arm:
    def __init__(self, capital, active):
        self.book = _Portfolio(capital)
        self.active = active
        self.flagged = self.withdrawn = self.exit_attempts = 0
        self.effects = []

    def step(self, market, i, period, offers, terms, signals, vintage):
        day = market.sessions[i]
        self.flagged += sum(day in self.active.get((r["ticker"], r["issuer"]), ()) for r in offers)
        fills = self.book.step(market, i, period, offers, terms, signals, vintage, notices=self.active)
        for fill in fills:
            if fill.reason == "issuer_notice":
                self.withdrawn += 1
                self.effects.append(day)
            elif fill.notice_reviewed_on is not None:
                self.exit_attempts += 1
                self.effects.append(fill.notice_reviewed_on)

    def report(self, control, offers):
        trial = self.book.report()
        original = control.report()
        _require(trial["selected"] == original["selected"] == offers, "Changed offer count")
        settled = trial["ending_cash"] is not None and original["ending_cash"] is not None
        if not self.effects:
            _require(trial == original, "Changed account without an effective notice")
        return {
            "flagged_offers": self.flagged, "withdrawn": self.withdrawn,
            "retained_offers": offers - self.withdrawn,
            "first_review_effect": min(self.effects).isoformat() if self.effects else None,
            "exit_attempts": self.exit_attempts, "account": trial,
            "completed_after_review": original["ending_cash"] is None and trial["ending_cash"] is not None,
            "lost_coverage": original["ending_cash"] is not None and trial["ending_cash"] is None,
            "net_difference": float(self.book.cash - control.cash) if settled else None,
            "common_horizon": _common_horizon(control, self.book, ("control", "review")),
            "paired": paired_uncertainty(self.book.stats.windows, control.stats.windows) if settled else None,
        }


@research_arithmetic()
def review_notices(market: EvidenceMarket, notices: Path, cost_bps: float | None = None,
                   capital: float = 100000.0) -> dict:
    """Keep all three original offers. Change their treatment only at or after a review."""
    _require(isinstance(market, EvidenceMarket), "Use dated evidence for issuer notices")
    market = market.reproject()
    days = _mature_sessions(market)
    _require(days and days[-1] == market.as_of
             and market.evidence.cutoff == market.evidence.standard_decision <= datetime.now(UTC),
             "Use the configured decision on a completed session")
    if market.cost_bps is None and cost_bps is None:
        raise ValueError("Specify local costs for a funded notice comparison")
    terms = _terms(market, cost_bps, capital)
    try:
        schedule, active = _schedule(market, Path(notices))
    except (TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        raise ValueError("Malformed notice fields") from None
    signals = range(market.lookback - 1, len(days) - HORIZON, HORIZON)
    _require(len(signals) <= 10000, "Choose at most 10000 windows")
    controls, branches, prices = {}, {}, {}
    for cost, multiple in (("normal", 1), ("doubled", 2)):
        controls[cost] = _Portfolio(capital)
        branches[cost] = {k: _Arm(capital, active[k]) for k in _DELAYS}
        prices[cost] = replace(terms, multiple=multiple)
    eligible = offers = abstentions = 0
    log, gaps = [], []
    for i in signals:
        rows = market.candidates(i)
        watch = [row for row in rows if row["status"] == "WATCH"]
        selected = watch[:3]
        if gap := decision_gap(market, i, rows, len(selected)):
            gaps.append(gap)
        eligible += len(watch)
        offers += len(selected)
        abstentions += not selected
        log.append([days[i].isoformat(), [[r["ticker"], r["issuer"]] for r in selected]])
        period = days[i + 1:i + HORIZON + 1]
        series, vintage = market.signal_series(i), market.at(i + HORIZON)
        for cost, control in controls.items():
            args = (market, i, period, selected, prices[cost], series, vintage)
            control.step(*args)
            for arm in branches[cost].values():
                arm.step(*args)
    scenarios = {}
    for cost, control in controls.items():
        prices[cost].check(market, cost_bps, capital)
        cases = {k: branch.report(control, offers) for k, branch in branches[cost].items()}
        scenarios[cost] = {**prices[cost].report(), "control": control.report(), **cases}
    context = market.context()
    offer_id = _digest(log)
    return {
        "version": _VERSION, "kind": "hypothetical_review_timing", "funding": FUNDED_POLICY,
        "context": context, "schedule": schedule, "offer_id": offer_id,
        "study_id": _digest([_VERSION, FUNDED_POLICY, HORIZON, context, offer_id,
                             schedule, float(capital), terms.report()]),
        "windows": len(signals), "eligible": eligible, "offers": offers, "abstentions": abstentions,
        "decision_coverage": decision_coverage(len(signals), gaps),
        "common_horizon": _common_horizon(controls["normal"], controls["doubled"]),
        "first_signal": log[0][0] if log else None,
        "last_window_end": days[signals[-1] + HORIZON].isoformat() if log else None,
        "verified_accuracy": False, "verified_forward": False, **scenarios,
        "warnings": [
            "Review times are hypothetical. The notice inventory and receipt claims are unverified.",
            "Inspect decision_coverage. Missing data can leave cash on a signal date.",
            "Each arm uses the same original offers. Earlier exits cannot establish missing control prices.",
            "Only compare settled paths. Drawdown uses window ends and can miss larger intraperiod losses.",
        ],
    }
