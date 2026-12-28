"""Compare historical WATCH screens with and without one verified change of symbol."""

import json
from collections import Counter, deque
from hashlib import sha256
from math import exp
from pathlib import Path
from tempfile import TemporaryDirectory

from .arithmetic import research_arithmetic
from .economics import HORIZON, _venue_terms
from .evidence import EvidenceMarket, _require
from .provenance import implementation_pin
from .rename_history import check_plan, first_close, overlay
from .rename_metrics import summarize
from .research import _rank
from .shortlist import _direction
from .validation import _digest, _encode

_POLICY = "historical-rename-direction-v1"


def _freeze(rows, fit):
    # Apply the same liquidity ceiling in both arms and rerank after displacement.
    pool = sorted((r.copy() for r in rows if r["status"] == "WATCH"),
                  key=lambda r: (-r["features"]["mean_traded_value_20_proxy"], r["ticker"]))[:500]
    for row in pool:
        row["components"] = {}
    _rank(pool, "full")
    for row in pool:
        row["probability"] = None
        if fit is not None:
            logit = fit["intercept"] + fit["slope"] * (row["score"] / 100 - .5)
            row["probability"] = 1 / (1 + exp(-logit))
    field = "probability" if fit is not None else "score"
    return {r["ticker"]: {"issuer": r["issuer"], "rank": i, "probability": r["probability"],
                          "prior": fit["prior"] if fit else None, "close": r["close"], "stop": r["stop"]}
            for i, r in enumerate(sorted(pool, key=lambda r: (-r[field], r["ticker"])), 1)}


def _grade(market, index, pair, terms):
    day = market.sessions[index]
    period = market.sessions[index + 1:index + HORIZON + 1]
    view = market._outcome_market(period[-1]) if len(period) == HORIZON else None
    for rows in pair:
        for key, row in rows.items():
            for name, case in terms.items():
                row[name] = (_direction(view, dict(row, ticker=key), day, period, case)
                             if view is not None else "pending")
            del row["close"], row["stop"]


def _changes(market, changes):
    result = {}
    for index, row in changes:
        status = first_close(market, index, row)
        result[row["new"]] = {k: row[k] for k in ("date", "old", "new")}
        result[row["new"]].update(status=status, feature_dates=0, breaks=Counter())
    return result


@research_arithmetic()
def review_renames(market, plan):
    """Replay the original market and a temporary feature projection at every historical decision."""
    _require(isinstance(market, EvidenceMarket) and market.selector == "full"
             and market.as_of == market.sessions[-1] and market.evidence.cutoff == market.evidence.standard_decision,
             "Supply daily evidence at a scheduled decision with --selector full")
    market = market.reproject()
    start, changes = check_plan(market, plan)
    checks = _changes(market, changes)
    terms = {k: _venue_terms(market, multiple=i) for i, k in enumerate(("normal", "doubled"), 1)}
    trials, decisions, details = [], sha256(), deque(maxlen=20)
    for index in range(start, len(market.sessions)):
        prefix = market.at(index)
        day = prefix.as_of
        active = [(i, row) for i, row in changes if 0 <= index - i < market.lookback - 1
                  and checks[row["new"]]["status"] == "linked"]
        projection, states = overlay(prefix, active, market.lookback) if active else (None, {})
        for ticker, state in states.items():
            if state == "linked":
                checks[ticker]["feature_dates"] += 1
            else:
                checks[ticker]["breaks"][state] += 1
        rows = market.candidates(index)
        variant = projection.market(market.min_turnover, selector="full").candidates(index) if projection else rows
        fits = plan["annual"].get(str(day.year), {})
        original, linked = _freeze(rows, fits.get("original")), _freeze(variant, fits.get("linked"))
        # Bind both complete screens before inspecting any subsequent observations.
        decision_id = _digest([_POLICY, str(day), fits, original, linked, states])
        decisions.update(decision_id.encode("ascii"))
        if original != linked:
            details.append({"signal_date": str(day), "decision_id": decision_id,
                            "original": list(original)[:3], "linked": list(linked)[:3],
                            "added": sorted(linked.keys() - original.keys()),
                            "displaced": sorted(original.keys() - linked.keys())})
        _grade(market, index, (original, linked), terms)
        trials.append((day, original, linked))
    context = market.context()
    implementation = implementation_pin()
    return {"format": 1, "kind": _POLICY, "context": context, "historical_only": True,
            "implementation": implementation,
            "review_id": _digest([_POLICY, implementation, context["input_id"], market.min_turnover, plan]),
            "decision_id": decisions.hexdigest(), "start": plan["start"], "model_years": sorted(plan["annual"]),
            "changes": list(checks.values()), "recent_differences": list(details),
            **summarize(trials),
            "limitations": [
                "Supplied identity records, quoted previous closes and annual model histories are unverified.",
                "Only features use the preceding ticker. Each opening and fifth close uses the original listing.",
                "Overlapping historical windows measure price direction. Net profitability and live accuracy are unknown.",
            ]}


def write_rename_demo(output: Path, venue: str) -> dict:
    """Write a fictional change and matching raw market without replacing any existing file."""
    from .demo import write_evidence_demo
    from .study import _outside_forecast_book

    _outside_forecast_book(output)
    suffix = ".renames.json"
    _require(output.name.endswith(suffix), "Use a new .renames.json file")
    evidence = output.with_name(output.name.removesuffix(suffix) + ".evidence.json")
    _require(not output.exists() and not evidence.exists(), "Choose two new demo paths")
    with TemporaryDirectory() as folder:
        temporary = Path(folder) / "bars.json"
        write_evidence_demo(temporary, venue)
        data = json.loads(temporary.read_text(encoding="utf-8"))
    prior, first = data["sessions"][-15:-13]
    listing = data["listings"][0]
    old, new = listing["ticker"], data["exchange"] + ":0017.A"
    data["listings"].append(dict(listing, ticker=new, **{"from": first["date"], "known_at": first["open"]}))
    listing["through"] = prior["date"]
    price = next(row["close"] for row in data["bars"] if row["ticker"] == old and row["date"] == prior["date"])
    for row in data["bars"]:
        if row["ticker"] == old and row["date"] >= first["date"]:
            row["ticker"] = new
    for row in data["sentiment"]:
        if row["ticker"] == old:
            row["ticker"] = new
    change = {"old": old, "new": new, "issuer": listing["issuer"], "date": first["date"],
              "old_id": "demo-17", "new_id": "demo-17", "previous_close": price,
              "old_received_at": prior["decision"], "new_received_at": first["decision"]}
    plan = {k: data[k] for k in ("source_id", "calendar_id", "exchange")}
    plan.update(format=1, start=data["sessions"][-16]["date"], changes=[change], annual={})
    for path, document in ((evidence, data), (output, plan)):
        with path.open("x", encoding="utf-8") as stream:
            stream.write(_encode(document).decode("utf-8") + "\n")
    return {"synthetic": True, "exchange": data["exchange"], "as_of": data["sessions"][-1]["date"],
            "evidence": str(evidence), "renames": str(output)}
