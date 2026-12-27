"""Reserve long-horizon offers against cash and holdings at one original close."""

from collections import Counter
from dataclasses import replace
from decimal import Decimal
from itertools import permutations

from .economics import (
    _GAP,
    _cash_arithmetic,
    _correlation_gate,
    _decimal,
    _prior_returns,
    _reservation_cost,
    _size,
    _Terms,
)
from .evidence import EvidenceMarket, _require


class _Returns:
    """One adjusted history per signal view, shared across portfolio scenarios."""

    def __init__(self, view):
        self.view = view
        self.series = view.signal_series(len(view.sessions) - 1)
        self.days = view.sessions[-127:]
        self.returns = {}
        self.pairs = {}

    def _values(self, ticker):
        if ticker not in self.returns:
            bars = self.series.get(ticker, {})
            self.returns[ticker] = _prior_returns(bars, self.days, ticker) if len(self.days) == 127 else None
        return self.returns[ticker]

    def gate(self, ticker, slots):
        evidence = self.view.evidence
        for other, issuer in slots:
            # A reassigned symbol must never substitute a different issuer's
            # history for the security held from an earlier decision.
            if (evidence.issuers.get(other) != issuer
                    or "ambiguous_listing" in evidence.blocked.get(other, ())):
                return "correlation_unknown"
            pair = tuple(sorted((ticker, other)))
            if pair not in self.pairs:
                self.pairs[pair] = _correlation_gate(self._values(ticker), [self._values(other)])
            if self.pairs[pair]:
                return self.pairs[pair]
        return None


def _projected_gain(ordinary, row, quantity):
    """Price the original forecast at the low end of the allowed opening band.

    Small tickets can face larger proportional costs. Include slippage on both
    legs and the more expensive of a fresh or shared session invoice. A stress
    run changes the affordable quantity, never the forecast or hurdle rates.
    """
    opening = _decimal(row["close"]) * (1 - _GAP)
    entry = opening * (1 + ordinary.slip)
    sale = opening * (1 + _decimal(row["expected_gross"]))
    _, loss = _reservation_cost(ordinary, entry, quantity, sale)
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
    if ticker in evidence.sector_reviews and (
            evidence.sector_reviews[ticker] != "current" or row.get("sector_review") != "current"
            or sector != evidence.sectors[ticker]):
        return "sector_unavailable"
    return None


def _attempt(view, order, held, terms, ordinary, limits, returns, retain, quantity_check):
    base, gross, risk = limits
    sectors = Counter()
    slots = [(item["ticker"], item["issuer"]) for item in held]
    tickers = {ticker for ticker, _ in slots}
    issuers = {issuer for _, issuer in slots}
    for item in held:
        sectors[item.get("sector")] += item["exposure"]
    plans, gain = {}, Decimal(0)
    for rank, row in enumerate(order, 1):
        ticker, issuer, sector = row["ticker"], row["issuer"], row.get("sector")
        if ticker in tickers:
            reason = "duplicate_ticker"
        elif issuer in issuers:
            reason = "duplicate_issuer"
        elif gross <= 0 or risk <= 0:
            reason = "budget_limit"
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
                projected = _projected_gain(ordinary, row, plan["quantity"])
                if projected <= 0:
                    reason = "cost_hurdle"
                else:
                    if quantity_check is not None:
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


def _amount(value):
    return type(value) is Decimal and value.is_finite() and value >= 0


@_cash_arithmetic()
def allocate(view: EvidenceMarket, offers, held, terms, cash, equity, peak, initial, *,
             allocation="rank", returns_cache=None, quantity_check=None) -> list[dict]:
    """Return one plan per original offer. The caller supplies dated holdings.

    Pass the same initially empty returns_cache only within a single signal
    view. The optional optimizer compares at most six original orderings on
    their total projected local gains, without observing any later prices.
    A quantity check receives the signal date, ticker, proposed shares and
    close for each otherwise admissible proposal. It must return a boolean.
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
    previous = 0
    for row in offers:
        rank, move = row.get("rank"), row.get("expected_gross")
        _require(type(rank) is int and previous < rank <= 3 and row.get("status") == "WATCH"
                 and row.get("ticker") and row.get("issuer") and type(row.get("volume")) is int
                 and row["volume"] > 0 and type(move) in (int, float, Decimal)
                 and _decimal(move).is_finite() and move >= -1, "Expected original ordered WATCH forecasts")
        previous = rank
    if not offers:
        return []
    cache = {} if returns_cache is None else returns_cache
    if not cache:
        cache["returns"] = _Returns(view)
    returns = cache.get("returns")
    _require(isinstance(returns, _Returns) and returns.view is view, "Returns cache belongs to another signal")
    # Carry all ledger digits through the last proposed lot. Rounding the
    # remaining loss allowance upward can admit one extra share.
    base = min(initial, equity)
    gross = min(cash, base / 5 - sum(item["exposure"] for item in held))
    risk = min(base / 100, equity - peak * Decimal(".9")) - sum(item["risk"] for item in held)
    ordinary = terms if terms.multiple == 1 else replace(terms, multiple=1)
    # The input has strictly ascending original ranks. permutations preserves
    # that lexicographic order and max keeps the first exact tie.
    orders = permutations(offers) if allocation == "optimize" else (offers,)
    results = (_attempt(view, order, held, terms, ordinary, (base, gross, risk), returns,
                        allocation == "rank", quantity_check) for order in orders)
    _, best = max(results, key=lambda result: result[0])
    return [best[row["rank"]] for row in offers]
