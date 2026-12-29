"""Historical, independent sale paths for a verified set of recorded forecasts."""

from collections import Counter, deque
from dataclasses import replace
from datetime import date
from heapq import merge
from itertools import groupby
from operator import itemgetter

from .arithmetic import research_arithmetic
from .coverage import decision_coverage, decision_gap
from .economics import _bar_at, _decimal, _mature_sessions, _terms
from .evidence import EvidenceMarket, _label, _require
from .forecasts import _reservation_set_id
from .history import ForecastHistory
from .horizon_benchmark import OutcomeEvidence
from .horizon_coverage import session_coverage, window_views
from .horizon_funding import FundingOptions, compare_accounts
from .horizon_metrics import summarize
from .horizon_model import _measurements
from .horizon_recovery import Recovery
from .horizon_sale import _sale_request, replay_sale
from .horizon_walk import AdjustedSales, WalkForward, _TrainingWindow
from .peer_context import peer_context
from .peer_learning import PeerWalk
from .peer_metrics import PeerComparison
from .provenance import implementation_pin
from .research import protection_levels
from .rsi_momentum import feature
from .sale_labels import _same
from .validation import _digest

_PERIODS = {"swing": 15, "positional": 90}
_VIEWS = ("original", "latest")
_COSTS = ("normal", "doubled")


def _retry_counts():
    return {name: Counter(reviewed=0, blocked_targets=0, premature_openings=0,
                          delayed_offers=0, completed_retries=0, unresolved_after_refusal=0)
            for name in _COSTS}


def _record_retries(counts, outcomes):
    for cost, totals in counts.items():
        sale = outcomes[cost]
        totals["reviewed"] += 1
        if sale["target_refusal_received_at"] is not None:
            totals["blocked_targets"] += 1
            premature = sum(a.get("after_refusal") is False for a in sale["attempts"])
            totals["premature_openings"] += premature
            totals["delayed_offers"] += any(a["blocked_by"] == "target_retry_not_yet_known"
                                            for a in sale["attempts"])
            totals["completed_retries"] += sale["retry_opened_at"] is not None
            totals["unresolved_after_refusal"] += sale["status"] == "unresolved"


class _Vintage:
    """Keep incomplete windows in the audit and outside the performance denominator."""

    def __init__(self):
        self.gaps = Counter()
        self.gap_sessions = 0
        self.session_reasons = Counter()
        self.excluded = {name: Counter() for name in _COSTS}
        self.evidence = {cost: {key: OutcomeEvidence() for key in ("included", "excluded")} for cost in _COSTS}
        self.observations = {name: [] for name in _COSTS}

    def include(self, forecast, result, *, signal_date=None):
        if signal_date is not None:
            _require(forecast.get("signal_date", signal_date) == signal_date, "Conflicting forecast dates")
            forecast = dict(forecast, signal_date=signal_date)
        complete = result["coverage"]["complete"]
        if not complete:
            self.gaps[result["coverage"]["reason"]] += 1
            self.gap_sessions += len(result["session_gaps"])
            for gap in result["session_gaps"]:
                self.session_reasons.update(gap["reasons"])
        for name in _COSTS:
            sale = result[name]
            self.evidence[name]["included" if complete else "excluded"].add(sale)
            if complete:
                self.observations[name].append((forecast, sale, result["benchmark"][name]))
            else:
                self.excluded[name][sale["status"]] += 1

    def report(self):
        result = {"complete_paths": len(self.observations["normal"]), "excluded_paths": sum(self.gaps.values()),
                  "gap_reasons": dict(self.gaps), "gap_sessions": self.gap_sessions,
                  "session_gap_reasons": dict(self.session_reasons)}
        for name, observations in self.observations.items():
            result[name] = {
                "all": summarize(observations),
                "kept": summarize([obs for obs in observations if obs[0]["judgment"] == "kept"]),
                "excluded_states": dict(self.excluded[name]),
                "excluded_completed": self.excluded[name]["completed"],
                "outcome_evidence": {key: row.report() for key, row in self.evidence[name].items()},
            }
        return result


class _FirstOffers:
    """Select once in signal order, before any vintage, fill or grade is known."""

    def __init__(self, length):
        self.length = length
        self.views = {v: _Vintage() for v in _VIEWS}
        self.until = {}
        self.scores = AdjustedSales()
        self.previous = None
        self.selections = []
        self.mature = self.outside = self.overlapping = self.unknown = 0

    def reserve(self, index, day, ranked, calendar_stop):
        # Count sessions on the study's verified calendar. A missing release
        # never borrows a later calendar.
        if self.previous is not None:
            last_index, last_day = self.previous
            _require(index > last_index and day > last_day, "Out-of-order forecast session")
        identities = [(rank, row["issuer"], row["ticker"]) for rank, row, _, _ in ranked]
        _require(len(identities) <= 3, "Too many forecasts on one date")
        for n, (rank, issuer, ticker) in enumerate(identities, 1):
            _require(type(rank) is int and rank == n and type(issuer) is str and type(ticker) is str and ticker,
                     "Invalid ranked issuer")
            _label(issuer)
        _require(len({issuer for _, issuer, _ in identities}) == len({ticker for _, _, ticker in identities})
                 == len(identities), "Repeated issuer or listing on one forecast date")
        self.previous = index, day
        release = index + self.length if index + self.length < calendar_stop else None
        selected = set()
        for rank, issuer, ticker in identities:
            if issuer in self.until and (self.until[issuer] is None or index <= self.until[issuer]):
                self.overlapping += 1
                self.unknown += self.until[issuer] is None
                continue
            self.until[issuer] = release
            self.outside += release is None
            selected.add(rank)
            self.selections.append((day.isoformat(), rank, issuer, ticker, release))
        return selected

    def include(self, item, decision):
        self.mature += 1
        original = item["original"]
        self.scores.observe(decision, original if original["coverage"]["complete"] else None)
        for name, view in self.views.items():
            view.include(item["forecast"], item[name], signal_date=decision.day.isoformat())

    def report(self):
        count = len(self.selections)
        return {
            "reservations": count, "issuers": len(self.until), "overlapping": self.overlapping,
            "unknown_release_overlaps": self.unknown, "outside_calendar": self.outside,
            "mature": self.mature, "pending": count - self.mature - self.outside,
            "selection_digest": _digest([self.length, self.selections]),
            "walk_forward": self.scores.report(),
            **{name: view.report() for name, view in self.views.items()},
        }


class _Period:
    def __init__(self, length, detail_limit, peer_momentum=False, recover_sales=False, rsi_momentum=False,
                 retry_after_receipt=False, feedback_year=None, deviation_year=None, spacing_year=None,
                 gross_correction=False, stop_correction=False, recency=False, breadth_gap=False):
        self.length = length
        self.retry_after_receipt = retry_after_receipt
        self.retry_timing = {}
        if retry_after_receipt:
            self.retry_timing = {name: _retry_counts() for name in _VIEWS}
            if recover_sales:
                self.retry_timing["recovery"] = _retry_counts()
        self.views = {v: _Vintage() for v in _VIEWS}
        self.first = _FirstOffers(length)
        self.details = deque(maxlen=detail_limit)
        self.reservations = self.mature = self.changed = self.coverage_gained = self.coverage_lost = 0
        self.elapsed_dates = 0
        self.identifiers = []
        self.outside_calendar = 0
        self.walk = WalkForward(compare_updates=True)
        self.recovery = (Recovery(detail_limit, rsi_momentum=rsi_momentum, positive_feedback=feedback_year is not None,
                                  first_signal_year=feedback_year or deviation_year or spacing_year,
                                  training_spacing=spacing_year is not None, gross_correction=gross_correction,
                                  stop_correction=stop_correction, recency=recency, breadth_gap=breadth_gap,
                                  forecast_deviation=deviation_year is not None) if recover_sales else None)
        self.preview = []
        self.peer_walk = PeerWalk() if peer_momentum else None
        self.peer_comparison = PeerComparison() if peer_momentum else None
        self.peer_preview = []
        self.projection_ids = []

    def begin(self, day, *, breadth=None):
        if self.recovery:
            self.recovery.begin(day, breadth=breadth)
        self.walk.begin(day)
        self.preview.clear()
        if self.peer_walk:
            self.peer_walk.begin(day)
            self.peer_preview.clear()

    def project_context(self, row, rank, forecast, context):
        listing = context["listings"][row["ticker"]]
        decision = self.peer_walk.project(forecast, listing)
        panel = {k: v for k, v in context.items() if k != "listings"}
        report = {"rank": rank, "ticker": row["ticker"], "issuer": row["issuer"],
                  "context": {**panel, **listing}, **decision.report()}
        self.peer_preview.append(report)
        self.projection_ids.append(_digest(report))
        return decision, report

    def include(self, item):
        self.mature += 1
        for name, audit in self.views.items():
            audit.include(item["forecast"], item[name], signal_date=item["signal_date"])
            if self.retry_after_receipt:
                _record_retries(self.retry_timing[name], item[name])
        original = item["original"]["coverage"]["complete"]
        latest = item["latest"]["coverage"]["complete"]
        self.coverage_gained += latest and not original
        self.coverage_lost += original and not latest
        self.changed += item["original"] != item["latest"]
        self.identifiers.append(_digest(item))
        self.details.append(item)

    def report(self):
        result = {
            "horizon_sessions": self.length, "reservations": self.reservations,
            "elapsed_recorded_dates": self.elapsed_dates,
            "mature": self.mature, "pending": self.reservations - self.mature - self.outside_calendar,
            "outside_calendar": self.outside_calendar,
            "first_per_issuer": self.first.report(),
            "walk_forward": {**self.walk.report(), "last_projections": self.preview[:self.details.maxlen]},
            "changed_observations": self.changed, "coverage_gained": self.coverage_gained,
            "coverage_lost": self.coverage_lost,
            **{name: view.report() for name, view in self.views.items()},
            "detail_digest": _digest(self.identifiers),
            "details_omitted": self.mature - len(self.details), "details": list(self.details),
        }
        if self.retry_after_receipt:
            result["retry_timing"] = self.retry_timing
        if self.recovery:
            result["recovery"] = self.recovery.report()
            if self.recovery.rsi:
                result["rsi_momentum"] = self.recovery.rsi.report()
            if self.recovery.feedback:
                result["positive_feedback"] = self.recovery.feedback.report()
            if self.recovery.deviation:
                result["forecast_deviation"] = self.recovery.deviation.report()
            if self.recovery.spacing:
                result["training_spacing"] = self.recovery.spacing.report()
                if self.recovery.spacing.recent:
                    result["recency"] = self.recovery.spacing.recent.report()
                if self.recovery.spacing.breadth:
                    result["breadth_gap"] = self.recovery.spacing.breadth.report()
                if self.recovery.spacing.gross:
                    result["gross_correction"] = self.recovery.spacing.gross.report()
                if self.recovery.spacing.stop:
                    result["stop_correction"] = self.recovery.spacing.stop.report()
        if self.peer_walk:
            result["peer_momentum"] = {
                **self.peer_walk.report(), "comparison": self.peer_comparison.report(),
                "last_projections": self.peer_preview[:self.details.maxlen],
                "projection_digest": _digest(self.projection_ids),
            }
        return result


def _ranked(market, history, i, candidates, indicators=None):
    rows = {row["ticker"]: row for row in candidates}
    ranked = [(forecast.model_rank, ticker, forecast) for ticker, forecast in history._records[i][1].items()
              if forecast.model_rank is not None]
    _require(len(ranked) <= 3 and sorted(rank for rank, _, _ in ranked) == list(range(1, len(ranked) + 1)),
             "Unexpected horizon ranks")
    signals = market.signal_series(i) if ranked else {}
    for rank, ticker, forecast in sorted(ranked):
        row = rows[ticker]
        _require(row["status"] == "WATCH" and row["issuer"] == forecast.issuer and forecast.horizons,
                 "Ranked name or issuer differs from the recorded signal")
        if indicators is not None:
            # Use the original screening vintage, including its point-in-time
            # action adjustments. Never close a gap by dropping a session.
            days = market.sessions[i + 1 - market.lookback:i + 1]
            history_bars = [_bar_at(signals.get(ticker, {}), ticker, day) for day in days]
            _require(len(days) == market.lookback and None not in history_bars, "Missing RSI history")
            observed = _measurements(row)
            identifier = observed[0] if observed else None
            _require(all(item["feature_id"] == identifier for item in forecast.horizons.values()),
                     "Changed horizon price features")
            indicators[rank] = feature([bar.close for bar in history_bars])
        bars = [signals[ticker][day] for day in market.sessions[i - 14:i + 1]]
        levels = protection_levels(bars, 3 if market.selector == "full" else 2)
        _require(row["close"] == bars[-1].close and tuple(map(float, levels)) == (row["stop"], row["target"]),
                 "Inconsistent protection levels")
        yield rank, row, forecast, levels


def _benchmark_terms(model, capital):
    # The usual index comparison assumes ten portfolio slots. Here each
    # listing is simulated independently with the entire study budget.
    return replace(model, benchmark_gross=_decimal(capital)) if model.charges else model


def _cohorts(schedule, *, independent):
    """Merge two ordered walks by end date, placing the longer window first."""
    if independent:
        # External index writers observe both projections in signal order.
        for i in schedule:
            for name in _PERIODS:
                yield [(i, name)]
        return

    def ends(name, length):
        for i in schedule:
            yield i + length, i, name

    timelines = merge(*(ends(name, length) for name, length in _PERIODS.items()))
    for _, group in groupby(timelines, key=itemgetter(0)):
        yield [(i, name) for _, i, name in group]


def _reader(market):
    """Share one scheduled and one latest vintage only for this terminal date."""
    views = None

    def read(i, length):
        nonlocal views
        _require(type(i) is int and i >= 0 and type(length) is int and length in _PERIODS.values(),
                 "Invalid horizon window")
        if views is None:
            views = window_views(market, i, length)
        days, original, latest = views
        period = days[-length:]
        _require(len(period) == length and period == market.sessions[i + 1:i + length + 1],
                 "Mismatched horizon window")
        return period, original, latest

    return read


def _latest_sale(view, row, signal, period, terms, capital, levels, *, retry_after_receipt):
    # The training check covers only the scheduled decision. The latest view
    # may legitimately disagree, so bind it to its own execution without replaying it.
    request = _sale_request(view, row, signal, period, terms, capital, levels, retry_after_receipt)
    receipt = []
    sale = replay_sale(view, row, signal, period, terms, capital, levels,
                       retry_after_receipt=retry_after_receipt, _receipt=receipt)
    _require(len(receipt) == 1, "Expected one latest execution receipt")
    source, verified = receipt[0]
    _require(source == request and _same(verified, sale),
             "Latest outcome differs from its simulated offer or costs")
    return verified


def _observe(market, i, name, audit, ranked, terms, history, batches, context, indicators=None, orders=None, pools=None,
             *, read=None, calendar=(), exits=None, release=None):
    day = market.sessions[i]
    calendar_stop = history._schedule[0] + history.horizon_calendar_sessions
    selected = audit.first.reserve(i, day, ranked, calendar_stop)
    if release is not None:
        release.reserve(i, ranked, selected)
    audit.reservations += len(ranked)
    if i + audit.length >= calendar_stop:
        audit.outside_calendar += len(ranked)
        if batches is not None:
            batches[i] = None
        return
    projected = {}
    refits = {}
    peer_decisions = {}
    if batches is not None:
        batches[i] = []
    for rank, row, prediction, levels in ranked:
        estimate = audit.walk.project(prediction.probability, history._prior, dict(prediction.horizons[name]),
                                      first_offer=rank in selected)
        projected[rank] = estimate
        judgments = {}
        if audit.recovery:
            end = calendar[i + audit.length] if audit.recovery.spacing else None
            refit = audit.recovery.project(rank, row, prediction.probability, history._prior,
                                           dict(prediction.horizons[name]), estimate,
                                           scheduled_end=end, levels=levels,
                                           indicator=indicators[rank] if indicators is not None else None)
            refits[rank] = refit
            judgments["refit"] = refit.models["score"]["judgment"] if refit.models else "abstained"
            if audit.recovery.rsi:
                judgments["rsi"] = audit.recovery.rsi.judgment(rank)
            if audit.recovery.feedback and batches is not None:
                judgments.update(audit.recovery.feedback.funding(rank))
            if audit.recovery.deviation and batches is not None:
                judgments.update(audit.recovery.deviation.funding(rank))
            if audit.recovery.spacing and batches is not None:
                judgments.update(audit.recovery.spacing.funding(rank))
            if orders is not None:
                judgments["quantity_inputs"] = orders.record(name, rank, row, dict(prediction.horizons[name]),
                                                            refit, pools, terms["normal"])
        if audit.peer_walk:
            decision, report = audit.project_context(row, rank, dict(prediction.horizons[name]), context)
            peer_decisions[rank] = decision, report
            judgments.update({key: decision.models[key]["judgment"] if decision.models else "abstained"
                              for key in ("market", "peers")})
        if batches is not None:
            original = prediction.horizons[name]
            # Only an explicit return comparison may replace the estimate
            # during allocation. Preserve the original in the common batch.
            batches[i].append(dict(row, rank=rank, levels=levels, original=original["judgment"],
                                   expected_gross=original["expected_gross"],
                                   score=estimate.models["score"]["judgment"] if estimate.models else "abstained",
                                   **judgments))
        audit.preview.append({"signal_date": day.isoformat(), "ticker": row["ticker"], "issuer": row["issuer"],
                              "rank": rank, "direction_probability": prediction.probability, **estimate.report()})
    if i + audit.length >= len(_mature_sessions(market)):
        return
    audit.elapsed_dates += 1
    if exits is not None:
        exits.begin(day)
    if not ranked:
        if exits is not None:
            exits.finish(market.sessions[i + audit.length])
        return
    capital = history.study_capital
    period, original, latest = (read if read is not None else _reader(market))(i, audit.length)
    views = {"original": original, "latest": latest}
    benchmarks = {
        key: {cost: _benchmark_terms(model, capital).benchmark_return(view, period) if view.benchmark else None
              for cost, model in terms.items()}
        for key, view in views.items()
    }
    for rank, row, prediction, levels in ranked:
        entry = {"signal_date": day.isoformat(), "end_date": period[-1].isoformat(),
                 "rank": rank, "ticker": row["ticker"], "issuer": row["issuer"],
                 "initial_stop": row["stop"], "initial_target": row["target"],
                 "walk_forward": projected[rank].report(),
                 "forecast": dict(prediction.horizons[name])}
        for key, view in views.items():
            audit_summary, gaps = session_coverage(view, row, day, period)
            simulate = _latest_sale if key == "latest" else replay_sale
            entry[key] = {"coverage": audit_summary, "session_gaps": gaps, "benchmark": benchmarks[key],
                          **{cost: simulate(view, row, day, period, model, capital, levels,
                                            retry_after_receipt=audit.retry_after_receipt)
                             for cost, model in terms.items()}}
        if exits is not None:
            exits.include(original, row, period, terms, capital, levels, rank,
                          entry["forecast"]["judgment"] == "kept", entry["original"])
        window = _TrainingWindow(original, row, period, terms, capital, levels, audit.retry_after_receipt)
        audit.walk.record(projected[rank], period[-1], entry["original"], window=window)
        if release is not None:
            release.include(entry, projected[rank])
        if audit.recovery:
            expanded = audit.recovery.observe(original, row, period, terms, capital, levels, entry,
                                               projected[rank], refits[rank],
                                               retry_after_receipt=audit.retry_after_receipt, window=window)
            if audit.retry_after_receipt:
                _record_retries(audit.retry_timing["recovery"], expanded)
            if batches is not None and (audit.recovery.feedback or
                                        (audit.recovery.spacing and audit.recovery.spacing.breadth)):
                # Only the later matching audit reads isolated outcomes.
                # Keep the vote frozen even when no purchase was possible.
                offer = batches[i][rank - 1]
                _require((offer["rank"], offer["ticker"], offer["issuer"]) == (rank, row["ticker"], row["issuer"]),
                         "Changed funded offer during isolated outcome review")
                offer["isolated"] = {cost: expanded[cost] for cost in _COSTS}
        if audit.peer_walk:
            decision, entry["peer_momentum"] = peer_decisions[rank]
            audit.peer_walk.record(decision, period[-1], entry["original"])
            audit.peer_comparison.add(decision, entry["original"])
        audit.include(entry)
        if rank in selected:
            audit.first.include(entry, projected[rank])
    if exits is not None:
        exits.finish(period[-1])


def _participation_options(enabled, cash_from, release_before, pin, two_stage_cash=False):
    """Check the comparison boundaries before opening a separate venue panel."""
    _require(type(two_stage_cash) is bool, "Expected an explicit two-stage cash flag")
    _require(not two_stage_cash or (not enabled and pin is None),
             "Use --two-stage-cash separately from --participation-panel and --participation-pin")
    if not enabled and not two_stage_cash:
        _require(cash_from is None and pin is None, "Supply --participation-panel or --two-stage-cash for cash review")
        return
    _require(type(cash_from) is date and type(release_before) is date,
             "Use --participation-panel or --two-stage-cash with both --cash-from and --release-before")
    _require(cash_from < release_before, "Choose --cash-from strictly earlier than --release-before")
    if pin is not None:
        from .study import _hex
        _hex(pin, 64)


@research_arithmetic()
def replay_horizons(market: EvidenceMarket, history: ForecastHistory, *, detail_limit: int = 20,
                    reservation_set_id: str | None = None, funding: FundingOptions | None = None,
                    peer_momentum: bool = False, recover_sales: bool = False, rsi_momentum: bool = False,
                    retry_after_receipt: bool = False, positive_feedback: bool = False, _feedback_index=None,
                    quantity_model: bool = False, _quantity_index=None, opening_cap: bool = False,
                    forecast_deviation: bool = False, training_spacing: bool = False,
                    gross_correction: bool = False, order_review: bool = False, account_dependence: bool = False,
                    stop_correction: bool = False, recency: bool = False, market_filter: bool = False,
                    breadth_gap: bool = False, slot_study: bool = False, profit_review: bool = False,
                    release_before: date | None = None, rank_review: bool = False, paired_orders: bool = False,
                    participation_panel: EvidenceMarket | None = None, cash_from: date | None = None,
                    participation_pin: str | None = None, two_stage_cash: bool = False,
                    cash_reservations: bool = False, qualification_history: bool = False,
                    hold_review: bool = False, exit_windows: bool = False) -> dict:
    """Check original ranked names on two historical evidence vintages. No change to forward grades."""
    _require(isinstance(market, EvidenceMarket) and isinstance(history, ForecastHistory)
             and history.horizon_models_id, "Supply a dated book with frozen horizon forecasts")
    _require(type(detail_limit) is int and 0 <= detail_limit <= 100, "Choose 0 to 100 details per horizon")
    _require(type(peer_momentum) is bool, "Expected an explicit peer momentum flag")
    _require(type(recover_sales) is bool, "Expected an explicit sale recovery flag")
    _require(type(rsi_momentum) is bool, "Expected an explicit RSI momentum flag")
    _require(type(retry_after_receipt) is bool, "Expected an explicit target retry timing flag")
    _require(type(positive_feedback) is bool, "Expected an explicit positive feedback flag")
    _require(type(profit_review) is bool, "Expected an explicit profit review flag")
    _require(type(rank_review) is bool and (not rank_review or type(release_before) is date),
             "Use --release-before with --rank-review to separate historical windows")
    _require(type(paired_orders) is bool and (not paired_orders or type(release_before) is date),
             "Use --release-before with --paired-orders to separate historical windows")
    _require(participation_panel is None or isinstance(participation_panel, EvidenceMarket),
             "Supply dated evidence as the participation panel")
    _participation_options(participation_panel is not None, cash_from, release_before, participation_pin, two_stage_cash)
    _require(type(hold_review) is bool and (not hold_review or cash_reservations),
             "Use --hold-review with --cash-reservations")
    _require(type(exit_windows) is bool and (not exit_windows or hold_review),
             "Use --exit-windows with --hold-review")
    _require(type(qualification_history) is bool and
             (not qualification_history or two_stage_cash or participation_panel is not None),
             "Use qualification history with --two-stage-cash or --participation-panel")
    _require(type(cash_reservations) is bool and
             (not cash_reservations or two_stage_cash or participation_panel is not None),
             "Use cash reservations with --two-stage-cash or --participation-panel")
    _require(type(forecast_deviation) is bool, "Expected an explicit forecast deviation flag")
    _require(type(training_spacing) is bool, "Expected an explicit training spacing flag")
    _require(type(gross_correction) is bool, "Expected an explicit gross return correction flag")
    _require(type(stop_correction) is bool, "Expected an explicit stop correction flag")
    _require(type(recency) is bool, "Expected an explicit recency flag")
    _require(type(breadth_gap) is bool, "Expected an explicit breadth gap flag")
    _require(type(slot_study) is bool and (not slot_study or isinstance(funding, FundingOptions)),
             "Slot study requires funded accounts and an explicit boolean")
    _require(type(market_filter) is bool and (not market_filter or isinstance(funding, FundingOptions)),
             "Market filter requires funded accounts and an explicit boolean")
    gross_correction = gross_correction or stop_correction
    _require(type(order_review) is bool and (not order_review or isinstance(funding, FundingOptions)),
             "Order review requires funded accounts and an explicit boolean")
    _require(type(account_dependence) is bool and (not account_dependence or isinstance(funding, FundingOptions)),
             "Account dependence requires funded accounts and an explicit boolean")
    training_spacing = training_spacing or gross_correction or account_dependence or recency or breadth_gap
    _require(type(quantity_model) is bool and (quantity_model or _quantity_index is None),
             "Expected an explicit quantity model flag")
    _require(type(opening_cap) is bool and (not opening_cap or isinstance(funding, FundingOptions)),
             "Opening price comparison requires funded accounts and an explicit boolean")
    recover_sales = (recover_sales or rsi_momentum or positive_feedback or forecast_deviation or training_spacing
                     or quantity_model or opening_cap)
    market = market.reproject()
    history.check_horizon_calendar(market)
    dates = market.sessions
    receipts = [(dates[i].isoformat(), receipt) for i, (receipt, _) in history._records.items()]
    inventory = _reservation_set_id(history.study_id, receipts)
    _require(reservation_set_id is None or reservation_set_id == inventory, "Changed reservation set")
    capital = history.study_capital
    terms = {name: _terms(market, None, capital, j) for j, name in enumerate(_COSTS, 1)}
    orders = pools = None
    if quantity_model or paired_orders:
        from .quantity_fits import build_pools
        pools = build_pools(market, history, retry_after_receipt=retry_after_receipt)
    if quantity_model:
        from .quantity_picks import QuantityIndex
        orders = _quantity_index if _quantity_index is not None else QuantityIndex()
    plan = calendar = ()
    if (positive_feedback or forecast_deviation or training_spacing or quantity_model or opening_cap or profit_review
            or release_before is not None):
        calendar = tuple(market.evidence._source.calendar)
        plan = tuple(calendar[i] for i in history.planned_indexes)
    release = None
    if release_before is not None:
        from .release_review import ReleaseReview
        locked = calendar[:history.planned_indexes[0] + history.horizon_calendar_sessions]
        release = ReleaseReview(release_before, locked, history.planned_indexes, _PERIODS,
                                len(_mature_sessions(market)), detail_limit, _Vintage)
    choices = None
    if rank_review:
        from .choice_replay import review_choices
        choices = review_choices(market, history, terms, release_before, locked, _PERIODS, detail_limit,
                                 retry_after_receipt=retry_after_receipt)
    exits = None
    if profit_review:
        from .profit_review import ProfitReview
        exits = ProfitReview(plan[0].year, detail_limit, retry=retry_after_receipt, release_before=release_before)
    feedback_year = plan[0].year if positive_feedback else None
    deviation_year = plan[0].year if forecast_deviation else None
    spacing_year = plan[0].year if training_spacing else None
    periods = {name: _Period(length, detail_limit, peer_momentum, recover_sales, rsi_momentum, retry_after_receipt,
                             feedback_year, deviation_year, spacing_year, gross_correction, stop_correction, recency,
                             breadth_gap)
               for name, length in _PERIODS.items()}
    batches = {name: {} for name in periods} if funding is not None else {}
    gaps, missing, empty = [], [], []
    # Each walk still receives every signal in its original order. The short
    # horizon encounters each signal first. Retain only its ranked offers and
    # original indicators for the other walk, at most 75 intervening sessions.
    pending = {}
    if breadth_gap:
        from .breadth_study import BreadthHistory
        participation = BreadthHistory(detail_limit)
    independent = _feedback_index is not None or _quantity_index is not None
    for group in _cohorts(history._schedule, independent=independent):
        read = _reader(market)
        for i, name in group:
            day = dates[i].isoformat()
            audit = periods[name]
            if i in pending:
                ranked, panel, indicators, breadth = pending.pop(i)
            else:
                breadth = participation.record(market.at(i).market()) if breadth_gap else None
                candidates = market.candidates(i)
                indicators = {} if rsi_momentum else None
                ranked = list(_ranked(market, history, i, candidates, indicators)) if i in history._records else None
                if gap := decision_gap(market, i, candidates, len(ranked) if ranked is not None else None):
                    gaps.append(gap)
                if ranked is None:
                    if day not in history.open_dates:
                        missing.append(day)
                elif not ranked:
                    empty.append(day)
                panel = None
                if peer_momentum and ranked:
                    panel = peer_context(market, i, {row["ticker"]: row["issuer"] for _, row, _, _ in ranked})
                pending[i] = ranked, panel, indicators, breadth
            audit.begin(dates[i], breadth=breadth)
            if ranked is None:
                continue
            _observe(market, i, name, audit, ranked, terms, history, batches.get(name), panel, indicators,
                     orders, pools, read=read, calendar=calendar, exits=exits if name == "swing" else None,
                     release=release.windows[name] if release else None)
            if positive_feedback and _feedback_index is not None:
                _feedback_index.record(name, day, audit.recovery.feedback.projections())
    for model in terms.values():
        model.check(market, None, capital)
    context = market.context()
    reports = {name: audit.report() for name, audit in periods.items()}
    coverage_report = decision_coverage(len(history._schedule), gaps, open_dates=set(history.open_dates))
    pin = implementation_pin()
    identifier = _digest([pin, inventory, context["input_id"], missing, history.open_dates, empty, coverage_report,
                          {name: section["detail_digest"] for name, section in reports.items()}])
    if market_filter:
        identifier = _digest([identifier, "two-index-market-replay-v1"])
    if slot_study:
        from .slot_screen import POLICY
        identifier = _digest([identifier, POLICY, history.horizon_models_id])
    if peer_momentum:
        identifier = _digest([identifier, "peer_momentum",
                              {name: r["peer_momentum"]["projection_digest"] for name, r in reports.items()}])
    if recover_sales:
        identifier = _digest([identifier, "recover_sales",
                              {name: r["recovery"]["audit_id"] for name, r in reports.items()}])
    if rsi_momentum:
        identifier = _digest([identifier, "rsi_momentum",
                              {name: r["rsi_momentum"]["projection_digest"] for name, r in reports.items()}])
    if retry_after_receipt:
        identifier = _digest([identifier, "target-retry-after-receipt-v1"])
    if positive_feedback:
        identifier = _digest([identifier, "positive_feedback",
                              {name: r["positive_feedback"]["projection_digest"] for name, r in reports.items()}])
    if forecast_deviation:
        identifier = _digest([identifier, "forecast_deviation",
                              {name: r["forecast_deviation"]["projection_digest"] for name, r in reports.items()}])
    if training_spacing:
        identifier = _digest([identifier, "training_spacing",
                              {name: r["training_spacing"]["projection_digest"] for name, r in reports.items()}])
    if recency:
        identifier = _digest([identifier, "release-weighted-probabilities-v1",
                              {name: r["recency"]["projection_digest"] for name, r in reports.items()}])
    if breadth_gap:
        observations = participation.report()
        identifier = _digest([identifier, observations["method"], observations["digest"],
                              {name: r["breadth_gap"]["projection_digest"] for name, r in reports.items()}])
    if gross_correction:
        identifier = _digest([identifier, "spaced-gross-return-v1",
                              {name: r["gross_correction"]["projection_digest"] for name, r in reports.items()}])
    if stop_correction:
        identifier = _digest([identifier, "stop-scaled-return-v1",
                              {name: r["stop_correction"]["projection_digest"] for name, r in reports.items()}])
    if orders is not None:
        pool_report = {**pools.report(), "projection_id": orders.digest(), "warmup_year": plan[0].year}
        overlap = orders.overlap(detail_limit)
        identifier = _digest([identifier, "annual-order-costs-v1", pool_report,
                              {name: data["digest"] for name, data in overlap.items()}])
        pool_report["overlap"] = overlap
    report = {
        "kind": "historical_horizon_replay", "context": context, "implementation": pin,
        "study_id": history.study_id, "horizon_models_id": history.horizon_models_id,
        "horizon_calendar_sessions": history.horizon_calendar_sessions,
        "reservation_set_id": inventory, "reservation_set_pinned": reservation_set_id is not None,
        "evidence_id": identifier, "capital_per_listing": capital, "currency": market.evidence.currency,
        "costs": {name: _benchmark_terms(model, capital).report() for name, model in terms.items()},
        "planned_dates": history.planned_dates, "elapsed_dates": len(history._schedule),
        "recorded_dates": len(receipts), "missed_dates": missing, "open_dates": list(history.open_dates),
        "empty_dates": empty, "decision_coverage": coverage_report, **reports,
        "verified_accuracy": False, "verified_forward": False, "automatic_promotion": False,
        "trading_authority": False, "grading_enabled": False,
        "limitations": [
            "Historical independent simulations only. Prior forward grades are unchanged.",
            "Original uses claims by the terminal decision. Latest includes subsequent corrections.",
            "Original and latest summaries require complete paths, even for earlier sales. Inspect exclusions.",
            "Daily bars cannot prove execution order or auction liquidity. Overlaps can narrow Wilson intervals.",
            "First forecasts remove repeats per issuer through scheduled release. Different issuers can overlap.",
            "Independent sale summaries use a budget per listing. Only funded reports measure account drawdown.",
            "The benchmark holds through the full window. Only completed matched results enter its comparison.",
            "Forecast corrections use only earlier original sales. Historical comparisons cannot verify a model.",
        ],
    }
    if retry_after_receipt:
        report["retry_after_receipt"] = True
        report["limitations"].append(
            "Independent target retries require an opening strictly after the first blocked bar's receipt. "
            "Blocked stops remain unresolved. Funded accounts already require each day's decision vintage. "
            "Keep these historical results separate from standing-target replays.")
    if peer_momentum:
        report["limitations"].append(
            "Market and peer corrections use earlier normal-cost sales. Inspect fallbacks and matched subsets.")
    if recover_sales:
        report["limitations"].append(
            "Recovery is a separate historical test. Only pre-gap sales can add labels, after scheduled maturity. "
            "Pending offers can change confirmation counts. Unresolved holdings supply no training outcome.")
    if rsi_momentum:
        report["limitations"].append(
            "RSI corrections share the recovered score fit's releases. Main and follow-up periods may be "
            "incomplete. Reusing the same historical offers cannot establish forward improvement.")
    if positive_feedback:
        report["limitations"].append(
            "Positive-call feedback uses earlier completed isolated sales at normal costs and the original "
            "positive gate. Funded results never train this correction. Reused dates cannot validate performance.")
    if funding is not None:
        report["funded"] = compare_accounts(market, history.planned_indexes, batches, _PERIODS, terms, capital,
                                             funding, detail_limit, set(history.open_dates),
                                             original_span=history.horizon_calendar_sessions,
                                             replay_id=identifier, peer_momentum=peer_momentum,
                                             recover_sales=recover_sales, rsi_momentum=rsi_momentum,
                                             positive_feedback=positive_feedback,
                                             quantity_pools=pools if quantity_model else None,
                                             opening_cap=opening_cap, forecast_deviation=forecast_deviation,
                                             training_spacing=training_spacing, gross_correction=gross_correction,
                                             stop_correction=stop_correction, recency=recency,
                                             order_review=order_review, account_dependence=account_dependence,
                                             market_filter=market_filter, breadth_gap=breadth_gap,
                                             slot_history=history if slot_study else None, release_before=release_before)
    if slot_study:
        report["slot_review"] = report["funded"].pop("slot_review")
        report["limitations"].append(
            "The slot study estimates sales for deeper ranks with the original frozen profile. "
            "These historical projections cannot replace recorded forecasts or prove forward performance.")
    if breadth_gap:
        from .feedback_review import breadth_review
        if funding is not None:
            _require(report["funded"]["breadth_digest"] == observations["digest"],
                     "Funded and isolated walks must use the same prior breadth dates")
        report["breadth_history"] = observations
        report["breadth_review"] = breadth_review(report, schedule=plan)
        report["limitations"].append(
            "Prior breadth changes only the two historical probability estimates. Compare breadth with spaced "
            "on identical sales. Counts use fully observed equities and cannot establish index coverage.")
    if market_filter:
        from .market_review import market_review
        report["market_review"] = market_review(report["funded"])
        report["limitations"].append(
            "Previous-session market checks apply only to new proposals. Same-close checks are a separate "
            "historical sensitivity. Neither establishes timely access to the original index publications.")
    if opening_cap:
        from .opening_review import review_opening

        report["opening_review"] = review_opening(report, schedule=plan)
    if orders is not None:
        from .quantity_review import review_quantity

        report["quantity_model"] = pool_report
        report["quantity_review"] = review_quantity(report, schedule=plan)
        report["limitations"].append(
            "The order-size estimate uses earlier calendar years and price rises. Cash results may include income. "
            "The original ranking and recorded estimates stay unchanged. Unsupported comparisons remain unknown.")
    if positive_feedback:
        from .feedback_review import decision_review
        report["feedback_review"] = decision_review(report, schedule=plan)
    if training_spacing:
        from .feedback_review import spacing_review
        report["spacing_review"] = spacing_review(report, schedule=plan)
        report["limitations"].append(
            "Training spacing operates per issuer within this venue and horizon. Every original offer remains "
            "in the evaluation. Compare the delayed control to separate later activation from changed training.")
    if recency:
        from .feedback_review import recency_review
        report["recency_review"] = recency_review(report, schedule=plan)
        report["limitations"].append(
            "Recency halves a date's weight every 365 calendar days since scheduled release. Effective dates "
            "describe concentration. The same held-out offers and purchase windows can overlap.")
    if gross_correction:
        from .gross_metrics import gross_review
        report["gross_review"] = gross_review(report, schedule=plan)
        report["limitations"].append(
            "The gross estimate uses the same delayed labels and votes as training spacing. "
            "Isolated sale-price returns exclude cash distributions. Compare shared cash separately. "
            "Lower forecast errors can coincide with worse results after costs.")
    if stop_correction:
        from .stop_return_metrics import stop_review
        report["stop_review"] = stop_review(report, schedule=plan)
        report["limitations"].append(
            "Stop distance scales a forecast error using the original signal close and stop. "
            "It changes no exit rule. Assess both controls before interpreting changes to historical results.")
    if forecast_deviation:
        from .feedback_review import deviation_review
        report["deviation_review"] = deviation_review(report, schedule=plan)
        report["limitations"].append(
            "Forecast deviation tests an extra correction on historical sales only. Compare the same purchases "
            "and both funded accounts separately. The fitted estimates cannot change recorded or current picks.")
    if exits is not None:
        review = exits.report()
        counts = reports["swing"]
        _require(all(case["comparison"]["all"]["all"]["offers"] == counts["mature"]
                     for case in review["costs"].values()), "Swing offer count changed during profit review")
        review.update({k: counts[k] for k in ("reservations", "pending", "mature", "outside_calendar")})
        report["profit_review"] = review
        report["evidence_id"] = _digest([identifier, review["method"], review["detail_digest"]])
        report["limitations"].append(
            "Profit review is an isolated exit comparison. The original offers and funded accounts stay unchanged.")
    if release is not None:
        release.attach(report, exits)
    if choices is not None:
        report["rank_review"] = choices
        report["evidence_id"] = _digest([report["evidence_id"], choices["method"], choices["review_id"]])
        report["limitations"].append(
            "Rank comparisons use standalone reservations. Reconstructed names below third place are historical only.")
    if paired_orders:
        from .paired_replay import compare_orders
        paired = compare_orders(market, history, terms, pools, release_before, locked, _PERIODS,
                                detail_limit, retry_after_receipt)
        report["paired_orders"] = paired
        report["evidence_id"] = _digest([report["evidence_id"], paired["method"], paired["review_id"]])
        report["limitations"].append(
            "Paired rankings compare isolated orders. Read the missing dates and annual support before using a mean.")
    if participation_panel is not None or two_stage_cash:
        from .cash_replay import compare_cash
        challenger = "two_stage" if two_stage_cash else "participation"
        reservations = {} if cash_reservations else None
        hold = None
        if hold_review:
            from .hold_review import HoldStudy
            hold = HoldStudy(market, locked, terms, cash_from, release_before, detail_limit, capital,
                             exit_windows=exit_windows)
        qualification = None
        if qualification_history:
            from .qualification_history import QualificationStudy
            qualification = QualificationStudy(challenger, locked, cash_from, release_before, detail_limit)
        cash = compare_cash(market, history, terms, participation_panel, cash_from, release_before, locked,
                            _PERIODS, detail_limit, retry_after_receipt, participation_pin, challenger=challenger,
                            reservations=reservations, qualification=qualification, hold=hold)
        report[challenger + "_cash"] = cash
        report["evidence_id"] = _digest([report["evidence_id"], cash["method"], cash["review_id"]])
        report["limitations"].append(
            "The cash review compares historical estimates for independent proposals. "
            "The original ranking and funded accounts stay unchanged.")
        if qualification is not None:
            ranking = qualification.finish(market, terms, capital, cash["review_id"], history.study_id, funding,
                                           cash.get("participation", {}).get("synthetic", False))
            report["qualification_history"] = ranking
            report["evidence_id"] = _digest([report["evidence_id"], ranking["review_id"]])
            report["limitations"].append(
                "Qualification history compares positional picks on shared dates. Missing history limits coverage.")
        if reservations is not None:
            from .cash_reservations import compare_reservations
            compared = compare_reservations(market, locked, reservations, terms, capital, release_before,
                                            challenger, cash["review_id"], detail_limit,
                                            study_id=history.study_id, funding=funding,
                                            panel_synthetic=cash.get("participation", {}).get("synthetic", False))
            report["cash_reservations"] = compared
            report["evidence_id"] = _digest([report["evidence_id"], compared["comparison_id"]])
            report["limitations"].append(
                "Cash reservations compare separate hypothetical accounts with one shared budget per rule.")
            if hold is not None:
                exits = hold.finish(reservations, compared, funding)
                report["hold_review"] = exits
                report["evidence_id"] = _digest([report["evidence_id"], exits["review_id"]])
                report["limitations"].append(
                    "Fifth-close exits use earlier annual fits on historical paths. They do not change live decisions.")
                if exit_windows:
                    windows = hold.windows.report(exits)
                    report["exit_windows"] = windows
                    report["evidence_id"] = _digest([report["evidence_id"], windows["review_id"]])
                    report["limitations"].append(
                        "Exit windows compare overlapping historical accounts and cannot verify future performance.")
    if orders is not None:
        orders.bind(pools, report)
    return report
