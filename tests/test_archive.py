"""Audit explicit local snapshots of fictional markets."""

import json
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.archive import review_archive
from stock_pick_lab.data import Bar
from stock_pick_lab.economics import _control_sets, compare_strategies
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.research import Market
from stock_pick_lab.snapshot import capture
from tests.test_evidence import fixture


class ArchiveTests(unittest.TestCase):
    def test_opening_proxy_only_counts_mature_signals_in_archive(self):
        self.bars = [replace(b, volume=1) if b.date == self.days[200] and b.symbol == "A" else b
                     for b in self.bars]
        paths = [self.save(199), self.save(209)]
        audit = review_archive(self.market(), paths)
        for name in ("normal", "doubled"):
            picks = audit[name]["picks"]
            self.assertEqual(picks["pending"], 1)
            proxy = picks["opening_proxy"]
            self.assertEqual((proxy["passed"], proxy["not_assessed"], proxy["blocked"]), (1, 0, 1))
            self.assertEqual(proxy["blockers"]["capacity"], 1)
            self.assertEqual(audit[name]["eligible_pool"]["opening_proxy"]["blocked_pct_of_passed"], 50)

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.days = [date(2023, 1, 1) + timedelta(days=i) for i in range(210)]
        self.bars = []
        for i, day in enumerate(self.days):
            close = 100 + i * .2 + (i % 2) * .1
            for venue, symbol in [("XNAS", "A"), ("XNAS", "B"), ("INDEX", "M")]:
                self.bars.append(Bar(day, venue, symbol, close, close + 1, close - 1,
                                     close, 100000))

    def market(self, i=-1):
        return Market(self.bars, self.days[i], "INDEX:M")

    def save(self, i, **kwargs):
        path = self.root / f"record-{i}.snapshot.json"
        capture(self.market(i), path, limit=1, economic=True, **kwargs)
        return path

    def test_order_overlap_pending_and_read_only(self):
        paths = [self.save(i) for i in (198, 199, 200, 209)]
        original = [p.read_bytes() for p in paths]
        market = self.market()
        before = vars(market).copy()
        report = review_archive(market, paths)
        self.assertEqual(report, review_archive(market, paths[::-1]))
        self.assertEqual([p.read_bytes() for p in paths], original)
        self.assertEqual(vars(market), before)
        self.assertEqual(report["records"], 4)
        self.assertEqual(report["abstentions"], 1)
        self.assertEqual(report["mature_dates"], 3)
        self.assertEqual(report["pending_dates"], 1)
        self.assertGreater(report["overlapping_dates"], 0)
        self.assertEqual(report["selected"], 3)
        self.assertEqual(report["unselected"], 3)
        picks = report["normal"]["picks"]
        self.assertEqual((picks["completed"], picks["wins"], picks["pending"]), (2, 2, 1))
        self.assertEqual(report["normal"]["eligible_pool"]["completed"], 4)
        self.assertEqual(report["normal"]["vs_eligible_pool"]["matched_windows"], 3)
        self.assertIsNotNone(picks["wilson_95_pct"])
        self.assertFalse(report["verified_forward"])
        self.assertFalse(report["verified_accuracy"])
        text = json.dumps(report, allow_nan=False)
        for key in ("shared_cash", "total_return_pct", "max_drawdown_pct", "record-199"):
            self.assertNotIn(key, text)

    def test_same_dates_match_independent_replay_and_charge_both_sides(self):
        paths = [self.save(i) for i in (199, 204)]
        market = self.market()
        audit = review_archive(market, paths)
        replay = compare_strategies(market)
        for scenario in ("normal", "doubled"):
            with self.subTest(scenario=scenario):
                result = audit[scenario]
                self.assertEqual(result["picks"]["mean_trade_net_pct"],
                                 replay[scenario]["top_1"]["mean_trade_net_pct"])
                self.assertEqual(result["vs_benchmark"]["mean_excess_pp"],
                                 replay[scenario]["comparisons"]["top_1"]["benchmark"]["mean_excess_pp"])
                self.assertEqual(result["vs_eligible_pool"]["mean_excess_pp"], 0)

    def test_archive_and_independent_replay_share_one_tax_assumption(self):
        paths = []
        for i in (199, 204, 209):
            market = self.market(i)
            market.buy_tax_bps, market.sell_tax_bps = 7.5, 30
            if i < 209:
                paths.append(self.root / f"costs-{i}.snapshot.json")
                capture(market, paths[-1], limit=1, economic=True)
        audit = review_archive(market, paths)
        comparison = compare_strategies(market)
        for scenario, factor in (("normal", 1), ("doubled", 2)):
            self.assertEqual(audit[scenario]["buy_tax_bps"], factor * 7.5)
            self.assertEqual(audit[scenario]["sell_tax_bps"], factor * 30)
            self.assertEqual(audit[scenario]["picks"]["mean_trade_net_pct"],
                             comparison[scenario]["top_1"]["mean_trade_net_pct"])
            self.assertEqual(audit[scenario]["vs_benchmark"]["baseline_mean_pct"],
                             comparison[scenario]["comparisons"]["top_1"]["benchmark"]["baseline_mean_pct"])
        market.sell_tax_bps = 31
        with self.assertRaisesRegex(ValueError, "changed"):
            review_archive(market, paths)

    def test_missing_benchmark_unfilled_and_unresolved_are_distinct(self):
        self.bars = [replace(b, open=b.close + .9) if b.date == self.days[200] and b.symbol == "A" else b
                     for b in self.bars if not ((b.date == self.days[206] and b.symbol == "A") or
                                                (b.date == self.days[207] and b.symbol == "M"))]
        paths = [self.save(199), self.save(204)]
        normal = review_archive(self.market(), paths)["normal"]
        self.assertEqual(normal["picks"]["unfilled"], 1)
        self.assertEqual(normal["picks"]["unresolved"], 1)
        self.assertIsNone(normal["picks"]["hit_rate_pct"])
        self.assertEqual(normal["vs_benchmark"]["matched_windows"], 1)
        self.assertEqual(normal["vs_eligible_pool"]["paired"]["reason"], "missing_pair")

    def test_reject_duplicate_dates_inconsistent_policy_or_clock_and_corruption(self):
        with patch("stock_pick_lab.snapshot.datetime") as clock:
            clock.now.side_effect = [datetime(2024, 1, d, tzinfo=UTC) for d in (1, 2, 3)]
            second = self.save(200)
            first = self.save(199)
            mismatch = self.save(202, cost_bps=10)
        legacy = self.root / "target.snapshot.json"
        capture(self.market(204), legacy)
        for paths in ([], [first, first], [first, second], [first, mismatch], [legacy]):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                review_archive(self.market(), paths)
        snapshot = json.loads(first.read_text(encoding="utf-8"))
        snapshot["candidates"][0]["close"] += 1
        first.write_text(json.dumps(snapshot), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed"):
            review_archive(self.market(), [first])

    def test_all_pending_no_compared_dates_and_no_implicit_benchmark(self):
        current = Market(self.bars, self.days[-1])
        path = self.root / "pending.snapshot.json"
        capture(current, path, economic=True)
        audit = review_archive(current, [path])
        normal = audit["normal"]
        self.assertEqual(audit["mature_dates"], 0)
        self.assertEqual(normal["picks"]["pending"], 2)
        self.assertIsNone(normal["picks"]["hit_rate_pct"])
        self.assertEqual(normal["vs_eligible_pool"]["matched_windows"], 0)
        self.assertIsNone(normal["vs_benchmark"])

    def test_manifest_across_time_zones_and_lots(self):
        for profile in (("XLON", "Europe/London", "GBP", .01, 1),
                        ("XTKS", "Asia/Tokyo", "JPY", 1, 100),
                        ("NSE", "Asia/Kolkata", "INR", 1, 1)):
            data = fixture(*profile, count=210)
            data.update(buy_tax_bps=1.5, sell_tax_bps=4)
            path = self.root / "local.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            records = []
            for i in (199, 209):
                day = date.fromisoformat(data["sessions"][i]["date"])
                market = load_evidence(path, day).market()
                records.append(self.root / f"{profile[0]}-{i}.snapshot.json")
                capture(market, records[-1], economic=True, capital=200000)
            result = review_archive(market, records)
            self.assertEqual(result["context"]["currency"], profile[2])
            self.assertEqual(result["normal"]["fee_bps_round_trip"], 17)
            self.assertEqual(result["normal"]["buy_tax_bps"], 1.5)
            self.assertEqual(result["doubled"]["sell_tax_bps"], 8)
            self.assertEqual(result["normal"]["picks"]["completed"], 1)
            self.assertEqual(result["normal"]["picks"]["pending"], 1)

    def scheduled_records(self, indices, count=210, limit=3, delayed=None):
        data = fixture(count=count)
        data.update(buy_tax_bps=1.5, sell_tax_bps=4)
        original = data["listings"][0]
        source = [b for b in data["bars"] if b["ticker"] == original["ticker"]]
        for suffix in ("B", "C", "D"):
            name = f"XNAS:TEST-{suffix}"
            data["listings"].append(dict(original, ticker=name, issuer=suffix, sector=suffix))
            data["bars"].extend(dict(b, ticker=name, issuer=suffix) for b in source)
        if delayed is not None:
            data["bars"][delayed]["received_at"] = data["sessions"][200]["close"]
        path = self.root / "schedule.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        days = [date.fromisoformat(day["date"]) for day in data["sessions"]]
        paths = []
        for i in indices:
            market = load_evidence(path, days[i]).market()
            paths.append(self.root / f"record-{i}-{limit}.snapshot.json")
            capture(market, paths[-1], limit=limit, economic=True, capital=200000)
        return load_evidence(path, days[-1]).market(), paths

    def test_decision_gap_keeps_original_missing_row_separate_from_resolved_fills(self):
        for offset, reason in ((0, "missing_session"), (1, "benchmark_gap")):
            with self.subTest(reason=reason):
                market, paths = self.scheduled_records([199, 204], limit=3 + offset,
                                                       delayed=2 * 199 + offset)
                report = review_archive(market, paths)
                self.assertEqual(market.health()["evidence"]["first_missing"], {})
                self.assertEqual(report["normal"]["picks"]["unresolved"], 0)
                coverage = report["decision_coverage"]
                self.assertEqual(coverage["dates_with_gaps"], 1)
                self.assertEqual(coverage["dates_without_detected_gaps"], 1)
                self.assertEqual(coverage["abstentions_with_gaps"], offset)
                self.assertEqual(coverage["dates_with_picks_and_gaps"], 1 - offset)
                self.assertEqual(coverage["gaps"][0]["date"], market.sessions[199].isoformat())
                self.assertEqual(coverage["gaps"][0]["affected_listings"], 1 if offset == 0 else 4)
                self.assertIn(reason, coverage["gaps"][0]["reasons"])
                self.assertEqual(coverage["dates_by_reason"][reason], 1)
                self.assertTrue(any("decision" in warning for warning in report["warnings"]))

    def test_pending_and_filtered_dates_are_not_automatically_gaps(self):
        self.bars = [replace(b, volume=0) if b.date == self.days[-1] else b for b in self.bars]
        report = review_archive(self.market(), [self.save(209)])
        self.assertEqual(report["abstentions"], 1)
        self.assertEqual(report["pending_dates"], 1)
        self.assertEqual(report["decision_coverage"]["dates_with_gaps"], 0)
        self.bars = [b for b in self.bars if not (b.date == self.days[-1] and b.symbol == "A")]
        path = self.root / "partial.snapshot.json"
        capture(self.market(), path, limit=1, economic=True)
        partial = review_archive(self.market(), [path])
        self.assertEqual(partial["pending_dates"], 1)
        self.assertEqual(partial["decision_coverage"]["abstentions_with_gaps"], 1)

    def test_scheduled_replays_the_exact_records_and_preserves_default_report(self):
        market, paths = self.scheduled_records([199, 204])
        data = [json.loads(path.read_text()) for path in paths]
        default = review_archive(market, paths)
        actual = review_archive(market, paths[::-1], scheduled=True)
        self.assertEqual(default, review_archive(market, paths, scheduled=False))
        for name, key in (("record_digests", "record_sha256"), ("record_clocks", "captured_utc")):
            self.assertNotIn(name, default)
            self.assertEqual(actual[name], {r["cutoff"]: r[key] for r in data})
        self.assertNotIn("schedule_comparison", default)
        expected = compare_strategies(market, capital=200000)
        comparison = actual["schedule_comparison"]
        self.assertEqual(actual["decision_coverage"]["dates_with_gaps"], 0)
        for field in ("windows", "first_signal", "last_window_end", "eligible", "excluded", "common_horizon",
                      "horizon_sessions", "policy", "normal", "doubled"):
            self.assertEqual(comparison[field], expected[field])
        self.assertEqual(comparison["normal"]["top_3"]["selected"], 6)
        self.assertEqual(comparison["normal"]["eligible_pool"]["selected"], 8)
        self.assertEqual(actual["doubled"]["picks"]["wins"], comparison["doubled"]["top_3"]["wins"])
        self.assertIsNotNone(comparison["normal"]["shared_cash"]["max_drawdown_pct"])
        self.assertEqual([json.loads(path.read_text()) for path in paths], data)

    def test_reject_a_mixed_archive_before_grading_any_earlier_signal(self):
        market, paths = self.scheduled_records([199, 204])
        record = json.loads(paths[-1].read_bytes())
        record["implementation"]["sha256"] = "aa" * 32
        paths[-1].write_text(json.dumps(record), encoding="utf-8")
        before = [p.read_bytes() for p in paths]
        for scheduled in (True, False):
            with (self.subTest(scheduled=scheduled),
                  patch("stock_pick_lab.economics._fill", side_effect=AssertionError("premature grading")),
                  self.assertRaisesRegex(ValueError, "original release")):
                review_archive(market, paths, scheduled=scheduled)
        self.assertEqual(before, [p.read_bytes() for p in paths])

    def test_common_horizon_uses_only_scheduled_windows_before_a_missing_sale(self):
        _, paths = self.scheduled_records([199, 204])
        path = self.root / "schedule.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        last = data["sessions"][-1]["date"]
        data["bars"] = [b for b in data["bars"] if b["date"] != last or b["ticker"] == "INDEX:LOCAL"]
        path.write_text(json.dumps(data), encoding="utf-8")
        market = load_evidence(path, date.fromisoformat(last)).market()
        ordinary = review_archive(market, paths)
        self.assertNotIn("common_horizon", ordinary)
        scheduled = review_archive(market, paths, scheduled=True)["schedule_comparison"]
        expected = compare_strategies(market, capital=200000)
        self.assertEqual(scheduled["common_horizon"], expected["common_horizon"])
        common = scheduled["common_horizon"]
        self.assertEqual(common["common_windows"], 1)
        self.assertEqual(common["last_common_end"], data["sessions"][204]["date"])
        self.assertIsNone(common["full_return_difference_pp"])

    def test_issued_again_after_last_window_preserves_archived_and_scheduled_losses(self):
        data = fixture(count=213)
        sessions = data["sessions"]
        data["listings"][0]["through"] = sessions[209]["date"]
        data["bars"][2 * 205]["low"] = 116
        path = self.root / "listing.json"
        path.write_text(json.dumps(data), encoding="utf-8")

        def market(i):
            return load_evidence(path, date.fromisoformat(sessions[i]["date"])).market()

        records = [self.root / f"archived-{i}.snapshot.json" for i in (199, 204)]
        for i, record in zip((199, 204), records, strict=True):
            capture(market(i), record, limit=3, economic=True)
        original = review_archive(market(209), records, scheduled=True)
        data["listings"].append({"ticker": data["listings"][0]["ticker"], "issuer": "SECOND",
                                 "eligible": True, "from": sessions[210]["date"],
                                 "known_at": sessions[210]["open"]})
        for bar in data["bars"][2 * 210:]:
            bar["issuer"] = "SECOND-INDEX" if bar["ticker"] == data["benchmark"] else "SECOND"
        path.write_text(json.dumps(data), encoding="utf-8")
        later = market(-1)
        ordinary = review_archive(later, records)
        scheduled = review_archive(later, records, scheduled=True)
        for cost in ("normal", "doubled"):
            self.assertEqual(ordinary[cost], original[cost])
            self.assertEqual(scheduled[cost], original[cost])
            self.assertEqual(ordinary[cost]["picks"]["outcomes"], {"time": 1, "stop": 1})
            self.assertEqual(ordinary[cost]["vs_benchmark"]["matched_windows"], 2)
            self.assertEqual(scheduled["schedule_comparison"][cost], original["schedule_comparison"][cost])

    def test_scheduled_rejects_csv_wrong_limit_overlap_gap_or_pending(self):
        with self.assertRaisesRegex(ValueError, "evidence"):
            review_archive(self.market(), [self.save(199)], scheduled=True)
        market, paths = self.scheduled_records([199, 203, 204, 209, 214], count=215)
        for bad, reason in ((paths[:2], "cadence"), (paths[::3], "cadence"),
                            (paths[-2:], "mature")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, reason):
                review_archive(market, bad, scheduled=True)
        subset = review_archive(market, paths[2:4], scheduled=True)["schedule_comparison"]
        self.assertEqual(subset["windows"], 2)
        self.assertEqual(subset["first_signal"], market.sessions[204].isoformat())
        self.assertEqual(subset["last_window_end"], market.sessions[214].isoformat())
        market, paths = self.scheduled_records([199], limit=1)
        with self.assertRaisesRegex(ValueError, "limit"):
            review_archive(market, paths, scheduled=True)

    def test_scheduled_keeps_an_abstention_and_detects_changed_controls(self):
        market, paths = self.scheduled_records([198, 203])
        audit = review_archive(market, paths, scheduled=True)
        self.assertEqual(audit["abstentions"], 1)
        self.assertEqual(audit["schedule_comparison"]["normal"]["top_3"]["abstentions"], 1)

        def altered(watch, day):
            controls = _control_sets(watch, day)
            if watch:
                controls["trend_3"] = [watch[0]] * 3
            return controls

        with (patch("stock_pick_lab.archive._control_sets", side_effect=altered),
              self.assertRaisesRegex(ValueError, "control")):
            review_archive(market, paths, scheduled=True)
