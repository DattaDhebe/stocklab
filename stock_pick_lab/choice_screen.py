"""Freeze alternative top-three lists using only a verified decision-time WATCH screen."""

from collections import Counter
from decimal import Decimal

from .economics import _cash_arithmetic, _decimal, _size, _Terms
from .evidence import EvidenceMarket, _day, _require
from .horizon_allocation import _verify
from .horizon_funding import _check_signals
from .horizon_learning import judgment
from .horizon_metrics import _estimate, _probability
from .horizon_model import _SESSIONS
from .horizon_sale import _validate_offer


def _projection(forecast, name, day):
    _require(isinstance(forecast, dict) and type(forecast.get("horizon_sessions")) is int
             and forecast["horizon_sessions"] == _SESSIONS[name]
             and isinstance(forecast.get("trained_through"), str) and isinstance(forecast.get("released_on"), str)
             and _day(forecast["trained_through"]) <= _day(forecast["released_on"]) < day,
             "Expected a horizon profile released before the signal")
    profit = _estimate(forecast, "profit")
    rise = _estimate(forecast, "sale_rise")
    prior = _probability(forecast.get("profit_prior"))
    if profit is None or rise is None:
        _require(profit is rise is None and forecast.get("judgment") == "abstained",
                 "Expected an explicit horizon abstention")
    else:
        _require(all(forecast.get(key + "_probability_exact") is not None for key in ("profit", "sale_rise"))
                 and forecast.get("judgment") == judgment(rise, profit, prior),
                 "Expected the exact frozen horizon probabilities and judgment")
    return profit


def _compare(pool, probabilities):
    # A missing estimate follows even a zero forecast. Resolve ties by
    # qualified ticker without rounding a long Decimal by negating it.
    def score(key):
        value = probabilities[key]
        return value if value is not None else Decimal(-1)

    chosen = sorted(sorted(pool), key=score, reverse=True)[:3]
    return {"pool": tuple(pool), "chosen": tuple(chosen), "reference": tuple(pool[:3])}


@_cash_arithmetic()
def freeze_choices(view, rows, name, terms, capital):
    """Compare profit and direction ranks before and after ordinary-cost purchase checks.

    Each direction-scored listing gets a fresh budget under both cost schedules.
    The doubled plan never removes a name from either population.
    """
    _require(isinstance(view, EvidenceMarket) and view.as_of == view.sessions[-1]
             and view.evidence.cutoff == view.evidence.standard_decision,
             "Use the scheduled screening decision")
    _require(isinstance(name, str) and name in _SESSIONS and isinstance(terms, dict)
             and terms.keys() == {"normal", "doubled"},
             "Expected a horizon and both cost schedules")
    for multiple, cost in enumerate(("normal", "doubled"), 1):
        model = terms[cost]
        _require(isinstance(model, _Terms) and type(model.multiple) is int and model.multiple == multiple,
                 "Unexpected cost multiple")
        model.check(view, None, capital)
    _require(isinstance(rows, (list, tuple)) and all(isinstance(r, dict) for r in rows),
             "Expected a full WATCH screen")
    _check_signals(view, rows)
    initial = _decimal(capital)
    budget, allowance = initial / 10, initial / 200
    plans = {cost: {} for cost in terms}
    issuers, tickers = set(), set()
    ranking, purchase, probabilities = [], [], {}
    excluded = Counter()
    previous = None
    for rank, row in enumerate(rows, 1):
        _validate_offer(row, terms["normal"], row.get("levels"))
        key, issuer = row["ticker"], row["issuer"]
        _require(key not in tickers and issuer not in issuers, "Repeated screen ticker or issuer")
        tickers.add(key)
        issuers.add(issuer)
        _require(type(row.get("screen_rank")) is int and row["screen_rank"] == rank
                 and "direction_probability" in row and isinstance(row.get("horizons"), dict),
                 "Expected consecutive original screen ranks and forecasts")
        direction = row["direction_probability"]
        if direction is not None:
            _probability(direction)
        order = direction is None, -direction if direction is not None else 0, key
        _require(previous is None or previous < order, "Screen differs from original direction order")
        previous = order
        forecast = row["horizons"].get(name)
        probabilities[key] = _projection(forecast, name, view.as_of)
        if direction is None:
            excluded["missing_direction"] += 1
            continue
        ranking.append(key)
        for cost, model in terms.items():
            plan = _size(view, row, view.as_of, model, budget, allowance)
            if plan["quantity"]:
                _verify(plan, row, model, budget, allowance)
            plans[cost][key] = plan
        ordinary = plans["normal"][key]
        if forecast["judgment"] != "kept":
            excluded[forecast["judgment"]] += 1
        elif not ordinary["quantity"]:
            excluded[ordinary["reason"]] += 1
        else:
            purchase.append(key)
    return {"ranking": _compare(ranking, probabilities), "purchase": _compare(purchase, probabilities),
            "after_cut": tuple(key for key in ranking[:3] if key in purchase),
            "plans": plans, "excluded": dict(excluded)}
