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
_EXTRA = {"net": set(), "archive": {"charges"}, "execution": {"charges", "settled_income"}}


def _validate(venue, price, order, outcomes, basis):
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
        _require(type(row) is dict and type(row.get("status")) is str,
                 "Expected one normalized paper outcome")
        extras = _EXTRA[basis] if row["status"] == "completed" else set()
        _require(row.keys() == {"status", "net", "principal"} | extras
                 and all(type(row[k]) is Fraction and row[k] >= 0 for k in extras),
                 "Expected exact nonnegative amounts matching the sale basis")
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
    # A missing receipt blocks the date mean. It cannot erase other
    # confirmed receipts or change a fee into a price movement.
    sales = [outcomes[k] for k in names if outcomes[k]["status"] == "completed"]
    for row in sales:
        net = row["net"]
        totals.update(booked=net, wins=int(net > 0), losses=int(net < 0),
                      gains=max(net, _ZERO), loss_amount=max(-net, _ZERO))
        if "charges" in row:
            totals["charges"] += row["charges"]
        if "settled_income" in row:
            totals["income"] += row["settled_income"]
            totals["rises"] += int(net + row["charges"] > row["settled_income"])
    if not totals["unresolved"]:
        net = totals["booked"]
        totals.update(cash_dates=1, cash=net)
        if n and n == len(names):
            totals["return_dates"] = 1
            totals["return"] = sum(r["net"] / r["principal"] for r in sales) / n
            totals["principal_weighted_return"] = net / sum(r["principal"] for r in sales)
            totals["win"] = Fraction(totals["wins"], n)
    return totals


def _cash_difference(price, order, outcomes):
    # A shared listing has the very same outcome on both lists, even if
    # unresolved. Cancel it before testing the remaining cash flows.
    net = _ZERO
    totals = Counter(shared_unknown=sum(outcomes[k]["status"] == "unresolved" for k in price & order))
    for ticker in price ^ order:
        row = outcomes[ticker]
        if row["status"] == "unresolved":
            return totals
        if row["status"] == "completed":
            net += row["net"] if ticker in order else -row["net"]
    totals.update(cash_dates=1, cash=net)
    return totals


def _amount(value):
    return int(value) if value.denominator == 1 else float(value)


def _floor(known, unknown):
    # A missing subtotal equal to this value only breaks even. Keep the
    # exact signed threshold even when its decimal approximation rounds.
    return {"unknown_cash_floor": _amount(-known) if unknown else None,
            "unknown_cash_floor_exact": str(-known) if unknown else None}


def _bounds(count, possible, unknown):
    if not possible or count is None:
        return None
    return [100 * count / possible, 100 * (count + unknown) / possible]


def _vs_80(count, possible, unknown):
    """Compare the observed cohort's bounds to four fifths without display rounding."""
    if not possible or count is None:
        return None
    if 5 * (count + unknown) < 4 * possible:
        return "upper_below_80"
    if 5 * count >= 4 * possible:
        return "lower_at_least_80"
    return "depends_on_missing"


def _observed(totals, basis):
    n, u, wins = (totals[k] for k in ("completed", "unresolved", "wins"))
    net = totals["booked"]
    rises = totals["rises"] if basis == "execution" else None
    return {
        "sales": n, "unknown": u, "possible_sales": n + u,
        "wins": wins, "losses": totals["losses"], "break_even": n - wins - totals["losses"],
        "win_pct": 100 * wins / n if n else None, "win_bounds_pct": _bounds(wins, n + u, u),
        "win_bound_vs_80": _vs_80(wins, n + u, u),
        "rises": rises, "rise_pct": 100 * rises / n if n and rises is not None else None,
        "rise_bounds_pct": _bounds(rises, n + u, u),
        "rise_bound_vs_80": _vs_80(rises, n + u, u),
        "net_cash": _amount(net), "mean_net_cash": float(net / n) if n else None,
        "charges": _amount(totals["charges"]) if basis != "net" else None,
        "pre_fee_cash": _amount(net + totals["charges"]) if basis != "net" else None,
        "settled_income": _amount(totals["income"]) if basis == "execution" else None,
        "gains": _amount(totals["gains"]), "loss_amount": _amount(totals["loss_amount"]),
        "profit_factor": float(totals["gains"] / totals["loss_amount"]) if totals["loss_amount"] else None,
        **_floor(net, u),
    }


def _sensitivity(first, second, shared):
    left, right = first["unresolved"] - shared, second["unresolved"] - shared
    cash, wins = second["booked"] - first["booked"], second["wins"] - first["wins"]
    return {"shared_unknown": shared, "first_only_unknown": left, "second_only_unknown": right,
            "known_win_gap": wins, "win_gap_bounds": [wins - left, wins + right],
            "known_cash_gap": _amount(cash), **_floor(cash, left + right)}


def _cash(totals, dates):
    known = dates and totals["cash_dates"] == dates
    return {"cash_dates": totals["cash_dates"],
            "mean_net_cash": float(totals["cash"] / dates) if known else None,
            "positive_mean_net_cash": totals["cash"] > 0 if known else None}


def _arm_report(totals, dates, basis):
    known = dates and totals["return_dates"] == dates
    return {**{k: totals[k] for k in _COVERAGE}, **_cash(totals, dates),
            "observed": _observed(totals, basis),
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

    def report(self, basis):
        n = self.dates
        known = n and self.price["return_dates"] == self.order["return_dates"] == n
        rates = {f"mean_{k}_pp": float(100 * (self.order[k] - self.price[k]) / n) if known else None
                 for k in _RATES}
        gap = _sensitivity(self.price, self.order, self.difference["shared_unknown"])
        return {"dates": n, "price": _arm_report(self.price, n, basis), "order": _arm_report(self.order, n, basis),
                "difference": {**_cash(self.difference, n), **rates, "sensitivity": gap}}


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

    def report(self, basis):
        first = self.full.price["return_dates"] - self.paired.dates
        second = self.full.order["return_dates"] - self.paired.dates
        return {**self.full.report(basis), "paired_sales": self.paired.report(basis),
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

    def __init__(self, *, basis="net"):
        _require(type(basis) is str and basis in _EXTRA, "Unknown paired outcome basis")
        self._basis = basis
        self._years = {}
        self._deltas = []
        self._venue = self._last = None

    def add(self, day: date, price: list[str], order: list[str], outcomes: dict[str, dict]):
        _require(type(day) is date and (self._last is None or day > self._last),
                 "Expected strictly increasing signal dates")
        venue = _validate(self._venue, price, order, outcomes, self._basis)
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
            years[f"{year:04d}"] = period.report(self._basis)
        positive = bool(years) and all(row[k]["positive_mean_net_cash"] is True
                                       for row in years.values() for k in ("order", "difference"))
        return {
            "overall": {**total.report(self._basis),
                        "return_uncertainty": _uncertainty(total, self._deltas, incomplete_window)},
            "by_signal_year": years, "all_years_positive": positive,
            "limitations": [
                "Signal dates may overlap and share listings. These descriptive averages do not establish independence.",
                "Paired sales require every pick on both nonempty lists to have a confirmed sale.",
                "Observed totals count individual confirmed sales. Bounds vary missing outcomes on submitted dates.",
                "The 80% comparison describes the observed cohort only. It cannot establish predictive accuracy.",
                "Cash floors require strictly more than the signed threshold. No missing proceeds are assumed.",
                "Block intervals use fractional returns and omit selection bias and repeated testing.",
                "Positive cash and differences in each observed year cannot authorize model promotion.",
            ],
        }
