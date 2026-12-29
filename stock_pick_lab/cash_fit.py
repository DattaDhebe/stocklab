"""Expanding, date-balanced cash regressions with separate opening and sale clocks."""

from collections import deque
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .economics import _reservation_cost
from .evidence import _require

_ZERO, _ONE = Decimal(0), Decimal(1)


def _finite(x):
    return type(x) is Decimal and x.is_finite()


@dataclass(frozen=True)
class Inputs:
    price: tuple[Decimal, ...]
    opening: tuple[Decimal, ...]
    size: Decimal
    participation: Decimal

    def __post_init__(self):
        _require(type(self.price) is tuple and type(self.opening) is tuple
                 and len(self.price) == len(self.opening) == 6 and _finite(self.size) and self.size > 0
                 and all(_finite(x) and abs(x) <= 4 for x in (*self.price, *self.opening, self.participation)),
                 "Expected bounded original price, entry and participation inputs")

    @property
    def direct(self):
        # Opening position 3 repeats the price model's volatility information.
        return (self.size, *(self.size * x for x in self.price), *self.opening[:3], *self.opening[4:])

    @property
    def augmented(self):
        return (*self.direct, self.size * self.participation)


class Ridge:
    """One unit of weight per nonempty date. Penalize slopes only."""

    def __init__(self, width, *, intercept=True):
        self.n = width + 1
        self._constant = _ONE if intercept else _ZERO
        self.matrix = [[Decimal(25 if i == j and i else 0) for j in range(self.n + 1)] for i in range(self.n)]
        self.first = self.last = self._coefficients = None
        self.dates = self.count = 0

    def add(self, day, rows):
        if not rows:
            return
        _require(type(day) is date and (self.last is None or day > self.last)
                 and all(len(x) == self.n - 1 and all(map(_finite, (*x, y))) for x, y in rows),
                 "Invalid or out-of-order regression inputs")
        self.first = self.first or day
        self.last = day
        self.count += len(rows)
        self.dates += 1
        self._coefficients = None
        for x, y in rows:
            values = (self._constant, *x, y)
            for i, equation in enumerate(self.matrix):
                weight = values[i] / len(rows)
                for j in range(i, self.n + 1):
                    equation[j] += weight * values[j]

    @property
    def mean(self):
        return self.matrix[0][-1] / self.dates

    def solve(self):
        if self._coefficients is not None:
            return self._coefficients
        _require(self.dates > 0, "Cannot estimate cash without dated observations")
        # Keep the accumulating triangle intact across freeze dates.
        a = [[self.matrix[j][i] if j < i else v for j, v in enumerate(row)]
             for i, row in enumerate(self.matrix)]
        # With no constant the first equation has a zero right-hand side
        # and no cross terms. Leave the slope system independent of it.
        a[0][0] = Decimal(self.dates)
        for i, pivot in enumerate(a):
            _require(pivot[i] > 0, "Unstable cash fit")
            scale = pivot[i]
            for k in range(i, self.n + 1):
                pivot[k] /= scale
            for j, row in enumerate(a):
                if j != i and row[i]:
                    multiple = row[i]
                    for k in range(i, self.n + 1):
                        row[k] -= multiple * pivot[k]
        self._coefficients = tuple(row[-1] for row in a)
        return self._coefficients

    def predict(self, x):
        return sum(a * b for a, b in zip(self.solve(), (_ONE, *x), strict=True))

    def support(self):
        span = (self.last - self.first).days if self.last else 0
        return {"observations": self.count, "dates": self.dates, "span_days": span,
                "sufficient": self.count >= 300 and self.dates >= 120 and span >= 1095}


class CashFit:
    """Each instance belongs to one horizon and one charge schedule.

    For two-stage comparisons, advance the opening owner with begin(day)
    first. Other horizons reuse that day's monthly fit and stage only their
    own full-window cash labels. Project a date's orders before recording
    the outcomes for that date.
    """

    def __init__(self, challenger="participation", *, opening_from=None):
        _require(type(challenger) is str and challenger in ("participation", "two_stage"),
                 "Unknown challenger for cash forecasts")
        _require(opening_from is None or challenger == "two_stage" and isinstance(opening_from, CashFit)
                 and opening_from.challenger == challenger, "Expected a shared two-stage opening model")
        self.challenger = challenger
        self._opening_from = opening_from
        self.day = self._release = None
        self._opens, self._sales = deque(), deque()
        self.opening = opening_from.opening if opening_from is not None else Ridge(6)
        self.gross, self.direct = Ridge(6), Ridge(12)
        if challenger == "two_stage":
            self.net_if_purchased = Ridge(12)
        else:
            self.participation = Ridge(13)
        self._classes = set()
        self._wins = self._losses = self._refused = 0
        self._monthly_latest = self._annual_latest = None
        self._purchases = 0

    def _owner(self, day):
        other = self._opening_from
        if other is None:
            return self
        _require(other.day == day and other.challenger == self.challenger,
                 "Advance the shared opening fit to the same decision date first")
        return other._owner(day)

    def begin(self, day):
        _require(type(day) is date and (self.day is None or day > self.day), "Expected ordered cash signals")
        self._owner(day)
        self.day = day
        month = day.replace(day=1)
        while self._opens and self._opens[0][0] < month:
            entry, signal, rows = self._opens.popleft()
            self.opening.add(signal, rows)
            self._classes.update(y for _, y in rows)
            if rows:
                self._monthly_latest = entry
                self._purchases += sum(y == 1 for _, y in rows)
        while self._sales and self._sales[0][0] < month.replace(month=1):
            due, signal, rows = self._sales.popleft()
            if rows:
                self._annual_latest = due
            self.direct.add(signal, [(x.direct, y) for x, y, _ in rows])
            if self.challenger == "two_stage":
                # A gross return identifies a completed sale, including a
                # zero-net sale. Direct cash also includes refused orders.
                self.net_if_purchased.add(signal, [(x.direct, y) for x, y, g in rows if g is not None])
            else:
                self.participation.add(signal, [(x.augmented, y) for x, y, _ in rows])
            self.gross.add(signal, [(x.price, g) for x, _, g in rows if g is not None])
            for _, y, g in rows:
                self._refused += g is None
                self._wins += y > 0
                self._losses += y < 0

    def record(self, entry, due, rows):
        """Stage outcomes only after projecting the entire current cross section."""
        _require(self.day is not None and type(entry) is date and type(due) is date and self.day < entry < due
                 and (self._release is None or (entry > self._release[0] and due > self._release[1])),
                 "Invalid next opening or scheduled cash release")
        self._owner(self.day)
        openings, sales = [], []
        for x, bought, net, gross in rows:
            _require(isinstance(x, Inputs) and (bought is None or type(bought) is int and bought in (0, 1))
                     and (net is None and gross is None or _finite(net)
                          and (_finite(gross) or gross is None and net == 0)),
                     "Inconsistent purchase or cash label")
            # A later revision can disagree with the first decision. The two
            # targets retain their own vintages and never repair one another.
            if bought is not None and self._opening_from is None:
                openings.append((x.opening, Decimal(bought)))
            if net is not None:
                sales.append((x, net, gross))
        if self._opening_from is None:
            self._opens.append((entry, self.day, openings))
        self._sales.append((due, self.day, sales))
        self._release = entry, due

    def support(self):
        _require(self.day is not None, "Begin the cash decision before checking support")
        owner = self._owner(self.day)
        opening, cash, sales = owner.opening.support(), self.direct.support(), self.gross.support()
        ready = (all(r["sufficient"] for r in (opening, cash, sales)) and len(owner._classes) == 2
                 and min(self._wins, self._losses, self._refused) > 0)
        result = {
            "opening": opening, "cash": cash, "sales": sales,
            "annual_cutoff": str(self.day.replace(month=1, day=1)), "monthly_cutoff": str(self.day.replace(day=1)),
            "refusals": self._refused, "wins": self._wins, "losses": self._losses, "ready": ready,
        }
        if self.challenger == "two_stage":
            net = self.net_if_purchased.support()
            result.update(net_if_purchased=net, ready=ready and net["sufficient"],
                          purchases=owner._purchases, non_purchases=opening["observations"] - owner._purchases,
                          break_even_sales=net["observations"] - self._wins - self._losses,
                          annual_latest_release=str(self._annual_latest) if self._annual_latest else None,
                          monthly_latest_release=str(owner._monthly_latest) if owner._monthly_latest else None)
        return result

    def predict(self, x, close, quantity, terms):
        return self.project(x, close, quantity, terms)[0]

    def project(self, x, close, quantity, terms):
        """Return cash forecasts and, for two-stage orders, the two fitted components."""
        _require(self.day is not None and _finite(close) and close > 0 and type(quantity) is int and quantity > 0
                 and isinstance(x, Inputs) and x.size == close * quantity * terms.scale / 10000,
                 "Cash forecast requires the original sized order")
        if not self.support()["ready"]:
            return None, None
        purchase = min(_ONE, max(_ZERO, self.opening.predict(x.opening)))
        # Conditional gross growth excludes modeled slippage. Invoice both
        # sides at the current number of shares, including fixed ticket fees.
        sale = close * max(_ZERO, _ONE + self.gross.predict(x.price))
        _, loss = _reservation_cost(terms, close * (_ONE + terms.slip), quantity, sale)
        scores = {"zero": _ZERO, "mean": self.direct.mean, "conditional": -purchase * loss,
                  "direct": self.direct.predict(x.direct)}
        if self.challenger == "two_stage":
            net = self.net_if_purchased.predict(x.direct)
            scores["two_stage"] = purchase * net
            return scores, {"purchase_probability": purchase, "net_if_purchased": net}
        scores["participation"] = self.participation.predict(x.augmented)
        return scores, None
