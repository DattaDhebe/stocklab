"""Compare historical cash forecasts on the same sized order proposals."""

from collections import Counter, deque
from copy import deepcopy
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import pairwise

from .arithmetic import research_arithmetic
from .cash_fit import CashFit, Inputs
from .cash_leaders import freeze
from .cash_metrics import CashMetrics, error_summary
from .cash_ordering import CashOrdering, checked_ordering
from .data import _valid_ohlc, _valid_volume
from .economics import _GAP, _bar_at, _decimal, _mature_sessions
from .evidence import Evidence, _require
from .horizon_coverage import _session_gaps
from .horizon_model import _measurements
from .horizon_sale import _Position
from .paired_replay import _plans, _sale
from .participation import participation
from .provenance import implementation_pin
from .research import _signal_price
from .sale_integrity import check_incomplete
from .screen_forecasts import _screen_at
from .validation import _digest

_METHODS = {"participation": "participation-cash-v1", "two_stage": "two-stage-cash-v1"}
_PERIODS = ("released", "later")


def _valid_raw(bar):
    return bar is not None and _valid_ohlc(bar) and _valid_volume(bar.volume) and 0 < bar.volume < 2**53


@research_arithmetic()
def _features(view, signals, row, ordinary):
    ticker = row["ticker"]
    days = view.sessions[-21:]
    measured = _measurements(row)
    _require(measured and len(days) == 21
             and all(_valid_raw(_bar_at(view.series[ticker], ticker, d)) for d in days),
             "Invalid cash order history")
    price = measured[1][1:]
    # A rounded split or distribution factor can move a quote across a band
    # or turn a small gap into an apparent tie. Keep the original price ratios.
    bars = [_bar_at(signals[ticker], ticker, d) for d in days]
    _require(all(b is not None for b in bars), "Missing opening history")
    inside = equal = 0
    distance = Decimal(0)
    band = Fraction(_GAP)
    multiplier = 1 + Fraction(ordinary.slip)
    for prior, current in pairwise(bars):
        close, opening = _signal_price(prior, "close"), _signal_price(current, "open")
        _require(close > 0 and opening > 0, "Invalid prior close or opening")
        ratio = opening / close
        gap = abs(ratio - 1)
        inside += gap <= band and abs(ratio * multiplier - 1) <= band
        equal += ratio == 1
        distance += Decimal(gap.numerator) / gap.denominator
    turnover = _decimal(row["features"]["mean_traded_value_20_proxy"]) * ordinary.scale
    _require(turnover > 0, "Missing turnover for cash proposal")
    opening = (Decimal(inside - 10) / 5, Decimal(equal) / 5, distance * 5, price[3],
               (_decimal(row["close"]) * ordinary.scale / 100).log10(), (turnover / 100_000_000).log10())
    return price, tuple(max(Decimal(-4), min(Decimal(4), x)) for x in opening)


def _freeze(market, history, i, terms):
    view, offers = _screen_at(market, history, i)
    _require(len(offers) == len({r["ticker"] for r in offers}) == len({r["issuer"] for r in offers}),
             "Repeated cash proposal")
    plans = _plans(view, offers, terms, history.study_capital)
    signals = view.signal_series(i) if offers else {}
    receipt, recorded = history._records[i]
    prepared, pins = [], []
    for row in offers:
        ticker = row["ticker"]
        rank = recorded[ticker].model_rank
        features = _features(view, signals, row, terms["normal"])
        sizes = {cost: orders[ticker] for cost, orders in plans.items()}
        prepared.append((row, rank, features, sizes))
        pins.append([ticker, row["issuer"], rank, str(row["levels"]), str(features),
                     [[key, p["quantity"], str(p.get("reserved")), p["reason"]] for key, p in sizes.items()]])
    return prepared, _digest([view.evidence.input_id, receipt, pins])


def _view(market, day):
    return Evidence(market.evidence._source, day, None).market(market.min_turnover, selector=market.selector)


def _bought(first, row, day, entry, model, plan):
    if first is None or not _valid_raw(_bar_at(first.series.get(row["ticker"], {}), row["ticker"], entry)):
        return None
    if next(_session_gaps(first, row, day, (entry,), horizons=(1,)), None):
        return None
    position = _Position(first, row, day, (entry,), model, plan["reserved"], row["levels"],
                         fixed_quantity=plan["quantity"])
    event = position.session(day, entry, True, False)
    if event and event["status"] == "unfilled":
        check_incomplete(event)
        _require(position.result["entry"] is None and "reason" in event and event.get("day") == str(entry),
                 "Unconfirmed opening refusal")
        return 0
    if position.result["entry"] is not None:
        return 1
    return None


def _outcome(terminal, row, day, period, model, plan, retry):
    if not plan["quantity"]:
        return "unallocated", plan["reason"], None, None
    if terminal is None:
        return "pending", None, None, None
    ticker = row["ticker"]
    bars = terminal.series.get(ticker, {})
    if any(d in bars and not _valid_raw(_bar_at(bars, ticker, d)) for d in period):
        return "unresolved", "invalid_raw_quote", None, None
    sale, reason = _sale(terminal, row, day, period, model, plan, retry)
    if sale["status"] != "completed":
        return sale["status"], reason, None, None
    # Remove transaction charges and both modeled slips from price growth.
    # Cash distributions are credited at face value, without exit slippage.
    slip = Fraction(model.slip)
    income = sale["settled_income"]
    proceeds = sale["principal"] + sale["net"] + sale["charges"] - income
    growth = (proceeds / (1 - slip) + income) * (1 + slip) / sale["principal"] - 1
    net = sale["net"]
    with localcontext(prec=max(80, net.numerator.bit_length() + net.denominator.bit_length())):
        amount = Decimal(net.numerator) / net.denominator
    _require(amount == net, "Cash receipt is not a finite decimal amount")
    return "completed", reason, amount, Decimal(growth.numerator) / growth.denominator


def _project(prepared, fits, terms, value):
    projections = []
    models = ("direct", fits["normal"].challenger)
    for row, rank, features, sizes in prepared:
        close = _decimal(row["close"])
        forecasts, components, inputs = {}, {}, {}
        for cost, plan in sizes.items():
            n = plan["quantity"]
            forecasts[cost] = components[cost] = None
            if n:
                x = inputs[cost] = Inputs(*features, close * n * terms[cost].scale / 10000, value)
                forecasts[cost], components[cost] = fits[cost].project(x, close, n, terms[cost])
        normal = forecasts["normal"]
        if rank is None or not sizes["normal"]["quantity"]:
            selected = dict.fromkeys(models, False)
        elif normal is None:
            selected = None
        else:
            selected = {k: normal[k] > 0 for k in models}
        projections.append((row, rank, sizes, inputs, components, forecasts, selected))
    return projections


def _settle(projections, first, terminal, day, period, fits, terms, retry, books, openings):
    details, controls = [], []
    labels = {key: [] for key in terms}
    orders = {key: [] for key in terms}
    for row, rank, sizes, inputs, components, forecasts, selected in projections:
        detail = {"ticker": row["ticker"], "issuer": row["issuer"], "rank": rank, "selected": selected}
        for cost, model in terms.items():
            plan = sizes[cost]
            state, reason, net, gross = _outcome(terminal, row, day, period, model, plan, retry)
            bought = None
            if cost in inputs and first is not None:
                key = row["ticker"], cost
                if key not in openings:
                    openings[key] = _bought(first, row, day, period[0], model, plan)
                bought = openings[key]
                cash = Decimal(0) if state == "unfilled" else net
                labels[cost].append((inputs[cost], bought, cash, gross))
            orders[cost].append({"ticker": row["ticker"], "rank": rank, "quantity": plan["quantity"],
                                 "status": state, "net": net, "forecasts": forecasts[cost], "selected": selected})
            scores = forecasts[cost]
            common = [str(scores[k]) for k in ("zero", "mean", "conditional", "direct")] if scores else None
            controls.append([row["ticker"], cost, bought, state, reason, str(net), str(gross), common])
            parts = components[cost]
            detail[cost] = {"quantity": plan["quantity"], "status": state, "reason": reason,
                            "purchased_at_first_close": bought,
                            "net_cash": float(net) if net is not None else 0 if state == "unfilled" else None,
                            "forecasts": {k: float(v) for k, v in scores.items()} if scores else None,
                            "values_id": _digest([str(net), str(gross), str(scores), str(parts)])}
            if fits[cost].challenger == "two_stage":
                detail[cost]["components"] = {k: float(v) for k, v in parts.items()} if parts else None
        details.append(detail)
    for cost, model in terms.items():
        if first is not None:
            fits[cost].record(period[0], period[-1], labels[cost])
        if terminal is not None and books:
            benchmark = model.benchmark_return(terminal, period) if terminal.benchmark else None
            for metrics in books:
                metrics[cost].add(day, orders[cost], benchmark)
    return details, _digest(controls), orders


class _Study:
    def __init__(self, length, terms, limit, challenger, opening_from=None):
        self.length = length
        self.fits = {cost: CashFit(challenger, opening_from=opening_from[cost] if opening_from else None)
                     for cost in terms}
        self.metrics = {p: {cost: CashMetrics(challenger) for cost in terms} for p in _PERIODS}
        self.ordering = {p: CashOrdering(challenger) for p in _PERIODS}
        self.sensitivity = {cost: CashMetrics(challenger) for cost in terms} if challenger == "two_stage" else None
        self.counts = {p: Counter() for p in (*_PERIODS, "training", "withheld")}
        self.receipts = []
        self.controls = []
        self.details = deque(maxlen=limit)

    def process(self, market, calendar, i, mature, start, split, value, state, prepared, first, terms, retry, openings,
                *, capture_for=None, qualification=None, hold=None):
        day, end = calendar[i], i + self.length
        due = calendar[end] if end < len(calendar) else None
        key = ("training" if day < start else "later" if day >= split else
               "released" if due and due < split else "withheld")
        if state is None:
            state = "outside_calendar" if due is None else "pending" if end >= mature else "mature"
        self.counts[key][state] += 1
        detail = {"signal_date": str(day), "end_date": str(due) if due else None, "period": key, "status": state}
        control = None
        if prepared is not None:
            for fit in self.fits.values():
                fit.begin(day)
            detail["support"] = {k: fit.support() for k, fit in self.fits.items()}
            projected = _project(prepared, self.fits, terms, value)
            detail["first_choices"] = freeze(day, self.fits["normal"].challenger, (
                (row["ticker"], rank, sizes["normal"]["quantity"], sizes["doubled"]["quantity"],
                 forecasts["normal"], forecasts["doubled"])
                for row, rank, sizes, _, _, forecasts, _ in projected
            ))
            if qualification is not None:
                qualification.freeze(i, projected, detail["first_choices"])
            if hold is not None:
                comparison, horizon = hold
                comparison.record(i, horizon, projected)
            if capture_for is not None:
                from .cash_reservations import capture
                name, offers = capture_for
                offers[name] = capture(name, self.fits["normal"].challenger, detail["first_choices"], projected)
            terminal = _view(market, due) if state == "mature" else None
            period = calendar[i + 1:end + 1]
            books = [self.metrics[key]] if key in self.metrics else []
            if self.sensitivity and key in ("released", "withheld"):
                books.append(self.sensitivity)
            detail["orders"], control, orders = _settle(projected, first if due else None, terminal, day, period,
                                                         self.fits, terms, retry, books, openings)
            if qualification is not None:
                qualification.settle(i, orders)
            if terminal is not None and key in self.ordering:
                self.ordering[key].add(day, orders["normal"], orders["doubled"], frozen=detail["first_choices"])
            self.details.append(detail)
        elif qualification is not None:
            qualification.missing(i)
        self.controls.append([i, state, control])
        self.receipts.append(_digest(detail))

    def report(self, recorded):
        periods, results = {}, []
        for period, metrics in self.metrics.items():
            counts = self.counts[period]
            incomplete = counts.total() != counts["mature"]
            scores = {cost: book.report(incomplete) for cost, book in metrics.items()}
            results.extend(case["passed"] for case in scores.values())
            periods[period] = {"scheduled_dates": counts.total(), "states": dict(counts), **scores,
                               "ordering": self.ordering[period].report()}
        # Include crossing signals solely to diagnose sensitivity to the cutoff.
        # Never add them to the decision checks or refit on a different clock.
        if self.sensitivity:
            counts = self.counts["released"] + self.counts["withheld"]
            diagnostic = periods["signal_only"] = {"scheduled_dates": counts.total(), "states": dict(counts)}
            for cost, book in self.sensitivity.items():
                top = book.report(counts.total() != counts["mature"])["top_3"]
                diagnostic[cost] = _errors(top)
        status = "failed" if False in results else "insufficient_evidence" if None in results else "met_in_sample"
        return {**periods, "status": status, "horizon_sessions": self.length, "recorded_dates": recorded,
                "training_dates": self.counts["training"].total(), "withheld_dates": self.counts["withheld"].total(),
                "details_omitted": recorded - len(self.details), "details": list(self.details)}


def compare_cash(market, history, terms, panel, start, split, calendar, lengths, limit, retry, pin, *,
                 challenger="participation", reservations=None, qualification=None, hold=None):
    """Forecast all sized WATCH orders and compare positive subsets of the original three."""
    _require(all(t.bps is not None for t in terms.values()), "Cash comparison requires known trading costs")
    two_stage = challenger == "two_stage"
    if two_stage:
        _require(panel is None and pin is None, "Unexpected participation inputs for two-stage comparison")
        features, evidence = dict.fromkeys(history._schedule, Decimal(0)), None
    else:
        features, evidence = participation(market, panel, history._schedule)
        _require(pin is None or pin == evidence["digest"], "Changed participation evidence digest")
    signals = {i: _freeze(market, history, i, terms)[1] for i in history._schedule if i in history._records}
    swing = _Study(lengths["swing"], terms, limit, challenger)
    longer = _Study(lengths["positional"], terms, limit, challenger, swing.fits if two_stage else None)
    studies = {"swing": swing, "positional": longer}
    mature = len(_mature_sessions(market))
    for i in history.planned_indexes:
        state = prepared = first = None
        if i in signals:
            prepared, check = _freeze(market, history, i, terms)
            _require(check == signals[i], "Changed cash proposal before settlement")
            if i + 1 < mature and i + 1 < len(calendar):
                first = _view(market, calendar[i + 1])
        else:
            state = "future" if i not in features else "open" if str(calendar[i]) in history.open_dates else "missing"
        openings = {}
        dated = {} if reservations is not None and calendar[i] >= start else None
        for name, study in studies.items():
            study.process(market, calendar, i, mature, start, split, features.get(i), state, prepared, first,
                          terms, retry, openings, capture_for=(name, dated) if dated is not None else None,
                          qualification=qualification if name == "positional" else None,
                          hold=(hold, name) if hold is not None else None)
        if dated is not None:
            if hold is not None and hold.windows is not None and prepared is not None:
                hold.windows.capture(i, dated["swing"])
            reservations[i] = None if prepared is None else {} if None in dated.values() else dated
    if not two_stage:
        _require(participation(market, panel, history._schedule) == (features, evidence),
                 "Participation evidence changed during replay")
    report = {
        "method": _METHODS[challenger], "currency": market.evidence.currency, "cash_from": str(start),
        "release_before": str(split), "verified_accuracy": False, "verified_forward": False,
        "automatic_promotion": False, "trading_authority": False, "shared_capital": False,
        "limitations": [
            "Historical standalone orders can overlap. Cash totals are not funded account returns or drawdowns.",
            "Only original top-three offers can be selected. Both lists stay fixed under doubled charges.",
            "Ranking diagnostics use all commonly sized proposals on fully forecast dates. They never change picks.",
            "First choices maximize the smaller forecast across charges. Exact ties use listing order.",
            "Positive leaders require both estimates above zero. Paired cash includes idle scored dates.",
            "Leader lift and excess bias require complete multi-stock dates and include the leader in the pool.",
            "Ranking bounds vary unknown win labels at both costs together. They are not confidence intervals.",
            "A known opening refusal earns zero. Unresolved cash stays unknown. Wins require completed net gains.",
            "Observed sales omit missing exits. Unknowns can cancel only on the same order in a paired difference.",
            "Lower forecast error can coincide with worse selections. Overlap can narrow win intervals.",
            "The index holds for the scheduled window. Cash errors and differences use paired observations.",
            "A historical improvement still needs independent validation. No forecasts change live picks.",
        ],
    }
    if two_stage:
        report["limitations"].append(
            "Signal-only errors can include outcomes beyond the split. They cannot satisfy the historical checks.")
    else:
        report["participation"] = evidence
    receipts = []
    for name, study in studies.items():
        item = report[name] = study.report(len(signals))
        receipts.append([name, _digest(study.receipts), item["released"], item["later"]])
    report["control_id"] = _digest([implementation_pin(), history.study_id, history.horizon_models_id,
                                    retry, sorted(signals.items()), {k: v.report() for k, v in terms.items()},
                                    [[name, study.length, study.controls] for name, study in studies.items()]])
    report["review_id"] = _digest([report["method"], report["control_id"], str(start), str(split),
                                   evidence["digest"] if evidence else None, receipts])
    return report


def _errors(top):
    return {**error_summary(top), "mse_change": top["mse_change"]}


def _summary_case(name, period, cost, window, challenger):
    scores = window[cost]
    top = scores["top_3"]
    return {
        "horizon": name, "period": period, "cost": cost, "scheduled_dates": window["scheduled_dates"],
        "states": window["states"], "mature_dates": scores["dates"], "incomplete": scores["incomplete"],
        **_errors(top),
        "changes": scores["changes"],
        "observed_sales": {k: scores[k]["observed_sales"] for k in ("direct", challenger)},
        "lists": {k: {f: scores[k][f] for f in ("selected", "active_dates", "unknown_selection", "unresolved",
                                                  "unfilled", "unallocated", "net_cash", "cash_per_date")}
                  for k in ("direct", challenger)},
        "difference": scores["difference"], "benchmark": scores["benchmark"],
        "checks": scores["checks"], "passed": scores["passed"],
    }


def cash_summary(replay):
    """Bound agent output to eight cases from an already computed historical replay."""
    _require(isinstance(replay, dict) and replay.get("kind") == "historical_horizon_replay"
             and ("participation_cash" in replay) != ("two_stage_cash" in replay),
             "Supply one historical participation or two-stage comparison")
    challenger = "two_stage" if "two_stage_cash" in replay else "participation"
    review = replay[challenger + "_cash"]
    _require(review["method"] == _METHODS[challenger], "Cash method mismatch")
    summary = {
        "kind": "historical_cash_summary", "study_id": replay["study_id"], "evidence_id": replay["evidence_id"],
        "implementation": replay["implementation"], "context": replay["context"],
        "reservation_set_id": replay["reservation_set_id"], "costs": replay["costs"],
        "capital_per_listing": replay["capital_per_listing"],
        "synthetic": replay["context"]["data_kind"] == "synthetic_or_mixed",
        "control_id": review["control_id"],
        "retry_after_receipt": replay.get("retry_after_receipt", False),
        "verified_accuracy": False, "verified_forward": False, "automatic_promotion": False,
        "trading_authority": False, "shared_capital": False,
        **{k: review[k] for k in ("review_id", "method", "currency", "cash_from", "release_before", "limitations")},
        "cases": [],
    }
    if challenger == "participation":
        panel = review["participation"]
        summary.update(panel_digest=panel["digest"], panel_dates=panel["covered_dates"],
                       synthetic=panel["synthetic"] or summary["synthetic"])
    for name in ("swing", "positional"):
        section = review[name]
        summary[name] = {key: section[key] for key in ("status", "horizon_sessions", "training_dates",
                                                       "withheld_dates", "recorded_dates")}
        summary[name]["ordering"] = {p: checked_ordering(section[p], challenger) for p in _PERIODS}
        for period in _PERIODS:
            for cost in ("normal", "doubled"):
                summary["cases"].append(_summary_case(name, period, cost, section[period], challenger))
    return deepcopy(summary)
