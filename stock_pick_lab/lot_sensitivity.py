"""Reconcile the consequences of testing a smaller ticket at the signal close."""

from collections import Counter
from decimal import Decimal

from .economics import _cash_arithmetic
from .evidence import _require
from .sale_labels import _plain
from .validation import _digest

_GROUPS = ("single_lot", "nonpositive", "positive")


class LotOutcomes:
    """Track the original reservation through splits, refusals and settlement."""

    def __init__(self):
        self.status = {}
        self.unfilled = Counter()

    def reserve(self, day, row, detail):
        key = str(day), row["ticker"], row["issuer"]
        group = detail["one_lot_less"]["status"]
        _require(key not in self.status and group in _GROUPS, "Invalid lot test reservation")
        self.status[key] = group

    def refuse(self, lot):
        key = str(lot.signal), lot.row["ticker"], lot.row["issuer"]
        self.unfilled[self.status.pop(key)] += 1

    @_cash_arithmetic()
    def report(self, book):
        pending = self.status.copy()
        amounts = dict.fromkeys(_GROUPS, Decimal(0))
        groups = {
            k: {"reserved": 0, "unfilled": self.unfilled[k], "pending": 0, "open": 0, "unresolved": 0,
                "completed": 0, "rises": 0, "wins": 0, "net_pnl": None}
            for k in _GROUPS
        }
        for sale in book.sales:
            key = sale["signal_date"], sale["ticker"], sale["issuer"]
            _require(key in pending, "Sale without a unique lot test")
            group = pending.pop(key)
            result = groups[group]
            result["completed"] += 1
            result["rises"] += sale["sale_rise"]
            result["wins"] += sale["net_pnl"] > 0
            amounts[group] += sale["net_pnl"]
        for lot in book.lots:
            key = str(lot.signal), lot.row["ticker"], lot.row["issuer"]
            _require(key in pending, "Position without a unique lot test")
            state = "unresolved" if book.halt else "open" if lot.entered else "pending"
            groups[pending.pop(key)][state] += 1
        for group, result in groups.items():
            result["reserved"] = sum(result[k] for k in ("unfilled", "pending", "open", "unresolved", "completed"))
            if result["completed"]:
                result["net_pnl"] = _plain(amounts[group])
        _require(not pending and sum(g["reserved"] for g in groups.values()) == book.reserved
                 and self.unfilled.total() == book.unfilled, "Unreconciled lot test")
        return groups


@_cash_arithmetic()
def compare_lots(control, filtered, baseline, review, due, benchmark):
    """Separate deleting past sales from a fresh account with its own cash path."""
    candidate = filtered.report(due, benchmark)
    audit = filtered.order_report()
    _require(audit["lot_test"]["positive"]["reserved"] == filtered.reserved,
             "Filtered account issued a sensitive order")
    effect = None
    if baseline["complete"] and candidate["complete"]:
        _require(control.initial == filtered.initial and control.considered == filtered.considered,
                 "Lot comparisons require the same capital and offers")
        # Count only actual settled sales. A refusal frees no additional
        # historical profit, but the reservation may still affect later orders.
        removed = -sum((Decimal(review["lot_test"][k]["net_pnl"] or "0")
                        for k in ("single_lot", "nonpositive")), Decimal(0))
        change = filtered.cash - control.cash
        effect = {"net_change": _plain(change), "removed_only": _plain(removed),
                  "subsequent_change": _plain(change - removed),
                  "drawdown_change_pp": float(100 * (filtered.drawdown - control.drawdown))}
    digest = _digest(["one-lot-less-v1", review["digest"], audit["digest"], effect,
                      *[(r["ledger_id"], r["complete"], r["halt"]) for r in (baseline, candidate)]])
    return {"filtered": candidate, "filtered_review": audit, "effect": effect, "digest": digest}
