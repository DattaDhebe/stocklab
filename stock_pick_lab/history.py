"""Read exact-date forecast records once for a fixed agent market."""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple

from . import forecasts
from .data import _identity
from .economics import HORIZON, _decimal, _fill, _size, _terms
from .evidence import EvidenceMarket, _require
from .shortlist import _direction, _Directions, _Ledger
from .validation import _digest


class _Forecast(NamedTuple):
    issuer: str | None
    status: str
    probability: float | None
    sizing: tuple[float, float, int, int] | None


_Reservation = tuple[str, Mapping[str, _Forecast]]


def _stamp(market):
    _require(isinstance(market, EvidenceMarket) and market.sessions == market.evidence.sessions
             and market.as_of == market.evidence.as_of and market.exchange == market.evidence.exchange,
             "Forecast history requires the original dated market")
    # input_id is cached on the loaded evidence. An equivalent reprojection
    # can use this history without accessing the source file.
    return (market.evidence.input_id, market.as_of, market.exchange, market.benchmark,
            market.selector, market.min_turnover)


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

    def _check(self, market, index):
        _require(_stamp(market) == self._market, "Forecast history belongs to a different market or cutoff")
        _require(type(index) is int and 0 <= index < len(market.sessions), "Invalid forecast session index")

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
        return {ticker: {"issuer": row.issuer, "status": row.status, "probability": row.probability,
                         "model_id": self.model_id, "reservation_id": reservation_id}
                for ticker, row in rows.items()}

    def track_record(self, market: EvidenceMarket, ticker: str, *, capital=None, cost_bps=None) -> dict:
        """Monitor one issuer's past scores and positive calls without changing its forecasts."""
        self._check(market, len(market.sessions) - 1)
        _require(type(ticker) is str and ticker.count(":") == 1, "Expected EXCHANGE:SYMBOL")
        venue, symbol = _identity(*ticker.split(":"))
        _require(venue == market.exchange and ticker == f"{venue}:{symbol}", "Wrong venue or ticker")
        issuer = market.evidence.issuers.get(ticker)
        if "ambiguous_listing" in market.evidence.blocked.get(ticker, ()):
            issuer = None
        capital = self.study_capital if capital is None else capital
        normal = _terms(market, cost_bps, capital)
        cases = {"normal": normal, "doubled": replace(normal, multiple=2)}
        groups = ("scored", "calls")
        prices = {c: {k: _Directions() for k in groups} for c in cases}
        books = {c: {k: _Ledger() for k in groups} for c in cases}
        budget = _decimal(capital) / 10
        counts = Counter(scheduled=len(self._schedule))
        previous_end = -1
        for index in self._schedule:
            if index + 1 <= previous_end:
                continue
            previous_end = index + HORIZON
            mature = previous_end < len(market.sessions)
            counts["windows"] += 1
            counts["mature" if mature else "pending"] += 1
            if index not in self._records:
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
            close, stop, volume, lot = item.sizing
            row = {"ticker": ticker, "issuer": issuer, "close": close, "stop": stop,
                   "volume": volume, "lot_size": lot}
            day = market.sessions[index]
            period = market.sessions[index + 1:previous_end + 1]
            view = market._outcome_market(period[-1])
            for case, terms in cases.items():
                outcome = _direction(view, row, day, period, terms)
                plan = _size(market, row, day, terms, budget)
                fill = _fill(market, plan, day, period, terms)
                for group in groups if p >= .5 else ("scored",):
                    prices[case][group].add(p, outcome)
                    books[case][group].add(fill)
        normal.check(market, cost_bps, capital)
        metrics = {c: {k: prices[c][k].report(self._prior) for k in groups} for c in cases}
        priced = issuer is not None and normal.bps is not None
        money = {c: {k: _amounts(books[c][k], counts, priced) for k in groups} for c in cases}
        fields = ("scheduled windows mature pending missing missing_mature absent identity_unknown "
                  "identity_unknown_mature excluded abstained scored positive_calls negative_predictions")
        return {
            "ticker": ticker, "issuer": issuer, "model_id": self.model_id, "study_id": self.study_id,
            "as_of": market.as_of.isoformat(), "currency": market.evidence.currency,
            "study_capital": self.study_capital,
            "uses_study_terms": capital == self.study_capital and normal.bps == market.cost_bps,
            "reference_per_offer": float(budget), "cost_bps": normal.bps,
            "coverage": {key: counts[key] for key in fields.split()},
            "direction": metrics, "economics": money,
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
    for row in record["snapshot"]["candidates"]:
        ticker, issuer = row["ticker"], row["issuer"]
        p = scores.get(ticker)
        status = "excluded" if row["status"] != "WATCH" else "abstained" if p is None else "scored"
        sizing = (row["close"], row["stop"], row["volume"], row["lot_size"]) if p is not None else None
        yield labels.setdefault(ticker, ticker), _Forecast(
            labels.setdefault(issuer, issuer), status, float(p) if p is not None else None, sizing)


def _versions(paths):
    result = {}
    for path in paths:
        info = path.stat(follow_symlinks=False)
        result[path] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return result


def load_forecast_history(market: EvidenceMarket, book: Path, study_id: str) -> ForecastHistory:
    """Verify elapsed reservations and retain only identity and forecast fields."""
    try:
        now, book = forecasts._now(), Path(book)
        source, plan, days, dates, present = forecasts._open_study(market, book, study_id, now)
        stamp = _stamp(source)
        _require(stamp == _stamp(market), "Inconsistent forecast market")
        schedule = tuple(i for day, i in dates.items() if day <= source.as_of)
        versions = _versions(present)
        records, labels = {}, {}
        for index in schedule:
            paths = forecasts._paths(book, days[index])
            if paths[0] not in present:
                continue
            record, receipt = forecasts._checked(source, plan, study_id, days, index, paths, now)
            records[index] = _digest(receipt), MappingProxyType(dict(_rows(record, labels)))
        _require(set(book.iterdir()) == present and _versions(present) == versions,
                 "Forecast history changed during startup")
        return ForecastHistory(study_id, plan["model_id"], plan["rise_prior"], plan["settings"]["capital"],
                               stamp, schedule, MappingProxyType(records))
    except (*forecasts._BAD_INPUT, ValueError, OSError):
        raise ValueError("Cannot verify forecast history for the supplied market and study") from None
