"""Compare binary outcomes with frozen scores, independently of position size."""

from collections import defaultdict
from decimal import Decimal
from fractions import Fraction
from itertools import groupby
from operator import itemgetter

from .evidence import _require

_HALF = Decimal("0.5")


def _ordered(rows):
    """Sweep distinct scores once. Give a tied block one precision and half credit for ties."""
    higher = tied = seen = positives = 0
    weighted = Fraction()
    for _, group in groupby(sorted(rows, key=itemgetter(0), reverse=True), key=itemgetter(0)):
        count = hits = 0
        for _, positive in group:
            count += 1
            hits += positive
        higher += positives * (count - hits)
        tied += hits * (count - hits)
        seen += count
        positives += hits
        if hits:
            weighted += Fraction(hits * positives, seen)
    pairs = positives * (seen - positives)
    return higher, tied, pairs, weighted / positives if pairs else None


def _ratio(a, b):
    return a / b if b else None


def _rates(n, positives, calls, hits, abstained_positives, higher, tied):
    losses = n - positives
    negatives = losses - (calls - hits)
    pairs = losses * positives
    _require(min(negatives, calls - hits, positives - hits, pairs - higher - tied) >= 0,
             "Inconsistent ordering counts")
    return {
        "pairs": pairs, "roc_auc": _ratio(2 * higher + tied, 2 * pairs),
        "prevalence": _ratio(positives, n), "missed_positives": positives - hits,
        "specificity": _ratio(negatives, losses), "precision": _ratio(hits, calls),
        "recall": _ratio(hits, positives), "all_positive_recall": _ratio(hits, positives + abstained_positives),
        "balanced_accuracy_pct": 50 * (hits / positives + negatives / losses) if pairs else None,
    }


def _window(rows):
    scored = []
    dates = defaultdict(list)
    hits = calls = positives = abstained_positives = undated = 0
    for day, score, positive in rows:
        if score is None:
            abstained_positives += positive
            continue
        call = score >= _HALF
        calls += call
        hits += call and positive
        positives += positive
        scored.append((score, positive))
        if day is None:
            undated += 1
        else:
            dates[day].append((score, positive))
    higher, tied, pairs, ap = _ordered(scored)
    # Each informative decision date receives the same weight, even when
    # the number of available pairs differs substantially across dates.
    daily = []
    for group in dates.values():
        good, equal, count, _ = _ordered(group)
        if count:
            daily.append(Fraction(2 * good + equal, 2 * count))
    n = len(scored)
    return {
        "scored": n, "positives": positives, "positive_calls": calls, "correct_positive_calls": hits,
        "positive_abstentions": abstained_positives, "higher_pairs": higher, "tied_pairs": tied,
        **_rates(n, positives, calls, hits, abstained_positives, higher, tied),
        "average_precision": float(ap) if pairs else None,
        "ap_minus_prevalence": float(ap - Fraction(positives, n)) if pairs else None,
        "scored_dates": len(dates), "mixed_dates": len(daily), "undated": undated,
        "within_date_auc": float(sum(daily) / len(daily)) if daily else None,
    }


def ordering(rows):
    """Rows contain validated signal dates, unrounded scores or abstentions, and known labels."""
    years = defaultdict(list)
    for row in rows:
        if row[0] is not None:
            years[row[0][:4]].append(row)
    result = _window(rows)
    annual = result["by_signal_year"] = {year: _window(years[year]) for year in sorted(years)}
    comparable = [group for group in annual.values() if group["mixed_dates"]]
    result["comparable_years"] = len(comparable)
    result["years_above_baselines"] = sum(group["ap_minus_prevalence"] > 0 and group["roc_auc"] > .5
                                          and group["within_date_auc"] > .5 for group in comparable)
    return result


def compact_ordering(row, forecast, outcomes, *, transfer=False):
    """Reconcile the bounded benchmark fields with the graded population before display."""
    keys = ("scored", "positives", "positive_calls", "correct_positive_calls", "positive_abstentions",
            "higher_pairs", "tied_pairs", "pairs", "scored_dates", "mixed_dates", "undated", "missed_positives",
            "comparable_years", "years_above_baselines")
    _require(isinstance(row, dict) and all(type(row.get(k)) is int and row[k] >= 0 for k in keys),
             "Invalid ordering count")
    n, positives, calls, hits = (row[key] for key in ("scored", "positives", "positive_calls", "correct_positive_calls"))
    skipped, higher, tied = row["positive_abstentions"], row["higher_pairs"], row["tied_pairs"]
    dates, mixed, dated = row["scored_dates"], row["mixed_dates"], n - row["undated"]
    _require(n == forecast["scored"] and calls == forecast["positive_calls"] and positives <= n
             and skipped <= forecast["abstained"] and positives + skipped == outcomes
             and (transfer or (positives == forecast["actual_positives"] and hits == forecast["correct_positive_calls"]))
             and dates + mixed <= dated and bool(dated) == bool(dates)
             and row["years_above_baselines"] <= row["comparable_years"] <= mixed
             and bool(row["comparable_years"]) == bool(mixed)
             and mixed <= min(dates, positives, n - positives), "Inconsistent ordering sample")
    rates = _rates(n, positives, calls, hits, skipped, higher, tied)
    _require(all(k in row and row[k] == v and type(row[k]) is type(v) for k, v in rates.items()),
             "Inconsistent ordering statistics")
    _require({"average_precision", "ap_minus_prevalence", "within_date_auc"} <= row.keys(),
             "Missing ordering measures")
    ap, lift, daily = row["average_precision"], row["ap_minus_prevalence"], row["within_date_auc"]
    _require((type(daily) is float and 0 <= daily <= 1) if mixed else daily is None,
             "Invalid within-date ordering")
    _require((type(ap) is float and 0 < ap <= 1 and type(lift) is float
              and abs(ap - rates["prevalence"] - lift) <= 1e-15) if rates["pairs"] else ap is lift is None,
             "Invalid average precision")
    return {**{k: row[k] for k in keys}, **rates, "average_precision": ap,
            "ap_minus_prevalence": lift, "within_date_auc": daily}
