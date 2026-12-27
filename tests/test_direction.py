"""Synthetic sessions distinguish a fifth-close rise from a profitable exit."""

import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from stock_pick_lab.direction import review_direction


def example(venue="XTKS"):
    days = ["2025-01-06", "2025-01-07", "2025-01-08",
            "2025-01-09", "2025-01-10", "2025-01-14"]
    rows = [{
        "date": days[0], "ticker": f"{venue}:00{i}", "issuer": f"F{i}",
        "probability": p, "trend": i + 1, "momentum": 4 - i,
        "close": 10000, "stop": 9900, "open": 10000, "open_ok": True,
        "closes": [9800, 9990, 10000, 9999, last], "known": days[-1],
    } for i, (p, last) in enumerate(((0.9, 10006), (0.5, 10005), (0.4, 9900), (0.3, 10060)))]
    return {"format": 1, "exchange": venue, "model": "fiction-v1", "kind": "synthetic",
            "as_of": days[-1], "sessions": days, "test_year": 2025, "rows": rows}


class DirectionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "direction.json"

    def review(self, manifest, *, recent=False):
        self.path.write_text(json.dumps(manifest))
        result = review_direction(self.path, recent_errors=True) if recent else review_direction(self.path)
        json.dumps(result, allow_nan=False)
        return result

    def delayed(self, n=65):
        trial = example()
        days = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(n * 6)]
        trial.update(test_year=2024, sessions=days, as_of=days[-1])
        trial["rows"] = [{**trial["rows"][0], "date": days[i], "known": days[i + 5],
                          "probability": 0.8, "closes": [10000] * 5} for i in range(0, len(days), 6)]
        return trial

    def test_recent_errors_use_original_predictions_across_years_and_never_rerank(self):
        trial = self.delayed()
        original = self.review(trial)
        updated = self.review(trial, recent=True)
        correction = updated.pop("recent_errors")
        self.assertEqual(original, updated)
        main = correction["primary"]["base"]
        self.assertEqual(main["known"], 65)
        self.assertEqual(main["adjusted_known"], 2)
        self.assertEqual(main["model"], original["overall"]["base"]["model"])
        self.assertAlmostEqual(main["adjusted_model"]["brier"], (63 * .64 + 2 * .16) / 65)
        self.assertAlmostEqual(main["adjusted_model"]["accuracy"], 2 / 65)
        self.assertIsNone(main["adjusted_prior"]["brier"])
        self.assertEqual(correction["years"]["2025"]["base"]["adjusted_known"], 2)
        self.assertEqual(correction["status"], "insufficient_evidence")

    def test_receipt_on_signal_date_waits_and_missing_labels_never_enter_feedback(self):
        trial = self.delayed()
        trial["rows"][62]["known"] = trial["rows"][63]["date"]
        scores = self.review(trial, recent=True)["recent_errors"]["primary"]["base"]
        self.assertEqual(scores["adjusted_known"], 1)
        trial["rows"][0]["closes"][0] = None
        trial["rows"][1]["open_ok"] = False
        scores = self.review(trial, recent=True)["recent_errors"]["primary"]["base"]
        self.assertEqual(scores["adjusted_known"], 0)
        self.assertEqual(scores["known"], 63)
        self.assertEqual(scores["adjusted_model"], scores["model"])

    def test_feedback_uses_only_normal_slippage_and_clips_to_one(self):
        trial = self.delayed(64)
        for row in trial["rows"]:
            row["probability"] = .4
            row["closes"][-1] = 10006
        trial["rows"][-1]["probability"] = .9
        result = self.review(trial, recent=True)["recent_errors"]["primary"]
        self.assertAlmostEqual(result["base"]["adjusted_model"]["brier"], 63 * .36 / 64)
        self.assertAlmostEqual(result["stress"]["adjusted_model"]["brier"], (63 * .16 + 1) / 64)

    def test_feedback_uses_date_means_and_latest_63_signal_dates(self):
        trial = self.delayed()
        trial["rows"][0]["closes"][-1] = 10100
        trial["rows"].append({**trial["rows"][1], "ticker": "XTKS:020", "issuer": "NEW",
                              "closes": [10100] * 5})
        metric = self.review(trial, recent=True)["recent_errors"]["primary"]["base"]
        self.assertEqual(metric["adjusted_known"], 2)
        first = .4 + .5 * 1.5 / 63
        second = .4 + .5 * .5 / 63
        self.assertAlmostEqual(metric["adjusted_model"]["brier"],
                               (62 * .64 + 2 * .04 + first**2 + second**2) / 66)

    def test_negative_result_retained_and_later_years_cannot_improve_primary_evidence(self):
        trial = self.delayed(190)
        for row in trial["rows"]:
            row["probability"] = 0
        prior = [(date(2019, 1, 1) + timedelta(days=i)).isoformat() for i in range(720)]
        trial["sessions"] = prior + trial["sessions"]
        for i in range(120):
            for row in example()["rows"][:3]:
                trial["rows"].append({**row, "probability": None, "date": prior[6 * i],
                                      "known": prior[6 * i + 5],
                                      "closes": [10100 if i % 2 else 10000] * 5})
        result = self.review(trial, recent=True)["recent_errors"]
        self.assertEqual(result["status"], "criteria_not_met")
        self.assertEqual(result["primary_years"], [2024, 2025, 2026])
        self.assertFalse(result["criteria"]["lower_brier_than_all"])
        self.assertTrue(result["criteria"]["accuracy_preserved"])
        primary = result["primary"]["base"]
        self.assertGreater(primary["prior_adjusted_known"], 0)
        self.assertLess(primary["adjusted_prior"]["brier"], primary["prior"]["brier"])
        for row in trial["rows"]:
            if row["date"].startswith("2027"):
                row["closes"][-1] = 10200
        changed = self.review(trial, recent=True)["recent_errors"]
        self.assertEqual(changed["primary"], result["primary"])
        self.assertNotEqual(changed["years"]["2027"], result["years"]["2027"])

    def test_pre_open_selection_then_direction_only_at_both_slippages(self):
        for venue in ("XLON", "XTKS", "XNAS", "NSE"):
            with self.subTest(venue=venue):
                manifest = example(venue)
                result = self.review(manifest)
                self.assertFalse(result["probability_available"])
                self.assertFalse(result["automatic_promotion"])
                self.assertTrue(result["price_only"])
                normal = result["overall"]["base"]
                self.assertEqual(normal["known"], 4)
                self.assertEqual(normal["rises"], 2)
                self.assertEqual(normal["flat"], 1)
                self.assertEqual(normal["model"]["accuracy"], 0.5)
                self.assertAlmostEqual(normal["model"]["brier"], (0.01 + .25 + .16 + .49) / 4)
                self.assertEqual(normal["half"]["brier"], 0.25)
                self.assertIsNone(normal["prior"]["brier"])
                self.assertEqual(normal["paired"]["matched"], 1)
                self.assertAlmostEqual(normal["paired"]["rates"]["model"], 1 / 3)
                self.assertEqual(result["overall"]["stress"]["rises"], 1)
                self.assertEqual(result["years"]["2025"]["base"], normal)
                manifest["rows"].reverse()
                self.assertEqual(result, self.review(manifest))

    def test_half_up_tick_band_and_no_replacement_after_a_miss(self):
        manifest = example()
        manifest["rows"][0].update(open=10045)
        manifest["rows"][1].update(open=1000, close=1000, stop=990,
                                   closes=[1000] * 4 + [1001])
        result = self.review(manifest)["overall"]
        self.assertEqual(result["base"]["flat"], 1)
        self.assertEqual(result["base"]["unfilled"], 0)
        self.assertEqual(result["stress"]["unfilled"], 1)
        self.assertEqual(result["stress"]["paired"]["missed"], 1)
        self.assertEqual(result["stress"]["top_known"]["model"], 2)
        self.assertEqual(result["stress"]["top_known"]["trend"], 3)

    def test_complete_path_and_receipt_required(self):
        manifest = example()
        manifest["rows"][-1]["closes"][2] = None
        result = self.review(manifest)["overall"]["base"]
        self.assertEqual(result["known"], 3)
        self.assertEqual(result["unknown"], 1)
        self.assertEqual(result["model"]["accuracy_bounds"], [0.5, 0.75])
        self.assertEqual(result["paired"]["unknown"], 1)
        self.assertIsNone(result["paired"]["rates"]["model"])
        manifest["sessions"].pop()
        manifest["as_of"] = manifest["sessions"][-1]
        for row in manifest["rows"]:
            row["closes"].pop()
            row["known"] = None
        result = self.review(manifest)["overall"]["base"]
        self.assertEqual(result["pending"], 4)
        self.assertIsNone(result["model"]["accuracy"])

    def test_missing_receipts_preserve_denominator_and_new_year_labels_wait(self):
        manifest = example()
        manifest["rows"][0].update(known=None, closes=[None] * 5)
        manifest["rows"][1]["open_ok"] = False
        manifest["rows"][2]["open"] = manifest["rows"][2]["stop"]
        base = self.review(manifest)["overall"]["base"]
        self.assertEqual(base["reserved_slots"], 3)
        self.assertEqual(base["known"], 1)
        self.assertEqual(base["unknown"], 1)
        self.assertEqual(base["unfilled"], 2)
        manifest["sessions"][0] = "2024-12-31"
        for row in manifest["rows"]:
            row.update(date="2024-12-31", probability=None, known=manifest["as_of"])
        manifest["rows"].append({**example()["rows"][0], "date": manifest["as_of"],
                                 "open": None, "open_ok": False, "known": None, "closes": []})
        result = self.review(manifest)["years"]["2025"]
        self.assertEqual(result["prior_support"]["observations"], 0)
        self.assertEqual(result["base"]["pending"], 1)

    def test_unavailable_momentum_and_whole_date_abstention(self):
        manifest = example()
        manifest["rows"][0].update(momentum=None, probability=None)
        normal = self.review(manifest)["overall"]["base"]
        self.assertEqual(normal["unavailable"], 1)
        self.assertEqual(normal["paired"]["no_peer"], 1)
        for row in manifest["rows"]:
            row["probability"] = None
        result = self.review(manifest)["overall"]["base"]
        self.assertEqual(result["abstained"], 3)
        self.assertIsNone(result["model"]["brier"])

    def test_prior_frozen_only_on_whole_dates_released_before_year_start(self):
        manifest = example()
        earlier = [(date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(726)]
        manifest["sessions"] = earlier + manifest["sessions"]
        for i in range(121):
            for j in range(4 if i % 2 else 1):
                manifest["rows"].append({
                    **manifest["rows"][j], "date": earlier[i * 6], "known": earlier[i * 6 + 5],
                    "probability": None, "closes": [10000] * 4 + [10100 if i % 2 else 9990],
                })
        manifest["rows"][-1]["known"] = "2025-01-01"
        report = self.review(manifest)["years"]["2025"]
        self.assertEqual(report["prior_support"]["dates"], 120)
        self.assertEqual(report["prior_support"]["observations"], 300)
        self.assertEqual(report["prior_support"]["rate"], 0.5)
        self.assertEqual(report["base"]["prior"]["brier"], 0.25)
        manifest["rows"][-2]["known"] = "2025-01-01"
        report = self.review(manifest)["years"]["2025"]
        self.assertEqual(report["prior_support"]["observations"], 296)
        self.assertIsNone(report["prior_support"]["rate"])

    def test_bad_inputs_never_silently_remove_a_candidate(self):
        for edit in ({"probability": True}, {"probability": None}, {"probability": 1.5},
                     {"open": 1.5}, {"open_ok": 1}, {"trend": 0}, {"momentum": float("nan")},
                     {"ticker": "XTKS:001"}, {"issuer": "F1"}, {"ticker": "NSE:000"},
                     {"closes": [50] * 4}, {"known": "2025-01-13"}, {"known": "2025-01-15"}):
            manifest = example()
            manifest["rows"][0].update(edit)
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                self.review(manifest)
        bad = example()
        bad["sessions"].reverse()
        with self.assertRaises(ValueError):
            self.review(bad)
