"""Read-only comparisons of a proposed number of shares at two signal dates."""

import json
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

from .arithmetic import research_arithmetic
from .economics import _GAP, _decimal, _reservation_cost, _size
from .evidence import _day, _require
from .feedback_picks import FeedbackIndex, _book_key
from .horizons import HORIZONS
from .quantity_overlap import boundaries, summarize
from .validation import _digest, _encode


@dataclass(frozen=True, slots=True)
class _Projection:
    issuer: str
    rank: int
    original_id: str
    status: str
    through: str | None
    prior: Decimal
    profit: Decimal | None
    rise: Decimal | None
    judgment: str

    def inputs(self):
        if self.rise is None:
            return None
        return {"prior": self.prior, "profit": self.profit, "sale_rise": self.rise}

    def identity(self):
        return [self.issuer, self.rank, self.original_id, self.status, self.through, str(self.prior),
                str(self.profit), str(self.rise), self.judgment]


@research_arithmetic()
def _case(pools, projection, name, market, day, row, quantity, terms, capital):
    plan = _size(market, row, day, terms, capital / 10, capital / 200)
    within = quantity <= plan["quantity"] and quantity % plan["lot_size"] == 0
    case = {"max_independent_quantity": plan["quantity"], "within_independent_limits": within,
            "required_cash": None, "planned_stop_loss": None, "prior_volume_cap": plan["prior_volume_cap"],
            "lot_size": plan["lot_size"], "cost_multiple": terms.multiple, "probability": None, "above_prior": None}
    if quantity % plan["lot_size"]:
        return dict(case, reasons=["invalid_lot"])
    if terms.bps is None:
        return dict(case, reasons=["costs_unknown"])
    ceiling = _decimal(row["close"]) * (1 + _GAP)
    debit, risk = _reservation_cost(terms, ceiling, quantity, _decimal(row["stop"]))
    case.update(required_cash=float(debit), planned_stop_loss=float(risk))
    if projection.rise is None:
        return dict(case, reasons=["abstained"])
    estimate = pools.estimate(name, day, row["close"], quantity, terms, projection.rise)
    p = estimate.probability
    _require(p is None or type(p) is Fraction and 0 <= p <= projection.rise, "Invalid order probability")
    return {**case, **estimate.report(), "above_prior": p > projection.prior if p is not None else None}


class QuantityIndex:
    """Store forecasts only. Use the same annual pool for CLI, MCP and the portfolio simulation."""

    def __init__(self):
        self._rows = {}
        self._cuts = {}
        self._pools = self._key = None
        self.evidence_id = None
        self.retry_after_receipt = False

    def record(self, name, rank, row, original, refit, pools, terms):
        day = refit.day
        key = (name, day.isoformat(), row["ticker"])
        _require(self._key is None and key not in self._rows and name in HORIZONS and 1 <= rank <= 3
                 and (refit.through is None or refit.through < day), "Unexpected order projection or cutoff")
        score = refit.models["score"] if refit.models else {}
        projection = _Projection(row["issuer"], rank, _digest(original), refit.status,
                                 refit.through.isoformat() if refit.through else None,
                                 _decimal(original["profit_prior"]), score.get("profit"),
                                 score.get("sale_rise"), score.get("judgment", "abstained"))
        self._rows[key] = projection
        if original["judgment"] == projection.judgment == "kept":
            cut = boundaries(pools, name, day, row, terms, original["expected_gross"], projection.rise,
                             projection.prior)
            self._cuts[key] = _encode(dict(cut, issuer=row["issuer"], rank=rank))
        return projection.inputs()

    def overlap(self, limit):
        return summarize({key: json.loads(value) for key, value in self._cuts.items()}, limit)

    def digest(self):
        return _digest([[*key, *projection.identity()] for key, projection in sorted(self._rows.items())])

    def bind(self, pools, report):
        _require(self._key is None and "quantity_model" in report, "Expected a fresh order model")
        self._rows = MappingProxyType(dict(self._rows))
        self._cuts = MappingProxyType(dict(self._cuts))
        self._pools = pools
        self._key = _digest([report[k] for k in ("context", "study_id", "horizon_models_id", "reservation_set_id")])
        self.evidence_id = report["evidence_id"]
        self.retry_after_receipt = report.get("retry_after_receipt", False)
        self._check_report(report)

    def _check_report(self, report):
        model = report.get("quantity_model", {})
        _require(self.evidence_id == report.get("evidence_id")
                 and self.retry_after_receipt is report.get("retry_after_receipt", False)
                 and model.get("projection_id") == self.digest()
                 and model.get("pool_id") == self._pools.report()["pool_id"],
                 "Order model does not match the configured replay")

    def verify(self, market, history, report=None):
        _require(history is not None and self._key == _book_key(market, history),
                 "Order model belongs to a different book or market")
        if report is not None:
            self._check_report(report)

    def at(self, market, name, row, view, quantity, terms, capital):
        if not view or not (view["forecast"] or {}).get("horizons"):
            return None
        projection = self._rows.get((name, view["date"], row["ticker"]))
        if projection is None:
            return None
        issued = view["forecast"]
        original = issued["horizons"][name]
        _require(projection.issuer == issued["issuer"] == row["issuer"]
                 and projection.rank == issued["model_rank"] and projection.original_id == _digest(original)
                 and view["close"] == row["close"], "Order projection differs from the issued forecast")
        day = _day(view["date"])
        cut = self._cuts.get((name, view["date"], row["ticker"]))
        data = {"signal_date": view["date"], "issuer": projection.issuer, "ticker": row["ticker"],
                "rank": projection.rank, "quantity": quantity, "prior": float(projection.prior),
                "overlap": json.loads(cut) if cut else None,
                "refit_status": projection.status, "refit_through": projection.through,
                "refit_profit": float(projection.profit) if projection.profit is not None else None,
                "original_judgment": original["judgment"], "refit_judgment": projection.judgment}
        for cost, model in (("normal", terms), ("doubled", replace(terms, multiple=2))):
            data[cost] = _case(self._pools, projection, name, market, day, row, quantity, model, _decimal(capital))
        return data

    def compare(self, market, name, quantity, terms, capital, row, now, old, before):
        current = self.at(market, name, row, now, quantity, terms, capital)
        previous = self.at(market, name, old, before, quantity, terms, capital)
        if current and previous and current["issuer"] != previous["issuer"]:
            previous = None
        deltas = {}
        for cost in ("normal", "doubled"):
            a = current and current[cost].get("probability_exact")
            b = previous and previous[cost].get("probability_exact")
            deltas[cost] = float(100 * (Fraction(a) - Fraction(b))) if a and b else None
        return {"horizon": name, "current": current, "previous": previous, "change_pp": deltas,
                "verified_accuracy": False, "trading_authority": False}


def prepare_indexes(market, history, feedback, quantity, retry_after_receipt):
    from .horizon_replay import replay_horizons

    prior = FeedbackIndex() if feedback else None
    orders = QuantityIndex() if quantity else None
    replay = replay_horizons(market, history, positive_feedback=feedback, _feedback_index=prior,
                             quantity_model=quantity, _quantity_index=orders, detail_limit=0,
                             retry_after_receipt=retry_after_receipt)
    if prior is not None:
        prior.bind(replay)
    return prior, orders
