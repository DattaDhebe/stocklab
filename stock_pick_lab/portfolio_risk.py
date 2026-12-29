"""Retrospective single-session checks on a frozen long-only paper account."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from decimal import Decimal, Inexact, InvalidOperation, localcontext
from fractions import Fraction
from pathlib import Path

from .arithmetic import research_arithmetic
from .calendar_receipts import PreciseReceipt, parse_receipt
from .correlation import ProposalCorrelation
from .economics import _SALE_PRECISION, _venue_terms
from .entry_history import EntryHistory
from .entry_review import review_entries
from .evidence import EvidenceMarket, _clock, _require, _unique
from .holding_receipts import reconcile
from .proposal_volume import ProposalVolume
from .provenance import implementation_pin
from .quotes import (
    _AGE,
    _LIMIT,
    _REPORT_AGE,
    _compare,
    _decimal,
    _demo_pair,
    _listing,
    _Protection,
    _threshold,
)
from .stop_budget import joint_check, stop_scenario, valid_reservation
from .stop_budget import money as _money
from .trade_bars import TradeAudit

_FIELDS = {"format", "synthetic", "session", "currency", "cash", "unpaid_income", "opening_equity",
           "prior_peak", "daily_loss_bps", "drawdown_bps", "max_gap_pct", "positions", "snapshots"}
_POSITION = {"ticker", "issuer", "quantity"}
_BASIS = ("entry", "entry_cost", "stop")
_CLOSE = {"sequence", "session", "observed_at", "received_at", "equity", "peak"}
_CAPS = {"max_exposure_bps", "max_open_risk_bps", "max_trade_risk_bps"}
_SIDES = ("primary", "secondary")


def _digest(value):
    # Every non-integer numeric input in a successful record is schema-checked.
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      default=lambda d: {"decimal": str(d)})
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def _validate(data, market):
    evidence = market.evidence
    _require(isinstance(data, dict) and type(data.get("format")) is int and data["format"] in (1, 2),
             "Expected a version 1 or 2 paper risk book")
    sizing = data["format"] == 2
    caps = _CAPS if sizing else set()
    required = _FIELDS | caps
    extras = {"proposal", "prior_balances"}
    if sizing:
        extras.add("purchase_history")
    _require(required <= data.keys() <= required | extras and type(data["synthetic"]) is bool,
             "Invalid paper risk book fields")
    _require(data["session"] == str(market.as_of) and data["currency"] == evidence.currency,
             "Use the selected session and its settlement currency")
    for key in {"daily_loss_bps", "drawdown_bps"} | caps:
        _require(type(data[key]) is int and 1 <= data[key] <= 10000, "Use limits of 1 to 10000 basis points")
    for key in ("cash", "unpaid_income", "prior_peak"):
        _require(type(data[key]) in (int, Decimal) and 0 <= data[key] <= 10**30, "Invalid account balance")
    opening = data["opening_equity"]
    _require(data["prior_peak"] > 0 and (opening is None or
             type(opening) in (int, Decimal) and 0 < opening <= data["prior_peak"]),
             "Expected a positive peak and a positive opening basis or explicit null")
    rows = data["positions"]
    can_be_empty = "purchase_history" in data and "proposal" in data
    _require(isinstance(rows, list) and len(rows) <= 1000 and (rows or can_be_empty),
             "Supply 1 to 1000 frozen long positions or a restored book and proposal")
    _require(isinstance(data["snapshots"], list) and 1 <= len(data["snapshots"]) <= 100,
             "Supply 1 to 100 paired snapshots in comparison order")
    requested = {}
    for i, row in enumerate(rows + ([data["proposal"]] if "proposal" in data else [])):
        proposal = i == len(rows)
        fields = _POSITION | {"stop", "entry_cost", "exit_cost"} if proposal else _POSITION
        if sizing:
            fields = _POSITION | ({"stop"} if proposal else set(_BASIS))
        optional = {"entry_history", "require_entry_review", "require_holding_reviews"} if proposal else set()
        if sizing and proposal:
            optional.update(("max_abs_correlation_bps", "reservation"))
        if sizing and not proposal:
            optional = {"opened_at", "entry_print"}
            if "purchase_history" in data:
                optional.update(("lot_id", "carried_from"))
        _require(isinstance(row, dict) and fields <= row.keys() <= fields | optional,
                 "Invalid position or proposal fields")
        ticker, issuer = _listing(row, evidence.exchange)
        if sizing:
            _require(issuer not in requested.values(), "Use distinct issuers for holdings and the new proposal")
            for key in (("stop",) if proposal else ("stop", "entry")):
                if not proposal and row[key] is None:
                    continue
                _require(type(row[key]) in (int, Decimal) and Decimal("1e-8") <= row[key] <= 10**12,
                         "Invalid entry or stop")
            if not proposal and row["entry_cost"] is not None:
                _require(type(row["entry_cost"]) in (int, Decimal) and 0 <= row["entry_cost"] <= 10**30,
                         "Invalid holding cost")
        _require(ticker not in requested or proposal and requested[ticker] == issuer,
                 "Duplicate position or conflicting proposal issuer")
        requested[ticker] = issuer
        qty = row["quantity"]
        _require(type(qty) is int and 1 <= qty <= 10**12, "Use positive whole shares")
        if proposal:
            if "max_abs_correlation_bps" in row:
                limit = row["max_abs_correlation_bps"]
                _require(type(limit) is int and 1 <= limit <= 10000,
                         "Use an absolute correlation limit of 1 to 10000 whole basis points")
            _require(type(row.get("require_entry_review", False)) is bool, "Use a boolean require_entry_review")
            _require(type(row.get("require_holding_reviews", False)) is bool
                     and (not row.get("require_holding_reviews") or row.get("require_entry_review", True)),
                     "Use a boolean require_holding_reviews and include the proposal review")
            _require(ticker in evidence.lots and qty % evidence.lots[ticker] == 0,
                     "Proposal must use a known whole lot")
        if proposal and not sizing:
            _require(all(type(row[k]) in (int, Decimal) and 0 <= row[k] <= 10**30
                         for k in ("entry_cost", "exit_cost", "stop"))
                     and Decimal("1e-8") <= row["stop"] <= 10**12, "Invalid stop or paper costs")
    return requested


def _instant(text):
    # Keep positive fractions beyond the sixth decimal when comparing receipts.
    instant = parse_receipt(text)
    return (instant.floor, instant.remainder) if isinstance(instant, PreciseReceipt) else (instant, "")


def _rollover_issue(evidence, data):
    """Match each supplied close to one scheduled session, ending immediately before today."""
    rows = data["prior_balances"]
    _require(type(rows) is list, "Expected a closing balance history")
    # Check the entire input before binding it to the report, including rows
    # after a gap. A null record is explicit missing evidence.
    for row in rows:
        if row is None:
            continue
        _require(type(row) is dict and row.keys() <= _CLOSE
                 and not any(isinstance(v, (dict, list)) for v in row.values()),
                 "Invalid closing balance fields")
        for field in ("equity", "peak"):
            if row.get(field) is not None:
                _require(type(row[field]) in (int, Decimal) and 0 <= row[field] <= 10**30,
                         "Invalid prior account balance")
    if not rows or len(rows) >= len(evidence.sessions):
        return "prior_balance_missing"
    days = evidence.sessions[-len(rows) - 1:-1]
    peak = 0
    for index, (day, row) in enumerate(zip(days, rows, strict=True), 1):
        if row is None or row.keys() != _CLOSE or None in row.values():
            return "prior_balance_missing"
        if type(row["sequence"]) is not int or row["sequence"] != index or row["session"] != str(day):
            return "prior_balance_order"
        session = evidence._source.calendar[day]
        if not session.valid_at(session.close) or not session.valid_at(session.decision):
            return "prior_calendar_unavailable"
        try:
            observed, received = _instant(row["observed_at"]), _instant(row["received_at"])
        except ValueError:
            return "prior_balance_clock"
        if not (session.close, "") <= observed <= received <= (session.decision, ""):
            return "prior_balance_clock"
        if row["peak"] < max(peak, row["equity"]):
            return "prior_peak_reset"
        peak = row["peak"]
    if peak != data["prior_peak"] or (data["opening_equity"] is not None
                                      and rows[-1]["equity"] != data["opening_equity"]):
        return "prior_balance_mismatch"
    return None


def _inventory(evidence, requested):
    day = evidence.as_of
    # A later inspection may expose new problems. It cannot make a missing
    # review available at the original session decision.
    decision = evidence.standard_decision
    if (not evidence.calendar_current or not evidence._source.calendar[day].valid_at(decision)
            or day not in evidence._inventory or evidence._inventory[day] > decision):
        return ["calendar_or_actions_unknown"]
    for ticker, issuer in requested.items():
        if (evidence.issuers.get(ticker) != issuer
                or {"listing_ineligible", "ambiguous_listing"} & set(evidence.blocked.get(ticker, ()))
                or (ticker, day) in evidence._unresolved_actions
                or any(a["ex_date"] == day and (not a["known_before_open"] or a["kind"] not in ("split", "dividend"))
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
        mark = {k: v for k, v in item.items() if k not in ("entry_print", "opened_at", "lot_id", "carried_from")}
        marks.append({**mark, "raw_price": _money(price), "value": _money(value)})
    peak = max(peak, total)
    opening = data["opening_equity"]
    daily = None if opening is None else total - Decimal(opening) * (10000 - data["daily_loss_bps"]) / 10000
    drawdown = total - peak * (10000 - data["drawdown_bps"]) / 10000
    breaches = [k for k, margin in (("daily_loss", daily), ("drawdown", drawdown))
                if margin is not None and margin <= 0]
    result = {"positions": marks, "equity": _money(total), "peak": _money(peak),
              "loss_from_open": _money(max(0, opening - total)) if opening is not None else None,
              "drawdown": _money(peak - total), "daily_margin": _money(daily) if daily is not None else None,
              "drawdown_margin": _money(drawdown), "breaches": breaches}
    if data["format"] == 1 and daily is not None and proposal_available and (proposal := data.get("proposal")):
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


def _observations(pair, requested, holdings, problems, proposal_problems):
    _require({r["ticker"]: r["issuer"] for r in pair["rows"]} == requested,
             "Cover exactly the frozen positions and any proposal")
    protection = {}
    unusable = set()
    prices = {side: {} for side in _SIDES}
    for row in pair["rows"]:
        ticker = row["ticker"]
        reasons = problems if ticker in holdings else proposal_problems
        prior_count = len(reasons)
        if "protection" in row:
            _require(ticker in holdings, "Use carried protection only on existing holdings")
            protection[ticker] = row["protection"]
            history = row["protection"].get("exit_history")
            if history:
                proposal_problems.append(f"{ticker}/exit_history_unresolved")
                if history["replayed_quote"]:
                    reasons.append(f"{ticker}/exit_quote_consumed")
        if row["status"] != "within_tolerance":
            reasons.extend(f"{ticker}/{issue}" for issue in row["reasons"] or [row["status"]])
        for side in _SIDES:
            mark = row[side]
            if not mark:
                continue
            if not mark["event_at"]:
                reasons.append(f"{ticker}/{side}_event_unknown")
                continue
            prices[side][ticker] = Decimal(mark["price"])
        if len(reasons) != prior_count:
            unusable.add(ticker)
    return prices, protection, unusable


def _entry(data, status, balances, protected, protection):
    if "proposal" not in data:
        return "not_requested"
    if status != "clear":
        return status
    if any("exit_history" in p for p in protection.values()):
        return "protection_unresolved"
    if "proposal" not in balances["primary"]:
        return "proposal_unavailable"
    if data["proposal"]["ticker"] in protected:
        return "protection_unresolved"
    outcomes = {b["proposal"]["check"] for b in balances.values()}
    return outcomes.pop() if len(outcomes) == 1 else "proposal_disagreement"


class _Drawdowns:
    """Keep the earliest worst relative decline on each independently valued path."""

    def __init__(self):
        self.count = 0
        self.worst = self.at = self.reference = self.equity = None

    def observe(self, at, peak, equity):
        decline = 1 - Fraction(equity) / Fraction(peak)
        self.count += 1
        if self.worst is None or decline > self.worst:
            self.worst, self.at, self.reference, self.equity = decline, at, peak, equity

    def report(self):
        return {
            "observations": self.count, "worst_at": self.at,
            "max_drawdown_pct": float(100 * self.worst) if self.count else None,
            "reference": _money(self.reference) if self.count else None,
            "equity": _money(self.equity) if self.count else None,
            "loss": _money(self.reference - self.equity) if self.count else None,
        }


def _breach(at, limit, measurements):
    """Keep the amounts at the first trigger, independently of later recoveries."""
    values = {}
    for source, source_id, reference, equity in measurements:
        margin = equity - reference * (10000 - limit) / 10000
        _require(margin <= 0, "Inconsistent paper loss trigger")
        values[source] = {"source_id": source_id, "reference": _money(reference), "equity": _money(equity),
                          "loss": _money(reference - equity), "margin": _money(margin)}
    return {"at": at, "limit_bps": limit, "basis": "opening" if "opening" in values else "paired_quotes",
            "measurements": values}


def _entry_checks(evidence, proposal, holdings, compared):
    """Resolve a shared listing once when the proposal adds to an existing position."""
    ticker = proposal["ticker"]
    shared = proposal.get("require_holding_reviews", False)
    if not shared and not proposal.get("require_entry_review"):
        return {}
    return review_entries(evidence, cutoff=compared, tickers=sorted({ticker, *holdings} if shared else {ticker}))


def _proposal_window(pair, checks, allowed, quantity):
    """First unusable instant. Quote ages include equality, review deadlines exclude it."""
    result = {"status": "withheld", "checked_at": pair["compared_at"], "expires_at": None,
              "quantity": None, "limits": [], "changed": []}
    if not allowed:
        return result
    ends = []
    for ticker, review in checks.items():
        ends.append((_clock(review["expires_at"]), ticker, None, "entry_review"))
    tick = timedelta(microseconds=1)
    for side in _SIDES:
        report = _clock(pair["reports"][side]["reported_at"])
        ends.append((report + _REPORT_AGE + tick, None, side, "report_age"))
        for row in pair["rows"]:
            for field, reason in (("event_at", "event_age"), ("received_at", "receipt_age")):
                end = _clock(row[side][field]) + _AGE + tick
                ends.append((end, row["ticker"], side, reason))
    expiry = min(item[0] for item in ends)
    _require(expiry > _clock(pair["compared_at"]), "Proposal inputs already expired")
    limits = [{"ticker": ticker, "source": side, "reason": reason}
              for end, ticker, side, reason in ends if end == expiry]
    return {**result, "status": "available", "expires_at": expiry.isoformat(), "quantity": quantity,
            "limits": limits}


def _recheck(evidence, proposal, holdings, row, risk_at):
    """Reassess the saved quantity only. A newer review needs a new quote comparison."""
    window = row["proposal_window"]
    start = _clock(row["compared_at"])
    at = _clock(risk_at)
    _require(not risk_at.endswith("-00:00") and start <= at <= evidence.cutoff,
             "Use a known offset between the last risk comparison and the evidence cutoff")
    if at == start:
        return window
    current = _entry_checks(evidence, proposal, holdings, at)
    changed = {r.ticker for r in evidence._source.entry_reviews if r.ticker in current and start < r.reviewed <= at}
    original = {**row["holding_reviews"], proposal["ticker"]: row["entry_review"]}
    for name, review in current.items():
        if review["actions"] != original[name]["actions"] or (
                review["reason"] != original[name]["reason"]
                and review["reason"] in ("listing_changed", "listing_unavailable", "issuer_mismatch")):
            changed.add(name)
    status = window["status"]
    if status == "available":
        if at >= _clock(window["expires_at"]):
            status = "expired"
        elif changed or any(r["status"] != "covered" for r in current.values()):
            status = "review_changed"
    updated = {**window, "status": status, "checked_at": at.isoformat(), "changed": sorted(changed),
               "quantity": window["quantity"] if status == "available" else None}
    updated["review_id"] = _digest([row["risk_id"], updated, [r["review_id"] for r in current.values()]])
    return updated


def _review(market, data, prior_risk_id):
    evidence = market.evidence
    requested = _validate(data, market)
    fees = _venue_terms(market) if data["format"] == 2 else None
    lot = evidence.lots[data["proposal"]["ticker"]] if fees and "proposal" in data else None
    holdings = {row["ticker"]: row["issuer"] for row in data["positions"]}
    eligibility = _inventory(evidence, holdings)
    separate = {k: v for k, v in requested.items() if k not in holdings}
    proposal_issues = _inventory(evidence, separate) if separate else []
    threshold = _threshold(data["max_gap_pct"])
    scale = Decimal(str(evidence.unit_scale))
    first, clocks, reviews, protected = {}, {}, [], set()
    prior_peak = Decimal(data["prior_peak"])
    peaks = dict.fromkeys(_SIDES, prior_peak)
    history_by_side = {side: _Drawdowns() for side in _SIDES}
    opening = Decimal(data["opening_equity"]) if data["opening_equity"] is not None else None
    hold = "opening_equity_missing" if opening is None else None
    session = evidence._source.calendar[evidence.as_of]
    _require(evidence.cutoff >= session.decision, "Review the completed session at its decision or later")
    issue, rollover = None, None
    if "prior_balances" in data:
        issue = _rollover_issue(evidence, data)
        rollover = {
            "status": "withheld" if issue or hold else "consistent", "reason": issue or hold,
            "prior_session": str(evidence.sessions[-2]) if len(evidence.sessions) > 1 else None,
            "balances": len(data["prior_balances"]),
        }
    first_at = _clock(data["snapshots"][0]["compared_at"])
    reconciliation = None
    proposal = data.get("proposal", {})
    history = None
    if "entry_history" in proposal:
        history = EntryHistory(proposal, first_at, sizing=bool(fees), recover_refusals=True)
    if "purchase_history" in data:
        reconciliation = reconcile(data, evidence, first_at)
    disputed_inventory = reconciliation and reconciliation["status"] == "withheld"
    if not issue and not disputed_inventory and opening is not None:
        at = session.opening.isoformat()
        for path in history_by_side.values():
            path.observe(at, prior_peak, opening)
        limit = data["drawdown_bps"]
        if opening * 10000 <= prior_peak * (10000 - limit):
            first["drawdown"] = _breach(at, limit, [("opening", None, prior_peak, opening)])
    terms = {k: v for k, v in data.items() if k != "snapshots"}
    implementation = implementation_pin()
    chain = _digest([implementation, evidence.input_id, terms])
    trades = None
    if fees and any("opened_at" in item or "entry_print" in item for item in data["positions"]):
        trades = TradeAudit(data["positions"], session, first_at)
    if trades or reconciliation:
        terms.pop("purchase_history", None)
        terms["positions"] = [{k: v for k, v in row.items() if k not in ("entry_print", "lot_id", "carried_from")}
                              for row in data["positions"]]
    proposal_ticker = proposal.get("ticker")
    shared = proposal.get("require_holding_reviews", False)
    reservation = proposal.get("reservation")
    if "reservation" in proposal and not valid_reservation(proposal, data["currency"], first_at, lot):
        reservation = None
        proposal_issues.append(f"{proposal_ticker}/reservation_invalid")
    reserved_at = _clock(reservation["recorded_at"]) if reservation else None
    if history or "reservation" in proposal:
        # Pin the complete input but do not publish raw retained decisions or IDs.
        terms["proposal"] = {k: v for k, v in proposal.items() if k not in ("entry_history", "reservation")}
        if reservation:
            terms["proposal"]["reservation"] = reservation
    volume = ProposalVolume(proposal, history, session) if fees and proposal else None
    correlation = (ProposalCorrelation(market, holdings, proposal)
                   if "max_abs_correlation_bps" in proposal else None)
    previous = sources = original_levels = original_selection = None
    missing = {}
    if fees:
        for holding in data["positions"]:
            absent = [k for k in _BASIS if holding[k] is None]
            if absent:
                missing[holding["ticker"]] = absent
    incomplete_at = session.opening.isoformat() if issue or disputed_inventory or missing or hold else None

    for snapshot in data["snapshots"]:
        plain, sizes, bars = trades.split(snapshot) if trades else (snapshot, {}, [])
        if volume:
            plain, readings = volume.split(plain)
        events = {}
        pair = _compare(plain, market, threshold, event_times=events)
        _require(snapshot["synthetic"] == data["synthetic"], "Use consistent simulation labels")
        compared = _clock(pair["compared_at"])
        _require(previous is None or compared > previous, "Comparison times must strictly increase")
        previous = compared
        labels = tuple(pair["reports"][side]["source_id"] for side in _SIDES)
        _require(sources is None or labels == sources, "Keep both quote sources in their original roles")
        sources = labels
        for key, instant in events.items():
            _require(key not in clocks or instant > clocks[key], "Each quote must advance its event time")
        clocks.update(events)
        levels = {item["ticker"]: item["protection"] for item in snapshot["listings"] if "protection" in item}
        _require(original_levels is None or levels == original_levels, "Keep carried protection terms unchanged")
        original_levels = levels
        selections = {item["ticker"]: item["selection"] for item in snapshot["listings"] if "selection" in item}
        _require(selections.keys() <= {proposal_ticker} and
                 (original_selection is None or original_selection == selections),
                 "Keep the same selection evidence on the proposal only")
        original_selection = selections
        reasons = eligibility.copy()
        proposal_reasons = proposal_issues.copy()
        diagnostics = {}
        if reconciliation:
            diagnostics["purchase_reconciliation"] = reconciliation
        receipt = [chain, snapshot]
        if correlation:
            diagnostics["correlation"] = correlation.review(compared, proposal_reasons)
            receipt.append(diagnostics["correlation"])
        checks = _entry_checks(evidence, proposal, holdings, compared) if proposal else {}
        if shared:
            diagnostics["holding_reviews"] = {ticker: checks[ticker] for ticker in holdings}
        if checks:
            diagnostics["entry_review"] = checks[proposal_ticker]
        for ticker, entry_review in checks.items():
            receipt.append(entry_review["review_id"])
            if entry_review["status"] != "covered":
                proposal_reasons.append(f"{ticker}/entry_review_{entry_review['status']}")
        disputes, invalid = [], set()
        if trades:
            diagnostics["trade_audit"], disputes, invalid = trades.check(pair, sizes, bars)
            if invalid:
                # A current disputed quote cannot confirm a trigger. Keep pending
                # instructions and independent history under their original rules.
                for row in pair["rows"]:
                    ticker = row["ticker"]
                    if ticker in levels and any((ticker, side) in invalid for side in _SIDES):
                        unavailable = {**row, "status": "withheld"}
                        row["protection"] = _Protection(market, compared).audit(unavailable, levels[ticker])
        prices, protection, unusable = _observations(pair, requested, holdings, reasons, proposal_reasons)
        if reserved_at and any(events.get((proposal_ticker, side), reserved_at) <= reserved_at for side in _SIDES):
            proposal_reasons.append(f"{proposal_ticker}/reservation_quote_stale")
        for ticker, review in checks.items():
            if review["status"] != "covered":
                continue
            quote_open = _clock(review["opens_at"])
            # A later receipt cannot move a quote event into the proposal window.
            for side in _SIDES:
                if ticker in prices[side] and clocks[ticker, side] < quote_open:
                    proposal_reasons.append(f"{ticker}/{side}_event_before_quote_open")
        if history is not None or selections or volume:
            row = next(row for row in pair["rows"] if row["ticker"] == proposal_ticker)
            if volume:
                volume.check(row, events, readings, diagnostics, proposal_reasons)
            if selections:
                selection = diagnostics["selection"] = row["selection"]
                if selection["status"] != "unchanged":
                    reason = "selection_changed" if selection["first_changed"] else "selection_unavailable"
                    proposal_reasons.append(f"{proposal_ticker}/{reason}")
            if history is not None:
                audit = diagnostics["entry_history"] = history.check(row)
                if audit["conflicts"]:
                    proposal_reasons.append(f"{proposal_ticker}/entry_history_conflict")
                if history.unconfirmed:
                    proposal_reasons.append(f"{proposal_ticker}/approval_unconfirmed")
                if audit["terminal"]:
                    proposal_reasons.append(f"{proposal_ticker}/entry_closed")
                if audit["replayed_quote"]:
                    proposal_reasons.append(f"{proposal_ticker}/entry_quote_consumed")
        protected.update(k for k, v in protection.items() if v["status"] != "clear")
        if fees:
            for holding in data["positions"]:
                ticker = holding["ticker"]
                if holding["stop"] is None:
                    continue
                carried = protection.get(ticker, {}).get("effective_stop")
                if carried and Fraction(carried) != Fraction(holding["stop"]):
                    protected.add(ticker)
                    proposal_reasons.append(f"{ticker}/different_stop")
                # Missing account evidence or another listing's disputed quote
                # cannot erase a reached stop on a usable pair.
                usable = not eligibility and ticker not in unusable
                if (issue or disputed_inventory or invalid) and usable and any(
                    (ticker, side) not in invalid and ticker in prices[side]
                    and prices[side][ticker] <= holding["stop"] for side in _SIDES
                ):
                    protected.add(ticker)
        if issue:
            reasons.append(issue)
        if disputed_inventory:
            reasons.extend(reconciliation["reasons"])
        balances = dict.fromkeys(_SIDES)
        if not reasons and not invalid:
            for side in _SIDES:
                available = not proposal_reasons and not disputes and not hold
                balances[side], peaks[side] = _balance(data, prices[side], peaks[side], scale, available)
                history_by_side[side].observe(pair["compared_at"], peaks[side], Decimal(balances[side]["equity"]))
                if fees:
                    stop_scenario(data, prices[side], balances[side], fees, lot, available, reservation=reservation)
                    protected.update(m["ticker"] for m in balances[side]["positions"] if m["stop_reached"])
            a, b = (set(balances[side]["breaches"]) for side in _SIDES)
            for name in sorted((a & b) - first.keys()):
                measurements = [(side, label, peaks[side] if name == "drawdown" else opening,
                                 Decimal(balances[side]["equity"])) for side, label in zip(_SIDES, labels, strict=True)]
                first[name] = _breach(pair["compared_at"], data[name + "_bps"], measurements)
            if a != b:
                reasons.append("loss_disagreement")
        # An older print can invalidate sizing without invalidating current marks.
        reasons.extend(disputes)
        if hold:
            reasons.append(hold)
        # An unknown entry or stop prevents sizing, but never hides a measured loss.
        if missing:
            reasons.insert(0, "holding_basis_missing")
            diagnostics["missing_holding_fields"] = missing
        if reasons and incomplete_at is None:
            incomplete_at = pair["compared_at"]
        status = "suspended" if first else "withheld" if incomplete_at else "clear"
        chain = _digest(receipt)
        sizing = {}
        if fees:
            check, quantity = joint_check(data, status, balances, protected, fees.bps is not None)
            sizing = {"joint_quantity": quantity, "unresolved_holdings": sorted(protected)}
        else:
            check = _entry(data, status, balances, protected, protection)
        if shared:
            if protected and check == "within_limits":
                check = "protection_unresolved"
            allowed = check == "within_limits" and not protected and not proposal_reasons
            window = _proposal_window(pair, checks, allowed, proposal["quantity"])
            window["review_id"] = _digest([chain, window])
            diagnostics["proposal_window"] = window
        reviews.append({"risk_id": chain, "compared_at": pair["compared_at"], "status": status,
                        "entry_check": check, **sizing, **diagnostics,
                        "first_incomplete_at": incomplete_at, "reasons": reasons,
                        "proposal_reasons": proposal_reasons, "protection": protection, **balances})

    _require(prior_risk_id is None or any(r["risk_id"] == prior_risk_id for r in reviews),
             "The prior risk ID does not match this evidence, implementation and account history")
    return {
        "kind": "portfolio_risk", "format": data["format"], "context": market.context(), "implementation": implementation,
        **({"costs": fees.report()} if fees else {}),
        "risk_id": chain, "prior_verified": prior_risk_id is not None,
        **({"rollover": rollover} if rollover is not None else {}),
        "synthetic": data["synthetic"] or evidence.synthetic, "trading_authority": False,
        "sources": dict(zip(_SIDES, sources, strict=True)), "status": reviews[-1]["status"],
        "first_breaches": {k: v["at"] for k, v in first.items()}, "first_breach_details": first,
        "drawdown_history": {side: path.report() for side, path in history_by_side.items()},
        "first_incomplete_at": incomplete_at, "reviews": reviews,
        "terms": json.loads(json.dumps(terms, default=_money)),
        "limitations": [
            "Retrospective checks on frozen opening balances and current-unit positions for one session.",
            "Source independence, opening balances, costs and completeness of supplied observations are unverified.",
            *(["Purchase reconciliation checks only supplied receipts. A wholly missing purchase cannot be detected.",
               "Dated cash evidence can bound spendable cash. It cannot prove every debit or credit was recorded."]
              if reconciliation else []),
            "Drawdowns cover observed valuations only. Missing prices can conceal a higher peak or a worse decline.",
            *(["Opening equity unknown. Daily loss and entry sizing are withheld until reconciliation."] if hold else []),
            ("Whole lots use the supplied venue costs and five basis points of slippage per future leg. "
             "Gaps, liquidity and other losses can exceed these estimates." if fees else
             "A stop scenario covers the proposal only. Gaps, slippage and losses on existing holdings may add risk."),
            "A check cannot authorize an order, release cash, establish a fill or prove a realized return.",
            *(["Correlation over 20 past returns cannot establish future diversification or predict a return."]
              if correlation else []),
            *(["Cumulative share counts cannot establish available liquidity or prove an execution."]
              if any("proposal_volume" in r for r in reviews) else []),
            *([("Only declared trades with matching completed bars can be checked. "
                "Bar ranges and volume cannot prove execution or the order of stop touches.")] if trades else []),
        ],
    }


def _book_bytes(path):
    with path.open("rb") as stream:
        raw = stream.read(_LIMIT + 1)
    _require(len(raw) <= _LIMIT, "Supply at most 4 MiB of paper account data")
    return raw


def _decode_book(raw):
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique,
                      parse_float=_decimal, parse_constant=_decimal)


def _check_book(path, raw, data):
    """Check the whole account again, including the two clocks on each held quote."""
    message = "Risk book changed during risk review or became unreadable"
    try:
        current = _book_bytes(path)
        if current == raw:
            return
        latest = _decode_book(current)
    except (OSError, ValueError, InvalidOperation, OverflowError, RecursionError):
        raise ValueError(message) from None
    # Equality rejects an object imitating a decimal tag. The receipt digest
    # also distinguishes equal-valued booleans, integers and decimal amounts.
    _require(latest == data and _digest(latest) == _digest(data), message)


@research_arithmetic()
def review_risk(market: EvidenceMarket, path: Path, *, prior_risk_id: str | None = None,
                risk_at: str | None = None) -> dict:
    """Replay the complete supplied history and optionally verify a saved prefix."""
    _require(isinstance(market, EvidenceMarket), "Supply a dated evidence market for risk review")
    path = Path(path)
    raw = _book_bytes(path)
    try:
        data = _decode_book(raw)
        # Resolve the same issuer, lot and action inventory for every mark.
        # A caller's editable projection is not the source of those terms.
        frozen = market.reproject()
        original = frozen.evidence.input_id
        # Amounts have at most 30 integer and 128 fractional places. Scaling raw
        # prices and adding 1000 positions still leaves room for exact bp limits.
        with localcontext() as ctx:
            ctx.prec = _SALE_PRECISION
            ctx.traps[Inexact] = True
            result = _review(frozen, data, prior_risk_id)
        proposal = data.get("proposal", {})
        holdings = [item["ticker"] for item in data["positions"]]
        shared = proposal.get("require_holding_reviews", False)
        if risk_at is not None:
            _require(shared, "Supply a proposal with require_holding_reviews to use --risk-at")
            last = result["reviews"][-1]
            recheck = _recheck(frozen.evidence, proposal, holdings, last, risk_at)
        # The final book read can overlap a change to the loaded evidence.
        # Check the market and each review clock after that read finishes.
        _check_book(path, raw, data)
        final = frozen.reproject().evidence
        _require(final.input_id == original, "Market evidence changed during risk review")
        # Prospective reviews deliberately sit outside the market evidence ID.
        if shared or proposal.get("require_entry_review"):
            for row in result["reviews"]:
                current = _entry_checks(final, proposal, holdings, _clock(row["compared_at"]))
                _require(current == {**row.get("holding_reviews", {}), proposal["ticker"]: row["entry_review"]},
                         "Entry evidence changed during risk review")
        if risk_at is not None:
            _require(recheck == _recheck(final, proposal, holdings, last, risk_at),
                     "Entry evidence changed during risk recheck")
            last["proposal_window"] = recheck
        return result
    except (AttributeError, Inexact, InvalidOperation, KeyError, OverflowError, RecursionError, TypeError):
        raise ValueError("Malformed paper account or quote reports") from None


def _demo_trades(holding, snapshots):
    """A bar observed before completion arrives late. A fresh copy disputes a saved trade."""
    first, forming, closed = snapshots
    trade = first["primary"]["quotes"][0]
    event = _clock(trade["event_at"])

    def at(seconds):
        return (event + timedelta(seconds=seconds)).isoformat()

    trade["trade_size"] = 300
    holding.update(opened_at=at(-118), entry_print={"event_at": at(-121), "received_at": at(-120),
                                                  "price": trade["price"], "quantity": 100})
    terms = {k: holding[k] for k in ("ticker", "issuer", "opened_at")}
    terms.update(low=trade["price"], high=holding["entry"], volume=200)
    first["trade_bars"] = [{**terms, "start": at(-180), "end": at(-120),
                            "observed_at": at(-119), "received_at": at(-118)}]
    later = {**terms, "start": at(0), "end": at(60)}
    forming["trade_bars"] = [{**later, "observed_at": at(59), "received_at": at(61)}]
    closed["trade_bars"] = [{**later, "observed_at": at(66), "received_at": at(67)}]


def _demo_volume(proposal, snapshots):
    """A later approval with a lower reading cannot erase the earlier minimum."""
    first = _clock(snapshots[0]["compared_at"])

    def at(seconds):
        return (first + timedelta(seconds=seconds)).isoformat()

    approvals = []
    for seconds, volume in ((-60, 1000), (-30, 900)):
        approvals.append({
            "id": f"approval-{len(approvals) + 1}", "proposal_id": "example", "kind": "approval",
            "ticker": proposal["ticker"], "issuer": proposal["issuer"], "accepted": True,
            "observed_at": at(seconds + 2),
            "approval_quote": {"event_at": at(seconds), "received_at": at(seconds + 1), "session_volume": volume},
        })
    proposal["entry_history"] = {"proposal_id": "example", "recovered_at": at(-10), "last_consumed_at": None,
                                 "steps": approvals, "decisions": approvals}
    for pair, readings in zip(snapshots, ((None, 1000), (1000, 999), (1000, 1100)), strict=True):
        for side, reading in zip(_SIDES, readings, strict=True):
            pair[side]["quotes"][1]["session_volume"] = reading


def write_risk_demo(output: Path, venue: str, *, sizing=False, trades=False, volume=False, correlation=False,
                    window=False) -> dict:
    """Record a fictional loss and recovery with identical local-currency totals across venues."""
    from .study import _outside_forecast_book

    _outside_forecast_book(output)
    sizing = sizing or trades or volume or correlation or window
    snapshots = []
    for offset, price in ((-120, 100), (-60, 98 if sizing else 90), (0, 105)):
        pair = _demo_pair(venue)
        if not sizing:
            pair["listings"] = pair["listings"][:1]
        compared = _clock(pair["compared_at"]) + timedelta(seconds=offset)
        if window:
            # Use an unaffected proposal inside the fictional continuous quote session.
            compared -= timedelta(minutes=30, seconds=5)
            pair["listings"][1] = {"ticker": pair["primary"]["exchange"] + ":SPL_TURN",
                                   "issuer": f"demo-{venue}-SPL_TURN"}
        pair["compared_at"] = compared.isoformat()
        for side in _SIDES:
            report = pair[side]
            report["reported_at"] = (compared - timedelta(seconds=2)).isoformat()
            report["quotes"] = [{**pair["listings"][0], "price": int(price / report["unit_scale"]),
                                 "event_at": (compared - timedelta(seconds=5)).isoformat(),
                                 "received_at": (compared - timedelta(seconds=3)).isoformat()}]
            if sizing:
                report["quotes"].append({**report["quotes"][0], **pair["listings"][1],
                                         "price": (40 if side == "primary" else 40.5) / report["unit_scale"]})
        if window:
            pair["primary"]["quotes"][0]["event_at"] = (compared - timedelta(seconds=75)).isoformat()
        snapshots.append(pair)
    holding = {**pair["listings"][0], "quantity": 100}
    data = {"format": 1, "synthetic": True, "session": pair["session"], "currency": report["currency"],
            "cash": 10000, "unpaid_income": 0, "opening_equity": 20000, "prior_peak": 20000,
            "daily_loss_bps": 500, "drawdown_bps": 1000, "max_gap_pct": 2,
            "positions": [holding], "snapshots": snapshots,
            "proposal": {**holding, "stop": int(95 / report["unit_scale"]), "entry_cost": 0, "exit_cost": 10}}
    if sizing:
        scale = report["unit_scale"]
        holding.update(entry=int(101 / scale), entry_cost=2, stop=int(96 / scale))
        data.update(format=2, max_open_risk_bps=550, max_trade_risk_bps=350, max_exposure_bps=9000,
                    proposal={**pair["listings"][1], "quantity": 200, "stop": int(35 / scale)})
    if window:
        data.update(max_open_risk_bps=1500, max_trade_risk_bps=600)
        data["proposal"].update(require_holding_reviews=True, quantity=100)
    if trades:
        _demo_trades(holding, snapshots)
    if volume:
        _demo_volume(data["proposal"], snapshots)
    if correlation:
        data["proposal"]["max_abs_correlation_bps"] = 8000
    with Path(output).open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")
    kind = "risk-volume" if volume else "risk-trades" if trades else "risk-sizing" if sizing else "risk"
    if correlation:
        kind = "risk-correlation"
    if window:
        kind = "risk-window"
    return {"format": kind, "market": venue, "exchange": report["exchange"], "synthetic": True,
            "as_of": data["session"], "output": str(output)}
