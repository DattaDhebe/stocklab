"""Shared-capital counterfactuals at the exchange's original decision times."""

from dataclasses import dataclass, replace
from datetime import date
from itertools import product
from pathlib import Path

from .arithmetic import research_arithmetic
from .economics import _bar_at, _decimal
from .evidence import _require
from .horizon_account import Account
from .horizon_account_metrics import compare_sales
from .notices import _schedule
from .validation import _digest

_POLICY = "confirmed-horizon-accounts-v1"
_ALLOCATIONS = ("rank", "skip", "optimize")
_STOPS = ("standard", "adverse")
_REVIEWS = ("first_close", "second_close")
_BASELINE = ("original", "confirmed")
_MOMENTUM = ("market", "peers")


def _check_momentum(rows):
    """Validate the shared shortlist before any account can filter a rank away."""
    previous = 0
    for row in rows:
        rank = row.get("rank")
        _require(type(rank) is int and previous < rank <= 3 and all(
            type(row.get(k)) is str and row[k].strip() for k in _MOMENTUM
        ), "Expected ordered original ranks and explicit market and peer judgments")
        previous = rank


@dataclass(frozen=True)
class FundingOptions:
    allocation: str = "rank"
    stop: str = "standard"
    notices: Path | None = None
    review: str = "first_close"
    split_on: date | None = None
    grid: bool = False

    def __post_init__(self):
        _require(self.allocation in _ALLOCATIONS and self.stop in _STOPS and self.review in _REVIEWS
                 and type(self.grid) is bool, "Invalid funded scenario")
        _require(self.review == "first_close" or self.notices is not None, "Review delay requires issuer notices")


def _cohorts(days, schedule, split):
    if split is None:
        return {"all": schedule}
    _require(type(split) is date and days[schedule[0]] < split <= days[schedule[-1]],
             "Choose a split after the first and no later than the last signal date")
    return {"earlier": tuple(i for i in schedule if days[i] < split),
            "later": tuple(i for i in schedule if days[i] >= split)}


class _Pair:
    def __init__(self, days, cohort, indexes, horizon, length, costs, terms, capital, scenario, notices, detail,
                 peer_momentum):
        allocation, stop, review = scenario
        self.settings = {"cohort": cohort, "horizon": horizon, "costs": costs, "allocation": allocation,
                         "stop": stop, "review": review, "first_signal": str(days[indexes[0]]),
                         "last_signal": str(days[indexes[-1]]), "planned_dates": len(indexes)}
        self.indexes = frozenset(indexes)
        self.first = indexes[0]
        self.end = indexes[-1] + length
        self.length = length
        self.due = days[self.end] if self.end < len(days) else None
        self.benchmark = replace(terms, benchmark_gross=capital) if terms.charges else terms
        self.index_open = self.index_close = self.common = self.through = None
        self.index_gap = False
        self.books = {
            name: Account(capital, terms, allocation, stop == "adverse", notices, name, detail)
            for name in (_BASELINE + _MOMENTUM if peer_momentum else _BASELINE)
        }

    def step(self, i, view, batch, period, opened, cache):
        day = view.as_of
        self.through = day
        if i > self.first:
            bar = _bar_at(view.series.get(view.benchmark, {}), view.benchmark, day)
            if bar is None or not view.evidence.calendar_allows_fill(day):
                self.index_gap = True
            else:
                if i == self.first + 1:
                    self.index_open = bar.open
                self.index_close = bar.close
        for book in self.books.values():
            book.close(view)
        # This prefix belongs to the original confirmation comparison only.
        if all(self.books[name].last == day for name in _BASELINE):
            self.common = {"date": str(day), **{
                name: {"equity": float(self.books[name].equity),
                       "max_drawdown_pct": float(100 * self.books[name].drawdown),
                       "completed": len(self.books[name].sales)} for name in _BASELINE
            }}
        if i not in self.indexes:
            return
        for book in self.books.values():
            if i not in batch:
                book.stop(day, "open_reservation" if str(day) in opened else "missing_reservation")
            elif batch[i] is None or len(period) != self.length:
                book.stop(day, "outside_calendar")
            else:
                book.reserve(view, batch[i], period, cache)

    def _difference(self, accounts, before, after):
        if not (accounts[before]["complete"] and accounts[after]["complete"]):
            return None
        bridge = compare_sales(self.books[before].sales, self.books[after].sales)
        # compare_sales names the two sides "original" and "confirmed".
        for side, name in zip(_BASELINE, (before, after), strict=True):
            _require(bridge.pop(side) == accounts[name]["sales"], "Mismatched settled sales")
        return bridge

    def report(self):
        benchmark = None
        if not self.index_gap and self.index_open is not None and self.due is not None and self.through == self.due:
            value = self.benchmark.benchmark_prices(self.index_open, self.index_close)
            if value is not None:
                benchmark = value * 100
        accounts = {name: book.report(self.due, benchmark) for name, book in self.books.items()}
        bridge = self._difference(accounts, "original", "confirmed")
        complete = bridge is not None
        extra = {}
        if "market" in accounts:
            for before, after in (("original", "market"), ("original", "peers"), ("market", "peers")):
                extra[f"{after}_vs_{before}"] = self._difference(accounts, before, after)
        return {**self.settings, "due": str(self.due) if self.due else None,
                "complete": complete, "last_common_close": self.common,
                "cash_return_pct": 0 if complete else None, "benchmark_return_pct": benchmark,
                **accounts, "difference": bridge, **extra}


def _notices(view, path):
    if path is None:
        return [], {"none": {}}
    try:
        return _schedule(view, Path(path))
    except (KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        raise ValueError("Invalid issuer notice list") from None


@research_arithmetic()
def compare_accounts(market, schedule, offers, lengths, terms, capital, options, detail_limit, opened,
                     *, original_span=None, replay_id=None, peer_momentum=False):
    """Replay the original and confirmed batches, optionally with independent context selectors."""
    _require(isinstance(options, FundingOptions) and schedule, "Expected a planned funded comparison")
    _require(type(peer_momentum) is bool, "Expected an explicit peer momentum flag")
    days = tuple(market.evidence._source.calendar)
    if original_span is not None:
        days = days[:schedule[0] + original_span]
    cohorts = _cohorts(days, schedule, options.split_on)
    notices, active = _notices(market, options.notices)
    primary = (options.allocation, options.stop, options.review if options.notices else "none")
    variants = list(product(_ALLOCATIONS, _STOPS, active)) if options.grid else [primary]
    initial = _decimal(capital)
    pairs = [
        _Pair(days, group, dates, name, length, cost, model, initial, variant, active[variant[2]],
              detail_limit if variant == primary else 0, peer_momentum)
        for group, dates in cohorts.items() for name, length in lengths.items()
        for cost, model in terms.items() for variant in variants
    ]
    last = min(len(market.sessions), len(days), max(pair.end for pair in pairs) + 1)
    for i in range(schedule[0], last):
        # Project once for all portfolios and discard after this session.
        view = market.at(i).market(market.min_turnover, selector=market.selector)
        periods = {name: days[i + 1:i + length + 1] for name, length in lengths.items()}
        if peer_momentum:
            for name in lengths:
                if offers[name].get(i) is not None:
                    _check_momentum(offers[name][i])
        cache = {}
        for pair in pairs:
            if pair.first <= i <= pair.end:
                name = pair.settings["horizon"]
                pair.step(i, view, offers[name], periods[name], opened, cache)
    for model in terms.values():
        model.check(market, None, capital)
    scenarios = [pair.report() for pair in pairs]
    split = str(options.split_on) if options.split_on else None
    identity = _digest([_POLICY, replay_id, market.evidence.input_id, capital, notices, split,
                        [[p.settings, case["due"], case["benchmark_return_pct"],
                          *[(case[k]["ledger_id"], case[k]["halt"]) for k in p.books]]
                         for p, case in zip(pairs, scenarios, strict=True)]])
    report = {
        "policy": _POLICY, "comparison_id": identity, "initial_cash": capital, "currency": market.evidence.currency,
        "notice_count": len(notices), "notice_input_supplied": options.notices is not None,
        "split_on": split, "scenarios": scenarios,
        "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        "limitations": [
            "Historical simulations on the original shortlist. Unobserved executions and daily bar order are unknown.",
            "Both accounts use the original gross estimate and ordinary cost hurdle. Actual costs affect sizing.",
            "Each signal cohort starts with fresh cash. Earlier exits can overlap later signals across cohorts.",
            "Per-position charges and one venue only. Idle cash earns zero interest. Sales can overlap.",
            "A halt withholds the full comparison. Closed sales before it remain descriptive.",
        ],
    }
    if peer_momentum:
        report["peer_momentum"] = True
        report["limitations"][1] = (
            "All accounts use original gross estimates and ordinary cost hurdles. Actual costs affect sizing."
        )
        report["limitations"][-1] = (
            "Complete and last_common_close describe original versus confirmed. Each additional comparison "
            "requires both named accounts to finish. Sales before any halt remain descriptive."
        )
    return report
