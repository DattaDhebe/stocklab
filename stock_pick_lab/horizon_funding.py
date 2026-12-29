"""Shared-capital counterfactuals at the exchange's original decision times."""

from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from fractions import Fraction
from itertools import pairwise, product
from pathlib import Path

from . import spacing_metrics
from .account_calendar import AccountCalendar, checked_calendar
from .action_audit import bonus_halt, price_halt, summarize_actions
from .arithmetic import research_arithmetic
from .deviation_metrics import check_vote, funded_sales
from .economics import _bar_at, _cash_arithmetic, _decimal, _mature_sessions, _raw_quote
from .evidence import _require
from .funded_matches import check_isolated, check_offer, match_accounts
from .gross_correction import check_estimate, match_returns
from .horizon_account import Account
from .horizon_account_metrics import compare_sales
from .lot_sensitivity import compare_lots
from .market_filter import TIMINGS, FilterHistory, MarketDecisions
from .notices import _schedule
from .opening_audit import OpeningLedger, attach_refusals, compare_openings
from .proposal_cash import proposal_cash
from .quantity_accounts import QuantityAudit, check_inputs
from .quantity_metrics import attach_stress
from .research import protection_levels
from .sale_labels import _plain
from .slot_costs import CostHistory
from .slot_marks import MarkHistory, summarize_marks
from .slot_screen import LISTS, SlotScreen
from .slot_stress import StressAccounts, StressScreen
from .validation import _digest
from .window_extension import WindowExtension

_POLICY = "confirmed-horizon-accounts-v1"
_ALLOCATIONS = ("rank", "skip", "optimize")
_STOPS = ("standard", "adverse")
_REVIEWS = ("first_close", "second_close")
_BASELINE = ("original", "confirmed")
_MOMENTUM = ("market", "peers")
_REFIT = ("confirmed", "refit")
_RSI = ("refit", "rsi")
_FEEDBACK = ("refit", "feedback")
_DEVIATION = ("refit", "deviation")
_SPACING = ("refit", "delayed", "spaced")
_RECENCY = ("spaced", "recent")
_SPACING_PAIRS = (("refit", "delayed"), ("delayed", "spaced"), ("refit", "spaced"))
_GROSS = ("spaced", "gross_fit")
_STOP_PAIRS = (("spaced", "stop_fit"), ("gross_fit", "stop_fit"))
_QUANTITY = ("refit", "quantity")
_CAP = ("refit", "capped")
_SLOT_PAIRS = (("original", "qualified"), ("original", "affordable"), ("qualified", "affordable"))
_JUDGMENTS = {"kept", "abstained", "profit_above_sale_rise", "at_prior", "below_prior", "below_half"}


def _account_checks(before, after, *, require_sales=False):
    """Describe one completed pair without ranking scenarios or selecting a policy."""
    gains = losses = Fraction(0)
    for sale in after.sales:
        net = Fraction(sale["net_pnl"])
        gains += max(net, 0)
        losses += max(-net, 0)
    return {
        "positive_net": after.cash > after.initial if after.sales or not require_sales else None,
        "higher_net": after.cash > before.cash if after.sales or not require_sales else None,
        "positive_expectancy": gains > losses if after.sales else None,
        "profit_factor_above_1_5": 2 * gains > 3 * losses if losses else None,
        "no_higher_drawdown": after.drawdown <= before.drawdown,
    }


def _spacing_attribution(books, accounts):
    """Isolate waiting for the fit from changing the fit on the same schedule."""
    if not all(accounts[name]["complete"] for name in _SPACING):
        return None
    refit, delayed, spaced = (books[name] for name in _SPACING)
    with _cash_arithmetic():
        wait = delayed.cash - refit.cash
        training = spaced.cash - delayed.cash
        combined = spaced.cash - refit.cash
    _require(refit.initial == delayed.initial == spaced.initial
             and Fraction(wait) + Fraction(training) == Fraction(combined),
             "Training spacing cash differences do not reconcile")
    return {"delayed_minus_refit": _plain(wait), "spaced_minus_delayed": _plain(training),
            "spaced_minus_refit": _plain(combined), "reconciled": True}


def _check_signals(view, rows):
    """Use the original session's price, identity and adjusted history for every funded offer."""
    history_by_ticker = view.signal_series(len(view.sessions) - 1) if rows and view.evidence.actions else view.series
    for row in rows:
        ticker = row.get("ticker")
        history = history_by_ticker.get(ticker, {})
        window = [_bar_at(history, ticker, d) for d in view.sessions[-15:]]
        _require(len(window) == 15 and None not in window
                 and row.get("issuer") == view.evidence.issuers.get(ticker)
                 and row.get("close") == window[-1].close and row.get("volume") == window[-1].volume
                 and row.get("lot_size") == view.evidence.lots.get(ticker),
                 "Funded offer differs from the original signal")
        levels = protection_levels(window, 3 if view.selector == "full" else 2)
        _require(row.get("levels") == levels and (row.get("stop"), row.get("target")) == tuple(map(float, levels)),
                 "Protection differs from the original signal")


def _check_judgments(rows, peer_momentum, recover_sales, rsi_momentum, positive_feedback, period, quantity_model,
                     opening_cap=False, forecast_deviation=False, training_spacing=False, gross_day=None,
                     stop_correction=False, recency=False, breadth_digest=None):
    """Validate the shared shortlist before any account can filter a rank away."""
    previous = 0
    tickers, issuers = set(), set()
    decisions = ("original", "score", "refit") if recover_sales else ("original", "score")
    for row in rows:
        rank = row.get("rank")
        _require(type(rank) is int and previous < rank <= 3, "Expected ordered original ranks")
        _require(row["ticker"] not in tickers and row["issuer"] not in issuers,
                 "Duplicate funded offer for a listing or issuer")
        tickers.add(row["ticker"])
        issuers.add(row["issuer"])
        _require(all(type(row.get(k)) is str and row[k] in _JUDGMENTS for k in decisions),
                 "Expected explicit funded selection judgments")
        if peer_momentum:
            _require(all(type(row.get(k)) is str and row[k].strip() for k in _MOMENTUM),
                     "Expected explicit market and peer judgments")
        if rsi_momentum:
            _require(type(row.get("rsi")) is str and row["rsi"] in _JUDGMENTS, "Expected an explicit RSI judgment")
        if quantity_model:
            check_inputs(row)
        if forecast_deviation:
            _require(type(row.get("deviation")) is str and row["deviation"] in _JUDGMENTS,
                     "Expected a deviation judgment")
            check_vote(row)
        if training_spacing:
            _require(all(type(row.get(k)) is str and row[k] in _JUDGMENTS for k in ("delayed", "spaced")),
                     "Expected explicit delayed and spaced judgments")
            if recency:
                from .recency import check_vote as check_recent
                check_recent(row)
            else:
                spacing_metrics.check_vote(row)
            if breadth_digest is not None:
                from .breadth_study import check_vote as check_breadth
                check_breadth(row, breadth_digest)
                if not positive_feedback:
                    check_isolated(row, period)
            if gross_day is not None:
                check_estimate(row, gross_day, stop=stop_correction)
        if positive_feedback:
            _require(type(row.get("feedback")) is str and row["feedback"] in _JUDGMENTS,
                     "Expected an explicit feedback judgment")
            check_offer(row, period)
        previous = rank


@dataclass(frozen=True)
class FundingOptions:
    allocation: str = "rank"
    stop: str = "standard"
    notices: Path | None = None
    review: str = "first_close"
    split_on: date | None = None
    grid: bool = False
    stop_fill_review: bool = False
    date_controls: bool = False

    def __post_init__(self):
        _require(type(self.date_controls) is bool, "Expected a date controls flag")
        _require(self.allocation in _ALLOCATIONS and self.stop in _STOPS and self.review in _REVIEWS
                 and type(self.grid) is bool, "Invalid funded scenario")
        _require(self.review == "first_close" or self.notices is not None, "Review delay requires issuer notices")
        _require(type(self.stop_fill_review) is bool and (not self.stop_fill_review or self.stop == "standard"),
                 "Stop fill review requires the standard stop as its baseline")


def _stop_fill_id(scenarios):
    """Bind every eligible scenario, including empty and interrupted accounts."""
    digests = []
    for case in scenarios:
        expected = case["stop"] == "standard"
        _require(("stop_fill_review" in case) == expected, "Missing or unexpected stop fill review")
        if expected:
            review = case["stop_fill_review"]
            _require(isinstance(review, dict) and isinstance(review.get("digest"), str),
                     "Missing stop fill digest")
            digests.append(review["digest"])
    return _digest(["intraday-stop-accounts-v1", digests])


def _cohorts(days, schedule, split):
    if split is None:
        return {"all": schedule}
    _require(type(split) is date and days[schedule[0]] < split <= days[schedule[-1]],
             "Choose a split after the first and no later than the last signal date")
    return {"earlier": tuple(i for i in schedule if days[i] < split),
            "later": tuple(i for i in schedule if days[i] >= split)}


def _released_schedule(days, schedule, lengths, before):
    """Reserve only complete planned windows, irrespective of the observed exit."""
    _require(type(before) is date and days[schedule[0]] < before <= days[-1],
             "Choose a release boundary after the first signal and within the original calendar")
    end = bisect_left(days, before) - 1
    prior = tuple(i for i in schedule if i <= end)
    eligible = {}
    counts = {}
    for name, length in lengths.items():
        indexes = tuple(i for i in prior if i + length <= end)
        counts[name] = {"eligible_dates": len(indexes), "excluded_dates": len(schedule) - len(indexes),
                        "crossing_dates": len(prior) - len(indexes), "later_dates": len(schedule) - len(prior),
                        "unavailable": None if indexes else "no_full_windows"}
        if indexes:
            eligible[name] = indexes
    return end, eligible, counts


class _Pair:
    def __init__(self, days, cohort, indexes, horizon, length, costs, terms, capital, scenario, notices, detail,
                 methods, quantity_pools, first_year, order_review=False, dependence=False, *, stress_study=False,
                 through=None):
        allocation, stop, review = scenario
        _require(stop in (*_STOPS, "intraday") and (stop != "intraday" or methods == _BASELINE),
                 "Expected a supported stop scenario and comparison accounts")
        self.settings = {"cohort": cohort, "horizon": horizon, "costs": costs, "allocation": allocation,
                         "stop": stop, "review": review, "first_signal": str(days[indexes[0]]),
                         "last_signal": str(days[indexes[-1]]), "planned_dates": len(indexes)}
        self.indexes = frozenset(indexes)
        self.date_controls = None
        self.first = indexes[0]
        self.end = indexes[-1] + length
        if through is not None:
            _require(self.end <= through < len(days), "A release account must allow its last full window")
            self.end = through
        self.length = length
        self.due = days[self.end] if self.end < len(days) else None
        self.benchmark = replace(terms, benchmark_gross=capital) if terms.charges else terms
        self.index_open = self.index_close = self.common = self.through = None
        pairs = (_REFIT, _RSI, _FEEDBACK, _DEVIATION, _QUANTITY, _CAP, *_SPACING_PAIRS, _GROSS, *_STOP_PAIRS,
                 _RECENCY, ("spaced", "breadth"), *_SLOT_PAIRS, *(("original", k) for k in TIMINGS))
        self.common_by_pair = {p: None for p in pairs if p[1] in methods}
        self.forecasts = {} if "deviation" in methods or "spaced" in methods else None
        self.index_gap = False
        match = ("feedback" in methods and allocation == "rank" and stop == "standard"
                 and review in ("first_close", "none"))
        self.samples = [] if match else None
        self.quantity = ({name: QuantityAudit(quantity_pools, horizon, terms, first_year, name == "quantity", detail)
                          for name in _QUANTITY} if quantity_pools is not None else {})
        self.detail = detail
        self.order_review = order_review
        self.filters = {k: MarketDecisions(k) for k in TIMINGS if k in methods}
        self.slots = {key: {} for key in LISTS} if "affordable" in methods else {}
        self.marks = MarkHistory(_SLOT_PAIRS) if self.slots else None
        self.last_signal = days[indexes[-1]]
        self.halts = {}
        self.books = {
            name: Account(capital, terms, allocation, stop == "adverse", notices,
                          "original" if name in self.filters or name in self.slots else name, detail,
                          intraday_stop=stop == "intraday",
                          omission=self.filters[name].veto if name in self.filters else None,
                          slot_repricing=name in self.slots,
                          order_review=order_review or (dependence and name == "spaced"),
                          track=(match and name in _FEEDBACK) or (dependence and name == "spaced")
                          or (order_review and "breadth" in methods and name in ("spaced", "breadth"))
                          or name in self.slots or name in self.filters or (name == "original" and bool(self.filters)),
                          quantity_audit=self.quantity.get(name),
                          openings=OpeningLedger(name == "capped") if "capped" in methods and name in _CAP else None)
            for name in methods
        }
        self.calendars = {name: AccountCalendar(capital) for name in self.books}
        _require(type(stress_study) is bool and (not stress_study or self.slots), "Expected a funded slot study")
        self.stress = StressAccounts(self.books["affordable"], detail) if stress_study else None
        # Only compare controls whose original ranked rows go straight to
        # reserve. The second account owns every holding, refusal and invoice.
        self.filtered = {
            name: Account(capital, terms, allocation, stop == "adverse", notices, name, detail,
                          order_review=True, lot_filter=True)
            for name in (*_BASELINE, "spaced") if order_review and name in methods
        }

    def _common_close(self, day, names, previous):
        if any(self.books[name].last != day for name in names):
            return previous
        return {"date": str(day), **{
            name: {"equity": float(self.books[name].equity),
                   "max_drawdown_pct": float(100 * self.books[name].drawdown),
                   "completed": len(self.books[name].sales)} for name in names
        }}

    def step(self, i, view, batch, period, opened, cache, conditions=None, selections=None):
        day = view.as_of
        self.through = day
        if i > self.first:
            bar, _ = _raw_quote(view, view.benchmark, day)
            if bar is None or not view.evidence.calendar_allows_fill(day):
                self.index_gap = True
            else:
                if i == self.first + 1:
                    self.index_open = bar.open
                self.index_close = bar.close
        for name, book in self.books.items():
            if book.terms.bps is None:
                book.stop(day, "costs_unknown")
            book.close(view)
            if book.last == day:
                self.calendars[name].observe(day, book)
            if name in self.slots and book.halt and (record := bonus_halt(book, view, self.slots[name])):
                self.halts[name] = record
        for book in self.filtered.values():
            if book.terms.bps is None:
                book.stop(day, "costs_unknown")
            book.close(view)
        # A halt in a third account must not shorten either pair's known history.
        self.common = self._common_close(day, _BASELINE, self.common)
        for pair, previous in self.common_by_pair.items():
            self.common_by_pair[pair] = self._common_close(day, pair, previous)
        if self.marks is not None:
            self.marks.observe(view, self.books)
        if self.stress is not None:
            self.stress.close(view)
        if self.date_controls is not None:
            self.date_controls.close(view)
        if i not in self.indexes:
            return
        gap = None
        if i not in batch:
            gap = "open_reservation" if str(day) in opened else "missing_reservation"
        elif batch[i] is None or len(period) != self.length:
            gap = "outside_calendar"
        rows = batch.get(i) or ()
        if self.samples is not None:
            self.samples.append((day, rows, gap))
        if self.forecasts is not None:
            for row in rows:
                key = str(day), row["ticker"], row["issuer"]
                _require(key not in self.forecasts, "Duplicate funded forecast")
                self.forecasts[key] = row
        revised = {}
        if "feedback" in self.books or self.forecasts is not None or self.settings["stop"] == "intraday":
            # The book sees frozen votes only. Even the allocator for a
            # different control must never receive a later isolated outcome.
            excluded = {"feedback_models", "isolated", "deviation_models", "deviation_adjusted",
                        "spacing_models", "spacing_active", "refit_active", "gross_estimate", "gross_fit",
                        "stop_estimate", "stop_fit", "recency_models", "breadth_models", "breadth_digest"}
            for name, key in (("gross_fit", "gross_estimate"), ("stop_fit", "stop_estimate")):
                if name in self.books:
                    revised[name] = [row[key].corrected for row in rows]
            rows = [{k: v for k, v in row.items() if k not in excluded} for row in rows]
        if not gap:
            for gate in self.filters.values():
                gate.observe(self.books["original"], day, rows, conditions)
        for name, book in self.books.items():
            if gap:
                book.stop(day, gap)
            elif name in self.slots:
                if book.halt is not None:
                    continue
                _require(selections is not None, "Missing frozen shortlist")
                chosen = selections[name]
                for row in chosen:
                    key = str(day), row["ticker"], row["issuer"]
                    _require(key not in self.slots[name], "Duplicate shortlist forecast")
                    self.slots[name][key] = {k: row[k] for k in ("rank", "screen_rank", "forecast")}
                # Preserve the original ledger, including negative calls. The
                # two alternatives submit their final lists once at this close.
                book.reserve(view, rows if name == "original" else chosen, period, cache)
            elif name in revised:
                # Never share mutable proposals or later outcomes with the other books.
                adjusted = [{**row, "expected_gross": value, name: row["spaced"]}
                            for row, value in zip(rows, revised[name], strict=True)]
                book.reserve(view, adjusted, period, cache)
            else:
                book.reserve(view, rows, period, cache)
        if self.stress is not None:
            self.stress.reserve(view, period, cache, selections, gap)
        if self.date_controls is not None:
            self.date_controls.reserve(view, rows, period, cache, gap)
        for book in self.filtered.values():
            if gap:
                book.stop(day, gap)
            else:
                book.reserve(view, rows, period, cache)

    def _difference(self, accounts, before, after):
        if not (accounts[before]["complete"] and accounts[after]["complete"]):
            return None
        def sales(name):
            rows = self.books[name].sales
            if (before, after) not in _SLOT_PAIRS:
                return rows
            # A shared purchase can change slots while keeping its full-screen rank.
            lookup = self.slots[name]
            return [dict(r, rank=lookup[r["signal_date"], r["ticker"], r["issuer"]]["screen_rank"]) for r in rows]
        bridge = compare_sales(sales(before), sales(after))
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
        for name, data in accounts.items():
            data["calendar"] = self.calendars[name].report(complete=data["complete"], ledger_id=data["ledger_id"])
            checked_calendar(data)
        bridge = self._difference(accounts, "original", "confirmed")
        complete = bridge is not None
        extra = {}
        if self.slots:
            from .slot_metrics import slot_sales
            if self.stress is not None:
                extra["slot_stress"] = self.stress.report(self.due, self.last_signal, benchmark, self.settings)
            extra["slot_marks"] = self.marks.report(self.books, due=self.due, last_signal=self.last_signal)
            if self.halts:
                control = self.books["original"].cash if accounts["original"]["complete"] else None
                extra["action_audit"] = {k: price_halt(v, self.books[k].terms, control)
                                         for k, v in self.halts.items()}
            extra["slot_sales"] = {k: slot_sales(self.books[k], v, settled=accounts[k]["complete"])
                                   for k, v in self.slots.items()}
            purchases = {k: {key for key, event in self.books[k].trail.items() if event[0] in ("entry", "completed")}
                         for k in self.slots}
            extra["slot_purchases"] = {
                f"{new}_vs_{old}": {
                    "shared": len(purchases[new] & purchases[old]), "added": len(purchases[new] - purchases[old]),
                    "omitted": len(purchases[old] - purchases[new]),
                    "settled": accounts[old]["complete"] and accounts[new]["complete"],
                } for old, new in _SLOT_PAIRS}
        if "market" in accounts:
            for before, after in (("original", "market"), ("original", "peers"), ("market", "peers")):
                extra[f"{after}_vs_{before}"] = self._difference(accounts, before, after)
        for (old, new), common in self.common_by_pair.items():
            unavailable = new == "quantity" and accounts[new]["reasons"].get("quantity_unavailable")
            change = None if unavailable else self._difference(accounts, old, new)
            if change is not None:
                before, after = self.books[old], self.books[new]
                change.update(return_change_pp=float(100 * (after.cash - before.cash) / before.initial),
                              max_drawdown_change_pp=float(100 * (after.drawdown - before.drawdown)))
                if new in ("rsi", "feedback", "deviation", "quantity", "delayed", "spaced", "gross_fit", "recent",
                           "breadth", "qualified", "affordable", *TIMINGS):
                    change["checks"] = _account_checks(before, after, require_sales=new != "rsi")
                    if (old, new) in _SLOT_PAIRS and (not before.sales or not after.sales):
                        change["checks"].update(higher_net=None, no_higher_drawdown=None)
                if new == "quantity":
                    change["checks"]["at_least_control_net"] = after.cash >= before.cash if after.sales else None
                if new in ("capped", "stop_fit"):
                    change["checks"] = _account_checks(before, after)
            if new == "capped":
                extra["opening_audit"] = compare_openings(self.books[old], self.books[new], change, self.detail)
            label = (f"{new}_vs_{old}" if (old, new) in (*_SLOT_PAIRS, ("refit", "spaced")) or new == "stop_fit"
                     else new)
            extra[label + "_last_common_close"] = common
            extra[f"{new}_vs_{old}"] = change
        if self.filters:
            extra["market_checks"] = {
                name: gate.report(self.books["original"], self.books[name],
                                  extra[name + "_vs_original"] is not None, self.detail)
                for name, gate in self.filters.items()
            }
        if self.samples is not None:
            extra["funded_matches"] = match_accounts(self.samples, self.settings["costs"], self.books, accounts)
        if "deviation" in self.books:
            extra["deviation_matches"] = funded_sales(self.forecasts, self.books)
        if "spaced" in self.books:
            extra["spacing_matches"] = spacing_metrics.funded_sales(self.forecasts, self.books)
            extra["spacing_attribution"] = _spacing_attribution(self.books, accounts)
        if "recent" in self.books:
            from .recency import funded_sales as match_recent
            extra["recency_matches"] = match_recent(self.forecasts, self.books)
        if "breadth" in self.books:
            from .breadth_study import funded_sales as match_breadth
            extra["breadth_matches"] = match_breadth(self.forecasts, self.books)
        if "gross_fit" in self.books:
            extra["gross_matches"] = match_returns(self.forecasts, self.books)
        if "stop_fit" in self.books:
            extra["stop_matches"] = match_returns(self.forecasts, self.books, stop=True)
        if self.order_review:
            extra["order_review"] = {name: book.order_report() for name, book in self.books.items()}
            extra["lot_comparison"] = {
                name: compare_lots(self.books[name], book, accounts[name], extra["order_review"][name],
                                   self.due, benchmark)
                for name, book in self.filtered.items()
            }
            if "breadth" in self.books:
                from .breadth_study import order_path
                extra["breadth_orders"] = {
                    k: order_path(self.forecasts, self.books[k], extra["order_review"][k], self.settings["costs"])
                    for k in ("spaced", "breadth")}
        if self.quantity:
            extra["quantity_audit"] = {name: audit.report(self.books[name]) for name, audit in self.quantity.items()}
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
                     *, original_span=None, replay_id=None, peer_momentum=False, recover_sales=False,
                     rsi_momentum=False, positive_feedback=False, quantity_pools=None, opening_cap=False,
                     forecast_deviation=False, training_spacing=False, gross_correction=False, order_review=False,
                     account_dependence=False, stop_correction=False, recency=False, market_filter=False,
                     breadth_gap=False, slot_history=None, release_before: date | None = None):
    """Replay original and confirmed batches with optional alternative accounts."""
    _require(isinstance(options, FundingOptions) and isinstance(schedule, (tuple, list, range)) and schedule,
             "Expected a planned funded comparison schedule")
    _require(type(peer_momentum) is bool, "Expected an explicit peer momentum flag")
    _require(type(recover_sales) is bool, "Expected an explicit sale recovery flag")
    _require(type(rsi_momentum) is bool, "Expected an explicit RSI momentum flag")
    _require(type(positive_feedback) is bool, "Expected an explicit positive feedback flag")
    _require(type(forecast_deviation) is bool, "Expected an explicit forecast deviation flag")
    _require(type(training_spacing) is bool, "Expected an explicit training spacing flag")
    _require(type(gross_correction) is bool and type(order_review) is bool,
             "Use explicit gross correction and order review flags")
    _require(type(account_dependence) is bool, "Expected an explicit account dependence flag")
    _require(type(stop_correction) is bool, "Expected an explicit stop correction flag")
    gross_correction = gross_correction or stop_correction
    _require(type(recency) is bool, "Expected an explicit recency flag")
    _require(type(market_filter) is bool, "Expected an explicit market filter flag")
    _require(type(breadth_gap) is bool, "Expected an explicit breadth gap flag")
    training_spacing = training_spacing or gross_correction or account_dependence or recency or breadth_gap
    _require(type(opening_cap) is bool, "Expected an explicit opening price flag")
    quantity_model = quantity_pools is not None
    _require(terms.keys() == {"normal", "doubled"}
             and terms["normal"].multiple == 1 and replace(terms["normal"], multiple=2) == terms["doubled"],
             "Supply matched ordinary and doubled terms")
    if quantity_model:
        _require(callable(getattr(quantity_pools, "estimate", None)), "Supply annual quantity estimates")
    recover_sales = (recover_sales or rsi_momentum or positive_feedback or forecast_deviation or training_spacing
                     or quantity_model or opening_cap)
    methods = _BASELINE + (_MOMENTUM if peer_momentum else ()) + (("refit",) if recover_sales else ())
    if rsi_momentum:
        methods += ("rsi",)
    if positive_feedback:
        methods += ("feedback",)
    if forecast_deviation:
        methods += ("deviation",)
    if training_spacing:
        methods += ("delayed", "spaced")
    if recency:
        methods += ("recent",)
    if breadth_gap:
        from .breadth_study import BreadthHistory
        participation = BreadthHistory(0)
        methods += ("breadth",)
    if gross_correction:
        methods += ("gross_fit",)
    if stop_correction:
        methods += ("stop_fit",)
    if quantity_model:
        methods += ("quantity",)
    if opening_cap:
        methods += ("capped",)
    conditions = FilterHistory(detail_limit) if market_filter else None
    if market_filter:
        methods += TIMINGS
    slots = None
    if slot_history is not None:
        from .history import ForecastHistory
        from .screen_forecasts import screen_forecasts
        _require(isinstance(slot_history, ForecastHistory) and tuple(schedule) == slot_history.planned_indexes
                 and slot_history.study_capital == capital and original_span == slot_history.horizon_calendar_sessions,
                 "Use the original screen schedule, calendar and capital")
        slots = SlotScreen(detail_limit, split_on=options.split_on)
        stress = StressScreen(detail_limit, split_on=options.split_on)
        methods += LISTS[1:]
    days = tuple(market.evidence._source.calendar)
    first_allowed = 1 if market_filter or breadth_gap else 0
    _require(all(type(i) is int and first_allowed <= i < len(days) for i in schedule)
             and all(a < b for a, b in pairwise(schedule)),
             "Expected a strictly increasing market schedule inside the calendar")
    if original_span is not None:
        _require(type(original_span) is int and schedule[-1] < schedule[0] + original_span <= len(days),
                 "Expected the schedule inside the original release calendar")
        days = days[:schedule[0] + original_span]
    # Numeric aliases such as 252.0 otherwise match an integer session on lookup.
    for name in lengths:
        batch = offers.get(name)
        _require(isinstance(batch, Mapping) and all(type(i) is int for i in batch),
                 "Expected integer schedule indexes for funded offers")
    if release_before is not None:
        end, eligible, counts = _released_schedule(days, schedule, lengths, release_before)
    cohorts = _cohorts(days, schedule, options.split_on)
    scheduled = frozenset(schedule)
    notices, active = _notices(market, options.notices)
    primary = (options.allocation, options.stop, options.review if options.notices else "none")
    variants = list(product(_ALLOCATIONS, _STOPS, active)) if options.grid else [primary]
    initial = _decimal(capital)
    companions = {}
    mature = len(_mature_sessions(market))
    if options.date_controls:
        from .date_controls import DateControls, controls_id

    def new_pairs(group, name, indexes, through=None):
        requested = [
            _Pair(days, group, indexes, name, lengths[name], cost, model, initial, variant, active[variant[2]],
                  detail_limit if variant == primary else 0, methods, quantity_pools, days[schedule[0]].year,
                  order_review, account_dependence and variant[0] == "rank", stress_study=slots is not None,
                  through=through)
            for cost, model in terms.items() for variant in variants
        ]
        if options.date_controls:
            for pair in requested:
                pair.date_controls = DateControls(pair, days, offers[name], mature)
        if options.stop_fill_review:
            for pair in requested:
                settings = pair.settings
                if settings["stop"] != "standard":
                    continue
                review, cost = settings["review"], settings["costs"]
                companions[pair] = _Pair(
                    days, group, indexes, name, lengths[name], cost, terms[cost], initial,
                    (settings["allocation"], "intraday", review), active[review], 0, _BASELINE,
                    None, days[schedule[0]].year, through=through)
        return requested

    def reports(group):
        cases = []
        for pair in group:
            case = pair.report()
            if pair.date_controls is not None:
                case["date_controls"] = pair.date_controls.report(case)
            if pair in companions:
                from .stop_fill_review import stop_fill_review
                case["stop_fill_review"] = stop_fill_review(pair, companions[pair], case)
            cases.append(case)
        return cases

    pairs = [p for group, dates in cohorts.items() for name in lengths for p in new_pairs(group, name, dates)]
    released = []
    controls = []
    extension = None
    if release_before is not None:
        released = [p for name, indexes in eligible.items() for p in new_pairs("released", name, indexes, end)]
        if lengths.get("swing") == 15 and lengths.get("positional") == 90:
            common = eligible.get("positional", ())
            swing = [p for p in released if p.settings["horizon"] == "swing"]
            if common and len(common) < len(eligible["swing"]):
                # Independent controls keep settling after their last signal.
                # Their valuation date and benchmark match the longer schedule.
                controls = [
                    _Pair(days, "released", common, "swing", 15, cost, model, initial, variant,
                          active[variant[2]], 0, _BASELINE, None, days[schedule[0]].year, through=end)
                    for cost, model in terms.items() for variant in variants
                ]
            extension = WindowExtension(swing, controls, common)
    cost_history = CostHistory(pairs) if slots is not None else None
    runs = list(pairs)
    if account_dependence:
        from .account_dependence import Dependence

        # Complete the rank controls privately to this comparison. The user's
        # chosen portfolio and displayed scenario list stay unchanged.
        for variant in product(("rank",), _STOPS, active):
            if variant in variants:
                continue
            runs.extend(
                _Pair(days, group, dates, name, length, cost, model, initial, variant, active[variant[2]],
                      0, ("original", "confirmed", "refit", "delayed", "spaced"), None, days[schedule[0]].year,
                      dependence=True)
                for group, dates in cohorts.items() for name, length in lengths.items()
                for cost, model in terms.items()
            )
        audit = Dependence(market, days, offers, schedule, notices, detail_limit)
    # Replay each companion against the same dated view. Keep the release
    # boundary separate from any partially observed final session.
    ordinary = runs + [companions[p] for p in pairs if p in companions]
    timeline = ordinary + released + controls + [companions[p] for p in released if p in companions]
    last = min(len(market.sessions), len(days), max(pair.end for pair in timeline) + 1)
    for i in range(schedule[0], last):
        if i >= mature:
            # Even an account that sold early cannot finish a scheduled
            # window before the decision clock. Open lots still require
            # an explicit standard session to verify their next mark.
            _require(not any(book.lots and not book.halt for pair in ordinary if pair.first <= i <= pair.end
                             for book in pair.books.values()), "Expected the next session at its own standard decision")
            break
        # Project once for all portfolios and discard after this session.
        view = market.at(i).market(market.min_turnover, selector=market.selector)
        observation = conditions.record(view) if conditions is not None and i in scheduled else None
        breadth_digest = participation.record(view)["digest"] if breadth_gap and i in scheduled else None
        periods = {name: days[i + 1:i + length + 1] for name, length in lengths.items()}
        selections = {}
        pool = None
        if slots is not None and i in scheduled and i in slot_history._records:
            pool = screen_forecasts(view, slot_history, i)
            _check_signals(view, pool)
        for name in lengths:
            rows = offers[name].get(i)
            if rows is not None and i in scheduled:
                _require(isinstance(rows, Sequence) and all(isinstance(row, Mapping) for row in rows),
                         "Expected an ordered sequence of funded offers")
                _check_signals(view, rows)
                _check_judgments(rows, peer_momentum, recover_sales, rsi_momentum,
                                 positive_feedback, periods[name] if i + lengths[name] < mature else None,
                                 quantity_model, opening_cap, forecast_deviation, training_spacing,
                                 days[i] if gross_correction else None, stop_correction, recency, breadth_digest)
                if pool is not None:
                    selections[name] = slots.freeze(view, pool, name, rows, terms["normal"], initial, stress=stress)
        cache = {}
        for pair in timeline:
            if pair.first <= i <= pair.end:
                name = pair.settings["horizon"]
                pair.step(i, view, offers[name], periods[name], opened, cache, observation, selections.get(name))
        if extension is not None:
            extension.observe(i)
        if cost_history is not None:
            cost_history.observe(i, view.as_of)
    for model in terms.values():
        model.check(market, None, capital)
    scenarios = reports(pairs)
    if quantity_model:
        attach_stress(pairs, scenarios)
    if opening_cap:
        attach_refusals(pairs, scenarios)
    split = str(options.split_on) if options.split_on else None
    identity = _digest([_POLICY, replay_id, market.evidence.input_id, capital, notices, split,
                        [[p.settings, case["due"], case["benchmark_return_pct"],
                          *[(case[k]["ledger_id"], case[k]["halt"]) for k in p.books]]
                         for p, case in zip(pairs, scenarios, strict=True)]])
    if opening_cap:
        identity = _digest([identity, "slipped-opening-cap-v1",
                            [(s["opening_audit"] or {}).get("digest") for s in scenarios]])
    if order_review:
        identity = _digest([identity, "closing-order-review-v2",
                            [{k: v["digest"] for k, v in s["order_review"].items()} for s in scenarios],
                            [{k: v["digest"] for k, v in s["lot_comparison"].items()} for s in scenarios]])
    if conditions is not None:
        identity = _digest([identity, conditions.report()["policy"], conditions.report()["digest"]])
    if breadth_gap:
        identity = _digest([identity, participation.report()["method"], participation.report()["digest"]])
    if slots is not None:
        screen = slots.report()
        marks = summarize_marks(scenarios)
        cost_comparisons = cost_history.report()
        stress_screen = stress.report()
        identity = _digest([identity, screen["policy"], screen["digest"], marks["digest"], cost_comparisons["digest"],
                            stress_screen["policy"], stress_screen["digest"], [s["slot_stress"]["digest"] for s in scenarios]])
        actions = summarize_actions(scenarios)
        if actions["halts"]:
            identity = _digest([identity, actions["policy"], actions["digest"]])
    if account_dependence:
        dependence = audit.review([p for p in runs if p.settings["allocation"] == "rank"])
        identity = _digest([identity, dependence["policy"], dependence["digest"]])
    report = {
        "policy": _POLICY, "comparison_id": identity, "initial_cash": capital, "currency": market.evidence.currency,
        "notice_count": len(notices), "notice_input_supplied": options.notices is not None,
        "split_on": split, "scenarios": scenarios,
        "proposal_cash": proposal_cash(pairs, scenarios, offers),
        "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        "limitations": [
            "Historical simulations on the original shortlist. Unobserved executions and daily bar order are unknown.",
            "Both accounts use the original gross estimate and ordinary cost hurdle. Actual costs affect sizing.",
            "Each signal cohort starts with fresh cash. Earlier exits can overlap later signals across cohorts.",
            ("A calendar row covers observed closes in one account. Equity includes open positions. "
             "Sale net and charges use the exit year. Removing the best sale quarter fixes all other fills."),
            "Per-position charges and one venue only. Idle cash earns zero interest. Sales can overlap.",
            "A halt withholds the full comparison. Closed sales before it remain descriptive.",
        ],
    }
    if account_dependence:
        report["account_dependence"] = dependence
    if options.stop_fill_review:
        report["stop_fill_id"] = _stop_fill_id(scenarios)
        report["comparison_id"] = _digest([identity, report["stop_fill_id"]])
        report["limitations"].insert(
            -1,
            "A stop reached after opening above it sells at the session low in a separate account. "
            "Opening gaps keep the opening price. Daily bars cannot verify either execution.")
    if options.date_controls:
        report["date_controls_id"] = controls_id(scenarios)
        report["comparison_id"] = _digest([report["comparison_id"], report["date_controls_id"]])
        report["limitations"].insert(
            -1, "Date controls keep original offers on days with one or two confirmations. "
            "Rotated schedules use later decisions within the quarter. They are dependent historical comparisons.")
    if release_before is not None:
        cases = reports(released)
        if quantity_model:
            attach_stress(released, cases)
        if opening_cap:
            attach_refusals(released, cases)
        report["release_review"] = {
            "before": str(release_before), "through": str(days[end]), "horizons": counts, "scenarios": cases,
            "initial_cash": capital, "currency": market.evidence.currency,
            "notice_input_supplied": options.notices is not None,
            "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        }
        if options.stop_fill_review:
            report["release_review"]["stop_fill_id"] = _stop_fill_id(cases)
        if options.date_controls:
            report["release_review"]["date_controls_id"] = controls_id(cases)
        if extension is not None:
            extra = extension.report()
            if extra["status"] == "no_swing_windows":
                extra["through"] = str(days[end])
            report["release_review"]["window_extension"] = extra
            report["release_review"]["window_extension_id"] = _digest([str(release_before), extra])
    if peer_momentum:
        report["peer_momentum"] = True
    if peer_momentum or recover_sales or market_filter or slots is not None:
        report["limitations"][1] = (
            "All accounts use original gross estimates and ordinary cost hurdles. Actual costs affect sizing."
        )
        report["limitations"][-1] = (
            "Complete and last_common_close describe original versus confirmed. Each additional comparison "
            "requires both named accounts to finish. Sales before any halt remain descriptive."
        )
    if slots is not None:
        from .slot_review import slot_review
        report["slot_screen"] = screen
        report["slot_review"] = slot_review(pairs, scenarios, split, options.notices is not None)
        report["slot_review"]["action_audit"] = actions
        report["slot_review"]["mark_comparisons"] = marks
        report["slot_review"]["cost_comparisons"] = cost_comparisons
        report["stress_examples"] = {
            name: {key: stress_screen[name].pop(key) for key in ("details", "omitted")}
            for name in lengths
        }
        report["slot_review"]["stress_screen"] = stress_screen
        report["slot_review"]["limitations"].append(
            "Guarded, rescreened and ranked test doubled costs at each account's proposed quantity before "
            "reserving cash. They pay the scenario rates. The ranked list uses the lower standalone gain. "
            "No purchase probability is assumed. These comparisons cannot validate or train a model.")
        report["limitations"][1] = (
            "The three original shortlists keep ordinary cost hurdles. Only the separate slot_stress accounts "
            "test the doubled hurdle. Actual costs affect sizing and settlement in every account.")
        report["slot_review"]["limitations"].append(
            "Compare costs only through the last close booked by all six accounts. Repricing fixes the original "
            "purchases and exits and assumes proportional income when resizing. It cannot establish affordability, "
            "execution or accuracy. Exclude these comparisons from training.")
        if actions["halts"]:
            report["slot_review"]["limitations"].append(
                "A bonus scenario assumes immediate delivery and sale at the slipped high, then idle cash. "
                "It verifies neither delivery nor execution. Repeated scenarios can reflect one event.")
        report["limitations"][0] = (
            "Historical simulations. Qualified and affordable can use reconstructed lower ranks. "
            "Only the original top three carry archived horizon forecasts.")
    if breadth_gap:
        report["breadth_gap"] = True
        report["breadth_digest"] = participation.report()["digest"]
        report["limitations"].append(
            "Breadth compares each account's purchases with both probability forecasts. The spaced control "
            "uses the same release dates and sizing estimates.")
    if recover_sales:
        report["recover_sales"] = True
        report["limitations"].append(
            "Refit and score confirmations can only veto original offers. Changes are refit minus confirmed. "
            "The refit_last_common_close field gives the last valuation shared by these two accounts."
        )
    if rsi_momentum:
        report["rsi_momentum"] = True
        report["limitations"].append(
            "RSI is an alternative veto on the same original ranks. Its comparison is RSI minus refit "
            "and requires both accounts to finish. Inspect rsi_last_common_close for partial paths."
        )
    if positive_feedback:
        report["positive_feedback"] = True
        report["limitations"].append(
            "Feedback only vetoes original offers. Feedback minus refit requires two complete accounts. "
            "The matched sales describe historical selection and can overlap. They are not independent evidence."
        )
    if forecast_deviation:
        report["forecast_deviation"] = True
        report["limitations"].append(
            "Deviation minus refit compares two accounts on the same offers. Each deviation_matches sample "
            "scores both forecasts on one account's settled purchases, including sales before a halt.")
    if training_spacing:
        report["training_spacing"] = True
        report["limitations"].append(
            "Delayed minus refit measures waiting. Spaced minus delayed measures the change in training "
            "on that schedule. The cash attribution needs all three accounts to finish. Each spacing_matches "
            "sample describes only the named account's completed sales.")
    if recency:
        report["recency"] = True
        report["limitations"].append(
            "Recent minus spaced changes probability weights only. Inspect recency_matches on each account's "
            "own completed sales. Both alternatives can only veto original purchases.")
    if gross_correction:
        report["gross_correction"] = True
        report["limitations"][1] = (
            "Only gross_fit changes the estimated return for costs and allocation. Both gross_fit and spaced "
            "require the same probability judgments. Actual costs affect sizing. Hurdle rates stay ordinary.")
        report["limitations"].append(
            "gross_matches compares both prior estimates on each named account's actual simulated sales. "
            "These price changes exclude distributions. Settled account profit includes paid income.")
    if stop_correction:
        report["stop_correction"] = True
        report["limitations"][1] = (
            "Spaced, gross_fit and stop_fit share probability votes, original stops and ordinary cost hurdles. "
            "Only the return estimates used for costs and allocation differ. Actual costs affect sizing.")
        report["limitations"].append(
            "stop_matches compares all three forecasts on each account's own settled sales. "
            "Use both paired account comparisons to see the effect on cash and drawdown.")
    if order_review:
        report["order_review"] = True
        report["limitations"].append(
            "The one-lot comparison reruns original, confirmed and available spaced accounts independently. "
            "The filter rejects an order if one lot less leaves no positive size or gain. It never resizes it. "
            "Removing historical sales alone ignores changes to funding and later holdings.")
        report["limitations"].append(
            "Closing quantities are proposals. Check later openings, unresolved positions and completed sales "
            "before interpreting costs. A proposal that never reached sizing has no quantity.")
    if quantity_model:
        report["quantity_model"] = True
        report["limitations"].append(
            "Quantity tests the proposed shares at doubled costs after refit confirmation. An unavailable "
            "estimate withholds the proposal and the account comparison. Fixed fills need not remain affordable."
        )
    if opening_cap:
        report["opening_cap"] = True
        report["limitations"].append(
            "Capped entries require the slipped opening to be at or below the action-adjusted signal close. "
            "Compare completed accounts with refit. A refusal can change later positions and cash. "
            "Repricing the original fills does not establish availability or profitability.")
    if conditions is not None:
        report["market_filter"] = conditions.report()
        report["limitations"].append(
            "Previous-session and same-close observations can only block new original proposals. "
            "Unavailable observations withhold proposals and cannot establish a protective effect. "
            "The two checks reuse prices and are dependent historical scenarios.")
    return report
