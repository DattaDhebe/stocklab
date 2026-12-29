"""Read-only comparisons for a named set of local economic snapshots."""

from __future__ import annotations

from datetime import date
from hashlib import sha256
from pathlib import Path

from .arithmetic import research_arithmetic
from .coverage import decision_coverage, decision_gap
from .economics import (
    HORIZON,
    POLICY,
    _check_fill,
    _common_horizon,
    _control_sets,
    _decimal,
    _fill,
    _IndependentSlots,
    _public_plan,
    _Scenario,
    _size,
    _Stats,
    _terms,
    evaluate_choices,
)
from .evidence import EvidenceMarket, _record_clock
from .provenance import implementation_pin
from .replay import _matched, _pct, _wilson
from .research import Market
from .snapshot import _capture_timing, _snapshot_view, _verified_snapshot
from .validation import paired_uncertainty


def _summarize(stats: _Stats, pending: int) -> dict:
    # These decisions may overlap. Never build a compounded path from them.
    n = stats.states["completed"]
    total = stats.states.total() + pending
    return {
        "signals": total, "pending": pending, "completed": n, "wins": stats.wins,
        "skipped": stats.states["skipped"], "unfilled": stats.states["unfilled"],
        **stats.unresolved_report(), "outcomes": dict(stats.reasons),
        "opening_proxy": stats.opening_report(),
        "completion_pct": _pct(n / total) if total else None,
        "hit_rate_pct": _pct(stats.wins / n) if n else None,
        "wilson_95_pct": _wilson(stats.wins, n),
        "mean_trade_net_pct": _pct((stats.positive - stats.negative) / n) if n else None,
        "profit_factor": round(stats.positive / stats.negative, 6) if stats.negative else None,
    }


def _paired(picks, baseline):
    return {**_matched(picks, baseline), "paired": paired_uncertainty(picks, baseline)}


class _Comparison:
    def __init__(self, market, settings, multiple):
        self.terms = _terms(market, settings["cost_bps"], settings["capital"], multiple)
        self.budget = _decimal(settings["capital"]) / 10
        self.limit = settings["limit"]
        self.picks = _Stats()
        self.pool = _Stats()
        self.benchmark = []

    def score(self, market, day, period, watch, original):
        plans = [_public_plan(_size(market, row, day, self.terms, self.budget)) for row in watch]
        fills = [_fill(market, plan, day, period, self.terms) for plan in plans]
        # Check the whole pool before either denominator changes. The saved
        # normal-cost shortlist cannot attest to controls or stressed fills.
        for plan, fill in zip(plans, fills, strict=True):
            _check_fill(fill, day, period=period, ticker=plan["ticker"], terms=self.terms, allow_notice=False)
        chosen = fills[:self.limit]
        if self.terms.multiple == 1 and [f.report() for f in chosen] != original:
            raise ValueError("Selections and saved outcomes disagree")
        self.picks.add(chosen, self.limit)
        self.pool.add(fills, max(1, len(fills)))
        if market.benchmark:
            self.benchmark.append(self.terms.benchmark_return(market, period))
        return chosen

    def report(self, pending_picks, pending_pool, benchmark):
        return {
            **self.terms.report(),
            "picks": _summarize(self.picks, pending_picks),
            "eligible_pool": _summarize(self.pool, pending_pool),
            "vs_eligible_pool": _paired(self.picks.windows, self.pool.windows),
            "vs_benchmark": _paired(self.picks.windows, self.benchmark) if benchmark else None,
        }


class _CaptureGroup:
    """Keep the original fills, including unresolved results, grouped by capture time."""

    def __init__(self):
        self.dates = self.abstentions = self.selected = 0
        self.pending_dates = self.pending_picks = 0
        self.picks = {"normal": _Stats(), "doubled": _Stats()}

    def include(self, count, pending):
        self.dates += 1
        self.selected += count
        self.abstentions += count == 0
        if pending:
            self.pending_dates += 1
            self.pending_picks += count

    def report(self):
        result = {name: _summarize(stats, self.pending_picks) for name, stats in self.picks.items()}
        if any(case["signals"] != self.selected for case in result.values()):
            raise ValueError("Capture timing counts differ from the recorded selections")
        return {"dates": self.dates, "pending_dates": self.pending_dates,
                "selected": self.selected, "abstentions": self.abstentions, **result}


def _schedule_step(market, index, period, watch, record, books, due=None):
    day = market.sessions[index]
    controls = _control_sets(watch, day)
    by_name = {r["ticker"]: r for r in watch}
    if (controls["eligible_pool"] != watch or len(by_name) != record["watch_count"]
            or [r["ticker"] for r in controls["top_3"]] != record["selected"]):
        raise ValueError("Recorded picks or eligible pool differ from scheduled replay")
    for name in ("top", "random", "trend"):
        three = controls[name + "_3"]
        if (len(three) != min(3, len(watch)) or controls[name + "_1"] != three[:1]
                or len({r["ticker"] for r in three}) != len(three)
                or any(by_name.get(r["ticker"]) != r for r in three)):
            raise ValueError("Invalid control selection for scheduled replay")
    history = market.signal_series(index)
    vintage = market.at(index + HORIZON)
    if due is not None:
        if vintage.as_of != period[-1] or vintage.cutoff != vintage.standard_decision:
            raise ValueError("Use the scheduled fifth decision for study outcomes")
        terminal = vintage.market(market.min_turnover, selector=market.selector)
    for name, scenario in books.items():
        plans = scenario.step(market, index, period, controls, history, vintage)
        if due is not None:
            # Reuse the same plans and list membership. Only the information
            # available to grade the fills and the index changes.
            due[name].settle(terminal, day, period, controls, plans)
    return vintage


def review_archive(market: Market, snapshots: list[Path], *, scheduled: bool = False) -> dict:
    """Revalidate every explicit input against one market. Report only after all pass."""
    return _review_archive(market, snapshots, scheduled=scheduled, due_dates=False)


@research_arithmetic()
def _review_archive(market, snapshots, *, scheduled, due_dates):
    if not 1 <= len(snapshots) <= 10_000:
        raise ValueError("Choose 1 to 10000 snapshots")
    if type(scheduled) is not bool or type(due_dates) is not bool or due_dates and not scheduled:
        raise ValueError("Expected a boolean scheduled flag")
    if scheduled and not isinstance(market, EvidenceMarket):
        raise ValueError("Scheduled review requires a dated evidence manifest")
    # Keep historical views and digest caches local to this audit.
    market = _snapshot_view(market)
    records = {}
    settings = None
    for path in snapshots:
        if not Path(path).is_file():
            raise ValueError("Expected a named snapshot file")
        # Verify the entire batch before computing any outcomes. Retain the original
        # choices, not a file path that could point to a different record later.
        record = _verified_snapshot(market, path)
        if record["format"] != 2 or record["choices"]["policy"] != POLICY:
            raise ValueError("Use economic snapshots from one execution policy")
        if settings is None:
            settings = record["settings"]
        if settings != record["settings"]:
            raise ValueError("Snapshot settings differ")
        day = date.fromisoformat(record["cutoff"])
        if day in records:
            raise ValueError("Duplicate decision date")
        records[day] = {k: record[k] for k in (
            "selected", "watch_count", "excluded_count", "captured_utc", "record_sha256",
            "choices",
        )}
        records[day]["timing"] = _capture_timing(market, record)

    normal, doubled = (_Comparison(market, settings, m) for m in (1, 2))
    due = None
    if scheduled:
        if settings["limit"] != 3:
            raise ValueError("Scheduled review requires limit 3")
        books = {"normal": _Scenario(normal.terms, settings["capital"]),
                 "doubled": _Scenario(doubled.terms, settings["capital"])}
        if due_dates:
            due = {name: _IndependentSlots(case.terms) for name, case in books.items()}
            due_digest = sha256()
    digest = sha256()
    previous_clock = previous_index = None
    eligible = selected = excluded = abstentions = overlaps = 0
    pending_dates = pending_picks = pending_pool = 0
    gaps = []
    groups = {name: _CaptureGroup() for name in ("before_open", "at_or_after_open", "unknown")}
    timing = {}
    for day, record in sorted(records.items()):
        index = market.sessions.index(day)
        clock = _record_clock(record["captured_utc"])
        if previous_clock and clock < previous_clock:
            raise ValueError("Capture clock reversed across decision dates")
        if hasattr(market, "evidence") and clock < market.at(index).cutoff:
            raise ValueError("Capture clock precedes the calendar decision")
        if scheduled and previous_index is not None and index != previous_index + HORIZON:
            raise ValueError("Scheduled review requires an unbroken five-session cadence")
        if previous_index is not None and index - previous_index < HORIZON:
            overlaps += 1
        previous_clock, previous_index = clock, index
        digest.update(bytes.fromhex(record["record_sha256"]))
        count = len(record["selected"])
        selected += count
        eligible += record["watch_count"]
        excluded += record["excluded_count"]
        abstentions += count == 0
        candidates = market.candidates(index)
        if gap := decision_gap(market, index, candidates, count):
            gaps.append(gap)
        graded = evaluate_choices(market, record["choices"])
        timing[day.isoformat()] = record["timing"]
        group = groups[record["timing"]["status"]]
        group.include(count, graded["status"] == "pending")
        if graded["status"] == "pending":
            if scheduled:
                raise ValueError("Scheduled review requires every horizon to be mature")
            pending_dates += 1
            pending_picks += count
            pending_pool += record["watch_count"]
            continue
        period = market.sessions[index + 1:index + HORIZON + 1]
        watch = [r for r in candidates if r["status"] == "WATCH"]
        for name, scenario in (("normal", normal), ("doubled", doubled)):
            chosen = scenario.score(market, day, period, watch, graded["outcomes"])
            group.picks[name].add(chosen, settings["limit"])
        if scheduled:
            terminal = _schedule_step(market, index, period, watch, record, books, due)
            if due is not None:
                # Each fixed-width pair binds the witnessed decision and all
                # inputs visible by its own fifth scheduled decision.
                due_digest.update(bytes.fromhex(record["record_sha256"]))
                due_digest.update(bytes.fromhex(terminal.input_id))

    report = {
        "context": market.context(), "archive_id": digest.hexdigest(), "implementation": implementation_pin(),
        "kind": "local_snapshot_replay", "policy": POLICY, "settings": settings,
        "verified_forward": False, "verified_accuracy": False, "hypothesis_pct": 80,
        "first_signal": min(records).isoformat(), "last_signal": max(records).isoformat(),
        "records": len(records), "mature_dates": len(records) - pending_dates,
        "pending_dates": pending_dates, "overlapping_dates": overlaps,
        "selected": selected, "unselected": eligible - selected,
        "eligible": eligible, "excluded": excluded, "abstentions": abstentions,
        "decision_coverage": decision_coverage(len(records), gaps),
        "capture_timing": {
            "by_date": timing,
            "at_or_after_horizon_dates": sum(t["at_or_after_horizon"] is True for t in timing.values()),
            "unknown_horizon_dates": sum(t["at_or_after_horizon"] is None for t in timing.values()),
            **{name: group.report() for name, group in groups.items()},
        },
        "normal": normal.report(pending_picks, pending_pool, market.benchmark),
        "doubled": doubled.report(pending_picks, pending_pool, market.benchmark),
        "warnings": [
            "Local records cannot prove capture time, archive completeness or forward performance.",
            "The full replay retains every screen regardless of timing. Check capture_timing before interpreting wins.",
            "Mature dates only for comparisons. Missing outcomes may bias matched averages.",
            "Windows can overlap. No capital path is inferred. Wilson intervals may be too narrow.",
        ],
    }
    if scheduled:
        comparison = {
            "policy": POLICY, "horizon_sessions": HORIZON, "windows": len(records),
            "first_signal": report["first_signal"], "last_window_end": period[-1].isoformat(),
            "eligible": eligible, "excluded": excluded,
            "common_horizon": _common_horizon(books["normal"].portfolio, books["doubled"].portfolio),
        }
        for name, reference in (("normal", normal), ("doubled", doubled)):
            scenario = books[name]
            scenario.terms.check(market, settings["cost_bps"], settings["capital"])
            if (scenario.books["top_3"] != reference.picks
                    or scenario.books["eligible_pool"] != reference.pool
                    or scenario.index != reference.benchmark):
                raise ValueError("Scheduled comparison differs from archived outcomes")
            comparison[name] = scenario.report(market.benchmark)
        report["schedule_comparison"] = comparison
        if due is not None:
            report["due_date_comparison"] = {
                **{k: comparison[k] for k in ("policy", "horizon_sessions", "windows", "first_signal",
                                               "last_window_end", "eligible", "excluded")},
                "cutoff": "scheduled_fifth_decision", "archive_id": report["archive_id"],
                "evidence_id": due_digest.hexdigest(),
                **{name: case.report(market.benchmark) for name, case in due.items()},
                "scope": "Independent fills and the benchmark use each window's fifth decision. "
                         "The archive grades those labels at the final study cutoff. "
                         "Shared cash already uses the scheduled decisions.",
            }
        report["record_digests"] = {d.isoformat(): records[d]["record_sha256"] for d in sorted(records)}
        report["record_clocks"] = {d.isoformat(): records[d]["captured_utc"] for d in sorted(records)}
        report["warnings"][-1] = (
            "Only shared_cash models funding. Drawdown uses window ends. "
            "Correlated outcomes may make Wilson intervals too narrow."
        )
    if gaps:
        report["warnings"].append(
            "Incomplete decision inputs can change picks and abstentions. Comparisons retain the "
            "recorded screens, including idle cash. Completed fills cannot establish full-pool accuracy."
        )
    return report
