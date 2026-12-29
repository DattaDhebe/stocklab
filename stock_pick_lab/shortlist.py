"""Read-only, five-session comparisons of externally frozen WATCH forecasts."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date
from decimal import Decimal
from itertools import islice
from math import isfinite, ulp

from .arithmetic import research_arithmetic
from .data import _identity, _valid_ohlc, _valid_volume
from .economics import (
    _GAP,
    HORIZON,
    POLICY,
    _bar_at,
    _check_fill,
    _decimal,
    _fill,
    _limited,
    _mature_sessions,
    _signal_stop,
    _size,
    _terms,
)
from .evidence import Evidence, EvidenceMarket, _receipt_problem, _require
from .issuer_outcomes import IssuerOutcomes
from .listing_continuity import ListingContinuity
from .replay import _wilson

_ARMS = ("calls", "rank", "trend", "momentum")
_CASES = ("normal", "doubled")
_SLOTS = 3
_DIRECTIONS = ("rise", "flat", "fall", "unknown", "unfilled")


def _check_direction(state, fill=None):
    _require(type(state) is str and state in _DIRECTIONS, "Unexpected fifth-close direction")
    if fill is None or state == "unknown":
        # Missing later observations can coexist with an earlier sale.
        return
    _require(fill.reason not in ("missing_session", "invalid_volume", "invalid_ohlc")
             and (fill.entry is None if state == "unfilled"
                  else fill.reason not in ("open_gap", "slipped_gap", "entry_risk")),
             "Price direction contradicts the simulated opening or observed sessions")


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
    if isinstance(market, EvidenceMarket):
        receipts = market.evidence.received.get(key, {})
        if any(_receipt_problem(market.evidence, d, receipts.get(d)) for d in period):
            return "unknown"
    try:
        if market.actions_between(key, day, period[-1]):
            return "unknown"
    except ValueError:
        return "unknown"
    bars = market.series.get(key, {})
    path = [_bar_at(bars, key, d) for d in period]
    if any(bar is None or not _valid_ohlc(bar) or not _valid_volume(bar.volume) or not bar.volume
           for bar in path):
        return "unknown"
    first = path[0]
    opening, close = map(_decimal, (first.open, row["close"]))
    slipped = opening * (1 + terms.slip)
    stop = _signal_stop(market, row, day, slipped)
    if first.low == first.high or _limited(market, key, period[0], opening, slipped):
        return "unknown"
    if (opening <= stop or stop < slipped * Decimal("0.90")
            or any(abs(price - close) > close * _GAP for price in (opening, slipped))):
        return "unfilled"
    terminal = _decimal(path[-1].close)
    return "rise" if terminal > slipped else "flat" if terminal == slipped else "fall"


def _ratio(n, d):
    return n / d if d else None


def _direction_counts(rises, others, tp, fp, unknown):
    """Score both classes on known prices. Unknowns affect only accuracy bounds."""
    fn, tn = rises - tp, others - fp
    _require(all(type(value) is int and value >= 0 for value in (tp, fp, fn, tn, unknown)),
             "Inconsistent direction counts")
    known, correct = rises + others, tp + tn
    total = known + unknown
    recall, specificity = _ratio(tp, rises), _ratio(tn, others)
    return {
        "known": known, "correct": correct,
        "true_positive": tp, "false_positive": fp, "true_negative": tn, "false_negative": fn,
        "missed_rises": fn, "precision": _ratio(tp, tp + fp), "recall": recall, "specificity": specificity,
        "balanced_accuracy": (recall + specificity) / 2 if rises and others else None,
        "accuracy": _ratio(correct, known),
        "accuracy_bounds": [correct / total, (correct + unknown) / total] if total else None,
    }


# Each finite squared error is an integer multiple of the smallest positive
# float. Keep the rounded terms exactly, with no retained observations.
_UNITS_PER_ONE = ulp(0.0).as_integer_ratio()[1]


def _loss_units(probability, rose):
    numerator, denominator = ((probability - rose) ** 2).as_integer_ratio()
    return numerator << (_UNITS_PER_ONE.bit_length() - denominator.bit_length())


class _Directions:
    def __init__(self):
        self.states = Counter()
        self.positive = 0
        self.true_positive = self.false_positive = 0
        self.loss_units = 0

    def add(self, probability, state):
        _check_direction(state)
        self.states[state] += 1
        call = probability >= .5
        self.positive += call
        if state in ("rise", "flat", "fall"):
            rose = state == "rise"
            self.true_positive += call and rose
            self.false_positive += call and not rose
            self.loss_units += _loss_units(probability, rose)

    def report(self, prior):
        rises, others = self.states["rise"], self.states["fall"] + self.states["flat"]
        n, unknown = rises + others, self.states["unknown"]

        def metrics(tp, fp, loss):
            # Match fmean's order of rounding the sum first, then dividing.
            return {**_direction_counts(rises, others, tp, fp, unknown),
                    "brier": (loss / _UNITS_PER_ONE) / n if n else None}

        def constant(p):
            loss = rises * _loss_units(p, True) + others * _loss_units(p, False)
            return {"probability": p, **metrics(rises if p >= .5 else 0, others if p >= .5 else 0, loss)}

        return {
            "scored": self.states.total(), "positive_predictions": self.positive,
            "negative_predictions": self.states.total() - self.positive,
            "unfilled": self.states["unfilled"], "unknown": unknown, "coverage": _ratio(n, n + unknown),
            "rises": self.states["rise"], "flat": self.states["flat"], "falls": self.states["fall"],
            **metrics(self.true_positive, self.false_positive, self.loss_units), "non_rise": constant(0),
            "prior": constant(prior) if prior is not None else None,
        }


class _Fills:
    def __init__(self):
        self.states = Counter()
        self.gains = self.losses = self.outlay = Decimal(0)
        self.gross = Decimal(0)
        self.wins = self.breakeven = 0

    def add(self, fill):
        self.states[fill.status] += 1
        if fill.status == "completed":
            self.outlay += fill.outlay
            self.wins += fill.profit > 0
            self.breakeven += fill.profit == 0
            self.gains += max(0, fill.profit)
            self.losses += max(0, -fill.profit)
            if self.gross is not None:
                self.gross = self.gross + fill.gross_pnl if fill.gross_pnl is not None else None

    @property
    def net(self):
        return self.gains - self.losses

    def _counts(self):
        return {"offered": self.states.total(),
                **{state: self.states[state] for state in ("completed", "unfilled", "skipped", "unresolved")}}

    def _outcomes(self):
        return {"wins": self.wins, "breakeven": self.breakeven,
                "losses": self.states["completed"] - self.wins - self.breakeven}

    def breakdown(self, available):
        return {
            **self._counts(), **self._outcomes(),
            "gross_after_slippage": float(self.gross) if available else None,
            "costs": float(self.gross - self.net) if available else None,
            "net": float(self.net) if available else None,
        }


class _Ledger(_Fills):
    """Keep the price path and sale of each offer paired, without retaining rows."""

    def __init__(self):
        super().__init__()
        self.by_direction = {state: _Fills() for state in _DIRECTIONS}
        self.matched = self.correct = self.correct_but_lost = self.stopped_then_rose = 0

    def pair(self, probability, direction, fill):
        self.add(fill)
        self.by_direction[direction].add(fill)
        if fill.status == "completed" and direction in ("rise", "flat", "fall"):
            rose = direction == "rise"
            correct = (probability >= .5) == rose
            self.matched += 1
            self.correct += correct
            self.correct_but_lost += correct and fill.profit < 0
            self.stopped_then_rose += rose and fill.reason == "stop"

    def price_outcomes(self, available):
        available = available and self.gross is not None
        return {
            "offered": self.states.total(), "completed": self.states["completed"],
            "matched_sales": self.matched, "correct": self.correct,
            "correct_but_lost": self.correct_but_lost, "stopped_then_rose": self.stopped_then_rose,
            "amounts_available": available,
            "by_direction": {key: group.breakdown(available) for key, group in self.by_direction.items()},
        }

    def counts(self, sessions):
        return {**self._counts(), "idle": _SLOTS * sessions - self.states.total()}

    def report(self, sessions):
        n = self.states["completed"]
        return {
            **self.counts(sessions), **self._outcomes(), "hit_rate": _ratio(self.wins, n),
            "wilson_95_pct": _wilson(self.wins, n), "outlay": float(self.outlay), "net": float(self.net),
            "expectancy": float(self.net / n) if n else None,
            "profit_factor": float(self.gains / self.losses) if self.losses else None,
            "mean_net_per_session": float(self.net / sessions),
        }


class _Schedule:
    def __init__(self):
        self.tally = Counter()
        self.membership = ListingContinuity(_ARMS)
        self.first_offers = Counter()
        self.issuers = {case: {arm: {"top_1": IssuerOutcomes(), "top_3": IssuerOutcomes()} for arm in _ARMS}
                        for case in _CASES}
        self.offers = {arm: {"mature": 0, "pending": 0} for arm in _ARMS}
        self.direction = {case: {arm: _Directions() for arm in (*_ARMS, "scored")} for case in _CASES}
        self.ledgers = {case: {arm: _Ledger() for arm in _ARMS} for case in _CASES}

    def record(self, day, watch, reservation, mature, *, starts, still_open=False):
        change = self.membership.add(day, reservation["shortlists"] if reservation else None, watch, starts=starts)
        size = len(watch)
        state = "mature" if mature else "pending"
        count = self.tally
        count["sessions"] += 1
        count["rows"] += size
        count[state + "_sessions"] += 1
        count[state + "_rows"] += size
        if still_open:
            count["open_sessions"] += 1
            count["open_rows"] += size
            return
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
                count["mature_scored"] += mature
                count["positive_predictions" if p >= .5 else "negative_predictions"] += 1
        for arm, names in reservation["shortlists"].items():
            self.offers[arm][state] += len(names)
            self.first_offers[arm] += mature and bool(names)
        return change

    def issuer_report(self, blocked):
        result = {}
        for case, arms in self.issuers.items():
            result[case] = {}
            for name, depths in arms.items():
                ledger = self.ledgers[case][name]
                reports = {key: book.report() for key, book in depths.items()}
                first, full = reports["top_1"], reports["top_3"]
                _require(first["offered"] == self.first_offers[name] and full["wins"] == ledger.wins
                         and all(full[k] == n for k, n in ledger._counts().items())
                         and all(first[k] <= full[k] for k in ("wins", *ledger._counts())),
                         "Mismatched issuer outcomes for the original selections")
                if blocked:
                    for counts in reports.values():
                        counts.update(equal_issuer_win_rate_pct=None, omit_one_win_rate_range_pct=None)
                result[case][name] = reports
        return result

    def coverage(self):
        count = self.tally
        fields = ("sessions rows recorded_sessions recorded_rows missed_sessions missed_rows open_sessions open_rows "
                  "mature_sessions mature_rows pending_sessions pending_rows missed_mature_sessions "
                  "missed_mature_rows missed_pending_sessions missed_pending_rows scored abstentions "
                  "positive_predictions negative_predictions empty_watch_sessions")
        return {**{key: count[key] for key in fields.split()},
                "session_fraction": _ratio(count["recorded_sessions"], count["sessions"]),
                "row_fraction": _ratio(count["recorded_rows"], count["rows"]),
                "complete": count["recorded_sessions"] == count["sessions"] if count["sessions"] else None}

    def report(self, prior, priced):
        count = self.tally
        mature = count["mature_sessions"]
        recorded_mature = mature - count["missed_mature_sessions"]
        for case, books in self.ledgers.items():
            directions = self.direction[case]
            _require(directions["scored"].states.total() == count["mature_scored"],
                     "Missing direction for a mature score")
            for arm, book in books.items():
                by_price = book.by_direction
                _require(book.states.total() == self.offers[arm]["mature"] == directions[arm].states.total()
                         and all(group.states.total() == directions[arm].states[state]
                                 for state, group in by_price.items())
                         and sum((group.states for group in by_price.values()), Counter()) == book.states
                         and sum(group.wins for group in by_price.values()) == book.wins
                         and sum(by_price[k].states["completed"] for k in ("rise", "flat", "fall")) == book.matched,
                         "Missing or unpaired mature shortlist outcome")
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
        continuity = self.membership.report()
        if continuity is not None:
            for arm, levels in continuity.items():
                _require(levels["top_3"]["selected_places"] == sum(self.offers[arm].values())
                         and levels["top_3"]["recorded_dates"] == count["recorded_sessions"],
                         "Listing continuity must cover all recorded selections")
        return {
            "coverage": self.coverage(), "offers": self.offers,
            "listing_continuity": continuity, "issuer_outcomes": self.issuer_report(blocked),
            "assignment_continuity": self.membership.assignment_report(),
            "direction": {case: {k: scores.report(prior) for k, scores in arms.items()}
                          for case, arms in self.direction.items()},
            "execution_counts": {case: {k: book.counts(recorded_mature) for k, book in books.items()}
                                 for case, books in self.ledgers.items()},
            "price_outcomes": {case: {k: book.price_outcomes(not blocked) for k, book in books.items()}
                               for case, books in self.ledgers.items()},
            "economics_blocked_by": blocked, "economics": economics or None,
        }


def _due_market(market, index):
    """Limit the original grade to the fifth decision, even on a later same-day review."""
    end = index + HORIZON
    _require(end < len(_mature_sessions(market)), "The forecast window has not matured")
    terminal = market.at(end)
    if terminal.cutoff != terminal.standard_decision:
        terminal = Evidence(terminal._source, terminal.as_of, None)
    if terminal is market.evidence:
        return market
    return terminal.market(market.min_turnover, selector=market.selector)


def _grade(market, day, period, watch, reservation, cases, budget, schedules):
    view = market._outcome_market(period[-1])
    probabilities, arms = reservation["probabilities"], reservation["shortlists"]
    outcomes = {}
    for row in watch:
        key = row["ticker"]
        p = probabilities[key]
        if p is None:
            continue
        chosen = [k for k, names in arms.items() if key in names]
        for case, terms in cases.items():
            price = _direction(view, row, day, period, terms)
            _check_direction(price)
            for schedule in schedules:
                schedule.direction[case]["scored"].add(p, price)
            if not chosen:
                continue
            plan = _size(market, row, day, terms, budget)
            fill = _fill(market, plan, day, period, terms)
            _check_fill(fill, day, period=period, ticker=key, terms=terms, allow_notice=False,
                        allow_unreceipted_skip=True)
            _check_direction(price, fill)
            outcomes.setdefault(key, {})[case] = (price, fill)
            won = fill.profit > 0 if fill.status == "completed" else None
            for schedule in schedules:
                for k in chosen:
                    schedule.direction[case][k].add(p, price)
                    schedule.ledgers[case][k].pair(p, price, fill)
                    by_depth = schedule.issuers[case][k]
                    by_depth["top_3"].add(row["issuer"], fill.status, won)
                    if arms[k][0] == key:
                        by_depth["top_1"].add(row["issuer"], fill.status, won)
    return outcomes


@research_arithmetic()
def audit_shortlists(market: EvidenceMarket, schedule: dict[date, dict | None], *,
                     capital=100000.0, prior: float | None = None, open_dates=frozenset(), _windows=None) -> dict:
    """Grade a caller-verified complete schedule. Missing captures must be explicit."""
    _require(isinstance(market, EvidenceMarket) and type(schedule) is dict,
             "Expected dated forecast schedule")
    market = market.reproject()
    sessions = _mature_sessions(market)
    positions = {d: i for i, d in enumerate(sessions)}
    _require(all(type(d) is date and d in positions for d in schedule), "Invalid or future signal session")
    # At most one session can still be open. Read a one-shot iterable once,
    # stopping at the second item so duplicates cannot disappear in a set.
    _require(not isinstance(open_dates, (str, bytes, dict)), "Expected an iterable of open dates")
    try:
        open_dates = tuple(islice(open_dates, 2))
    except TypeError:
        raise ValueError("Expected an iterable of open dates") from None
    _require(len(open_dates) <= 1 and all(type(d) is date and d in schedule and schedule[d] is None
                                          and positions[d] == len(sessions) - 1 for d in open_dates),
             "Only a pending current reservation can be open")
    if prior is not None:
        _probability(prior)
    normal = _terms(market, None, capital)
    cases = {"normal": normal, "doubled": replace(normal, multiple=2)}
    budget = _decimal(capital) / 10
    disjoint, combined = _Schedule(), _Schedule()
    if _windows is not None:
        due_disjoint, due_combined = _Schedule(), _Schedule()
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
        mature = len(period) == HORIZON
        starts = market.at(index).assignment_from
        continuity = combined.record(day, watch, reservation, mature, starts=starts, still_open=day in open_dates)
        if len(books) == 2:
            disjoint.record(day, watch, reservation, mature, starts=starts, still_open=day in open_dates)
        due_books = []
        if _windows is not None:
            due_books = [due_combined, due_disjoint][:len(books)]
            for book in due_books:
                book.record(day, watch, reservation, mature, starts=starts, still_open=day in open_dates)
        outcomes = due_outcomes = None
        due_market = market
        if reservation is not None and mature:
            # A registered review always runs at a standard decision. Reuse the
            # exact fills for a window maturing now, even across repeated ranks.
            if due_books:
                due_market = _due_market(market, index)
            if due_market is not market:
                due_outcomes = _grade(due_market, day, period, watch, reservation, cases, budget, due_books)
                outcomes = _grade(market, day, period, watch, reservation, cases, budget, books)
            else:
                outcomes = due_outcomes = _grade(market, day, period, watch, reservation, cases, budget,
                                                books + due_books)
        if _windows is not None:
            _windows.add(index, watch, reservation, outcomes, market=market, cases=cases,
                         starts=starts, assignment_change=combined.membership.assignment_change,
                         due_market=due_market, due_grades=due_outcomes,
                         mature=mature, disjoint=len(books) == 2,
                         still_open=day in open_dates, continuity=continuity)
    normal.check(market, None, capital)
    result = {
        "policy": POLICY, "horizon_sessions": HORIZON, "slots": _SLOTS, "threshold": .5,
        "reference_per_slot": float(budget), "currency": market.evidence.currency, "prior": prior,
        "verified_accuracy": False, "verified_forward": False,
        "reservation_coverage": combined.coverage(),
        "disjoint": disjoint.report(prior, normal.bps is not None),
        "all": combined.report(prior, normal.bps is not None),
        "warnings": [
            "Independent hypothetical allocations. No reinvestment, execution authority or verified fills.",
            "Repeated listings and overlapping observations can make Wilson intervals too narrow.",
            "Continuity compares selections across recorded dates. Issuer counts use mature offers at each cost.",
            "Direction ignores early sales. Only completed simulated fills contribute after-cost wins.",
        ],
    }
    if _windows is not None:
        result["due_date_comparison"] = {
            "disjoint": due_disjoint.report(prior, normal.bps is not None),
            "all": due_combined.report(prior, normal.bps is not None),
        }
        result["outcome_revisions"] = _windows.revisions
    return result
