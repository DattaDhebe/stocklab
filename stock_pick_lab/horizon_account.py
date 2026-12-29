"""Chronological shared cash and closing valuations for a single historical scenario."""

from collections import Counter, deque
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256

from .economics import _SALE_PRECISION
from .evidence import _require
from .horizon_account_metrics import concentration, sales_summary
from .horizon_allocation import allocate
from .horizon_position import HorizonPosition
from .horizon_sale import _check_stop_mode
from .order_review import OrderReview
from .quantity_metrics import reprice
from .sale_integrity import check_incomplete, verify_funded
from .snapshot import _encode

_ZERO = Decimal(0)


@dataclass
class _Lot:
    row: dict
    plan: dict
    signal: date
    position: HorizonPosition
    entered: bool = False

    def exposure(self):
        return {"ticker": self.row["ticker"], "issuer": self.row["issuer"], "sector": self.row.get("sector"),
                "exposure": self.position.value, "risk": self.plan["planned_stop_loss"]}

    def sale(self, result):
        p = self.position
        verify_funded(p, result)
        _require(self.signal == p._signal and self.row["ticker"] == p._lot.ticker
                 and self.row["issuer"] == p._issuer, "Changed funded sale identity")
        with localcontext(prec=_SALE_PRECISION):
            profit = p.proceeds - p.cost
            charges = p.cost - p.buy_gross + p.sale_charges
            # Reconcile against the actual debits and credits before releasing
            # cash. The account gross includes income, unlike the price label.
            labels = result["sale_labels"]
            _require(p.cost > 0 and (profit > 0) is result["win"]
                     and Decimal(labels["economic"]["net_pnl"]) == profit and Decimal(labels["charges"]) == charges,
                     "Inconsistent proceeds or sale labels")
            return {
                **{k: self.row[k] for k in ("ticker", "issuer", "rank")},
                **{k: result[k] for k in ("entry", "entry_day", "exit", "day", "quantity", "exit_quantity",
                                         "sale_rise", "reason")},
                "signal_date": self.signal.isoformat(), "net_pnl": profit, "net_return": profit / p.cost,
                "gross_pnl": profit + charges, "charges": charges,
            }


class Account:
    """Simultaneous reservations use only the cash available at the signal close."""

    def __init__(self, initial, terms, allocation, adverse, notices, method, detail, *, track=False,
                 quantity_audit=None, openings=None, order_review=False, omission=None, lot_filter=False,
                 slot_repricing=False, stress_hurdle=False, intraday_stop=False):
        _check_stop_mode(adverse, intraday_stop)
        _require(type(order_review) is bool, "Invalid order review flag")
        _require(type(slot_repricing) is bool, "Invalid shortlist repricing flag")
        _require(type(stress_hurdle) is bool and (not stress_hurdle or (
            method == "original" and track is True and order_review and quantity_audit is None
            and openings is None and omission is None and not lot_filter and not slot_repricing)),
            "A stressed hurdle needs a separate tracked original account with order review")
        self._stress_hurdle = stress_hurdle
        self.slot_repricing = slot_repricing
        self._slot_sales = {} if slot_repricing and terms.multiple == 1 else None
        _require(type(lot_filter) is bool and (not lot_filter or order_review and quantity_audit is None),
                 "A lot comparison needs its own order review")
        self._lot_filter = lot_filter
        self._orders = OrderReview(detail) if order_review else None
        self._gross_fit = method in ("gross_fit", "stop_fit")
        self._return_method = method if self._gross_fit else None
        self.omission = omission
        self.price_returns = []
        self.initial = self.cash = self.equity = self.peak = initial
        self.terms, self.allocation = terms, allocation
        self.adverse, self.notices = adverse, notices
        self.intraday_stop = intraday_stop
        self.stop_fills = {}
        self.confirmation = {"confirmed": "score", "refit": "refit", "rsi": "rsi", "feedback": "feedback",
                             "delayed": "delayed", "spaced": "spaced", "gross_fit": "spaced", "stop_fit": "spaced",
                             "deviation": "deviation", "recent": "recent", "quantity": "refit", "breadth": "breadth",
                             "capped": "refit"}.get(method)
        self.openings = openings
        self.capped = method == "capped"
        _require(not self.capped or openings is not None, "Missing opening audit")
        self.quantity_audit = quantity_audit
        self.selection = "original" if self.confirmation else method
        self.lots, self.sales = [], []
        self.halt = self.last = None
        self.suspended = False
        self.drawdown = Fraction(0)
        self.worst_date = None
        self.exposure = self.turnover = _ZERO
        self.days = self.considered = self.reserved = self.unfilled = 0
        self.reasons = Counter()
        self.events = deque(maxlen=detail)
        self.trail = {} if track or quantity_audit is not None or openings is not None else None
        self._digest = sha256()

    def _event(self, day, row, reason, **data):
        event = {"date": day.isoformat(), "ticker": row["ticker"], "issuer": row["issuer"],
                 "rank": row["rank"], "reason": reason, **data}
        self._digest.update(_encode(event) + b"\n")
        self.events.append(event)
        if self.trail is not None:
            # Keep one disposition for each original offer, independent of the
            # display limit. This information is never read by the allocator.
            key = data.get("signal_date", event["date"]), row["ticker"], row["issuer"]
            self.trail[key] = data.get("status", reason), reason, row["rank"]

    def _flag(self, row, day):
        return day in self.notices.get((row["ticker"], row["issuer"]), ())

    def veto(self, row, day):
        """Apply the original notice and forecast gates before testing portfolio capacity."""
        if self._flag(row, day):
            return "issuer_notice"
        if row[self.selection] != "kept":
            return self.selection + "_rejection"
        if self.confirmation and row[self.confirmation] != "kept":
            return "confirmation_veto" if self.confirmation == "score" else self.confirmation + "_veto"
        return None

    def stop(self, day, reason, ticker=None):
        if self.halt is None:
            self.halt = {"date": day.isoformat(), "reason": reason, "ticker": ticker}

    def close(self, view):
        """Settle the whole session together. An uncertain mark ends the known prefix."""
        if self.halt:
            return
        day = view.as_of
        # A late corporate action can expose a change of units even after a
        # holding closed. Keep its original receipt and stop at discovery.
        for ticker, ex_date in sorted(view.evidence._unresolved_actions):
            if any(s["ticker"] == ticker and s["signal_date"] < str(ex_date) <= s["day"] for s in self.sales):
                self.stop(day, "disputed_sale_action", ticker)
                self.halt["ex_date"] = str(ex_date)
                return
        results = []
        for lot in self.lots:
            notice = lot.entered and self._flag(lot.row, view.sessions[-2])
            result = lot.position.advance(view, notice_exit=notice)
            if result["status"] in ("unfilled", "unresolved"):
                check_incomplete(result)
            if result["status"] == "unresolved":
                self.stop(day, result["reason"], lot.row["ticker"])
                attempts = result["attempts"]
                if attempts and attempts[-1]["date"] == str(day):
                    self.halt["attempt"] = attempts[-1]
                return
            results.append((lot, result))

        held = []
        exposure = _ZERO
        with localcontext(prec=_SALE_PRECISION):
            for lot, result in results:
                status, reason = result["status"], result["reason"]
                position = lot.position
                if self.openings is not None and not lot.entered:
                    self.openings.observe(view, lot, result)
                if self._orders is not None and not lot.entered:
                    self._orders.opened(day, lot, result)
                if status == "unfilled":
                    _require(not lot.entered, "Cannot cancel an existing holding")
                    self.unfilled += 1
                    self.reasons[reason] += 1
                    self._event(day, lot.row, reason, signal_date=lot.signal.isoformat(), status=status)
                    continue
                if not lot.entered:
                    _require(0 < position.cost <= lot.plan["reserved"], "Debit exceeds cash reservation")
                    self.cash -= position.cost
                    self.turnover += position.buy_gross
                    lot.entered = True
                    self._event(day, lot.row, "entry", signal_date=lot.signal.isoformat(),
                                quantity=result["quantity"], debit=float(position.cost))
                if status == "completed":
                    _require(position._adverse is self.adverse and position._intraday_stop is self.intraday_stop,
                             "Position stop policy differs from the funded account")
                    sale = lot.sale(result)
                    key = sale["signal_date"], sale["ticker"], sale["issuer"]
                    if self.terms.multiple == 1 and (
                            self.slot_repricing or self.quantity_audit is not None or self.openings is not None):
                        sale["repriced"] = reprice(position, result, self.terms)
                    if self._slot_sales is not None:
                        # A resized invoice needs the exact turnovers before the
                        # original recurring exit price was rounded for billing.
                        _require(key not in self._slot_sales, "Duplicate shortlist purchase")
                        slip = Fraction(self.terms.slip)
                        doubled = Fraction(replace(self.terms, multiple=2).slip)
                        raw_buy = Fraction(position.buy_gross) / (1 + slip)
                        raw_sale = position._lot.executed_price * sale["exit_quantity"] * Fraction(self.terms.scale)
                        self._slot_sales[key] = (raw_buy * (1 + doubled), raw_sale * (1 - doubled) / (1 - slip),
                                                 Fraction(position.distributions))
                    if reason == "stop":
                        _require(key not in self.stop_fills, "Duplicate funded stop")
                        self.stop_fills[key] = position._lot.stop_fill()
                    self.sales.append(sale)
                    self.price_returns.append(Decimal(str(result["gross_return"])))
                    self.cash += position.proceeds
                    self.turnover += position.sale_gross
                    self._event(day, lot.row, reason, status=status, signal_date=lot.signal.isoformat(),
                                net_pnl=float(sale["net_pnl"]), charges=float(sale["charges"]),
                                sale_labels=result["sale_labels"])
                else:
                    _require(status == "holding" and position.value > 0, "Missing closing valuation")
                    held.append(lot)
                    exposure += position.value
            self.lots = held
            self.equity = self.cash + exposure
            _require(self.cash >= 0 and self.equity > 0, "Invalid closing equity")

        self.peak = max(self.peak, self.equity)
        # Compare exact booked marks. Rounding either the difference or the
        # ratio can put a close on the opposite side of the suspension limit.
        if self.equity < self.peak:
            loss = 1 - Fraction(self.equity) / Fraction(self.peak)
            if loss > self.drawdown:
                self.drawdown, self.worst_date = loss, day
            self.suspended |= self.drawdown >= Fraction(1, 10)
        if self.last is not None:
            self.exposure += exposure / self.equity
            self.days += 1
        self.last = day
        self._digest.update(_encode([day.isoformat(), str(self.cash), str(self.equity)]) + b"\n")

    def reserve(self, view, offers, period, returns_cache, *, cash_order=None):
        _require((cash_order is not None) == (self.selection == "cash"),
                 "Only the separate cash comparison can reserve a forecast lot")
        if self.halt is not None:
            return
        day = view.as_of
        passed = []
        records = {}
        if self._orders is not None or self._gross_fit:
            offers = tuple(offers)
        if self._gross_fit:
            _require(all(isinstance(row.get("spaced"), str) and row["spaced"] == row.get(self._return_method)
                         for row in offers), "Gross fit changed a selection vote")
        for row in offers:
            self.considered += 1
            reason = self.veto(row, day)
            if not reason and self.omission is not None:
                reason = self.omission(day, row)
            if not reason and self.suspended:
                reason = "drawdown_limit"
            if not reason:
                passed.append(row)
                continue
            self.reasons[reason] += 1
            if self._orders is not None:
                records[row["rank"]] = {"reason": reason}
            self._event(day, row, reason, status="skipped")
        check = self.quantity_audit.begin(day, passed) if self.quantity_audit is not None else None
        if not passed:
            if self._orders is not None:
                for row in offers:
                    self._orders.record(day, row, records[row["rank"]])
            return

        held = [lot.exposure() for lot in self.lots]
        plans = allocate(view, passed, held, self.terms, self.cash, self.equity, self.peak, self.initial,
                         allocation=self.allocation, returns_cache=returns_cache, quantity_check=check,
                         order_review=self._orders is not None, gross_fit=self._gross_fit, lot_filter=self._lot_filter,
                         stress_hurdle=self._stress_hurdle, cash_order=cash_order)
        commitment = Fraction(0)
        for row, plan in zip(passed, plans, strict=True):
            _require(row["ticker"] == plan["ticker"], "Reservation order changed")
            if self.quantity_audit is not None:
                self.quantity_audit.register(row, plan)
            if self._orders is not None:
                records[row["rank"]] = plan
            if not plan["quantity"]:
                self.reasons[plan["reason"]] += 1
                self._event(day, row, plan["reason"], status="skipped")
                continue
            commitment += Fraction(plan["reserved"])
            _require(commitment <= self.cash, "Overcommitted cash")
            position = HorizonPosition(row, day, period, self.terms, plan, row["levels"],
                                       adverse=self.adverse, intraday_stop=self.intraday_stop, opening_cap=self.capped)
            if self.openings is not None:
                self.openings.reserve(day, row, plan)
            self.lots.append(_Lot(row, plan, day, position))
            self.reserved += 1
            forecast = ({"expected_net_cash": str(cash_order[1])} if cash_order is not None
                        else {"expected_gross": str(row["expected_gross"])
                              if isinstance(row["expected_gross"], Decimal) else row["expected_gross"]})
            self._event(day, row, "reservation", quantity=plan["quantity"], reserved=float(plan["reserved"]),
                        allocation_rank=plan.get("allocation_rank"), **forecast)
        if self._orders is not None:
            for row in offers:
                self._orders.record(day, row, records[row["rank"]])

    @property
    def ledger_id(self):
        """Identify the booked events and valuations through the current mark."""
        return self._digest.hexdigest()

    def order_report(self):
        return self._orders.report(self) if self._orders is not None else None

    def report(self, due, benchmark_pct):
        complete = due is not None and self.halt is None and self.last == due and not self.lots
        pending = sum(not lot.entered for lot in self.lots)
        _require(self.reserved == len(self.sales) + self.unfilled + len(self.lots)
                 and self.considered == len(self.sales) + len(self.lots) + sum(self.reasons.values()),
                 "Unreconciled offers")
        pct = None
        if complete:
            with localcontext(prec=_SALE_PRECISION):
                _require(sum((r["net_pnl"] for r in self.sales), self.initial) == self.cash,
                         "Sales do not reconcile with ending cash")
            pct = float(100 * (self.cash - self.initial) / self.initial)
        summary = sales_summary(self.sales)
        return {
            "complete": complete, "halt": self.halt,
            "last_valued": self.last.isoformat() if self.last else None,
            "last_equity": float(self.equity) if self.last else None,
            "considered": self.considered, "reserved": self.reserved, "reasons": dict(self.reasons),
            "unfilled": self.unfilled, "open_positions": len(self.lots) - pending if not self.halt else 0,
            "pending_orders": pending if not self.halt else 0, "unresolved": len(self.lots) if self.halt else 0,
            "drawdown_suspension": self.suspended, "sales": summary,
            "concentration": concentration(summary) if complete else None,
            "ending_cash": float(self.cash) if complete else None,
            "return_pct": pct, "excess_vs_benchmark_pp": (pct - benchmark_pct
                                                          if complete and benchmark_pct is not None else None),
            "max_drawdown_pct": float(100 * self.drawdown) if complete else None,
            "observed_drawdown": {
                # Exposure counts intervals. The first close also establishes a valuation.
                "closes": self.days + 1 if self.last else 0,
                "through": self.last.isoformat() if self.last else None,
                "worst_date": self.worst_date.isoformat() if self.worst_date else None,
                "max_drawdown_pct": float(100 * self.drawdown) if self.last else None,
            },
            "mean_exposure_pct": float(100 * self.exposure / self.days) if complete else None,
            "turnover_pct": float(100 * self.turnover / self.initial) if complete else None,
            "ledger_id": self.ledger_id, "last_events": list(self.events),
        }
