"""Research-only replay of one intraday account, in integer local-currency ticks."""

import json
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from math import isfinite

from .evidence import _lot, _require
from .intraday import _SCALE, _within_stop_limit

_DECISION = timedelta(seconds=10)
_SIZING_WAIT = 5


@dataclass(frozen=True, slots=True)
class Sale:
    ticker: str
    pattern: str
    net: int
    gross: int
    cost: int
    available: datetime


@dataclass(frozen=True, slots=True)
class Day:
    cash: int
    unresolved: list[str]
    events: list[dict]
    sales: list[Sale]
    available: datetime | None = None


@dataclass
class _Order:
    candidate: object
    quantity: int
    minute: int
    sizing_price: int
    cost_test: dict | None


@dataclass
class _Holding:
    candidate: object
    quantity: int
    price: int
    cost: int
    available: datetime
    retry: str | None = None
    triggered: int | None = None
    protection_receipt: datetime | None = None
    liquidation_receipt: datetime | None = None
    liquidation_minute: int | None = None

    def retry_clock(self, trigger):
        if trigger == "liquidation":
            return self.liquidation_receipt
        if self.retry is None:
            return None  # Standing protection still applies, even after a failed liquidation.
        if self.liquidation_receipt is not None and self.protection_receipt is not None:
            return max(self.protection_receipt, self.liquidation_receipt)
        return self.protection_receipt


def fee(panel, price, quantity, *, stress=1, sale=False):
    """Round each proportional side up to a tick, then stress the complete invoice."""
    _require(type(panel.cost_bps) is int and 0 <= panel.cost_bps <= 1000
             and type(panel.fixed_fee) is int and 0 <= panel.fixed_fee <= 10**12 * _SCALE,
             "Expected integer basis points and a fixed fee in nonnegative integer ticks")
    _require(type(stress) is int and stress in (1, 2) and type(sale) is bool
             and type(price) is int and price > 0 and type(quantity) is int and quantity > 0,
             "Expected positive integer ticks and shares and a supported cost case")
    return ((price * quantity * panel.cost_bps + 19999) // 20000 + (panel.fixed_fee if sale else 0)) * stress


def _size(panel, cash, row, price, stress, cap=None):
    """Require a funded whole lot, bounded loss and at least equal reward after charges."""
    _require(type(cash) is int and cash >= 0 and (cap is None or type(cap) is int and cap >= 0)
             and all(type(n) is int and n > 0 for n in (price, row.close, row.stop, row.target)),
             "Expected integer cash, protection and price ticks and a whole-share limit")
    if not _within_stop_limit(row.close, row.close - row.stop):
        return 0, "stop_risk"
    if not row.stop < price < row.target:
        return 0, "outside_levels"
    lot = _lot(panel.lots[row.ticker])
    upper = min(cash // (10 * price), cash // (200 * (price - row.stop)))
    high = (min(cap, upper) if cap is not None else upper) // lot
    low = 0
    while low < high:
        mid = (low + high + 1) // 2
        qty = mid * lot
        debit = price * qty + fee(panel, price, qty, stress=stress)
        loss = debit - row.stop * qty + fee(panel, row.stop, qty, stress=stress, sale=True)
        if 10 * debit <= cash and 200 * loss <= cash:
            low = mid
        else:
            high = mid - 1
    if not low:
        return 0, "size_below_lot"
    qty = low * lot
    debit = price * qty + fee(panel, price, qty, stress=stress)
    loss = debit - row.stop * qty + fee(panel, row.stop, qty, stress=stress, sale=True)
    gain = row.target * qty - fee(panel, row.target, qty, stress=stress, sale=True) - debit
    return (qty, None) if gain >= loss else (0, "payoff")


def _traded(bar):
    _require(type(bar.volume) is int and 0 <= bar.volume < 10**18, "Expected whole-share volume")
    return bool(bar.volume)


def _checked_bar(bar):
    """Check only a completed minute, never the future range of a sizing print."""
    _traded(bar)
    _require(all(type(n) is int and n > 0 for n in (bar.open, bar.low, bar.high, bar.close)),
             "Expected positive integer quote ticks")
    return bar


def _event(row, minute, kind, status, reason, **detail):
    return {"ticker": row.ticker, "pattern": row.pattern, "minute": minute, "signal": row.signal,
            "kind": kind, "status": status, "reason": reason, **detail}


def _display(mean):
    # Keep the exact training ratio for the comparison, even for near ties.
    try:
        return None if mean is None else float(mean)
    except OverflowError:
        raise ValueError("Training mean outside the reporting range") from None


class _Account:
    def __init__(self, panel, session, cash, ranking, stress, delay, reserve, means, veto, retry_after_receipt):
        self.panel, self.session, self.cash = panel, session, cash
        self.ranking, self.stress, self.delay, self.means, self.veto = ranking, stress, delay, means, veto
        self.retry_after_receipt = retry_after_receipt
        self.length = len(next(iter(session.rows.values())))
        self.liquidate = self.length - reserve
        self.buys = 0
        self.events, self.sales = [], []
        self.pending = self.order = self.held = None
        self.free = session.start
        self.available = None

    def at(self, i):
        return self.session.start + timedelta(minutes=i)

    def receipt(self, i, minute):
        return self.at(i + 1) + timedelta(microseconds=minute.close_us)

    def record_time(self, available):
        self.available = max(self.available, available) if self.available else available

    def select(self, i, candidates):
        """Do not consult any part of the execution minute to rank or size the pool."""
        _require(len({r.ticker for r in candidates}) == len(candidates)
                 and all(r.signal == i and r.ticker in self.session.rows for r in candidates),
                 "Duplicate or misplaced minute candidate")
        busy = self.order or self.held or self.free > self.at(i) + _DECISION
        block = ("liquidation_window" if i + _SIZING_WAIT + self.delay >= self.liquidate else
                 "slot_busy" if busy else "daily_limit" if self.buys >= 3 else None)
        ranked, excluded = [], []
        for row in candidates:
            mean = self.means.get((row.ticker, row.pattern)) if self.means is not None else None
            reason = block
            if self.means is not None and not (mean is not None and mean > 0):
                reason = reason or "no_positive_history"
            detail = {"score": str(row.score), "turnover": row.turnover, "close": row.close,
                      "stop": row.stop, "target": row.target, "mean": _display(mean)}
            if reason:
                excluded.append(_event(row, i, "candidate", "excluded", reason, rank=None, quantity=0, **detail))
            else:
                value = row.score if self.ranking == "technical" else row.turnover
                ranked.append(((-(mean or 0), -value, row.ticker), row, detail))
        for rank, (_, row, detail) in enumerate(sorted(ranked, key=lambda x: x[0]), 1):
            quantity = 0
            if rank > 3 or self.pending:
                status, reason = "not_selected", "outside_shortlist" if rank > 3 else "slot_reserved"
            else:
                quantity, reason = _size(self.panel, self.cash, row, row.close, self.stress)
                status = "size_rejected"
                if quantity:
                    status = "reserved"
                    self.pending = row, quantity
            self.events.append(_event(row, i, "candidate", status, reason, rank=rank, quantity=quantity, **detail))
        self.events.extend(sorted(excluded, key=lambda e: e["ticker"]))

    def size_order(self, i):
        row, ceiling = self.pending
        self.pending = None
        bars = self.session.rows[row.ticker]
        boundary = self.at(i) + _DECISION
        reason = None
        for j in range(row.signal, i):
            if self.receipt(j, bars[j]) > boundary:
                reason = "intervening_late"
                break
            bar = _checked_bar(bars[j].bar)
            if bar.volume and (bar.low <= row.stop or bar.high >= row.target):
                reason = "intervening_touch"
                break
        minute = bars[i]
        price = cost_test = None
        quantity = 0
        if not reason:
            if minute.open_us is None or not _traded(minute.bar):
                reason = "sizing_unobserved"
            elif self.at(i) + timedelta(microseconds=minute.open_us) > boundary:
                reason = "sizing_late"
            else:
                price = minute.bar.open
                quantity, reason = _size(self.panel, self.cash, row, price, self.stress, ceiling)
        execution = i + self.delay
        if not reason and self.veto is not None:
            cost_test = deepcopy(self.veto(row.ticker, execution, price, quantity))
            _require(isinstance(cost_test, dict) and "reason" in cost_test
                     and (cost_test["reason"] is None or type(cost_test["reason"]) is str and cost_test["reason"]),
                     "Expected a cost review with an explicit reason or null")
            json.dumps(cost_test, allow_nan=False)
            reason = cost_test["reason"]
        if reason:
            self.events.append(_event(row, i, "veto", "withheld", reason, price=price, quantity=quantity,
                                      cost_test=cost_test))
        else:
            self.order = _Order(row, quantity, execution, price, cost_test)
            # Even a later rejection consumes this instruction interval.
            self.free = self.at(i + 5)

    def buy(self, i):
        order = self.order
        self.order = None
        row, qty = order.candidate, order.quantity
        minute = self.session.rows[row.ticker][i]
        available = self.receipt(i, minute)
        self.record_time(available)
        self.free = max(self.free, available)
        bar = _checked_bar(minute.bar)
        capacity = bar.volume // 1000
        price = bar.open if bar.volume else None
        reason, charge = None, 0
        if price is None:
            reason = "execution_unobserved"
        elif _size(self.panel, self.cash, row, price, self.stress, qty)[0] != qty:
            reason = "entry_limits"
        elif capacity < qty:
            reason = "participation"
        else:
            charge = fee(self.panel, price, qty, stress=self.stress)
            debit = price * qty + charge
            self.cash -= debit
            self.buys += 1
            self.held = _Holding(row, qty, price, debit, available)
        self.events.append(_event(row, i, "buy", "rejected" if reason else "filled", reason,
                                  quantity=qty, price=price, fee=charge, capacity=capacity, cash=self.cash,
                                  sizing_price=order.sizing_price, cost_test=order.cost_test,
                                  available_at=available.isoformat()))
        return qty if reason is None else 0

    def sell(self, i, used):
        held = self.held
        row = held.candidate
        minute = self.session.rows[row.ticker][i]
        received = self.receipt(i, minute)
        held.available = max(held.available, received)
        self.record_time(held.available)
        bar = _checked_bar(minute.bar)
        due = i >= self.liquidate and (i - self.liquidate) % 5 == 0
        protection = None
        if bar.volume and bar.low <= row.stop:
            protection = "stop", row.stop, "low"
        elif bar.volume and bar.high >= row.target:
            protection = "target", bar.high, "high"
        if held.retry:
            attempt = held.retry, bar.open, "open"
        elif bar.volume and bar.open <= row.stop:
            attempt = "stop", bar.open, "open"
        elif bar.volume and bar.open >= row.target:
            attempt = "target", bar.open, "open"
        elif due:
            attempt = "liquidation", bar.open, "open"
        elif protection:
            attempt = protection
        else:
            return
        reason = self._sale_attempt(i, used, bar, received, *attempt)
        if attempt[0] == "liquidation" and protection:
            if reason == "liquidation_retry_not_yet_known":
                # No eligible opening order. An independent standing stop or
                # target can still trade within the minute at its own price.
                self._sale_attempt(i, used, bar, received, *protection)
            elif reason:
                # The full minute lacks capacity even for standing protection.
                held.retry, held.triggered = protection[0], i
                if self.retry_after_receipt:
                    held.protection_receipt = received

    def _sale_attempt(self, i, used, bar, received, trigger, price, source):
        held = self.held
        row, qty = held.candidate, held.quantity
        capacity = bar.volume // 1000 - used
        reason, charge = None, 0
        detail = {}
        if trigger == "target":
            # The original print can establish a touch or a worse retry.
            # Only the planned price or less can enter the invoice and cash.
            detail = {"target": row.target, "observed_price": price if bar.volume else None,
                      "price_source": source if bar.volume else None}
            price = min(price, row.target)
        attempted = held.triggered if held.retry else i
        after = held.retry_clock(trigger)
        if trigger == "liquidation" and held.liquidation_minute is not None:
            attempted = held.liquidation_minute
        if not bar.volume:
            price, reason = None, "execution_unobserved"
        elif capacity < qty:
            reason = "participation"
        elif after is not None and self.at(i) <= after:
            reason = trigger + "_retry_not_yet_known"
        if reason:
            # Freeze each trigger's first refusal. The cumulative availability of
            # the eventual outcome is a separate clock and can only move later.
            if trigger != "liquidation":
                held.retry, held.triggered = trigger, attempted
                if self.retry_after_receipt and held.protection_receipt is None:
                    held.protection_receipt = received
            elif self.retry_after_receipt and held.liquidation_receipt is None:
                held.liquidation_receipt, held.liquidation_minute = received, i
        else:
            charge = fee(self.panel, price, qty, stress=self.stress, sale=True)
            proceeds = price * qty - charge
            self.cash += proceeds
            self.sales.append(Sale(row.ticker, row.pattern, proceeds - held.cost, (price - held.price) * qty,
                                   held.cost, held.available))
            self.free = max(self.free, held.available)
            self.held = None
        if self.retry_after_receipt:
            detail.update(retry_after=after.isoformat() if after is not None else None,
                          retry_open=bar.open if after is not None and bar.volume else None,
                          opening_at=self.at(i).isoformat(), received_at=received.isoformat())
        self.events.append(_event(row, i, "sell", "rejected" if reason else "filled", reason,
                                  quantity=qty, price=price, fee=charge, capacity=capacity, cash=self.cash,
                                  trigger=trigger, trigger_minute=attempted, available_at=held.available.isoformat(),
                                  **detail))
        return reason

    def run(self):
        for i in range(105, self.length):
            if self.pending and self.pending[0].signal + _SIZING_WAIT == i:
                self.size_order(i)
            if i in self.session.signals:
                self.select(i, self.session.signals[i])
            used = self.buy(i) if self.order and self.order.minute == i else 0
            if self.held:
                self.sell(i, used)
        unresolved = [self.held.candidate.ticker] if self.held else []
        return Day(self.cash, unresolved, self.events, self.sales, self.available)


def simulate_day(panel, session, cash: int, *, ranking, stress, delay, reserve, means=None, veto=None,
                 retry_after_receipt: bool = False) -> Day:
    """Replay one validated minute panel session with no cross-day inference."""
    _require(type(cash) is int and cash >= 0 and ranking in ("technical", "turnover")
             and type(stress) is int and stress in (1, 2) and type(delay) is int and delay in (0, 1)
             and type(reserve) is int and reserve in (10, 30) and (veto is None or callable(veto))
             and type(retry_after_receipt) is bool,
             "Invalid minute account settings")
    _require(means is None or isinstance(means, dict) and all(
        type(x) in (int, Fraction) or type(x) is float and isfinite(x) for x in means.values()),
        "Supply finite training means or omit the filter")
    return _Account(panel, session, cash, ranking, stress, delay, reserve, means, veto, retry_after_receipt).run()
