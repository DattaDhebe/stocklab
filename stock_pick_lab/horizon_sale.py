"""Independent long-sale replay and common 15- or 90-session execution rules."""

from copy import deepcopy
from datetime import date
from decimal import Decimal
from fractions import Fraction
from math import isfinite

from .arithmetic import research_arithmetic
from .data import _valid_ohlc, _valid_price, _valid_volume
from .economics import (
    _GAP,
    _bar_at,
    _charged_lots,
    _decimal,
    _limited,
    _lot,
    _mature_sessions,
    _outcome_view,
    _sensitivity_bill,
    _Terms,
)
from .evidence import EvidenceMarket, _receipt_problem, _require
from .sale_labels import sale_labels


def _money(value):
    """Convert exact trigger-based amounts only when billing in local currency."""
    return Decimal(value.numerator) / value.denominator


def _signed(value):
    number = float(value)
    _require(isfinite(number) and (number != 0 or value == 0), "Sale outcome outside the supported range")
    return number


def _check_stop_mode(adverse, intraday_stop):
    _require(type(adverse) is bool and type(intraday_stop) is bool and not (adverse and intraday_stop),
             "Expected mutually exclusive boolean stop stress flags")


def _validate(view, row, signal, period, terms, capital, levels):
    _require(isinstance(view, EvidenceMarket) and type(signal) is date and signal in view.sessions,
             "Expected an original signal session in dated evidence")
    start = view.sessions.index(signal) + 1
    _require(type(period) is tuple and len(period) in (15, 90) and all(type(d) is date for d in period)
             and period == _mature_sessions(view)[start:start + len(period)],
             "Require the next 15 or 90 sessions through their closing decision")
    _validate_offer(row, terms, levels)
    terms.check(view, None, capital)


def _validate_offer(row, terms, levels):
    _require(isinstance(terms, _Terms) and type(terms.multiple) is int and terms.multiple in (1, 2),
             "Supply the original normal or doubled terms")
    _require(isinstance(row, dict) and row.get("status") == "WATCH"
             and all(type(row.get(k)) is str and row[k] for k in ("ticker", "issuer"))
             and _valid_volume(row.get("volume")) and row["volume"] > 0
             and _valid_price(row.get("close")),
             "Expected the original WATCH price, volume and identity")
    _require(type(levels) is tuple and len(levels) == 2 and all(type(v) is Fraction for v in levels)
             and 0 < levels[0] < Fraction(str(row["close"])) < levels[1]
             and levels[1] == 3 * Fraction(str(row["close"])) - 2 * levels[0],
             "Expected exact initial stop and two-risk target")


class _Position:
    """Entry quantity is immutable after purchase. Held shares can change at ex-dates."""

    def __init__(self, view, row, signal, period, terms, capital, levels, *, fixed_quantity=None,
                 retry_after_receipt=False, opening_cap=False):
        _require(type(retry_after_receipt) is bool, "Expected an explicit target retry timing flag")
        _require(type(opening_cap) is bool, "Expected an explicit opening price flag")
        self.opening_cap = opening_cap
        self.entry_open = self.executed_price = self.exit_reason = None
        self.stop_bar = None
        self.review_day = None
        self.review_blocks = []
        self.execution_trace = []
        self.retry_after_receipt = retry_after_receipt
        self.refusal = None
        self.view, self.terms = view, terms
        self.ticker = row["ticker"]
        self.lot = _lot(row.get("lot_size", terms.lot_size))
        self.cash = _decimal(capital)
        self.price = Fraction(str(row["close"]))
        self.volume = row["volume"]
        self.capacity = self.volume // 100
        self.fixed_quantity = fixed_quantity
        self.stop, self.target = levels
        self.initial_levels = levels
        self.adjustment_trace = []
        self.shares = 0
        self.buy = self.buy_fee = self.paid = Decimal(0)
        self.sale_gross = self.sale_charges = Decimal(0)
        self.known = view.evidence._source.calendar[period[-1]].decision if view is not None else None
        self.result = {
            "day": signal.isoformat(), "entry_day": None, "entry": None, "exit": None,
            "quantity": 0, "exit_quantity": None, "outlay": None, "distributions": None,
            "costs": None, "buy_charges": None, "sell_charges": None, "charge_timing": None,
            "net_pnl": None, "net_return": None, "gross_return": None, "sale_rise": None,
            "win": None, "label_available_at": None, "target_trigger_day": None,
            "retry_days": [], "attempts": [], "adjustments": [],
            "initial_stop": float(self.stop), "initial_target": float(self.target),
        }
        if retry_after_receipt:
            self.result.update(target_refusal_received_at=None, retry_opened_at=None)

    def end(self, reason, status="unresolved"):
        return dict(self.result, status=status, reason=reason)

    def adjust(self, previous, day):
        try:
            actions = self.view.actions_between(self.ticker, previous, day)
        except ValueError:
            return self.end("actions_unknown")
        self.known = max(self.known, self.view.evidence._inventory[day])
        if not actions:
            return None
        if len(actions) != 1 or actions[0]["ex_date"] != day or not actions[0]["known_before_open"]:
            return self.end("action_timing")
        action = actions[0]
        detail = {"date": day.isoformat(), "kind": action["kind"], "shares_before": self.shares}
        if action["kind"] == "split":
            ratio = Fraction(action["numerator"], action["denominator"])
            shares = self.shares * ratio
            if shares.denominator != 1 or shares.numerator % self.lot:
                return self.end("unsupported_split")
            if not self.shares:
                if self.fixed_quantity is not None:
                    reserved = self.fixed_quantity * ratio
                    if reserved.denominator != 1 or reserved.numerator % self.lot:
                        return self.end("unsupported_split")
                    self.fixed_quantity = reserved.numerator
                self.capacity = self.volume * ratio // 100
                self.price /= ratio
            self.shares = shares.numerator
            self.stop /= ratio
            self.target /= ratio
            detail.update(numerator=ratio.numerator, denominator=ratio.denominator)
        elif action["kind"] == "dividend":
            amount = Fraction(str(action["amount"]))
            if not 0 < amount < self.stop:
                return self.end("invalid_dividend")
            if self.shares:
                if not action["settled"] or not day <= action["pay_date"] <= self.view.as_of:
                    return self.end("dividend_unresolved")
                self.known = max(self.known, action.get("settlement_reviewed_at", action["settled_at"]))
            else:
                self.price -= amount
            credit = self.shares * _money(amount) * self.terms.scale
            self.paid += credit
            self.stop -= amount
            self.target -= amount
            detail.update(amount=float(amount), credit=float(credit))
        else:
            return self.end("unsupported_action")
        self.result["adjustments"].append(dict(detail, shares_after=self.shares,
                                               stop=float(self.stop), target=float(self.target)))
        self.adjustment_trace.append(dict(self.result["adjustments"][-1]))
        return None

    def enter(self, bar):
        terms = self.terms
        opening = _decimal(bar.open)
        self.entry_open = Fraction(opening)
        entry = opening * (1 + terms.slip)
        band = self.price * Fraction(_GAP)
        if abs(Fraction(opening) - self.price) > band:
            return self.end("open_gap", "unfilled")
        if abs(Fraction(entry) - self.price) > band:
            return self.end("slipped_gap", "unfilled")
        if opening >= self.target or entry >= self.target:
            return self.end("entry_at_target", "unfilled")
        if opening <= self.stop or self.stop < entry * Decimal(".9"):
            return self.end("entry_risk", "unfilled")
        if self.fixed_quantity is not None:
            qty = self.fixed_quantity
            if qty > self.capacity:
                return self.end("prior_volume", "unfilled")
        elif terms.charges:
            qty, _, _ = _charged_lots(terms, entry, self.cash, self.capacity, self.lot)
        else:
            affordable = int(self.cash / (entry * terms.scale * (1 + terms.buy_cost)))
            qty = min(affordable, self.capacity, 2**31 - 1) // self.lot * self.lot
        self.result.update(prior_volume_cap=self.capacity // self.lot * self.lot, planned_quantity=qty)
        if not qty:
            return self.end("size_below_lot", "unfilled")
        # An opening refusal can precede the session's range and volume.
        if not _valid_ohlc(bar):
            return self.end("invalid_ohlc")
        if not _valid_volume(bar.volume):
            return self.end("invalid_volume")
        if (bar.high == bar.low or not bar.volume
                or _limited(self.view, self.ticker, bar.date, opening, entry)):
            return self.end("entry_locked_or_limited")
        # The optional account keeps the original reservation. The ex-date
        # reference is exact even when a split yields a recurring fraction.
        if self.opening_cap and self.entry_open * (1 + Fraction(terms.slip)) > self.price:
            return self.end("above_signal_close", "unfilled")
        if qty > bar.volume // 100:
            return self.end("entry_capacity", "unfilled")
        buy = entry * qty * terms.scale
        bill = _sensitivity_bill(terms, "buy", buy)
        outlay = Fraction(buy) + Fraction(bill.total)
        if self.fixed_quantity is not None and outlay > self.cash:
            return self.end("reservation_exceeded")
        _require(0 < outlay <= self.cash, "Purchase exceeds independent capital")
        self.shares, self.buy, self.buy_fee = qty, buy, bill.total
        self.result.update(entry_day=bar.date.isoformat(), quantity=qty, entry=float(entry),
                           outlay=float(outlay), buy_charges=bill.report())
        return None

    def settle(self, price, reason, same_session):
        self.executed_price, self.exit_reason = price, reason
        terms = self.terms
        value = price * self.shares * Fraction(terms.scale)
        gross = _money(value)
        bill = (terms.charges.sale_after_buy(self.buy, gross, terms.multiple)
                if same_session and terms.charges else _sensitivity_bill(terms, "sell", gross))
        if bill.total > value:
            return self.end("charges_exceed_proceeds")
        # Compare actual share-adjusted proceeds. Cash income is not a price rise.
        gross_move = (value - Fraction(self.buy)) / Fraction(self.buy)
        outlay = Fraction(self.buy) + Fraction(self.buy_fee)
        net = value - Fraction(bill.total) + Fraction(self.paid) - outlay
        # Use the two billed turnovers, each with its own share count. The
        # dividend balance contains settled credits only and enters once.
        labels = sale_labels(buy_gross=self.buy, sell_gross=gross, buy_cost=self.buy_fee,
                             sell_cost=bill.total, settled_income=self.paid)
        _require(labels["price_rise"] == (gross_move > 0)
                 and labels["economic"]["result"] == ("win" if net > 0 else "loss" if net < 0 else "breakeven"),
                 "Billed sale outcome disagrees with the exact execution")
        result = self.end(reason, "completed")
        result.update(exit=float(price), exit_quantity=self.shares, distributions=float(self.paid),
                      costs=float(self.buy_fee + bill.total), sell_charges=bill.report(),
                      charge_timing="same_session" if same_session else "separate_sessions",
                      net_pnl=_signed(net), net_return=_signed(net / outlay),
                      gross_return=_signed(gross_move), sale_rise=gross_move > 0, win=net > 0,
                      label_available_at=self.known.isoformat(), sale_labels=labels)
        _require(self.known <= self.view.evidence.cutoff, "Unavailable sale outcome")
        self.sale_gross, self.sale_charges = gross, bill.total
        return result

    def stop_fill(self):
        """Exact adjusted protection and the original session quote, before slippage."""
        bar = self.stop_bar
        _require(bar is not None and bar.key == self.ticker and bar.date.isoformat() == self.result["day"]
                 and self.exit_reason == "stop" and _valid_ohlc(bar), "Missing stop execution quote")
        opening, low = Fraction(str(bar.open)), Fraction(str(bar.low))
        _require(type(self.stop) is Fraction and low <= self.stop and opening < self.target,
                 "Stop conflicts with the session quote")
        category = "intraday" if opening > self.stop else "gap" if opening < self.stop else "at_open"
        return category, self.stop, opening, low

    def try_exit(self, bar, first, final, *, adverse=False, intraday_stop=False, notice_exit=False):
        _check_stop_mode(adverse, intraday_stop)
        opening, low, high = (Fraction(str(x)) for x in (bar.open, bar.low, bar.high))
        stamp = bar.date.isoformat()
        if notice_exit:
            raw, reason = min(opening, self.target), "issuer_notice_exit"
        elif self.result["target_trigger_day"] is not None:
            self.result["retry_days"].append(stamp)
            raw, reason = min(opening, self.target), "target_retry"
        elif opening >= self.target:
            raw, reason = self.target, "target"
        elif self.review_day is not None and self.review_day < bar.date and opening > self.stop:
            raw, reason = opening, "review_exit"
        elif low <= self.stop:
            use_low = adverse or (intraday_stop and opening > self.stop)
            raw, reason = low if use_low else min(opening, self.stop), "stop"
        elif high >= self.target:
            raw, reason = self.target, "target"
        elif final:
            raw, reason = Fraction(str(bar.close)), "time"
        else:
            return None
        if reason == "target":
            self.result["target_trigger_day"] = stamp
        price = raw * Fraction(1 - self.terms.slip)
        available = bar.volume // 100 - (self.shares if first else 0)
        # Capping the proceeds cannot make a limit-bound auction executable.
        reference = opening if notice_exit or reason == "target_retry" or opening >= self.target else raw
        blocker = ("locked" if bar.high == bar.low or not bar.volume else "volume" if available < self.shares
                   else "price_limit" if _limited(self.view, self.ticker, bar.date, reference, price) else None)
        timing = {}
        if reason == "review_exit" and blocker:
            # A blocked opening request leaves the original intraday protection in force.
            self.review_blocks.append((stamp, blocker))
            requested, self.review_day = self.review_day, None
            try:
                return self.try_exit(bar, first, final, adverse=adverse, intraday_stop=intraday_stop)
            finally:
                self.review_day = requested
        if self.retry_after_receipt:
            if reason == "target" and blocker:
                # Save this bar's first refusal, never the terminal label clock
                # or the receipt of a later unsuccessful retry.
                self.refusal = self.view.evidence.received[self.ticker][bar.date]
                self.result["target_refusal_received_at"] = self.refusal.isoformat()
            elif reason == "target_retry":
                opened = self.view.evidence._source.calendar[bar.date].opening
                _require(self.refusal is not None, "Target retry without its original refusal")
                timing = {"opened_at": opened.isoformat(), "after_refusal": opened > self.refusal}
                if opened <= self.refusal and not blocker:
                    blocker = "target_retry_not_yet_known"
        self.result["attempts"].append({
            "date": stamp, "reason": reason, "raw": float(raw), "slipped": float(price),
            "opening": float(opening), "stop": float(self.stop), "target": float(self.target),
            "stop_gap_per_share": float(max(0, self.stop - opening)),
            "target_capped": opening > self.target, "target_cap_per_share": float(max(0, opening - self.target)),
            "available_shares": available, "required_shares": self.shares, "blocked_by": blocker, **timing,
        })
        self.execution_trace.append(dict(self.result["attempts"][-1]))
        if not blocker:
            sale = self.settle(price, reason, first)
            if timing and sale["status"] == "completed":
                sale["retry_opened_at"] = timing["opened_at"]
            return sale
        if final or notice_exit or reason == "stop" or low <= self.stop:
            return self.end(blocker if blocker == "target_retry_not_yet_known" else "exit_capacity_or_limit")
        return None

    def session(self, previous, day, first, final, *, adverse=False, intraday_stop=False, notice_exit=False):
        """Consume only this session's observation, inventory and execution capacity."""
        _check_stop_mode(adverse, intraday_stop)
        self.result["day"] = day.isoformat()
        bar = _bar_at(self.view.series.get(self.ticker, {}), self.ticker, day)
        received = self.view.evidence.received.get(self.ticker, {}).get(day)
        if bar is None or _receipt_problem(self.view.evidence, day, received):
            return self.end("missing_session")
        if not _valid_price(bar.open):
            return self.end("invalid_ohlc")
        self.known = max(self.known, received)
        if problem := self.adjust(previous, day):
            return problem
        if first:
            if problem := self.enter(bar):
                return problem
        elif not _valid_ohlc(bar):
            return self.end("invalid_ohlc")
        elif not _valid_volume(bar.volume):
            return self.end("invalid_volume")
        result = self.try_exit(bar, first, final, adverse=adverse, intraday_stop=intraday_stop, notice_exit=notice_exit)
        if result is not None and result["status"] == "completed" and result["reason"] == "stop":
            # The funded position discards its view at this close. Retain only
            # the frozen bar, independently of the rounded execution attempt.
            self.stop_bar = bar
        return result


def _sale_request(view, row, signal, period, terms, capital, levels, retry):
    """Identify a single simulation without retaining the mutable offer or sharing later corrections."""
    return (view.evidence, view.evidence.cutoff, row["ticker"], row["issuer"], row["close"], row["volume"],
            row.get("lot_size"), signal, period, terms, capital, levels, retry)


@research_arithmetic()
def replay_sale(view, row, signal, period, terms, capital, levels, *, retry_after_receipt=False, _receipt=None) -> dict:
    """Replay one original WATCH offer on a caller-verified historical evidence vintage."""
    _validate(view, row, signal, period, terms, capital, levels)
    if _receipt is not None:
        request = _sale_request(view, row, signal, period, terms, capital, levels, retry_after_receipt)
    result = _simulate(_outcome_view(view, period[-1]), row, signal, period, terms, capital, levels,
                       retry_after_receipt=retry_after_receipt)
    if _receipt is not None:
        # Capture the verified sale or actual refusal before returning a mutable report.
        _receipt.append((request, deepcopy(result)))
    return result


def _simulate(view, row, signal, period, terms, capital, levels, *, interrupt_at=None, retry_after_receipt=False,
              reservation=None):
    """Keep the full maturity clock even if an audit stops before a particular session."""
    quantity = None
    if reservation is not None:
        from .horizon_position import _check_reservation
        _check_reservation(row, terms, reservation, levels)
        capital, quantity = reservation["reserved"], reservation["quantity"]
    position = _Position(view, row, signal, period, terms, capital, levels, retry_after_receipt=retry_after_receipt,
                         fixed_quantity=quantity)
    if terms.bps is None:
        return position.end("costs_unknown")
    if position.stop < position.price * Fraction(9, 10):
        return position.end("invalid_stop", "skipped")
    key = position.ticker
    if view.evidence.issuers.get(key) != row["issuer"]:
        return position.end("issuer_changed")
    previous = signal
    for day in period:
        if interrupt_at is not None and day == interrupt_at[0]:
            position.result["day"] = day.isoformat()
            reason = "interrupted_holding" if position.shares else "interrupted_before_entry"
            return position.end(interrupt_at[1] or reason)
        if result := position.session(previous, day, day == period[0], day == period[-1]):
            if result["status"] == "completed":
                from .sale_integrity import verify_sale
                _require(quantity is None or result["quantity"] == position.fixed_quantity,
                         "Purchase differs from the adjusted reservation")
                verify_sale(position, result, period)
            return result
        previous = day
    raise AssertionError("A full horizon must settle or report an unavailable exit")
