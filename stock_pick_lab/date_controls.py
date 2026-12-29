"""Separate skipping entire signal dates from filtering names on retained dates."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from statistics import median

from .economics import _cash_arithmetic, _decimal
from .evidence import _require
from .horizon_account import Account
from .horizon_allocation import _projected_gain
from .horizon_sale import _money
from .sale_labels import _plain
from .validation import _digest

_POLICY = "confirmed-date-controls-v1"
_BASE = ("original", "confirmed")
_FIELDS = ("complete", "ledger_id", "last_valued", "reserved", "unfilled", "open_positions", "unresolved",
           "pending_orders", "return_pct", "max_drawdown_pct", "excess_vs_benchmark_pp", "turnover_pct",
           "mean_exposure_pct")
_SALES = ("completed", "wins", "net_win_rate_pct", "wilson_95_pct", "profit_factor", "mean_net_pnl",
          "net_without_best_issuer")


def rotations(eligible, keep):
    """Distinct alternatives to a historical date mask, never a forecasting input."""
    groups = defaultdict(list)
    for day in eligible:
        groups[day.year, (day.month - 1) // 3].append(day)
    _require(list(eligible) == sorted(set(eligible)) and keep <= set(eligible), "Invalid date control schedule")
    phases = max(map(len, groups.values()), default=0)
    seen, alternatives = {keep}, []
    # A common fraction of a turn per quarter. Use integer arithmetic so a
    # half-position always rounds forward, even in a short or partial quarter.
    for phase in range(1, phases):
        active = set()
        for days in groups.values():
            n = len(days)
            offset = (2 * n * phase + phases) // (2 * phases)
            active.update(days[(j + offset) % n] for j, day in enumerate(days) if day in keep)
        candidate = frozenset(active)
        if candidate not in seen:
            alternatives.append(candidate)
            seen.add(candidate)
    return alternatives


def strongest(scores, keep):
    """Use the matched count in each completed quarter, breaking ties by earlier date."""
    groups = defaultdict(list)
    for day in scores:
        groups[day.year, (day.month - 1) // 3].append(day)
    return frozenset(day for days in groups.values()
                     for day in sorted(days, key=lambda d: (-scores[d], d))[:sum(d in keep for d in days)])


@_cash_arithmetic()
def _strength(terms, rows, eligible):
    # Standardize the forecast by the signal value of one listing lot. The
    # actual order will be sized separately, using that account's own cash.
    values = []
    for row in rows:
        if row["rank"] not in eligible:
            continue
        lot = row.get("lot_size", terms.lot_size)
        move = row.get("expected_gross")
        _require(type(lot) is int and lot > 0 and type(move) in (int, float, Decimal)
                 and _decimal(move).is_finite() and move >= -1 and type(row.get("close")) in (int, float, Decimal)
                 and _decimal(row["close"]).is_finite() and row["close"] > 0, "Invalid date control proposal")
        gains = [_projected_gain(replace(terms, multiple=m), row, lot) for m in (1, 2)]
        values.append(Fraction(min(gains)) / Fraction(_decimal(row["close"]) * lot * terms.scale))
    return max(values)


def _decisions(pair, day, rows):
    _require(isinstance(rows, Sequence) and all(isinstance(row, Mapping)
             and {"ticker", "issuer", "original", "score", "rank"} <= row.keys() for row in rows),
             "Invalid date control votes")
    return tuple(tuple((row["rank"], row["ticker"], row["issuer"], str(row.get("expected_gross"))) for row in rows
                       if pair.books[name].veto(row, day) is None) for name in _BASE)


def _net(book):
    return Fraction(book.cash) - Fraction(book.initial)


def _amount(value):
    with _cash_arithmetic():
        result = _money(value)
        _require(Fraction(result) == value, "Inexact date control cash amount")
        return _plain(result)


def _account(book, state, due):
    reason = None
    if not state["complete"]:
        reason = state["halt"]["reason"] if state["halt"] else ("pending" if due else "outside_calendar")
    return {**{k: state[k] for k in _FIELDS}, **{k: state["sales"][k] for k in _SALES},
            "net": _amount(_net(book)) if state["complete"] else None, "halt_reason": reason}


def _rotation_report(books, matched, due, benchmark, ready):
    states = [_account(book, book.report(due, benchmark), due) for book in books.values()]
    result = {
        "status": "unavailable", "alternatives": len(states), "settled": sum(s["complete"] for s in states),
        "better": None, "tied": None, "worse": None, "low_net": None, "median_net": None, "high_net": None,
        "min_sales": None, "max_sales": None, "min_drawdown_pct": None, "max_drawdown_pct": None,
        "schedules_id": _digest([[sorted(map(str, days)), s] for days, s in zip(books, states, strict=True)]),
    }
    if not ready:
        return result
    if not states:
        result["status"] = "no_alternatives"
    elif not matched["complete"] or result["settled"] != len(states):
        result["status"] = "unsettled"
    else:
        values = [_net(book) for book in books.values()]
        control = Fraction(matched["net"])
        sales = [s["completed"] for s in states]
        losses = [s["max_drawdown_pct"] for s in states]
        result.update(status="complete", better=sum(n > control for n in values), tied=values.count(control),
                      worse=sum(n < control for n in values), low_net=_amount(min(values)),
                      median_net=_amount(median(values)), high_net=_amount(max(values)),
                      min_sales=min(sales), max_sales=max(sales), min_drawdown_pct=min(losses),
                      max_drawdown_pct=max(losses))
    return result


class DateControls:
    """Replay a date gate, a stricter gate and retrospective timing controls."""

    def __init__(self, pair, days, offers, mature):
        self.pair = pair
        base = pair.books["original"]

        def independent():
            return Account(base.initial, base.terms, base.allocation, base.adverse, base.notices, "original", 0)

        self.matched, self.multiple = independent(), independent()
        self.observed = {}
        # Only the retrospective schedules use later dates. Never give their
        # votes, holdings, halts or fills to the two decision-time rules.
        self.frozen = None
        self.strongest = None
        self.alternatives = {}
        if pair.end < mature and pair.due is not None and all(offers.get(i) is not None for i in pair.indexes):
            self.frozen = {days[i]: _decisions(pair, days[i], offers[i]) for i in sorted(pair.indexes)}
            eligible = [day for day, (original, _) in self.frozen.items() if original]
            keep = frozenset(day for day, (_, confirmed) in self.frozen.items() if confirmed)
            self.alternatives = {active: independent() for active in rotations(eligible, keep)}
            if base.terms.bps is not None:
                scores = {days[i]: _strength(base.terms, offers[i], {r[0] for r in self.frozen[days[i]][0]})
                          for i in pair.indexes if self.frozen[days[i]][0]}
                self.strongest_days = strongest(scores, keep)
                self.strongest = independent()
        self.books = [self.matched, self.multiple, *self.alternatives.values()]
        if self.strongest is not None:
            self.books.append(self.strongest)

    def close(self, view):
        for book in self.books:
            if book.terms.bps is None:
                book.stop(view.as_of, "costs_unknown")
            book.close(view)

    def reserve(self, view, rows, period, cache, gap):
        day = view.as_of
        if gap:
            for book in self.books:
                book.stop(day, gap)
            return
        votes = _decisions(self.pair, day, rows)
        _require(day not in self.observed and (self.frozen is None or self.frozen.get(day) == votes),
                 "Changed or repeated date control votes")
        self.observed[day] = votes
        count = len(votes[1])
        if count:
            self.matched.reserve(view, rows, period, cache)
        if count >= 2:
            self.multiple.reserve(view, rows, period, cache)
        if self.strongest is not None and day in self.strongest_days:
            self.strongest.reserve(view, rows, period, cache)
        for active, book in self.alternatives.items():
            if day in active:
                book.reserve(view, rows, period, cache)

    def report(self, case):
        pair = self.pair
        _require(self.frozen is None or self.frozen == self.observed, "Incomplete date control replay")
        due, benchmark = pair.due, case["benchmark_return_pct"]
        observed = self.observed.values()
        eligible = sum(bool(a) for a, _ in observed)
        kept = sum(bool(b) for _, b in observed)
        result = {
            "policy": _POLICY, "planned_dates": case["planned_dates"], "observed_dates": len(observed),
            "eligible_dates": eligible, "kept_dates": kept, "skipped_dates": eligible - kept,
            "mixed_dates": sum(0 < len(b) < len(a) for a, b in observed),
            "multiple_dates": sum(len(b) >= 2 for _, b in observed),
            "decisions_id": _digest([[str(day), votes] for day, votes in self.observed.items()]),
            "benchmark_return_pct": benchmark, "effects": None, "verified_accuracy": False,
            "automatic_promotion": False, "trading_authority": False,
        }
        for name in _BASE:
            result[name] = _account(pair.books[name], case[name], due)
        for name, book in (("matched", self.matched), ("multiple", self.multiple)):
            result[name] = _account(book, book.report(due, benchmark), due)
        result["strongest"] = result["strongest_dates_id"] = None
        if self.strongest is not None:
            result["strongest_dates_id"] = _digest(sorted(map(str, self.strongest_days)))
            result["strongest"] = _account(self.strongest, self.strongest.report(due, benchmark), due)
        result["complete"] = case["complete"] and result["matched"]["complete"]
        if result["complete"]:
            _require(len(observed) == case["planned_dates"], "Missing date control decisions")
            before, after = (_net(pair.books[k]) for k in _BASE)
            middle = _net(self.matched)
            result["effects"] = {"dates": _amount(middle - before), "within_dates": _amount(after - middle),
                                 "total": _amount(after - before)}
        result["rotations"] = _rotation_report(self.alternatives, result["matched"], due, benchmark,
                                                self.frozen is not None)
        result["digest"] = _binding(case, result)
        return result


def _binding(case, result):
    settings = [case[k] for k in ("cohort", "horizon", "costs", "allocation", "stop", "review", "first_signal",
                                  "last_signal", "planned_dates", "due", "benchmark_return_pct", "complete")]
    accounts = [{k: case[name][k] for k in (*_FIELDS, "halt", "ending_cash", "sales")} for name in _BASE]
    return _digest([_POLICY, settings, accounts, {k: v for k, v in result.items() if k != "digest"}])


def checked_controls(case):
    """Validate the account and date assignments used for a chart or agent summary."""
    try:
        data = case["date_controls"]
        _require(data["policy"] == _POLICY and data["digest"] == _binding(case, data)
                 and all(data[k] is False for k in ("verified_accuracy", "automatic_promotion", "trading_authority"))
                 and data["complete"] is (case["complete"] and data["matched"]["complete"])
                 and (data["effects"] is not None) == data["complete"], "Changed date controls or account")
        return data
    except (KeyError, AttributeError, TypeError) as exc:
        raise ValueError("Missing or malformed date controls") from exc


def controls_id(cases):
    return _digest([_POLICY, [checked_controls(case)["digest"] for case in cases]])
