"""Estimate local charges per fill and, optionally, per position and session."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import (
    ROUND_HALF_UP,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)

_ZERO = Decimal(0)
_FIELDS = {"name", "increment", "fixed", "bps", "minimum", "maximum", "on"}
_NOTIONAL_LIMIT = 10**24
# Internal lot searches can probe gross values above the standalone estimate limit.
# Allow 64 integer places, 512 fractional places and the full range of JSON float rates.
_PROBE_LIMIT = Decimal("1e64")
_ARITHMETIC = Context(prec=1024, rounding=ROUND_HALF_UP, Emin=-2048, Emax=2048, clamp=0,
                      flags=[], traps=[InvalidOperation, DivisionByZero, Overflow])


def _number(value, maximum=1e15):
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        raise ValueError("Expected a bounded, nonnegative charges amount")
    return Decimal(str(value))


def _gross(value):
    if not isinstance(value, Decimal):
        return _number(value, _NOTIONAL_LIMIT)
    if not value.is_finite() or not 0 <= value <= _PROBE_LIMIT or value.as_tuple().exponent < -512:
        raise ValueError("Invalid local transaction value")
    return value if value else _ZERO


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
        # Compare the exact remainder to half a step, avoiding a rounded division.
        steps, remainder = divmod(value, self.increment)
        if remainder * 2 >= self.increment:
            steps += 1
        return steps * self.increment


def _rules(items):
    if type(items) is not list or len(items) > 16:
        raise ValueError("Expected a list of at most 16 charges per group")
    rules = {}
    for item in items:
        if type(item) is not dict or set(item) - _FIELDS:
            raise ValueError("Invalid charges rule")
        name = item.get("name")
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", name)
                or name in rules):
            raise ValueError("Expected a unique short charges name per group")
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


def _invoice(rules, gross):
    billed = {}
    if gross:
        for line in rules:
            billed[line.name] = line.amount(gross, billed)
    return billed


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
    session: tuple[_Rule, ...] = ()

    @classmethod
    def compile(cls, profile):
        version = profile.get("version") if type(profile) is dict else None
        if type(version) is not int or version not in (1, 2):
            raise ValueError("Expected a version 1 or 2 charges profile")
        expected = {"version", "buy", "sell"}
        if version == 2:
            expected.add("session")
        if set(profile) != expected:
            raise ValueError("Unexpected or missing charges group")
        with localcontext(_ARITHMETIC):
            buy, sell = _rules(profile["buy"]), _rules(profile["sell"])
            session = _rules(profile["session"]) if version == 2 else ()
        if version == 2 and not session:
            raise ValueError("Version 2 requires at least one session charge")
        if {r.name for r in session}.intersection(r.name for r in buy + sell):
            raise ValueError("Session charge names must differ from buy and sell charge names")
        if not buy and not sell and not session:
            raise ValueError("Expected at least one charge")
        return cls(json.dumps(profile, sort_keys=True, allow_nan=False), buy, sell, session)

    def profile(self) -> dict:
        return json.loads(self.source)

    def assess(self, side: str, gross: Decimal, multiple: int = 1) -> ChargeBill:
        """Bill one fill with a fresh session allowance."""
        return self._bill(side, _gross(gross), multiple, _ZERO)

    def sale_after_buy(self, buy_gross: Decimal, sell_gross: Decimal, multiple: int = 1) -> ChargeBill:
        """Bill one sale after a purchase of this position in the same session."""
        return self._bill("sell", _gross(sell_gross), multiple, _gross(buy_gross))

    def _bill(self, side, gross, multiple, prior):
        if side not in ("buy", "sell") or type(multiple) is not int or multiple not in (1, 2):
            raise ValueError("Expected buy or sell with a cost multiplier of 1 or 2")
        if not gross:
            return ChargeBill((), _ZERO)
        with localcontext(_ARITHMETIC):
            billed = _invoice(self.buy if side == "buy" else self.sell, gross)
            if self.session:
                # Each invoice resolves its own rounded taxes before taking the difference.
                before = _invoice(self.session, prior)
                after = _invoice(self.session, prior + gross)
                billed.update((k, v - before.get(k, _ZERO)) for k, v in after.items())
            lines = tuple((k, v * multiple) for k, v in billed.items())
            return ChargeBill(lines, sum((v for _, v in lines), _ZERO))


def validate_charges(profile: dict) -> dict:
    """Return a detached, JSON-compatible copy of a valid charge schedule."""
    return ChargeSchedule.compile(profile).profile()


def estimate_charges(profile: dict, side: str, notional: float, *, doubled: bool = False) -> dict:
    """Estimate charges on a slipped trade value already converted to local currency."""
    if type(doubled) is not bool:
        raise ValueError("Expected a boolean doubled flag")
    schedule = ChargeSchedule.compile(profile)
    return schedule.assess(side, _number(notional, _NOTIONAL_LIMIT), 2 if doubled else 1).report()


def estimate_round_trip(profile: dict, buy_notional: float, sell_notional: float, *,
                        same_session: bool, doubled: bool = False) -> dict:
    """Estimate both fills of one position using slipped notionals in local currency."""
    if type(same_session) is not bool or type(doubled) is not bool:
        raise ValueError("Expected boolean same_session and doubled flags")
    schedule = ChargeSchedule.compile(profile)
    entry = _number(buy_notional, _NOTIONAL_LIMIT)
    exit_value = _number(sell_notional, _NOTIONAL_LIMIT)
    multiple = 2 if doubled else 1
    buy = schedule.assess("buy", entry, multiple)
    sell = (schedule.sale_after_buy(entry, exit_value, multiple) if same_session
            else schedule.assess("sell", exit_value, multiple))
    with localcontext(_ARITHMETIC):
        total = buy.total + sell.total
    return {"buy": buy.report(), "sell": sell.report(), "total": float(total)}
