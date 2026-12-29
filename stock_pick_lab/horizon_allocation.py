"""Reserve long-horizon offers against cash and holdings at one original close."""

from collections import Counter
from dataclasses import replace
from decimal import Decimal
from itertools import permutations
from types import MappingProxyType

from .economics import (
    _GAP,
    _cash_arithmetic,
    _correlation_gate,
    _decimal,
    _prior_returns,
    _reservation_cost,
    _sector_snapshot,
    _size,
    _Terms,
)
from .evidence import EvidenceMarket, _require
from .order_review import proposal


class _Returns:
    """One adjusted history per signal view, shared across portfolio scenarios."""

    def __init__(self, view):
        self.view = view
        evidence = view.evidence
        self._source = evidence._source
        self._listings = list(self._source.listings)
        self._reviews = self._source.sector_reviews
        self._day = view.as_of
        self._decision, self._assignments, self._claims = _sector_snapshot(evidence, self._day)
        self._bars = list(evidence.bars)
        series = view.signal_series(len(view.sessions) - 1)
        self.series = MappingProxyType({key: MappingProxyType(dict(bars)) for key, bars in series.items()})
        self.days = view.sessions[-127:]
        self._returns = {}
        self._pairs = {}

    def check(self):
        """A shared cache is valid only while its original signal inputs remain intact."""
        evidence = self.view.evidence
        source = evidence._source
        _require(source is self._source and self._day == self.view.as_of == evidence.as_of
                 and self._decision == source.calendar[self._day].decision == evidence.cutoff
                 and self.days == self.view.sessions[-127:] == evidence.sessions[-127:]
                 and self._bars == evidence.bars and self._claims == evidence._sector_claims,
                 "Changed signal history or decision")
        if self._listings != source.listings or self._reviews != source.sector_reviews:
            _require(_sector_snapshot(evidence, self._day) == (self._decision, self._assignments, self._claims),
                     "Changed signal sector or listing history")
        _require(evidence.issuers.keys() == self._assignments.keys(), "Changed signal listing identities")
        for key, assignment in self._assignments.items():
            blocked = evidence.blocked.get(key, ())
            current = (evidence.issuers.get(key), evidence.sectors.get(key), evidence.sector_reviews.get(key))
            if "ambiguous_listing" in blocked or "listing_ineligible" in blocked:
                current = None
            _require(current == assignment, "Changed signal listing or sector")

    def _values(self, ticker):
        if ticker not in self._returns:
            bars = self.series.get(ticker, {})
            self._returns[ticker] = _prior_returns(bars, self.days, ticker) if len(self.days) == 127 else None
        return self._returns[ticker]

    def gate(self, ticker, slots):
        evidence = self.view.evidence
        for other, issuer in slots:
            # A reassigned symbol must never substitute a different issuer's
            # history for the security held from an earlier decision.
            if (evidence.issuers.get(other) != issuer
                    or "ambiguous_listing" in evidence.blocked.get(other, ())):
                return "correlation_unknown"
            pair = tuple(sorted((ticker, other)))
            if pair not in self._pairs:
                self._pairs[pair] = _correlation_gate(self._values(ticker), [self._values(other)])
            if self._pairs[pair]:
                return self._pairs[pair]
        return None


def _projected_gain(hurdle, row, quantity):
    """Price the original forecast at the low end of the allowed opening band.

    Small tickets can face larger proportional costs. Include slippage on both
    legs and the more expensive of a fresh or shared session invoice. The
    hurdle schedule is independent of the account's execution costs.
    """
    if row["expected_gross"] < -1:
        return None
    opening = _decimal(row["close"]) * (1 - _GAP)
    entry = opening * (1 + hurdle.slip)
    sale = opening * (1 + _decimal(row["expected_gross"]))
    _, loss = _reservation_cost(hurdle, entry, quantity, sale)
    return -loss


def _verify(plan, row, terms, budget, allowance):
    qty = plan["quantity"]
    ceiling = _decimal(row["close"]) * (1 + _GAP)
    lot = row.get("lot_size", terms.lot_size)
    _require(plan["ticker"] == row["ticker"] and type(qty) is int and 0 < qty <= row["volume"] // 100
             and qty % lot == 0, "Invalid reservation identity or quantity")
    debit, loss = _reservation_cost(terms, ceiling, qty, _decimal(row["stop"]))
    _require(0 < debit <= budget and 0 < loss <= allowance
             and (debit, loss) == (plan["reserved"], plan["planned_stop_loss"]),
             "Invalid cash or stop-loss reservation")


def _listing_gate(evidence, row):
    ticker, sector = row["ticker"], row.get("sector")
    if (evidence.issuers.get(ticker) != row["issuer"]
            or "ambiguous_listing" in evidence.blocked.get(ticker, ())):
        return "issuer_changed"
    if "sector_review" in row and (row["sector_review"] != "current" or not sector):
        return "sector_unavailable"
    if evidence.sectors.get(ticker) is not None and sector != evidence.sectors[ticker]:
        return "sector_unavailable"
    if ticker in evidence.sector_reviews and (
            evidence.sector_reviews[ticker] != "current" or row.get("sector_review") != "current"
            or sector != evidence.sectors[ticker]):
        return "sector_unavailable"
    return None


def _smaller(row, hurdle, quantity):
    lot = row.get("lot_size", hurdle.lot_size)
    _require(type(lot) is int and lot > 0 and quantity >= lot and quantity % lot == 0,
             "Expected a positive whole-lot proposal")
    return quantity - lot


def _attempt(view, order, held, terms, hurdle, limits, returns, retain, quantity_check, lot_filter, cash_order=None):
    base, gross, risk = limits
    sectors = Counter()
    slots = [(item["ticker"], item["issuer"]) for item in held]
    tickers = {ticker for ticker, _ in slots}
    issuers = {issuer for _, issuer in slots}
    sector_gap = False
    for item in held:
        # Retain the original attribution in the ledger. A newer dated
        # classification changes only the room for additional exposure.
        ticker, sector = item["ticker"], item.get("sector")
        if ticker in view.evidence.sector_reviews and view.evidence.issuers.get(ticker) == item["issuer"]:
            sector = view.evidence.sectors.get(ticker)
            if view.evidence.sector_reviews[ticker] != "current" or not sector:
                sector_gap = True
        sectors[sector] += item["exposure"]
    plans, gain = {}, Decimal(0)
    for rank, row in enumerate(order, 1):
        ticker, issuer, sector = row["ticker"], row["issuer"], row.get("sector")
        if ticker in tickers:
            reason = "duplicate_ticker"
        elif issuer in issuers:
            reason = "duplicate_issuer"
        elif gross <= 0 or risk <= 0:
            reason = "budget_limit"
        elif sector_gap:
            reason = "held_sector_unavailable"
        elif sector and sectors[sector] >= base / 10:
            reason = "sector_limit"
        else:
            reason = _listing_gate(view.evidence, row) or returns.gate(ticker, slots)
        if not reason:
            # The rank control keeps a correlation slot on failed sizing or
            # forecast tests. No other limit is consumed by those failures.
            if retain:
                slots.append((ticker, issuer))
            budget = min(gross, base / 10 - (sectors[sector] if sector else 0))
            allowance = min(risk, base / 200)
            plan = _size(view, row, view.as_of, terms, budget, allowance)
            if not plan["quantity"]:
                reason = plan["reason"]
            else:
                _verify(plan, row, terms, budget, allowance)
                if cash_order is not None:
                    # A net cash prediction is tied to one exact lot and fee
                    # schedule. A smaller order needs a different forecast.
                    quantity, projected = cash_order
                    if plan["quantity"] != quantity:
                        plans[row["rank"]] = {"ticker": ticker, "quantity": 0,
                                              "reason": "forecast_quantity_changed", "allocation_rank": rank}
                        continue
                else:
                    projected = _projected_gain(hurdle, row, plan["quantity"])
                if projected is None or projected <= 0:
                    plans[row["rank"]] = {"ticker": ticker, "quantity": 0, "reason": "cost_hurdle",
                                          "proposed_quantity": plan["quantity"], "allocation_rank": rank}
                    continue
                else:
                    if lot_filter or quantity_check is not None:
                        if lot_filter:
                            smaller = _smaller(row, hurdle, plan["quantity"])
                            approved = smaller > 0 and _projected_gain(hurdle, row, smaller) > 0
                        else:
                            approved = quantity_check(view.as_of, ticker, plan["quantity"], row["close"])
                        _require(type(approved) is bool, "Quantity check must return a boolean")
                        if not approved:
                            plans[row["rank"]] = {"ticker": ticker, "quantity": 0, "reason": "quantity_veto",
                                                  "proposed_quantity": plan["quantity"], "allocation_rank": rank}
                            continue
                    if not retain:
                        slots.append((ticker, issuer))
                    tickers.add(ticker)
                    issuers.add(issuer)
                    gross -= plan["reserved"]
                    risk -= plan["planned_stop_loss"]
                    sectors[sector] += plan["reserved"]
                    gain += projected
                    plans[row["rank"]] = dict(plan, allocation_rank=rank)
                    continue
        plans[row["rank"]] = {"ticker": ticker, "quantity": 0, "reason": reason, "allocation_rank": rank}
    return gain, plans


def _review(row, plan, hurdle):
    qty = plan.get("proposed_quantity", plan["quantity"] or None)
    reason = plan["reason"]
    if plan["quantity"]:
        stage = "reserved"
    elif reason == "cost_hurdle":
        stage = "cost_hurdle"
    elif reason == "quantity_veto":
        stage = "quantity"
    elif reason in ("size_below_lot", "invalid_stop", "costs_unknown"):
        stage = "sizing"
        if reason == "size_below_lot":
            qty = 0
    else:
        stage = "portfolio"
    detail = proposal(row, stage, qty, hurdle)
    if qty:
        _require((detail["gain"] is None or Decimal(detail["gain"]) <= 0) == (stage == "cost_hurdle"),
                 "Inconsistent proposal and cost hurdle")
    if stage in ("reserved", "quantity"):
        smaller = _smaller(row, hurdle, qty)
        # Reprice both invoices. Fixed charges, minimums and rounding need
        # not scale with quantity, even when the hurdle stays fixed.
        test = proposal(row, "projection", smaller, hurdle)
        status = "single_lot" if not smaller else "positive" if Decimal(test["gain"]) > 0 else "nonpositive"
        detail["one_lot_less"] = {"status": status, "lot_size": qty - smaller, "quantity": smaller,
                                  "gain": test["gain"], "charges": test["charges"]}
    return detail


def _amount(value):
    return type(value) is Decimal and value.is_finite() and value >= 0


@_cash_arithmetic()
def allocate(view: EvidenceMarket, offers, held, terms, cash, equity, peak, initial, *,
             allocation="rank", returns_cache=None, quantity_check=None, order_review=False,
             gross_fit=False, lot_filter=False, stress_hurdle=False, cash_order=None) -> list[dict]:
    """Return one plan per original offer. The caller supplies dated holdings.

    Pass the same initially empty returns_cache only within a single signal
    view. The optional optimizer compares at most six original orderings on
    their total projected local gains, without observing any later prices.
    A quantity check receives the signal date, ticker, proposed shares and
    close for each otherwise admissible proposal. It must return a boolean.
    The experimental stress hurdle doubles the projected costs at each
    actual proposed quantity. Reservations always use the account's terms.
    """
    _require(isinstance(view, EvidenceMarket) and view.as_of == view.sessions[-1] == view.evidence.as_of
             and view.sessions == view.evidence.sessions
             and view.evidence.cutoff == view.evidence.standard_decision, "Use the original signal decision")
    _require(all(map(_amount, (cash, equity, peak, initial))) and initial > 0 and peak >= max(initial, equity),
             "Invalid signal cash, equity, initial capital or peak")
    _require(isinstance(terms, _Terms) and type(terms.multiple) is int and terms.multiple in (1, 2),
             "Use ordinary or doubled venue terms")
    _require(all(_amount(item.get("risk")) and _amount(item.get("exposure"))
                 and item.get("ticker") and item.get("issuer") for item in held), "Invalid standing position")
    _require(allocation in ("rank", "skip", "optimize"), "Unknown allocation policy")
    _require(quantity_check is None or callable(quantity_check), "Invalid quantity check")
    _require(type(lot_filter) is bool and not (lot_filter and quantity_check is not None),
             "Use only one quantity check per account")
    _require(type(order_review) is bool and type(gross_fit) is bool, "Invalid order review or gross fit")
    _require(type(stress_hurdle) is bool and (not stress_hurdle or (
        order_review and quantity_check is None and not lot_filter and not gross_fit)),
        "A stressed hurdle needs an independent order review")
    if cash_order is not None:
        _require(type(cash_order) is tuple and len(cash_order) == 2 and type(cash_order[0]) is int
                 and cash_order[0] > 0 and _amount(cash_order[1]) and cash_order[1] > 0
                 and len(offers) == 1 and allocation == "rank" and quantity_check is None
                 and not any((stress_hurdle, gross_fit, order_review, lot_filter)),
                 "Expected one positive frozen cash estimate for the proposed quantity")
    previous = 0
    for row in offers:
        rank, move = row.get("rank"), row.get("expected_gross")
        _require(type(rank) is int and previous < rank <= 3 and row.get("status") == "WATCH"
                 and row.get("ticker") and row.get("issuer") and type(row.get("volume")) is int
                 and row["volume"] > 0 and (cash_order is not None or
                 (type(move) in (int, float, Decimal) and _decimal(move).is_finite() and (gross_fit or move >= -1))),
                 "Expected original ordered WATCH forecasts")
        previous = rank
    if not offers:
        return []
    cache = {} if returns_cache is None else returns_cache
    if not cache:
        cache["returns"] = _Returns(view)
    returns = cache.get("returns")
    _require(isinstance(returns, _Returns) and returns.view is view, "Returns cache belongs to another signal")
    returns.check()
    # Carry all ledger digits through the last proposed lot. Rounding the
    # remaining loss allowance upward can admit one extra share.
    base = min(initial, equity)
    gross = min(cash, base / 5 - sum(item["exposure"] for item in held))
    risk = min(base / 100, equity - peak * Decimal(".9")) - sum(item["risk"] for item in held)
    multiple = 2 if stress_hurdle else 1
    hurdle = terms if terms.multiple == multiple else replace(terms, multiple=multiple)
    # The input has strictly ascending original ranks. permutations preserves
    # that lexicographic order and max keeps the first exact tie.
    orders = permutations(offers) if allocation == "optimize" else (offers,)
    results = (_attempt(view, order, held, terms, hurdle, (base, gross, risk), returns,
                        allocation == "rank", quantity_check, lot_filter, cash_order) for order in orders)
    _, best = max(results, key=lambda result: result[0])
    returns.check()
    for row in offers:
        plan = best[row["rank"]]
        if order_review:
            plan["order_review"] = _review(row, plan, hurdle)
        if plan["reason"] == "cost_hurdle":
            del plan["proposed_quantity"]
    return [best[row["rank"]] for row in offers]
