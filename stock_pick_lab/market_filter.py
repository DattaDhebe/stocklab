"""Two dated market observations for each signal, shared across hypothetical accounts."""

from collections import Counter, deque
from copy import deepcopy
from hashlib import sha256

from .evidence import EvidenceMarket, _require
from .market_conditions import market_conditions
from .market_coverage import diagnose, proposal_coverage, totals
from .validation import _digest, _encode

TIMINGS = ("prior_market", "same_market")
_POLICY = "two-index-market-replay-v1"


def _observation(view, index):
    record = market_conditions(view, index)
    _require(record["as_of"] == str(view.sessions[index]) and record["exchange"] == view.exchange
             and record["status"] in ("allowed", "refused", "unavailable")
             and bool(record["reasons"]) == (record["status"] != "allowed")
             and record["digest"] == _digest({k: v for k, v in record.items() if k != "digest"}),
             "Market observation differs from the required session or its evidence")
    return record


def current_conditions(market):
    """Explain both market checks without changing any stock signal or recommendation."""
    _require(isinstance(market, EvidenceMarket) and market.as_of == market.sessions[-1],
             "Use dated evidence at a scheduled close for market context")
    last = len(market.sessions) - 1
    return {"policy": _POLICY, "signal_date": str(market.as_of), "changes_picks": False,
            "prior_market": _observation(market, last - 1) if last else None,
            "same_market": _observation(market, last)}


class FilterHistory:
    """Record once per date. A gap in the signal schedule cannot change the lag."""

    def __init__(self, limit):
        self.last, self.previous = -1, None
        self.days = 0
        self.counts = {k: Counter() for k in TIMINGS}
        self.coverage = {k: Counter() for k in TIMINGS}
        self.details = deque(maxlen=limit)
        self.digest = sha256(_POLICY.encode())

    def record(self, view):
        i = len(view.sessions) - 1
        _require(i > 0 and i > self.last and view.sessions[i] == view.as_of,
                 "Market filters require a prior session and chronological signals")
        earlier = self.previous if i == self.last + 1 else _observation(view, i - 1)
        _require(earlier["as_of"] == str(view.sessions[i - 1]), "Stale market observation")
        self.previous = _observation(view, i)
        self.last = i
        self.days += 1
        pair = {"signal_date": str(view.as_of), "prior_market": earlier, "same_market": self.previous}
        for key in TIMINGS:
            self.counts[key][pair[key]["status"]] += 1
            gap = diagnose(pair[key])
            if gap:
                self.coverage[key][gap["outcome"]] += 1
        self.digest.update(_encode(pair) + b"\n")
        self.details.append(pair)
        return deepcopy(pair)

    def report(self):
        return {"policy": _POLICY, "observations": self.days, "digest": self.digest.hexdigest(),
                "details": deepcopy(list(self.details)), "omitted": self.days - len(self.details),
                "coverage": {k: totals(self.coverage[k], self.counts[k]["unavailable"]) for k in TIMINGS},
                **{key: {state: counts[state] for state in ("allowed", "refused", "unavailable")}
                   for key, counts in self.counts.items()}}


class MarketDecisions:
    """Retain one check for each original proposal that passed earlier vetoes."""

    def __init__(self, timing):
        self.timing = timing
        self.proposals = {}
        self.missing = {}

    def observe(self, original, day, offers, pair):
        _require(pair is not None and pair["signal_date"] == str(day), "Expected dated market conditions")
        condition = pair[self.timing]
        gap = diagnose(condition)
        for row in offers:
            if original.veto(row, day):
                continue
            key = str(day), row["ticker"], row["issuer"]
            _require(key not in self.proposals, "Duplicate market-filter proposal")
            self.proposals[key] = {"rank": row["rank"], "status": condition["status"],
                                   "reasons": condition["reasons"], "as_of": condition["as_of"]}
            if gap:
                self.missing[key] = gap

    def veto(self, day, row):
        decision = self.proposals.get((str(day), row["ticker"], row["issuer"]))
        _require(decision is not None and decision["rank"] == row["rank"], "Unmatched market-filter decision")
        return None if decision["status"] == "allowed" else "market_" + decision["status"]

    def report(self, original, filtered, settled, detail):
        from .market_attribution import attribute

        counts = Counter(d["status"] for d in self.proposals.values())
        reasons = Counter(r for d in self.proposals.values() for r in d["reasons"])
        audit = attribute(original, filtered, self.proposals, detail) if settled else None
        return {"proposals": len(self.proposals), "allowed": counts["allowed"], "refused": counts["refused"],
                "unavailable": counts["unavailable"], "reasons": dict(sorted(reasons.items())),
                "coverage": proposal_coverage(self.missing, self.proposals, original, audit, detail),
                "attribution": audit}
