"""Five-session, long-only research with immutable selections and uncertain fills."""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
from itertools import pairwise
from math import isfinite
from statistics import correlation, fmean
from typing import NamedTuple

from .arithmetic import research_arithmetic
from .charges import ChargeBill, ChargeSchedule
from .correlation import aligned_closes
from .correlation import simple_returns as _moves
from .coverage import decision_coverage, decision_gap
from .data import _valid_ohlc, _valid_price, _valid_volume
from .evidence import EvidenceMarket, _receipt_problem
from .provenance import implementation_pin, require_implementation
from .replay import _matched, _path, _pct, _wilson
from .research import LOOKBACK, Market, protection_levels
from .sale_labels import sale_labels
from .sectors import visible_reviews
from .validation import paired_uncertainty

POLICY = "open-stop-five-v1"
FUNDED_POLICY = "reserved-stop-five-v2"
HORIZON = 5
_GAP = Decimal("0.005")
_SALE_PRECISION = 600  # Up to 65 integer and 512 fractional digits, including room for carries.


@contextmanager
def _cash_arithmetic():
    """Use the same precision for funded cash, guards and reconciliation as for settled sales."""
    with research_arithmetic(), localcontext(prec=_SALE_PRECISION):
        yield


def _decimal(x):
    return Decimal(str(x))


def _outcome_view(market: Market, end: date) -> Market:
    return market._outcome_market(end) if hasattr(market, "_outcome_market") else market


def _bar_at(bars, ticker, day):
    """Treat a misplaced quote as missing, even if its price looks plausible."""
    bar = bars.get(day)
    if getattr(bar, "date", None) == day and getattr(bar, "key", None) == ticker:
        return bar
    return None


def _raw_quote(view: EvidenceMarket, ticker, day):
    """Check the unadjusted observation and its receipt. Fill eligibility is separate."""
    bar = _bar_at(view.series.get(ticker, {}), ticker, day)
    if bar is None:
        return None, "missing_price"
    if not _valid_ohlc(bar):
        return None, "invalid_ohlc"
    if not _valid_volume(bar.volume):
        return None, "invalid_volume"
    received = view.evidence.received.get(ticker, {}).get(day)
    if issue := _receipt_problem(view.evidence, day, received):
        return None, issue
    return bar, None


@dataclass(frozen=True)
class _Terms:
    bps: float | None
    scale: Decimal
    lot_size: int
    buy_tax_bps: float
    sell_tax_bps: float
    multiple: int = 1
    charges: ChargeSchedule | None = None
    benchmark_gross: Decimal | None = None

    @property
    def buy_cost(self) -> Decimal:
        return (_decimal(self.bps) / 2 + _decimal(self.buy_tax_bps)) * self.multiple / 10_000

    @property
    def sell_cost(self) -> Decimal:
        return (_decimal(self.bps) / 2 + _decimal(self.sell_tax_bps)) * self.multiple / 10_000

    @property
    def slip(self) -> Decimal:
        return Decimal("0.0005") * self.multiple

    def report(self) -> dict:
        report = {
            "fee_bps_round_trip": self.bps * self.multiple if self.bps is not None else None,
            "buy_tax_bps": self.buy_tax_bps * self.multiple,
            "sell_tax_bps": self.sell_tax_bps * self.multiple,
            "slippage_bps_each_side": 5 * self.multiple,
        }
        if self.charges:
            report.update(charges=self.charges.profile(), charge_multiplier=self.multiple)
            if self.benchmark_gross is not None:
                report["benchmark_gross_notional"] = float(self.benchmark_gross)
            if self.charges.session:
                report["billing_scope"] = "Per position and exchange session. No cross-position aggregation."
        return report

    def benchmark_return(self, market, period) -> float | None:
        market = _outcome_view(market, period[-1])
        bars = market.series.get(market.benchmark, {})
        if self.bps is None or any(
                (bar := _bar_at(bars, market.benchmark, d)) is None
                or not _valid_ohlc(bar) or not _valid_volume(bar.volume)
                for d in period):
            return None
        if hasattr(market, "evidence") and not all(
                market.evidence.calendar_allows_fill(day) for day in period):
            return None
        if isinstance(market, EvidenceMarket):
            receipts = market.evidence.received.get(market.benchmark, {})
            if any(_receipt_problem(market.evidence, day, receipts.get(day)) for day in period):
                return None
        return self.benchmark_prices(bars[period[0]].open, bars[period[-1]].close)

    def benchmark_prices(self, opening, closing):
        """Use only endpoints after a caller verifies the whole index window."""
        if self.bps is None:
            return None
        cost = _decimal(opening) * (1 + self.slip) * (1 + self.buy_cost)
        proceeds = _decimal(closing) * (1 - self.slip) * (1 - self.sell_cost)
        if self.charges:
            # A fractional index position needs a reference notional for fixed or rounded fees.
            gross = self.benchmark_gross
            proceeds = gross * proceeds / cost
            cost = gross + self.charges.assess("buy", gross, self.multiple).total
            proceeds -= self.charges.assess("sell", proceeds, self.multiple).total
            if proceeds < 0:
                return None
        return float(proceeds / cost - 1)

    def check(self, market, cost_bps, capital):
        """A data adapter must not move sizing assumptions during a calculation."""
        if self != _terms(market, cost_bps, capital, self.multiple):
            raise ValueError("Venue costs, lot size or quote units changed during review")


def _lot(value):
    if type(value) is not int or not 1 <= value <= 10**9:
        raise ValueError("Expected a positive whole lot size up to one billion")
    return value


@research_arithmetic()
def _terms(market, cost_bps, capital, multiple=1):
    if type(capital) not in (int, float) or not .01 <= capital <= 1e15:
        raise ValueError("capital must be between 0.01 and 1e15 in local currency")
    terms = _venue_terms(market, cost_bps, multiple)
    return replace(terms, benchmark_gross=_decimal(capital) / 10) if terms.charges else terms


def _venue_terms(market, cost_bps=None, multiple=1):
    """Compile the local fee and quote rules independently of any benchmark allocation."""
    profile = getattr(market, "charges", None)
    evidence = getattr(market, "evidence", None)
    source = getattr(evidence, "_source", None)
    if source is not None and (profile != evidence.charges or profile != source.profile.get("charges")):
        raise ValueError("Charges changed since the manifest was loaded")
    charges = ChargeSchedule.compile(profile) if profile is not None else None
    default_fee = getattr(market, "cost_bps", 0 if charges else 20.0)
    if cost_bps is None:
        cost_bps = default_fee
    if cost_bps is not None and (
            type(cost_bps) not in (int, float) or not 0 <= cost_bps <= 1_000):
        raise ValueError("cost_bps must be between 0 and 1000")
    taxes = {k: getattr(market, k, 0) for k in ("buy_tax_bps", "sell_tax_bps")}
    for name, value in taxes.items():
        if type(value) not in (int, float) or not 0 <= value <= 1_000:
            raise ValueError(f"{name} must be between 0 and 1000")
    if charges:
        if default_fee not in (None, 0) or cost_bps not in (None, 0) or any(taxes.values()):
            raise ValueError("Itemized charges require zero or omitted cost_bps and tax rates")
        cost_bps = 0
    scale = getattr(market, "unit_scale", 1)
    if type(scale) not in (int, float) or not 1e-9 <= scale <= 1e9:
        raise ValueError("unit_scale must be between 1e-9 and 1e9")
    lot = _lot(getattr(market, "lot_size", 1))
    return _Terms(cost_bps, _decimal(scale), lot, **taxes, multiple=multiple, charges=charges)


def _reservation_cost(terms, price, quantity, stop):
    if not terms.charges:
        with localcontext(prec=_SALE_PRECISION):
            debit = price * quantity * terms.scale * (1 + terms.buy_cost)
            sale = stop * (1 - terms.slip) * quantity * terms.scale
            return debit, debit - sale * (1 - terms.sell_cost)
    gross = price * quantity * terms.scale
    debit = gross + terms.charges.assess("buy", gross, terms.multiple).total
    if stop is None:
        return debit, Decimal(0)
    sale = stop * (1 - terms.slip) * quantity * terms.scale
    exit_fees = terms.charges.assess("sell", sale, terms.multiple).total
    if terms.charges.session:
        # Rounding can make one combined invoice larger than two separate invoices.
        combined = terms.charges.sale_after_buy(gross, sale, terms.multiple)
        exit_fees = max(exit_fees, combined.total)
    return debit, debit - sale + exit_fees


def _charged_lots(terms, price, budget, capacity, lot, stop=None, risk_limit=None):
    """Budget the purchase alone. Reserve for the costlier of the two possible stop dates."""
    low, high = 0, min(capacity, 2**31 - 1) // lot
    best = (0, Decimal(0), Decimal(0))
    while low < high:
        mid = (low + high + 1) // 2
        qty = mid * lot
        debit, risk = _reservation_cost(terms, price, qty, stop)
        if debit <= budget and (risk_limit is None or risk <= risk_limit):
            low = mid
            best = qty, debit, risk
        else:
            high = mid - 1
    return best


def _signal_stop(market, row, day, *entries):
    """Recover an ATR stop when its display shares a float with a 10% risk limit."""
    stop = _decimal(row["stop"])
    if not isinstance(market, Market) or row.get("status") != "WATCH":
        return stop
    if all(row["stop"] != float(price * Decimal(".90")) for price in (_decimal(row["close"]), *entries)):
        return stop
    exact = _original_stop(market, row, day)
    return Decimal(exact.numerator) / exact.denominator


def _original_stop(market, row, day):
    """Recover the original trigger behind a displayed stop, preserving synthetic plan adapters."""
    stop = Fraction(str(row["stop"]))
    if not isinstance(market, Market) or row.get("status") != "WATCH":
        return stop
    # A matching display alone cannot establish that this was a valid stop.
    # Use the adjusted window as known on the signal date, never the exit vintage.
    i = bisect_left(market.sessions, day)
    if i < 14 or i >= len(market.sessions) or market.sessions[i] != day:
        return stop
    ticker = row["ticker"]
    if isinstance(market, EvidenceMarket):
        prefix = market.at(i)
        if row.get("issuer") != prefix.issuers.get(ticker):
            return stop
        series = prefix._protection_bars
    else:
        series = market.series
    bars = series.get(ticker, {})
    window = [_bar_at(bars, ticker, d) for d in market.sessions[i - 14:i + 1]]
    if None in window or window[-1].close != row["close"]:
        return stop
    exact, _ = protection_levels(window, 3 if market.selector == "full" else 2)
    return exact if float(exact) == row["stop"] else stop


def _size(market, row, day, terms, budget, risk_limit=None):
    """Budget the independent label or reserve an exact quantity for shared cash."""
    ticker = row["ticker"]
    if "volume" in row:
        volume = row["volume"]
    else:
        signal_bar = _bar_at(market.series.get(ticker, {}), ticker, day)
        if signal_bar is None:
            raise ValueError("Missing or mismatched signal bar for sizing")
        volume = signal_bar.volume
    if not _valid_volume(volume):
        raise ValueError("Invalid raw signal volume for sizing")
    lot = _lot(row.get("lot_size", terms.lot_size))
    plan = {"ticker": ticker, "issuer": row.get("issuer"), "close": row["close"], "stop": row["stop"],
              "lot_size": lot, "volume": volume, "prior_volume_cap": volume // (100 * lot) * lot,
              "quantity": 0, "status": "NO_TRADE"}
    if terms.bps is None:
        return dict(plan, reason="costs_unknown")
    price, stop = _decimal(row["close"]), _decimal(row["stop"])
    # The order ledger reserves against the frozen public price. Admission
    # compares the original stop to the close, before any opening is observed.
    if not 0 < stop < price or _signal_stop(market, row, day) < price * Decimal("0.90"):
        return dict(plan, reason="invalid_stop")
    ceiling = price * (1 + _GAP)
    if terms.charges:
        qty, reserve, loss = _charged_lots(terms, ceiling, budget, volume // 100,
                                           lot, stop, risk_limit)
    else:
        # A positive fee can disqualify the final share at an exact boundary.
        # Floor the quotient directly, before rounding could make it integral.
        with localcontext(prec=_SALE_PRECISION):
            debit = ceiling * (1 + terms.buy_cost) * terms.scale
            risk = debit - stop * (1 - terms.slip) * (1 - terms.sell_cost) * terms.scale
            units = min(int(budget // debit), volume // 100, 2**31 - 1)
            if risk_limit is not None:
                units = min(units, int(risk_limit // risk))
            qty = units // lot * lot
            reserve, loss = qty * debit, qty * risk
    if risk_limit is None:
        plan.update(budget=budget, quantity_basis="preview_at_maximum_fill")
    if not qty and risk_limit is not None:
        return dict(plan, reason="size_below_lot")
    return dict(plan, status="WATCH", reason="conditional_open", quantity=qty,
                maximum_fill=float(ceiling), minimum_fill=float(price * (1 - _GAP)),
                reserved=reserve, planned_stop_loss=loss)


def _public_plan(plan):
    return {k: float(v) if isinstance(v, Decimal) else v for k, v in plan.items()}


def _sensitivity_bill(terms, side, gross):
    if terms.charges:
        return terms.charges.assess(side, gross, terms.multiple)
    rate = terms.buy_cost if side == "buy" else terms.sell_cost
    total = gross * rate
    # Apply each rate directly. A split-adjusted gross can be a repeating
    # decimal, so subtracting separately rounded amounts can invent a tax.
    fee = gross * (_decimal(terms.bps) * terms.multiple / 20_000)
    tax_bps = terms.buy_tax_bps if side == "buy" else terms.sell_tax_bps
    tax = gross * (_decimal(tax_bps) * terms.multiple / 10_000)
    return ChargeBill((("fee", fee), ("tax", tax)), total)


def _sensitivity_case(terms, plan, opening, sale, *, same_session=False):
    qty = plan.get("quantity", 0)
    result = {
        "status": "unresolved" if plan["reason"] == "costs_unknown" else "refused",
        "reason": plan["reason"], "reserved_quantity": qty, "quantity": 0,
        "slippage_bps_each_side": 5 * terms.multiple, "charge_multiplier": terms.multiple,
        "net_pnl": None, "net_pct": None, "covers_costs": None, "positive_after_costs": None,
    }
    if not qty:
        return result
    entry = opening * (1 + terms.slip)
    stop = _decimal(plan["stop"])
    if opening <= stop or stop < entry * Decimal("0.90"):
        return dict(result, reason="entry_risk")
    exit_price = sale * (1 - terms.slip)
    buy, sell = entry * qty * terms.scale, exit_price * qty * terms.scale
    purchase = _sensitivity_bill(terms, "buy", buy)
    disposal = (terms.charges.sale_after_buy(buy, sell, terms.multiple) if same_session and terms.charges
                else _sensitivity_bill(terms, "sell", sell))
    outlay, proceeds = buy + purchase.total, sell - disposal.total
    result.update(quantity=qty, entry=float(entry), exit=float(exit_price),
                  buy_charges=purchase.report(), sell_charges=disposal.report(), outlay=float(outlay))
    if proceeds < 0:
        return dict(result, status="unresolved", reason="charges_exceed_proceeds")
    net = proceeds - outlay
    return dict(result, status="illustration", reason="assumed_prices", proceeds=float(proceeds),
                net_pnl=float(net), net_pct=float(100 * net / outlay), covers_costs=net >= 0,
                positive_after_costs=net > 0)


def _compare_costs(terms, plan, stress, resized, opening, sale, *, same_session=False):
    """Measure cost sensitivity before and after reapplying the risk and cash limits."""
    original = _sensitivity_case(terms, plan, opening, sale, same_session=same_session)
    held = _sensitivity_case(stress, plan, opening, sale, same_session=same_session)
    flags = original["positive_after_costs"], held["positive_after_costs"]
    comparison = {
        "normal": original, "doubled_same_quantity": held,
        "doubled_resized": _sensitivity_case(stress, resized, opening, sale, same_session=same_session),
        "positive_under_both_at_original_size": all(flags) if None not in flags else None,
        "scope": "Hold the original quantity to isolate cost effects. It may exceed the stressed "
                 "budget or risk cap. Only the resized case reapplies both limits.",
    }
    if terms.charges and terms.charges.session:
        comparison["charge_timing"] = "same_session" if same_session else "separate_sessions"
        if not same_session:
            comparison["same_session"] = _compare_costs(terms, plan, stress, resized, opening, sale,
                                                        same_session=True)
    return comparison


def _cost_sensitivity(market, plan, terms, cash, move):
    """Reprice a fixed hypothetical move without looking up a future bar or changing the plan."""
    stress = replace(terms, multiple=2)
    stressed_plan = plan
    opening = sale = None
    # Reuse the original, frozen quote, lot and volume for the stressed reservation.
    if "volume" in plan:
        stressed_plan = _size(market, plan, market.as_of, stress, cash / 10, cash / 200)
    with localcontext() as context:
        context.prec = 80
        if plan.get("quantity") or stressed_plan.get("quantity"):
            opening = _decimal(plan["close"]) * (1 - _GAP)
            sale = opening * (1 + _decimal(move) / 100)
        comparison = _compare_costs(terms, plan, stress, stressed_plan, opening, sale)
        # Retain the original paper-plan name for the independently resized case.
        comparison["doubled"] = comparison.pop("doubled_resized")
        if "same_session" in comparison:
            same = comparison["same_session"]
            same["doubled"] = same.pop("doubled_resized")
        return {
            "kind": "hypothetical_cost_sensitivity", "gross_move_pct": move,
            "raw_open": float(opening) if opening is not None else None,
            "raw_sale": float(sale) if sale is not None else None,
            "unit_scale": float(terms.scale), "lot_size": plan.get("lot_size"),
            **comparison,
            "limitations": "Assumed prices only. No forecast, execution check, stop path or trade permission.",
        }


@research_arithmetic()
def paper_plan(market: Market, ticker: str, cost_bps: float | None = None,
               capital: float = 100000.0, *, gross_move_pct: float | None = None) -> dict:
    """Size a single hypothetical listing subject to a 0.5% stop-risk budget."""
    if gross_move_pct is not None and (
            type(gross_move_pct) not in (int, float) or not -100 < gross_move_pct <= 1000):
        raise ValueError("gross_move_pct must be greater than -100 and at most 1000")
    terms = _terms(market, cost_bps, capital)
    row = market.analyze(ticker)
    result = {
        "policy": FUNDED_POLICY, "context": market.context(), "ticker": row["ticker"],
        "status": "NO_TRADE", "quantity": 0, "capital": capital,
        **terms.report(),
        "horizon_sessions": HORIZON, "target": None,
        "entry": "Next open only. Open and slipped price must be within 0.5% of the signal close.",
        "exit": "First stop touch at the worse of open and stop, otherwise fifth close. Apply slippage.",
        "limitations": "Illustrative costs. A gap can exceed planned loss. No fill is guaranteed.",
    }
    terms.check(market, cost_bps, capital)
    cash = _decimal(capital)
    if market.as_of != market.sessions[-1]:
        plan = {"reason": "cutoff_missing"}
    elif row["status"] != "WATCH":
        plan = {"reason": "screen_rejected", "reasons": row["reasons"]}
    else:
        plan = _size(market, row, market.as_of, terms, cash / 10, cash / 200)
    if gross_move_pct is not None:
        result["cost_sensitivity"] = _cost_sensitivity(market, plan, terms, cash, gross_move_pct)
    terms.check(market, cost_bps, capital)
    return {**result, **_public_plan(plan)}


@research_arithmetic()
def capture_choices(market: Market, limit: int = 3, cost_bps: float | None = None,
                    capital: float = 100000.0, *, index: int | None = None) -> dict:
    """Freeze each reference budget, volume and stop. Quantity is an opening preview."""
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("limit must be an integer from 1 to 50")
    if index is None:
        if market.as_of != market.sessions[-1]:
            raise ValueError("Choose a completed signal session")
        index = len(market.sessions) - 1
    if type(index) is not int or not 0 <= index < len(market.sessions):
        raise ValueError("Signal outside market history")
    terms = _terms(market, cost_bps, capital)
    day = market.sessions[index]
    rows = market.candidates(index)
    watch = [r for r in rows if r["status"] == "WATCH"]
    # A missing field keeps pre-tax snapshots reproducible with the zero-rate default.
    taxes = {k: v for k, v in terms.report().items() if k.endswith("_tax_bps") and v}
    choices = [_public_plan(_size(market, r, day, terms, _decimal(capital) / 10))
               for r in watch[:limit]]
    terms.check(market, cost_bps, capital)
    return {
        "policy": POLICY, "implementation": implementation_pin(),
        "signal_date": day.isoformat(), "exchange": market.exchange,
        "capital": capital, "cost_bps": terms.bps, "limit": limit, **taxes,
        **({"charges": terms.charges.profile()} if terms.charges else {}),
        "unit_scale": float(terms.scale), "eligible": len(watch), "excluded": len(rows) - len(watch),
        "choices": choices,
    }


class _SaleAmounts(NamedTuple):
    """Executed local amounts. Purchase and sale share counts may differ."""

    buy_gross: Decimal
    sell_gross: Decimal
    buy_cost: Decimal
    sell_cost: Decimal
    settled_income: Decimal


class _Receipt(NamedTuple):
    """Keep the simulator's original decision separate from the mutable report fields."""

    signal: date
    period: tuple[date, ...]
    terms: _Terms
    observed: tuple


@dataclass
class _Fill:
    ticker: str
    status: str
    reason: str
    day: date
    quantity: int = 0
    entry: Decimal | None = None
    exit: Decimal | None = None
    outlay: Decimal = Decimal(0)
    profit: Decimal | None = None
    turnover: Decimal = Decimal(0)
    label_available_at: datetime | None = None
    buy_charges: ChargeBill | None = None
    sell_charges: ChargeBill | None = None
    charge_timing: str | None = None
    exit_capacity: dict | None = None
    proxy_quantity: int | None = None
    entry_blocker: str | None = None
    notice_reviewed_on: date | None = None
    sale_above_entry: bool | None = None
    gross_pnl: Decimal | None = None
    _amounts: _SaleAmounts | None = None
    _receipt: _Receipt | None = field(default=None, repr=False)

    def _observed(self):
        capacity = None if self.exit_capacity is None else tuple(self.exit_capacity.items())
        return (self.ticker, self.status, self.reason, self.day, self.quantity, self.proxy_quantity,
                self.entry_blocker, self.notice_reviewed_on, self.entry, self.exit, capacity,
                self.outlay, self.turnover, self.label_available_at, self.buy_charges, self.sell_charges,
                self.charge_timing, self._amounts)

    @property
    def net(self):
        return float(self.profit / self.outlay) if self.status == "completed" and self.profit is not None else None

    def sale_fields(self):
        """Only label executed sales with a full cash breakdown, never rounded returns."""
        _check_fill(self)
        amounts = self._amounts
        if amounts is None:
            return {}
        labels = sale_labels(**amounts._asdict())
        with localcontext(prec=_SALE_PRECISION):
            if (self.status != "completed" or labels["price_rise"] is not self.sale_above_entry
                    or labels["economic"] is None or Decimal(labels["economic"]["net_pnl"]) != self.profit
                    or amounts.buy_gross + amounts.buy_cost != self.outlay
                    or Decimal(labels["gross_price_pnl"]) + amounts.settled_income != self.gross_pnl):
                raise ValueError("Sale labels do not reconcile with the completed fill")
        return {"sale_labels": labels}

    def report(self):
        labels = self.sale_fields()
        return {"ticker": self.ticker, "status": self.status, "reason": self.reason,
                "date": self.day.isoformat(), "quantity": self.quantity,
                "opening_proxy": {"eligible": None if self.proxy_quantity is None else self.proxy_quantity > 0,
                                  "quantity": self.proxy_quantity, "receipt_verified": False},
                "entry_blocker": self.entry_blocker,
                **({"exit_capacity": self.exit_capacity} if self.exit_capacity is not None else {}),
                "entry": float(self.entry) if self.entry is not None else None,
                "exit": float(self.exit) if self.exit is not None else None,
                "sale_above_entry": self.sale_above_entry,
                "gross_pnl": float(self.gross_pnl) if self.gross_pnl is not None else None,
                "net_pct": _pct(self.net),
                **labels,
                **({"buy_charges": self.buy_charges.report()} if self.buy_charges else {}),
                **({"sell_charges": self.sell_charges.report()} if self.sell_charges else {}),
                **({"charge_timing": self.charge_timing} if self.charge_timing else {}),
                "label_available_at": self.label_available_at.isoformat() if self.label_available_at else None}


def _check_capacity(capacity, *, blocked=False):
    # Ex-date splits may change the share count between purchase and sale.
    if (not isinstance(capacity, dict) or "blocked_by" not in capacity
            or type(capacity.get("required_shares")) is not int
            or type(capacity.get("available_shares")) is not int
            or not 0 < capacity["required_shares"] or capacity["available_shares"] < 0):
        raise ValueError("Invalid exit capacity")
    reason = capacity["blocked_by"]
    if ((reason not in ("volume", "locked", "price_limit") if blocked else reason is not None)
            or reason != "locked" and (reason == "volume") != (
                capacity["required_shares"] > capacity["available_shares"])):
        raise ValueError("Sale status contradicts exit capacity")
    if "reported_volume" in capacity or "earlier_shares" in capacity:
        volume, used = capacity.get("reported_volume"), capacity.get("earlier_shares")
        if (not _valid_volume(volume) or type(used) is not int or used < 0
                or volume // 100 - used != capacity["available_shares"]):
            raise ValueError("Exit capacity contradicts session volume")


_REFUSALS = ("open_gap", "slipped_gap", "entry_risk", "size_below_lot", "entry_capacity")
_SKIPS = ("size_below_lot", "invalid_stop", "issuer_notice", "budget_limit", "sector_limit",
          "sector_unavailable", "duplicate_issuer", "correlation_unknown", "correlation_limit",
          "drawdown_limit", "unknown_exposure")
_UNKNOWN = ("costs_unknown", "issuer_changed", "missing_session", "invalid_ohlc", "invalid_volume",
            "actions_unknown", "action_timing",
            "unsupported_split", "invalid_dividend", "dividend_unresolved", "unsupported_action",
            "entry_locked_or_limited", "exit_capacity_or_limit", "charges_exceed_proceeds")


def _check_refusal(fill, signal, period):
    """An opening proxy can pass before a volume refusal. It is never an executed share."""
    proxy, blocker = fill.proxy_quantity, fill.entry_blocker
    if (fill.quantity != 0 or fill.entry is not None or fill.exit is not None or fill.outlay or fill.turnover
            or any(x is not None for x in (fill.buy_charges, fill.sell_charges, fill.charge_timing,
                                           fill.exit_capacity, fill.notice_reviewed_on))):
        raise ValueError("Skipped or unfilled receipt cannot carry shares or execution amounts")
    if fill.status == "skipped":
        valid = (fill.reason in _SKIPS and (signal is None or fill.day == signal) and proxy is None
                 and (blocker is None or fill.reason == "size_below_lot" and blocker == "prior_volume"))
    else:
        valid = (fill.reason in _REFUSALS and (period is None or fill.day == period[0])
                 and (signal is None or fill.day > signal))
        if fill.reason == "entry_capacity":
            valid = valid and blocker == "capacity" and proxy is not None and proxy > 0
        else:
            valid = valid and proxy in (0, None) and (
                blocker is None or fill.reason == "size_below_lot" and blocker == "prior_volume")
    if not valid:
        raise ValueError("Cannot reconcile refusal with the signal or opening decision")


def _check_unknown(fill, signal, period):
    reason = fill.reason
    if (reason not in _UNKNOWN or signal is not None and fill.day < signal
            or period is not None and (fill.day != signal if reason in ("issuer_changed", "costs_unknown")
                                       else fill.day not in period)):
        raise ValueError("Unresolved receipt contradicts decision or date")
    if fill.entry is None:
        locked = reason == "entry_locked_or_limited"
        if (reason in ("exit_capacity_or_limit", "charges_exceed_proceeds", "dividend_unresolved")
                or reason in ("issuer_changed", "costs_unknown") and fill.quantity != 0
                or period is not None and reason not in ("issuer_changed", "costs_unknown") and fill.day != period[0]
                or fill.outlay or fill.turnover or any(x is not None for x in (
                    fill.exit, fill.buy_charges, fill.sell_charges, fill.charge_timing,
                    fill.exit_capacity, fill.notice_reviewed_on))
                or locked and (fill.entry_blocker not in ("locked", "price_limit")
                               or not fill.quantity or fill.proxy_quantity != fill.quantity)
                or not locked and (fill.proxy_quantity is not None or fill.entry_blocker is not None)):
            raise ValueError("Unresolved purchase contains contradictory execution fields")
        return
    if (not fill.quantity or fill.proxy_quantity != fill.quantity or fill.entry_blocker is not None
            or type(fill.entry) is not Decimal or not fill.entry.is_finite() or fill.entry <= 0
            or not 0 < fill.turnover or not 0 < fill.outlay
            or reason in ("costs_unknown", "issuer_changed", "entry_locked_or_limited")):
        raise ValueError("Unknown exposure needs a valid purchase")
    if fill.notice_reviewed_on is not None and (period is None or (fill.notice_reviewed_on, fill.day)
                                               not in pairwise(period)):
        raise ValueError("Unresolved notice exit requires a prior review")
    if reason == "charges_exceed_proceeds":
        _check_capacity(fill.exit_capacity)
        if (type(fill.exit) is not Decimal or not fill.exit.is_finite() or fill.exit <= 0
                or not isinstance(fill.sell_charges, ChargeBill)):
            raise ValueError("Unverified disposal charge")
    else:
        if fill.exit is not None or fill.sell_charges is not None or fill.charge_timing is not None:
            raise ValueError("No sale price or charges on a blocked exit")
        if reason == "exit_capacity_or_limit":
            _check_capacity(fill.exit_capacity, blocked=True)
        elif fill.exit_capacity is not None:
            raise ValueError("Unexpected exit attempt on an unresolved observation")


def _check_amounts(fill, terms, period):
    amounts = fill._amounts
    if amounts is None:
        # Compact statistical rows can lack a bill. A simulator receipt cannot.
        if fill._receipt is not None or terms is not None:
            raise ValueError("Cannot reconcile sale without execution amounts")
        return
    if (not isinstance(amounts, _SaleAmounts) or fill.exit_capacity is None
            or fill.proxy_quantity != fill.quantity
            or any(type(v) is not Decimal or not v.is_finite() or v < 0 for v in amounts)
            or min(amounts.buy_gross, amounts.sell_gross) <= 0 or amounts.sell_cost > amounts.sell_gross):
        raise ValueError("Cannot reconcile sale amounts with execution")
    buy, sell, purchase, disposal, income = amounts
    shares = fill.exit_capacity["required_shares"]
    if terms is not None:
        same = fill.day == period[0] if period is not None else fill.exit_capacity.get("earlier_shares") == fill.quantity
        if (terms.bps is None or buy != fill.entry * fill.quantity * terms.scale
                or sell != fill.exit * shares * terms.scale
                or fill.exit_capacity.get("earlier_shares") != (fill.quantity if same else 0)
                or same and (fill.reason != "stop" or shares != fill.quantity or income)):
            raise ValueError("Cannot reconcile execution prices or share counts")
        if terms.charges:
            schedule = terms.charges
            buy_bill = schedule.assess("buy", buy, terms.multiple)
            sell_bill = (schedule.sale_after_buy(buy, sell, terms.multiple) if same
                         else schedule.assess("sell", sell, terms.multiple))
            timing = ("same_session" if same else "separate_sessions") if schedule.session else None
            if ((buy_bill, sell_bill, timing) != (fill.buy_charges, fill.sell_charges, fill.charge_timing)
                    or (purchase, disposal) != (buy_bill.total, sell_bill.total)):
                raise ValueError("Cannot reconcile itemized execution charges")
        else:
            with localcontext(prec=_SALE_PRECISION):
                if (any(x is not None for x in (fill.buy_charges, fill.sell_charges, fill.charge_timing))
                        or purchase != buy * terms.buy_cost or disposal != sell * terms.sell_cost):
                    raise ValueError("Cannot reconcile proportional execution charges")
    with localcontext(prec=_SALE_PRECISION):
        if (fill.turnover != buy + sell or fill.outlay != buy + purchase
                or fill.profit != sell - disposal + income - fill.outlay
                or fill.reason == "stop" and sell + income >= buy
                or fill.sale_above_entry is not (sell > buy)
                or fill.gross_pnl is not None and fill.gross_pnl != sell + income - buy):
            raise ValueError("Cannot reconcile sale turnover, fees, income and net outcome")


@research_arithmetic()
def _check_fill(fill, signal=None, *, period=None, ticker=None, terms=None, allow_notice=True,
                allow_unreceipted_skip=False):
    """Validate a result before counting labels or releasing hypothetical cash."""
    if (not isinstance(fill, _Fill) or vars(fill).keys() != _Fill.__dataclass_fields__.keys()
            or type(fill.day) is not date or type(fill.ticker) is not str or not fill.ticker
            or type(fill.status) is not str or type(fill.reason) is not str
            or type(fill.quantity) is not int or fill.quantity < 0
            or fill.proxy_quantity is not None and (type(fill.proxy_quantity) is not int or fill.proxy_quantity < 0)
            or any(type(v) is not Decimal or not v.is_finite() or v < 0 for v in (fill.turnover, fill.outlay))
            or fill.exit_capacity is not None and not isinstance(fill.exit_capacity, dict)
            or ticker is not None and fill.ticker != ticker or type(allow_notice) is not bool
            or not allow_notice and (fill.reason == "issuer_notice_exit" or fill.notice_reviewed_on is not None)
            or terms is not None and not isinstance(terms, _Terms)
            or period is not None and not isinstance(period, (tuple, list))):
        raise ValueError("Cannot reconcile fill fields, listing or execution policy")
    for bill in (fill.buy_charges, fill.sell_charges):
        if bill is not None and (not isinstance(bill, ChargeBill) or type(bill.total) is not Decimal
                                 or not bill.total.is_finite() or bill.total < 0
                                 or any(type(v) is not Decimal or not v.is_finite() or v < 0 for _, v in bill.lines)
                                 or sum((v for _, v in bill.lines), Decimal(0)) != bill.total):
            raise ValueError("Cannot reconcile itemized charges with the fill")
    receipt = fill._receipt
    # Bills alone cannot bind a fill to the right slippage, even when fees
    # are zero. Some reviews also count offers vetoed before simulation.
    if terms is not None and receipt is None and not (allow_unreceipted_skip is True and fill.status == "skipped"):
        raise ValueError("Cannot reconcile execution terms without the original simulation receipt")
    if receipt is not None:
        if (not isinstance(receipt, _Receipt) or receipt.observed != fill._observed()
                or signal is not None and receipt.signal != signal
                or period is not None and receipt.period != tuple(period)
                or terms is not None and receipt.terms != terms):
            raise ValueError("Cannot reconcile fill with its original simulated decision")
        signal, period, terms = receipt.signal, receipt.period, receipt.terms
    # A longer observation audit can also supply a genuine early stop.
    # Its longer maturity clock never extends the five-session trading window.
    if (signal is not None and type(signal) is not date
            or period is not None and (len(period) < HORIZON or any(type(d) is not date for d in period)
                                       or any(a >= b for a, b in pairwise(period))
                                       or signal is not None and signal >= period[0]
                                       or len(period) > HORIZON and (
                                           fill.reason != "stop" or fill.day not in period[:HORIZON]))):
        raise ValueError("Cannot reconcile fill with expected sessions")
    if fill.status != "completed":
        # A blocked exit may retain an entry debit and an attempted sale price.
        # Neither supplies a realized outcome.
        if (fill.status not in ("skipped", "unfilled", "unresolved")
                or any(x is not None for x in (fill.profit, fill.gross_pnl, fill.sale_above_entry,
                                              fill._amounts, fill.label_available_at))):
            raise ValueError("Only a completed sale can carry realized outcomes")
        if fill.status == "unresolved":
            _check_unknown(fill, signal, period)
        else:
            _check_refusal(fill, signal, period)
        return
    if (fill.reason not in ("time", "stop", "issuer_notice_exit")
            or fill.entry_blocker is not None or type(fill.quantity) is not int or fill.quantity <= 0
            or fill.proxy_quantity is not None and (type(fill.proxy_quantity) is not int
                                                     or fill.proxy_quantity != fill.quantity)):
        raise ValueError("Completed sale contradicts execution or quantity")
    if (any(type(v) is not Decimal or not v.is_finite() for v in
            (fill.entry, fill.exit, fill.outlay, fill.profit))
            or min(fill.entry, fill.exit, fill.outlay) <= 0 or fill.profit < fill.outlay.copy_negate()
            or fill.gross_pnl is not None and (type(fill.gross_pnl) is not Decimal
                                                or not fill.gross_pnl.is_finite() or fill.gross_pnl < fill.profit)
            or fill.sale_above_entry is not None and type(fill.sale_above_entry) is not bool):
        raise ValueError("Invalid completed sale prices or cash outcome")
    if fill.exit_capacity is not None:
        _check_capacity(fill.exit_capacity)
    if (signal is not None and fill.day <= signal
            or period is not None and (fill.day not in period or fill.reason == "time" and fill.day != period[-1])):
        raise ValueError("Completed sale outside the expected window")
    review = fill.notice_reviewed_on
    if fill.reason == "issuer_notice_exit":
        if (receipt is None or type(review) is not date or review >= fill.day or signal is not None and review <= signal
                or period is not None and (review, fill.day) not in pairwise(period)):
            raise ValueError("Notice sale requires an earlier review and the next session")
    elif review is not None:
        raise ValueError("Unexpected notice on a completed sale")
    _check_amounts(fill, terms, period)


def _mature_sessions(market):
    """A custom as-of timestamp can precede the final session's declared decision."""
    evidence = getattr(market, "evidence", None)
    if evidence is not None and evidence.cutoff < evidence.standard_decision:
        return market.sessions[:-1]
    return market.sessions


def _limited(market, ticker, day, reference, fill):
    bounds = getattr(market, "price_limits", {}).get(ticker, {}).get(day)
    if bounds is None:
        return False
    low, high = map(_decimal, bounds)
    return not low < reference < high or not low < fill < high


@research_arithmetic()
def _fill(market, plan, signal, period, terms, *, vintage=None, notice_dates=None):
    """Bind every disposition, including a refusal, to its decision and terms."""
    qty = plan.get("quantity")
    executable = "budget" in plan or bool(qty)
    if (type(qty) is not int or qty < 0 or qty > 2**31 - 1
            or executable and (plan.get("status") != "WATCH" or plan.get("reason") != "conditional_open")
            or not executable and (plan.get("status") != "NO_TRADE"
                                   or plan.get("reason") not in ("invalid_stop", "size_below_lot", "costs_unknown"))):
        raise ValueError("Cannot reconcile conditional order with its original disposition")
    result = _simulate_fill(market, plan, signal, period, terms, vintage=vintage, notice_dates=notice_dates)
    result._receipt = _Receipt(signal, tuple(period), terms, result._observed())
    _check_fill(result, signal, period=period, ticker=plan["ticker"], terms=terms, allow_notice=bool(notice_dates))
    return result


def _simulate_fill(market, plan, signal, period, terms, *, vintage=None, notice_dates=None):
    """Read only the exposure prefix for actions, never resize from observed fill volume."""
    if not _valid_volume(plan.get("volume")):
        raise ValueError("Invalid frozen signal volume")
    key = plan["ticker"]
    independent = "budget" in plan
    qty = 0 if independent else plan["quantity"]
    if not qty and not independent:
        state = "unresolved" if plan["reason"] == "costs_unknown" else "skipped"
        blocker = "prior_volume" if plan["reason"] == "size_below_lot" and not plan["prior_volume_cap"] else None
        return _Fill(key, state, plan["reason"], signal, entry_blocker=blocker)
    signal_market = market
    if vintage is None:
        market = _outcome_view(market, period[-1])
    elif vintage.cutoff > vintage.standard_decision:
        # On the review date, at() includes the caller's later cutoff. Shared
        # cash must use the same bars and actions as a replay on the next day.
        market = vintage._decision_market
        vintage = market.evidence
    data = market if vintage is None else vintage
    identity = vintage if vintage is not None else getattr(market, "evidence", None)
    if identity is not None and identity.issuers.get(key) != plan["issuer"]:
        return _Fill(key, "unresolved", "issuer_changed", signal)
    bars = (market.series.get(key, {}) if vintage is None else
            {b.date: b for b in vintage.raw_bars if b.key == key})
    result = _Fill(key, "unresolved", "missing_session", signal, qty)
    prior_capacity = plan["volume"] // 100
    price = Fraction(str(plan["close"]))
    paid = Decimal(0)
    receipts = []
    previous = signal
    for i, day in enumerate(period):
        result.day = day
        bar = _bar_at(bars, key, day)
        if bar is None:
            result.reason = "missing_session"
            return result
        if not _valid_price(bar.open):
            result.reason = "invalid_ohlc"
            return result
        opening = _decimal(bar.open)
        if i == 0:
            entry = opening * (1 + terms.slip)
            stop = _original_stop(signal_market, plan, signal)
        if identity is not None:
            received = identity.received.get(key, {}).get(day)
            if _receipt_problem(identity, day, received):
                result.reason = "missing_session"
                return result
            receipts.append(received)
        if hasattr(market, "actions_between"):
            try:
                options = {"as_of": period[-1]} if vintage is not None else {}
                actions = market.actions_between(key, previous, day, **options)
            except ValueError:
                result.reason = "actions_unknown"
                return result
            if identity is not None:
                receipts.append(identity._inventory[day])
            if actions:
                action = actions[0]
                if len(actions) != 1 or action["ex_date"] != day or not action.get("known_before_open"):
                    result.reason = "action_timing"
                    return result
                if action["kind"] not in ("split", "dividend"):
                    result.reason = "unsupported_action"
                    return result
                if not i and not independent:
                    result.reason = "action_timing"
                    return result
                if action["kind"] == "split":
                    n = Fraction(str(action["numerator"] if "numerator" in action else action["factor"]))
                    d = Fraction(str(action.get("denominator", 1)))
                    shares = qty * n / d
                    if n <= 0 or shares != int(shares) or int(shares) % plan["lot_size"]:
                        result.reason = "unsupported_split"
                        return result
                    qty = int(shares)
                    stop = stop * d / n
                    if not i:
                        price = price * d / n
                        prior_capacity = int(plan["volume"] * n // (100 * d))
                else:
                    payment = action.get("pay_date")
                    amount = _decimal(action["amount"])
                    # A reserved position must settle by its own fifth decision
                    # even when the adapter supplies no separate decision vintage.
                    deadline = period[-1] if not independent or vintage is not None else market.as_of
                    if not 0 < amount < stop:
                        result.reason = "invalid_dividend"
                        return result
                    if i and (not action.get("settled") or not payment or not day <= payment <= deadline):
                        result.reason = "dividend_unresolved"
                        return result
                    if i and identity is not None:
                        receipts.append(action.get("settlement_reviewed_at", action["settled_at"]))
                    # An ex-date buyer receives no distribution. Translate the opening reference.
                    price -= Fraction(amount)
                    paid += qty * amount * terms.scale
                    stop -= Fraction(amount)
        previous = day
        if i == 0:
            band = price * Fraction(_GAP)
            if abs(Fraction(opening) - price) > band:
                return _Fill(key, "unfilled", "open_gap", day, proxy_quantity=0)
            if abs(Fraction(entry) - price) > band:
                return _Fill(key, "unfilled", "slipped_gap", day, proxy_quantity=0)
            if opening <= stop or stop < entry * Decimal("0.90"):
                return _Fill(key, "unfilled", "entry_risk", day, proxy_quantity=0)
            if independent:
                lot = plan["lot_size"]
                budget = _decimal(plan["budget"])
                if terms.charges:
                    qty, _, _ = _charged_lots(terms, entry, budget, prior_capacity, lot)
                else:
                    with localcontext(prec=_SALE_PRECISION):
                        debit = entry * (1 + terms.buy_cost) * terms.scale
                        affordable = int(budget // debit)
                    qty = min(affordable, prior_capacity, 2**31 - 1) // lot * lot
                if not qty:
                    return _Fill(key, "unfilled", "size_below_lot", day, proxy_quantity=0,
                                 entry_blocker="prior_volume" if prior_capacity < lot else None)
                result.quantity = qty
        # An opening refusal uses no later session data. A malformed report
        # cannot establish that a purchase could have taken place.
        if not _valid_ohlc(bar):
            result.reason = "invalid_ohlc"
            return result
        if not _valid_volume(bar.volume):
            result.reason = "invalid_volume"
            return result
        if i == 0:
            result.proxy_quantity = qty
        capacity = bar.volume // 100
        locked = bar.high == bar.low or bar.volume == 0
        if i == 0:
            if locked or _limited(data, key, day, opening, entry):
                result.reason = "entry_locked_or_limited"
                result.entry_blocker = "locked" if locked else "price_limit"
                return result
            if qty > capacity:
                return _Fill(key, "unfilled", "entry_capacity", day, proxy_quantity=qty,
                             entry_blocker="capacity")
            result.entry = entry
            result.turnover = entry * qty * terms.scale
            if terms.charges:
                result.buy_charges = terms.charges.assess("buy", result.turnover, terms.multiple)
            # Preserve small proportional charges even when adding the rate to
            # one would round it away. Keep sizing and execution prices fixed.
            with localcontext(prec=_SALE_PRECISION):
                buy_cost = result.buy_charges.total if result.buy_charges else result.turnover * terms.buy_cost
                result.outlay = result.turnover + buy_cost
            capacity -= qty
        if result.notice_reviewed_on is not None:
            # The prior close scheduled a sale. A later low cannot change its price.
            raw, exit_reason = opening, "issuer_notice_exit"
        elif _decimal(bar.low) <= stop:
            raw, exit_reason = min(opening, stop), "stop"
        elif i == HORIZON - 1:
            raw, exit_reason = _decimal(bar.close), "time"
        else:
            if notice_dates and day in notice_dates:
                result.notice_reviewed_on = day
            continue
        # Check the unrounded execution against venue limits. Convert to
        # decimal only at the invoice boundary, including recurring stops.
        slipped = Fraction(raw) * Fraction(1 - terms.slip)
        exit_price = Decimal(slipped.numerator) / slipped.denominator
        blocker = ("locked" if locked else "volume" if capacity < qty else
                   "price_limit" if _limited(data, key, day, raw, slipped) else None)
        result.exit_capacity = {
            "reported_volume": bar.volume, "earlier_shares": bar.volume // 100 - capacity,
            "available_shares": capacity, "required_shares": qty, "blocked_by": blocker,
        }
        if blocker:
            result.reason = "exit_capacity_or_limit"
            return result
        gross = qty * exit_price * terms.scale
        result.exit = exit_price
        buy_gross = result.turnover
        if terms.charges:
            if terms.charges.session:
                result.charge_timing = "same_session" if i == 0 else "separate_sessions"
            if result.charge_timing == "same_session":
                result.sell_charges = terms.charges.sale_after_buy(buy_gross, gross, terms.multiple)
            else:
                result.sell_charges = terms.charges.assess("sell", gross, terms.multiple)
        # Use the post-split shares for sale proceeds. Distributions affect
        # economic P&L only and cannot change the price comparison.
        with localcontext(prec=_SALE_PRECISION):
            result.turnover += gross
            sell_cost = result.sell_charges.total if result.sell_charges else gross * terms.sell_cost
            proceeds = gross - sell_cost
            if proceeds < 0:
                result.reason = "charges_exceed_proceeds"
                return result
            result._amounts = _SaleAmounts(buy_gross, gross, buy_cost, sell_cost, paid)
            result.gross_pnl = gross + paid - buy_gross
            result.profit = proceeds + paid - result.outlay
        result.sale_above_entry = gross > buy_gross
        result.status = "completed"
        result.reason = exit_reason
        if identity is not None:
            # Even a first-day exit belongs to a five-session study. Keep the
            # outcome date distinct from the time the evidence was available.
            receipts.append(identity._source.calendar[period[-1]].decision)
            result.label_available_at = max(receipts)
        return result
    raise AssertionError("A full window must end in a classified outcome")


@research_arithmetic()
def evaluate_choices(market: Market, capture: dict) -> dict:
    """Join a previously frozen population after five completed exchange sessions."""
    require_implementation(capture)
    try:
        day = date.fromisoformat(capture["signal_date"])
        index = market.sessions.index(day)
        terms = _terms(market, capture["cost_bps"], capture["capital"])
        expected = capture_choices(market, capture["limit"], capture["cost_bps"],
                                   capture["capital"], index=index)
    except (KeyError, TypeError, ValueError):
        raise ValueError("Invalid capture or signal session") from None
    if expected != capture:
        raise ValueError("Original selections or assumptions changed")
    period = _mature_sessions(market)[index + 1:index + HORIZON + 1]
    if len(period) < HORIZON:
        terms.check(market, capture["cost_bps"], capture["capital"])
        return {"status": "pending", "sessions_needed": HORIZON - len(period), "outcomes": []}
    fills = [_fill(market, plan, day, period, terms) for plan in expected["choices"]]
    for fill, plan in zip(fills, expected["choices"], strict=True):
        _check_fill(fill, day, period=period, ticker=plan["ticker"], terms=terms, allow_notice=False)
    terms.check(market, capture["cost_bps"], capture["capital"])
    summary = _Stats()
    summary.add(fills, capture["limit"])
    return {"status": "evaluated", "first_session": period[0].isoformat(),
            "last_session": period[-1].isoformat(), "outcomes": [f.report() for f in fills],
            "summary": summary.report()}


@dataclass
class _Stats:
    windows: list[float | None] = field(default_factory=list)
    hit_rates: list[float | None] = field(default_factory=list)
    states: Counter = field(default_factory=Counter)
    reasons: Counter = field(default_factory=Counter)
    openings: Counter = field(default_factory=Counter)
    wins: int = 0
    abstentions: int = 0
    unresolved_after_entry: int = 0
    positive: float = 0
    negative: float = 0

    def add(self, fills, slots, *, cash=None):
        fills = tuple(fills)
        for fill in fills:
            _check_fill(fill)
        self.abstentions += not fills
        before, wins = self.states["completed"], self.wins
        amount = 0.0
        unknown = False
        for fill in fills:
            self.states[fill.status] += 1
            self.reasons[fill.reason] += 1
            if fill.proxy_quantity is None:
                self.openings["not_assessed"] += 1
            elif not fill.proxy_quantity:
                self.openings["rejected"] += 1
            else:
                self.openings[fill.entry_blocker or "entered"] += 1
            if fill.status == "unresolved":
                # A nonzero order or an opening proxy alone cannot prove a purchase.
                self.unresolved_after_entry += fill.entry is not None
                unknown = True
            net = fill.net
            if net is not None:
                self.wins += fill.profit > 0
                self.positive += max(0, net)
                self.negative += max(0, -net)
                amount += net / slots if cash is None else float(fill.profit / cash)
        self.windows.append(None if unknown else amount)
        count = self.states["completed"] - before
        self.hit_rates.append((self.wins - wins) / count if count and not unknown else None)

    def opening_report(self):
        blockers = {k: self.openings[k] for k in ("capacity", "locked", "price_limit")}
        blocked = sum(blockers.values())
        entered = self.openings["entered"]
        passed = entered + blocked
        return {
            "receipt_verified": False, "passed": passed, "rejected": self.openings["rejected"],
            "not_assessed": self.openings["not_assessed"], "entered": entered,
            "blocked": blocked, "blockers": blockers,
            "blocked_pct_of_passed": _pct(blocked / passed) if passed else None,
        }

    def unresolved_report(self):
        count = self.states["unresolved"]
        return {"unresolved": count,
                "unresolved_before_entry": count - self.unresolved_after_entry,
                "unresolved_after_entry": self.unresolved_after_entry}

    def report(self):
        n = self.states["completed"]
        selected = self.states.total()
        count = len(self.windows)
        rate = self.wins / n if n else None
        return {
            "selected": selected, "completed": n, "wins": self.wins,
            "unfilled": self.states["unfilled"], "skipped": self.states["skipped"],
            **self.unresolved_report(), "outcomes": dict(self.reasons),
            "opening_proxy": self.opening_report(),
            "completion_pct": _pct(n / selected) if selected else None,
            "abstentions": self.abstentions,
            "selection_frequency_pct": _pct(1 - self.abstentions / count) if count else None,
            "hit_rate_pct": _pct(rate), "wilson_95_pct": _wilson(self.wins, n),
            "hypothesis_pct": 80,
            "observed_minus_hypothesis_pp": _pct(rate - .8) if n else None,
            "observed_minus_50_pp": _pct(rate - .5) if n else None,
            "mean_trade_net_pct": _pct((self.positive - self.negative) / n) if n else None,
            "profit_factor": round(self.positive / self.negative, 6) if self.negative else None,
            **_path(self.windows),
        }


def _sector_snapshot(evidence, day):
    """Resolve identity and classification on the signal clock, never the exit clock."""
    source = evidence._source
    decision = source.calendar[day].decision
    assignments = {}
    for ticker, issuer, known, start, end, eligible, _, sector, _ in source.listings:
        if known <= decision and start <= day:
            if ticker in assignments or not eligible or end < day:
                assignments[ticker] = None
            else:
                assignments[ticker] = (issuer, sector, None)
    issuers = {key: terms[0] for key, terms in assignments.items() if terms is not None}
    states, claims = visible_reviews(source.sector_reviews, decision, issuers, source=source)
    for ticker, (status, sector, _) in states.items():
        assignments[ticker] = (issuers[ticker], sector, status)
    return decision, assignments, claims


def _prior_prices(series, days, ticker):
    return aligned_closes(series, days, ticker) if len(days) >= 61 else None


def _prior_returns(series, days, ticker):
    return _moves(_prior_prices(series, days, ticker))


def _correlation_gate(returns, held):
    for prior in held:
        if prior is None or returns is None:
            return "correlation_unknown"
        try:
            value = correlation(returns, prior)
            if not isfinite(value):
                return "correlation_unknown"
            if value > .8:
                return "correlation_limit"
        except (ValueError, ArithmeticError):
            return "correlation_unknown"
    return None


class _ScreenLimits:
    """Freeze aligned returns and sector terms across the cost cases for one decision."""

    def __init__(self, market, index, rows, signals):
        self.signals = signals
        self._source_terms = self._sectors = None
        self.original = self._inputs(market, index, rows)
        _, sectors, inputs = self.original
        offers = []
        for ticker, issuer, sector, reviewed, status, prices in inputs:
            unavailable = reviewed and (status != "current" or not sector)
            if sectors is not None:
                assignment = sectors[1].get(ticker)
                if assignment is None or assignment[0] != issuer:
                    raise ValueError("Changed original listing identity for shared funding")
                _, expected_sector, review = assignment
                if ((review is not None and status != review)
                        or (expected_sector is not None and sector != expected_sector)):
                    unavailable = True
            offers.append((ticker, issuer, sector, unavailable, _moves(prices)))
        self.offers = tuple(offers)

    def _inputs(self, market, index, rows):
        days = market.sessions[max(0, index - 126):index + 1]
        evidence = getattr(market, "evidence", None)
        sectors = None
        if evidence is not None:
            source = evidence._source
            # Reuse only immutable listing and review terms. If new claims
            # arrive, project again so a future receipt has no effect today.
            terms = (source.calendar[days[-1]].decision, tuple(source.listings), tuple(source.sector_reviews))
            if terms != self._source_terms:
                self._source_terms = terms
                self._sectors = _sector_snapshot(evidence, days[-1])
            sectors = self._sectors
        inputs = []
        for row in rows:
            ticker = row["ticker"]
            prices = _prior_prices(self.signals.get(ticker, {}), days, ticker)
            inputs.append((ticker, row.get("issuer") or ticker, row.get("sector"),
                           "sector_review" in row, row.get("sector_review"), prices))
        return days, sectors, inputs

    def check(self, market, index, rows):
        if self.original != self._inputs(market, index, rows):
            raise ValueError("Shared funding inputs changed during the screen")


@dataclass(frozen=True, slots=True)
class _WindowMark:
    """Funding state at a scheduled window end, including cumulative activity."""
    signal: date
    sessions: tuple[date, ...]
    cash: Decimal | None
    completed: int
    skipped: int
    unfilled: int
    wins: int
    abstentions: int


class _Portfolio:
    """Reserve simultaneously at the signal. Release once at the end of the window."""
    def __init__(self, capital):
        self.initial = self.cash = self.peak = _decimal(capital)
        self.stats = _Stats()
        self.block = None
        self.first_halt = None
        self.exposure = []
        self.marks: list[_WindowMark] = []
        self.turnover = Decimal(0)
        self.gains = self.losses = Decimal(0)

    def _record_mark(self, signal, period):
        counts = self.stats.states
        cash = self.cash if self.stats.windows[-1] is not None else None
        self.marks.append(_WindowMark(signal, tuple(period), cash, counts["completed"],
                                      counts["skipped"], counts["unfilled"], self.stats.wins,
                                      self.stats.abstentions))

    @_cash_arithmetic()
    def step(self, market, index, period, rows, terms, signals, vintage, *, notices=None):
        """Return fills in offer order. Optional notices map listing and issuer to review closes."""
        if self.peak < max(self.initial, self.cash) or self.cash <= 0:
            raise ValueError("Cash or peak contradicts starting capital")
        # A funded window releases cash only at its fifth scheduled decision,
        # even when a stop occurred earlier. Independent labels can overlap.
        if (type(index) is not int or index < 0 or index + HORIZON >= len(_mature_sessions(market))
                or tuple(period) != tuple(market.sessions[index + 1:index + HORIZON + 1])):
            raise ValueError("Expected five consecutive completed sessions after the signal")
        day = market.sessions[index]
        if self.marks and (rows or self.stats.states) and day < self.marks[-1].sessions[-1]:
            raise ValueError("Funded reservations cannot overlap the previous window")
        evidence = getattr(market, "evidence", None)
        if evidence is not None and (getattr(vintage, "_source", None) is not evidence._source
                                     or vintage.as_of != period[-1] or vintage.cutoff < vintage.standard_decision):
            raise ValueError("Use the original market evidence through the fifth decision")
        limits = signals if isinstance(signals, _ScreenLimits) else _ScreenLimits(market, index, rows, signals)
        base = min(self.cash, self.initial)
        gross = base / 5
        # Simultaneous reservations share the remaining room above the
        # drawdown floor. A later adverse gap can still cross it.
        risk = min(base / 100, self.cash - self.peak * Decimal("0.9"))
        sectors = Counter()
        issuers, held, plans, offers = set(), [], [], []
        for rank, (row, inputs) in enumerate(zip(rows, limits.offers, strict=True)):
            ticker, issuer, sector, unavailable, returns = inputs
            reason = self.block
            if not reason:
                # Use only the original decision's classification. Later reviews
                # cannot undo reservations or affect the settlement of a sale.
                if unavailable:
                    reason = "sector_unavailable"
                elif issuer in issuers:
                    reason = "duplicate_issuer"
                elif risk <= 0 or gross <= 0:
                    reason = "budget_limit"
                elif sector and sectors[sector] >= base / 10:
                    reason = "sector_limit"
                else:
                    reason = _correlation_gate(returns, held)
            if reason:
                offers.append(_Fill(ticker, "skipped", reason, day))
                continue
            budget = min(gross, base / 10 - sectors[sector]) if sector else min(gross, base / 10)
            allowance = min(risk, base / 200)
            plan = _size(market, row, day, terms, budget, allowance)
            dates = notices.get((ticker, issuer)) if notices else None
            if plan["quantity"] and dates and day in dates:
                offers.append(_Fill(ticker, "skipped", "issuer_notice", day))
                continue
            offers.append(None)
            plans.append((rank, plan, dates))
            if plan["quantity"]:
                # Reprice the reservation from the signal and its original limits
                # before consuming any capacity or looking at a later opening.
                qty = plan["quantity"]
                ceiling = _decimal(row["close"]) * (1 + _GAP)
                reserve, loss = _reservation_cost(terms, ceiling, qty, _decimal(row["stop"]))
                if (plan["ticker"] != ticker or qty <= 0 or qty % plan["lot_size"]
                        or qty > plan["prior_volume_cap"] or not 0 < reserve <= budget or not 0 < loss <= allowance
                        or (reserve, loss) != (plan["reserved"], plan["planned_stop_loss"])):
                    raise ValueError("Invalid cash or loss reservation for the original signal")
                gross -= reserve
                risk -= loss
                sectors[sector] += reserve
                held.append(returns)
                issuers.add(issuer)

        # Keep the original accounting order, skipped offers first, while retaining each rank.
        fills = [f for f in offers if f is not None]
        for rank, plan, dates in plans:
            fill = _fill(market, plan, day, period, terms, vintage=vintage, notice_dates=dates)
            _check_fill(fill, day, period=period, ticker=plan["ticker"], terms=terms, allow_notice=bool(dates))
            if (not fill._receipt or not plan["quantity"] and fill.reason != plan["reason"]
                    or plan["quantity"] and (fill.status == "skipped" or fill.reason == "size_below_lot"
                                             or fill.proxy_quantity not in (None, 0, plan["quantity"]))):
                raise ValueError("Cannot reconcile simulated disposition with the shared reservation")
            if fill.outlay and fill.outlay > plan["reserved"]:
                raise ValueError("Entry debit exceeds the original reservation")
            if fill.status == "completed":
                review = next((d for d in period if d < fill.day and d in dates), None) if dates else None
                if fill.notice_reviewed_on != review or fill.quantity != plan["quantity"]:
                    raise ValueError("Completed sale contradicts reservation or notice schedule")
            offers[rank] = fill
            fills.append(fill)
        # A bad pair or unavailable review affects a single offer. A change
        # to the shared inputs invalidates even earlier provisional decisions.
        limits.check(market, index, rows)
        self.stats.add(fills, 1, cash=self.cash)
        if self.block == "unknown_exposure" or self.stats.windows[-1] is None:
            if self.first_halt is None:
                self.first_halt = {
                    "signal": day.isoformat(), "assessed_on": period[-1].isoformat(),
                    "unresolved": [{"ticker": f.ticker, "date": f.day.isoformat(), "reason": f.reason}
                                   for f in fills if f.status == "unresolved"],
                }
            self.block = "unknown_exposure"
            self.stats.windows[-1] = None
            self._record_mark(day, period)
            return offers
        self.exposure.append(float(sum(f.outlay for f in fills) / self.cash))
        self.turnover += sum(f.turnover for f in fills)
        for fill in fills:
            if fill.status == "completed":
                self.cash += fill.profit
                self.gains += max(0, fill.profit)
                self.losses += max(0, -fill.profit)
        self.peak = max(self.peak, self.cash)
        if not self.block and self.cash <= self.peak * Decimal("0.9"):
            self.block = "drawdown_limit"
            self.first_halt = {"signal": day.isoformat(), "assessed_on": period[-1].isoformat(),
                               "unresolved": []}
        self._record_mark(day, period)
        return offers

    @_cash_arithmetic()
    def report(self):
        known = self.block != "unknown_exposure" and bool(self.exposure)
        return {
            **self.stats.report(), "policy": FUNDED_POLICY, "initial_capital": float(self.initial),
            "ending_cash": float(self.cash) if known else None,
            "max_entry_exposure_pct": _pct(max(self.exposure)) if known else None,
            "mean_entry_exposure_pct": _pct(fmean(self.exposure)) if known else None,
            "gross_turnover_pct": _pct(float(self.turnover / self.initial)) if known else None,
            "cash_profit_factor": float(self.gains / self.losses) if known and self.losses else None,
            "halt": self.block, "first_halt": self.first_halt,
        }


def _prefix_account(book, name, count):
    end = book.marks[count - 1] if count else None
    peak, drawdown = book.initial, Decimal(0)
    for mark in book.marks[:count]:
        peak = max(peak, mark.cash)
        drawdown = max(drawdown, (peak - mark.cash) / peak)
    return {
        "name": name, "selected": end.completed + end.skipped + end.unfilled if end else 0,
        "completed": end.completed if end else 0, "skipped": end.skipped if end else 0,
        "unfilled": end.unfilled if end else 0, "wins": end.wins if end else 0,
        "abstentions": end.abstentions if end else 0,
        "ending_cash": float(end.cash) if end else None,
        "cash_change": float(end.cash - book.initial) if end else None,
        "total_return_pct": _pct(float(end.cash / book.initial - 1)) if end else None,
        "max_drawdown_pct": _pct(float(drawdown)) if end else None,
    }


def _common_horizon(baseline, alternative, names=("normal", "doubled")):
    """Compare only the initial run of jointly valued, contiguous five-session windows."""
    total = len(baseline.marks)
    if baseline.initial != alternative.initial or len(alternative.marks) != total:
        raise ValueError("Funded comparison requires equal starting capital and window counts")
    count, previous = 0, None
    unknown = []
    for a, b in zip(baseline.marks, alternative.marks, strict=True):
        if (a.signal != b.signal or a.sessions != b.sessions or len(a.sessions) != HORIZON
                or (previous is not None and previous != a.signal)
                or any(x >= y for x, y in pairwise((a.signal, *a.sessions)))):
            raise ValueError("Funded comparison requires aligned, consecutive session windows")
        previous = a.sessions[-1]
        if not unknown:
            unknown = [name for name, mark in zip(names, (a, b), strict=True) if mark.cash is None]
            if not unknown:
                count += 1

    complete = bool(count) and count == total
    difference = excess = through = None
    if count:
        last = baseline.marks[count - 1]
        through = last.sessions[-1].isoformat()
        delta = alternative.marks[count - 1].cash - last.cash
        difference, excess = float(delta), _pct(float(delta / baseline.initial))
    return {
        "status": "complete" if complete else "partial" if count else "no_common_window",
        "initial_capital": float(baseline.initial), "total_windows": total,
        "common_windows": count, "excluded_windows": total - count,
        "excluded_sessions": (total - count) * HORIZON,
        "first_signal": baseline.marks[0].signal.isoformat() if total else None,
        "last_common_end": through, "first_unknown": unknown,
        "first_excluded_end": baseline.marks[count].sessions[-1].isoformat() if unknown else None,
        "baseline": _prefix_account(baseline, names[0], count),
        "alternative": _prefix_account(alternative, names[1], count),
        "common_net_difference": difference, "common_return_difference_pp": excess,
        "full_net_difference": difference if complete else None,
        "full_return_difference_pp": excess if complete else None,
        "limitations": "An interruption sets the cutoff in hindsight. A partial comparison cannot "
                       "recover full results or measure losses between window ends.",
    }


def _control_sets(watch, day):
    def seed(row):
        tag = f"fixed-v1/{day.isoformat()}/{row['ticker']}"
        return sha256(tag.encode()).digest()

    trend = sorted(watch, key=lambda r: (-r["close"] / r["features"]["sma_200"], r["ticker"]))
    random = sorted(watch, key=seed)
    return {"top_1": watch[:1], "top_3": watch[:3],
            "trend_1": trend[:1], "trend_3": trend[:3],
            "random_1": random[:1], "random_3": random[:3], "eligible_pool": watch}


_SLOTS = {"top_1": 1, "top_3": 3, "trend_1": 1, "trend_3": 3,
          "random_1": 1, "random_3": 3, "eligible_pool": None}


class _IndependentSlots:
    """Compare frozen plans and controls against one outcome vintage per window."""

    def __init__(self, terms):
        self.terms = terms
        self.books = {name: _Stats() for name in _SLOTS}
        self.cash = []
        self.index = []

    def settle(self, market, day, period, selections, plans):
        terms = self.terms
        fills = {p["ticker"]: _fill(market, p, day, period, terms) for p in plans}
        for key, fill in fills.items():
            _check_fill(fill, day, period=period, ticker=key, terms=terms, allow_notice=False)
        for name, selected in selections.items():
            slots = _SLOTS[name] or max(1, len(selected))
            self.books[name].add([fills[r["ticker"]] for r in selected], slots)
        self.cash.append(0.)
        if market.benchmark:
            self.index.append(terms.benchmark_return(market, period))

    def series(self, benchmark):
        """Expose the same independent-slot fractional returns used in the comparisons."""
        names = ("top_3", "eligible_pool", "trend_3", "random_3")
        return {**{name: self.books[name].windows for name in names},
                "benchmark": self.index if benchmark else None}

    def report(self, benchmark):
        comparisons = {}
        eligible = self.books["eligible_pool"].states.total()
        for k in (1, 3):
            top = self.books[f"top_{k}"]
            picks = top.windows
            controls = {name: self.books[name].windows
                        for name in ("eligible_pool", f"trend_{k}", f"random_{k}")}
            controls["cash"] = self.cash
            if benchmark:
                controls["benchmark"] = self.index
            comparisons[f"top_{k}"] = {
                name: {**_matched(picks, other), "paired": paired_uncertainty(picks, other)}
                for name, other in controls.items()
            }
            for name in controls:
                if name in self.books:
                    lift = _matched(top.hit_rates, self.books[name].hit_rates)
                    comparisons[f"top_{k}"][name].update(
                        hit_rate_lift_pp=lift["mean_excess_pp"],
                        matched_hit_rate_dates=lift["matched_windows"])
        return {
            **self.terms.report(),
            **{name: {**book.report(), "unselected": eligible - book.states.total()}
               for name, book in self.books.items()},
            "cash": _path(self.cash), "benchmark": _path(self.index) if benchmark else None,
            "comparisons": comparisons,
        }


class _Scenario(_IndependentSlots):
    def __init__(self, terms, capital):
        super().__init__(terms)
        self.portfolio = _Portfolio(capital)

    def step(self, market, index, period, selections, signals, vintage):
        day = market.sessions[index]
        budget = self.portfolio.initial / 10
        plans = [_size(market, row, day, self.terms, budget) for row in selections["eligible_pool"]]
        self.portfolio.step(market, index, period, selections["top_3"], self.terms, signals, vintage)
        self.settle(market, day, period, selections, plans)
        return plans

    def report(self, benchmark):
        return {**super().report(benchmark), "shared_cash": self.portfolio.report()}


@research_arithmetic()
def compare_strategies(market: Market, cost_bps: float | None = None,
                       capital: float = 100000.0, *, include_series: bool = False) -> dict:
    """Compare the same frozen full cross sections under two independent cost scenarios."""
    if type(include_series) is not bool:
        raise ValueError("include_series must be a boolean")
    terms = _terms(market, cost_bps, capital)
    if isinstance(market, EvidenceMarket):
        # Reconstruct once for both cost cases. The caller may have edited
        # a cached historical projection since the last screen.
        market = market.reproject()
        terms.check(market, cost_bps, capital)
    normal, doubled = _Scenario(terms, capital), _Scenario(replace(terms, multiple=2), capital)
    lookback = getattr(market, "lookback", LOOKBACK)
    days = _mature_sessions(market)
    signals = range(lookback - 1, len(days) - HORIZON, HORIZON)
    if len(signals) > 10_000:
        raise ValueError("Choose at most 10000 five-session windows")
    eligible = excluded = 0
    gaps = []
    for i in signals:
        rows = market.candidates(i)
        watch = [r for r in rows if r["status"] == "WATCH"]
        if gap := decision_gap(market, i, rows, min(3, len(watch))):
            gaps.append(gap)
        eligible += len(watch)
        excluded += len(rows) - len(watch)
        selections = _control_sets(watch, days[i])
        period = days[i + 1:i + HORIZON + 1]
        history = market.signal_series(i) if hasattr(market, "signal_series") else market.series
        limits = _ScreenLimits(market, i, selections["top_3"], history)
        vintage = market.at(i + HORIZON) if hasattr(market, "at") else None
        for scenario in (normal, doubled):
            scenario.step(market, i, period, selections, limits, vintage)
        limits.check(market, i, selections["top_3"])
    warnings = [
        "Equal-slot comparisons measure independent hypothetical fills. Only shared_cash tracks funding.",
        "Exposure and drawdown use entry and window-end observations. Larger losses can occur in between.",
        "Wilson intervals assume independent outcomes. Paired block intervals require 80 complete dates.",
        "Costs are assumptions. No actual bills, intraday queue, partial fills or personal taxes.",
    ]
    if not hasattr(market, "actions_between"):
        warnings.append("CSV assumes raw quotes, no actions and one issuer per ticker. Sector data missing.")
    if normal.terms.bps is None:
        warnings.append("No cost schedule. Supply an explicit round-trip fee assumption to evaluate fills.")
    if any(None in scenario.books["eligible_pool"].windows or None in scenario.index
           or scenario.portfolio.block == "unknown_exposure" for scenario in (normal, doubled)):
        warnings.append("Missing outcomes can bias completed-fill and matched-date metrics. "
                        "Affected path totals and drawdowns are withheld.")
    if not signals:
        warnings.append(f"Need {lookback + HORIZON} sessions for a complete window.")
    if gaps:
        warnings.append("Some signals had incomplete data. Comparisons can include cash on those dates.")
    context = market.context()
    terms.check(market, cost_bps, capital)
    result = {
        "policy": POLICY, "context": context, "kind": "historical_simulation",
        "verified_accuracy": False, "hypothesis_pct": 80, "horizon_sessions": HORIZON,
        "windows": len(signals), "eligible": eligible, "excluded": excluded,
        "decision_coverage": decision_coverage(len(signals), gaps),
        "first_signal": days[signals[0]].isoformat() if signals else None,
        "last_window_end": days[signals[-1] + HORIZON].isoformat() if signals else None,
        "unused_sessions_after_warmup": max(0, len(days) - lookback - len(signals) * HORIZON),
        "normal": normal.report(market.benchmark), "doubled": doubled.report(market.benchmark),
        "common_horizon": _common_horizon(normal.portfolio, doubled.portfolio),
        "warnings": warnings,
    }
    if include_series:
        result["series"] = {
            "start": result["first_signal"],
            "dates": [days[i + HORIZON].isoformat() for i in signals],
            "normal": normal.series(market.benchmark), "doubled": doubled.series(market.benchmark),
        }
    return result
