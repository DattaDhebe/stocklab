"""Forecast at the original reservation, measure only settled shared-account sales."""

from collections import Counter, deque
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction

from .evidence import _require
from .horizon_account_metrics import _value

_INPUTS = {"profit", "sale_rise", "prior"}


def check_inputs(row):
    _require("quantity_inputs" in row, "Missing closing quantity forecast inputs")
    values = row["quantity_inputs"]
    if values is None:
        _require(row["original"] == row["refit"] == "abstained", "Missing scored quantity inputs")
        return
    _require(isinstance(values, dict) and values.keys() == _INPUTS and all(
        type(value) is Decimal and value.is_finite() and 0 <= value <= 1 and value.as_tuple().exponent >= -1300
        for value in values.values()), "Expected exact closing probabilities")


@dataclass(frozen=True, slots=True)
class _Proposal:
    state: str
    issued: bool
    supported: bool
    profit: Fraction
    prior: Fraction
    probability: Fraction | None


class _Summary:
    def __init__(self):
        self.counts = Counter()
        self.errors = dict.fromkeys(("refit", "prior", "quantity"), Fraction())

    def add(self, proposal, state, sale):
        counts = self.counts
        counts["proposed"] += 1
        counts[proposal.state] += 1
        if not proposal.issued:
            return
        counts["issued"] += 1
        counts["issued_without_estimate"] += not proposal.supported
        counts[state] += 1
        if state != "completed":
            return
        win = sale["net_pnl"] > 0
        counts["wins"] += win
        if not proposal.supported:
            counts["unsupported"] += 1
            return
        counts["scored"] += 1
        counts["scored_wins"] += win
        for model in self.errors:
            probability = proposal.profit if model == "refit" else (
                proposal.prior if model == "prior" else proposal.probability)
            self.errors[model] += (probability - win)**2

    def report(self):
        c, e = self.counts, self.errors
        n = c["scored"]
        comparable = n > 0 and not c["unsupported"]
        return {
            **{k: c[k] for k in ("proposed", "issued", "issued_without_estimate", "unfilled", "open", "pending",
                                     "unresolved", "completed", "wins", "scored", "scored_wins", "unsupported")},
            "stressed_gate": {k: c[k] for k in ("above_prior", "tie", "below_prior", "unavailable")},
            "stressed_vetoed": c["tie"] + c["below_prior"], "stressed_unsupported": c["unavailable"],
            "brier": {k: _value(v / n) if n else None for k, v in e.items()},
            "lower_brier": e["quantity"] < e["refit"] if comparable else None,
            "no_higher_brier": e["quantity"] <= e["refit"] if comparable else None,
        }


class QuantityAudit:
    """Use independent estimates at each size. Only the selected ordering enters the audit."""

    def __init__(self, pools, name, terms, first_year, veto, detail):
        self.pools, self.name, self.terms = pools, name, terms
        self.stressed = terms if terms.multiple == 2 else replace(terms, multiple=2)
        self.first_year, self.veto = first_year, veto
        self.orders = {}
        self.recent = deque(maxlen=detail)
        self.years = set()
        self.cache = {}

    def begin(self, day, offers):
        self.day = day
        self.years.add(day.year)
        self.rows = {row["ticker"]: row for row in offers}
        self.cache.clear()
        return self._approve if self.veto else None

    def _estimate(self, row, quantity, terms):
        key = row["ticker"], quantity, terms.multiple
        if key not in self.cache:
            rise = row["quantity_inputs"]["sale_rise"]
            estimate = self.pools.estimate(self.name, self.day, row["close"], quantity, terms, rise)
            probability = getattr(estimate, "probability", False)
            _require(callable(getattr(estimate, "report", None)) and (probability is None
                     or type(probability) is Fraction and 0 <= probability <= rise),
                     "Invalid closing quantity probability")
            self.cache[key] = estimate
        return self.cache[key]

    def _approve(self, day, ticker, quantity, close):
        row = self.rows[ticker]
        _require(day == self.day and row["close"] == close, "Changed closing quantity inputs")
        probability = self._estimate(row, quantity, self.stressed).probability
        return probability is not None and probability > row["quantity_inputs"]["prior"]

    def register(self, row, plan):
        """Observe each winning plan without modifying the control's decision or ledger."""
        if not plan["quantity"] and plan["reason"] != "quantity_veto":
            return
        issued = plan["quantity"] > 0
        quantity = plan["quantity"] if issued else plan["proposed_quantity"]
        inputs = row["quantity_inputs"]
        prior = Fraction(inputs["prior"])
        actual = self._estimate(row, quantity, self.terms)
        stressed = self._estimate(row, quantity, self.stressed)
        p = stressed.probability
        state = "unavailable" if p is None else "above_prior" if p > prior else "tie" if p == prior else "below_prior"
        _require(issued == (not self.veto or state == "above_prior"), "Quantity decision differs from estimate")
        if not issued and p is None:
            plan["reason"] = "quantity_unavailable"
        key = self.day.isoformat(), row["ticker"], row["issuer"]
        _require(key not in self.orders, "Duplicate quantity proposal")
        self.orders[key] = _Proposal(state, issued, actual.probability is not None,
                                     Fraction(inputs["profit"]), prior, actual.probability)
        if self.recent.maxlen:
            self.recent.append({"signal_date": key[0], "ticker": key[1], "issuer": key[2], "rank": row["rank"],
                                "quantity": quantity, "issued": issued, "reason": None if issued else plan["reason"],
                                "prior": float(prior), "refit": float(inputs["profit"]), "gate": state,
                                "actual": actual.report(), "stressed": stressed.report()})

    def report(self, book):
        samples = {key: _Summary() for key in ("all", "warmup", "main", "follow_up")}
        years = {year: _Summary() for year in sorted(self.years)}
        sales = {(s["signal_date"], s["ticker"], s["issuer"]): s for s in book.sales}
        for key, order in self.orders.items():
            state, reason, _ = book.trail[key]
            if state in ("reservation", "entry"):
                state = "unresolved" if book.halt else "pending" if state == "reservation" else "open"
            _require(order.issued == (state != "skipped") and (state == "completed") == (key in sales)
                     and (order.issued or reason in ("quantity_veto", "quantity_unavailable")),
                     "Order disposition does not match the forecast")
            year = int(key[0][:4])
            age = year - self.first_year
            groups = [samples["all"], years[year]]
            if 0 <= age <= 3:
                groups.append(samples[("warmup", "main", "main", "follow_up")[age]])
            for group in groups:
                group.add(order, state, sales.get(key))
        counts = samples["all"].counts
        _require(counts["issued"] == book.reserved and counts["unfilled"] == book.unfilled
                 and counts["completed"] == len(sales) == len(book.sales)
                 and counts["unresolved"] + counts["open"] + counts["pending"] == len(book.lots),
                 "Quantity cohorts do not reconcile with the account")
        return {**{k: sample.report() for k, sample in samples.items()},
                "by_signal_year": {str(k): v.report() for k, v in years.items()},
                "last_proposals": list(self.recent)}
