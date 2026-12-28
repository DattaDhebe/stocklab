"""Compare isolated swing exits at one cost setting, with equal weight per signal date."""

from collections import Counter
from datetime import date
from fractions import Fraction
from math import isfinite

from .evidence import _require
from .horizon_account_metrics import _value
from .replay import _wilson

_STATES = ("reviewed", "no_review", "skipped", "unfilled", "unresolved")
_POLICIES = ("hold", "book", "learned")
_ESTIMATES = ("learned", "zero", "prior")
_FIELDS = {"annual_positive", "status", "hold_net", "book_net", "buy", "prediction", "prior", "early"}


def _validate(row):
    _require(isinstance(row, dict) and _FIELDS <= row.keys() and row["status"] in _STATES
             and type(row["annual_positive"]) is bool and type(row["early"]) is bool,
             "Invalid swing exit comparison")
    status = row["status"]
    hold, book, buy = row["hold_net"], row["book_net"], row["buy"]
    _require(all(x is None or type(x) is Fraction for x in (hold, book, buy))
             and (buy is None or buy > 0), "Expected exact settlement cash and positive turnover")
    prediction, prior = row["prediction"], row["prior"]
    _require(prediction is prior is None or status == "reviewed"
             and all(type(x) is float and isfinite(x) for x in (prediction, prior)),
             "Use matched finite forecasts on reviewed offers only")
    _require(not row["early"] or status == "reviewed" and book is not None, "Missing scheduled sale")
    if status == "reviewed":
        _require(buy is not None, "A review requires a purchase")
    elif status == "no_review":
        _require(buy is not None and hold is not None and hold == book, "Unreviewed sales must match")
    else:
        _require(hold is book is None and (status == "unresolved" or buy is None),
                 "An unavailable offer cannot carry settled proceeds")


def _day(rows):
    """Compute each date's two means separately before accumulating the period."""
    counts = Counter(signal_dates=int(bool(rows)), dates_without_offers=int(not rows), offers=len(rows))
    for row in rows:
        status = row["status"]
        counts[status] += 1
        counts["below_prior_peak"] += row.get("below_prior_peak", False)
        counts["missing_features"] += row.get("missing_features", False)
        if (past := row.get("hindsight")) is not None:
            counts["non_winners"] += 1
            counts["above_entry"] += past["above_entry"]
            counts["above_break_even"] += past["above_break_even"]
            counts["stopped"] += past["above_break_even"] and past["stopped"]
        if status not in ("reviewed", "no_review"):
            continue
        hold, book, buy = row["hold_net"], row["book_net"], row["buy"]
        prediction = row["prediction"]
        choose = prediction is not None and prediction > 0
        counts["supported"] += prediction is not None
        counts["book_choices"] += choose
        if hold is None or book is None:
            counts["unresolved_reviewed"] += 1
            counts["missing_opening"] += book is None
            counts["unresolved_holding"] += hold is None
            continue
        counts["paired"] += 1
        counts["reviewed_pairs"] += status == "reviewed"
        counts["book_early_sales"] += row["early"]
        counts["learned_early_sales"] += choose and row["early"]
        for name, cash in (("hold", hold), ("book", book), ("learned", book if choose else hold)):
            counts[name, "net"] += cash
            counts[name, "return"] += cash / buy
            counts[name, "wins"] += cash > 0
            counts[name, "losses"] += cash < 0
            if name != "hold":
                counts[name, "avoided_losses"] += hold < 0 <= cash
                counts[name, "missed_gains"] += hold > 0 >= cash
                if cash != hold:
                    side = "improved" if cash > hold else "deteriorated"
                    counts[name, side] += 1
                    counts[name, side + "_cash"] += abs(cash - hold)
        if prediction is not None:
            counts["scored"] += 1
            actual = (book - hold) / buy
            for name, estimate in (("learned", prediction), ("zero", 0), ("prior", row["prior"])):
                counts[name, "error"] += (Fraction(str(estimate)) - actual) ** 2
    incomplete = bool(counts["unresolved"] or counts["unresolved_reviewed"])
    counts["incomplete_dates"] = int(incomplete)
    counts["partial_dates"] = int(incomplete and bool(counts["paired"]))
    if counts["paired"]:
        counts["paired_dates"] = 1
        for name in _POLICIES:
            counts[name, "return"] /= counts["paired"]
    if counts["scored"]:
        counts["scored_dates"] = 1
        for name in _ESTIMATES:
            counts[name, "error"] /= counts["scored"]
    return counts


def _mean(total, n):
    return _value(Fraction(total) / n) if n else None


def _policy(c, name):
    n, wins, losses = c["paired"], c[name, "wins"], c[name, "losses"]
    return {
        "completed": n, "wins": wins, "losses": losses, "breakeven": n - wins - losses,
        "early_sales": c[name + "_early_sales"],
        "net_pnl": _value(c[name, "net"]) if n else None, "mean_net_pnl": _mean(c[name, "net"], n),
        "win_rate_pct": _mean(100 * wins, n), "wilson_95_pct": _wilson(wins, n),
        "equal_date_return": _mean(c[name, "return"], c["paired_dates"]),
    }


def _effects(c, name):
    """Cash differences are magnitudes. Sign reversals are a subset of these changes."""
    return {
        **{k: c[name, k] for k in ("avoided_losses", "missed_gains", "improved", "deteriorated")},
        **{k: _value(c[name, k]) if c["paired"] else None for k in ("improved_cash", "deteriorated_cash")},
    }


def _sample(c):
    gains = {k: c["learned", "return"] - c[k, "return"] for k in ("hold", "book")}
    checks = {
        "positive_mean_cash": c["learned", "net"] > 0 if c["paired"] else None,
        "no_fewer_wins": c["learned", "wins"] >= c["hold", "wins"] if c["paired"] else None,
        **{"higher_than_" + k: gain > 0 if c["paired"] else None for k, gain in gains.items()},
        **{"lower_mse_than_" + k: c["learned", "error"] < c[k, "error"] if c["scored"] else None
           for k in ("zero", "prior")},
        "no_unresolved_reviewed": c["unresolved_reviewed"] == 0 if c["reviewed"] else None,
        "early_sale": c["learned_early_sales"] > 0 if c["reviewed_pairs"] else None,
    }
    return {
        **{key: c[key] for key in ("offers", "signal_dates", "dates_without_offers", "incomplete_dates",
                                   "partial_dates", "paired", "paired_dates", "reviewed_pairs",
                                   "unresolved_reviewed", "missing_opening", "unresolved_holding",
                                   "supported", "book_choices", "scored", "scored_dates")},
        "statuses": {key: c[key] for key in _STATES},
        "below_prior_peak": c["below_prior_peak"], "missing_features": c["missing_features"],
        "hindsight": {k: c[k] for k in ("non_winners", "above_entry", "above_break_even", "stopped")},
        "policies": {name: _policy(c, name) for name in _POLICIES},
        "effects": {name: _effects(c, name) for name in ("book", "learned")},
        **{"learned_minus_" + k: _mean(gain, c["paired_dates"]) for k, gain in gains.items()},
        "mse": {k: _mean(c[k, "error"], c["scored_dates"]) for k in _ESTIMATES},
        "checks": checks,
    }


class ExitMetrics:
    """One original date per batch. Missing signal years never move the evaluation boundary."""

    def __init__(self, first_year: int | None):
        _require(first_year is None or type(first_year) is int and 1 <= first_year <= 9999,
                 "Expected the first planned signal year")
        self._first, self._last = first_year, None
        self._years = {}

    def add(self, day: date, rows: list[dict]):
        _require(type(day) is date and self._first is not None and day.year >= self._first
                 and (self._last is None or day > self._last), "Expected increasing original signal dates")
        _require(type(rows) is list and len(rows) <= 3, "Expected the original top three offers")
        for row in rows:
            _validate(row)
        all_rows = _day(rows)
        accepted = _day([r for r in rows if r["annual_positive"]])
        if day.year not in self._years:
            self._years[day.year] = {"all": Counter(), "annual_positive": Counter()}
        self._years[day.year]["all"].update(all_rows)
        self._years[day.year]["annual_positive"].update(accepted)
        self._last = day

    def _period(self, years):
        result = {}
        for group in ("all", "annual_positive"):
            counts = Counter()
            for year in years:
                if year in self._years:
                    counts.update(self._years[year][group])
            result[group] = _sample(counts)
        return result

    def report(self):
        first = self._first or 0
        return {
            "all": self._period(self._years), "earlier": self._period([first]),
            "main": self._period(range(first + 1, first + 4)), "follow_up": self._period([first + 4]),
            "by_signal_year": {str(y): self._period([y]) for y in self._years},
        }
