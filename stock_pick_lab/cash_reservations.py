"""Compare competing horizon offers in separate, path-dependent paper accounts."""

from collections import Counter, deque
from dataclasses import replace
from fractions import Fraction
from typing import NamedTuple

from .arithmetic import research_arithmetic
from .economics import _decimal, _mature_sessions, _raw_quote
from .evidence import _require
from .horizon_account import Account
from .horizon_account_metrics import _value
from .horizon_funding import _check_signals, _notices
from .reservation_paths import Boundary, Opening, feedback_reasons, session_sharpe
from .validation import _digest, paired_uncertainty

_LENGTH = {"swing": 15, "positional": 90}
_COSTS = ("normal", "doubled")
_POLICIES = ("direct", "swing", "positional", "largest", "swing_first", "positional_first",
             "per_session", "veto", "switch", "return_switch")
_LOOKBACK = max(_LENGTH.values())


class Offer(NamedTuple):
    horizon: str
    row: dict
    quantities: tuple
    forecasts: tuple

    @property
    def floor(self):
        return Fraction(min(self.forecasts))

    @property
    def rate(self):
        return self.floor / _LENGTH[self.horizon]


def capture(horizon, challenger, decision, projections):
    """Retain only the two pre-settlement winners, including their unrounded amounts."""
    if decision["status"] == "unscored":
        return None
    offers = {}
    for model, leader in decision["leaders"].items():
        if leader["positive"]:
            row, _, sizes, _, _, estimates, _ = next(p for p in projections if p[0]["ticker"] == leader["ticker"])
            name = "challenger" if model == challenger else "direct"
            offers[name] = Offer(horizon, dict(row, rank=1, cash="kept"),
                                 tuple(sizes[k]["quantity"] for k in _COSTS),
                                 tuple(estimates[k][model] for k in _COSTS))
    return offers


def _feedback(history):
    """Compare prior equity changes in cash, including idle sessions and the opening peak."""
    if len(history) != _LOOKBACK or None in history:
        return None, None
    net, protected = [], []
    for fees in zip(*history, strict=True):
        value = high = loss = Fraction()
        for change in fees:
            value += change
            high = max(high, value)
            loss = max(loss, high - value)
        net.append(value)
        protected.append(value - loss)
    return min(net), min(protected)


def _policies(offers, quality):
    def eligible(model):
        return [offers[h][model] for h in _LENGTH if model in offers[h]]

    def best(rows):
        # Horizon iteration gives swing the exact tie.
        return max(rows, default=None, key=lambda p: p.floor)

    def approved(p, index):
        score = quality[p.horizon][index]
        return score is not None and score > 0

    def switch(index):
        return max((p for p in choices if approved(p, index)), default=None,
                   key=lambda p: (quality[p.horizon][index], p.rate))

    choices = eligible("challenger")
    rate = max(choices, default=None, key=lambda p: p.rate)
    return {"direct": best(eligible("direct")),
            **{h: offers[h].get("challenger") for h in _LENGTH},
            "largest": best(choices), "swing_first": choices[0] if choices else None,
            "positional_first": choices[-1] if choices else None,
            "per_session": rate, "veto": rate if rate and approved(rate, 1) else None,
            "switch": switch(1), "return_switch": switch(0)}


def _reserve(book, offer, view, period, cache, cost):
    if offer is not None and not book.halt:
        i = _COSTS.index(cost)
        book.reserve(view, [offer.row], period[offer.horizon], cache,
                     cash_order=(offer.quantities[i], offer.forecasts[i]))


class _History:
    """Reference accounts never lend cash or access the accounts under evaluation."""

    def __init__(self, initial, terms, notices):
        self.books = {h: {k: Account(initial, terms[k], "rank", False, notices, "cash", 0)
                          for k in _COSTS} for h in _LENGTH}
        self.changes = {h: deque(maxlen=_LOOKBACK) for h in _LENGTH}

    def quality(self):
        return {h: _feedback(events) for h, events in self.changes.items()}

    def mark(self, view, offers, period, cache):
        for h, books in self.books.items():
            changes = []
            for cost, book in books.items():
                previous = Fraction(book.equity)
                book.close(view)
                if offers is None:
                    book.stop(view.as_of, "missing_signal")
                elif not book.halt:
                    changes.append(Fraction(book.equity) - previous)
                    leader = offers.get(h, {}).get("challenger")
                    _reserve(book, leader, view, period, cache, cost)
            self.changes[h].append(tuple(changes) if len(changes) == 2 else None)


def _account_row(book, due, index, chosen, changes, control, initial, opening):
    result = book.report(due, index)
    fields = ("complete", "halt", "last_valued", "considered", "reserved", "reasons", "unfilled",
              "open_positions", "pending_orders", "unresolved", "drawdown_suspension", "ending_cash",
              "return_pct", "excess_vs_benchmark_pp", "max_drawdown_pct", "observed_drawdown",
              "mean_exposure_pct", "turnover_pct", "ledger_id")
    sale_fields = ("completed", "wins", "net_win_rate_pct", "wilson_95_pct", "net_pnl", "charges",
                   "mean_net_pnl", "profit_factor")
    row = {k: result[k] for k in fields}
    row["sales"] = {k: result["sales"][k] for k in sale_fields}
    row["net_without_best_issuer"] = result["sales"]["net_without_best_issuer"] if result["complete"] else None
    row["session_sharpe"] = session_sharpe(initial, changes) if result["complete"] else None
    row["later"] = opening.report(book, result["complete"]) if opening else None
    row["chosen"] = {h: chosen[h] for h in _LENGTH}
    row["edge_vs_largest_pp"] = row["paired_daily_pp"] = None
    if result["complete"] and control is not None:
        differences = [(a - b) * 100 / initial for a, b in zip(changes, control, strict=True)]
        row["edge_vs_largest_pp"] = _value(sum(differences))
        if len(differences) <= 10000:
            row["paired_daily_pp"] = paired_uncertainty(list(map(_value, differences)), [0.] * len(differences))
    return row


class _Path:
    def __init__(self, first, due, indexes, paused, initial, terms, notices, limit, *, policies=_POLICIES):
        self.first, self.due, self.indexes, self.paused = first, due, indexes, paused
        self.initial = initial
        self.chosen = {p: Counter() for p in policies}
        self.counts = Counter()
        self.cases = {(group, cost): {p: Account(initial, terms[cost], "rank", adverse, notices, "cash", 0)
                                      for p in policies}
                      for group, adverse in (("costs", False), ("adverse_costs", True)) for cost in _COSTS}
        self.changes = {book: [] for books in self.cases.values() for book in books.values()}
        self.openings = {}
        self.bench = {k: replace(v, benchmark_gross=initial) if v.charges else v for k, v in terms.items()}
        self.opening = self.last = self.through = None
        self.gap = False
        self.decisions, self.details = [], deque(maxlen=limit)

    def step(self, i, view, period, decision, cache, boundary):
        if self.first is None or i < self.first:
            return
        self.through = view.as_of
        if i > self.first:
            bar, _ = _raw_quote(view, view.benchmark, view.as_of)
            if bar is None or not view.evidence.calendar_allows_fill(view.as_of):
                self.gap = True
            else:
                if i == self.first + 1:
                    self.opening = bar.open
                self.last = bar.close
        picks = {}
        if i in self.indexes:
            state, picks, detail = decision
            if i in self.paused:
                state, picks = "withheld", {}
                detail = {"date": str(view.as_of), "status": state}
            self.counts[state + "_dates"] += 1
            if state == "comparison":
                self.counts["competing_dates"] += (detail["qualifiers"] > 1 if "qualifiers" in detail
                                                  else all(picks[h] is not None for h in _LENGTH))
                for policy, p in picks.items():
                    if p:
                        self.chosen[policy][p.horizon] += 1
            self.decisions.append(_digest(detail))
            self.details.append(detail)
        for (_, cost), books in self.cases.items():
            for name, book in books.items():
                if i == boundary and not book.halt:
                    self.openings[book] = Opening.capture(book)
                previous = Fraction(book.equity)
                book.close(view)
                if i > self.first and not book.halt:
                    self.changes[book].append(Fraction(book.equity) - previous)
                _reserve(book, picks.get(name), view, period, cache, cost)

    def report(self, days, *, baseline="largest"):
        keys = ("missing_dates", "warmup_dates", "comparison_dates", "withheld_dates",
                "unscored_dates", "outside_calendar_dates")
        pending = len(self.indexes) - sum(self.counts[k] for k in keys)
        _require(pending >= 0, "Invalid reservation coverage")
        result = {"start": str(days[self.first]) if self.first is not None else None,
                  "due": str(self.due) if self.due else None, "scheduled_dates": len(self.indexes),
                  **{k: self.counts[k] for k in keys}, "pending_dates": pending,
                  "competing_dates": self.counts["competing_dates"], "decision_id": _digest(self.decisions),
                  "last_decisions": list(self.details), "costs": {}, "adverse_costs": {}}
        due = self.due if (self.counts["comparison_dates"] and not pending and not self.counts["missing_dates"]
                           and not self.counts["outside_calendar_dates"]) else None
        for (group, cost), books in self.cases.items():
            benchmark = None
            base = books[baseline]
            if due and self.through == due and self.opening is not None and not self.gap:
                value = self.bench[cost].benchmark_prices(self.opening, self.last)
                benchmark = value * 100 if value is not None else None
            control = self.changes[base] if due and not base.halt and not base.lots and base.last == due else None
            result[group][cost] = {
                "benchmark_return_pct": benchmark, "cash_return_pct": 0. if due and self.through == due else None,
                "accounts": {p: _account_row(book, due, benchmark, self.chosen[p], self.changes[book],
                                             control, Fraction(self.initial), self.openings.get(book))
                             for p, book in books.items()}}
        return result


def _decision(i, start, days, offers, quality):
    if offers is None:
        state = "missing"
    elif i + _LOOKBACK >= len(days):
        state = "outside_calendar"
    elif i < start + _LOOKBACK:
        state = "warmup"
    elif not offers:
        state = "unscored"
    else:
        state = "comparison"
    picks = _policies(offers, quality) if state == "comparison" else {}
    detail = {"date": str(days[i]), "status": state, "through": str(days[i - 1]) if i > start else None,
              "reasons": feedback_reasons(picks, offers, quality) if picks else {},
              "quality": {h: {k: _value(v) if v is not None else None
                              for k, v in zip(("net", "protected"), pair, strict=True)}
                          for h, pair in quality.items()},
              "offers": {h: {m: {"ticker": p.row["ticker"], "screen_rank": p.row.get("screen_rank"),
                                  "floor": _value(p.floor), "quantities": list(p.quantities)}
                             for m, p in by_model.items()} for h, by_model in (offers or {}).items()},
              "chosen": {k: p.horizon if p else None for k, p in picks.items()}}
    return state, picks, detail


def _comparison_id(report):
    return _digest([{k: v for k, v in report.items() if k not in ("windows", "comparison_id", "details_id")},
                    {k: {f: v for f, v in w.items() if f != "last_decisions"} for k, w in report["windows"].items()}])


@research_arithmetic()
def compare_reservations(market, days, schedule, terms, capital, split, challenger, review_id, limit, *,
                         study_id=None, panel_synthetic=False, funding=None):
    """Advance every venue session. Only the preceding close may influence feedback."""
    indexes = frozenset(schedule)
    start = min(indexes, default=None)
    later = frozenset(i for i in indexes if days[i] >= split)
    withheld = frozenset(i for i in indexes - later if i + _LOOKBACK >= len(days) or days[i + _LOOKBACK] >= split)
    end = max(indexes, default=len(days)) + _LOOKBACK
    due = days[end] if end < len(days) else None
    initial = _decimal(capital)
    notice_path = funding.notices if funding else None
    notice_mode = funding.review if notice_path else "none"
    notice_rows, active = _notices(market, notice_path)
    notices = active[notice_mode]
    paths = {name: _Path(min(group, default=None), due if group else None, group, skipped,
                         initial, terms, notices, limit)
             for name, group, skipped in (("continuous", indexes, ()), ("paused", indexes, withheld),
                                          ("restart", later, ()))}
    references = {k: _History(initial, terms, notices) for k in ("continuous", "paused")}
    first_later = min(later, default=None)
    divergence = min(withheld | later, default=None)
    boundary = Boundary(days[first_later] if first_later is not None else None, len(later), _LENGTH)

    def books(name):
        yield from paths[name].changes
        for group in references[name].books.values():
            yield from group.values()

    if start is not None:
        for i in range(start, min(end + 1, len(_mature_sessions(market)), len(days))):
            view = market.at(i).market(market.min_turnover, selector=market.selector)
            _require(view.as_of == days[i], "Changed reservation calendar")
            period = {h: days[i + 1:i + n + 1] for h, n in _LENGTH.items()}
            cache = {}
            offers = schedule.get(i, {})
            if offers:
                for h, methods in offers.items():
                    for p in methods.values():
                        _require(p.horizon == h and p.floor > 0, "Invalid first-choice offer")
                        _check_signals(view, [p.row])
            if i == divergence:
                boundary.match_prefix(i - start, books("continuous"), books("paused"))
            if i == first_later:
                # Restart with the paused path's prior information, but no cash claims or holdings.
                fresh = references["restart"] = _History(initial, terms, notices)
                for h, history in references["paused"].changes.items():
                    fresh.changes[h].extend(history)
            decisions = {}
            if i in indexes:
                quality = {name: ref.quality() for name, ref in references.items()}
                decisions = {name: _decision(i, start, days, offers, scores) for name, scores in quality.items()}
                if i in later:
                    boundary.record(decisions, quality)
            # Freeze every decision before any book marks this session. A pause still permits exits.
            for name, ref in references.items():
                allow = i + _LOOKBACK < len(days) and i not in paths[name].paused
                ref.mark(view, offers if allow else {}, period, cache)
                paths[name].step(i, view, period, decisions.get(name), cache, first_later)
    for model in terms.values():
        model.check(market, None, capital)
    if notice_path:
        _require(_notices(market, notice_path) == (notice_rows, active), "Changed cash reservation notices")
    context = market.context()
    result = {"kind": "cash_reservations", "method": "prior-equity-v2", "challenger": challenger,
              "context": context, "study_id": study_id, "notice_mode": notice_mode,
              "notice_count": len(notice_rows), "notice_id": _digest(notice_rows),
              "synthetic": context["data_kind"] == "synthetic_or_mixed" or panel_synthetic,
              "cash_review_id": review_id, "initial_capital": float(initial), "currency": market.evidence.currency,
              "split": str(split), "lookback": _LOOKBACK, "verified_accuracy": False, "automatic_promotion": False,
              "trading_authority": False, "shared_capital": True,
              "boundary": boundary.row,
              "windows": {k: path.report(days) for k, path in paths.items()},
              "limitations": [
                  "Historical counterfactuals share dates. They cannot establish independent accuracy.",
                  "After 90 sessions the same frozen offers face separate capital, cost and stop scenarios.",
                  "Reference equity includes unsold holdings. Only prior marks affect the next decision.",
                  "Restart inherits paused changes through the preceding close, then marks a fresh balance.",
                  "Later net change uses starting equity, including any positions still held at the cutoff.",
                  "Session Sharpe uses zero interest and is not annualized.",
                  "No forecast for a resized order. Failed funding never causes a replacement.",
                  "Each account uses the original decision vintage and rank allocation. No deferred exit retries.",
                  "Observed sales can omit exits. Missing signal dates withhold full account comparisons.",
                  "Paired intervals compare daily changes as percentage points of starting capital.",
              ]}
    result["comparison_id"] = _comparison_id(result)
    result["details_id"] = _digest({k: w["last_decisions"] for k, w in result["windows"].items()})
    return result


def checked_reservations(report):
    """Check the startup snapshot and its connection to the original forecast review."""
    row = report["cash_reservations"]
    _require(isinstance(row, dict) and row.get("method") == "prior-equity-v2"
             and row.get("challenger") in ("two_stage", "participation")
             and row.get("cash_review_id") == report.get(row["challenger"] + "_cash", {}).get("review_id")
             and row.get("context") == report.get("context") and row.get("study_id") == report.get("study_id")
             and set(row.get("windows", {})) == {"continuous", "paused", "restart"}
             and row.get("comparison_id") == _comparison_id(row)
             and row.get("details_id") == _digest({k: w["last_decisions"] for k, w in row["windows"].items()})
             and all(row.get(k) is False for k in ("verified_accuracy", "automatic_promotion", "trading_authority")),
             "Changed or incomplete cash reservation comparison")
    return row
