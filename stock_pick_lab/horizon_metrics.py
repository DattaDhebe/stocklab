"""Descriptive statistics for complete, independent historical observation windows."""

import re
from dataclasses import dataclass
from decimal import Decimal, localcontext
from math import isfinite
from sys import float_info

from .arithmetic import research_arithmetic
from .data import _identity
from .evidence import _day, _label, _require
from .replay import _wilson
from .sale_integrity import _OFFER, check_incomplete, check_receipt
from .score_ordering import ordering

_HALF = Decimal("0.5")
_OUTCOMES = ("net_pnl", "net_return", "gross_return", "sale_rise", "win")
_COMPACT = {"status", "reason", "day", *_OFFER, *_OUTCOMES}
_BOOKED = {"status", "reason", "day", *_OFFER, "entry_day", "entry", "exit", "quantity", "exit_quantity",
           "sale_rise", "net_pnl", "net_return", "gross_pnl", "charges", "repriced"}


def _check_identity(sale):
    if "ticker" in sale or "issuer" in sale:
        ticker, issuer = sale.get("ticker"), sale.get("issuer")
        _require(type(ticker) is str and ticker.count(":") == 1 and type(issuer) is str, "Missing sale identity")
        venue, symbol = _identity(*ticker.split(":"))
        _require(ticker == f"{venue}:{symbol}" and venue != "INDEX", "Invalid sale listing")
        _label(issuer)
    if "rank" in sale:
        _require(type(sale["rank"]) is int and 1 <= sale["rank"] <= 3, "Invalid sale rank")
    if "signal_date" in sale:
        _require(type(sale["signal_date"]) is str, "Invalid sale signal date")
        signal = _day(sale["signal_date"])
        if "day" in sale and sale.get("status") == "completed":
            _require(type(sale["day"]) is str and signal < _day(sale["day"]), "Sale predates its signal")


def _complete_coverage(original):
    _require(isinstance(original, dict) and isinstance(original.get("coverage"), dict)
             and type(original["coverage"].get("complete")) is bool, "Missing original coverage")
    audit = original["coverage"]
    _require(not audit["complete"] or all(audit.get(k) is None for k in ("reason", "first_gap")),
             "Complete coverage contradicts an interruption")
    return audit["complete"]


def _check_offer_dates(row, signal, terminal=None):
    # A refusal is possible on the signal date. Purchases and sales require a later session.
    end = terminal
    if "day" in row:
        _require(type(row["day"]) is str, "Expected a session date")
        end = _day(row["day"])
        _require(signal <= end and (end != signal or row.get("status") != "completed")
                 and (terminal is None or end <= terminal), "Disposition outside the forecast window")
    if row.get("entry_day") is not None:
        _require(type(row["entry_day"]) is str, "Expected an entry date")
        entry = _day(row["entry_day"])
        _require(signal < entry and (end is None or entry <= end), "Entry outside the forecast window")


def _check_offer_window(outcomes, signal, terminal=None):
    """Bind supplied identities and dates before consuming either cost case."""
    identity = {"signal_date": signal.isoformat()}
    for cost in ("normal", "doubled"):
        if cost not in outcomes:
            continue
        row = outcomes[cost]
        _require(isinstance(row, dict), "Expected an original sale status")
        if _OFFER.intersection(row):
            _check_identity(row)
            for key in _OFFER.intersection(row):
                _require(identity.setdefault(key, row[key]) == row[key], "Mismatched original offers")
        _check_offer_dates(row, signal, terminal)


def _check_exit(sale, *, funded=False):
    """Require a simulator exit, including the last execution attempt when supplied."""
    reason = sale.get("reason")
    _require(sale.get("status", "completed" if funded else None) == "completed" and type(reason) is str
             and (reason in ("target", "stop", "target_retry", "time")
                  or funded and reason in ("issuer_notice_exit", "review_exit")),
             "Invalid exit reason for completed sale")
    # A compact observation has no instruction or execution metadata.
    # Never ignore a competing status or a partial simulator trail.
    if not sale.keys() <= (_BOOKED if funded else _COMPACT):
        check_receipt(sale, funded=funded)
    elif funded:
        if "exit_quantity" in sale:
            _require(type(sale["exit_quantity"]) is int and sale["exit_quantity"] > 0, "Invalid exit quantity")
    else:
        _check_identity(sale)
        # Label-only training batches omit cash. If cash is supplied,
        # validate it before a walk-forward fit can read the binary grade.
        _require(type(sale.get("sale_rise")) is bool and ("win" not in sale or type(sale["win"]) is bool),
                 "Missing or invalid sale grade")
        if "net_pnl" in sale or "net_return" in sale:
            pnl, change = _number(sale.get("net_pnl")), _number(sale.get("net_return"))
            _require(sale.get("win") is (pnl > 0) and (pnl > 0) == (change > 0) and (pnl < 0) == (change < 0)
                     and change >= -1, "Inconsistent economic grade")
        if sale.get("gross_return") is not None:
            gross = _number(sale["gross_return"])
            _require(gross >= -1 and sale.get("sale_rise") is (gross > 0), "Inconsistent price direction")


def _number(value):
    _require(type(value) in (float, int) and -float_info.max <= value <= float_info.max,
             "Expected a finite number")
    return Decimal(str(value))


def _net_pnl(sale):
    """Read booked cash after _check_exit. Compact observations carry only a numeric P&L."""
    if "sale_labels" in sale:
        return Decimal(sale["sale_labels"]["economic"]["net_pnl"])
    return _number(sale.get("net_pnl"))


def _ratio(total, count):
    if not count:
        return None
    value = float(Decimal(total) / count)
    _require(isfinite(value), "Horizon metric outside numeric range")
    return value


def _probability(value):
    p = _number(value)
    _require(0 <= p <= 1, "Expected a probability in [0, 1]")
    return p


def _estimate(row, target):
    key = target + "_probability"
    value, exact = row.get(key), row.get(key + "_exact")
    if value is None and exact is None:
        return None
    p = _probability(value)
    if exact is None:
        return p
    # estimate() emits fixed-point text. A displayed 0.5 can be a negative call.
    _require(isinstance(exact, str) and re.fullmatch(r"-?[01](?:\.[0-9]{1,1300})?", exact),
             "Invalid exact forecast probability")
    probability = Decimal(exact)
    _require(0 <= probability <= 1 and float(probability) == value, "Inconsistent forecast probability")
    return probability


def _prediction(forecast, target):
    """Validate supplied terms even when the offer never became a position."""
    probability = _estimate(forecast, target)
    prior = forecast.get(target + "_prior")
    if probability is None:
        if prior is not None:
            _probability(prior)
        return None
    return probability, _probability(prior)


def _advantage_bounds(margin, scored, unresolved, disagreements):
    """Both rules receive the same label, or neither receives a grade."""
    if not scored and not unresolved:
        return None
    # For an extreme, every disagreement can move the margin by one in
    # the desired direction. Agreements can only dilute it towards zero.
    values = [_ratio(100 * (margin + swing), n)
              for swing in (-disagreements, disagreements)
              for n in (scored + disagreements, scored + unresolved) if n]
    return [min(values), max(values)]


def _positive_bounds(hits, calls, actual, positive, negative):
    """Bound ratios only over resolutions where their denominator exists."""
    precision = recall = None
    if calls + positive:
        precision = [_ratio(hits, calls + positive), _ratio(hits + positive, calls + positive)]
    if actual + positive + negative:
        # With no known positive outcomes, if only positive calls remain
        # then any possible positive is a hit. Only negative calls implies zero.
        recall = [_ratio(hits, actual + negative) if actual + negative else 1.,
                  _ratio(hits + positive, actual + positive) if actual + positive else 0.]
    return precision, recall


@dataclass
class _Forecast:
    scored: int = 0
    unresolved: int = 0
    unresolved_calls: int = 0
    unresolved_disagreements: int = 0
    correct: int = 0
    positives: int = 0
    calls: int = 0
    hits: int = 0
    prior_correct: int = 0
    error: Decimal = Decimal(0)
    prior_error: Decimal = Decimal(0)

    def add(self, prediction, actual):
        if prediction is None:
            return
        probability, prior = prediction
        call = probability >= _HALF
        if actual is None:
            self.unresolved += 1
            self.unresolved_calls += call
            self.unresolved_disagreements += call != (prior >= _HALF)
            return
        self.scored += 1
        self.correct += call == actual
        self.positives += actual
        self.calls += call
        self.hits += call and actual
        self.prior_correct += (prior >= _HALF) == actual
        self.error += (probability - int(actual)) ** 2
        self.prior_error += (prior - int(actual)) ** 2

    def report(self, completed, unresolved):
        total = self.scored + self.unresolved
        negative = self.scored - self.positives
        margin = self.correct - negative
        prior_margin = self.correct - self.prior_correct
        precision, recall = _positive_bounds(self.hits, self.calls, self.positives, self.unresolved_calls,
                                              self.unresolved - self.unresolved_calls)

        def bounds(correct):
            # Worst and best cases if all unresolved predictions were settled.
            if total:
                return [_ratio(100 * correct, total), _ratio(100 * (correct + self.unresolved), total)]
            return None

        return {
            "scored": self.scored, "abstained": completed - self.scored,
            "predictions": total, "unresolved_predictions": self.unresolved,
            "unresolved_abstentions": unresolved - self.unresolved,
            "correct": self.correct, "accuracy_pct": _ratio(100 * self.correct, self.scored),
            "accuracy_bounds_pct": bounds(self.correct),
            "actual_positives": self.positives, "positive_calls": self.calls, "correct_positive_calls": self.hits,
            "precision": _ratio(self.hits, self.calls), "recall": _ratio(self.hits, self.positives),
            "precision_bounds": precision, "recall_bounds": recall,
            "brier": _ratio(self.error, self.scored), "prior_brier": _ratio(self.prior_error, self.scored),
            "prior_correct": self.prior_correct, "prior_accuracy_pct": _ratio(100 * self.prior_correct, self.scored),
            "prior_accuracy_bounds_pct": bounds(self.prior_correct),
            "always_negative_correct": negative, "always_negative_accuracy_pct": _ratio(100 * negative, self.scored),
            "always_negative_accuracy_bounds_pct": bounds(negative),
            "always_negative_brier": _ratio(self.positives, self.scored),
            "unresolved_positive_calls": self.unresolved_calls,
            "paired_advantage_pp": _ratio(100 * margin, self.scored),
            "paired_advantage_bounds_pp": _advantage_bounds(margin, self.scored, self.unresolved, self.unresolved_calls),
            "unresolved_prior_disagreements": self.unresolved_disagreements,
            "advantage_over_prior_pp": _ratio(100 * prior_margin, self.scored),
            "advantage_over_prior_bounds_pp": _advantage_bounds(prior_margin, self.scored, self.unresolved,
                                                                  self.unresolved_disagreements),
        }


@dataclass
class _Gross:
    """Pair gross price returns with both estimates. Bias is forecast minus observed in percentage points."""

    matched: int = 0
    expected: Decimal = Decimal(0)
    actual: Decimal = Decimal(0)
    prior: Decimal = Decimal(0)
    squared: Decimal = Decimal(0)
    prior_squared: Decimal = Decimal(0)

    def add(self, forecast, sale):
        values = forecast.get("expected_gross"), sale.get("gross_return"), forecast.get("gross_prior")
        if any(value is None for value in values):
            return
        expected, actual, prior = (100 * _number(value) for value in values)
        _require(min(expected, actual, prior) >= -100, "Invalid gross price return")
        self.matched += 1
        self.expected += expected
        self.actual += actual
        self.prior += prior
        self.squared += (expected - actual) ** 2
        self.prior_squared += (prior - actual) ** 2

    def report(self, completed):
        n = self.matched
        return {
            "matched": n, "unmatched": completed - n,
            "mean_expected_pct": _ratio(self.expected, n), "mean_actual_pct": _ratio(self.actual, n),
            "mean_prior_pct": _ratio(self.prior, n),
            "bias_pp": _ratio(self.expected - self.actual, n), "prior_bias_pp": _ratio(self.prior - self.actual, n),
            "mse_pp2": _ratio(self.squared, n), "prior_mse_pp2": _ratio(self.prior_squared, n),
        }


@research_arithmetic()
def summarize(observations) -> dict:
    """Count every supplied status. Score only completed sales on complete paths.

    Each observation supplies a frozen estimate with priors, a replayed sale
    and a benchmark return fraction or None. Sales can overlap and each has
    its own budget. These averages do not represent a funded account.
    """
    states = dict.fromkeys(("completed", "unfilled", "skipped", "unresolved"), 0)
    profit, sale_rise, gross = _Forecast(), _Forecast(), _Gross()
    cash_scores, rise_scores, transfer = [], [], []
    wins = losses = rises = matched = outperformed = 0
    gains = lost = returns = paired = benchmark = Decimal(0)
    win_returns = loss_returns = Decimal(0)
    for forecast, sale, reference in observations:
        _require(isinstance(sale, dict) and isinstance(forecast, dict), "Expected a forecast and sale")
        status = sale.get("status")
        _require(isinstance(status, str) and status in states, "Invalid sale status")
        _require(all(type(forecast[k]) is type(sale[k]) and forecast[k] == sale[k]
                     for k in _OFFER.intersection(forecast, sale)), "Sale differs from the frozen offer")
        signal = forecast.get("signal_date", sale.get("signal_date"))
        if "signal_date" in forecast or "signal_date" in sale:
            _require(type(signal) is str, "Invalid forecast date")
            _check_offer_dates(sale, _day(signal))
        net = _prediction(forecast, "profit")
        direction = _prediction(forecast, "sale_rise")
        states[status] += 1
        if status != "completed":
            check_incomplete(sale)
            if status == "unresolved":
                profit.add(net, None)
                sale_rise.add(direction, None)
            continue

        _check_exit(sale)
        pnl, change = _net_pnl(sale), _number(sale.get("net_return"))
        win, rose = sale.get("win"), sale.get("sale_rise")
        _require(type(rose) is bool and win is (pnl > 0) and (change > 0) == win
                 and (change < 0) == (pnl < 0), "Inconsistent sale labels")
        wins += win
        losses += pnl < 0
        rises += rose
        # Receipts allow 512 fractional places. Preserve cancellations even
        # when a compact observation also contributes a large cash amount.
        with localcontext(prec=900):
            gains += max(pnl, 0)
            lost += max(-pnl, 0)
        win_returns += max(change, 0)
        loss_returns += min(change, 0)
        returns += change
        profit.add(net, win)
        sale_rise.add(direction, rose)
        cash_scores.append((signal, net[0] if net else None, win))
        rise_scores.append((signal, direction[0] if direction else None, rose))
        transfer.append((signal, direction[0] if direction else None, win))
        gross.add(forecast, sale)
        if reference is not None:
            index_return = _number(reference)
            matched += 1
            paired += change
            benchmark += index_return
            outperformed += change > index_return

    completed, unresolved = states["completed"], states["unresolved"]
    return {
        "available": bool(completed), "states": states, "completed": completed, "wins": wins,
        "losses": losses, "breakeven": completed - wins - losses, "sale_rises": rises,
        "completed_or_unresolved": completed + unresolved,
        "conditional_coverage_pct": _ratio(100 * completed, completed + unresolved),
        "net_win_rate_pct": _ratio(100 * wins, completed), "wilson_95_pct": _wilson(wins, completed),
        "mean_net_return_pct": _ratio(100 * returns, completed), "mean_net_pnl": _ratio(gains - lost, completed),
        "mean_win_pnl": _ratio(gains, wins), "mean_loss_pnl": _ratio(-lost, losses),
        "mean_win_return_pct": _ratio(100 * win_returns, wins),
        "mean_loss_return_pct": _ratio(100 * loss_returns, losses),
        "profit_factor": _ratio(gains, lost),
        "benchmark": {
            "matched": matched, "unmatched": completed - matched, "outperformed": outperformed,
            "mean_net_return_pct": _ratio(100 * paired, matched),
            "mean_benchmark_return_pct": _ratio(100 * benchmark, matched),
            "mean_excess_pp": _ratio(100 * (paired - benchmark), matched),
        },
        "sale_rise_forecast": {**sale_rise.report(completed, unresolved), "ranking": ordering(rise_scores)},
        "profit_forecast": {**profit.report(completed, unresolved), "ranking": ordering(cash_scores)},
        "profit_by_direction": ordering(transfer),
        "gross_forecast": gross.report(completed),
    }
