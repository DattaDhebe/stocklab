"""Read-only, five-session comparisons of externally frozen WATCH forecasts."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date
from decimal import Decimal
from math import isfinite

from .arithmetic import research_arithmetic
from .data import _identity
from .direction import _metrics
from .economics import (
    _GAP,
    HORIZON,
    POLICY,
    _decimal,
    _fill,
    _limited,
    _mature_sessions,
    _size,
    _terms,
)
from .evidence import EvidenceMarket, _require
from .replay import _wilson

_ARMS = ("calls", "rank", "trend", "momentum")
_CASES = ("normal", "doubled")
_SLOTS = 3


def _probability(value):
    _require(type(value) in (int, float) and 0 <= value <= 1, "Expected a probability in [0, 1]")


def _finite(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def freeze_shortlists(watch: list[dict], probabilities: dict[str, float | None]) -> dict[str, list[str]]:
    """Rank a complete original WATCH cross section. None is an explicit abstention."""
    _require(type(watch) is list and type(probabilities) is dict and len(watch) == len(probabilities),
             "Every WATCH row needs one probability or abstention")
    seen, scores, trend, momentum = set(), {}, {}, {}
    venue = None
    for row in watch:
        _require(isinstance(row, dict) and row.get("status") == "WATCH", "Expected WATCH rows")
        key = row.get("ticker")
        _require(type(key) is str and key.count(":") == 1 and key not in seen and key in probabilities,
                 "Duplicate or missing WATCH ticker")
        exchange, symbol = _identity(*key.split(":"))
        _require(key == f"{exchange}:{symbol}" and exchange != "INDEX" and venue in (None, exchange),
                 "Expected a single exchange and canonical tickers")
        venue = exchange
        seen.add(key)
        probability = probabilities[key]
        if probability is None:
            continue
        _probability(probability)
        features, close = row.get("features"), row.get("close")
        _require(isinstance(features, dict) and _finite(close) and close > 0, "Invalid WATCH features")
        mean, strength = features.get("sma_200"), features.get("volatility_adjusted_momentum")
        _require(_finite(mean) and mean > 0 and isfinite(close / mean), "Invalid trend reference")
        scores[key], trend[key] = probability, close / mean
        if strength is not None:
            _require(_finite(strength), "Invalid momentum reference")
            momentum[key] = strength

    def top(values):
        return sorted(values, key=lambda k: (-values[k], k))[:_SLOTS]

    ranked = top(scores)
    return {"calls": [k for k in ranked if scores[k] >= .5], "rank": ranked,
            "trend": top(trend), "momentum": top(momentum)}


def _direction(market, row, day, period, terms):
    """Observe the entire price path even when the economic position stopped earlier."""
    key = row["ticker"]
    if market.evidence.issuers.get(key) != row["issuer"]:
        return "unknown"
    try:
        if market.actions_between(key, day, period[-1]):
            return "unknown"
    except ValueError:
        return "unknown"
    bars = market.series.get(key, {})
    if any(d not in bars or bars[d].volume <= 0 for d in period):
        return "unknown"
    first = bars[period[0]]
    opening, close, stop = map(_decimal, (first.open, row["close"], row["stop"]))
    slipped = opening * (1 + terms.slip)
    if first.low == first.high or _limited(market, key, period[0], opening, slipped):
        return "unknown"
    if (opening <= stop or stop < slipped * Decimal("0.90")
            or any(abs(price - close) > close * _GAP for price in (opening, slipped))):
        return "unfilled"
    terminal = _decimal(bars[period[-1]].close)
    return "rise" if terminal > slipped else "flat" if terminal == slipped else "fall"


def _ratio(n, d):
    return n / d if d else None


class _Directions:
    def __init__(self):
        self.states = Counter()
        self.positive = 0
        self.known = []

    def add(self, probability, state):
        self.states[state] += 1
        self.positive += probability >= .5
        if state in ("rise", "flat", "fall"):
            self.known.append((probability, state == "rise"))

    def report(self, prior):
        n, unknown = len(self.known), self.states["unknown"]
        tp = sum(p >= .5 and y for p, y in self.known)
        fp = sum(p >= .5 and not y for p, y in self.known)
        fn = self.states["rise"] - tp
        tn = n - tp - fp - fn

        def constant(p):
            return {"probability": p, **_metrics([(p, y) for _, y in self.known], unknown)}

        return {
            "scored": self.states.total(), "positive_predictions": self.positive,
            "negative_predictions": self.states.total() - self.positive, "known": n,
            "unfilled": self.states["unfilled"], "unknown": unknown, "coverage": _ratio(n, n + unknown),
            "rises": self.states["rise"], "flat": self.states["flat"], "falls": self.states["fall"],
            "true_positive": tp, "false_positive": fp, "true_negative": tn, "false_negative": fn,
            "correct": tp + tn, "precision": _ratio(tp, tp + fp), "recall": _ratio(tp, tp + fn),
            **_metrics(self.known, unknown), "non_rise": constant(0),
            "prior": constant(prior) if prior is not None else None,
        }


class _Ledger:
    def __init__(self):
        self.states = Counter()
        self.gains = self.losses = self.outlay = Decimal(0)
        self.wins = self.breakeven = 0

    def add(self, fill):
        self.states[fill.status] += 1
        if fill.status == "completed":
            self.outlay += fill.outlay
            self.wins += fill.profit > 0
            self.breakeven += fill.profit == 0
            self.gains += max(0, fill.profit)
            self.losses += max(0, -fill.profit)

    @property
    def net(self):
        return self.gains - self.losses

    def counts(self, sessions):
        return {"offered": self.states.total(), "idle": _SLOTS * sessions - self.states.total(),
                **{state: self.states[state] for state in ("completed", "unfilled", "skipped", "unresolved")}}

    def report(self, sessions):
        n = self.states["completed"]
        return {
            **self.counts(sessions), "wins": self.wins, "breakeven": self.breakeven,
            "losses": n - self.wins - self.breakeven, "hit_rate": _ratio(self.wins, n),
            "wilson_95_pct": _wilson(self.wins, n), "outlay": float(self.outlay), "net": float(self.net),
            "expectancy": float(self.net / n) if n else None,
            "profit_factor": float(self.gains / self.losses) if self.losses else None,
            "mean_net_per_session": float(self.net / sessions),
        }


class _Schedule:
    def __init__(self):
        self.tally = Counter()
        self.offers = {arm: {"mature": 0, "pending": 0} for arm in _ARMS}
        self.direction = {case: {arm: _Directions() for arm in (*_ARMS, "scored")} for case in _CASES}
        self.ledgers = {case: {arm: _Ledger() for arm in _ARMS} for case in _CASES}

    def record(self, size, reservation, mature):
        state = "mature" if mature else "pending"
        count = self.tally
        count["sessions"] += 1
        count["rows"] += size
        count[state + "_sessions"] += 1
        count[state + "_rows"] += size
        if reservation is None:
            count["missed_sessions"] += 1
            count["missed_rows"] += size
            count["missed_" + state + "_sessions"] += 1
            count["missed_" + state + "_rows"] += size
            return
        count["recorded_sessions"] += 1
        count["recorded_rows"] += size
        count["empty_watch_sessions"] += size == 0
        for p in reservation["probabilities"].values():
            if p is None:
                count["abstentions"] += 1
            else:
                count["scored"] += 1
                count["positive_predictions" if p >= .5 else "negative_predictions"] += 1
        for arm, names in reservation["shortlists"].items():
            self.offers[arm][state] += len(names)

    def coverage(self):
        count = self.tally
        fields = ("sessions rows recorded_sessions recorded_rows missed_sessions missed_rows "
                  "mature_sessions mature_rows pending_sessions pending_rows missed_mature_sessions "
                  "missed_mature_rows missed_pending_sessions missed_pending_rows scored abstentions "
                  "positive_predictions negative_predictions empty_watch_sessions")
        return {**{key: count[key] for key in fields.split()},
                "session_fraction": _ratio(count["recorded_sessions"], count["sessions"]),
                "row_fraction": _ratio(count["recorded_rows"], count["rows"]),
                "complete": not count["missed_sessions"] if count["sessions"] else None}

    def report(self, prior, priced):
        count = self.tally
        mature = count["mature_sessions"]
        recorded_mature = mature - count["missed_mature_sessions"]
        blocked = []
        if not mature:
            blocked.append("no_mature_sessions")
        if count["missed_mature_sessions"]:
            blocked.append("missed_mature_session")
        if not priced:
            blocked.append("missing_cost_assumptions")
        if any(book.states["unresolved"] or book.states["skipped"]
               for cases in self.ledgers.values() for book in cases.values()):
            blocked.append("unresolved_selection")
        economics = {}
        if not blocked:
            for case, books in self.ledgers.items():
                rivals = {**books, "cash": _Ledger()}
                economics[case] = {
                    **{arm: book.report(mature) for arm, book in rivals.items()},
                    "calls_minus_per_session": {
                        k: float((books["calls"].net - book.net) / mature)
                        for k, book in rivals.items() if k != "calls"},
                }
        return {
            "coverage": self.coverage(), "offers": self.offers,
            "direction": {case: {k: scores.report(prior) for k, scores in arms.items()}
                          for case, arms in self.direction.items()},
            "execution_counts": {case: {k: book.counts(recorded_mature) for k, book in books.items()}
                                 for case, books in self.ledgers.items()},
            "economics_blocked_by": blocked, "economics": economics or None,
        }


def _grade(market, day, period, watch, reservation, cases, budget, schedules):
    view = market._outcome_market(period[-1])
    probabilities, arms = reservation["probabilities"], reservation["shortlists"]
    for row in watch:
        key = row["ticker"]
        p = probabilities[key]
        if p is None:
            continue
        chosen = [k for k, names in arms.items() if key in names]
        for case, terms in cases.items():
            price = _direction(view, row, day, period, terms)
            for schedule in schedules:
                schedule.direction[case]["scored"].add(p, price)
            if not chosen:
                continue
            plan = _size(market, row, day, terms, budget)
            fill = _fill(market, plan, day, period, terms)
            for schedule in schedules:
                for k in chosen:
                    schedule.direction[case][k].add(p, price)
                    schedule.ledgers[case][k].add(fill)


@research_arithmetic()
def audit_shortlists(market: EvidenceMarket, schedule: dict[date, dict | None], *,
                     capital=100000.0, prior: float | None = None) -> dict:
    """Grade a caller-verified complete schedule. Missing captures must be explicit."""
    _require(isinstance(market, EvidenceMarket) and type(schedule) is dict,
             "Expected dated forecast schedule")
    market = market.reproject()
    sessions = _mature_sessions(market)
    positions = {d: i for i, d in enumerate(sessions)}
    _require(all(type(d) is date and d in positions for d in schedule), "Invalid or future signal session")
    if prior is not None:
        _probability(prior)
    normal = _terms(market, None, capital)
    cases = {"normal": normal, "doubled": replace(normal, multiple=2)}
    budget = _decimal(capital) / 10
    disjoint, combined = _Schedule(), _Schedule()
    previous_end = -1
    for day in sorted(schedule):
        index = positions[day]
        # A missed, empty or stopped window occupies its full scheduled horizon.
        books = [combined]
        if index + 1 > previous_end:
            books.append(disjoint)
            previous_end = index + HORIZON
        period = sessions[index + 1:index + HORIZON + 1]
        watch = [r for r in market.candidates(index) if r["status"] == "WATCH"]
        reservation = schedule[day]
        if reservation is not None:
            _require(type(reservation) is dict and set(reservation) == {"probabilities", "shortlists"}
                     and type(reservation["shortlists"]) is dict
                     and reservation["shortlists"] == freeze_shortlists(watch, reservation["probabilities"]),
                     "Frozen shortlist or paired population changed")
        for book in books:
            book.record(len(watch), reservation, len(period) == HORIZON)
        if reservation is not None and len(period) == HORIZON:
            _grade(market, day, period, watch, reservation, cases, budget, books)
    normal.check(market, None, capital)
    return {
        "policy": POLICY, "horizon_sessions": HORIZON, "slots": _SLOTS, "threshold": .5,
        "reference_per_slot": float(budget), "currency": market.evidence.currency, "prior": prior,
        "verified_accuracy": False, "verified_forward": False,
        "reservation_coverage": combined.coverage(),
        "disjoint": disjoint.report(prior, normal.bps is not None),
        "all": combined.report(prior, normal.bps is not None),
        "warnings": [
            "Independent hypothetical allocations. No reinvestment, execution authority or verified fills.",
            "Repeated listings and overlapping observations can make Wilson intervals too narrow.",
            "Direction ignores early sales. Only completed simulated fills contribute after-cost wins.",
        ],
    }
