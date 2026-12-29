"""Compare admission rules under higher costs without replacing the ordinary shortlist."""

from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256

from .economics import _cash_arithmetic
from .evidence import _require
from .horizon_account import Account
from .horizon_allocation import _projected_gain
from .horizons import HORIZONS
from .slot_marks import MarkHistory
from .slot_screen import _proposal
from .snapshot import _encode
from .validation import _digest

POLICY = "shortlist-stress-v1"
_METHODS = ("guarded", "rescreened", "ranked")
_COMPARISONS = (("affordable", "guarded"), ("affordable", "rescreened"), ("affordable", "ranked"),
                ("guarded", "rescreened"), ("rescreened", "ranked"))


def _counts():
    return dict.fromkeys((
        "dates", "positive", "normal", "doubled", "normal_only", "doubled_only", "both", "neither",
        "doubled_zero", "doubled_unprofitable", "dropped", "added", "order_only", "membership_changed",
        "guarded", "rescreened", "ranked"), 0)


def _ticket(quantity, gain, reason):
    return {"quantity": quantity, "gain": gain, "reason": reason}


class StressScreen:
    """Reprice every positive call at a fresh account size before applying the three-slot limit."""

    def __init__(self, limit, split_on=None):
        self.limit, self.split_on = limit, split_on
        self.digest = sha256()
        cohorts = ("all",) if split_on is None else ("earlier", "later")
        self.summary = {name: {"cohorts": {c: _counts() for c in cohorts}, "details": [], "omitted": 0}
                        for name in HORIZONS}

    def freeze(self, view, name, terms, initial, positive, affordable):
        # Invoked inside SlotScreen's cash context, before any issuer notices or reservations.
        _require(terms.multiple == 1, "Expected the ordinary reference schedule")
        doubled = replace(terms, multiple=2)
        cohort = "all" if self.split_on is None else "earlier" if view.as_of < self.split_on else "later"
        summary = self.summary[name]
        counts = summary["cohorts"][cohort]
        counts["dates"] += 1
        day = str(view.as_of)
        rows, details, scores = {}, {}, {}
        ordinary = []
        for row, quantity, gain, reason in positive:
            rank = row["screen_rank"]
            _require(rank not in rows, "Duplicate positive screen rank")
            rows[rank] = row
            normal = _ticket(quantity, gain, reason)
            stressed = _ticket(*_proposal(view, row, doubled, initial))
            # A change of slipped price can cross a fee-rounding boundary in
            # either direction. Do not infer one schedule from the other.
            first, second = reason is None, stressed["reason"] is None
            counts["positive"] += 1
            counts["normal"] += first
            counts["doubled"] += second
            counts["doubled_zero"] += stressed["quantity"] == 0
            counts["doubled_unprofitable"] += stressed["reason"] == "cost_hurdle"
            if first:
                ordinary.append(rank)
            if first and second:
                counts["both"] += 1
                scores[rank] = min(gain, stressed["gain"], key=Decimal)
            elif first or second:
                counts["normal_only" if first else "doubled_only"] += 1
            else:
                counts["neither"] += 1
            details[rank] = {"signal_date": day, "screen_rank": rank, "ticker": row["ticker"],
                             "issuer": row["issuer"], "forecast": row["expected_gross"],
                             "normal": normal, "doubled": stressed, "score": scores.get(rank)}
        guard = [r["screen_rank"] for r in affordable]
        _require(ordinary[:3] == guard, "Changed affordable shortlist")
        filtered = list(scores)[:3]
        ranked = sorted(scores, key=lambda k: Decimal(scores[k]), reverse=True)[:3]
        counts["dropped"] += len(set(guard) - set(filtered))
        counts["added"] += len(set(filtered) - set(guard))
        counts["membership_changed"] += set(filtered) != set(ranked)
        counts["order_only"] += filtered != ranked and set(filtered) == set(ranked)
        chosen = {"guarded": guard, "rescreened": filtered, "ranked": ranked}
        offers = {}
        for method, indexes in chosen.items():
            counts[method] += len(indexes)
            offers[method] = [dict(deepcopy(rows[k]), rank=i) for i, k in enumerate(indexes, 1)]
            for k, detail in details.items():
                detail[method] = indexes.index(k) + 1 if k in indexes else None
        self.digest.update(_encode([name, day, cohort, chosen, list(details.values())]) + b"\n")
        remaining = max(0, self.limit - len(summary["details"]))
        summary["details"].extend(list(details.values())[:remaining])
        summary["omitted"] += max(0, len(details) - remaining)
        return offers

    def report(self):
        return {"policy": POLICY, "digest": self.digest.hexdigest(), "training_allowed": False,
                "purchase_probability_used": False, "sort": "smaller_net_gain_desc",
                "tie_break": "screen_rank", **deepcopy(self.summary)}


class StressAccounts:
    """Use independent paper balances and preserve each pair's last joint valuation."""

    def __init__(self, control, detail):
        self.accounts = {
            name: Account(control.initial, control.terms, control.allocation, control.adverse,
                          control.notices, "original", detail, track=True, order_review=True, stress_hurdle=True)
            for name in _METHODS}
        self.books = {"affordable": control, **self.accounts}
        self.marks = MarkHistory(_COMPARISONS)
        self.control_estimates = {}

    def close(self, view):
        for book in self.accounts.values():
            if book.terms.bps is None:
                book.stop(view.as_of, "costs_unknown")
            book.close(view)
        self.marks.observe(view, self.books)

    @_cash_arithmetic()
    def reserve(self, view, period, cache, choices, gap):
        # Freeze the control's actual ticket before any opening, split or
        # later refusal. Never use the guarded account as its denominator.
        control = self.books["affordable"]
        doubled = replace(control.terms, multiple=2)
        for lot in control.lots:
            if lot.signal == view.as_of:
                key = str(lot.signal), lot.row["ticker"], lot.row["issuer"]
                gain = _projected_gain(doubled, lot.row, lot.plan["quantity"])
                _require(key not in self.control_estimates and gain is not None, "Invalid control reservation")
                self.control_estimates[key] = "positive" if gain > 0 else "negative" if gain < 0 else "break_even"
        for name, book in self.accounts.items():
            if gap:
                book.stop(view.as_of, gap)
            elif book.halt is None:
                _require(choices is not None and name in choices, "Missing a frozen cost-stress shortlist")
                book.reserve(view, choices[name], period, cache)

    def _control_hurdle(self):
        control = self.books["affordable"]
        stages = {"reservation": ("pending",), "unfilled": ("unfilled",),
                  "entry": ("purchased",), "completed": ("purchased", "completed")}
        audit = {k: dict.fromkeys(("count", "positive", "negative", "break_even"), 0)
                 for k in ("reserved", "purchased", "completed", "unfilled", "pending")}
        for key, outcome in self.control_estimates.items():
            status = control.trail[key][0]
            _require(status in stages, "Invalid control opening history")
            for stage in ("reserved", *stages[status]):
                audit[stage]["count"] += 1
                audit[stage][outcome] += 1
        _require(audit["reserved"]["count"] == control.reserved and audit["unfilled"]["count"] == control.unfilled
                 and audit["completed"]["count"] == len(control.sales)
                 and audit["pending"]["count"] == sum(not lot.entered for lot in control.lots),
                 "Inconsistent control purchase counts")
        return audit

    def report(self, due, last_signal, benchmark, settings):
        accounts = {k: book.report(due, benchmark) for k, book in self.accounts.items()}
        orders = {k: book.order_report() for k, book in self.accounts.items()}
        marks = self.marks.report(self.books, due=due, last_signal=last_signal)
        audit = self._control_hurdle()
        identity = _digest([POLICY, settings, str(due) if due else None, benchmark, marks, audit,
                            [(k, a["ledger_id"], a["halt"], orders[k]["digest"]) for k, a in accounts.items()]])
        return {"policy": POLICY, "training_allowed": False, "digest": identity, "charged_costs": settings["costs"],
                "hurdle_costs": "doubled", "accounts": accounts, "orders": orders, "marks": marks,
                "control_hurdle": audit}
