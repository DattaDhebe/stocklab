"""Compare disclosure timing and overlapping responses without changing any forecast."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import UTC, datetime
from statistics import median

from .evidence import EvidenceMarket, _latest_disclosure, _require
from .provenance import implementation_pin
from .reaction_concentration import concentration
from .reaction_prices import _window, reaction_prices
from .validation import _digest

_WINDOWS = (1, 3, 5)


def _claims(evidence):
    rows = defaultdict(list)
    for ticker, issuer, kind, known, key, revision, terms in evidence._events:
        rows[kind, ticker, issuer, key].append((known, revision, terms))
    records, ambiguous = [], []
    conflicts = 0
    for (kind, ticker, issuer, key), versions in rows.items():
        issue = evidence._disclosure_issues.get((ticker, issuer, kind, key))
        disputed = issue is not None or not _latest_disclosure(versions)
        conflicts += disputed
        # Revisions can correct a value but cannot backdate the first observation.
        known, _, terms = min(versions, key=lambda r: r[0])
        if disputed:
            # Even an unassignable report can prevent a claim that a window
            # has no other disclosures. Index all possible publication times.
            ambiguous.extend((kind, ticker, issuer, stamp, known)
                             for stamp in {v["published_at"] for _, _, v in versions})
        if disputed and ((issue and issue[0] <= known)
                         or not _latest_disclosure([v for v in versions if v[0] == known])):
            # The initial receipt itself was ambiguous. It never established a start.
            continue
        records.append((kind, ticker, issuer, terms["published_at"], known, disputed))
    return records, ambiguous, {"visible_rows": len(evidence._events), "unique": len(rows),
                                "conflicts": conflicts, "unassignable": len(rows) - len(records)}


class _Timeline:
    """Index both sources before filtering by first response date, prices or spacing."""

    def __init__(self, market, clock, records, ambiguous):
        self.market = market
        self.events = defaultdict(list)
        self.disputed_starts = set()
        source = market.evidence._source
        self.opens = [source.calendar[d].opening for d in market.sessions]
        for kind, ticker, issuer, published, known, disputed in records:
            if not disputed:
                self.events[ticker, issuer, kind].append(published if clock == "publication" else known)
        for kind, ticker, issuer, published, known in ambiguous:
            when = published if clock == "publication" else known
            self.events[ticker, issuer, "disputed"].append(when)
            # A conflict *before* the opening may belong to the same starting
            # group. Do not schedule it, but do not certify a lone report either.
            if when.astimezone(source.zone).date() >= market.sessions[0]:
                self.disputed_starts.add((kind, ticker, issuer, bisect_right(self.opens, when)))
        for times in self.events.values():
            times.sort()

    def check(self, start, width, group, source_kind):
        evidence = self.market.evidence
        days = self.market.sessions[start:start + width]
        calendar = evidence._source.calendar
        opening = calendar[days[0]].opening
        end = calendar[days[-1]].close if len(days) == width else None
        problems = []
        if end is None or calendar[days[-1]].decision > evidence.cutoff:
            problems.append("awaiting_sessions")
        if any(not calendar[d].valid_at(calendar[d].opening)
               or not calendar[d].valid_at(calendar[d].decision) for d in days):
            problems.append("calendar_unavailable")
        first, counts = [], {}
        for kind in ("filings", "sentiment", "disputed"):
            events = self.events.get((group["ticker"], group["issuer"], kind), ())
            # The group's own claims all precede this opening by construction.
            left = bisect_left(events, opening)
            right = bisect_left(events, end) if end is not None else len(events)
            if kind == "disputed":
                possible_start = (source_kind, group["ticker"], group["issuer"], start)
                if right > left or group["conflicted_reports"] or possible_start in self.disputed_starts:
                    problems.append("disclosure_conflict")
            else:
                counts[kind] = right - left
                if right > left:
                    first.append(events[left])
        status = "observed" if first else "uncertain" if problems else "none_observed"
        return {"status": status, "complete": not problems, "reasons": problems,
                "first_at": min(first).isoformat() if first else None, **counts}


def _schedule(market, records, clock, opens):
    source = market.evidence._source
    days = market.sessions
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


def _opening_summary(rows, key):
    gaps, moves, issuers, starts = [], [], set(), set()
    gained = lost = 0
    for row in rows:
        previous = row["horizons"][key]["excess_pp"]
        pair = row["opening_pairs"][key]
        _require((previous is None) == (pair is None), "Unpaired disclosure response")
        if pair is None:
            continue
        move = pair["open_excess_pp"]
        gaps.append(pair["gap_excess_pp"])
        moves.append(move)
        issuers.add(row["issuer"])
        starts.add(row["start"])
        lost += previous > 0 >= move
        gained += move > 0 >= previous
    return {
        "issuers": len(issuers), "start_dates": len(starts),
        "median_gap_excess_pp": _median(gaps), "median_open_excess_pp": _median(moves),
        "beat_on_gap": sum(v > 0 for v in gaps), "beat_from_open": sum(v > 0 for v in moves),
        "gained_lead": gained, "lost_lead": lost,
    }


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
            "opening_comparison": _opening_summary(rows, str(width)),
        }
    comparisons = [r["larger_than_usual"] for r in rows if r["larger_than_usual"] is not None]
    multiples = [r["relative_volume"] for r in rows if r["relative_volume"] is not None]
    return {"groups": len(rows), "reports": sum(r["reports"] for r in rows), "horizons": horizons,
            "first_session": {"with_baseline": len(comparisons), "larger_than_usual": sum(comparisons),
                              "with_volume": len(multiples), "median_relative_volume": _median(multiples)}}


def _follow_ups(rows, width):
    kept = [r for r in rows if width in r["retained_at"]]
    groups = defaultdict(list)
    for row in kept:
        groups[row["horizons"][str(width)]["follow_up"]["status"]].append(row)
    single = [r for r in groups["none_observed"] if r["reports"] == 1]
    result = {"all": concentration(kept, width), "single_report": concentration(single, width)}
    for key in ("observed", "none_observed", "uncertain"):
        summary = _summary(groups[key])
        result[key] = {"groups": summary["groups"], "reports": summary["reports"],
                       **summary["horizons"][str(width)]}
    return result


def _sample(market, records, clock, limit, cache, timeline, kind):
    schedule, outside = _schedule(market, records, clock, timeline.opens)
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
        for width in _WINDOWS:
            row["horizons"][str(width)]["follow_up"] = timeline.check(start, width, row, kind)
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
        "follow_ups": {str(width): _follow_ups(rows, width) for width in _WINDOWS},
        "detail_digest": _digest(rows), "details": rows[-limit:] if limit else [],
        "details_omitted": max(0, len(rows) - limit),
    }


def review_reactions(market: EvidenceMarket, *, detail_limit: int = 20) -> dict:
    """Use only visible and internally consistent revisions of local dated reports."""
    _require(isinstance(market, EvidenceMarket), "Use --evidence to review disclosure reactions")
    _require(type(detail_limit) is int and 0 <= detail_limit <= 100, "Choose 0 to 100 reaction details")
    market = market.reproject()
    _require(market.evidence.cutoff <= datetime.now(UTC), "Cannot review reactions at a future cutoff")
    records, ambiguous, counts = _claims(market.evidence)
    context = market.context()
    pin = implementation_pin()
    cache = {}
    samples = {}
    for clock in ("publication", "available"):
        timeline = _Timeline(market, clock, records, ambiguous)
        samples[clock] = {
            kind: _sample(market, [r[1:] for r in records if r[0] == kind], clock, detail_limit, cache, timeline, kind)
            for kind in ("filings", "sentiment")
        }
    report = {
        "kind": "disclosure_reactions", "implementation": pin, "context": context,
        "claims": counts, **samples, "verified_accuracy": False, "trading_authority": False,
        "automatic_promotion": False,
        "limitations": [
            "Retrospective price associations only. A filing and a headline may describe the same event.",
            "Publication can precede actual availability. Mixed days include time before a report.",
            "Windows longer than their spacing can overlap. Repeated issuers and common shocks remain.",
            ("Follow-ups use later visible reports from the same listing and issuer. Absence in this file "
             "cannot establish complete coverage or clear a proposed entry."),
            "Omitting one issuer at a time measures sensitivity to concentration. Sampling uncertainty remains.",
            "Raw price movements exclude execution, costs and income. Missing paths stay in the counts.",
            "Daily opening prices do not imply simultaneous fills. Excess returns across intervals need not add.",
        ],
    }
    return dict(report, review_id=review_id(report))


def review_id(report):
    """Bind the summaries and full detail digests independently of the display limit."""
    samples = [[clock, kind, {k: v for k, v in report[clock][kind].items()
                              if k not in ("details", "details_omitted")}]
               for clock in ("publication", "available") for kind in ("filings", "sentiment")]
    return _digest([report["implementation"], report["context"], report["claims"], samples])
