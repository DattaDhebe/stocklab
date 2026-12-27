"""Estimate line items on one hypothetical fill in local currency."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext

_ZERO = Decimal(0)
_FIELDS = {"name", "increment", "fixed", "bps", "minimum", "maximum", "on"}


def _number(value, maximum=1e15):
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        raise ValueError("Expected a bounded, nonnegative charges amount")
    return Decimal(str(value))


@dataclass(frozen=True)
class _Rule:
    name: str
    increment: Decimal
    fixed: Decimal
    rate: Decimal
    minimum: Decimal
    maximum: Decimal | None
    on: tuple[str, ...]

    def amount(self, gross, billed):
        base = sum(billed[k] for k in self.on) if self.on else gross
        value = max(self.minimum, self.fixed + self.rate * base)
        if self.maximum is not None:
            value = min(value, self.maximum)
        steps = (value / self.increment).to_integral_value(rounding=ROUND_HALF_UP)
        return steps * self.increment


def _rules(items):
    if type(items) is not list or len(items) > 16:
        raise ValueError("Expected a list of at most 16 charges per side")
    rules = {}
    for item in items:
        if type(item) is not dict or set(item) - _FIELDS:
            raise ValueError("Invalid charges rule")
        name = item.get("name")
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", name)
                or name in rules):
            raise ValueError("Expected a unique short charges name per side")
        step = _number(item.get("increment"))
        fixed = _number(item.get("fixed", 0))
        rate = _number(item.get("bps", 0), 10_000) / 10_000
        lo = _number(item.get("minimum", 0))
        hi = _number(item["maximum"]) if "maximum" in item else None
        if step < Decimal("1e-8") or step.as_tuple().exponent < -8:
            raise ValueError("Use a positive charges increment with up to eight decimal places")
        if lo % step or (hi is not None and (hi < lo or hi % step)):
            raise ValueError("Charges bounds must be ordered multiples of the increment")
        if not fixed and not rate:
            raise ValueError("Expected a positive fixed amount or bps rate")
        on = item.get("on", [])
        if "on" in item and (
            type(on) is not list or not 1 <= len(on) <= len(rules) or not rate
            or any(type(k) is not str or k not in rules or rules[k].on for k in on)
            or len(set(on)) != len(on)
        ):
            raise ValueError("Base a dependent charge on distinct earlier direct charges")
        rules[name] = _Rule(name, step, fixed, rate, lo, hi, tuple(on))
    return tuple(rules.values())


@dataclass(frozen=True)
class ChargeBill:
    lines: tuple[tuple[str, Decimal], ...]
    total: Decimal

    def report(self):
        return {"lines": {name: float(v) for name, v in self.lines}, "total": float(self.total)}


@dataclass(frozen=True)
class ChargeSchedule:
    """Compile a versioned profile once. Its source and rules cannot change during use."""

    source: str
    buy: tuple[_Rule, ...]
    sell: tuple[_Rule, ...]

    @classmethod
    def compile(cls, profile):
        if (type(profile) is not dict or set(profile) != {"version", "buy", "sell"}
                or type(profile["version"]) is not int or profile["version"] != 1):
            raise ValueError("Expected a version 1 charges profile with buy and sell lists")
        buy, sell = _rules(profile["buy"]), _rules(profile["sell"])
        if not buy and not sell:
            raise ValueError("Expected at least one charge")
        return cls(json.dumps(profile, sort_keys=True, allow_nan=False), buy, sell)

    def profile(self) -> dict:
        return json.loads(self.source)

    def assess(self, side: str, gross: Decimal, multiple: int = 1) -> ChargeBill:
        if side not in ("buy", "sell") or not gross.is_finite() or gross < 0:
            raise ValueError("Expected buy or sell and nonnegative local transaction value")
        if not gross:
            return ChargeBill((), _ZERO)
        # Compute taxes on rounded nominal lines. Stress multiplies each line exactly once.
        with localcontext() as context:
            context.prec = 64
            billed = {}
            for line in self.buy if side == "buy" else self.sell:
                billed[line.name] = line.amount(gross, billed)
            lines = tuple((k, v * multiple) for k, v in billed.items())
            return ChargeBill(lines, sum(billed.values(), _ZERO) * multiple)


def validate_charges(profile: dict) -> dict:
    """Return a detached, JSON-compatible copy of a valid charge schedule."""
    return ChargeSchedule.compile(profile).profile()


def estimate_charges(profile: dict, side: str, notional: float, *, doubled: bool = False) -> dict:
    """Estimate charges on a slipped trade value already converted to local currency."""
    if type(doubled) is not bool:
        raise ValueError("Expected a boolean doubled flag")
    schedule = ChargeSchedule.compile(profile)
    return schedule.assess(side, _number(notional, 1e24), 2 if doubled else 1).report()
