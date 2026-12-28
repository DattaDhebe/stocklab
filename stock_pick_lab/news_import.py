"""Join reviewed local news snapshots to listed issuers without backdating the review."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfoNotFoundError

from .arithmetic import checked_float
from .article_feed import MAX_FEED_BYTES, normalize_url, parse_articles
from .collection import _LIMIT, _canonical, _latest, _publish, _read
from .evidence import _clock, _Manifest, _number, _require, _unique
from .stable_input import read_snapshot

_PLAN_LIMIT = 1024 * 1024
_TOTAL_LIMIT = 16 * 1024 * 1024


def _fields(row, fields):
    _require(isinstance(row, dict) and row.keys() == set(fields.split()), "Unexpected or missing news plan field")


def _text(value):
    return " ".join(unicodedata.normalize("NFC", value).split())


def _contains(title, alias):
    def word(c):
        return c.isalnum() or c == "_" or unicodedata.category(c).startswith("M")

    title = title.casefold()
    start = title.find(alias)
    while start >= 0:
        end = start + len(alias)
        if (not start or not word(title[start - 1])) and (end == len(title) or not word(title[end])):
            return True
        start = title.find(alias, start + 1)
    return False


@dataclass
class _Story:
    event: str
    issuer: str
    published: datetime
    alias: str
    revision: int = -1
    score: float | None = None

    def observe(self, ticker, title, changed, supplied, reviewed):
        if _contains(title, self.alias):
            if not changed:
                _require(supplied is None or supplied == self.score, "Unchanged article has a different score")
                return None
            _require(supplied is not None, "Supply a reviewed score for each new matching title")
            claim = {"score": supplied}
        else:
            _require(supplied is None, "Score supplied without a matching issuer name")
            if self.score is None:
                return None
            claim = {"withdrawn": True}
        self.revision += 1
        self.score = supplied
        return {"id": self.event, "ticker": ticker, "issuer": self.issuer, "revision": self.revision,
                "published_at": self.published.isoformat(), "received_at": reviewed.isoformat(), **claim}


def _stories(rows, source):
    _require(isinstance(rows, list) and 1 <= len(rows) <= 1024, "Supply 1 to 1024 story mappings")
    stories = defaultdict(dict)
    for row in rows:
        _fields(row, "url ticker issuer alias published_at")
        url = normalize_url(row["url"])
        ticker, issuer = source._key(row)
        _require(ticker == row["ticker"] and ticker not in stories[url], "Expected unique canonical story tickers")
        alias = row["alias"]
        _require(isinstance(alias, str) and 0 < len(alias) <= 160 and any(c.isalnum() for c in alias)
                 and not any(unicodedata.category(c).startswith("C") for c in alias), "Invalid issuer alias")
        published = _clock(row["published_at"])
        if stories[url]:
            _require(next(iter(stories[url].values())).published == published,
                     "Conflicting publication time for the same article")
        event = "news-" + hashlib.sha256(url.encode()).hexdigest()
        stories[url][ticker] = _Story(event, issuer, published, _text(alias).casefold())
    return stories


def _scores(rows):
    _require(isinstance(rows, list), "Expected a list of reviewed scores")
    scores = {}
    for row in rows:
        _fields(row, "url ticker score")
        key = normalize_url(row["url"]), row["ticker"]
        _require(key not in scores, "Duplicate article score")
        scores[key] = _number(row["score"], -1, 1)
    return scores


def _titles(feed, stories):
    selected = {}
    for item in feed["articles"]:
        url = item["url"]
        if url in stories:
            title = _text(item["title"])
            _require(selected.setdefault(url, title) == title, "Conflicting titles in a single snapshot")
    return selected


def _capture(folder, row, remaining):
    name = row["file"]
    _require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}", name)
             and not name.endswith("."), "Expected a local feed basename")
    path = folder / name
    _require(not path.is_symlink() and path.resolve().parent == folder, "Expected a feed beside its plan")
    raw, receipt = read_snapshot(path, min(remaining, MAX_FEED_BYTES))
    _require(receipt.sha256 == row["sha256"], "Feed checksum mismatch")
    return parse_articles(raw), receipt, remaining - len(raw)


def _observations(plan, folder, source, receipts):
    _fields(plan, "version stories snapshots")
    _require(type(plan["version"]) is int and plan["version"] == 1, "Expected version 1 news plan")
    stories = _stories(plan["stories"], source)
    snapshots = plan["snapshots"]
    _require(isinstance(snapshots, list) and 1 <= len(snapshots) <= 64, "Supply 1 to 64 feed snapshots")
    listings = defaultdict(list)
    for ticker, issuer, known, start, end, *_ in source.listings:
        listings[ticker].append((issuer, known, start, end))

    rows = []
    remaining = _TOTAL_LIMIT
    previous = {}
    last_capture = last_review = None
    entries = skipped = 0
    for row in snapshots:
        _fields(row, "file sha256 received_at reviewed_at scores")
        received, reviewed = _clock(row["received_at"]), _clock(row["reviewed_at"])
        _require(received <= reviewed and (not last_capture or last_capture < received and last_review < reviewed),
                 "Use strictly increasing capture and review times. Review cannot precede capture.")
        last_capture, last_review = received, reviewed
        feed, receipt, remaining = _capture(folder, row, remaining)
        receipts.append(receipt)
        entries += feed["entries"]
        skipped += feed["skipped"]
        scores = _scores(row["scores"])
        day = reviewed.astimezone(source.zone).date()
        for url, title in _titles(feed, stories).items():
            for ticker, story in stories[url].items():
                _require(story.published <= received, "Feed capture predates article publication")
                owners = [owner for owner, known, start, end in listings[ticker]
                          if known <= reviewed and start <= day <= end]
                _require(owners == [story.issuer], "Expected one listed issuer known at review")
                claim = story.observe(ticker, title, previous.get(url) != title, scores.pop((url, ticker), None),
                                      reviewed)
                if claim:
                    rows.append(claim)
            previous[url] = title
        _require(not scores, "Unused score for an absent or unmapped article")
    _require(rows, "No matched and reviewed articles")
    mapped_ids = {s.event for issuers in stories.values() for s in issuers.values()}
    return rows, mapped_ids, {"snapshots": len(snapshots), "entries": entries, "skipped": skipped,
                              "matched_articles": len(previous), "claims": len(rows),
                              "withdrawals": sum("withdrawn" in r for r in rows)}


def _append(data, rows, mapped_ids, cutoff, fork_history):
    # Rebuild the complete chain. Never silently renumber a partial replay.
    existing = data.setdefault("sentiment", [])
    saved = {}
    for row in existing:
        if row["id"] in mapped_ids:
            key = row["id"], row["ticker"].upper(), row.get("revision", 0)
            _require(key not in saved, "Ambiguous previous news claim")
            saved[key] = row
    for event, ticker, revision in saved:
        _require(not revision or (event, ticker, revision - 1) in saved, "Incomplete previous news history")
    added = 0
    for row in rows:
        key = row["id"], row["ticker"], row["revision"]
        if key in saved:
            _require(_canonical(saved.pop(key)) == _canonical(row), "News plan changes a prior claim")
            continue
        _require(fork_history or _clock(row["received_at"]) > cutoff,
                 "News would change an earlier decision. Use a separate study with --fork-history.")
        existing.append(row)
        added += 1
    _require(not saved, "Replay the entire history for each previously imported article")
    return added


def import_news(base: Path, plan: Path, output: Path, *, fork_history=False) -> dict:
    """Write a new local evidence file. Scores and times come from the supplied review."""
    try:
        _require(type(fork_history) is bool, "Expected a history flag")
        data, original = _read(base)
        source = _Manifest(data)
        before = _latest(source)
        raw, instructions = read_snapshot(plan, _PLAN_LIMIT)
        specs = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique, parse_float=checked_float)
        receipts = [original, instructions]
        rows, mapped_ids, report = _observations(specs, Path(plan).resolve().parent, source, receipts)
        added = _append(data, rows, mapped_ids, before.cutoff, fork_history)
        after = _latest(_Manifest(data))
        changed = before.input_id != after.input_id
        _require(fork_history or not changed, "News would change an earlier decision")
        content = _canonical(data) + b"\n"
        _require(len(content) <= _LIMIT, "Combined evidence exceeds 64 MiB")
        _require(all(Path(output).resolve() != r.path.resolve() for r in receipts), "Choose a separate output file")
    except ZoneInfoNotFoundError:
        raise ValueError("Unknown timezone or missing IANA database. Install tzdata.") from None
    except (TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        raise ValueError("Invalid news plan or evidence fields") from None
    written = _publish(output, content, receipts)
    return {"format": 1, **report, "base_id": original.sha256, "plan_id": instructions.sha256,
            "output_id": hashlib.sha256(content).hexdigest(), "written": written, "added": added if written else 0,
            "previous_cutoff": before.cutoff.isoformat(), "history_changed": changed,
            "synthetic": source.profile["synthetic"], "feed_verified": False, "verified_accuracy": False}
