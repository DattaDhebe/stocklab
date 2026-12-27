"""Separate classification of sale prices from cash outcomes on completed simulations."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from math import fsum, isfinite, log
from typing import NamedTuple

from .arithmetic import research_arithmetic
from .charges import ChargeBill
from .data import _identity
from .economics import _check_fill, _Fill
from .evidence import _label, _require
from .replay import _wilson
from .shortlist import _Directions, _probability, _ratio

_ZERO = Decimal(0)


class _Sale(NamedTuple):
    profit: Decimal
    gross: Decimal | None
    rose: bool
    profit_probability: float | None
    sale_rise_probability: float | None
    quantity: int
    entry: Decimal
    exit: Decimal
    day: date
    reason: str


def _money(amount):
    _require(type(amount) is Decimal and amount.is_finite() and isfinite(float(amount))
             and (not amount or float(amount) != 0), "Expected a finite decimal amount")
    return amount


def _value(amount):
    return float(_money(amount))


def _gross(fill):
    # Quoted prices and quantity alone do not identify split factors, unit
    # conversion or settled distributions. Complete bills permit a fallback.
    gross = fill.gross_pnl
    if gross is not None:
        _require(_money(gross) >= fill.profit, "Gross profit is below net profit")
        return gross
    if fill.buy_charges is None or fill.sell_charges is None:
        return None
    fees = _ZERO
    for bill in (fill.buy_charges, fill.sell_charges):
        _require(isinstance(bill, ChargeBill) and _money(bill.total) >= 0, "Invalid fill charges")
        fees += bill.total
    return fill.profit + fees


def _priors(reference):
    _require(isinstance(reference, dict), "Expected a forecast reference")
    for key in ("profit_prior", "sale_rise_prior"):
        _probability(reference.get(key))
    return reference["profit_prior"], reference["sale_rise_prior"]


def _read(sales, venues):
    _require(type(sales) in (list, tuple), "Expected completed sales")
    result = {}
    listings = set()
    for row in sales:
        _require(type(row) in (tuple, list) and len(row) == 4, "Invalid sale fields")
        signal, issuer, fill, scores = row
        _require(type(signal) is date and type(issuer) is str and isinstance(fill, _Fill)
                 and type(fill.day) is date and fill.day > signal and fill.status == "completed",
                 "Expected a completed sale after the signal date")
        _label(issuer)
        _require(type(fill.ticker) is str and fill.ticker.count(":") == 1, "Expected EXCHANGE:SYMBOL")
        venue, symbol = _identity(*fill.ticker.split(":"))
        venues.add(venue)
        _require(venue != "INDEX" and fill.ticker == f"{venue}:{symbol}" and len(venues) == 1,
                 "Use one venue and canonical stock tickers")
        # A venue can reuse a ticker on another date. A single account
        # cannot sell two identities for the same original listing and date.
        listing = signal, fill.ticker
        _require(listing not in listings, "Duplicate signal and ticker")
        listings.add(listing)
        identity = signal, fill.ticker, issuer
        _check_fill(fill, signal)
        for amount in (fill.entry, fill.exit, fill.outlay, fill.profit):
            _money(amount)
        _require(isinstance(scores, dict) and {"profit_probability", "sale_rise_probability"} <= scores.keys(),
                 "Supply both forecasts or explicit abstentions")
        p, q = scores["profit_probability"], scores["sale_rise_probability"]
        for score in (p, q):
            if score is not None:
                _probability(score)
        rose = fill.sale_above_entry
        if rose is None:  # Simple synthetic fills without unit changes.
            rose = fill.exit > fill.entry
        _require(type(rose) is bool, "Invalid sale price direction")
        result[identity] = _Sale(fill.profit, _gross(fill), rose, p, q, fill.quantity,
                                 fill.entry, fill.exit, fill.day, fill.reason)
    return result


def _classification(observations, prior):
    tracker, abstained = _Directions(), 0
    dates, losses = set(), []
    bands = [[] for _ in range(5)]
    for signal, probability, actual in observations:
        if probability is None:
            abstained += 1
        else:
            tracker.add(probability, "rise" if actual else "flat")
            dates.add(signal)
            losses.append(-log(max(1e-15, probability if actual else 1 - probability)))
            bands[min(4, int(5 * probability))].append((signal, probability, actual))
    measured = tracker.report(prior)
    n, positives = measured["known"], measured["rises"]

    def summary(metrics, calls, hits):
        negatives_correct = (n - positives) - (calls - hits)
        return {"scored": n, "correct": hits + negatives_correct,
                "positive_calls": calls, "correct_positive_calls": hits,
                "negative_calls": n - calls, "correct_negative_calls": negatives_correct,
                "precision": _ratio(hits, calls), "recall": _ratio(hits, positives),
                "accuracy": metrics["accuracy"], "brier": metrics["brier"]}

    def constant(metrics):
        rate = metrics["probability"]
        loss = -positives * log(max(rate, 1e-15)) - (n - positives) * log(max(1 - rate, 1e-15))
        return {"probability": rate, "log_loss": _ratio(loss, n),
                **summary(metrics, n if rate >= .5 else 0, positives if rate >= .5 else 0)}

    return {
        **summary(measured, measured["positive_predictions"], measured["true_positive"]),
        "scored_dates": len(dates), "log_loss": _ratio(fsum(losses), n), "calibration_verified": False,
        "bins": [{"lower": i / 5, "upper": (i + 1) / 5, "scored": len(group),
                  "dates": len({day for day, _, _ in group}),
                  "mean_probability": _ratio(fsum(p for _, p, _ in group), len(group)),
                  "observed": _ratio(sum(actual for _, _, actual in group), len(group))}
                 for i, group in enumerate(bands)],
        "abstained": abstained, "coverage": _ratio(n, n + abstained), "actual_positives": positives,
        "prior": constant(measured["prior"]), "always_negative": constant(measured["non_rise"]),
    }


def _totals(rows, *, compact=False):
    count = len(rows)
    wins = sum(r.profit > 0 for r in rows)
    losses = sum(r.profit < 0 for r in rows)
    gains = sum((r.profit for r in rows if r.profit > 0), _ZERO)
    loss = sum((r.profit for r in rows if r.profit < 0), _ZERO)
    net = gains + loss
    gross = sum((r.gross for r in rows), _ZERO) if count and all(r.gross is not None for r in rows) else None
    totals = {
        "completed": count, "wins": wins, "losses": losses, "breakeven": count - wins - losses,
        "sale_rises": sum(r.rose for r in rows),
        "rises_without_net_gain": sum(r.rose and r.profit <= 0 for r in rows),
        "gross_after_slippage": _value(gross) if gross is not None else None,
        "costs": _value(gross - net) if gross is not None else None, "net": _value(net),
    }
    if compact:
        return totals
    return {
        **totals, "win_rate": _ratio(wins, count), "wilson_95_pct": _wilson(wins, count),
        "average_win": _value(gains / wins) if wins else None,
        "average_loss": _value(loss / losses) if losses else None,
        "expectancy": _value(net / count) if count else None,
        "profit_factor": _value(gains / -loss) if losses else None,
    }


def sales_report(sales, reference) -> dict:
    """Compare each classifier on its own scored sales. Every sale contributes cash."""
    with research_arithmetic():
        profit_prior, rise_prior = _priors(reference)
        observed = _read(sales, set())
        rows = observed.values()
        listings = defaultdict(Decimal)
        for (_, ticker, issuer), sale in observed.items():
            listings[ticker, issuer] += sale.profit
        best = min(listings, key=lambda key: (-listings[key], key)) if listings else None
        return {
            **_totals(rows),
            "profit": _classification(((key[0], r.profit_probability, r.profit > 0)
                                       for key, r in observed.items()), profit_prior),
            "sale_rise": _classification(((key[0], r.sale_rise_probability, r.rose)
                                          for key, r in observed.items()), rise_prior),
            "best_listing": ({"ticker": best[0], "issuer": best[1], "net": _value(listings[best])}
                             if best else None),
            "net_excluding_best_listing": (_value(sum((v for k, v in listings.items() if k != best), _ZERO))
                                           if best else None),
            "verified_accuracy": False, "automatic_promotion": False,
            "scope": "Completed simulations only. Predict positive at 0.5 or higher. Cash includes abstentions.",
            "cost_basis": "Gross includes distributions after slippage. Costs are explicit charges. "
                          "Both are null without a complete breakdown.",
            "uncertainty": "Repeated listings or correlated dates can make Wilson intervals too narrow.",
        }


def _counts(rows, field, event):
    """Count decisions at the frozen half-probability threshold without fitting or calibration."""
    scored = negative = calls = hits = 0
    for row in rows:
        probability = getattr(row, field)
        if probability is None:
            continue
        scored += 1
        positive = event(row)
        negative += not positive
        if probability >= .5:
            calls += 1
            hits += positive
    return scored, negative, calls, hits


def _group(rows):
    def quality(field, event):
        scored, negative, calls, hits = _counts(rows, field, event)
        return {"scored": scored, "correct": hits + negative - (calls - hits),
                "positive_calls": calls, "correct_positive_calls": hits, "abstained": len(rows) - scored}

    return {
        **_totals(rows, compact=True),
        "profit": quality("profit_probability", lambda sale: sale.profit > 0),
        "sale_rise": quality("sale_rise_probability", lambda sale: sale.rose),
    }


def _accuracy_change(before, after, field, event):
    """Split the change in accuracy into class mix and gain over predicting all negatives."""
    def counts(rows):
        scored, negative, calls, hits = _counts(rows, field, event)
        return scored, negative, hits - (calls - hits)

    n, a, b = counts(before.values())
    m, x, y = counts(after.values())
    # Subtract counts at a common denominator before rounding the final rate.
    return {"original_scored": n, "filtered_scored": m,
            "accuracy_change": _ratio((x + y) * n - (a + b) * m, m * n),
            "negative_share_change": _ratio(x * n - a * m, m * n),
            "excess_accuracy_change": _ratio(y * n - b * m, m * n)}


def reconcile_sales(original, filtered, reference) -> dict:
    """Attribute changes in closed cash to omitted, resized shared and additional sales."""
    with research_arithmetic():
        prior, _ = _priors(reference)
        venues = set()
        before, after = _read(original, venues), _read(filtered, venues)
        shared = sorted(before.keys() & after.keys())
        omitted = sorted(before.keys() - after.keys())
        added = sorted(after.keys() - before.keys())
        for key in shared:
            _require(before[key].profit_probability == after[key].profit_probability
                     and before[key].sale_rise_probability == after[key].sale_rise_probability,
                     "Shared sale has different frozen probabilities")

        def component(keys):
            old = sum((before[key].profit for key in keys if key in before), _ZERO)
            new = sum((after[key].profit for key in keys if key in after), _ZERO)
            return {"count": len(keys), "original_net": _value(old), "filtered_net": _value(new),
                    "net_effect": _value(new - old)}

        groups = {"above_prior": [], "other": [], "abstained": []}
        for sale in before.values():
            p = sale.profit_probability
            groups["abstained" if p is None else "above_prior" if p > prior else "other"].append(sale)
        changes = {field: sum(getattr(before[k], field) != getattr(after[k], field) for k in shared)
                   for field in ("quantity", "entry", "exit", "day", "reason", "rose")}
        changes["win_status"] = sum((before[k].profit > 0) != (after[k].profit > 0) for k in shared)
        return {
            **component(sorted(before.keys() | after.keys())),
            "omitted": component(omitted), "shared": component(shared), "added": component(added),
            "groups": {
                "omitted": _group([before[k] for k in omitted]),
                "shared_original": _group([before[k] for k in shared]),
                "shared_filtered": _group([after[k] for k in shared]),
                "added": _group([after[k] for k in added]),
            },
            "shared_changes": changes,
            "classification_change": {
                "profit": _accuracy_change(before, after, "profit_probability", lambda sale: sale.profit > 0),
                "sale_rise": _accuracy_change(before, after, "sale_rise_probability", lambda sale: sale.rose),
            },
            "profit_prior": prior, "by_profit_prior": {key: _totals(rows) for key, rows in groups.items()},
            "scope": "Filtered minus original closed net. Original sales are grouped by profit probability "
                     "strictly above prior, at or below prior, and abstentions.",
            "verified_accuracy": False, "automatic_promotion": False,
        }
