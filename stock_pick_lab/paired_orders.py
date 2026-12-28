"""Stream descriptive, equal-date comparisons of two frozen paper selections."""

from collections import Counter
from datetime import date
from fractions import Fraction

from .data import _identity
from .evidence import _require
from .validation import paired_uncertainty

_ZERO = Fraction(0)
_MAX_DATES = 10_000
_RATES = ("return", "principal_weighted_return", "win")
_COVERAGE = ("selected_places", "empty_dates", "completed", "unfilled", "unresolved",
             "sale_dates", "return_dates")


def _validate(venue, price, order, outcomes):
    for names in (price, order):
        _require(type(names) is list and len(names) <= 3
                 and all(type(k) is str and k.count(":") == 1 for k in names)
                 and len(set(names)) == len(names), "Expected up to three distinct qualified tickers")
    _require(len(price) == len(order), "Compare equal numbers of selections")
    _require(type(outcomes) is dict and outcomes.keys() == set(price).union(order),
             "Cover exactly the selected tickers")
    for ticker, row in outcomes.items():
        exchange, symbol = _identity(*ticker.split(":"))
        _require(venue in (None, exchange) and exchange != "INDEX" and ticker == f"{exchange}:{symbol}",
                 "Use canonical stock tickers from one exchange")
        venue = exchange
        _require(type(row) is dict and row.keys() == {"status", "net", "principal"} and type(row["status"]) is str,
                 "Expected one normalized paper outcome")
        status, net, principal = row["status"], row["net"], row["principal"]
        if status == "completed":
            _require(type(net) is Fraction and type(principal) is Fraction and principal > 0,
                     "Use exact net cash and positive principal for completed sales")
        else:
            _require(status in ("unfilled", "unresolved") and net is None and principal is None,
                     "Unfilled and unresolved outcomes cannot carry amounts")
    return venue


def _arm(names, outcomes):
    """Each fully priced date contributes one observation, irrespective of the number of sales."""
    totals = Counter(selected_places=len(names), empty_dates=int(not names))
    totals.update(outcomes[k]["status"] for k in names)
    n = totals["completed"]
    totals["sale_dates"] = int(n > 0)
    if not totals["unresolved"]:
        sales = [outcomes[k] for k in names if outcomes[k]["status"] == "completed"]
        net = sum((r["net"] for r in sales), _ZERO)
        totals.update(cash_dates=1, cash=net)
        if n and n == len(names):
            totals["return_dates"] = 1
            totals["return"] = sum(r["net"] / r["principal"] for r in sales) / n
            totals["principal_weighted_return"] = net / sum(r["principal"] for r in sales)
            totals["win"] = Fraction(sum(r["net"] > 0 for r in sales), n)
    return totals


def _cash_difference(price, order, outcomes):
    # A shared listing has the very same outcome on both lists, even if
    # unresolved. Cancel it before testing the remaining cash flows.
    net = _ZERO
    for ticker in price ^ order:
        row = outcomes[ticker]
        if row["status"] == "unresolved":
            return Counter()
        if row["status"] == "completed":
            net += row["net"] if ticker in order else -row["net"]
    return Counter(cash_dates=1, cash=net)


def _cash(totals, dates):
    known = dates and totals["cash_dates"] == dates
    return {"cash_dates": totals["cash_dates"],
            "mean_net_cash": float(totals["cash"] / dates) if known else None,
            "positive_mean_net_cash": totals["cash"] > 0 if known else None}


def _arm_report(totals, dates):
    known = dates and totals["return_dates"] == dates
    return {**{k: totals[k] for k in _COVERAGE}, **_cash(totals, dates),
            **{f"mean_{k}_pct": float(100 * totals[k] / dates) if known else None for k in _RATES}}


class _Pair:
    def __init__(self):
        self.dates = 0
        self.price, self.order, self.difference = Counter(), Counter(), Counter()

    def add(self, dates, price, order, difference):
        self.dates += dates
        # Counter.update preserves negative values and exact rational totals.
        self.price.update(price)
        self.order.update(order)
        self.difference.update(difference)

    def report(self):
        n = self.dates
        known = n and self.price["return_dates"] == self.order["return_dates"] == n
        rates = {f"mean_{k}_pp": float(100 * (self.order[k] - self.price[k]) / n) if known else None
                 for k in _RATES}
        return {"dates": n, "price": _arm_report(self.price, n), "order": _arm_report(self.order, n),
                "difference": {**_cash(self.difference, n), **rates}}


class _Period:
    def __init__(self):
        self.coverage = Counter()
        self.full, self.paired = _Pair(), _Pair()

    def add(self, price, order, outcomes):
        left, right = set(price), set(order)
        self.coverage.update(changed_dates=int(price != order), membership_changed_dates=int(left != right),
                             common_places=len(left & right))
        a, b = _arm(price, outcomes), _arm(order, outcomes)
        delta = _cash_difference(left, right, outcomes)
        self.full.add(1, a, b, delta)
        if a["return_dates"] and b["return_dates"]:
            self.paired.add(1, a, b, delta)
            return b["return"] - a["return"]
        return None

    def merge(self, year):
        self.coverage.update(year.coverage)
        for total, subset in ((self.full, year.full), (self.paired, year.paired)):
            total.add(subset.dates, subset.price, subset.order, subset.difference)

    def report(self):
        first = self.full.price["return_dates"] - self.paired.dates
        second = self.full.order["return_dates"] - self.paired.dates
        return {**self.full.report(), "paired_sales": self.paired.report(),
                "both_complete": self.paired.dates, "price_only_complete": first, "order_only_complete": second,
                "neither_complete": self.full.dates - first - second - self.paired.dates,
                "reorder_only_dates": self.coverage["changed_dates"] - self.coverage["membership_changed_dates"],
                **{k: self.coverage[k] for k in ("changed_dates", "membership_changed_dates", "common_places")}}


def _uncertainty(total, deltas, incomplete_window):
    dates = total.full.dates
    missing = dates - total.paired.dates
    if incomplete_window or missing or dates > _MAX_DATES:
        reason = "incomplete_window" if incomplete_window else "missing_pair" if missing else "too_many_dates"
        interval = {"dates": dates, "missing": missing, "mean_excess": None, "confidence": 0.95,
                    "reason": reason, "blocks": None}
    else:
        interval = paired_uncertainty(deltas, [0.] * dates)
        if dates:
            # Keep the reported estimate exact until display even when
            # rounding the individual bootstrap inputs hides small offsets.
            delta = total.full.order["return"] - total.full.price["return"]
            interval["mean_excess"] = float(delta / dates)
    return {**interval, "method": "circular_moving_block_bootstrap", "minimum_dates": 80,
            "maximum_dates": _MAX_DATES}


class PairedOrders:
    """Keep annual totals and a bounded series of paired return differences for one scenario."""

    def __init__(self):
        self._years = {}
        self._deltas = []
        self._venue = self._last = None

    def add(self, day: date, price: list[str], order: list[str], outcomes: dict[str, dict]):
        _require(type(day) is date and (self._last is None or day > self._last),
                 "Expected strictly increasing signal dates")
        venue = _validate(self._venue, price, order, outcomes)
        if day.year not in self._years:
            self._years[day.year] = _Period()
        delta = self._years[day.year].add(price, order, outcomes)
        # Subtract before the one conversion to bootstrap input units. Never
        # close gaps by resampling a shorter series of successful fills.
        if self._deltas is not None:
            if delta is None or len(self._deltas) == _MAX_DATES:
                self._deltas = None
            else:
                self._deltas.append(float(delta))
        self._venue, self._last = venue, day

    def report(self, *, incomplete_window=False):
        """Describe submitted dates. Missing dates outside this stream preclude a full interval."""
        _require(type(incomplete_window) is bool, "Expected a boolean window coverage flag")
        # Merge sums and counts, never averages of differently sized years.
        total, years = _Period(), {}
        for year, period in self._years.items():
            total.merge(period)
            years[f"{year:04d}"] = period.report()
        positive = bool(years) and all(row[k]["positive_mean_net_cash"] is True
                                       for row in years.values() for k in ("order", "difference"))
        return {
            "overall": {**total.report(), "return_uncertainty": _uncertainty(total, self._deltas, incomplete_window)},
            "by_signal_year": years, "all_years_positive": positive,
            "limitations": [
                "Signal dates may overlap and share listings. These descriptive averages do not establish independence.",
                "Paired sales require every pick on both nonempty lists to have a confirmed sale.",
                "Block intervals use fractional returns and omit selection bias and repeated testing.",
                "Positive cash and differences in each observed year cannot authorize model promotion.",
            ],
        }
