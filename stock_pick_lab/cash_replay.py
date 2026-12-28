"""Historical comparison of sized order cash with and without venue participation."""

from collections import Counter, deque
from copy import deepcopy
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import pairwise

from .cash_fit import CashFit, Inputs
from .cash_metrics import CashMetrics
from .data import _valid_ohlc, _valid_volume
from .economics import _GAP, _bar_at, _decimal, _mature_sessions
from .evidence import Evidence, _require
from .horizon_coverage import _session_gaps
from .horizon_model import _measurements
from .horizon_sale import _Position
from .paired_replay import _plans, _sale
from .participation import participation
from .provenance import implementation_pin
from .screen_forecasts import _screen_at
from .validation import _digest

_METHOD = "participation-cash-v1"
_PERIODS = ("released", "later")


def _valid_raw(bar):
    return bar is not None and _valid_ohlc(bar) and _valid_volume(bar.volume) and 0 < bar.volume < 2**53


def _features(view, signals, row, ordinary):
    ticker = row["ticker"]
    days = view.sessions[-21:]
    measured = _measurements(row)
    _require(measured and len(days) == 21
             and all(_valid_raw(_bar_at(view.series[ticker], ticker, d)) for d in days),
             "Invalid cash order history")
    price = measured[1][1:]
    # Compare adjusted prices across splits, but validate volumes on raw receipts.
    bars = [_bar_at(signals[ticker], ticker, d) for d in days]
    _require(all(b is not None for b in bars), "Missing opening history")
    inside = equal = 0
    distance = Decimal(0)
    for prior, current in pairwise(bars):
        close, opening = _decimal(prior.close), _decimal(current.open)
        _require(close > 0 and opening > 0, "Invalid prior close or opening")
        band = close * _GAP
        inside += abs(opening - close) <= band and abs(opening * (1 + ordinary.slip) - close) <= band
        equal += opening == close
        distance += abs(opening - close) / close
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
    if position.result["entry"] is not None:
        return 1
    return 0 if event and event["status"] == "unfilled" else None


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
    for row, rank, features, sizes in prepared:
        close = _decimal(row["close"])
        forecasts, inputs = {}, {}
        for cost, plan in sizes.items():
            n = plan["quantity"]
            forecasts[cost] = None
            if n:
                x = inputs[cost] = Inputs(*features, close * n * terms[cost].scale / 10000, value)
                forecasts[cost] = fits[cost].predict(x, close, n, terms[cost])
        normal = forecasts["normal"]
        if rank is None or not sizes["normal"]["quantity"]:
            selected = {"direct": False, "participation": False}
        elif normal is None:
            selected = None
        else:
            selected = {k: normal[k] > 0 for k in ("direct", "participation")}
        projections.append((row, rank, sizes, inputs, forecasts, selected))
    return projections


def _settle(projections, first, terminal, day, period, fits, terms, retry, metrics):
    details = []
    labels = {key: [] for key in terms}
    orders = {key: [] for key in terms}
    for row, rank, sizes, inputs, forecasts, selected in projections:
        detail = {"ticker": row["ticker"], "issuer": row["issuer"], "rank": rank, "selected": selected}
        for cost, model in terms.items():
            plan = sizes[cost]
            state, reason, net, gross = _outcome(terminal, row, day, period, model, plan, retry)
            bought = None
            if cost in inputs and first is not None:
                bought = _bought(first, row, day, period[0], model, plan)
                cash = Decimal(0) if state == "unfilled" else net
                labels[cost].append((inputs[cost], bought, cash, gross))
            orders[cost].append({"ticker": row["ticker"], "rank": rank, "quantity": plan["quantity"],
                                 "status": state, "net": net, "forecasts": forecasts[cost], "selected": selected})
            scores = forecasts[cost]
            detail[cost] = {"quantity": plan["quantity"], "status": state, "reason": reason,
                            "purchased_at_first_close": bought,
                            "net_cash": float(net) if net is not None else 0 if state == "unfilled" else None,
                            "forecasts": {k: float(v) for k, v in scores.items()} if scores else None,
                            "values_id": _digest([str(net), str(gross), str(scores)])}
        details.append(detail)
    for cost, model in terms.items():
        if first is not None:
            fits[cost].record(period[0], period[-1], labels[cost])
        if terminal is not None and metrics:
            benchmark = model.benchmark_return(terminal, period) if terminal.benchmark else None
            metrics[cost].add(day, orders[cost], benchmark)
    return details


class _Study:
    def __init__(self, length, terms, limit):
        self.length = length
        self.fits = {cost: CashFit() for cost in terms}
        self.metrics = {p: {cost: CashMetrics() for cost in terms} for p in _PERIODS}
        self.counts = {p: Counter() for p in (*_PERIODS, "training", "withheld")}
        self.receipts = []
        self.details = deque(maxlen=limit)

    def process(self, market, calendar, i, mature, start, split, value, state, prepared, first, terms, retry):
        day, end = calendar[i], i + self.length
        due = calendar[end] if end < len(calendar) else None
        key = ("training" if day < start else "later" if day >= split else
               "released" if due and due < split else "withheld")
        if state is None:
            state = "outside_calendar" if due is None else "pending" if end >= mature else "mature"
        self.counts[key][state] += 1
        detail = {"signal_date": str(day), "end_date": str(due) if due else None, "period": key, "status": state}
        if prepared is not None:
            for fit in self.fits.values():
                fit.begin(day)
            detail["support"] = {k: fit.support() for k, fit in self.fits.items()}
            projected = _project(prepared, self.fits, terms, value)
            terminal = _view(market, due) if state == "mature" else None
            period = calendar[i + 1:end + 1]
            detail["orders"] = _settle(projected, first if due else None, terminal, day, period,
                                       self.fits, terms, retry, self.metrics.get(key))
            self.details.append(detail)
        self.receipts.append(_digest(detail))

    def report(self, recorded):
        periods, results = {}, []
        for period, metrics in self.metrics.items():
            counts = self.counts[period]
            incomplete = counts.total() != counts["mature"]
            scores = {cost: book.report(incomplete) for cost, book in metrics.items()}
            results.extend(case["passed"] for case in scores.values())
            periods[period] = {"scheduled_dates": counts.total(), "states": dict(counts), **scores}
        status = "failed" if False in results else "insufficient_evidence" if None in results else "met_in_sample"
        return {**periods, "status": status, "horizon_sessions": self.length, "recorded_dates": recorded,
                "training_dates": self.counts["training"].total(), "withheld_dates": self.counts["withheld"].total(),
                "details_omitted": recorded - len(self.details), "details": list(self.details)}


def compare_cash(market, history, terms, panel, start, split, calendar, lengths, limit, retry, pin):
    """Forecast all sized WATCH orders and compare positive subsets of the original three."""
    _require(all(t.bps is not None for t in terms.values()), "Cash comparison requires known trading costs")
    features, evidence = participation(market, panel, history._schedule)
    _require(pin is None or pin == evidence["digest"], "Changed participation evidence digest")
    signals = {i: _freeze(market, history, i, terms)[1] for i in history._schedule if i in history._records}
    studies = {k: _Study(length, terms, limit) for k, length in lengths.items()}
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
        for study in studies.values():
            study.process(market, calendar, i, mature, start, split, features.get(i), state, prepared, first, terms, retry)
    _require(participation(market, panel, history._schedule) == (features, evidence),
             "Participation evidence changed during replay")
    report = {
        "method": _METHOD, "currency": market.evidence.currency, "cash_from": str(start), "release_before": str(split),
        "participation": evidence, "verified_accuracy": False, "verified_forward": False,
        "automatic_promotion": False, "trading_authority": False, "shared_capital": False,
        "limitations": [
            "Historical standalone orders can overlap. Cash totals are not funded account returns or drawdowns.",
            "Only original top-three offers can be selected. Both lists stay fixed under doubled charges.",
            "A known opening refusal earns zero. Unresolved cash stays unknown. Wins require completed net gains.",
            "Observed sales omit missing exits. Unknowns can cancel only on the same order in a paired difference.",
            "Lower forecast error can coincide with worse selections. Overlap can narrow win intervals.",
            "The index holds for the scheduled window. Cash errors and differences use paired observations.",
            "A historical improvement still needs independent validation. No forecasts change live picks.",
        ],
    }
    receipts = []
    for name, study in studies.items():
        item = report[name] = study.report(len(signals))
        receipts.append([name, _digest(study.receipts), item["released"], item["later"]])
    report["review_id"] = _digest([_METHOD, implementation_pin(), history.study_id, history.horizon_models_id,
                                   str(start), str(split), retry, evidence["digest"], sorted(signals.items()),
                                   {k: v.report() for k, v in terms.items()}, receipts])
    return report


def _summary_case(name, period, cost, window):
    scores = window[cost]
    top = scores["top_3"]
    return {
        "horizon": name, "period": period, "cost": cost, "scheduled_dates": window["scheduled_dates"],
        "states": window["states"], "mature_dates": scores["dates"], "incomplete": scores["incomplete"],
        **{key: top[key] for key in ("positive_quantity", "scored", "scored_dates", "missing_forecast",
                                     "missing_outcome")},
        "date_rmse": {k: v["date_rmse"] for k, v in top["models"].items()},
        "changes": scores["changes"],
        "observed_sales": {k: scores[k]["observed_sales"] for k in ("direct", "participation")},
        "lists": {k: {f: scores[k][f] for f in ("selected", "active_dates", "unknown_selection", "unresolved",
                                                  "unfilled", "unallocated", "net_cash", "cash_per_date")}
                  for k in ("direct", "participation")},
        "difference": scores["difference"], "benchmark": scores["benchmark"],
        "checks": scores["checks"], "passed": scores["passed"],
    }


def cash_summary(replay):
    """Bound agent output to eight cases from an already computed historical replay."""
    _require(isinstance(replay, dict) and replay.get("kind") == "historical_horizon_replay"
             and "participation_cash" in replay, "Supply a historical participation comparison")
    review = replay["participation_cash"]
    panel = review["participation"]
    summary = {
        "kind": "historical_cash_summary", "study_id": replay["study_id"], "evidence_id": replay["evidence_id"],
        "implementation": replay["implementation"], "context": replay["context"],
        "reservation_set_id": replay["reservation_set_id"], "costs": replay["costs"],
        "capital_per_listing": replay["capital_per_listing"],
        "synthetic": panel["synthetic"] or replay["context"]["data_kind"] == "synthetic_or_mixed",
        "panel_digest": panel["digest"], "panel_dates": panel["covered_dates"],
        "retry_after_receipt": replay.get("retry_after_receipt", False),
        "verified_accuracy": False, "verified_forward": False, "automatic_promotion": False,
        "trading_authority": False, "shared_capital": False,
        **{k: review[k] for k in ("review_id", "method", "currency", "cash_from", "release_before", "limitations")},
        "cases": [],
    }
    for name in ("swing", "positional"):
        section = review[name]
        summary[name] = {key: section[key] for key in ("status", "horizon_sessions", "training_dates",
                                                       "withheld_dates", "recorded_dates")}
        for period in _PERIODS:
            for cost in ("normal", "doubled"):
                summary["cases"].append(_summary_case(name, period, cost, section[period]))
    return deepcopy(summary)
