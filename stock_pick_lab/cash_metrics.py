"""Paired cash forecast errors and frozen shortlist outcomes by signal date."""

from collections import Counter
from datetime import date
from decimal import Decimal
from fractions import Fraction
from typing import NamedTuple

from .arithmetic import research_arithmetic
from .evidence import _require
from .horizon_account_metrics import _amount, _value
from .replay import _pct, _wilson
from .validation import paired_uncertainty

_CONTROLS = ("zero", "mean", "conditional", "direct")
_STATES = ("unallocated", "unfilled", "unresolved", "completed")
_LABEL = {"ticker", "status", "net"}
_ORDER = _LABEL | {"rank", "quantity", "forecasts", "selected"}
_SCORED = ("completed", "unfilled")
_SUPPORT = ("positive_quantity", "scored", "scored_dates", "multi_order_dates", "missing_forecast", "missing_outcome")
_ERRORS = ("date_rmse", "level_rmse", "within_date_rmse")


class _Order(NamedTuple):
    rank: int | None
    status: str
    cash: Fraction | None
    forecasts: dict | None
    selected: dict | None


def check_cash_fields(row, *, compact=False):
    """A second execution state cannot turn a pending order into zero cash or a sale."""
    _require(isinstance(row, dict) and (row.keys() == _ORDER or compact and row.keys() == _LABEL),
             "Incomplete or disputed cash order")


def _orders(rows, challenger):
    """Validate a complete date before updating either the pool or the lists."""
    _require(type(rows) is list, "Supply a list of dated orders")
    tickers, ranks = set(), set()
    models, lists = {*_CONTROLS, challenger}, {"direct", challenger}
    for row in rows:
        check_cash_fields(row)
        ticker, rank = row["ticker"], row["rank"]
        _require(type(ticker) is str and ticker.strip() and ticker not in tickers,
                 "Invalid or duplicate cash order")
        tickers.add(ticker)
        if rank is not None:
            _require(type(rank) is int and 1 <= rank <= 3 and rank not in ranks, "Invalid original rank")
            ranks.add(rank)
        count, status = row["quantity"], row["status"]
        _require(type(count) is int and count >= 0 and status in _STATES
                 and (count == 0) == (status == "unallocated"), "Invalid cash order disposition")
        cash = None if status == "unresolved" else Fraction()
        if status == "completed":
            cash = _amount(row["net"])
        else:
            _require(row["net"] is None, "Only completed sales carry cash amounts")
        scores, selected = row["forecasts"], row["selected"]
        if scores is not None:
            _require(count and isinstance(scores, dict) and scores.keys() == models,
                     "Incomplete or unsized cash forecasts")
            scores = {name: _amount(value) for name, value in scores.items()}
            _require(scores["zero"] == 0, "Invalid zero cash control")
        if selected is not None:
            _require(isinstance(selected, dict) and selected.keys() == lists
                     and all(type(flag) is bool for flag in selected.values())
                     and (rank is not None or not any(selected.values())), "Invalid frozen cash shortlist")
        yield _Order(rank, status, cash, scores, selected)


@research_arithmetic()
def _rmse(squared, n):
    if not n:
        return None
    # Take the root before conversion to avoid overflowing on the squared amount.
    return _value((Decimal(squared.numerator) / (squared.denominator * n)).sqrt())


def error_summary(scores):
    """Keep the denominators next to the date-weighted errors for every model."""
    return {**{key: scores[key] for key in _SUPPORT},
            **{key: {name: values[key] for name, values in scores["models"].items()} for key in _ERRORS}}


class _Scores:
    def __init__(self, challenger):
        self.challenger = challenger
        self.counts = Counter()
        self.bias = Counter()
        self.squared = Counter()
        self.date_mse = Counter()
        self.level_mse = Counter()
        self.within_mse = Counter()
        self.scored = Counter()
        self.contributions = Counter()

    def add(self, orders):
        n, sums, squares, change = 0, Counter(), Counter(), Counter()
        for order in orders:
            self.counts["orders"] += 1
            self.counts[order.status] += 1
            if order.status == "unallocated":
                continue
            self.counts["positive_quantity"] += 1
            self.counts["missing_forecast"] += order.forecasts is None
            self.counts["missing_outcome"] += order.cash is None
            if order.forecasts is None or order.cash is None:
                continue
            n += 1
            self.scored[order.status] += 1
            for name, forecast in order.forecasts.items():
                error = forecast - order.cash
                squared = error * error
                sums[name] += error
                self.bias[name] += error
                squares[name] += squared
                if name == self.challenger:
                    change[order.status] += squared
                elif name == "direct":
                    change[order.status] -= squared
        if n:
            self.counts["scored"] += n
            self.counts["scored_dates"] += 1
            self.counts["multi_order_dates"] += n > 1
            # Use all scored orders that day, including the other disposition.
            for state, difference in change.items():
                self.contributions[state] += difference / n
            for name, squared in squares.items():
                # The mean squared deviation is E[e²] - E[e]². Subtract
                # exact fractions before any rounding. A singleton contributes
                # zero deviation but keeps its full date weight in both terms.
                level = (sums[name] / n) ** 2
                self.level_mse[name] += level
                self.within_mse[name] += squared / n - level
                self.squared[name] += squared
                self.date_mse[name] += squared / n

    def report(self):
        n, dates = self.counts["scored"], self.counts["scored_dates"]
        models = (*_CONTROLS, self.challenger)
        _require(all(0 <= self.level_mse[k] <= self.date_mse[k] == self.level_mse[k] + self.within_mse[k]
                     for k in models), "Inconsistent daily cash errors")
        parts = {k: self.contributions[k] for k in _SCORED}
        total = self.date_mse[self.challenger] - self.date_mse["direct"]
        _require(sum(parts.values()) == total and sum(self.scored[k] for k in _SCORED) == n
                 and all(0 <= self.scored[k] <= self.counts[k] for k in _SCORED),
                 "Inconsistent paired cash error contributions")
        change = {k: _value(value / dates) if dates else None for k, value in {**parts, "total": total}.items()}
        change["scored"] = {k: self.scored[k] for k in _SCORED}
        keys = ("orders", *_STATES, *_SUPPORT)
        return {**{key: self.counts[key] for key in keys},
                "mse_change": change,
                "models": {name: {"date_rmse": _rmse(self.date_mse[name], dates),
                                  "level_rmse": _rmse(self.level_mse[name], dates),
                                  "within_date_rmse": _rmse(self.within_mse[name], dates),
                                  "order_rmse": _rmse(self.squared[name], n),
                                  "bias": _value(self.bias[name] / n) if n else None}
                           for name in models}}


class _List:
    def __init__(self):
        self.counts = Counter()
        self.profits = self.losses = Fraction()

    def add(self, name, orders):
        active = False
        for order in orders:
            if order.selected is None:
                self.counts["unknown_selection"] += 1
            elif order.selected[name]:
                self.counts["selected"] += 1
                self.counts[order.status] += 1
                active |= order.status != "unallocated"
                if order.status == "completed":
                    self.counts["wins"] += order.cash > 0
                    if order.cash > 0:
                        self.profits += order.cash
                    else:
                        self.losses -= order.cash
        self.counts["active_dates"] += active

    def known(self):
        return not (self.counts["unknown_selection"] or self.counts["unresolved"])

    def report(self, dates, incomplete):
        n, wins = self.counts["completed"], self.counts["wins"]
        known = dates and not incomplete and self.known()
        net = self.profits - self.losses
        keys = ("selected", "unknown_selection", "active_dates", *_STATES, "wins")
        sales = {"completed": n, "wins": wins,
                 "net_cash": _value(net) if n else None,
                 "expectancy": _value(net / n) if n else None,
                 "profit_factor": _value(self.profits / self.losses) if self.losses else None,
                 "win_rate_pct": _pct(wins / n) if n else None,
                 "wilson_95_pct": _wilson(wins, n)}
        return {**{key: self.counts[key] for key in keys}, "observed_sales": sales,
                "net_cash": _value(net) if known else None,
                "cash_per_date": _value(net / dates) if known else None,
                **{k: sales[k] if known else None
                   for k in ("expectancy", "profit_factor", "win_rate_pct", "wilson_95_pct")}}


class _Changes:
    """Partition original selections and reconcile each list before rounding."""

    def __init__(self, challenger):
        self.challenger = challenger
        self.counts = Counter()
        self.states = {k: Counter() for k in ("added", "removed", "shared")}
        self.cash = {k: Fraction() for k in self.states}

    def add(self, orders):
        difference, changed, known = Fraction(), False, True
        for row in orders:
            if row.selected is None:
                self.counts["unknown_selection"] += 1
                known = False
                continue
            sign = row.selected[self.challenger] - row.selected["direct"]
            if not sign and not row.selected["direct"]:
                self.counts["neither"] += 1
                continue
            side = "added" if sign > 0 else "removed" if sign < 0 else "shared"
            self.states[side][row.status] += 1
            if row.cash is not None:
                self.cash[side] += row.cash
            if not sign:
                # A shared unknown cancels in this difference only.
                continue
            changed = True
            if row.cash is None:
                known = False
            else:
                difference += sign * row.cash
        self.counts["changed_dates"] += changed
        if not known:
            self.counts["unknown_cash_dates"] += 1
            return None
        if changed:
            key = "better_dates" if difference > 0 else "worse_dates" if difference < 0 else "unchanged_cash_dates"
            self.counts[key] += 1
        return difference

    def reconcile(self, lists, orders, differences):
        shared = self.states["shared"]
        unknown = self.counts["unknown_selection"]
        _require(sum(bucket.total() for bucket in self.states.values()) + unknown + self.counts["neither"] == orders,
                 "Cash selection groups do not cover the shortlist")
        for name, side in (("direct", "removed"), (self.challenger, "added")):
            arm, changed = lists[name], self.states[side]
            _require(arm.counts["selected"] == shared.total() + changed.total()
                     and arm.counts["unknown_selection"] == unknown
                     and all(arm.counts[k] == shared[k] + changed[k] for k in _STATES)
                     and arm.profits - arm.losses == self.cash["shared"] + self.cash[side],
                     "Cash selections differ from their shared and changed orders")
        _require(self.counts["unknown_cash_dates"] == differences.count(None)
                 and (None in differences or sum(differences) == self.cash["added"] - self.cash["removed"]),
                 "Inconsistent paired cash differences")

    def report(self, incomplete):
        keys = ("neither", "unknown_selection", "changed_dates", "better_dates", "worse_dates",
                "unchanged_cash_dates", "unknown_cash_dates")
        result = {k: self.counts[k] for k in keys}
        result["both"] = self.states["shared"].total()
        for side, counts in self.states.items():
            available = not (incomplete or result["unknown_selection"] or counts["unresolved"])
            result[side] = {**{k: counts[k] for k in _STATES}, "orders": counts.total(),
                            "observed_net_cash": _value(self.cash[side]) if counts["completed"] else None,
                            "net_cash": _value(self.cash[side]) if available else None}
        return result


class CashMetrics:
    """Compare one mature cross section at a time. Orders can overlap across dates."""

    def __init__(self, challenger: str = "participation"):
        _require(type(challenger) is str and challenger in ("participation", "two_stage"),
                 "Expected a participation or two-stage cash comparison")
        self._challenger = challenger
        self.first = self.last = None
        self._pool, self._top = _Scores(challenger), _Scores(challenger)
        self._lists = {name: _List() for name in ("direct", challenger)}
        self._index = Fraction()
        self._available = 0
        self._changes = _Changes(challenger)
        self._differences = []

    def add(self, day: date, rows: list[dict], benchmark: float | None) -> None:
        """Retain the normal-cost selections even when evaluating stressed cash."""
        _require(type(day) is date and (self.last is None or day > self.last), "Expected ordered cash dates")
        orders = list(_orders(rows, self._challenger))
        if benchmark is not None:
            _require(type(benchmark) in (int, float), "Expected a fractional benchmark return")
            _value(benchmark)
            self._index += Fraction(str(benchmark))
            self._available += 1
        self.first = self.first or day
        self.last = day
        self._pool.add(orders)
        original = [row for row in orders if row.rank is not None]
        self._top.add(original)
        for name, arm in self._lists.items():
            arm.add(name, original)
        self._differences.append(self._changes.add(original))

    def _checks(self, incomplete):
        """Compute the decision and its explanation from the same unrounded amounts."""
        _require(type(incomplete) is bool, "Expected a cash coverage flag")
        counts = self._top.counts
        model = self._lists[self._challenger]
        missing = []
        if incomplete:
            missing.append("incomplete_schedule")
        if not self._differences:
            missing.append("no_mature_dates")
        if not counts["scored"]:
            missing.append("no_paired_scores")
        missing.extend(k for k in ("missing_forecast", "missing_outcome") if counts[k])
        for name, arm in self._lists.items():
            if not arm.known():
                missing.append("unknown_" + name + "_cash")
            if not arm.counts["active_dates"]:
                missing.append("inactive_" + name)
        if not model.losses:
            missing.append("undefined_profit_factor")
        mse = self._top.date_mse
        lower = {k: mse[self._challenger] < mse[k] if counts["scored"] else None for k in _CONTROLS}
        paired = self._differences and not incomplete and None not in self._differences
        return {"missing": missing, "lower_date_rmse": lower,
                "positive_difference": sum(self._differences) > 0 if paired else None,
                "positive_net_cash": model.profits > model.losses
                if self._differences and model.known() and not incomplete else None,
                "observed_positive_expectancy": model.profits > model.losses if model.counts["completed"] else None,
                "observed_profit_factor_above_1_5": 2 * model.profits > 3 * model.losses if model.losses else None}

    def passed(self, incomplete: bool = False) -> bool | None:
        checks = self._checks(incomplete)
        if checks["missing"]:
            return None
        return all(checks["lower_date_rmse"].values()) and all(
            checks[k] for k in ("positive_difference", "positive_net_cash",
                                "observed_positive_expectancy", "observed_profit_factor_above_1_5"))

    def report(self, incomplete: bool = False) -> dict:
        self._changes.reconcile(self._lists, self._top.counts["orders"], self._differences)
        passed = self.passed(incomplete)
        dates = len(self._differences)
        differences = [None if x is None else _value(x) for x in self._differences]
        matched = dates - differences.count(None)
        net = sum(self._differences) if dates and dates == matched and not incomplete else None
        benchmark = self._available and self._available == dates and not incomplete
        return {
            "dates": dates, "first_date": str(self.first) if dates else None,
            "last_date": str(self.last) if dates else None, "incomplete": incomplete,
            "top_3": self._top.report(), "full_pool": self._pool.report(),
            **{name: arm.report(dates, incomplete) for name, arm in self._lists.items()},
            "changes": self._changes.report(incomplete or not dates),
            "difference": {"shared_unresolved": self._changes.states["shared"]["unresolved"], "matched_dates": matched,
                           "net_cash": _value(net) if net is not None else None,
                           "cash_per_date": _value(net / dates) if net is not None else None,
                           "uncertainty": None if incomplete else paired_uncertainty(differences, [0.] * dates)},
            "benchmark": {"available": self._available, "missing": dates - self._available,
                          "mean_return_pct": _value(100 * self._index / dates) if benchmark else None},
            "checks": self._checks(incomplete), "passed": passed,
        }
