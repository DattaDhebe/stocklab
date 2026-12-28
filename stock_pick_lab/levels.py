"""Long-only chart references alongside the existing conditional funded size."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal, localcontext
from math import isfinite

from .arithmetic import research_arithmetic
from .economics import (
    _GAP,
    FUNDED_POLICY,
    HORIZON,
    _compare_costs,
    _decimal,
    _sensitivity_case,
    _signal_stop,
    _size,
    _terms,
)
from .research import Market

_TITLE = "Long-only research levels with an illustrative target"
_FIELDS = (
    "entry_reference", "entry_low", "entry_high", "stop_loss", "target", "risk_per_share",
    "risk_per_share_local", "reward_risk", "quantity", "reserved_capital", "planned_stop_loss",
)
_INVALID = (ArithmeticError, KeyError, TypeError, ValueError, IndexError)


def _withheld(reason):
    return {
        **dict.fromkeys(_FIELDS),
        "title": _TITLE, "status": "NO_TRADE", "sizing_status": "withheld", "reason": reason,
        "signal_date": None, "assumptions": None, "scenarios": None,
        "invalidation": "No qualified setup at this cutoff.",
    }


def _rejection(market, row, index, reward_risk):
    if type(index) is not int or not 0 <= index < len(market.sessions):
        return "invalid_signal"
    if index == len(market.sessions) - 1 and market.as_of != market.sessions[index]:
        return "cutoff_missing"
    if type(reward_risk) not in (int, float) or not .1 <= reward_risk <= 10:
        return "invalid_reward_risk"
    if not isinstance(row, dict) or not isinstance(row.get("ticker"), str):
        return "missing_candidate"
    if row.get("status") != "WATCH":
        return "screen_rejected"
    return None


def _branch(terms, plan, opening, sales, *, same_session=False):
    cases = {name: _sensitivity_case(terms, plan, opening, price, same_session=same_session)
             for name, price in sales.items()}
    first = cases["bull"]
    quantity = first["quantity"] if terms.bps is not None else None
    blocked = {"net_pnl": None, "net_pct": None, "positive_after_costs": None, "covers_costs": None}
    return {
        "reserved_quantity": plan["quantity"] if terms.bps is not None else None,
        "quantity": quantity, "entry": first.get("entry"), "outlay": first.get("outlay"),
        "buy_charges": first.get("buy_charges", {}).get("total"),
        "slippage_bps_each_side": first["slippage_bps_each_side"], "charge_multiplier": terms.multiple,
        **{name: {"status": item["status"], "reason": item["reason"], "exit": item.get("exit"),
                  "sell_charges": item.get("sell_charges", {}).get("total"),
                  "proceeds": item.get("proceeds"), "net_pnl": item["net_pnl"], "net_pct": item["net_pct"],
                  "covers_costs": item["covers_costs"], "positive_after_costs": item["positive_after_costs"]}
           for name, item in cases.items()},
        "above_band": dict(blocked, status="refused", reason="open_gap", quantity=0),
        "illiquid_exit": dict(blocked, status="unresolved" if quantity else first["status"],
                              reason="exit_capacity_or_limit" if quantity else first["reason"]),
    }


def _scenario_stop(market, row, day, terms):
    close = _decimal(row["close"])
    return _signal_stop(market, row, day, close * (1 + terms.slip), close * (1 + 2 * terms.slip))


def _scenarios(market, day, terms, plan, cash, close, stop, target, move):
    stressed = replace(terms, multiple=2)
    reduced = _size(market, plan, day, stressed, cash / 10, cash / 200)
    plan, reduced = dict(plan, stop=stop), dict(reduced, stop=stop)
    with localcontext() as context:
        context.prec = 80
        sales = {"bull": target, "flat": close, "bear": stop, "adverse_gap": stop * Decimal(".95")}
        scenarios = {
            "assumptions": "Separate hypothetical raw prices. No intraday sequence, probability "
                           "or execution authority. The adverse gap assumes a sale 5% below the stop.",
            "raw_open": float(close), "raw_sales": {k: float(v) for k, v in sales.items()},
            "above_band_open": float(close * (1 + 2 * _GAP)),
            "normal": _branch(terms, plan, close, sales),
            "doubled": _branch(stressed, reduced, close, sales),
        }
        if terms.charges and terms.charges.session:
            scenarios["charge_timing"] = "separate_sessions"
            scenarios["same_session"] = {
                "charge_timing": "same_session",
                "normal": _branch(terms, plan, close, sales, same_session=True),
                "doubled": _branch(stressed, reduced, close, sales, same_session=True),
            }
        if move is not None:
            sale = close * (1 + _decimal(move) / 100)
            scenarios["custom"] = {
                "gross_move_pct": move, "raw_sale": float(sale),
                **_compare_costs(terms, plan, stressed, reduced, close, sale),
            }
        return scenarios


def _levels(market, row, index, *, reward_risk=2.0, capital=100000.0, cost_bps=None, gross_move_pct=None) -> dict:
    """Use a caller-verified row from the original screen without repeating the full ranking."""
    if reason := _rejection(market, row, index, reward_risk):
        return _withheld(reason)
    if gross_move_pct is not None and (
            type(gross_move_pct) not in (int, float) or not -100 < gross_move_pct <= 1000):
        return _withheld("invalid_gross_move")
    day = market.sessions[index]
    try:
        if any(type(row.get(k)) not in (int, float) or not isfinite(row[k]) for k in ("close", "stop")):
            return _withheld("missing_or_invalid_price")
        terms = _terms(market, cost_bps, capital)
        close, stop = _decimal(row["close"]), _scenario_stop(market, row, day, terms)
        if not 0 < stop < close or stop < close * Decimal("0.90"):
            return _withheld("invalid_stop")
        distance = close - stop
        target = close + _decimal(reward_risk) * distance
        if not isfinite(float(target)) or float(target) <= row["close"]:
            return _withheld("invalid_target")

        evidence = getattr(market, "evidence", None)
        # Dated candidates carry the raw volume visible on that decision date.
        # The final evidence view can contain a later correction of that volume.
        volume = row.get("volume")
        if volume is None and evidence is None:
            volume = market.series[row["ticker"]][day].volume
        if type(volume) is not int or volume <= 0:
            return _withheld("missing_or_invalid_volume")
        cash = _decimal(capital)
        plan = _size(market, dict(row, volume=volume), day, terms, cash / 10, cash / 200)
        scenarios = _scenarios(market, day, terms, plan, cash, close, stop, target, gross_move_pct)
        terms.check(market, cost_bps, capital)
    except _INVALID:
        return _withheld("invalid_sizing_inputs")

    funded = bool(plan["quantity"])
    costs = terms.report()
    costs.pop("benchmark_gross_notional", None)
    return {
        "title": _TITLE, "status": "WATCH", "signal_date": day.isoformat(),
        "entry_reference": row["close"], "entry_low": float(close * (1 - _GAP)),
        "entry_high": float(close * (1 + _GAP)), "stop_loss": row["stop"], "target": float(target),
        "risk_per_share": float(distance), "risk_per_share_local": float(distance * terms.scale),
        "reward_risk": reward_risk,
        "sizing_status": "conditional" if funded else "withheld", "reason": plan["reason"],
        "quantity": plan["quantity"] if terms.bps is not None else None,
        "prior_volume_cap": plan["prior_volume_cap"],
        "reserved_capital": float(plan["reserved"]) if funded else None,
        "planned_stop_loss": float(plan["planned_stop_loss"]) if funded else None,
        "scenarios": scenarios,
        "assumptions": {
            "policy": FUNDED_POLICY, "horizon_sessions": HORIZON, "target_used_for_exit": False,
            "currency": getattr(evidence, "currency", None), "unit_scale": float(terms.scale),
            "lot_size": plan["lot_size"], "capital": capital, "costs": costs,
            "chart": "Price levels and risk per share use quote units before costs, relative to the close.",
            "sizing": "One hypothetical position, limited to 10% of capital, 0.5% planned stop risk "
                      "and 1% of prior volume. Cash amounts use local currency.",
            "exit": "Stop or fifth close only. The illustrative target has no effect on the simulation.",
        },
        "invalidation": "Next open only. The open and slipped entry must both be inside the band. "
                        "Reject an open at or below the stop or risk above 10% of slipped entry. "
                        "Liquidity, price limits and actions can prevent a fill. Gaps can exceed planned loss.",
    }


@research_arithmetic()
def research_levels(market: Market, row: dict, index: int, *, reward_risk: float = 2.0,
                    capital: float = 100000.0, cost_bps: float | None = None,
                    gross_move_pct: float | None = None) -> dict:
    """Check the original WATCH decision before showing price references or a conditional size."""
    if reason := _rejection(market, row, index, reward_risk):
        return _withheld(reason)
    try:
        terms = _terms(market, cost_bps, capital)
        matches = [r for r in market.candidates(index) if r["ticker"] == row["ticker"]]
        if len(matches) != 1:
            return _withheld("missing_or_ambiguous_candidate")
        original = matches[0]
        fields = ("status", "issuer", "close", "stop", "lot_size", "volume")
        if any(row.get(k) != original.get(k) for k in fields):
            return _withheld("candidate_changed")
        result = _levels(market, original, index, reward_risk=reward_risk,
                         capital=capital, cost_bps=cost_bps, gross_move_pct=gross_move_pct)
        terms.check(market, cost_bps, capital)
        return result
    except _INVALID:
        return _withheld("invalid_sizing_inputs")
