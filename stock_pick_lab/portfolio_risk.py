"""Retrospective single-session checks on a frozen long-only paper account."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from decimal import Decimal, Inexact, InvalidOperation, localcontext
from pathlib import Path

from .arithmetic import research_arithmetic
from .evidence import EvidenceMarket, _clock, _require, _unique
from .provenance import implementation_pin
from .quotes import _LIMIT, _compare, _decimal, _demo_pair, _listing, _threshold

_FIELDS = {"format", "synthetic", "session", "currency", "cash", "unpaid_income", "opening_equity",
           "prior_peak", "daily_loss_bps", "drawdown_bps", "max_gap_pct", "positions", "snapshots"}
_POSITION = {"ticker", "issuer", "quantity"}
_SIDES = ("primary", "secondary")


def _digest(value):
    # Every non-integer numeric input in a successful record is schema-checked.
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      default=lambda d: {"decimal": str(d)})
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def _money(value):
    return format(value, "f").rstrip("0").rstrip(".") if value % 1 else str(int(value))


def _validate(data, market):
    evidence = market.evidence
    _require(isinstance(data, dict) and _FIELDS <= data.keys() <= _FIELDS | {"proposal"}
             and type(data["format"]) is int and data["format"] == 1 and type(data["synthetic"]) is bool,
             "Expected a version 1 paper risk book")
    _require(data["session"] == str(market.as_of) and data["currency"] == evidence.currency,
             "Use the selected session and its settlement currency")
    for key in ("daily_loss_bps", "drawdown_bps"):
        _require(type(data[key]) is int and 1 <= data[key] <= 10000, "Use limits of 1 to 10000 basis points")
    for key in ("cash", "unpaid_income", "opening_equity", "prior_peak"):
        _require(type(data[key]) in (int, Decimal) and 0 <= data[key] <= 10**30, "Invalid account balance")
    _require(0 < data["opening_equity"] <= data["prior_peak"], "Expected a positive basis covered by prior peak")
    rows = data["positions"]
    _require(isinstance(rows, list) and 1 <= len(rows) <= 1000, "Supply 1 to 1000 frozen long positions")
    _require(isinstance(data["snapshots"], list) and 1 <= len(data["snapshots"]) <= 100,
             "Supply 1 to 100 paired snapshots in comparison order")
    requested = {}
    for i, row in enumerate(rows + ([data["proposal"]] if "proposal" in data else [])):
        proposal = i == len(rows)
        fields = _POSITION | {"stop", "entry_cost", "exit_cost"} if proposal else _POSITION
        _require(isinstance(row, dict) and row.keys() == fields, "Invalid position or proposal fields")
        ticker, issuer = _listing(row, evidence.exchange)
        _require(ticker not in requested or proposal and requested[ticker] == issuer,
                 "Duplicate position or conflicting proposal issuer")
        requested[ticker] = issuer
        qty = row["quantity"]
        _require(type(qty) is int and 1 <= qty <= 10**12, "Use positive whole shares")
        if proposal:
            _require(ticker in evidence.lots and qty % evidence.lots[ticker] == 0,
                     "Proposal must use a known whole lot")
            _require(all(type(row[k]) in (int, Decimal) and 0 <= row[k] <= 10**30
                         for k in ("entry_cost", "exit_cost", "stop"))
                     and Decimal("1e-8") <= row["stop"] <= 10**12, "Invalid stop or paper costs")
    return requested


def _inventory(evidence, requested):
    day = evidence.as_of
    if not evidence.calendar_current or day not in evidence._inventory:
        return ["calendar_or_actions_unknown"]
    for ticker, issuer in requested.items():
        if (evidence.issuers.get(ticker) != issuer
                or {"listing_ineligible", "ambiguous_listing"} & set(evidence.blocked.get(ticker, ()))
                or (ticker, day) in evidence._unresolved_actions
                or any(a["ex_date"] == day and not a["known_before_open"]
                       for a in evidence.actions.get(ticker, ()))):
            return ["unresolved_opening_units"]
    return []


def _balance(data, prices, peak, scale, proposal_available):
    # Rebuild from the original quantities. Income contributes once and cannot fund an entry.
    marks, total = [], Decimal(data["cash"]) + data["unpaid_income"]
    for item in data["positions"]:
        price = prices[item["ticker"]]
        value = price * scale * item["quantity"]
        total += value
        marks.append({**item, "raw_price": _money(price), "value": _money(value)})
    peak = max(peak, total)
    opening = Decimal(data["opening_equity"])
    daily = total - opening * (10000 - data["daily_loss_bps"]) / 10000
    drawdown = total - peak * (10000 - data["drawdown_bps"]) / 10000
    breaches = [k for k, margin in (("daily_loss", daily), ("drawdown", drawdown)) if margin <= 0]
    result = {"positions": marks, "equity": _money(total), "peak": _money(peak),
              "loss_from_open": _money(max(0, opening - total)), "drawdown": _money(peak - total),
              "daily_margin": _money(daily), "drawdown_margin": _money(drawdown), "breaches": breaches}
    if proposal_available and (proposal := data.get("proposal")):
        price = prices[proposal["ticker"]]
        units = scale * proposal["quantity"]
        cash = price * units + proposal["entry_cost"]
        loss = (price - proposal["stop"]) * units + proposal["entry_cost"] + proposal["exit_cost"]
        check = ("stop_reached" if price <= proposal["stop"] else
                 "insufficient_cash" if cash > data["cash"] else
                 "loss_budget" if loss >= min(daily, drawdown) else "within_limits")
        result["proposal"] = {"raw_price": _money(price), "cash_required": _money(cash),
                              "loss_at_stop": _money(loss) if price > proposal["stop"] else None,
                              "check": check}
    return result, peak


def _observations(pair, requested, clocks, holdings, problems, proposal_problems):
    _require({r["ticker"]: r["issuer"] for r in pair["rows"]} == requested,
             "Cover exactly the frozen positions and any proposal")
    protection = {}
    prices = {side: {} for side in _SIDES}
    for row in pair["rows"]:
        ticker = row["ticker"]
        reasons = problems if ticker in holdings else proposal_problems
        if "protection" in row:
            _require(ticker in holdings, "Use carried protection only on existing holdings")
            protection[ticker] = row["protection"]
        if row["status"] != "within_tolerance":
            reasons.extend(f"{ticker}/{issue}" for issue in row["reasons"] or [row["status"]])
        for side in _SIDES:
            mark = row[side]
            if not mark:
                continue
            if not mark["event_at"]:
                reasons.append(f"{ticker}/{side}_event_unknown")
                continue
            key, instant = (ticker, side), _clock(mark["event_at"])
            _require(key not in clocks or instant > clocks[key], "Each quote must advance its event time")
            clocks[key] = instant
            prices[side][ticker] = Decimal(mark["price"])
    return prices, protection


def _entry(data, status, balances, protected):
    if "proposal" not in data:
        return "not_requested"
    if status != "clear":
        return status
    if "proposal" not in balances["primary"]:
        return "proposal_unavailable"
    if data["proposal"]["ticker"] in protected:
        return "protection_unresolved"
    outcomes = {b["proposal"]["check"] for b in balances.values()}
    return outcomes.pop() if len(outcomes) == 1 else "proposal_disagreement"


def _review(market, data, prior_risk_id):
    evidence = market.evidence
    requested = _validate(data, market)
    holdings = {row["ticker"]: row["issuer"] for row in data["positions"]}
    eligibility = _inventory(evidence, holdings)
    separate = {k: v for k, v in requested.items() if k not in holdings}
    proposal_issues = _inventory(evidence, separate) if separate else []
    threshold = _threshold(data["max_gap_pct"])
    scale = Decimal(str(evidence.unit_scale))
    first, clocks, reviews, protected = {}, {}, [], set()
    peaks = dict.fromkeys(_SIDES, Decimal(data["prior_peak"]))
    session = evidence._source.calendar[evidence.as_of]
    _require(evidence.cutoff >= session.decision, "Review the completed session at its decision or later")
    if data["opening_equity"] * 10000 <= data["prior_peak"] * (10000 - data["drawdown_bps"]):
        first["drawdown"] = session.opening.isoformat()
    terms = {k: v for k, v in data.items() if k != "snapshots"}
    implementation = implementation_pin()
    chain = _digest([implementation, evidence.input_id, terms])
    previous = sources = original_levels = incomplete_at = None

    for snapshot in data["snapshots"]:
        pair = _compare(snapshot, market, threshold)
        _require(snapshot["synthetic"] == data["synthetic"], "Use consistent simulation labels")
        compared = _clock(pair["compared_at"])
        _require(previous is None or compared > previous, "Comparison times must strictly increase")
        previous = compared
        labels = tuple(pair["reports"][side]["source_id"] for side in _SIDES)
        _require(sources is None or labels == sources, "Keep both quote sources in their original roles")
        sources = labels
        levels = {item["ticker"]: item["protection"] for item in snapshot["listings"] if "protection" in item}
        _require(original_levels is None or levels == original_levels, "Keep carried protection terms unchanged")
        original_levels = levels
        reasons = eligibility.copy()
        proposal_reasons = proposal_issues.copy()
        prices, protection = _observations(pair, requested, clocks, holdings, reasons, proposal_reasons)
        protected.update(k for k, v in protection.items() if v["status"] != "clear")
        balances = dict.fromkeys(_SIDES)
        if not reasons:
            for side in _SIDES:
                balances[side], peaks[side] = _balance(data, prices[side], peaks[side], scale, not proposal_reasons)
            a, b = (set(balances[side]["breaches"]) for side in _SIDES)
            for name in sorted(a & b):
                first.setdefault(name, pair["compared_at"])
            if a != b:
                reasons.append("loss_disagreement")
        if reasons and incomplete_at is None:
            incomplete_at = pair["compared_at"]
        status = "suspended" if first else "withheld" if incomplete_at else "clear"
        chain = _digest([chain, snapshot])
        reviews.append({"risk_id": chain, "compared_at": pair["compared_at"], "status": status,
                        "entry_check": _entry(data, status, balances, protected),
                        "first_incomplete_at": incomplete_at, "reasons": reasons,
                        "proposal_reasons": proposal_reasons, "protection": protection, **balances})

    _require(prior_risk_id is None or any(r["risk_id"] == prior_risk_id for r in reviews),
             "The prior risk ID does not match this evidence, implementation and account history")
    return {
        "kind": "portfolio_risk", "format": 1, "context": market.context(), "implementation": implementation,
        "risk_id": chain, "prior_verified": prior_risk_id is not None,
        "synthetic": data["synthetic"] or evidence.synthetic, "trading_authority": False,
        "sources": dict(zip(_SIDES, sources, strict=True)), "status": reviews[-1]["status"],
        "first_breaches": first, "first_incomplete_at": incomplete_at, "reviews": reviews,
        "terms": json.loads(json.dumps(terms, default=_money)),
        "limitations": [
            "Retrospective checks on frozen opening balances and current-unit positions for one session.",
            "Source independence, opening balances, costs and completeness of supplied observations are unverified.",
            "A stop scenario covers the proposal only. Gaps, slippage and losses on existing holdings may add risk.",
            "A check cannot authorize an order, release cash, establish a fill or prove a realized return.",
        ],
    }


@research_arithmetic()
def review_risk(market: EvidenceMarket, path: Path, *, prior_risk_id: str | None = None) -> dict:
    """Replay the complete supplied history and optionally verify a saved prefix."""
    _require(isinstance(market, EvidenceMarket), "Supply a dated evidence market for risk review")
    with Path(path).open("rb") as stream:
        raw = stream.read(_LIMIT + 1)
    _require(len(raw) <= _LIMIT, "Supply at most 4 MiB of paper account data")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique,
                          parse_float=_decimal, parse_constant=_decimal)
        # Resolve the same issuer, lot and action inventory for every mark.
        # A caller's editable projection is not the source of those terms.
        frozen = market.reproject()
        original = frozen.evidence.input_id
        # Amounts have at most 30 integer and 128 fractional places. Scaling raw
        # prices and adding 1000 positions still leaves room for exact bp limits.
        with localcontext() as ctx:
            ctx.prec = 384
            ctx.traps[Inexact] = True
            result = _review(frozen, data, prior_risk_id)
        _require(frozen.reproject().evidence.input_id == original, "Market evidence changed during risk review")
        return result
    except (AttributeError, Inexact, InvalidOperation, KeyError, OverflowError, RecursionError, TypeError):
        raise ValueError("Malformed paper account or quote reports") from None


def write_risk_demo(output: Path, venue: str) -> dict:
    """Record a fictional loss and recovery with identical local-currency totals across venues."""
    snapshots = []
    for offset, price in ((-120, 100), (-60, 90), (0, 105)):
        pair = _demo_pair(venue)
        pair["listings"] = pair["listings"][:1]
        compared = _clock(pair["compared_at"]) + timedelta(seconds=offset)
        pair["compared_at"] = compared.isoformat()
        for side in _SIDES:
            report = pair[side]
            report["reported_at"] = (compared - timedelta(seconds=2)).isoformat()
            report["quotes"] = [{**pair["listings"][0], "price": int(price / report["unit_scale"]),
                                 "event_at": (compared - timedelta(seconds=5)).isoformat(),
                                 "received_at": (compared - timedelta(seconds=3)).isoformat()}]
        snapshots.append(pair)
    holding = {**pair["listings"][0], "quantity": 100}
    data = {"format": 1, "synthetic": True, "session": pair["session"], "currency": report["currency"],
            "cash": 10000, "unpaid_income": 0, "opening_equity": 20000, "prior_peak": 20000,
            "daily_loss_bps": 500, "drawdown_bps": 1000, "max_gap_pct": 2,
            "positions": [holding], "snapshots": snapshots,
            "proposal": {**holding, "stop": int(95 / report["unit_scale"]), "entry_cost": 0, "exit_cost": 10}}
    with Path(output).open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")
    return {"format": "risk", "market": venue, "exchange": report["exchange"], "synthetic": True,
            "as_of": data["session"], "output": str(output)}
