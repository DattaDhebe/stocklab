"""Read exact-date forecast records once for a fixed agent market."""

from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple

from . import forecasts
from .arithmetic import research_arithmetic
from .data import _identity
from .economics import (
    HORIZON,
    _check_fill,
    _decimal,
    _fill,
    _mature_sessions,
    _size,
    _terms,
)
from .evidence import EvidenceMarket, _require
from .horizons import HORIZONS
from .provenance import ReplayVersionError
from .shortlist import _check_direction, _direction, _Directions, _due_market, _Ledger
from .validation import _digest


class _Forecast(NamedTuple):
    issuer: str | None
    status: str
    probability: float | None
    sizing: tuple[float, float, int, int] | None
    profit_probability: float | None
    sale_rise_probability: float | None
    original_rank: int | None
    joint_reason: str | None
    model_rank: int | None
    horizons: Mapping | None


_Reservation = tuple[str, Mapping[str, _Forecast]]


class _ScreenReceipt(NamedTuple):
    """Small commitments for optional full-screen reconstruction."""

    study_id: str
    model_id: str
    models_id: str
    calendar_id: str
    reservation_id: str
    captured: str
    snapshot_id: str
    window_id: str
    probabilities_id: str


class _Inventory(NamedTuple):
    """Archive totals fixed after the last verified record at startup."""

    checked: datetime
    cadence: int
    later_recordings: bool
    retained_bytes: int
    rows: int
    reservation_bytes: int
    largest_rows: int
    largest_bytes: int
    stored_reservation_bytes: int
    largest_stored_bytes: int
    reservation_encoding: str | None


def _stamp(market):
    _require(isinstance(market, EvidenceMarket) and market.sessions == market.evidence.sessions
             and market.as_of == market.evidence.as_of and market.exchange == market.evidence.exchange,
             "Forecast history requires the original dated market")
    # input_id is cached on the loaded evidence. An equivalent reprojection
    # can use this history without accessing the source file.
    return (market.evidence.input_id, market.as_of, market.exchange, market.benchmark,
            market.selector, market.min_turnover)


def _issuer(market, ticker):
    _require(type(ticker) is str and ticker.count(":") == 1, "Expected EXCHANGE:SYMBOL")
    venue, symbol = _identity(*ticker.split(":"))
    _require(venue == market.exchange and ticker == f"{venue}:{symbol}", "Wrong venue or ticker")
    if "ambiguous_listing" in market.evidence.blocked.get(ticker, ()):
        return None
    return market.evidence.issuers.get(ticker)


def _grade(market, index, ticker, item, terms, budget):
    close, stop, volume, lot = item.sizing
    row = {"ticker": ticker, "issuer": item.issuer, "close": close, "stop": stop,
           "volume": volume, "lot_size": lot}
    day = market.sessions[index]
    period = market.sessions[index + 1:index + HORIZON + 1]
    outcome = _direction(market._outcome_market(period[-1]), row, day, period, terms)
    plan = _size(market, row, day, terms, budget)
    fill = _fill(market, plan, day, period, terms)
    _check_fill(fill, day, period=period, ticker=ticker, terms=terms, allow_notice=False)
    _check_direction(outcome, fill)
    return outcome, fill


def _grades(market, due, index, ticker, item, terms, budget):
    current = _grade(market, index, ticker, item, terms, budget)
    original = current if due is market else _grade(due, index, ticker, item, terms, budget)
    fill = original[1]
    _require(fill.status != "completed" or fill.label_available_at == due.evidence.cutoff,
             "Expected a grade available at the scheduled fifth decision")
    return current, original


def _call_result(probability, direction, fill, *, compact=False):
    positive = probability >= .5
    known = direction in ("rise", "flat", "fall")
    result = {"direction": direction, "correct": (direction == "rise") == positive if known else None,
              "result": "non_call", "net_pnl": None}
    if not compact:
        result["execution"] = fill.report() if positive else None
    if positive:
        result["result"] = fill.status
        if fill.status == "completed":
            outcome = "win" if fill.profit > 0 else "loss" if fill.profit < 0 else "breakeven"
            result.update(result=outcome, net_pnl=float(fill.profit))
    return result


def _sale_result(item, fill, *, compact=False):
    """Score the simulated sale independently of the direction call or a funding filter."""
    completed = fill.status == "completed"
    rose = fill.sale_above_entry if completed else None
    won = fill.profit > 0 if completed else None

    def correct(probability, outcome):
        if probability is None or outcome is None:
            return None
        return (probability >= .5) == outcome

    return {
        "status": fill.status, "net_pnl": float(fill.profit) if completed else None,
        "sale_above_entry": rose, "net_win": won,
        "profit_correct": correct(item.profit_probability, won),
        "sale_rise_correct": correct(item.sale_rise_probability, rose),
        **({} if compact else fill.sale_fields()),
    }


class _DueStats:
    """Reconcile only the original disjoint scores and calls, without changing the review."""

    def __init__(self):
        self.prices, self.calls = _Directions(), _Ledger()
        self.changed_direction = self.changed_calls = 0

    def add(self, probability, current, original):
        direction, fill = original
        self.prices.add(probability, direction)
        self.changed_direction += direction != current[0]
        if probability >= .5:
            self.calls.pair(probability, direction, fill)
            later = current[1]
            self.changed_calls += (fill.status, fill.profit) != (later.status, later.profit)

    def report(self, prior, counts, priced):
        prices = self.prices.report(prior)
        money = _amounts(self.calls, counts, priced)
        direction = ("known", "correct", "unknown", "unfilled", "accuracy", "brier")
        sales = ("offered", "completed", "wins", "unfilled", "skipped", "unresolved", "net")
        return {
            "scored": {**{k: prices[k] for k in direction}, "changed": self.changed_direction},
            "calls": {**{k: money[k] for k in sales}, "changed": self.changed_calls},
        }


@dataclass(frozen=True, slots=True, repr=False)
class ForecastHistory:
    """Compact immutable records. No paths, market objects or open file handles."""

    study_id: str
    model_id: str
    _prior: float
    study_capital: float
    _market: tuple
    _schedule: tuple[int, ...]
    _records: Mapping[int, _Reservation]
    current_signal: Mapping[str, str] | None
    profit_reference: Mapping | None
    joint_policy: str | None
    horizon_models_id: str | None
    planned_dates: int
    open_dates: tuple[str, ...]
    horizon_calendar_sessions: int
    planned_indexes: tuple[int, ...]
    horizon_calendar_id: str | None
    _calendar: str
    _receipts: Mapping[int, tuple[str, tuple[str, ...]]]
    _inventory: _Inventory
    _horizon_models: str | None = None
    _screen_receipts: Mapping[int, _ScreenReceipt] | None = None

    @property
    def forecast_calendar(self):
        """Return a new copy of the calendar and registration limits fixed at startup."""
        return json.loads(self._calendar)

    def _check(self, market, index):
        _require(_stamp(market) == self._market, "Forecast history belongs to a different market or cutoff")
        _require(type(index) is int and 0 <= index < len(market.sessions), "Invalid forecast session index")

    def check_horizon_calendar(self, market):
        """The current input ID alone cannot bind a prospective schedule."""
        from .study import _calendar_rows

        self._check(market, len(market.sessions) - 1)
        base = market.at(self.planned_indexes[0] - 1).market(market.min_turnover, selector=market.selector)
        rows = _calendar_rows(base, self.horizon_calendar_sessions)
        _require(len(rows) == self.horizon_calendar_sessions and _digest(rows) == self.horizon_calendar_id,
                 "Forecast history belongs to a different horizon calendar")

    def previous_index(self, market: EvidenceMarket, index: int) -> int | None:
        """Return the preceding planned signal even if no forecast was recorded."""
        self._check(market, index)
        position = bisect_left(self._schedule, index)
        return self._schedule[position - 1] if position else None

    def at(self, market: EvidenceMarket, index: int) -> dict[str, dict]:
        """Return independent copies for one signal. Never carry an earlier score forward."""
        self._check(market, index)
        if index not in self._records:
            return {}
        reservation_id, rows = self._records[index]
        result = {}
        for ticker, row in rows.items():
            prediction = {"issuer": row.issuer, "status": row.status, "probability": row.probability,
                          "model_id": self.model_id, "reservation_id": reservation_id}
            if self.horizon_models_id:
                prediction.update(model_rank=row.model_rank,
                                  horizons={k: dict(v) for k, v in row.horizons.items()} if row.horizons else None)
            if self.profit_reference is not None:
                p = row.profit_probability
                above = p > self.profit_reference["profit_prior"] if p is not None else None
                prediction.update(
                    profit_model_id=self.profit_reference["model_id"],
                    profit_probability=p, sale_rise_probability=row.sale_rise_probability,
                    original_rank=row.original_rank, above_profit_prior=above,
                    kept_for_funding=row.original_rank is not None and above is True,
                )
                if self.joint_policy:
                    prediction.update(joint_reason=row.joint_reason,
                                      kept_for_joint=None if row.joint_reason is None else row.joint_reason == "kept")
            result[ticker] = prediction
        return result

    def last_mature(self, market: EvidenceMarket, ticker: str) -> dict:
        """Latest elapsed scheduled window, including overlaps. Never skip an inconvenient outcome."""
        self._check(market, len(market.sessions) - 1)
        return self._last_mature(market.reproject(), ticker)

    @research_arithmetic()
    def _last_mature(self, market, ticker):
        """Use a fresh projection, shared by all tickers in a pick request."""
        latest = len(market.sessions) - 1
        self._check(market, latest)
        issuer = _issuer(market, ticker)
        position = bisect_right(self._schedule, len(_mature_sessions(market)) - 1 - HORIZON)
        result = {"status": "no_mature_window", "signal_date": None, "end_date": None,
                  "probability": None, "normal": None, "doubled": None, "reservation_id": None, "due_date": None,
                  "scope": "Last elapsed scheduled window. May overlap other outcomes.",
                  "reference_per_offer": self.study_capital / 10, "currency": market.evidence.currency}
        if not position:
            return result
        index = self._schedule[position - 1]
        result.update(signal_date=market.sessions[index].isoformat(),
                      end_date=market.sessions[index + HORIZON].isoformat())
        if index not in self._records:
            return dict(result, status="missing")
        receipt, rows = self._records[index]
        result["reservation_id"] = receipt
        item = rows.get(ticker)
        if item is None:
            return dict(result, status="absent")
        if issuer is None or item.issuer != issuer:
            return dict(result, status="identity_unknown")
        result.update(status=item.status, probability=item.probability)
        if item.sizing is None:
            return result
        due = _due_market(market, index)
        original = {"cutoff": due.evidence.cutoff.isoformat(), "normal": None, "doubled": None}
        result["due_date"] = original
        if self.profit_reference is not None:
            original["sale_forecast"] = {}
            result["sale_forecast"] = {
                "profit_probability": item.profit_probability,
                "sale_rise_probability": item.sale_rise_probability,
                "original_rank": item.original_rank, "joint_reason": item.joint_reason,
            }
        normal = _terms(market, None, self.study_capital)
        budget = _decimal(self.study_capital) / 10
        for name, terms in (("normal", normal), ("doubled", replace(normal, multiple=2))):
            current, first = _grades(market, due, index, ticker, item, terms, budget)
            if item.probability is not None:
                result[name] = _call_result(item.probability, *current)
                original[name] = _call_result(item.probability, *first, compact=True)
            if self.profit_reference is not None:
                result["sale_forecast"][name] = _sale_result(item, current[1])
                original["sale_forecast"][name] = _sale_result(item, first[1], compact=True)
        normal.check(market, None, self.study_capital)
        return result

    def track_record(self, market: EvidenceMarket, ticker: str, *, capital=None, cost_bps=None) -> dict:
        """Monitor one issuer's past scores and positive calls without changing its forecasts."""
        self._check(market, len(market.sessions) - 1)
        return self._track_record(market.reproject(), ticker, capital=capital, cost_bps=cost_bps)

    @research_arithmetic()
    def _track_record(self, market, ticker, *, capital=None, cost_bps=None):
        """Check the rebuilt evidence ID before applying explicit scenario overrides."""
        self._check(market, len(market.sessions) - 1)
        issuer = _issuer(market, ticker)
        capital = self.study_capital if capital is None else capital
        normal = _terms(market, cost_bps, capital)
        cases = {"normal": normal, "doubled": replace(normal, multiple=2)}
        groups = ("scored", "calls")
        prices = {c: {k: _Directions() for k in groups} for c in cases}
        books = {c: {k: _Ledger() for k in groups} for c in cases}
        original = {c: _DueStats() for c in cases}
        budget = _decimal(capital) / 10
        counts = Counter(scheduled=len(self._schedule))
        elapsed = len(_mature_sessions(market))
        previous_end = -1
        for index in self._schedule:
            if index + 1 <= previous_end:
                continue
            previous_end = index + HORIZON
            mature = previous_end < elapsed
            counts["windows"] += 1
            counts["mature" if mature else "pending"] += 1
            if index not in self._records:
                if (self.current_signal and self.current_signal["state"] == "open"
                        and index == len(market.sessions) - 1):
                    counts["open"] += 1
                    continue
                counts["missing"] += 1
                counts["missing_mature"] += mature
                continue
            item = self._records[index][1].get(ticker)
            if item is None:
                counts["absent"] += 1
                continue
            if issuer is None or item.issuer != issuer:
                counts["identity_unknown"] += 1
                counts["identity_unknown_mature"] += mature
                continue
            counts[item.status] += 1
            p = item.probability
            if p is None:
                continue
            counts["positive_calls" if p >= .5 else "negative_predictions"] += 1
            if not mature:
                continue
            due = _due_market(market, index)
            for case, terms in cases.items():
                current, first = _grades(market, due, index, ticker, item, terms, budget)
                original[case].add(p, current, first)
                outcome, fill = current
                for group in groups if p >= .5 else ("scored",):
                    prices[case][group].add(p, outcome)
                    books[case][group].pair(p, outcome, fill)
        normal.check(market, cost_bps, capital)
        metrics = {c: {k: prices[c][k].report(self._prior) for k in groups} for c in cases}
        priced = issuer is not None and normal.bps is not None
        money = {c: {k: _amounts(books[c][k], counts, priced) for k in groups} for c in cases}
        fields = ("scheduled windows mature pending open missing missing_mature absent identity_unknown "
                  "identity_unknown_mature excluded abstained scored positive_calls negative_predictions")
        return {
            "ticker": ticker, "issuer": issuer, "model_id": self.model_id, "study_id": self.study_id,
            "as_of": market.as_of.isoformat(), "currency": market.evidence.currency,
            "study_capital": self.study_capital,
            "uses_study_terms": capital == self.study_capital and normal.bps == market.cost_bps,
            "reference_per_offer": float(budget), "cost_bps": normal.bps,
            "coverage": {key: counts[key] for key in fields.split()},
            "direction": metrics, "economics": money,
            "due_date": {case: stats.report(self._prior, counts, priced) for case, stats in original.items()},
            "price_outcomes": {c: {k: books[c][k].price_outcomes(money[c][k]["net"] is not None)
                                   for k in groups} for c in cases},
            "review": _review(issuer, counts, metrics, money, normal.bps),
            "verified_forward": False, "verified_accuracy": False, "automatic_promotion": False,
            "scope": "One issuer, disjoint five-session windows. Calls include every score at least 0.5.",
        }


def _amounts(book, counts, priced):
    mature = counts["mature"]
    gaps = counts["missing_mature"] + counts["identity_unknown_mature"]
    report = book.report(max(mature, 1))
    # Each issuer has one potential offer, independent of the three-slot lists.
    report["idle"] = mature - gaps - report["offered"]
    report["completed_net"] = report["net"] if report["completed"] else None
    if not mature or not priced or gaps or report["unresolved"] or report["skipped"]:
        report["net"] = report["mean_net_per_session"] = None
    return report


def _review(issuer, counts, direction, economics, cost_bps):
    prices = direction["normal"]["scored"]
    calls, stress = (economics[c]["calls"] for c in ("normal", "doubled"))
    comparisons = (prices["prior"], prices["non_rise"])
    checks = {
        "identity_unavailable": issuer is None or counts["identity_unknown"],
        "missing_forecasts": counts["missing"],
        "pending_windows": counts["pending"],
        "no_mature_windows": not counts["mature"],
        "unknown_direction": prices["unknown"],
        "no_known_direction": not prices["known"],
        "no_direction_lift": prices["known"] and
        prices["accuracy"] <= max(b["accuracy"] for b in comparisons),
        "no_brier_improvement": prices["known"] and prices["brier"] >= min(b["brier"] for b in comparisons),
        "missing_costs": cost_bps is None,
        "unresolved_economics": any(case["scored"]["unresolved"] for case in economics.values()),
        "no_completed_positive_calls": not calls["completed"],
        "negative_call_net": calls["completed"] and calls["completed_net"] < 0,
        "negative_stress_net": stress["completed"] and stress["completed_net"] < 0,
    }
    return {"approved": False, "status": "descriptive_only",
            "reasons": [reason for reason, flag in checks.items() if flag]}


def _rows(record, labels):
    # Share immutable ticker and issuer strings across dates, scoped to this load.
    scores = record["probabilities"]
    sale_scores = record.get("profit_scores", {})
    projections = {row["ticker"]: row for row in record.get("horizon_forecasts", ())}
    ranks = {key: i for i, key in enumerate(record["snapshot"]["selected"], 1)}
    for row in record["snapshot"]["candidates"]:
        ticker, issuer = row["ticker"], row["issuer"]
        p = scores.get(ticker)
        status = "excluded" if row["status"] != "WATCH" else "abstained" if p is None else "scored"
        # Every WATCH row in a sale study has a pair, even when all three estimates abstain.
        sizing = ((row["close"], row["stop"], row["volume"], row["lot_size"])
                  if p is not None or ticker in sale_scores else None)
        sale = sale_scores.get(ticker, {})
        entry = projections.get(ticker)
        horizons = MappingProxyType({k: MappingProxyType(entry[k]) for k in HORIZONS}) if entry else None
        yield labels.setdefault(ticker, ticker), _Forecast(
            labels.setdefault(issuer, issuer), status, float(p) if p is not None else None, sizing,
            sale.get("profit_probability"), sale.get("sale_rise_probability"), ranks.get(ticker),
            record.get("joint_verdicts", {}).get(ticker), entry["rank"] if entry else None, horizons)


def load_forecast_history(market: EvidenceMarket, book: Path, study_id: str) -> ForecastHistory:
    """Verify elapsed reservations and keep immutable forecasts and model inputs."""
    try:
        now, book = forecasts._now(), Path(book)
        source, plan, days, dates, present, capacity = forecasts._open_study(market, book, study_id, now)
        stamp = _stamp(source)
        _require(stamp == _stamp(market), "Inconsistent forecast market")
        schedule = tuple(i for day, i in dates.items() if day <= source.as_of)
        records, labels, receipts, screens = {}, {}, {}, {}
        models = forecasts._encode(plan["horizon_models"]).decode() if "horizon_models" in plan else None
        rows = largest_rows = size = largest_bytes = 0
        stored = largest_stored = 0
        for index in schedule:
            paths = forecasts._paths(book, days[index], plan)
            if paths[0] not in present:
                continue
            record, receipt = forecasts._checked(source, plan, study_id, days, index, paths, now)
            count, physical = len(record["snapshot"]["candidates"]), present[paths[0]][2]
            length = receipt.get("storage", {}).get("original_bytes", physical)
            stored += physical
            largest_stored = max(largest_stored, physical)
            rows += count
            size += length
            largest_rows, largest_bytes = max(largest_rows, count), max(largest_bytes, length)
            records[index] = _digest(receipt), MappingProxyType(dict(_rows(record, labels)))
            receipts[index] = receipt["completed_utc"], tuple(record["shortlists"]["calls"])
            if models is not None:
                snapshot = record["snapshot"]
                probabilities = {k: float(v) if v is not None else None for k, v in record["probabilities"].items()}
                screens[index] = _ScreenReceipt(
                    study_id, plan["model_id"], plan["horizon_policy"]["models_id"], plan["horizon_calendar"]["sha256"],
                    records[index][0], snapshot["captured_utc"], snapshot["record_sha256"],
                    record["window_sha256"], _digest(probabilities))
        calendar = json.dumps(forecasts.forecast_calendar(source, plan=plan), allow_nan=False)
        forecasts._unchanged(book, present)
        _require(rows == capacity["used_rows"] and size == capacity["used_bytes"],
                 "Original receipts and retained records disagree")
        index = dates.get(source.as_of)
        loaded = forecasts._now()
        _require(loaded >= now, "Reversed forecast startup clock")
        current = (MappingProxyType(forecasts._signal(source, days, index, loaded, index in records))
                   if index is not None else None)
        opened = tuple(days[i].isoformat() for i in schedule
                       if i not in records and loaded < forecasts._cutoff(source, days, i))
        return ForecastHistory(study_id, plan["model_id"], plan["rise_prior"], plan["settings"]["capital"],
                               stamp, schedule, MappingProxyType(records), current,
                               MappingProxyType(plan["profit_reference"]) if "profit_reference" in plan else None,
                               plan.get("joint_policy"), plan.get("horizon_policy", {}).get("models_id"),
                               plan["windows"], opened, plan.get("horizon_calendar", {}).get("sessions", 0),
                               tuple(dates.values()), plan.get("horizon_calendar", {}).get("sha256"),
                               calendar,
                               MappingProxyType(receipts),
                               _Inventory(loaded, plan["cadence"], len(present) != 1 + 2 * len(records),
                                          sum(v[2] for v in present.values()), rows, size, largest_rows, largest_bytes,
                                          stored, largest_stored, plan.get("reservation_encoding")),
                               models, MappingProxyType(screens) if models is not None else None)
    except ReplayVersionError:
        raise
    except (*forecasts._BAD_INPUT, ValueError, OSError):
        raise ValueError("Cannot verify forecast history for the supplied market and study") from None
