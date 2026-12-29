"""Advance one pre-sized long research position using daily evidence vintages."""

from copy import deepcopy
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import pairwise

from .arithmetic import research_arithmetic
from .economics import _GAP, _SALE_PRECISION, _decimal, _lot, _reservation_cost
from .evidence import EvidenceMarket, _require
from .horizon_sale import _check_stop_mode, _Position, _validate_offer


def _check_reservation(row, terms, plan, levels):
    """Verify the original shared-cash debit and stop allowance before any fills."""
    _validate_offer(row, terms, levels)
    lot = _lot(row.get("lot_size", terms.lot_size))
    _require(terms.bps is not None and levels[0] >= Fraction(str(row["close"])) * Fraction(9, 10)
             and row.get("stop") == float(levels[0]), "Invalid funded stop or missing venue terms")
    _require(isinstance(plan, dict) and plan.get("status") == "WATCH" and "budget" not in plan
             and plan.get("reason") == "conditional_open" and plan.get("lot_size") == lot
             and all(plan.get(k) == row[k] for k in ("ticker", "issuer", "close", "stop", "volume")),
             "Expected the original shared-cash reservation")
    cap = row["volume"] // (100 * lot) * lot
    qty = plan.get("quantity")
    _require(type(qty) is int and 0 < qty <= min(cap, 2**31 - 1) and qty % lot == 0
             and plan.get("prior_volume_cap") == cap, "Invalid reserved quantity")
    ceiling = _decimal(row["close"]) * (1 + _GAP)
    reserved, loss = _reservation_cost(terms, ceiling, qty, _decimal(row["stop"]))
    _require(isinstance(plan.get("reserved"), Decimal) and isinstance(plan.get("planned_stop_loss"), Decimal)
             and 0 < reserved == plan["reserved"] and 0 < loss == plan["planned_stop_loss"],
             "Invalid cash or stop reservation")


class HorizonPosition:
    """Track one lot. Only a completed sale releases proceeds, including cash income."""

    @research_arithmetic()
    def __init__(self, row, signal, period, terms, plan, levels, *, adverse=False, intraday_stop=False,
                 opening_cap=False):
        _require(type(signal) is date and type(period) is tuple and len(period) in (15, 90)
                 and all(type(d) is date for d in period)
                 and all(a < b for a, b in pairwise((signal,) + period)),
                 "Expected a signal followed by 15 or 90 ordered sessions")
        _check_stop_mode(adverse, intraday_stop)
        _check_reservation(row, terms, plan, levels)
        self._lot = _Position(None, row, signal, period, terms, plan["reserved"], levels,
                              fixed_quantity=plan["quantity"], opening_cap=opening_cap)
        self._signal, self._period, self._issuer = signal, period, row["issuer"]
        self._adverse, self._intraday_stop = adverse, intraday_stop
        self._index, self._done = 0, False
        self._review_bars = []
        self._value = self._cost = self._proceeds = Decimal(0)

    def request_review(self):
        """Freeze an optional fifth-close request for a later opening."""
        from .hold_review import observe
        _require(self._lot.review_day is None and observe(self) is not None,
                 "Review requires an eligible fifth-session holding")
        self._lot.review_day = self._period[4]

    @property
    def cost(self) -> Decimal:
        return self._cost

    @property
    def value(self) -> Decimal:
        """Gross mark plus settled income. Zero outside a known holding state."""
        return self._value

    @property
    def buy_gross(self) -> Decimal:
        return self._lot.buy

    @property
    def sale_gross(self) -> Decimal:
        return self._lot.sale_gross

    @property
    def sale_charges(self) -> Decimal:
        return self._lot.sale_charges

    @property
    def distributions(self) -> Decimal:
        return self._lot.paid

    @property
    def proceeds(self) -> Decimal:
        return self._proceeds

    @research_arithmetic()
    def advance(self, view, *, notice_exit=False) -> dict:
        """Consume the next ordinary decision only. An unresolved result ends valuation."""
        _require(not self._done, "Cannot advance a terminal position")
        first = self._index == 0
        _require(type(notice_exit) is bool and not (first and notice_exit),
                 "A notice exit requires an earlier holding")
        day = self._period[self._index]
        previous = self._signal if first else self._period[self._index - 1]
        _require(isinstance(view, EvidenceMarket) and view.as_of == day == view.evidence.as_of
                 and view.sessions == view.evidence.sessions and view.sessions[-2:] == (previous, day)
                 and view.evidence.cutoff == view.evidence.standard_decision,
                 "Expected the next session at its own standard decision")
        lot = self._lot
        # The benchmark reference amount is absent from a per-lot reservation.
        terms = lot.terms
        terms.check(view, None, float(terms.benchmark_gross * 10) if terms.charges else 1)
        evidence = view.evidence
        lot.known = evidence.cutoff
        lot.result["day"] = day.isoformat()
        if evidence.issuers.get(lot.ticker) != self._issuer or evidence.lots.get(lot.ticker) != lot.lot:
            result = lot.end("issuer_changed")
        elif any(ticker == lot.ticker and self._signal < ex <= day
                 for ticker, ex in evidence._unresolved_actions):
            # A stale inventory for a previously consumed ex-date can surface today.
            result = lot.end("actions_unknown")
        else:
            lot.view = view
            try:
                result = lot.session(previous, day, first, day == self._period[-1], adverse=self._adverse,
                                     intraday_stop=self._intraday_stop, notice_exit=notice_exit)
            finally:
                lot.view = None

        self._index += 1
        # Keep every billed digit when combining a recurring ATR price with
        # percentage charges. The account ledger uses the same precision.
        self._done = result is not None
        self._value = Decimal(0)
        with localcontext(prec=_SALE_PRECISION):
            self._cost = lot.buy + lot.buy_fee
            if not self._done:
                if self._index <= 5:
                    self._review_bars.append(view.series[lot.ticker][day])
                elif self._review_bars:
                    self._review_bars.clear()
                close = _decimal(view.series[lot.ticker][day].close)
                self._value = close * lot.shares * terms.scale + lot.paid
            elif result["status"] == "completed":
                self._proceeds = lot.sale_gross - lot.sale_charges + lot.paid
        if not self._done:
            result = lot.end("mark", "holding")
            result["distributions"] = float(lot.paid)
        result["held_quantity"] = 0 if self._done else lot.shares
        # An archived mark must not absorb later retries or ex-date adjustments.
        return deepcopy(result)
