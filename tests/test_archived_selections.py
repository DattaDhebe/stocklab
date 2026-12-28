"""Frozen rankings with fictional settlements in a single exchange's minor units."""

import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from stock_pick_lab.ranking import review_ranking

FIRST = date(2023, 3, 1)
SECOND = date(2025, 1, 15)


def manifest(venue="XLON"):
    return {"format": 1, "exchange": venue, "kind": "synthetic", "as_of": "2025-03-31",
            "policy": "fixed", "model": "challenger", "control": "baseline", "horizon_sessions": 5,
            "rows": []}


def add(data, day, symbol, rank, control, proceeds, *, outlay=1000, cost=10, state="completed"):
    sold = state == "completed"
    row = {"date": str(day), "ticker": data["exchange"] + ":" + symbol, "issuer": "issuer-" + symbol,
           "rank": rank, "control_rank": control, "up": False, "control_up": True,
           "maturity": str(day + timedelta(days=7)), "state": state,
           "known": str(day + timedelta(days=8)) if sold or state == "unfilled" else None,
           "outlay": outlay if sold else None, "cost": cost if sold else None,
           "proceeds": proceeds if sold else None}
    data["rows"].append(row)
    return row


class ArchivedSelectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "archive.json"

    def review(self, data):
        self.path.write_text(json.dumps(data), encoding="utf8")
        result = review_ranking(self.path)
        self.assertEqual(result["status"], "diagnostic_only")
        for flag in ("source_verified", "automatic_promotion", "verified_accuracy", "verified_forward",
                     "trading_authority"):
            self.assertIs(result[flag], False)
        json.dumps(result, allow_nan=False)
        return result

    def test_equal_pair_scores_can_hide_a_lower_return_on_the_first_choice(self):
        for venue in ("NSE", "XTKS", "XLON", "XNAS"):
            with self.subTest(venue=venue):
                data = manifest(venue)
                add(data, FIRST, "01", 1, 3, 1030)
                add(data, FIRST, "02", 2, 2, 1020)
                add(data, FIRST, "03", 3, 1, 1010)
                add(data, SECOND, "01", 1, 2, 1005)
                add(data, SECOND, "02", 2, 1, 1120)
                result = self.review(data)
                base = result["overall"]["base"]
                self.assertEqual((base["ordering"], base["control_ordering"]), (.5, .5))
                self.assertEqual((base["direction"], base["control_direction"]), (0, 1))
                first = base["top_1"]
                self.assertEqual(first["model"]["mean_net_cash"], 7.5)
                self.assertEqual(first["control"]["mean_net_cash"], 55)
                self.assertEqual(first["difference"]["mean_net_cash"], -47.5)
                self.assertEqual(first["difference"]["mean_return_pp"], -4.75)
                self.assertEqual(first["difference"]["mean_win_pp"], 0)
                three = base["top_3"]
                self.assertEqual((three["common_places"], three["reorder_only_dates"]), (5, 2))
                self.assertEqual(three["model"]["mean_net_cash"], 67.5)
                self.assertEqual(three["model"]["mean_return_pct"], 3.125)
                self.assertEqual(three["difference"]["mean_net_cash"], 0)
                self.assertEqual(base["pool"]["mean_return_pct"], 3.125)
                self.assertAlmostEqual(base["pool"]["mean_win_pct"], 175 / 3)
                self.assertEqual(result["overall"]["double"]["top_1"]["model"]["mean_net_cash"], -2.5)
                self.assertEqual(set(result["years"]), {"2023", "2025"})
                for year, delta in (("2023", 20), ("2025", -115)):
                    sub = result["years"][year]["base"]["top_1"]
                    self.assertEqual(sub["difference"]["mean_net_cash"], delta)
                data["rows"].reverse()
                self.assertEqual(result, self.review(data))

    def test_ticker_breaks_first_and_third_place_ties_before_either_cost_scenario(self):
        data = manifest("XTKS")
        add(data, FIRST, "04", 3, 1, 4900, outlay=4000, cost=100)
        add(data, FIRST, "02", 1, 3, 1500, cost=200)
        add(data, FIRST, "01", 1, 4, 1030)
        add(data, FIRST, "03", 3, 2, 135, outlay=100, cost=30)
        overall = self.review(data)["overall"]
        first = overall["base"]["top_1"]
        self.assertEqual(first["model"]["mean_net_cash"], 20)
        self.assertEqual(first["control"]["mean_net_cash"], 800)
        # The frozen top threes share 02 and 03. The cash change is 01 minus 04.
        three = overall["base"]["top_3"]
        self.assertEqual((three["common_places"], three["membership_changed_dates"]), (2, 1))
        self.assertEqual(three["difference"]["mean_net_cash"], -780)
        self.assertEqual(three["difference"]["mean_return_pp"], -6)
        self.assertAlmostEqual(three["model"]["mean_return_pct"], 37 / 3)
        self.assertAlmostEqual(three["model"]["mean_principal_weighted_return_pct"], 32500 / 2100)
        self.assertEqual(overall["base"]["pool"], {
            "dates": 1, "complete_dates": 1, "mean_return_pct": 14.25, "mean_win_pct": 100})
        double = overall["double"]
        self.assertEqual(double["top_3"]["difference"]["mean_net_cash"], -690)
        self.assertEqual(double["pool"]["mean_return_pct"], .875)
        self.assertEqual(double["pool"]["mean_win_pct"], 75)

    def test_refused_leader_stays_in_place_and_shared_unknown_cancels_only_for_cash(self):
        data = manifest()
        add(data, FIRST, "A", 1, 2, None, state="unfilled")
        add(data, FIRST, "B", 2, 1, 1030)
        add(data, SECOND, "A", 1, 1, None, state="unresolved")
        add(data, SECOND, "B", 2, 2, 1110)
        result = self.review(data)
        first = result["overall"]["base"]["top_1"]
        self.assertEqual((first["control_only_complete"], first["model_only_complete"],
                          first["both_complete"], first["neither_complete"]), (1, 0, 0, 1))
        self.assertEqual((first["model"]["unfilled"], first["model"]["unresolved"]), (1, 1))
        self.assertIsNone(first["model"]["mean_net_cash"])
        self.assertIsNone(first["control"]["mean_net_cash"])
        self.assertEqual(first["difference"]["mean_net_cash"], -10)
        self.assertIsNone(first["difference"]["mean_win_pp"])
        self.assertIsNone(first["difference"]["mean_return_pp"])
        self.assertEqual(first["paired_sales"]["dates"], 0)
        early = result["years"]["2023"]["base"]
        self.assertEqual(early["top_1"]["model"]["mean_net_cash"], 0)
        self.assertEqual(early["top_3"]["model"]["mean_net_cash"], 20)
        self.assertIsNone(early["top_3"]["model"]["mean_return_pct"])
        self.assertEqual(early["top_3"]["both_complete"], 0)
        self.assertEqual(result["overall"]["base"]["pool"]["complete_dates"], 0)

    def test_pending_signal_is_retained_and_selection_digest_precedes_outcomes_and_cutoff(self):
        data = manifest()
        data.update(kind="forward", as_of=str(SECOND))
        add(data, FIRST, "A", 1, 2, 1030)
        add(data, FIRST, "B", 2, 1, 1020)
        a = add(data, SECOND, "A", 1, 2, None, state="pending")
        b = add(data, SECOND, "B", 2, 1, None, state="pending")
        pending = self.review(data)
        first = pending["overall"]["base"]["top_1"]
        self.assertEqual((first["dates"], first["both_complete"], first["neither_complete"]), (2, 1, 1))
        for side in ("model", "control"):
            self.assertEqual((first[side]["pending"], first[side]["unresolved"]), (1, 0))
            self.assertIsNone(first[side]["mean_net_cash"])
            self.assertIsNone(first[side]["mean_win_pct"])
            self.assertEqual(first["paired_sales"][side]["pending"], 0)
            three = pending["overall"]["double"]["top_3"]
            self.assertEqual((three[side]["pending"], three[side]["unresolved"]), (2, 0))
            self.assertIsNone(three[side]["mean_return_pct"])
        self.assertIsNone(first["difference"]["mean_net_cash"])
        self.assertEqual(first["paired_sales"]["difference"]["mean_net_cash"], 10)
        self.assertEqual(pending["overall"]["base"]["pool"], {
            "dates": 2, "complete_dates": 1, "mean_return_pct": None, "mean_win_pct": None})
        data["as_of"] = str(SECOND + timedelta(days=1))
        later = self.review(data)
        self.assertEqual(pending["selection_id"], later["selection_id"])
        self.assertNotEqual(pending["input_id"], later["input_id"])
        data["as_of"] = "2025-03-31"
        for row, amount in ((a, 1025), (b, 1050)):
            row.update(state="completed", outlay=1000, proceeds=amount, cost=10, known="2025-01-24")
        data["rows"].reverse()
        closed = self.review(data)
        self.assertEqual(pending["selection_id"], closed["selection_id"])
        self.assertNotEqual(pending["input_id"], closed["input_id"])
        a["cost"] = 800
        revised = self.review(data)
        self.assertEqual(closed["selection_id"], revised["selection_id"])
        self.assertNotEqual(closed["input_id"], revised["input_id"])
        a["rank"], b["rank"] = b["rank"], a["rank"]
        self.assertNotEqual(revised["selection_id"], self.review(data)["selection_id"])

    def test_missing_unselected_sale_blocks_pool_only_then_selected_unknown_blocks_difference(self):
        data = manifest()
        add(data, FIRST, "A", 1, 2, 1015)
        add(data, FIRST, "B", 2, 1, 1035)
        add(data, FIRST, "C", 3, 3, 1110)
        last = add(data, FIRST, "D", 4, 4, None, state="unresolved")
        base = self.review(data)["overall"]["base"]
        self.assertIsNone(base["pool"]["mean_return_pct"])
        self.assertIsNone(base["pool"]["mean_win_pct"])
        self.assertEqual(base["top_1"]["difference"]["mean_net_cash"], -20)
        self.assertEqual(base["top_3"]["both_complete"], 1)
        last["control_rank"] = 1
        data["rows"][1]["control_rank"] = 4
        base = self.review(data)["overall"]["base"]
        for depth in ("top_1", "top_3"):
            result = base[depth]
            self.assertEqual(result["model_only_complete"], 1)
            self.assertIsNone(result["control"]["mean_net_cash"])
            self.assertIsNone(result["difference"]["mean_net_cash"])
            self.assertIsNone(result["difference"]["mean_return_pp"])
            self.assertEqual(result["paired_sales"]["dates"], 0)

    def test_single_name_and_equal_returns_still_contribute_to_selection_economics(self):
        data = manifest("NSE")
        add(data, FIRST, "A", 1, 1, 1010)
        add(data, SECOND, "B", 1, 2, 1060)
        add(data, SECOND, "C", 2, 1, 2120, outlay=2000, cost=20)
        base = self.review(data)["overall"]["base"]
        self.assertIsNone(base["ordering"])
        self.assertEqual(base["scored_dates"], 0)
        self.assertEqual(base["top_3"]["both_complete"], 2)
        self.assertEqual(base["top_1"]["difference"]["mean_net_cash"], -25)
        self.assertEqual(base["top_1"]["difference"]["mean_return_pp"], 0)
        self.assertEqual(base["pool"]["mean_return_pct"], 2.5)
        self.assertEqual(base["pool"]["mean_win_pct"], 50)

    def test_subtract_integer_cash_and_exact_fractions_before_display_rounding(self):
        data = manifest()
        add(data, SECOND, "A", 1, 2, 1, outlay=10**18, cost=0)
        add(data, SECOND, "B", 2, 1, 0, outlay=10**18, cost=0)
        first = self.review(data)["overall"]["base"]["top_1"]
        self.assertEqual(first["model"]["mean_net_cash"], first["control"]["mean_net_cash"])
        self.assertEqual(first["difference"]["mean_net_cash"], 1)
        self.assertTrue(first["difference"]["positive_mean_net_cash"])
        self.assertEqual(first["difference"]["mean_return_pp"], 1e-16)

    def test_pool_preserves_one_minor_unit_after_offsets_within_and_across_dates(self):
        data = manifest()
        # One year has both lots on the same date, the next has one per date.
        for start, end in ((FIRST, FIRST), (SECOND, SECOND + timedelta(days=7))):
            add(data, start, "A", 1, 2, 10**18, outlay=5 * 10**17, cost=0)
            add(data, end, "B", 2, 1, 1, outlay=5 * 10**17, cost=0)
        result = self.review(data)
        for group in (result["overall"], *result["years"].values()):
            pool = group["base"]["pool"]
            self.assertEqual(pool["mean_return_pct"], 1e-16)
            self.assertEqual(pool["mean_win_pct"], 50)

    def test_complete_dates_support_blocks_but_one_incomplete_date_withholds_the_interval(self):
        data = manifest("XNAS")
        for i in range(80):
            day = date(2024, 1, 8) + timedelta(days=7 * (i // 5) + i % 5)
            add(data, day, "A", 1, 2, 1040)
            add(data, day, "B", 2, 1, 1020)
        complete = self.review(data)
        interval = complete["overall"]["base"]["top_1"]["return_uncertainty"]
        self.assertEqual((interval["dates"], interval["missing"], interval["reason"]), (80, 0, None))
        self.assertEqual(interval["mean_excess"], .02)
        self.assertEqual([block["length"] for block in interval["blocks"]], [5, 10, 20])
        for block in interval["blocks"]:
            self.assertAlmostEqual(block["lower"], .02)
            self.assertAlmostEqual(block["upper"], .02)
        add(data, SECOND, "A", 1, 2, 1035)
        add(data, SECOND, "B", 2, 1, None, state="unfilled")
        incomplete = self.review(data)
        self.assertEqual(incomplete["years"]["2024"], complete["years"]["2024"])
        first = incomplete["overall"]["base"]["top_1"]
        self.assertEqual(first["paired_sales"]["dates"], 80)
        self.assertEqual(first["paired_sales"]["difference"]["mean_return_pp"], 2)
        self.assertIsNone(first["difference"]["mean_return_pp"])
        self.assertIsNone(first["return_uncertainty"]["blocks"])
        self.assertEqual(first["return_uncertainty"]["missing"], 1)

    def test_empty_manifest_and_legacy_index_venue(self):
        blank = self.review(manifest())
        self.assertEqual(blank["years"], {})
        base = blank["overall"]["base"]
        self.assertEqual(base["pool"]["dates"], 0)
        self.assertIsNone(base["pool"]["mean_win_pct"])
        self.assertIsNone(base["top_1"]["difference"]["mean_net_cash"])
        data = manifest("INDEX")
        add(data, FIRST, "A", 1, 2, 1100)
        add(data, FIRST, "B", 2, 1, 1000)
        legacy = self.review(data)
        for group in (legacy["overall"], legacy["years"]["2023"]):
            self.assertEqual(group["base"]["ordering"], 1)
            self.assertEqual(group["base"]["control_ordering"], 0)
            for name in ("base", "double"):
                self.assertIsNone(group[name]["top_1"])
                self.assertIsNone(group[name]["top_3"])
