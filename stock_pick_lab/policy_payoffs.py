"""Compare frozen trial probabilities with the cost of a non-winning fill."""

from fractions import Fraction

_SIGNS = ("positive", "zero", "negative")
_CUTOFF = Fraction(55, 100)


def _bin(row):
    return min(4, int(5 * Fraction(str(row["probability"]))))


def _outcomes(rows, field):
    """Every realized fill in this group gets one vote, including flat fills."""
    count = len(rows)
    wins = sum(r[field] > 0 for r in rows)
    losses = sum(r[field] < 0 for r in rows)
    total = sum(Fraction(str(r[field])) for r in rows)
    return {
        "completed": count, "dates": len({r["date"] for r in rows}),
        "wins": wins, "losses": losses, "flat": count - wins - losses,
        "hit_rate_pct": 100 * wins / count if count else None,
        "mean_return": float(total / count) if count else None,
        "positive_mean": total > 0 if count else None,
    }


def payoff_review(rows, field, support):
    """Estimate signs using policy data alone, then grade the corresponding outer fills."""
    bands, thresholds = [], []
    for band in support:
        win, other = band["mean_win"], band["mean_nonwin"]
        # With a positive win and a nonpositive other outcome, expected
        # return increases strictly with probability. Equality is flat.
        threshold = -other / (win - other) if band["supported"] else None
        thresholds.append(threshold)
        bands.append({
            **{k: band[k] for k in ("lower", "upper", "completed", "dates", "supported")},
            "mean_win": float(win) if win is not None else None,
            "mean_nonwin": float(other) if other is not None else None,
            "break_even_probability": float(threshold) if threshold is not None else None,
            **dict.fromkeys(_SIGNS, 0),
        })
    groups = {key: [] for key in _SIGNS}
    below = unsupported = unfilled = 0
    for row in rows:
        if row["state"] == "unfilled":
            unfilled += 1
            continue
        if row["state"] != "completed":
            raise ValueError("Expected a resolved outer cohort")
        p = Fraction(str(row["probability"]))
        if p < _CUTOFF:
            below += 1
            continue
        index = _bin(row)
        threshold = thresholds[index]
        if threshold is None:
            unsupported += 1
            continue
        sign = "positive" if p > threshold else "negative" if p < threshold else "zero"
        groups[sign].append(row)
        bands[index][sign] += 1

    realized = {}
    for sign, members in groups.items():
        result = _outcomes(members, field)
        if field == "net":
            # Changing the policy payoffs can change the groups. Also show
            # repricing on identical fills with the normal groups frozen.
            stress = _outcomes(members, "double_net")
            result["double_cost"] = {**stress, "wins_lost": result["wins"] - stress["wins"]}
        realized[sign] = result
    counts = {k: len(group) for k, group in groups.items()}
    return {
        "cutoff": float(_CUTOFF), "completed": len(rows) - unfilled, "unfilled": unfilled,
        "below_cutoff": below, "unsupported": unsupported, "supported": sum(counts.values()),
        **counts, "bands": bands, "realized": realized,
    }
