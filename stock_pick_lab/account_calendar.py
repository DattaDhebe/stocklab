"""Attribute funded results to local sale years without restarting an account."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction

from .evidence import _day, _require
from .horizon_account_metrics import _amount, _value
from .replay import _wilson
from .validation import _digest

_POLICY = "funded-calendar-v1"


@dataclass
class _Year:
    first: date
    opening: Fraction
    last: date = field(init=False)
    closing: Fraction = field(init=False)
    held: int = field(init=False)
    closes: int = 0
    drawdown: Fraction = Fraction()
    completed: int = 0
    carried: int = 0
    rises: int = 0
    wins: int = 0
    losses: int = 0
    gains: Fraction = Fraction()
    lost: Fraction = Fraction()
    charges: Fraction = Fraction()

    def settle(self, sales):
        for row in sales:
            net = _amount(row["net_pnl"])
            self.completed += 1
            self.carried += _day(row["entry_day"]).year < self.first.year
            self.rises += row["sale_rise"]
            self.wins += net > 0
            self.losses += net < 0
            self.gains += max(net, 0)
            self.lost += max(-net, 0)
            self.charges += _amount(row["charges"])

    def report(self):
        n, net = self.completed, self.gains - self.lost
        change = self.closing - self.opening
        return {
            "year": self.first.year, "first_close": str(self.first), "last_close": str(self.last),
            "closes": self.closes, "opening_equity": _value(self.opening), "closing_equity": _value(self.closing),
            "equity_change": _value(change), "return_pct": _value(100 * change / self.opening),
            "max_drawdown_pct": _value(100 * self.drawdown), "open_positions": self.held,
            "open_pnl_change": _value(change - net), "net_pnl": _value(net), "charges": _value(self.charges),
            "completed": n, "carried_sales": self.carried, "sale_rises": self.rises, "wins": self.wins,
            "losses": self.losses, "breakeven": n - self.wins - self.losses,
            "wilson_95_pct": _wilson(self.wins, n), "mean_net_pnl": _value(net / n) if n else None,
            "profit_factor": _value(self.gains / self.lost) if self.lost else None,
        }


class AccountCalendar:
    """Consume each successful mark once, before any new reservations."""

    def __init__(self, initial):
        self.initial = self.equity = self.peak = _amount(initial)
        self.years = []
        self.quarters = Counter()
        self.counts = Counter()
        self.completed = 0
        self.net = Fraction()

    def observe(self, day, book):
        _require(type(day) is date and day == book.last and (not self.years or self.years[-1].last < day)
                 and book.initial == self.initial and self.completed <= len(book.sales),
                 "Expected the next booked calendar close")
        new = book.sales[self.completed:]
        _require(all(row["day"] == str(day) for row in new), "Sale outside its calendar close")
        profit = sum((_amount(row["net_pnl"]) for row in new), Fraction())
        debit, value = Fraction(), Fraction()
        for lot in book.lots:
            _require(lot.entered, "Pending order at a settled close")
            debit += _amount(lot.position.cost)
            value += _amount(lot.position.value)
        closing = _amount(book.equity)
        peak = max(self.peak, closing)
        _require(closing > 0 and peak == book.peak and _amount(book.cash) + value == closing
                 and self.initial + self.net + profit + value - debit == closing,
                 "Calendar cash or holdings do not reconcile with account equity")
        if not self.years or day.year != self.years[-1].first.year:
            self.years.append(_Year(day, self.equity))
        year = self.years[-1]
        year.last, year.closing, year.held = day, closing, len(book.lots)
        year.closes += 1
        # The peak follows the account across the year boundary, including
        # when the current year's opening balance was already underwater.
        year.drawdown = max(year.drawdown, 1 - closing / peak)
        if new:
            year.settle(new)
            key = f"{day.year:04d}-Q{1 + (day.month - 1) // 3}"
            self.quarters[key] += profit
            self.counts[key] += len(new)
            self.completed += len(new)
            self.net += profit
        self.equity, self.peak = closing, peak

    def report(self, *, complete, ledger_id):
        best = remainder = None
        if complete:
            _require(self.years and not self.years[-1].held and self.initial + self.net == self.equity,
                     "Unsettled account calendar")
            # This is fixed-sale attribution, not a rerun with fewer signals.
            key = min(self.quarters, key=lambda k: (-self.quarters[k], k), default=None)
            if key and self.quarters[key] > 0:
                best = {"quarter": key, "completed": self.counts[key], "net_pnl": _value(self.quarters[key])}
                remainder = _value(self.net - self.quarters[key])
        data = {
            "complete": complete, "years": [y.report() for y in self.years],
            "selling_years": sum(y.completed > 0 for y in self.years),
            "profitable_years": sum(y.gains > y.lost for y in self.years),
            "best_quarter": best, "net_without_best_quarter": remainder,
        }
        charges = sum((year.charges for year in self.years), Fraction())
        return {**data, "digest": _digest([_POLICY, ledger_id, _value(self.net), _value(charges), data])}


def checked_calendar(book):
    """Reconcile the calendar with the selected account before display."""
    data = book.get("calendar")
    sales = book["sales"]
    _require(isinstance(data, dict) and data.get("complete") is book["complete"]
             and data.get("digest") == _digest([_POLICY, book["ledger_id"], sales["net_pnl"], sales["charges"],
                                                {k: v for k, v in data.items() if k != "digest"}]),
             "Changed account calendar")
    years = data["years"]
    observed = book["observed_drawdown"]
    _require(sum(y["closes"] for y in years) == observed["closes"]
             and (years[-1]["last_close"] if years else None) == book["last_valued"]
             and (years[-1]["closing_equity"] if years else None) == book["last_equity"]
             and max((y["max_drawdown_pct"] for y in years), default=None) == observed["max_drawdown_pct"],
             "Account calendar differs from booked closes")
    for key in ("completed", "wins", "losses", "breakeven", "sale_rises"):
        _require(type(sales[key]) is int and sum(y[key] for y in years) == sales[key],
                 "Calendar counts differ from sales")
    return data
