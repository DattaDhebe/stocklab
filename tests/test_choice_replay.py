"""Compare complete stock screens with a common shortlist size before opening."""

import json
import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch

from tests import test_horizon_replay


class ChoiceReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = test_horizon_replay.HistoricalHorizonTests()
        cls.addClassCleanup(cls.case.doCleanups)
        cls.case.setUp()
        cls.case.create("slot-replay")
        cls.args = ("--rank-review", "--release-before", "2025-12-25")

    def test_window_split_is_explicit(self):
        with redirect_stderr(StringIO()), self.assertRaisesRegex(ValueError, "release-before"):
            self.case.replay("--rank-review")

    def test_unchanged_original_and_fixed_comparison_population(self):
        ordinary = self.case.replay()
        self.assertNotIn("rank_review", ordinary)
        result = self.case.replay(*self.args)
        review = result["rank_review"]
        self.assertNotEqual(result["evidence_id"], ordinary["evidence_id"])
        self.assertFalse(review["verified_accuracy"] or review["verified_forward"]
                         or review["automatic_promotion"] or review["trading_authority"])
        self.assertEqual(review["currency"], "USD")
        self.assertEqual(review["before"], "2025-12-25")
        for name in ("swing", "positional"):
            self.assertEqual(ordinary[name], result[name])
            window = review[name]
            self.assertEqual(window["recorded_dates"], 6)
            self.assertEqual(window["withheld_dates"] + window["released"]["mature_dates"], 6)
            self.assertEqual(window["later"]["mature_dates"], 0)
            for cost in ("normal", "doubled"):
                section = window["released"][cost]
                for key in ("ranking", "purchase"):
                    item = section[key]
                    self.assertEqual(item["dates"], window["released"]["mature_dates"])
                    self.assertEqual(item["complete_dates"] + item["incomplete_dates"], item["choice_dates"])
                    self.assertLessEqual(item["changed_dates"], item["choice_dates"])
                for label in ("original", "profit", "direction_first", "profit_first", "after_cut"):
                    sales = section["sales"][label]
                    self.assertEqual(sales["completed"] + sales["unknown"] + sales["no_fill"], sales["offers"])
                    self.assertEqual(sales["offers"] + sales["empty_slots"], 3 * window["released"]["mature_dates"])
                self.assertEqual(section["sales"]["profit_first"]["offers"],
                                 section["sales"]["direction_first"]["offers"])
                self.assertLessEqual(section["sales"]["after_cut"]["offers"],
                                     section["sales"]["direction_first"]["offers"])
            self.assertEqual(window["released"]["normal"]["ranking"]["changed_dates"],
                             window["released"]["doubled"]["ranking"]["changed_dates"])
        self.assertGreater(review["swing"]["released"]["normal"]["ranking"]["choice_dates"], 0)
        self.assertGreater(review["swing"]["released"]["normal"]["ranking"]["changed_dates"], 0)
        self.assertGreater(review["positional"]["withheld_dates"], 0)
        first = review["swing"]["details"][0]
        picks = first["listings"]
        self.assertEqual(set(picks), set(first["original"] + first["profit"] +
                                        first["direction_first"] + first["profit_first"]))
        for ticker in first["profit_first"]:
            listing = picks[ticker]
            self.assertEqual(listing["judgment"], "kept")
            self.assertGreater(listing["normal"]["planned_quantity"], 0)
            self.assertIsNotNone(listing["normal"]["reason"])
            self.assertIs(listing["reconstructed"], listing["direction_rank"] > 3)
        self.assertTrue(any(x["reconstructed"] for x in picks.values()))
        withheld = review["positional"]["details"][-1]
        for listing in withheld["listings"].values():
            self.assertIsNone(listing["normal"]["net_cash"])
            self.assertIsNone(listing["normal"]["reason"])
        json.dumps(review, allow_nan=False)

    def test_crossing_sales_and_pending_windows_never_enter_comparisons(self):
        first = self.case.demo["first_signal"]
        demo = self.case.replay(*self.args)
        before = demo["swing"]["details"][0]["end_date"]
        early = self.case.replay("--release-before", before, "--rank-review", day=first)["rank_review"]
        for name in ("swing", "positional"):
            self.assertEqual(early[name]["released"]["mature_dates"], 0)
            self.assertEqual(early[name]["withheld_dates"], 1)
            self.assertEqual(early[name]["released"]["normal"]["ranking"]["dates"], 0)
            self.assertIsNone(early[name]["released"]["normal"]["ranking"]["winner_bounds"])
        compact = self.case.replay(*self.args, "--detail-limit", "0")
        self.assertEqual(compact["evidence_id"], demo["evidence_id"])
        self.assertFalse(compact["rank_review"]["swing"]["details"])
        self.assertEqual(compact["rank_review"]["swing"]["released"], demo["rank_review"]["swing"]["released"])

    def test_all_choices_are_frozen_before_the_first_cash_result(self):
        from stock_pick_lab import choice_replay
        seen = []

        def freeze(*args, **kwargs):
            seen.append("freeze")
            return original(*args, **kwargs)

        def observe(*args, **kwargs):
            self.assertGreaterEqual(len(seen), 12)
            return settled(*args, **kwargs)

        original, settled = choice_replay.freeze_choices, choice_replay._outcome
        with (patch.object(choice_replay, "freeze_choices", side_effect=freeze),
              patch.object(choice_replay, "_outcome", side_effect=observe) as executed):
            self.case.replay(*self.args)
            self.assertTrue(executed.called)

    def test_late_price_cannot_repair_an_incomplete_comparison(self):
        raw = self.case.evidence.read_bytes()
        self.addCleanup(self.case.evidence.write_bytes, raw)
        data = json.loads(raw)
        first = self.case.replay(*self.args)["rank_review"]
        day = first["swing"]["details"][0]["end_date"]
        ticker = first["swing"]["details"][0]["profit_first"][0]
        row = next(r for r in data["bars"] if r["date"] == day and r["ticker"] == ticker)
        data["bars"].remove(row)
        self.case.evidence.write_text(json.dumps(data))
        absent = self.case.replay(*self.args)["rank_review"]
        row["received_at"] = data["sessions"][-1]["decision"]
        data["bars"].append(row)
        self.case.evidence.write_text(json.dumps(data))
        late = self.case.replay(*self.args)["rank_review"]
        self.assertEqual(absent, late)
        self.assertEqual(absent["selection_id"], first["selection_id"])
        self.assertNotEqual(absent["review_id"], first["review_id"])
        a = first["swing"]["released"]["normal"]["purchase"]
        b = absent["swing"]["released"]["normal"]["purchase"]
        self.assertEqual(a["choice_dates"], b["choice_dates"])
        self.assertLess(b["complete_dates"], a["complete_dates"])

    def test_later_period_and_pending_dates_keep_unknown_proceeds(self):
        report = self.case.replay("--rank-review", "--release-before", self.case.demo["last_signal"],
                                  day=self.case.demo["last_signal"])
        for name in ("swing", "positional"):
            period = report["rank_review"][name]["later"]
            self.assertEqual(period["pending_dates"], 1)
            self.assertEqual(period["mature_dates"], 0)
            self.assertIsNone(period["normal"]["sales"]["profit_first"]["mean_cash_per_slot"])
