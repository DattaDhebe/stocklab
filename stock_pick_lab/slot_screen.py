"""Freeze three historical lists at one decision, before allocation or the next opening."""

from collections import Counter
from hashlib import sha256

from .economics import _cash_arithmetic, _size
from .evidence import _require
from .horizon_allocation import _projected_gain, _verify
from .horizons import HORIZONS
from .sale_labels import _plain
from .snapshot import _encode

LISTS = ("original", "qualified", "affordable")
POLICY = "preselection-costs-v1"


def _proposal(view, row, terms, initial):
    # Each candidate gets the same empty account. The charged and uncharged
    # sizing paths both round down to the venue lot and cap market participation.
    budget, risk = initial / 10, initial / 200
    plan = _size(view, row, view.as_of, terms, budget, risk)
    if not plan["quantity"]:
        return 0, None, plan["reason"]
    _verify(plan, row, terms, budget, risk)
    gain = _projected_gain(terms, row, plan["quantity"])
    _require(gain is not None, "Invalid preliminary price estimate")
    return plan["quantity"], _plain(gain), None if gain > 0 else "cost_hurdle"


class SlotScreen:
    """Keep one full decision digest and bounded examples, independent of account scenarios."""

    def __init__(self, limit):
        self.limit = limit
        self.digest = sha256()
        self.summary = {
            name: {"dates": 0, "reviewed": 0, "positive": 0, "feasible": 0, "original_positive": 0,
                   "reasons": Counter(), "slots": Counter(dict.fromkeys(LISTS, 0)), "details": [],
                   "sizing_limits": Counter(), "from_below_third": Counter(dict.fromkeys(LISTS, 0))}
            for name in HORIZONS}

    @_cash_arithmetic()
    def freeze(self, view, pool, name, original, terms, initial):
        _require(terms.multiple == 1 and initial > 0, "Use ordinary costs and fresh capital for preselection")
        summary = self.summary[name]
        summary["dates"] += 1
        day = str(view.as_of)
        self.digest.update(_encode([day, name, len(pool)]) + b"\n")
        offers = {k: [] for k in LISTS}
        for rank, source in enumerate(pool, 1):
            _require(source["screen_rank"] == rank, "Changed screen order")
            estimate = source["horizons"][name]
            vote = estimate["judgment"]
            row = {k: v for k, v in source.items() if k != "horizons"}
            row.update(original=vote, expected_gross=estimate["expected_gross"], forecast=estimate)
            slots = dict.fromkeys(LISTS)
            quantity = gain = limit = None
            reason = "missing_direction"
            if source["direction_probability"] is not None:
                if rank <= 3:
                    slots["original"] = rank
                reason = vote
                if vote == "kept":
                    summary["positive"] += 1
                    summary["original_positive"] += rank <= 3
                    if len(offers["qualified"]) < 3:
                        slots["qualified"] = len(offers["qualified"]) + 1
                    quantity, gain, reason = _proposal(view, row, terms, initial)
                    if reason == "size_below_lot":
                        # Test the identical ticket without the stop allowance
                        # to distinguish a risk refusal from price or volume.
                        capacity = _size(view, row, view.as_of, terms, initial / 10)
                        limit = "stop_budget" if capacity["quantity"] else "cash_or_volume"
                        summary["sizing_limits"][limit] += 1
                    if not reason:
                        summary["feasible"] += 1
                        reason = "slot_limit"
                        if len(offers["affordable"]) < 3:
                            slots["affordable"] = len(offers["affordable"]) + 1
                            reason = "selected"
            for key, slot in slots.items():
                if slot is not None:
                    offers[key].append(dict(row, rank=slot))
                    summary["slots"][key] += 1
                    summary["from_below_third"][key] += rank > 3
            detail = {"signal_date": day, "ticker": row["ticker"], "issuer": row["issuer"], "screen_rank": rank,
                      "direction_probability": source["direction_probability"], "judgment": vote, "reason": reason,
                      "quantity": quantity, "gain": gain, "sizing_limit": limit, **slots}
            summary["reviewed"] += 1
            summary["reasons"][reason] += 1
            if len(summary["details"]) < self.limit:
                summary["details"].append(detail)
            self.digest.update(_encode([detail, estimate]) + b"\n")
        fields = ("rank", "ticker", "issuer", "status", "levels", "stop", "target", "close", "lot_size",
                  "volume", "original", "expected_gross", "sector", "sector_review")
        missing = object()
        _require(len(offers["original"]) == len(original) and all(
            a.get(k, missing) == b.get(k, missing) and type(a.get(k)) is type(b.get(k))
            for a, b in zip(offers["original"], original, strict=True) for k in fields),
            "Original offers differ from the reconstructed screen")
        return offers

    def report(self):
        return {"policy": POLICY, "digest": self.digest.hexdigest(), "preliminary_costs": "normal",
                "reserves_cash": False, "tail_estimates": "historical_reconstruction",
                **{name: {**row, "slots": dict(row["slots"]), "reasons": dict(row["reasons"]),
                          "from_below_third": dict(row["from_below_third"]),
                          "sizing_limits": dict(row["sizing_limits"]),
                          "omitted": row["reviewed"] - len(row["details"])}
                   for name, row in self.summary.items()}}
