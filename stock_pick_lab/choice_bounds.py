"""Exact bounds for finding at least one profitable fill on a single decision date."""

from itertools import product
from math import comb


def winner_bounds(pool: dict[str, bool | None], chosen: tuple[str, ...],
                  reference: tuple[str, ...]) -> dict:
    """Compare two shortlists and an equal-sized uniform draw without replacement.

    True denotes a strictly profitable fill, False a known non-win and None an
    unresolved outcome. Each possible settlement applies to all three choices.
    The intervals describe possible results, without assuming odds for missing data.
    """
    if not isinstance(pool, dict) or not pool:
        raise ValueError("Expected a nonempty pool of ticker outcomes")
    known_wins = unresolved = 0
    for ticker, outcome in pool.items():
        if not isinstance(ticker, str) or not ticker or ticker.strip() != ticker:
            raise ValueError("Expected nonempty ticker strings without surrounding whitespace")
        if outcome is not None and type(outcome) is not bool:
            raise ValueError("Expected a boolean or missing outcome for every ticker")
        known_wins += outcome is True
        unresolved += outcome is None

    for names in (chosen, reference):
        if (not isinstance(names, tuple) or not 1 <= len(names) <= 3
                or any(not isinstance(name, str) or name not in pool for name in names)
                or len(set(names)) != len(names)):
            raise ValueError("Expected one to three distinct pool tickers per shortlist")
    if len(chosen) != len(reference):
        raise ValueError("Shortlists must be the same size")

    size, count = len(chosen), len(pool)
    draws = comb(count, size)
    shared = [name for name in dict.fromkeys(chosen + reference) if pool[name] is None]
    outside = unresolved - len(shared)
    cases = []
    # At most six distinct unknowns can affect the two fixed lists. Once those
    # settle, further wins can only increase the uniform success probability.
    for values in product((False, True), repeat=len(shared)):
        settled = dict(zip(shared, values, strict=True))
        left = draws if any(settled.get(name, pool[name]) for name in chosen) else 0
        right = draws if any(settled.get(name, pool[name]) for name in reference) else 0
        wins = known_wins + sum(values)
        for total in {wins, wins + outside}:
            # Use the same integer denominator for all three alternatives so a
            # tiny advantage survives subtraction even if the chance rounds to 1.
            uniform = draws - comb(count - total, size)
            cases.append({"chosen": left, "reference": right, "uniform": uniform,
                          "chosen_minus_reference": left - right, "chosen_minus_uniform": left - uniform,
                          "reference_minus_uniform": right - uniform})
    return {key: [min(case[key] for case in cases) / draws, max(case[key] for case in cases) / draws]
            for key in cases[0]}
