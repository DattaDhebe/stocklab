"""Reconstruct both sale forecasts for the original five-session screen."""

import json
from datetime import date
from hashlib import sha256

from .arithmetic import research_arithmetic
from .economics import HORIZON, _bar_at
from .evidence import Evidence, EvidenceMarket, _require
from .forecast_calendar import window_digest
from .history import ForecastHistory, _stamp
from .horizon_model import check_models
from .horizons import HORIZONS, freeze_horizons
from .research import protection_levels
from .shortlist import freeze_shortlists
from .snapshot import _record
from .study import _calendar_rows
from .validation import _digest


def _check_session(view, i):
    _require(isinstance(view, EvidenceMarket) and type(i) is int and i == len(view.sessions) - 1 and i > 0
             and view.as_of == view.sessions[i] and view.evidence.cutoff == view.evidence.standard_decision,
             "Reconstruct the original signal at its scheduled decision")


def _inputs(view, history, i):
    _check_session(view, i)
    market = view.reproject()
    stamp = _stamp(market)
    _require(_stamp(view) == stamp, "Changed screen venue, selector or turnover")
    return _verified_inputs(market, history, i, stamp)


def _verified_inputs(market, history, i, stamp):
    """Check a freshly projected market against the original decision and receipts."""
    _check_session(market, i)
    _require(isinstance(history, ForecastHistory) and i in history._schedule and i in history.planned_indexes
             and i in history._records and history._screen_receipts and i in history._screen_receipts
             and type(history._horizon_models) is str, "Expected a recorded horizon screen for this session")
    receipt = history._screen_receipts[i]
    reservation_id, saved = history._records[i]
    _require(history.study_id == receipt.study_id and history.model_id == receipt.model_id
             and history.horizon_models_id == receipt.models_id and history.horizon_calendar_id == receipt.calendar_id
             and reservation_id == receipt.reservation_id, "Changed model, study, calendar or reservation")
    _require(stamp[2:] == history._market[2:], "Changed screen venue, selector or turnover")
    base = market.at(history.planned_indexes[0] - 1).market(market.min_turnover, selector=market.selector)
    calendar = _calendar_rows(base, history.horizon_calendar_sessions)
    _require(calendar and len(calendar) == history.horizon_calendar_sessions and _digest(calendar) == receipt.calendar_id
             and window_digest(market, i, through=date.fromisoformat(calendar[-1][0])) == receipt.window_id,
             "Changed forecast calendar or original window")
    _require(sha256(history._horizon_models.encode()).hexdigest() == receipt.models_id, "Changed horizon models")
    models = check_models(json.loads(history._horizon_models), base.as_of)
    snapshot = _record(market, market.as_of, receipt.captured, 3, HORIZON, None,
                       economic=True, capital=history.study_capital)
    _require(snapshot["record_sha256"] == receipt.snapshot_id, "Changed signal inputs or candidate population")
    return market, models, snapshot, saved, receipt


def _matches_rank(value, expected):
    return value is None if expected is None else type(value) is int and value == expected


def _rank(snapshot, saved, receipt, sale_scores):
    rows = snapshot["candidates"]
    _require(len(saved) == len(rows) and saved.keys() == {r["ticker"] for r in rows},
             "Changed screen population")
    selected = {ticker: n for n, ticker in enumerate(snapshot["selected"], 1)}
    watch, scores = [], {}
    for row in rows:
        key = row["ticker"]
        item = saved[key]
        eligible = row["status"] == "WATCH"
        status = "excluded" if not eligible else "abstained" if item.probability is None else "scored"
        sizing = ((row["close"], row["stop"], row["volume"], row["lot_size"])
                  if eligible and (sale_scores or item.probability is not None) else None)
        _require(item.issuer == row["issuer"] and item.status == status and item.sizing == sizing
                 and _matches_rank(item.original_rank, selected.get(key)),
                 "Changed original issuer, status, sizing or selection rank")
        if eligible:
            watch.append(row)
            scores[key] = item.probability
        else:
            _require(item.probability is None, "Excluded candidate has a direction forecast")
    _require(_digest(scores) == receipt.probabilities_id, "Changed five-session probabilities")
    rank = freeze_shortlists(watch, scores)["rank"]
    ranks = {key: n for n, key in enumerate(rank, 1)}
    for key, item in saved.items():
        _require(_matches_rank(item.model_rank, ranks.get(key))
                 and (item.horizons is not None) == (key in ranks), "Changed original model rank")

    def order(row):
        key = row["ticker"]
        probability = scores[key]
        return probability is None, -probability if probability is not None else 0, key

    watch.sort(key=order)
    _require([row["ticker"] for row in watch[:len(rank)]] == rank, "Inconsistent model order")
    return watch


@research_arithmetic()
def screen_forecasts(view: EvidenceMarket, history: ForecastHistory, i: int) -> list[dict]:
    """Include every WATCH row. Explicit abstentions sort last and are never original offers."""
    return _rows(history, i, _inputs(view, history, i))


@research_arithmetic()
def _screen_at(market: EvidenceMarket, history: ForecastHistory, i: int) -> tuple[EvidenceMarket, list[dict]]:
    """Restore a clean scheduled view on every pass, including the settlement recheck."""
    _require(isinstance(market, EvidenceMarket) and type(i) is int and 0 < i < len(market.sessions),
             "Invalid signal session")
    source = Evidence(market.evidence._source, market.sessions[i], None)
    view = source.market(market.min_turnover, selector=market.selector)
    inputs = _verified_inputs(view, history, i, _stamp(view))
    return view, _rows(history, i, inputs)


def _rows(history, i, inputs):
    market, models, snapshot, saved, receipt = inputs
    watch = _rank(snapshot, saved, receipt, history.profit_reference is not None)
    signals = market.signal_series(i) if watch else {}
    result = []
    # Use the same predictor as the original three without expanding the
    # reservation contract. A forecast below third is a reconstruction.
    for start in range(0, len(watch), 3):
        rows = watch[start:start + 3]
        predictions = freeze_horizons(models, rows, [row["ticker"] for row in rows])
        for row, prediction in zip(rows, predictions, strict=True):
            ticker = row["ticker"]
            item = saved[ticker]
            horizons = {name: prediction[name] for name in HORIZONS}
            if item.horizons is not None:
                original = {k: dict(v) for k, v in item.horizons.items()}
                _require(_digest(horizons) == _digest(original), "Changed recorded horizon forecasts")
            series = signals.get(ticker, {})
            bars = [_bar_at(series, ticker, day) for day in market.sessions[-15:]]
            _require(len(bars) == 15 and None not in bars, "Missing original protection history")
            levels = protection_levels(bars, 3 if market.selector == "full" else 2)
            _require(row["close"] == bars[-1].close and tuple(map(float, levels)) == (row["stop"], row["target"]),
                     "Changed original protection levels")
            result.append({**row, "screen_rank": len(result) + 1, "direction_probability": item.probability,
                           "levels": levels, "horizons": horizons})
    return result
