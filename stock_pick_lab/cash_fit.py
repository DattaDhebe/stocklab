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

    def __init__(self, width):
        self.n = width + 1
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
            values = (_ONE, *x, y)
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
    """Each instance belongs to one horizon and one charge schedule."""

    def __init__(self):
        self.day = self._release = None
        self._opens, self._sales = deque(), deque()
        self.opening, self.gross = Ridge(6), Ridge(6)
        self.direct, self.participation = Ridge(12), Ridge(13)
        self._classes = set()
        self._wins = self._losses = self._refused = 0

    def begin(self, day):
        _require(type(day) is date and (self.day is None or day > self.day), "Expected ordered cash signals")
        self.day = day
        month = day.replace(day=1)
        while self._opens and self._opens[0][0] < month:
            _, signal, rows = self._opens.popleft()
            self.opening.add(signal, rows)
            self._classes.update(y for _, y in rows)
        while self._sales and self._sales[0][0] < month.replace(month=1):
            _, signal, rows = self._sales.popleft()
            self.direct.add(signal, [(x.direct, y) for x, y, _ in rows])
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
        openings, sales = [], []
        for x, bought, net, gross in rows:
            _require(isinstance(x, Inputs) and (bought is None or type(bought) is int and bought in (0, 1))
                     and (net is None and gross is None or _finite(net)
                          and (_finite(gross) or gross is None and net == 0)),
                     "Inconsistent purchase or cash label")
            # A later revision can disagree with the first decision. The two
            # targets retain their own vintages and never repair one another.
            if bought is not None:
                openings.append((x.opening, Decimal(bought)))
            if net is not None:
                sales.append((x, net, gross))
        self._opens.append((entry, self.day, openings))
        self._sales.append((due, self.day, sales))
        self._release = entry, due

    def support(self):
        opening, cash, sales = self.opening.support(), self.direct.support(), self.gross.support()
        return {"opening": opening, "cash": cash, "sales": sales,
                "annual_cutoff": str(self.day.replace(month=1, day=1)), "monthly_cutoff": str(self.day.replace(day=1)),
                "refusals": self._refused, "wins": self._wins, "losses": self._losses,
                "ready": all(r["sufficient"] for r in (opening, cash, sales)) and len(self._classes) == 2
                         and min(self._wins, self._losses, self._refused) > 0}

    def predict(self, x, close, quantity, terms):
        _require(self.day is not None and _finite(close) and close > 0 and type(quantity) is int and quantity > 0
                 and isinstance(x, Inputs) and x.size == close * quantity * terms.scale / 10000,
                 "Cash forecast requires the original sized order")
        if not self.support()["ready"]:
            return None
        purchase = min(_ONE, max(_ZERO, self.opening.predict(x.opening)))
        # Conditional gross growth excludes modeled slippage. Invoice both
        # sides at the current number of shares, including fixed ticket fees.
        sale = close * max(_ZERO, _ONE + self.gross.predict(x.price))
        _, loss = _reservation_cost(terms, close * (_ONE + terms.slip), quantity, sale)
        return {"zero": _ZERO, "mean": self.direct.mean, "conditional": -purchase * loss,
                "direct": self.direct.predict(x.direct), "participation": self.participation.predict(x.augmented)}
