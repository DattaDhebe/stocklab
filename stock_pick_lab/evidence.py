"""Project a single-venue, append-only evidence file at each decision clock."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from copy import copy, deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from functools import cached_property
from math import isfinite
from pathlib import Path
from statistics import fmean
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .arithmetic import checked_float
from .calendar_receipts import (
    Receipt,
    available_by,
    canonical,
    parse_inventory,
    parse_receipt,
)
from .data import _bar, _identity
from .demo import is_demo
from .research import (
    LOOKBACK,
    Market,
    _AdjustedBar,
    _features,
    _rank,
    _relative_strength,
)
from .stable_input import Snapshot, read_snapshot


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "Duplicate evidence field")
    return result


def _day(value: str) -> date:
    day = date.fromisoformat(value)
    _require(value == day.isoformat(), "Use YYYY-MM-DD for session dates")
    return day


_TIMESTAMP = re.compile(
    r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6}(?P<padding>0*))?"
    r"(?P<offset>Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", re.ASCII)


def _clock(value: str, *, zone: ZoneInfo | None = None, record=False) -> datetime:
    """Validate precision and offset before fromisoformat can truncate or normalize."""
    match = _TIMESTAMP.fullmatch(value) if isinstance(value, str) else None
    _require(match, "Expected a timestamp with seconds, exact microsecond precision and UTC offset")
    if record:
        _require(match["offset"] == "+00:00" and not match["padding"],
                 "Expected UTC record with explicit +00:00 and at most six fractional digits")
    if match["padding"]:
        value = value[:match.start("padding")] + match["offset"]
    try:
        original = datetime.fromisoformat(value)
        instant = original.astimezone(UTC)
        if zone is not None:
            offset = original.utcoffset()
            _require(not offset or offset == instant.astimezone(zone).utcoffset(),
                     "Use UTC or an exchange-local offset valid at this instant")
        return instant
    except OverflowError:
        raise ValueError("Timestamp outside the supported date range") from None


def _record_clock(value: str) -> datetime:
    """Preserve the stricter spelling used in checksummed records and signed receipts."""
    return _clock(value, record=True)


def _receipt_problem(evidence, day, received):
    """A raw bar needs a dated receipt between session close and the review cutoff."""
    if received is None:
        return "missing_price_receipt"
    session = evidence._source.calendar.get(day)
    if (type(received) is not datetime or received.utcoffset() is None
            or session is None or received < session.close):
        return "invalid_price_receipt"
    return "late_price_receipt" if received > evidence.cutoff else None


def _number(value, low=-1e18, high=1e18):
    _require(type(value) in (float, int) and low <= value <= high and
             (value == 0 or abs(value) >= 1e-18), "Invalid numeric field")
    return value


def _label(value):
    _require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9&.:_-]{0,95}", value), "Invalid identifier")
    return value


def _source_id(value):
    _require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}", value), "Expected an opaque source identifier")
    return value


def _index(value):
    if value is None:
        return None
    venue, symbol = _identity(*value.split(":"))
    _require(venue == "INDEX", "Expected INDEX:SYMBOL index")
    return f"INDEX:{symbol}"


def _lot(value):
    _require(type(value) is int and 1 <= value <= 10**9, "Invalid lot size")
    return value


def _revision(row):
    revision = row.get("revision", 0)
    _require(type(revision) is int and revision >= 0, "Invalid revision")
    return revision


def _revisions(records):
    """Keep the first receipt of each identical claim. Never break a conflict by row order."""
    versions = {}
    for when, revision, terms in sorted(records, key=lambda x: x[0]):
        if revision in versions and terms != versions[revision][1]:
            return None
        versions.setdefault(revision, (when, terms))
    if list(versions) != list(range(len(versions))):
        return None
    if len({when for when, _ in versions.values()}) != len(versions):
        return None
    return versions


def _price_flags(row):
    """Preserve ordinary and withdrawn claim identities. Disputes add one marker."""
    withdrawn = row.get("withdrawn", False)
    disputed = row.get("disputed", False)
    _require(type(withdrawn) is bool, "Invalid withdrawal flag")
    _require(type(disputed) is bool and not (withdrawn and disputed), "Invalid price dispute flag")
    return (withdrawn, True) if disputed else (withdrawn,)


def _latest_price(records):
    """Return receipt, terms and distinct revision count, or no defensible price."""
    if len(records) == 1:
        # A lone original still needs an undisputed receipt. A correction
        # in isolation is missing the earlier revisions.
        when, revision, terms = records[0]
        return (when, terms, 1) if revision == 0 and len(terms) == 4 else None
    # A provider may dispute the receipt even when all numeric values
    # agree. A later numeric revision cannot certify the disputed source.
    if any(len(terms) != 4 for _, _, terms in records):
        return None
    versions = _revisions(records)
    if not versions:
        return None
    when, terms = versions[len(versions) - 1]
    return when, terms, len(versions)


def _latest_disclosure(records):
    """A later review or second receipt must not mask a stale source."""
    versions = _revisions(records)
    if not versions:
        return None
    primary = secondary = None
    linked = False
    for known, terms in versions.values():
        # Single-source news uses its first receipt as the availability time.
        first = terms.get("received_at", known)
        second = terms.get("verification_received_at")
        if primary is not None and first < primary:
            return None
        if secondary is not None and (second is None or second < secondary):
            return None
        if linked and "document_id" not in terms:
            return None
        linked = "document_id" in terms
        primary, secondary = first, second
    return versions[len(versions) - 1]


@dataclass(frozen=True)
class _Session:
    opening: datetime
    close: datetime
    decision: datetime
    reviewed: datetime | None
    calendar_start: datetime | None
    calendar_end: datetime | None
    calendar_received: Receipt | None
    actions_received: datetime | None
    review_digest: str | None = None
    calendar_documents: tuple[tuple[str, str, int], ...] = ()
    quote_open: datetime | None = None
    quote_close: datetime | None = None
    history_ready_at: datetime | None = None
    configured_decision: datetime | None = None

    def valid_at(self, clock):
        return self.calendar_start is None or self.calendar_start <= clock < self.calendar_end

    def review_terms(self, cutoff):
        """Pin both scheduled clocks even when only one determines the decision."""
        clocks = (("history_ready_at", self.history_ready_at.isoformat(), self.configured_decision.isoformat())
                  if self.history_ready_at else ())
        if self.review_digest is None or self.calendar_start > cutoff:
            return clocks
        return (self.review_digest, self.calendar_start.isoformat(), self.calendar_end.isoformat(),
                canonical(self.calendar_received) if self.calendar_received else None, *clocks)

    def history_clocks(self):
        if self.history_ready_at is None:
            return {}
        return {"history_ready_utc": self.history_ready_at.isoformat(),
                "configured_decision_utc": self.configured_decision.isoformat()}


def _on_local_day(start, end, day, zone):
    """Check a closed UTC interval, including dates hidden by a clock rollback."""
    first, last = start.astimezone(zone), end.astimezone(zone)
    if first.date() != day or last.date() != day:
        return False
    if first.utcoffset() <= last.utcoffset():
        return True
    # A backward shift can repeat midnight. Check the last instant before
    # the second start of this day and the first possible start of tomorrow.
    midnight = first.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=UTC)
    before = midnight - last.utcoffset() - timedelta(microseconds=1)
    after = midnight - first.utcoffset() + timedelta(days=1)
    return all(t.astimezone(zone).date() == day for t in (before, after) if start <= t <= end)


def _calendar(sessions, zone):
    calendar = {}
    releases, sources, sizes = {}, {}, {}
    previous = None
    for row in sessions:
        day = _day(row["date"])
        fields = ("open", "close", "decision")
        clocks = [_clock(row[key], zone=zone) for key in fields]
        opening, close, decision = clocks
        _require(_on_local_day(opening, decision, day, zone) and close.astimezone(zone).date() == day
                 and opening < close <= decision and (not previous or previous < opening),
                 "Invalid session order or exchange-local date")
        review = _clock(row["actions_reviewed_at"]) if "actions_reviewed_at" in row else None
        _require(day not in calendar and (review is None or review >= opening),
                 "Duplicate session or premature action review")
        inventory = _clock(row["actions_received_at"]) if "actions_received_at" in row else None
        _require(inventory is None or review is not None and inventory <= review,
                 "Action inventory receipt must precede or match its review")
        start = end = received = digest = None
        documents = ()
        if {"calendar_known_at", "calendar_expires_at", "calendar_received_at", "calendar_review"}.intersection(row):
            _require("calendar_known_at" in row and "calendar_expires_at" in row,
                     "Supply the calendar review start and expiry together")
            start, end = _clock(row["calendar_known_at"]), _clock(row["calendar_expires_at"])
            _require(start < end, "Invalid calendar review interval")
            if "calendar_received_at" in row:
                received = parse_receipt(row["calendar_received_at"])
                _require(available_by(received, start), "Calendar receipt arrived after its recorded review")
            if "calendar_review" in row:
                release = parse_inventory(row["calendar_review"])
                _require(release.verified_at <= start and (not received or available_by(received, release.verified_at)),
                         "Calendar verification must cover the receipt and precede or match the review")
                digest = release.digest
                terms = digest, start, end, received
                # Keep one immutable receipt list even when thousands of dates share the same review.
                original, documents = releases.setdefault(release.review_id, (terms, release.documents))
                _require(original == terms, "Conflicting calendar review ID")
                for source, checksum, length in release.documents:
                    _require(sources.setdefault(source, checksum) == checksum
                             and sizes.setdefault(checksum, length) == length,
                             "Conflicting calendar source or document size across reviews")
        quote_open = quote_close = None
        if "quote_open" in row or "quote_close" in row:
            _require(start is not None and "quote_open" in row and "quote_close" in row,
                     "Supply paired quote hours with a dated calendar review")
            quote_open, quote_close = (_clock(row[k], zone=zone) for k in ("quote_open", "quote_close"))
            _require(quote_open < quote_close and _on_local_day(quote_open, quote_close, day, zone),
                     "Use increasing quote hours on the exchange-local session date")
        # A predeclared delivery floor is independent of actual bar receipts.
        # Keep the original decision too, so an existing plan cannot be retimed.
        ready = configured = None
        if "history_ready_at" in row:
            ready = _clock(row["history_ready_at"], zone=zone)
            _require(ready.astimezone(zone).date() == day and
                     (ready <= decision or _on_local_day(decision, ready, day, zone)),
                     "Expected daily history time on the session date")
            configured, decision = decision, max(decision, ready)
        calendar[day] = _Session(opening, close, decision, review, start, end, received, inventory, digest, documents,
                                 quote_open, quote_close, ready, configured)
        previous = decision
    return calendar


def share_factor(action):
    """Return the exact signal-history unit ratio, without asserting delivery or sale eligibility."""
    _require(isinstance(action, dict) and action.get("kind") in ("split", "bonus"),
             "Expected a split or bonus action")
    n, d = action.get("numerator"), action.get("denominator")
    _require(all(type(x) is int and 1 <= x <= 10**9 for x in (n, d)), "Invalid share ratio")
    if action["kind"] == "bonus":
        return Fraction(d + n, d)
    _require(n != d, "Ambiguous split")
    return Fraction(n, d)


def _action(row, calendar, zone):
    day = _day(row["ex_date"])
    known = _clock(row["known_at"])
    _require(calendar and (day in calendar or day > next(reversed(calendar))),
             "Action ex-date missing from the session calendar")
    result = {"kind": row["kind"], "ex_date": day, "known_at": known,
              "known_before_open": day in calendar and known < calendar[day].opening}
    if row["kind"] in ("split", "bonus"):
        _require(not {"amount", "pay_date", "settled_at", "settlement_reviewed_at"}.intersection(row),
                 "Unexpected cash terms for a share action")
        factor = share_factor(row)
        result.update(numerator=row["numerator"], denominator=row["denominator"])
        if row["kind"] == "split":
            result["factor"] = float(factor)
    else:
        _require(row["kind"] == "dividend" and not {"numerator", "denominator"}.intersection(row),
                 "Unsupported corporate action")
        payment = _day(row["pay_date"]) if "pay_date" in row else None
        receipt = _clock(row["settled_at"]) if "settled_at" in row else None
        _require((not payment or payment >= day)
                 and (not receipt or payment and receipt.astimezone(zone).date() >= payment
                      and receipt >= known), "Invalid dividend settlement")
        result.update(amount=_number(row["amount"], 1e-12, 1e12),
                      pay_date=payment, settled_at=receipt)
        if "settlement_reviewed_at" in row:
            review = _clock(row["settlement_reviewed_at"])
            _require(receipt and receipt <= review, "Review requires a prior dividend receipt")
            result["settlement_reviewed_at"] = review
    return result


_MAX_AGE = {"annual": 550, "half_year": 380, "quarter": 200}
_AMOUNTS = ("revenue", "net_profit", "operating_cash_flow", "total_debt",
            "cash_and_equivalents", "total_equity")
_FIELDS = {
    "sessions": ("date open close decision actions_reviewed_at actions_received_at calendar_known_at "
                 "calendar_expires_at calendar_received_at calendar_review quote_open quote_close history_ready_at"),
    "listings": "ticker issuer from through known_at eligible lot_size sector sector_index",
    "assignment_starts": "ticker issuer from known_at",
    "sector_reviews": "ticker issuer sector sector_index received_at reviewed_at expires_at",
    "entry_reviews": ("ticker issuer from through received_at reviewed_at expires_at "
                      "source_expires_at basis_expires_at complete"),
    "bars": "ticker issuer date open high low close volume received_at revision limit_down limit_up withdrawn disputed",
    "actions": ("ticker issuer kind ex_date known_at numerator denominator amount pay_date settled_at "
                "settlement_reviewed_at"),
    "filing_documents": "document_id sha256 received_at",
    "filing_notices": "publication_id document_id ticker issuer published_at received_at",
    "filings": ("ticker issuer period_end published_at received_at verification_received_at reviewed_at "
                "publication_id document_id sha256 "
                "revision period scope "
                "basis currency " + " ".join(_AMOUNTS)),
    "sentiment": ("ticker issuer published_at received_at verification_received_at id score revision withdrawn "
                  "publication_id document_id sha256"),
}


def _validate_structure(data):
    profile = {"version", "synthetic", "price_basis", "exchange", "benchmark", "market_index", "timezone",
               "calendar_id", "source_id", "currency", "unit_scale", "lot_size", "cost_bps",
               "buy_tax_bps", "sell_tax_bps", "charges"}
    _require(isinstance(data, dict) and data.keys() <= profile.union(_FIELDS),
             "Unsupported manifest fields")
    for group, names in _FIELDS.items():
        fields = set(names.split())
        rows = data.get(group, [])
        _require(isinstance(rows, list) and all(isinstance(row, dict) and row.keys() <= fields
                                               for row in rows), f"Invalid or unknown {group} fields")


def _disclosure(row, kind, zone):
    published, received = _clock(row["published_at"]), _clock(row["received_at"])
    _require(published <= received, "Receipt predates publication")
    available = received
    receipts = {}
    if "verification_received_at" in row:
        second = _clock(row["verification_received_at"])
        _require(published <= second, "Verification receipt predates publication")
        available = max(received, second)
        receipts = {"received_at": received, "verification_received_at": second}
    if kind == "sentiment":
        revision = _revision(row)
        if "withdrawn" in row:
            _require(row["withdrawn"] is True and revision > 0 and "score" not in row,
                     "A news withdrawal requires a later revision and no score")
            claim = {"withdrawn": True}
        else:
            claim = {"score": _number(row["score"], -1, 1)}
        return available, _label(row["id"]), revision, {"published_at": published, **claim, **receipts}
    reviewed = _clock(row["reviewed_at"])
    end = _day(row["period_end"])
    _require(end <= published.astimezone(zone).date() and available <= reviewed
             and row["period"] in _MAX_AGE and re.fullmatch("[A-Z]{3}", row["currency"]),
             "Invalid filing basis or clock")
    values = {field: _number(row[field]) for field in _AMOUNTS if field in row}
    values.update({key: _label(row[key]) for key in ("scope", "basis", "currency", "period")})
    values.update(published_at=published, received_at=received)
    values.update(receipts)
    return reviewed, end, _revision(row), values


class _Manifest:
    """Read inputs once. A historical projection never reopens the configured file."""

    # File custody is local to new writes and never enters historical identifiers.
    receipt: Snapshot | None = None

    def __init__(self, data):
        _validate_structure(data)
        _require(type(data["version"]) is int and data["version"] == 1
                 and data["price_basis"] == "raw" and type(data["synthetic"]) is bool,
                 "Expected version 1 raw daily evidence")
        self.exchange, _ = _identity(data["exchange"], "X")
        _require(self.exchange != "INDEX" and re.fullmatch("[A-Z]{3}", data["currency"]),
                 "Invalid venue or currency")
        self.benchmark = _index(data.get("benchmark"))
        self.indices = {self.benchmark}
        _require(re.fullmatch(r"[\w+-]+(?:/[\w+-]+)*", data["timezone"], re.ASCII)
                 and data["timezone"] not in {"localtime", "posixrules"}, "Invalid timezone")
        self.zone = ZoneInfo(data["timezone"])
        self.profile = {
            "source_id": _source_id(data["source_id"]), "synthetic": data["synthetic"],
            "timezone": self.zone.key, "calendar_id": _source_id(data["calendar_id"]),
            "exchange": self.exchange, "currency": data["currency"],
            "benchmark": self.benchmark, "lot_size": _lot(data["lot_size"]),
            "unit_scale": _number(data["unit_scale"], 1e-9, 1e9),
            "cost_bps": _number(data["cost_bps"], 0, 1000) if "cost_bps" in data else None,
        }
        self.market_index = data.get("market_index")
        if "market_index" in data:
            key = self.market_index
            _require(type(key) is str and key.count(":") == 1 and _index(key) == key and key != self.benchmark,
                     "Use a distinct canonical INDEX:SYMBOL for market_index")
            self.profile["market_index"] = key
            self.indices.add(key)
        for field in ("buy_tax_bps", "sell_tax_bps"):
            if field in data:
                self.profile[field] = _number(data[field], 0, 1000)
        if "charges" in data:
            from .charges import validate_charges
            _require(not any(self.profile.get(k) for k in ("cost_bps", "buy_tax_bps", "sell_tax_bps")),
                     "Do not combine itemized charges with proportional cost or tax rates")
            self.profile.update(charges=validate_charges(data["charges"]), cost_bps=0)
        self.calendar = _calendar(data["sessions"], self.zone)
        self.listings, self.observations, self.actions, self.disclosures = [], [], [], []
        for row in data["listings"]:
            start = _day(row["from"])
            end = _day(row["through"]) if "through" in row else date.max
            _require(start <= end and type(row["eligible"]) is bool, "Invalid listing interval")
            index = _index(row.get("sector_index"))
            self.indices.add(index)
            self.listings.append((*self._key(row), _clock(row["known_at"]), start, end,
                                  row["eligible"], _lot(row.get("lot_size", self.profile["lot_size"])),
                                  _label(row["sector"]) if "sector" in row else None, index))
        # Changes of instrument mapping are diagnostics, never authority to join prices.
        assignments = {}
        if data.get("assignment_starts"):
            intervals = defaultdict(list)
            for ticker, issuer, _, start, end, *_ in self.listings:
                intervals[ticker, issuer].append((start, end))
            for row in data["assignment_starts"]:
                ticker, issuer = self._key(row)
                start = _day(row["from"])
                _require(start in self.calendar and (ticker, start) not in assignments
                         and any(a <= start <= b for a, b in intervals[ticker, issuer]),
                         "Expected a unique assignment start on a session of the matching listing")
                assignments[ticker, start] = (ticker, issuer, start, _clock(row["known_at"]))
        self.assignment_starts = sorted(assignments.values())
        from .entry_review import parse_entry_reviews
        from .sectors import parse_reviews
        self.entry_reviews = parse_entry_reviews(data.get("entry_reviews", []), self._key)
        self.sector_reviews = parse_reviews(data.get("sector_reviews", []), self.exchange)
        self.indices.update(r.sector_index for r in self.sector_reviews)
        for row in data["bars"]:
            ticker, issuer = self._key(row, allow_index=True)
            _require(type(row["volume"]) is int, "Expected integer share volume")
            values = [str(_number(row[field])) for field in ("open", "high", "low", "close", "volume")]
            bar = _bar(row["date"], *ticker.split(":"), values)
            received = _clock(row["received_at"])
            _require(received >= self.calendar[bar.date].close, "Bar received before session close")
            limits = None
            if "limit_down" in row or "limit_up" in row:
                low, high = (_number(row[key], 1e-8, 1e12) for key in ("limit_down", "limit_up"))
                _require(low <= bar.low and high >= bar.high, "Bar outside price limits")
                limits = (low, high)
            self.observations.append((received, _revision(row), (bar, issuer, limits, *_price_flags(row))))
        for row in data.get("actions", []):
            self.actions.append((*self._key(row), _action(row, self.calendar, self.zone)))
        from .disclosure_sources import DisclosureSources
        self.disclosure_sources = DisclosureSources(data, self._key)
        for kind in ("filings", "sentiment"):
            for row in data.get(kind, []):
                identity = self._key(row)
                event = _disclosure(row, kind, self.zone)
                self.disclosure_sources.bind(row, identity, event[-1])
                self.disclosures.append((*identity, kind, *event))

    def _key(self, row, allow_index=False):
        venue, symbol = _identity(*row["ticker"].split(":"))
        ticker = f"{venue}:{symbol}"
        _require(venue == self.exchange or allow_index and ticker in self.indices,
                 "Listing outside the configured exchange or benchmark")
        return ticker, _label(row["issuer"])


def _reports(events, issuers, sources):
    """Resolve visible versions of each listed issuer's stories and fiscal periods."""
    groups = defaultdict(list)
    foreign = {}
    for ticker, issuer, kind, known, key, revision, terms in events:
        identity = ticker, kind, key
        if issuers.get(ticker) == issuer:
            groups[identity].append((known, revision, terms))
        else:
            # A competing issuer may dispute an existing identity. Never add
            # its statements or news as observations for the listed issuer.
            published = terms["published_at"]
            foreign[identity] = max(published, foreign.get(identity, published))
    filings, news, issues = defaultdict(dict), defaultdict(list), {}
    for identity, records in groups.items():
        ticker, kind, key = identity
        latest = None if identity in foreign else _latest_disclosure(records)
        if latest and (issue := sources.issue(latest[1])):
            when, reason = issue
            issues[ticker, issuers[ticker], kind, key] = max(when, latest[0]), reason
            latest = None
        if kind == "filings":
            filings[ticker][key] = latest
        else:
            # Retain the receipt history, but exclude a resolved withdrawal
            # from the mean. A disputed withdrawal is still a news conflict.
            if latest and latest[1].get("withdrawn"):
                continue
            # Valid corrections can move a publication out of the lookback.
            # On a dispute, every possible publication time must be outside.
            published = (latest[1]["published_at"] if latest
                         else max(terms["published_at"] for _, _, terms in records))
            news[ticker].append((max(published, foreign.get(identity, published)), latest))
    return dict(filings), dict(news), {ticker for ticker, _, _ in foreign}, issues


def _recent_news(events, cutoff, days):
    window = timedelta(days=days)
    scores = []
    for published, latest in events:
        if cutoff - published < window:
            if latest is None:
                return None
            scores.append(latest)
    return scores


def _ratios(reports, day):
    end = max(reports)
    latest = reports[end]
    if latest is None:
        return None
    reviewed, row = latest
    if (day - end).days > _MAX_AGE[row["period"]]:
        return None

    def ratio(numerator, denominator):
        if numerator in row and row.get(denominator, 0) > 0:
            return row[numerator] / row[denominator]
        return None

    result = {key: row[key] for key in ("period", "currency", "scope", "basis")}
    past = None
    try:
        prior_end = end.replace(year=end.year - 1)
    except ValueError:  # February 29 has no exact prior-year anniversary.
        prior_end = None
    if ((prior := reports.get(prior_end))
            and all(prior[1][key] == value for key, value in result.items())):
        past = prior[1]
    revenue_change = profit_change = net_debt = None
    if past and past.get("revenue", 0) > 0 and "revenue" in row:
        revenue_change = row["revenue"] / past["revenue"] - 1
    if past and past.get("net_profit") and "net_profit" in row:
        profit_change = (row["net_profit"] - past["net_profit"]) / abs(past["net_profit"])
    if {"total_debt", "cash_and_equivalents"} <= row.keys() and row.get("total_equity", 0) > 0:
        net_debt = (row["total_debt"] - row["cash_and_equivalents"]) / row["total_equity"]
    result.update(period_end=end.isoformat(), known_at=reviewed.isoformat(),
                  net_profit_margin=ratio("net_profit", "revenue"),
                  debt_to_equity=ratio("total_debt", "total_equity"),
                  cash_conversion=ratio("operating_cash_flow", "net_profit"),
                  revenue_growth_yoy=revenue_change, net_profit_change_yoy=profit_change,
                  net_debt_to_equity=net_debt)
    if "verification_received_at" in row:
        result.update({key: row[key].isoformat() for key in ("received_at", "verification_received_at")})
    if past and prior[0] > reviewed and (revenue_change is not None or profit_change is not None):
        result["comparison_known_at"] = prior[0].isoformat()
    return result


def _facts(reports, events, day, cutoff):
    items = _recent_news(events, cutoff, 7)
    return {
        "filing": _ratios(reports, day) if reports else None,
        "sentiment_7d": ({"count": len(items), "mean": fmean(terms["score"] for _, terms in items)}
                         if items else None),
    }


def _series(bars):
    result = defaultdict(dict)
    for bar in bars:
        result[bar.key][bar.date] = bar
    return dict(result)


class Evidence:
    """One visible prefix of a manifest, including unresolved and excluded observations."""

    def __init__(self, source: _Manifest, as_of: date, cutoff: datetime | None):
        self._source = source
        self.as_of = as_of
        self.sessions = tuple(d for d in source.calendar if d <= as_of)
        _require(self.sessions, "No session through the requested date")
        session = source.calendar[self.sessions[-1]]
        if cutoff is not None:
            _require(cutoff.utcoffset() is not None and cutoff >= session.close
                     and cutoff.astimezone(source.zone).date() == as_of,
                     "Use a timezone-aware decision time after the local close on as_of")
            _require(session.history_ready_at is None or cutoff >= session.decision,
                     "Wait for the session decision and scheduled daily history time")
        self.cutoff = cutoff.astimezone(UTC) if cutoff else session.decision
        self.standard_decision = session.decision
        self.calendar_current = session.valid_at(self.cutoff)
        # Each earlier session keeps its own decision clock. A later review cannot repair it.
        self._calendar_gaps = tuple(d for d in self.sessions[:-1]
                                    if not source.calendar[d].valid_at(source.calendar[d].decision))
        self._calendar_receipts = [(d, received) for d in self.sessions
                                   if (received := source.calendar[d].calendar_received)
                                   and available_by(received, self.cutoff)]
        self.exchange, self.benchmark = source.exchange, source.benchmark
        self.market_index = source.market_index
        self.currency = source.profile["currency"]
        self.unit_scale = self.quote_scale = source.profile["unit_scale"]
        self.cost_bps, self.lot_size = source.profile["cost_bps"], source.profile["lot_size"]
        self.buy_tax_bps = source.profile.get("buy_tax_bps", 0)
        self.sell_tax_bps = source.profile.get("sell_tax_bps", 0)
        self.charges = deepcopy(source.profile.get("charges"))
        self.blocked = defaultdict(list)
        self._inventory = {day: source.calendar[day].reviewed for day in self.sessions
                           if source.calendar[day].reviewed and source.calendar[day].reviewed <= self.cutoff}
        self._listings = [r for r in source.listings if r[2] <= self.cutoff and r[3] <= self.sessions[-1]]
        self._assignment_starts = [r for r in source.assignment_starts
                                   if r[2] <= self.sessions[-1] and r[3] <= self.cutoff]
        self.issuers, self.lots, self.sectors, self.first, self._end = {}, {}, {}, {}, {}
        self.sector_indices = {}
        for ticker, issuer, _, start, end, eligible, lot, sector, index in self._listings:
            if ticker in self.issuers:
                self.blocked[ticker].append("ambiguous_listing")
                continue
            self.issuers[ticker] = issuer
            self.lots[ticker], self.sectors[ticker] = lot, sector
            self.sector_indices[ticker] = index
            self.first[ticker], self._end[ticker] = start, end
            if not eligible or end < as_of:
                self.blocked[ticker].append("listing_ineligible")
        # Keep all disclosed claims in the input digest. Only the latest effective
        # start within the current unambiguous listing can describe a selection.
        self.assignment_from = {
            (key, issuer): start for key, issuer, start, _ in self._assignment_starts
            if self.issuers.get(key) == issuer and not self.blocked.get(key)
            and self.first[key] <= start <= self._end[key]
        }
        indices = {self.benchmark, self.market_index, *self.sector_indices.values()}
        from .sectors import visible_reviews
        states, self._sector_claims = visible_reviews(source.sector_reviews, self.cutoff, self.issuers, source=source)
        self.sector_reviews = {}
        for ticker, (status, sector, sector_index) in states.items():
            self.sector_reviews[ticker] = status
            self.sectors[ticker] = sector
            self.sector_indices[ticker] = sector_index
        # Retain observed prices for former indices so that an append cannot
        # rewrite a prior decision after a classification changes or expires.
        indices.update(r.sector_index for r in source.sector_reviews
                       if r.reviewed_at <= self.cutoff and self.issuers.get(r.ticker) == r.issuer)
        self.received, self.price_limits = {}, {}
        self.raw_bars = self._resolve(indices)
        self.synthetic = source.profile["synthetic"] or is_demo(self.raw_bars)
        self._unresolved_actions = set()
        self._rejected_actions = []
        self.actions = self._visible_actions()
        self._unadjusted_dividends = set()
        self.bars = self._adjust()
        self._events = [e for e in source.disclosures if e[3] <= self.cutoff]
        from .disclosure_sources import VisibleSources
        self._disclosure_receipts = VisibleSources(source.disclosure_sources, self.cutoff)
        owners = {k: issuer for k, issuer in self.issuers.items()
                  if not {"ambiguous_listing", "issuer_conflict"}.intersection(self.blocked.get(k, ()))}
        self._filings, self._news, self._issuer_mismatches, self._disclosure_issues = _reports(
            self._events, owners, self._disclosure_receipts)
        self.facts = {k: _facts(self._filings.get(k), self._news.get(k, ()), as_of, self.cutoff)
                      for k in self.first}
        if not all(day in self._inventory for day in self.sessions[-LOOKBACK:]):
            for ticker in self.first:
                self.blocked[ticker].append("actions_unknown")
        if not self.calendar_current:
            for ticker in self.first:
                self.blocked[ticker].append("calendar_expired" if session.calendar_end <= self.cutoff
                                            else "calendar_unavailable")

    def calendar_allows_fill(self, day: date) -> bool:
        """Check both ends of a simulated session against that day's declared review."""
        session = self._source.calendar.get(day)
        return bool(session and day <= self.sessions[-1] and session.decision <= self.cutoff
                    and session.valid_at(session.opening) and session.valid_at(session.decision))

    def calendar_history_gap(self, lookback: int) -> bool:
        """Report invalid earlier decisions still inside the requested signal window."""
        return bool(self._calendar_gaps and self._calendar_gaps[-1] >= self.sessions[-lookback:][0])

    @cached_property
    def _protection_bars(self):
        """Share the signal-time ATR window across orders without caching a later vintage."""
        first = self.sessions[-min(15, len(self.sessions))]
        return _series(b for b in self.bars if b.date >= first)

    def _resolve(self, indices):
        # Preserve receipt order for input_id. Gather every visible claim and all
        # index identities before choosing a price, even for an early session.
        groups = defaultdict(list)
        index_issuers = defaultdict(set)
        self._observations = []
        for row in self._source.observations:
            if row[0] > self.cutoff:
                continue
            bar, issuer = row[2][:2]
            if bar.date > self.as_of:
                continue
            key = bar.key
            if bar.exchange == "INDEX":
                if key not in indices:
                    continue
                index_issuers[key].add(issuer)
            self._observations.append(row)
            groups[bar.date, key].append(row)
        duplicates = excluded = unresolved = 0
        accepted = []
        self._mixed_benchmark = len(index_issuers.get(self.benchmark, ())) > 1
        lookback_start = self.sessions[-LOOKBACK:][0]
        for stamp in sorted(groups):
            day, key = stamp
            rows = groups[stamp]
            index = key in index_issuers
            if index:
                valid = len(index_issuers[key]) == 1
            else:
                if key not in self.issuers:
                    self.first.setdefault(key, day)
                    self.blocked[key] = ["listing_unknown"]
                    excluded += len(rows)
                    continue
                if not self.first[key] <= day <= self._end[key]:
                    excluded += len(rows)
                    continue
                expected = self.issuers[key]
                valid = ("ambiguous_listing" not in self.blocked.get(key, ())
                         and (rows[0][2][1] == expected if len(rows) == 1 else
                              all(terms[1] == expected for _, _, terms in rows)))
            resolved = _latest_price(rows) if valid else None
            if not resolved:
                unresolved += len(rows)
                if not index and day >= lookback_start:
                    self.blocked[key].append("price_conflict" if valid else "issuer_conflict")
                continue
            when, (bar, _, limits, withdrawn), versions = resolved
            if withdrawn:
                unresolved += len(rows)
                if not index and day >= lookback_start:
                    self.blocked[key].append("price_withdrawn")
                continue
            self.received.setdefault(key, {})[day] = when
            if limits is not None:
                self.price_limits.setdefault(key, {})[day] = limits
            accepted.append(bar)
            duplicates += len(rows) - versions
            excluded += versions - 1
        self.counts = {"source": len(self._observations), "accepted": len(accepted),
                       "duplicates": duplicates, "excluded": excluded, "unresolved": unresolved}
        return accepted

    def _visible_actions(self):
        seen, actions = set(), defaultdict(list)
        for key, issuer, item in self._source.actions:
            day = item["ex_date"]
            if day > self.sessions[-1] or item["known_at"] > self.cutoff:
                continue
            _require((key, day) not in seen, "Multiple actions on one listing session")
            seen.add((key, day))
            action = dict(item)
            if action["kind"] == "dividend":
                settled = action.get("settlement_reviewed_at", action.get("settled_at"))
                action["settled"] = bool(settled and settled <= self.cutoff)
                if not action["settled"]:
                    action.pop("settlement_reviewed_at", None)
                    action["settled_at"] = None
                    action["pay_date"] = None
            if (issuer != self.issuers.get(key) or not self.first[key] <= day <= self._end[key]
                    or action["kind"] == "bonus" and "ambiguous_listing" in self.blocked.get(key, ())):
                self.blocked[key].append("action_identity_unknown")
                self._unresolved_actions.add((key, day))
                # A rejected action inside an exit window can prevent valuation.
                # Bind its date and visible terms without applying it to prices.
                self._rejected_actions.append((key, day, issuer, action))
                continue
            if day in self._inventory and item["known_at"] > self._inventory[day]:
                self.blocked[key].append("action_review_stale")
                self._unresolved_actions.add((key, day))
            actions[key].append(action)
        for rows in actions.values():
            rows.sort(key=lambda r: r["ex_date"])
        return dict(actions)

    def _adjust(self):
        """Scale only signal history, keeping ex-date executions in reported units."""
        # Keep one exact step per applied action. The chart can round a
        # recurring ratio, but a strict comparison needs the original units.
        self._adjustments = changes = {}
        if not self.actions:
            return self.raw_bars
        history = _series(self.raw_bars)
        prior = dict(zip(self.sessions[1:], self.sessions))
        for key, actions in self.actions.items():
            for action in actions:
                day = action["ex_date"]
                if day not in prior:
                    continue
                if action["kind"] in ("split", "bonus"):
                    shares = share_factor(action)
                    changes[key, day] = (1 / shares, shares)
                else:
                    bar = history.get(key, {}).get(prior[day])
                    if not bar or bar.close <= action["amount"]:
                        self.blocked[key].append("dividend_reference_missing")
                        self._unadjusted_dividends.add((key, day))
                        continue
                    discount = Fraction(str(action["amount"])) / Fraction(str(bar.close))
                    changes[key, day] = (1 - discount, 1)
        adjusted = [bar for bar in self.raw_bars if bar.key not in self.actions]
        multipliers = defaultdict(lambda: (Fraction(1), Fraction(1)))
        minimum = Fraction(1, 10**20)
        for day in reversed(self.sessions):
            for key in self.actions:
                price, shares = multipliers[key]
                if bar := history.get(key, {}).get(day):
                    volume = shares * bar.volume
                    # Compose action ratios before converting adjusted decimal prices back to floats.
                    # A three-for-one split must leave 0.30 exactly tied with a later 0.10.
                    opening, high, low, close = (Fraction(str(p)) * price
                                                 for p in (bar.open, bar.high, bar.low, bar.close))
                    _require(minimum <= low <= high <= 10**24 and volume <= 10**30,
                             "Excessive corporate action adjustment")
                    count = int(volume) if volume.denominator == 1 else float(volume)
                    if price == 1:
                        adjusted.append(replace(bar, volume=count))
                    else:
                        adjusted.append(_AdjustedBar(bar.date, bar.exchange, bar.symbol, float(opening),
                                                     float(high), float(low), float(close), count, bar, price))
                if (key, day) in changes:
                    p, s = changes[key, day]
                    multipliers[key] = price * p, shares * s
        return sorted(adjusted, key=lambda b: (b.date, b.key))

    @cached_property
    def input_id(self) -> str:
        """Bind the visible prefix, including conflicts. Exclude later settlement receipts."""
        calendar = []
        for day in self.sessions:
            s = self._source.calendar[day]
            review = (s.calendar_start, s.calendar_end)
            if s.calendar_start and s.calendar_start > self.cutoff:
                review = ("pending", None)
            calendar.append((day, s.opening, s.close, s.decision, self._inventory.get(day), *review,
                             *s.review_terms(self.cutoff)))
        # Preserve version 1 digests for ordinary prices and withdrawals.
        claims = [(when, version, terms if terms[3] or len(terms) > 4 else terms[:3])
                  for when, version, terms in self._observations]
        fields = [1, self._source.profile, self.as_of, self.cutoff, calendar, self._listings,
                  claims, self.actions, self._events, dict(self.blocked)]
        if self._calendar_receipts:
            fields.append(self._calendar_receipts)
        inventory = [(day, self._source.calendar[day].actions_received) for day in self._inventory
                     if self._source.calendar[day].actions_received]
        if inventory:
            fields.append({"action_inventory_receipts": inventory})
        if self._rejected_actions:
            fields.append({"rejected_actions": sorted(self._rejected_actions)})
        if self._sector_claims:
            fields.append({"sector_reviews": self._sector_claims})
        if self._assignment_starts:
            fields.append({"assignment_starts": self._assignment_starts})
        sources = self._disclosure_receipts
        if sources.documents or sources.notices:
            fields.append({"filing_documents": sources.documents, "filing_notices": sources.notices})
        encoded = json.dumps(fields, sort_keys=True, default=str, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()

    def health(self) -> dict:
        missing, first_missing = {}, {}
        invalid = self._calendar_gaps + (() if self.calendar_current else (self.sessions[-1],))
        for key, start in self.first.items():
            end = self._end.get(key, self.as_of)
            received = self.received.get(key, {})
            gaps = [d for d in self.sessions if start <= d <= end and d not in received]
            missing[key] = len(gaps)
            if gaps:
                first_missing[key] = gaps[0].isoformat()
        return {**deepcopy(self._source.profile), "version": 1, "synthetic": self.synthetic,
                "as_of": self.as_of.isoformat(), "cutoff": self.cutoff.isoformat(),
                "input_id": self.input_id, "sessions": len(self.sessions),
                "rows": self.counts, "missing_sessions": missing,
                "first_missing": first_missing,
                "calendar_receipts": len(self._calendar_receipts),
                "sector_reviews": dict(Counter(self.sector_reviews.values())),
                "invalid_calendar_sessions": len(invalid),
                "first_invalid_calendar_session": invalid[0].isoformat() if invalid else None,
                "calendar_review_current": (self.calendar_current if self._source.calendar[
                    self.sessions[-1]].calendar_start is not None else None),
                "unreviewed_sessions": len(self.sessions) - len(self._inventory),
                "blocked": dict(self.blocked), "feed_verified": False,
                "price_basis": "raw", "signals": "split_and_dividend_adjusted"}

    def market(self, min_turnover: float = 0, *, selector: str = "legacy") -> EvidenceMarket:
        return EvidenceMarket(self, min_turnover, selector)

    @cached_property
    def _decision_market(self) -> EvidenceMarket:
        """Freeze the raw bars and action ledger on the scheduled decision clock."""
        return Evidence(self._source, self.as_of, None).market()


class EvidenceMarket(Market):
    """Daily screens use the historical prefix. Outcome consumers receive raw bars."""

    def _publication_inputs(self) -> tuple[Snapshot, ...]:
        receipt = self.evidence._source.receipt
        return (receipt,) if receipt is not None else ()

    def reproject(self):
        """Rebuild derived views from the loaded manifest before auditing an archive."""
        # On a non-session date the implicit decision belongs to the last session.
        cutoff = None if self.evidence.cutoff == self.evidence.standard_decision else self.evidence.cutoff
        inputs = Evidence(self.evidence._source, self.evidence.as_of, cutoff)
        return inputs.market(self.min_turnover, selector=self.selector)

    def __init__(self, evidence, min_turnover, selector):
        _require(isfinite(min_turnover) and min_turnover >= 0, "Invalid minimum turnover")
        self.evidence, self._previous = evidence, None
        self._last_outcome_view = None
        self.exchange, self.benchmark = evidence.exchange, evidence.benchmark
        self.market_index = evidence.market_index
        self.as_of, self.sessions = evidence.as_of, evidence.sessions
        self.first, self.series = evidence.first, _series(evidence.raw_bars)
        self._observed = {bar.date for bar in evidence.raw_bars if bar.exchange == self.exchange}
        for ticker in self.first:
            self.series.setdefault(ticker, {})
        self.min_turnover, self.synthetic = min_turnover, evidence.synthetic
        self.unit_scale, self.cost_bps = evidence.unit_scale, evidence.cost_bps
        self.buy_tax_bps, self.sell_tax_bps = evidence.buy_tax_bps, evidence.sell_tax_bps
        self.charges = deepcopy(evidence.charges)
        self.lot_size, self.price_limits = evidence.lot_size, evidence.price_limits
        _require(selector in ("legacy", "full"), "Unknown selector")
        self.selector = selector
        self.warnings = [
            "Calendar, receipt times, prices and reviews are user supplied and unverified.",
            "Scores are research ranks. No validated probability or execution authority.",
        ]
        if self.synthetic:
            self.warnings.append("Synthetic inputs cannot establish investment performance.")
        if self.sessions[-1] != self.as_of:
            self.warnings.append("No session on the requested cutoff. Watchlist withheld.")
        elif self.as_of not in self._observed:
            self.warnings.append("No usable stock observations for the requested session.")
        if not self.benchmark or any(d not in self.series.get(self.benchmark, {}) for d in self.sessions):
            self.warnings.append("Benchmark absent or incomplete.")
        if self.cost_bps is None:
            self.warnings.append("No venue cost supplied. Any cost scenario is hypothetical.")

    def input_digest(self, cutoff: date) -> str:
        if cutoff == self.as_of:
            return self.evidence.input_id
        return self.at(self.sessions.index(cutoff)).input_id

    def context(self):
        return {**super().context(), "input_id": self.evidence.input_id,
                "cutoff": self.evidence.cutoff.isoformat(), "currency": self.evidence.currency,
                "timezone": self.evidence._source.zone.key, "unit_scale": self.unit_scale,
                "lot_size": self.lot_size, "cost_bps": self.cost_bps,
                "buy_tax_bps": self.buy_tax_bps, "sell_tax_bps": self.sell_tax_bps,
                **({"charges": deepcopy(self.charges)} if self.charges is not None else {}),
                "calendar_sessions": len(self.sessions),
                "latest_observation": max(self._observed).isoformat() if self._observed else None,
                "observed_sessions": len(self._observed)}

    def health(self):
        return {**super().health(), "latest_session_matches_cutoff": self.as_of in self._observed}

    def at(self, index: int) -> Evidence:
        _require(type(index) is int and 0 <= index < len(self.sessions), "Invalid session index")
        day = self.sessions[index]
        if day == self.as_of:
            return self.evidence
        prefix = self._previous
        if prefix is None or prefix.as_of != day:
            prefix = self._previous = Evidence(self.evidence._source, day, None)
        return prefix

    def signal_series(self, index):
        return _series(self.at(index).bars)

    def _outcome_market(self, end: date) -> EvidenceMarket:
        """Resolve identities through the window end at the current evaluation cutoff."""
        visible = self.evidence
        unique = len(visible._listings) == len(visible.issuers)
        if end == self.sessions[-1] or (unique and not visible._mixed_benchmark):
            return self
        if self._last_outcome_view and self._last_outcome_view[0] == end:
            return self._last_outcome_view[1]

        # Only a unique, explicitly ended listing can be separated from a later
        # assignment. Preserve all overlapping or already ambiguous histories.
        through = {}
        for ticker, _, _, start, stop, *_ in visible._listings:
            if start <= end:
                through[ticker] = stop if ticker not in through else date.max
        source = copy(visible._source)
        source.listings = [row for row in visible._listings
                           if row[3] <= end or row[3] <= through.get(row[0], date.max)]
        # Keep every claim about a date in the prefix, including contrary
        # issuer IDs, withdrawals and revisions delivered after the window.
        source.observations = [row for row in source.observations if row[2][0].date <= end]
        source.actions = [row for row in source.actions if row[2]["ex_date"] <= end]
        cutoff = None if visible.cutoff == visible.standard_decision else visible.cutoff
        outcomes = Evidence(source, visible.as_of, cutoff).market(self.min_turnover, selector=self.selector)
        self._last_outcome_view = end, outcomes
        return outcomes

    def _exact_prices(self, window):
        """Read exact prices only when adjusted values are near a decision boundary."""
        ticker = window[-1].key
        actions = self.evidence.actions.get(ticker)
        if not actions or actions[-1]["ex_date"] <= window[0].date:
            return None
        history = self._raw[ticker]
        steps = self.evidence._adjustments

        def read(length, field="close"):
            prices = []
            factor = Fraction(1)
            for bar in reversed(window[-length:]):
                prices.append(Fraction(str(getattr(history[bar.date], field))) * factor)
                # Only earlier bars use the ex-date's adjustment.
                if step := steps.get((ticker, bar.date)):
                    factor *= step[0]
            return prices[::-1]

        return read

    def _features(self, window, aligned, exact=None):
        # Both index comparisons below use reported prices.
        features = _features(window, None, exact)
        ticker = window[-1].key
        history = self._raw[ticker]
        last = history[window[-1].date]
        previous = fmean(history[b.date].volume for b in window[-21:-1])
        features.update(relative_volume=last.volume / previous if previous else None,
                        mean_traded_value_20_proxy=fmean(history[b.date].close * history[b.date].volume
                                                        for b in window[-20:]))
        # Price indices exclude cash income. Compare like with like on the exact same sessions.
        first = history[window[-64].date]
        shares = 1
        for action in self.evidence.actions.get(ticker, ()):
            if action["kind"] in ("split", "bonus") and first.date < action["ex_date"] <= last.date:
                shares *= share_factor(action)
        for name, index in (("relative_strength_63_pct", self.benchmark),
                            ("sector_relative_strength_63_pct", self.evidence.sector_indices[ticker])):
            series = self._raw.get(index, {})
            features[name] = None
            if all(bar.date in series for bar in window[-64:]):
                base, end = series[first.date].close, series[last.date].close
                features[name] = _relative_strength(first.close, last.close, base, end, shares)
        return features

    def candidates(self, index):
        prefix = self.at(index)
        view = copy(self)
        view.evidence, view.as_of, view.sessions = prefix, prefix.as_of, prefix.sessions
        view.first, view.series = prefix.first, _series(prefix.bars)
        view._raw = view.series if prefix.bars is prefix.raw_bars else _series(prefix.raw_bars)
        for key in view.first:
            view.series.setdefault(key, {})
        rows = Market.candidates(view, index)
        rerank = False
        reviewed = all(day in prefix._inventory for day in prefix.sessions[-self.lookback:])
        calendar_gap = prefix.calendar_history_gap(self.lookback)
        issuers = set()
        for row in sorted(rows, key=lambda r: r["ticker"]):
            key = row["ticker"]
            bar = view._raw.get(key, {}).get(prefix.as_of)
            row.update(issuer=prefix.issuers.get(key), sector=prefix.sectors.get(key),
                       sector_index=prefix.sector_indices.get(key),
                       lot_size=prefix.lots.get(key), volume=bar.volume if bar else None,
                       facts=prefix.facts[key])
            if key in prefix.sector_reviews:
                row["sector_review"] = prefix.sector_reviews[key]
            blocked = set(prefix.blocked.get(key, ()))
            if not reviewed:
                blocked.add("actions_unknown")
            if calendar_gap:
                blocked.add("calendar_history_gap")
            if not blocked and row["status"] == "WATCH":
                if row["issuer"] in issuers:
                    blocked.add("duplicate_issuer")
                issuers.add(row["issuer"])
            if blocked:
                if row["status"] == "WATCH":
                    row["reasons"] = []
                    rerank = True
                row.update(status="NO_TRADE", stop=None, target=None, score=None,
                           components={}, features={})
                row["reasons"].extend(sorted(blocked))
        if rerank:
            watch = [r for r in rows if r["status"] == "WATCH"]
            _rank(watch, self.selector)
            rows.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0), r["ticker"]))
        return rows

    def actions_between(self, ticker: str, start_exclusive: date, end_inclusive: date,
                        *, as_of: date | None = None) -> list[dict]:
        prefix = self.evidence if as_of is None else self.at(self.sessions.index(as_of))
        days = [d for d in prefix.sessions if start_exclusive < d <= end_inclusive]
        _require(ticker in prefix.issuers and start_exclusive in prefix.sessions
                 and end_inclusive in prefix.sessions and start_exclusive <= end_inclusive
                 and prefix.first[ticker] <= start_exclusive and end_inclusive <= prefix._end[ticker]
                 and "ambiguous_listing" not in prefix.blocked.get(ticker, ())
                 and all(d in prefix._inventory and (ticker, d) not in prefix._unresolved_actions
                         and prefix.calendar_allows_fill(d)
                         for d in days), "actions_unknown")
        return [dict(a) for a in prefix.actions.get(ticker, ()) if a["ex_date"] in days]


def load_evidence(path: str | Path, as_of: date, cutoff: datetime | None = None) -> Evidence:
    """Read one self-contained local JSON file. No embedded paths or network access."""
    try:
        raw, receipt = read_snapshot(path, sys.maxsize)
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique, parse_float=checked_float)
        del raw
        source = _Manifest(data)
        source.receipt = receipt
        return Evidence(source, as_of, cutoff)
    except ZoneInfoNotFoundError:
        raise ValueError("Unknown timezone or missing IANA database. Install tzdata.") from None
    except (KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        raise ValueError("Invalid evidence fields or date outside the supplied calendar") from None
