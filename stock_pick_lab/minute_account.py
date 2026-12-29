"""Research-only replay of one intraday account, in integer local-currency ticks."""

import json
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from math import isfinite

from .evidence import _lot, _require
from .intraday import _SCALE, _within_stop_limit
from .minute_panel import _closing_delay, _opening_delay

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


@dataclass(frozen=True, slots=True)
class _Order:
    candidate: object
    quantity: int
    minute: int
    sizing_price: int
    cost_test: dict | None
    opening_delay: int
    intervening: tuple
    terms: tuple

    @staticmethod
    def sizing_terms(account, row):
        return (account.start, account.delay, row.ticker, row.signal, row.pattern, row.close, row.stop, row.target)

    def check(self, account, execution):
        """Reconcile only observations that could have authorized this order."""
        row = self.candidate
        i = row.signal + _SIZING_WAIT
        _require(self.terms == self.sizing_terms(account, row) and self.minute == execution == i + account.delay,
                 "Changed intraday sizing terms")
        bars = account.session.rows.get(row.ticker)
        _require(bars is not None and execution < len(bars), "Missing intraday sizing evidence")
        for j, expected in enumerate(self.intervening, row.signal):
            _require(_completed(bars[j]) == expected, "Changed intervening intraday minute")
        # The opening print was known at sizing. Its eventual range and
        # cumulative volume were not, even when execution was delayed.
        minute = bars[i]
        _require(minute is not None, "Missing intraday sizing observation")
        _opening_delay(minute.bar.volume, minute.open_us)
        _require(_traded(minute.bar) and type(minute.bar.open) is int and minute.bar.open == self.sizing_price
                 and minute.open_us == self.opening_delay, "Changed intraday sizing observation")


@dataclass(frozen=True, slots=True)
class _Refusal:
    trigger: str
    minute: int
    known: datetime


@dataclass
class _Holding:
    candidate: object
    quantity: int
    price: int
    cost: int
    available: datetime
    entered: int
    next_minute: int
    protection: _Refusal | None = None
    liquidation: _Refusal | None = None
    receipts: list[tuple[int, str]] = field(default_factory=list)

    def check(self, events, cash):
        # A missing or backdated receipt must not let a rebound authorize a
        # different exit. Check once at settlement, or when reporting a gap.
        start = self.receipts[0][0]
        _require(all(isinstance(event, dict) for event in events[start:]), "Unreadable intraday event")
        seen = [(i, json.dumps(events[i], allow_nan=False)) for i in range(start, len(events))
                if events[i].get("kind") in ("buy", "sell")]
        _require(seen == self.receipts, "Changed intraday purchase or rejected exit")
        buy = events[start]
        _require(buy["minute"] == self.entered and buy["cash"] == cash
                 and buy["ticker"] == self.candidate.ticker and buy["signal"] == self.candidate.signal
                 and buy["pattern"] == self.candidate.pattern and buy["quantity"] == self.quantity
                 and buy["price"] == self.price and self.cost == self.quantity * self.price + buy["fee"],
                 "Changed intraday purchase or rejected exit")
        first = {}
        for index, _ in seen[1:]:
            event = events[index]
            for trigger in (event["trigger"], event.get("blocked_protection")):
                if trigger:
                    name = "liquidation" if trigger == "liquidation" else "protection"
                    first.setdefault(name, (trigger, event["minute"], event["available_at"]))
        for name, refusal in (("liquidation", self.liquidation), ("protection", self.protection)):
            expected = (refusal.trigger, refusal.minute, refusal.known.isoformat()) if refusal else None
            _require(first.get(name) == expected, "Disputed first intraday refusal")


class _LotEvidence:
    """Keep the observations for one active purchase independent of its mutable event list."""

    def __init__(self, account, purchase, order):
        self.opening = self._terms(account)
        self.order = order
        self.purchase = purchase.bar, purchase.open_us, purchase.close_us
        self.known = account.held.available
        self.minutes = []
        self.steps = []
        self.pending = None
        self.commit(account)

    @staticmethod
    def _terms(account):
        held = account.held
        row = held.candidate
        return (row.ticker, row.signal, row.pattern, row.close, row.stop, row.target,
                held.entered, held.price, held.quantity, held.cost, account.cash,
                account.panel.cost_bps, account.panel.fixed_fee, account.stress,
                account.start, account.liquidate, account.retry_after_receipt)

    def commit(self, account):
        # The tuple and serialized event are immutable. A later edit or
        # deletion in both the position and its event list cannot erase it.
        step = len(account.events) - 1, json.dumps(account.events[-1], allow_nan=False)
        self.steps.append(step)
        account.held.receipts.append(step)

    def observe(self, account, i, used):
        held = account.held
        _require(self.pending is None and self.opening == self._terms(account) and held.available == self.known
                 and i == held.entered + len(self.minutes), "Changed intraday lot or receipt sequence")
        rows = account.session.rows.get(held.candidate.ticker)
        _require(rows is not None and i < len(rows), "Missing intraday holding minute")
        minute = rows[i]
        bar = _checked_bar(minute.bar)
        received = account.receipt(i, minute)
        snapshot = bar, minute.open_us, minute.close_us
        _require(self.minutes or self.purchase == snapshot, "Changed intraday entry observation")
        _require(received == account.start + timedelta(minutes=i + 1, microseconds=minute.close_us)
                 and (self.minutes or self.known == received), "Disputed intraday receipt clock")
        # A late report can arrive after a newer bar. The evidence time
        # accumulated by the account must still advance monotonically.
        self.known = max(self.known, received)
        self.minutes.append(snapshot)
        self.current = i, used, bar, received
        return bar, received

    def submit(self, account, attempt, concurrent=None):
        # Bind the selected instruction to this observation before executing
        # it. Every request needs a response before the next minute can start.
        _require(self.pending is None, "Unresolved intraday exit step")
        self.pending = (*self.current, *attempt, concurrent)
        return account._sale_attempt(*self.current, *attempt, concurrent=concurrent)

    def check(self, account):
        held = account.held
        _require(self.pending is None and held is not None and self.opening == self._terms(account)
                 and held.available == self.known and held.receipts == self.steps
                 and held.next_minute == held.entered + len(self.minutes),
                 "Changed intraday purchase or rejected exit")
        rows = account.session.rows.get(held.candidate.ticker)
        _require(rows is not None and len(rows) >= held.next_minute, "Missing intraday purchase evidence")
        self.order.check(account, held.entered)
        for i, expected in enumerate(self.minutes, held.entered):
            minute = rows[i]
            _require(expected == _completed(minute),
                     "Changed intraday minute during an open position")
        held.check(account.events, account.cash)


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
    _require(type(cash) is int and cash >= 0 and (cap is None or (type(cap) is int and cap >= 0))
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
    _require(bar.low <= bar.open <= bar.high and bar.low <= bar.close <= bar.high,
             "Invalid minute price range")
    return bar


def _completed(minute):
    """Validate types before comparing equal-valued ticks and receipt delays."""
    _require(minute is not None, "Missing completed intraday minute")
    bar = _checked_bar(minute.bar)
    _opening_delay(bar.volume, minute.open_us)
    return bar, minute.open_us, _closing_delay(minute.close_us)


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
        self.pending = self.order = self.held = self.evidence = None
        _require(type(session.start) is datetime and session.start.utcoffset() is not None,
                 "Missing intraday opening clock")
        self.start = session.start.astimezone(UTC)
        _require(not self.start.second and not self.start.microsecond, "Expected a whole-minute opening")
        self.free = self.start
        self.available = None

    def at(self, i):
        return self.start + timedelta(minutes=i)

    def receipt(self, i, minute):
        _opening_delay(minute.bar.volume, minute.open_us)
        return self.at(i + 1) + timedelta(microseconds=_closing_delay(minute.close_us))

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
        intervening = []
        for j in range(row.signal, i):
            if self.receipt(j, bars[j]) > boundary:
                reason = "intervening_late"
                break
            bar = _checked_bar(bars[j].bar)
            intervening.append((bar, bars[j].open_us, bars[j].close_us))
            if bar.volume and (bar.low <= row.stop or bar.high >= row.target):
                reason = "intervening_touch"
                break
        minute = bars[i]
        price = cost_test = None
        quantity = 0
        if not reason:
            _opening_delay(minute.bar.volume, minute.open_us)
            if minute.open_us is None or not _traded(minute.bar):
                reason = "sizing_unobserved"
            elif self.at(i) + timedelta(microseconds=minute.open_us) > boundary:
                reason = "sizing_late"
            else:
                price = minute.bar.open
                opening_delay = minute.open_us
                terms = _Order.sizing_terms(self, row)
                quantity, reason = _size(self.panel, self.cash, row, price, self.stress, ceiling)
        execution = i + self.delay
        if not reason and self.veto is not None:
            cost_test = deepcopy(self.veto(row.ticker, execution, price, quantity))
            _require(isinstance(cost_test, dict) and "reason" in cost_test
                     and (cost_test["reason"] is None or (type(cost_test["reason"]) is str and cost_test["reason"])),
                     "Expected a cost review with an explicit reason or null")
            json.dumps(cost_test, allow_nan=False)
            reason = cost_test["reason"]
        if reason:
            self.events.append(_event(row, i, "veto", "withheld", reason, price=price, quantity=quantity,
                                      cost_test=cost_test))
        else:
            self.order = _Order(row, quantity, execution, price, cost_test, opening_delay, tuple(intervening), terms)
            # Even a later rejection consumes this instruction interval.
            self.free = self.at(i + 5)

    def buy(self, i):
        _require(self.evidence is None, "Unsettled prior intraday purchase")
        order = self.order
        order.check(self, i)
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
            self.held = _Holding(row, qty, price, debit, available, i, i)
        self.events.append(_event(row, i, "buy", "rejected" if reason else "filled", reason,
                                  quantity=qty, price=price, fee=charge, capacity=capacity, cash=self.cash,
                                  sizing_price=order.sizing_price, cost_test=order.cost_test,
                                  available_at=available.isoformat()))
        if not reason:
            self.evidence = _LotEvidence(self, minute, order)
        return qty if reason is None else 0

    def sell(self, i, used):
        held = self.held
        _require(self.evidence is not None and i == held.next_minute and i >= held.entered
                 and used == (held.quantity if i == held.entered else 0),
                 "Missing or out-of-order intraday holding observation")
        held.next_minute += 1
        row = held.candidate
        bar, received = self.evidence.observe(self, i, used)
        held.available = max(held.available, received)
        self.record_time(held.available)
        due = i >= self.liquidate and (i - self.liquidate) % 5 == 0
        protection = None
        if bar.volume and bar.low <= row.stop:
            protection = "stop", row.stop, "low"
        elif bar.volume and bar.high >= row.target:
            protection = "target", bar.high, "high"
        if held.protection:
            attempt = held.protection.trigger, bar.open, "open"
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
        concurrent = protection if attempt[0] == "liquidation" else None
        reason = self.evidence.submit(self, attempt, concurrent)
        if concurrent and reason == "liquidation_retry_not_yet_known":
            # No eligible opening order. An independent standing stop or
            # target can still trade within the minute at its own price.
            self.evidence.submit(self, protection)

    def _sale_attempt(self, i, used, bar, received, trigger, price, source, *, concurrent=None):
        _require(self.evidence is not None
                 and self.evidence.pending == (i, used, bar, received, trigger, price, source, concurrent),
                 "Intraday exit differs from its observed step")
        self.evidence.pending = None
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
        first = held.liquidation if trigger == "liquidation" else held.protection
        attempted = first.minute if first and (self.retry_after_receipt or trigger != "liquidation") else i
        after = first.known if first and self.retry_after_receipt else None
        if not bar.volume:
            price, reason = None, "execution_unobserved"
        elif capacity < qty:
            reason = "participation"
        elif after is not None and self.at(i) <= after:
            reason = trigger + "_retry_not_yet_known"
        if reason:
            # A refusal needs the purchase and all preceding marks to identify
            # the first trigger. Later failed retries only delay final settlement.
            if trigger == "liquidation":
                if not first:
                    held.liquidation = _Refusal(trigger, i, held.available)
                if concurrent and reason == "participation":
                    # A single exhausted volume allowance blocked both exits.
                    detail["blocked_protection"] = concurrent[0]
                    held.protection = _Refusal(concurrent[0], i, held.available)
            elif not first:
                held.protection = _Refusal(trigger, i, held.available)
        else:
            self.evidence.check(self)
            charge = fee(self.panel, price, qty, stress=self.stress, sale=True)
            proceeds = price * qty - charge
            self.cash += proceeds
            self.sales.append(Sale(row.ticker, row.pattern, proceeds - held.cost, (price - held.price) * qty,
                                   held.cost, held.available))
            self.free = max(self.free, held.available)
            self.held = self.evidence = None
        if self.retry_after_receipt:
            detail.update(retry_after=after.isoformat() if after is not None else None,
                          retry_open=bar.open if after is not None and bar.volume else None,
                          opening_at=self.at(i).isoformat(), received_at=received.isoformat())
        self.events.append(_event(row, i, "sell", "rejected" if reason else "filled", reason,
                                  quantity=qty, price=price, fee=charge, capacity=capacity, cash=self.cash,
                                  trigger=trigger, trigger_minute=attempted, available_at=held.available.isoformat(),
                                  **detail))
        if reason:
            self.evidence.commit(self)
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
        _require((self.held is None) == (self.evidence is None)
                 and self.buys == len(self.sales) + int(self.held is not None), "Unreconciled intraday positions")
        if self.held:
            _require(self.held.next_minute == self.length, "Incomplete final intraday observation")
            self.evidence.check(self)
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
    _require(means is None or (isinstance(means, dict) and all(
        type(x) in (int, Fraction) or (type(x) is float and isfinite(x)) for x in means.values())),
        "Supply finite training means or omit the filter")
    return _Account(panel, session, cash, ranking, stress, delay, reserve, means, veto, retry_after_receipt).run()
