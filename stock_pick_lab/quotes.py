"""Compare two supplied raw quote reports without changing the daily evidence."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .arithmetic import research_arithmetic
from .data import _identity
from .demo import _PROFILES, _TERMS
from .evidence import (
    Evidence,
    EvidenceMarket,
    _clock,
    _day,
    _label,
    _require,
    _source_id,
    _unique,
)
from .exit_history import audit_exit_history
from .quote_disputes import SelectionReview

_HEADER = {"format", "synthetic", "session", "compared_at", "listings", "primary", "secondary"}
_REPORT = {"source_id", "exchange", "currency", "unit_scale", "calendar_id", "reported_at", "quotes"}
_LISTING = {"ticker", "issuer"}
_QUOTE = _LISTING | {"price", "received_at"}
_PROTECTION = {"signal_date", "input_id", "observed_at", "stop", "target", "pending"}
_AGE = timedelta(seconds=90)
_REPORT_AGE = timedelta(minutes=15)
_LIMIT = 4 * 1024 * 1024


def _decimal(text):
    _require(len(text) <= 128, "Numeric field too long")
    value = Decimal(text)
    _require(value.is_finite() and abs(value.as_tuple().exponent) <= 128, "Invalid numeric field")
    return value


def _threshold(raw):
    _require(type(raw) in (str, int, float, Decimal), "Expected a percentage")
    text = str(raw)
    _require(len(text) <= 128 and re.fullmatch(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", text, re.ASCII),
             "Expected a decimal percentage")
    value = _decimal(text)
    _require(0 <= value <= 100, "Maximum quote gap must be between 0 and 100 percent")
    return value


def _listing(row, venue):
    ticker = row["ticker"]
    exchange, symbol = _identity(*ticker.split(":"))
    _require(exchange == venue and ticker == f"{venue}:{symbol}", "Use canonical tickers on the selected venue")
    return ticker, _label(row["issuer"])


def _report(report, side, profile, compared):
    _require(isinstance(report, dict) and report.keys() == _REPORT, "Invalid quote report fields")
    _require(all(report[key] == profile[key] for key in ("exchange", "currency", "calendar_id"))
             and type(report["unit_scale"]) in (int, Decimal)
             and report["unit_scale"] == Decimal(str(profile["unit_scale"])),
             "Quote venue, currency, unit scale or calendar differs from the evidence")
    source = _source_id(report["source_id"])
    reported = _clock(report["reported_at"])
    age = compared - reported
    issues = []
    if reported > compared:
        issues.append(side + "_report_future")
    elif age > _REPORT_AGE:
        issues.append(side + "_report_stale")
    quotes = report["quotes"]
    _require(isinstance(quotes, list) and len(quotes) <= 10_000, "Expected at most 10000 quotes per report")
    by_ticker = defaultdict(list)
    for row in quotes:
        _require(isinstance(row, dict) and (row.keys() == _QUOTE | {"event_at"}
                 or side == "secondary" and row.keys() == _QUOTE), "Invalid quote fields")
        ticker, issuer = _listing(row, profile["exchange"])
        price = row["price"]
        _require(type(price) in (int, Decimal) and Decimal("1e-8") <= price <= 10**12,
                 "Expected a positive raw quote between 1e-8 and 1e12")
        event = _clock(row["event_at"]) if "event_at" in row else None
        received = _clock(row["received_at"])
        # Group before checking freshness or issuer. A competing row is still a duplicate.
        by_ticker[ticker].append((issuer, price, event, received))
    summary = {"source_id": source, "reported_at": reported.isoformat(), "age_seconds": age.total_seconds(),
               "quotes": len(quotes)}
    return summary, reported, by_ticker, issues


def _match(side, report, ticker, issuer, session, compared, reasons):
    _, reported, rows, issues = report
    reasons.extend(issues)
    matches = rows.get(ticker, ())
    if len(matches) != 1:
        reasons.append(side + ("_duplicate" if matches else "_missing"))
        return None
    owner, price, event, received = matches[0]
    if owner != issuer:
        reasons.append(side + "_issuer_mismatch")
    if received < session.opening:
        reasons.append(side + "_receipt_before_open")
    if received > reported:
        reasons.append(side + "_receipt_after_report")
    if compared - received > _AGE:
        reasons.append(side + "_receipt_stale")
    if event is not None:
        if event > received:
            reasons.append(side + "_event_after_receipt")
        if not session.opening <= event <= session.close:
            reasons.append(side + "_event_outside_session")
        if compared - event > _AGE:
            reasons.append(side + "_event_stale")
    if not session.valid_at(event or received):
        reasons.append(side + "_calendar_unavailable")
    return {"price": format(price, "f") if isinstance(price, Decimal) else str(price),
            "received_at": received.isoformat(), "receipt_age_seconds": (compared - received).total_seconds(),
            "event_at": event.isoformat() if event else None,
            "event_age_seconds": (compared - event).total_seconds() if event else None}


class _Protection:
    """Audit carried levels and a previous daily exit at the comparison clock."""

    def __init__(self, market, compared):
        self.compared = compared
        source = market.evidence._source
        self.calendar, self.day = source.calendar, market.as_of
        self.session = self.calendar[self.day]
        self.prior = None
        if len(market.sessions) < 2:
            return
        prior = self.prior = Evidence(source, market.sessions[-2], None)
        full = prior.market(selector="full")
        self.rows = {r["ticker"]: r for r in full.candidates(len(prior.sessions) - 1)}

        # A correction received between decisions can invalidate the saved
        # rule. Never recompute that rule using the later observation.
        first = prior.sessions[-full.lookback:][0]
        late = {(version, terms) for when, version, terms in source.observations
                if prior.cutoff < when <= compared and first <= terms[0].date <= prior.as_of}
        if late:
            late.difference_update((version, terms) for when, version, terms in source.observations
                                   if when <= prior.cutoff)
        self.changed = {terms[0].key for _, terms in late}
        self.actions = {}
        for ticker, issuer, event in source.actions:
            if event["known_at"] > compared:
                continue
            if event["ex_date"] == self.day:
                self.actions[ticker] = issuer, event
                self.changed.add(ticker)
            elif first <= event["ex_date"] <= prior.as_of and event["known_at"] > prior.cutoff:
                self.changed.add(ticker)

    def _trend(self, ticker, identity, problem):
        if problem:
            return None, problem
        reference = self.calendar[self.prior.as_of]
        if identity != self.prior.input_id or ticker in self.changed:
            return None, "reference_changed"
        if reference.calendar_start is None:
            return None, "reference_calendar_unknown"
        if not reference.valid_at(self.compared):
            return None, "reference_calendar_expired"
        row = self.rows.get(ticker, {})
        rules = row.get("features", {}).get("daily_rules")
        if not rules or "inactive_session" in row["reasons"]:
            return None, "trend_unavailable"
        return rules["trend"]["exit"], None

    def _levels(self, ticker, issuer, day, stop, target):
        if not self.prior or day != self.prior.as_of:
            return None, "reference_session_unavailable"
        if (self.prior.issuers.get(ticker) != issuer
                or {"ambiguous_listing", "listing_ineligible"}.intersection(self.prior.blocked.get(ticker, ()))):
            return None, "reference_listing_unavailable"
        if self.session.reviewed is None or self.session.reviewed > self.compared:
            return None, "actions_unknown"
        if ticker in self.actions:
            owner, event = self.actions[ticker]
            if owner != issuer or not event["known_before_open"]:
                return None, "action_unavailable"
            if event["kind"] == "split":
                shares = Fraction(event["numerator"], event["denominator"])
                return (stop / shares, target / shares), None
            if event["kind"] != "dividend":
                return None, "action_unavailable"
            settled = event.get("settlement_reviewed_at", event.get("settled_at"))
            amount = Fraction(str(event["amount"]))
            if not settled or settled > self.compared or amount >= stop:
                return None, "dividend_unavailable"
            return (stop - amount, target - amount), None
        return (stop, target), None

    def audit(self, row, terms):
        _require(isinstance(terms, dict) and _PROTECTION <= terms.keys() <= _PROTECTION | {"exit_history"}
                 and re.fullmatch("[0-9a-f]{64}", terms["input_id"])
                 and terms["pending"] in (None, "stop", "target")
                 and all(type(terms[k]) in (int, Decimal) for k in ("stop", "target"))
                 and Decimal("1e-8") <= terms["stop"] < terms["target"] <= 10**12,
                 "Invalid paper protection terms")
        day, observed = _day(terms["signal_date"]), _clock(terms["observed_at"])
        _require(day < self.day and observed < self.session.opening
                 and (day not in self.calendar or self.calendar[day].decision <= observed),
                 "Protection must be recorded after the daily decision and before the quote session")
        ticker = row["ticker"]
        levels, problem = self._levels(ticker, row["issuer"], day, Fraction(terms["stop"]), Fraction(terms["target"]))
        trigger = quote_reason = None
        if row["status"] != "within_tolerance":
            quote_reason = "quote_" + row["status"]
        elif not row["secondary"]["event_at"]:
            quote_reason = "event_unknown"
        elif levels:
            stop, target = levels
            prices = (Fraction(row[k]["price"]) for k in ("primary", "secondary"))
            triggers = {"stop" if p <= stop else "target" if p >= target else None for p in prices}
            if len(triggers) > 1:
                quote_reason = "trigger_disagreement"
            else:
                trigger = triggers.pop()
        history = None
        if "exit_history" in terms:
            history = audit_exit_history(terms["exit_history"], row, terms["pending"], self.session, self.compared)
            if history["replayed_quote"]:
                trigger, quote_reason = None, "exit_quote_consumed"
        # An earlier rule cannot explain a detached refusal after a rebound.
        hold = "exit_history_unresolved" if history and not history["pending_supported"] else None
        trend, reason = self._trend(ticker, terms["input_id"], problem or quote_reason or hold)
        if terms["pending"] and not hold:
            status, trigger = "pending", terms["pending"]
        elif trigger or trend:
            status, trigger = "observed", trigger or "trend"
        else:
            status = "withheld" if reason else "clear"
        return {
            "status": status, "trigger": trigger, "signal_date": day.isoformat(),
            "input_id": terms["input_id"], "observed_at": observed.isoformat(),
            "pending": terms["pending"], "quote_reason": quote_reason, "level_reason": problem,
            "effective_stop": str(levels[0]) if levels else None,
            "effective_target": str(levels[1]) if levels else None,
            "trend_exit": trend, "trend_reason": reason,
            **({"exit_history": history} if history else {}),
        }


def _compare(data, market, threshold, *, event_times=None):
    """Keep individually usable trade times separate from the public paired prices."""
    _require(isinstance(data, dict) and data.keys() == _HEADER and type(data["format"]) is int
             and data["format"] == 1 and type(data["synthetic"]) is bool, "Expected a version 1 quote comparison")
    source = market.evidence._source
    day, compared = _day(data["session"]), _clock(data["compared_at"])
    _require(day == market.as_of == market.sessions[-1] == market.evidence.as_of,
             "Expected quotes for the selected exchange session")
    session = source.calendar[day]
    _require(session.opening <= compared <= market.evidence.cutoff and compared <= datetime.now(UTC)
             and compared.astimezone(source.zone).date() == day, "Comparison outside the selected cutoff")
    primary, secondary = (_report(data[k], k, source.profile, compared) for k in ("primary", "secondary"))
    _require(primary[0]["source_id"].casefold() != secondary[0]["source_id"].casefold(),
             "Supply distinct quote source labels")
    requested = data["listings"]
    _require(isinstance(requested, list) and 1 <= len(requested) <= 10_000, "Name 1 to 10000 listings")
    # The daily market can include notices received after this intraday observation.
    mappings = defaultdict(list)
    for ticker, issuer, known, start, end, eligible, *_ in source.listings:
        if known <= compared and start <= day:
            mappings[ticker].append((issuer, eligible and day <= end))
    rows, seen, counts = [], set(), Counter()
    limit = Fraction(threshold)
    protection = selection = None
    for item in requested:
        _require(isinstance(item, dict) and _LISTING <= item.keys() <= _LISTING | {"protection", "selection"},
                 "Invalid requested listing")
        ticker, issuer = _listing(item, source.exchange)
        _require(ticker not in seen, "Duplicate requested ticker")
        seen.add(ticker)
        reasons = []
        owners = mappings[ticker]
        if not owners:
            reasons.append("listing_unknown")
        elif len(owners) > 1:
            reasons.append("listing_ambiguous")
        elif owners[0][0] != issuer:
            reasons.append("listing_issuer_mismatch")
        elif not owners[0][1]:
            reasons.append("listing_ineligible")
        if not session.valid_at(compared):
            reasons.append("calendar_unavailable")
        eligible = not reasons
        marks = {}
        for side, report in (("primary", primary), ("secondary", secondary)):
            issues = []
            mark = _match(side, report, ticker, issuer, session, compared, issues)
            # A bad counterpart cannot make a valid trade new again. Neither
            # a disputed identity nor a receipt alone can establish a trade.
            if event_times is not None and eligible and not issues and mark and mark["event_at"]:
                event_times[ticker, side] = _clock(mark["event_at"])
            marks[side] = mark
            reasons.extend(issues)
        row = {"ticker": ticker, "issuer": issuer, "status": "withheld", "reasons": reasons,
               "primary": None, "secondary": None, "gap_pct": None}
        if not reasons:
            a, b = marks["primary"], marks["secondary"]
            first, second = Fraction(a["price"]), Fraction(b["price"])
            gap = abs(second - first) * 100 / first
            status = "within_tolerance" if gap <= limit else "discrepancy"
            row.update(status=status, primary=a, secondary=b, gap_pct=float(gap))
            counts["receipt_only"] += b["event_at"] is None
        if "protection" in item:
            if protection is None:
                protection = _Protection(market, compared)
            row["protection"] = protection.audit(row, item["protection"])
        if "selection" in item:
            if selection is None:
                selection = SelectionReview(market, compared)
            row["selection"] = selection.audit(row, item["selection"])
        counts[row["status"]] += 1
        rows.append(row)
    result = next(k for k in ("withheld", "discrepancy", "within_tolerance") if counts[k])
    return {
        "format": 1, "kind": "quote_cross_check", "status": result, "session": day.isoformat(),
        "input_id": market.evidence.input_id,
        "compared_at": compared.isoformat(), "synthetic": data["synthetic"] or market.evidence.synthetic,
        **{k: source.profile[k] for k in ("exchange", "currency", "unit_scale", "calendar_id")},
        "max_gap_pct": float(threshold), "max_gap_pct_exact": format(threshold, "f"),
        "reports": {"primary": primary[0], "secondary": secondary[0]},
        "counts": {"requested": len(rows), "compared": len(rows) - counts["withheld"],
                   **{k: counts[k] for k in ("within_tolerance", "discrepancy", "withheld", "receipt_only")}},
        "rows": rows, "verified_sources": False, "verified_price_age": False,
        "trading_authority": False, "replaces_prices": False,
        "limitations": [
            "The comparison uses supplied clocks and raw quote units. Displayed percentages can round.",
            "A receipt time cannot establish the age of the underlying price.",
            "Distinct labels cannot establish source independence. No prices are replaced or orders authorized.",
            *(["Protection uses supplied paper levels. A pending or observed trigger cannot prove a fill."]
              if protection else []),
            *(["Selection checks compare supplied price records only. An unchanged window cannot establish a fill."]
              if selection else []),
        ],
    }


@research_arithmetic()
def review_quotes(market: EvidenceMarket, path: Path, *, max_gap_pct=2) -> dict:
    """Compare two local reports at the supplied historical instant. Never fetch or substitute prices."""
    _require(isinstance(market, EvidenceMarket), "Supply a dated evidence market")
    with Path(path).open("rb") as stream:
        raw = stream.read(_LIMIT + 1)
    _require(len(raw) <= _LIMIT, "Supply at most 4 MiB of quote reports")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique,
                          parse_float=_decimal, parse_constant=_decimal)
        result = _compare(data, market, _threshold(max_gap_pct))
    except (AttributeError, InvalidOperation, KeyError, OverflowError, RecursionError, TypeError):
        raise ValueError("Malformed quote reports or comparison settings") from None
    return {**result, "quote_sha256": hashlib.sha256(raw).hexdigest()}


def attach_quotes(result: dict, check: dict | None) -> dict:
    """Annotate finished research without using observations to select a listing."""
    if check is None:
        return result
    context = result.get("context", {})
    session = check.get("session")
    _require(session and session == context.get("as_of") == context.get("last_session")
             and session == result.get("signal_date", session)
             and all(key in context and check.get(key) == context[key]
                     for key in ("input_id", "currency", "exchange", "unit_scale"))
             and ("calendar_id" not in context or check.get("calendar_id") == context["calendar_id"])
             and _clock(check.get("compared_at")) <= _clock(context.get("cutoff")),
             "Quote check does not match this decision and evidence snapshot")
    result = {**result, "quote_check": {k: v for k, v in check.items() if k != "rows"}}
    observations = {(row["ticker"], row["issuer"]): row for row in check["rows"]}

    def annotate(row):
        key = row["ticker"], row.get("issuer")
        return {**row, "quote_observation": observations.get(key)}

    if "matches" in result:
        result["matches"] = [annotate(item) for item in result["matches"]]
    elif "ticker" in result:
        result = annotate(result)
    return result


def _demo_pair(venue):
    _require(isinstance(venue, str) and venue in _TERMS, "Choose us, uk, japan or india")
    name, _, close, currency, scale, *_ = _TERMS[venue]
    try:
        zone = ZoneInfo(name)
    except ZoneInfoNotFoundError:
        raise ValueError("Missing time zone database. Install tzdata.") from None
    exchange = _PROFILES[venue][0]
    day = date(2025, 12, 31)
    end = datetime.combine(day, close, zone)
    listings = [{"ticker": f"{exchange}:{symbol}", "issuer": f"demo-{venue}-{symbol}"}
                for symbol in ("ALPHA", "SPL_WAVE")]

    def report(side, prices):
        quotes = [{**item, "price": int(price / scale), "received_at": (end + timedelta(seconds=2)).isoformat(),
                   "event_at": end.isoformat()} for item, price in zip(listings, prices, strict=True)]
        if side == "secondary":
            del quotes[-1]["event_at"]
        return {"source_id": f"demo-{side}", "exchange": exchange, "currency": currency,
                "unit_scale": scale, "calendar_id": "fictional-weekdays-v1",
                "reported_at": (end + timedelta(seconds=3)).isoformat(), "quotes": quotes}

    return {"format": 1, "synthetic": True, "session": day.isoformat(), "listings": listings,
            "compared_at": (end + timedelta(seconds=5)).isoformat(),
            "primary": report("primary", (100, 250)), "secondary": report("secondary", (102, 256))}


def write_quote_demo(output: Path, venue: str) -> dict:
    """Write two fictional reports for the last session of the matching evidence demo."""
    from .study import _outside_forecast_book

    _outside_forecast_book(output)
    data = _demo_pair(venue)
    with Path(output).open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")
    return {"format": "quotes", "market": venue, "exchange": data["primary"]["exchange"], "synthetic": True,
            "as_of": data["session"], "compared_at": data["compared_at"], "output": str(output)}
