"""Compare disclosure timing and overlapping responses without changing any forecast."""

from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import UTC, datetime
from statistics import median

from .evidence import EvidenceMarket, _latest_disclosure, _require
from .provenance import implementation_pin
from .reaction_prices import _window, reaction_prices
from .validation import _digest

_WINDOWS = (1, 3, 5)


def _claims(evidence):
    rows = defaultdict(list)
    for ticker, issuer, kind, known, key, revision, terms in evidence._events:
        rows[kind, ticker, issuer, key].append((known, revision, terms))
    records = []
    conflicts = 0
    for (kind, ticker, issuer, _), versions in rows.items():
        disputed = not _latest_disclosure(versions)
        conflicts += disputed
        # Revisions can correct a value but cannot backdate the first observation.
        known, _, terms = min(versions, key=lambda r: r[0])
        if disputed and not _latest_disclosure([v for v in versions if v[0] == known]):
            # The initial receipt itself was ambiguous. It never established a start.
            continue
        records.append((kind, ticker, issuer, terms["published_at"], known, disputed))
    return records, {"visible_rows": len(evidence._events), "unique": len(rows),
                     "conflicts": conflicts, "unassignable": len(rows) - len(records)}


def _schedule(market, records, clock):
    source = market.evidence._source
    days = market.sessions
    opens = [source.calendar[d].opening for d in days]
    groups = defaultdict(list)
    outside = Counter()
    for ticker, issuer, published, known, disputed in records:
        when = published if clock == "publication" else known
        local = when.astimezone(source.zone).date()
        if local < days[0]:
            outside["before_calendar"] += 1
            continue
        start = bisect_right(opens, when)
        if start == len(days):
            outside["awaiting_start"] += 1
            continue
        mixed = start > 0 and when < source.calendar[days[start - 1]].close
        groups[start, ticker, issuer].append((published, known, mixed, disputed))

    # Lock every spacing before reading prices. Skips do not extend a window.
    selected = []
    last = {}
    for (start, ticker, issuer), claims in sorted(groups.items()):
        retained = []
        for width in _WINDOWS:
            key = ticker, issuer, width
            if start >= last.get(key, 0):
                retained.append(width)
                last[key] = start + width
        first = min(c[0] for c in claims)
        available = min(c[1] for c in claims)
        selected.append((start, {
            "ticker": ticker, "issuer": issuer, "reports": len(claims), "start": days[start].isoformat(),
            "earliest_publication": first.astimezone(source.zone).isoformat(),
            "earliest_availability": available.astimezone(source.zone).isoformat(),
            "late_for_start": sum(c[1] >= opens[start] for c in claims),
            "mixed_reports": sum(c[2] for c in claims), "conflicted_reports": sum(c[3] for c in claims),
            "retained_at": retained,
        }, first.astimezone(source.zone).date()))
    return selected, outside


def _median(values):
    return median(values) if values else None


def _summary(rows):
    horizons = {}
    for width in _WINDOWS:
        results = [row["horizons"][str(width)] for row in rows]
        prices = [r["stock_return_pct"] for r in results if r["status"] == "priced"]
        excess = [r["excess_pp"] for r in results if r["excess_pp"] is not None]
        statuses = Counter(r["status"] for r in results)
        horizons[str(width)] = {
            "priced": len(prices), "unavailable": statuses["unavailable"], "pending": statuses["pending"],
            "reasons": dict(Counter(r["reason"] for r in results if r["reason"])),
            "rose": sum(x > 0 for x in prices), "fell": sum(x < 0 for x in prices),
            "median_return_pct": _median(prices), "paired": len(excess),
            "beat_benchmark": sum(x > 0 for x in excess), "median_excess_pp": _median(excess),
            "median_abs_excess_pp": _median([abs(x) for x in excess]),
        }
    comparisons = [r["larger_than_usual"] for r in rows if r["larger_than_usual"] is not None]
    multiples = [r["relative_volume"] for r in rows if r["relative_volume"] is not None]
    return {"groups": len(rows), "reports": sum(r["reports"] for r in rows), "horizons": horizons,
            "first_session": {"with_baseline": len(comparisons), "larger_than_usual": sum(comparisons),
                              "with_volume": len(multiples), "median_relative_volume": _median(multiples)}}


def _sample(market, records, clock, limit, cache):
    schedule, outside = _schedule(market, records, clock)
    rows = []
    mixed_cache = {}
    for start, row, published in schedule:
        withheld = row["conflicted_reports"] == row["reports"]
        row["mixed_day"] = None
        if row["mixed_reports"]:
            if (market, start - 1) not in mixed_cache:
                mixed_cache.clear()
            row["mixed_day"] = _window(market, row["ticker"], row["issuer"], start - 1, 1, mixed_cache, withheld)[0]
        row.update(reaction_prices(market, row["ticker"], row["issuer"], start, published,
                                   cache=cache, withheld=withheld))
        excess, usual = row["horizons"]["1"]["excess_pp"], row["usual_abs_excess_pp"]
        row["larger_than_usual"] = abs(excess) > usual if excess is not None and usual is not None else None
        rows.append(row)
    spacing = {
        str(width): {"kept": _summary([r for r in rows if width in r["retained_at"]]),
                     "excluded": _summary([r for r in rows if width not in r["retained_at"]])}
        for width in _WINDOWS
    }
    return {
        "reports": len(records), "before_calendar": outside["before_calendar"],
        "awaiting_start": outside["awaiting_start"], "groups": len(rows), "spacing": spacing,
        "detail_digest": _digest(rows), "details": rows[-limit:] if limit else [],
        "details_omitted": max(0, len(rows) - limit),
    }


def review_reactions(market: EvidenceMarket, *, detail_limit: int = 20) -> dict:
    """Use only visible and internally consistent revisions of local dated reports."""
    _require(isinstance(market, EvidenceMarket), "Use --evidence to review disclosure reactions")
    _require(type(detail_limit) is int and 0 <= detail_limit <= 100, "Choose 0 to 100 reaction details")
    market = market.reproject()
    _require(market.evidence.cutoff <= datetime.now(UTC), "Cannot review reactions at a future cutoff")
    records, counts = _claims(market.evidence)
    context = market.context()
    pin = implementation_pin()
    cache = {}
    samples = {
        clock: {kind: _sample(market, [r[1:] for r in records if r[0] == kind], clock, detail_limit, cache)
                for kind in ("filings", "sentiment")}
        for clock in ("publication", "available")
    }
    identity = _digest([pin, context["input_id"], counts,
                        {clock: {k: v["detail_digest"] for k, v in data.items()} for clock, data in samples.items()}])
    return {
        "kind": "disclosure_reactions", "review_id": identity, "implementation": pin, "context": context,
        "claims": counts, **samples, "verified_accuracy": False, "trading_authority": False,
        "automatic_promotion": False,
        "limitations": [
            "Retrospective price associations only. A filing and a headline may describe the same event.",
            "Publication can precede actual availability. Mixed days include time before a report.",
            "Windows longer than their spacing can overlap. Repeated issuers and common shocks remain.",
            "Raw price movements exclude execution, costs and income. Missing paths stay in the counts.",
        ],
    }
