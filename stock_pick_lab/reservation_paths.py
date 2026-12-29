"""Separate the effects of pausing offers, resetting capital and changing the selection rule."""

from dataclasses import dataclass
from fractions import Fraction
from statistics import stdev

from .evidence import _require
from .horizon_account_metrics import _value

_FEEDBACK = ("veto", "switch", "return_switch")


def feedback_reasons(picks, offers, quality):
    """Classify a proposal before funding, including genuinely unavailable scores."""
    results = {}
    for rule in _FEEDBACK:
        if picks[rule]:
            results[rule] = "selected"
        elif not picks["per_session"]:
            results[rule] = "no_offer"
        else:
            names = ([picks["per_session"].horizon] if rule == "veto" else
                     [name for name, rows in offers.items() if "challenger" in rows])
            index = 0 if rule == "return_switch" else 1
            missing = any(quality[name][index] is None for name in names)
            results[rule] = "missing_reference" if missing else "nonpositive"
    return results


class Boundary:
    """Count distinct changes at the same signal closes, independent of the detail limit."""

    def __init__(self, start, count, horizons):
        self.row = {"start": str(start) if start else None, "scheduled_dates": count,
                    "observed_dates": 0, "comparison_dates": 0, "matched_prefix_sessions": 0}
        for key in ("pause", "reset"):
            self.row[key] = {
                "score_changes": dict.fromkeys(horizons, 0),
                "rules": {rule: {"choice_changes": 0, "reason_changes": 0} for rule in _FEEDBACK},
            }

    def match_prefix(self, sessions, continuous, paused):
        # Digest includes every close, reservation, refusal and fill. Halts need a separate comparison.
        def ledger(books):
            return [(b.ledger_id, b.halt) for b in books]
        _require(ledger(continuous) == ledger(paused), "Different account histories before the pause")
        self.row["matched_prefix_sessions"] = sessions

    def record(self, decisions, quality):
        self.row["observed_dates"] += 1
        status, _, whole = decisions["continuous"]
        _require(all(state == status and detail["offers"] == whole["offers"]
                     for state, _, detail in decisions.values()), "Changed common reservation opportunity")
        if status != "comparison":
            return
        self.row["comparison_dates"] += 1
        for key, before, after in (("pause", "continuous", "paused"), ("reset", "paused", "restart")):
            pair = self.row[key]
            for name in pair["score_changes"]:
                pair["score_changes"][name] += quality[before][name] != quality[after][name]
            a, b = decisions[before][2], decisions[after][2]
            for rule, counts in pair["rules"].items():
                counts["choice_changes"] += a["chosen"][rule] != b["chosen"][rule]
                counts["reason_changes"] += a["reasons"][rule] != b["reasons"][rule]


@dataclass(frozen=True)
class Opening:
    """State immediately before the first shared later session is marked."""

    equity: Fraction
    positions: int
    pending: int
    reservations: int
    unfilled: int
    sales: int

    @classmethod
    def capture(cls, book):
        entered = sum(lot.entered for lot in book.lots)
        return cls(Fraction(book.equity), entered, len(book.lots) - entered,
                   book.reserved, book.unfilled, len(book.sales))

    def report(self, book, complete):
        change = Fraction(book.equity) - self.equity
        sales = len(book.sales) - self.sales
        bought = sales + sum(lot.entered for lot in book.lots) - self.positions
        reservations = book.reserved - self.reservations
        unfilled = book.unfilled - self.unfilled
        pending = sum(not lot.entered for lot in book.lots)
        _require(self.pending + reservations == unfilled + bought + pending and bought >= 0,
                 "Unreconciled purchases across the cutoff")
        return {"starting_equity": _value(self.equity), "positions": self.positions, "pending": self.pending,
                "reservations": reservations, "unfilled": unfilled, "purchases": bought, "sales": sales,
                "net_change": _value(change) if complete else None,
                "return_pct": _value(100 * change / self.equity) if complete else None}


def session_sharpe(initial, changes):
    """Arithmetic daily equity returns at zero interest. No assumed annual trading calendar."""
    if len(changes) < 2:
        return None
    balance, returns = Fraction(initial), []
    for change in changes:
        returns.append(_value(change / balance))
        balance += change
    spread = stdev(returns)
    return _value(sum(returns) / len(returns) / spread) if spread else None
