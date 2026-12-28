"""Paired ordering, direction and concentration on fictional eligible cohorts."""

import json
import tempfile
import unittest
from itertools import product
from pathlib import Path

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.ranking import review_ranking, write_ranking_demo


def example(exchange="XNAS"):
    def row(number, year, proceeds, rank, control):
        return {
            "date": f"{year}-02-03", "maturity": f"{year}-02-10",
            "ticker": f"{exchange}:00{number}", "issuer": f"Company-{number}",
            "rank": rank, "control_rank": control, "up": True, "control_up": False,
            "state": "completed", "known": f"{year}-02-11",
            "outlay": 1000, "proceeds": proceeds, "cost": 10,
        }

    return {
        "format": 1, "exchange": exchange, "kind": "synthetic", "as_of": "2025-02-12",
        "policy": "fixed-v1", "model": "candidate-v1", "control": "baseline-v1",
        "horizon_sessions": 5,
        "rows": [row(1, 2023, 1030, 1, 3), row(2, 2023, 1020, 2, 2),
                 row(3, 2023, 1010, 3, 1), row(1, 2025, 1005, 1, 2),
                 row(2, 2025, 1120, 2, 1)],
    }


def unknown(row, state="unresolved"):
    row.update(state=state, known=None, outlay=None, proceeds=None, cost=None)


class RankingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ranking.json"

    def report(self, trial):
        self.path.write_text(json.dumps(trial))
        result = review_ranking(self.path)
        json.dumps(result, allow_nan=False)
        return result

    def test_equal_date_weight_matched_direction_and_repeated_issuer(self):
        for venue in ("NSE", "XTKS", "XLON", "XNAS"):
            with self.subTest(venue=venue):
                trial = example(venue)
                trial["rows"][-2]["ticker"] = f"{venue}:123-A"
                result = self.report(trial)
                base = result["overall"]["base"]
                self.assertEqual(base["comparable_pairs"], 4)
                self.assertEqual(base["ordering"], 0.5)
                self.assertEqual(base["control_ordering"], 0.5)
                self.assertEqual(base["direction"], 1)
                self.assertEqual(base["control_direction"], 0)
                self.assertEqual(base["wins"], 3)
                self.assertEqual(result["overall"]["double"]["wins"], 2)
                self.assertEqual(result["years"]["2023"]["base"]["ordering"], 1)
                self.assertEqual(result["years"]["2025"]["base"]["ordering"], 0)
                self.assertEqual(result["overall"]["top"]["repeated_issuers"], 1)
                self.assertEqual(result["overall"]["top"]["largest_share"], 1)
                self.assertFalse(result["automatic_promotion"])
                trial["rows"].reverse()
                self.assertEqual(result, self.report(trial))

    def test_economic_ties_drop_out_forecast_ties_get_half_credit(self):
        trial = example()
        trial["rows"][1].update(outlay=2000, proceeds=2060, cost=20)
        trial["rows"][2]["rank"] = 1
        result = self.report(trial)["years"]["2023"]["base"]
        self.assertEqual(result["return_ties"], 1)
        self.assertEqual(result["comparable_pairs"], 2)
        self.assertEqual(result["rank_ties"], 1)
        self.assertEqual(result["ordering"], 0.25)

    def test_missing_outcomes_bound_the_same_pairs_and_optional_dates(self):
        trial = example()
        unknown(trial["rows"][-1])
        unknown(trial["rows"][2])
        result = self.report(trial)
        base = result["overall"]["base"]
        self.assertEqual(base["ordering"], 1)
        self.assertEqual(base["missing_pairs"], 3)
        self.assertAlmostEqual(base["difference_bounds"][0], -2 / 3)
        self.assertEqual(base["difference_bounds"][1], 1)
        self.assertEqual(base["uncertainty"]["reason"], "missing_pair")
        self.assertIsNone(result["years"]["2025"]["base"]["ordering"])
        self.assertEqual(result["years"]["2025"]["base"]["difference_bounds"], [-1, 1])
        for row in trial["rows"]:
            unknown(row)
        self.assertIsNone(self.report(trial)["overall"]["base"]["direction"])

    def test_adverse_bounds_match_enumeration_with_one_tied_prediction(self):
        trial = example()
        trial["rows"][2]["control_rank"] = 2
        unknown(trial["rows"][2])
        unknown(trial["rows"][4])
        # One full disagreement and one half-disagreement share a missing lot.
        # The second date has a single unresolved pair with opposite calls.
        possibilities = []
        for a, b, c in product([-1, 0, 1], repeat=3):
            first = (1 + a + 0.5 * b) / (1 + abs(a) + abs(b))
            possibilities.append((first + c) / (1 + abs(c)))
        bounds = self.report(trial)["overall"]["base"]["difference_bounds"]
        self.assertEqual(bounds, [min(possibilities), max(possibilities)])

    def test_unfilled_first_choice_never_replaced_and_last_date_pending(self):
        trial = example()
        unknown(trial["rows"][0], "unfilled")
        trial["rows"][0]["known"] = "2023-02-04"
        for row in trial["rows"][-2:]:
            unknown(row, "pending")
            row["maturity"] = "2025-02-13"
        overall = self.report(trial)["overall"]
        self.assertEqual(overall["top"]["unfilled"], 1)
        self.assertEqual(overall["top"]["completed"], 0)
        self.assertEqual(overall["top"]["pending"], 1)
        self.assertEqual(overall["base"]["comparable_pairs"], 1)
        self.assertEqual(overall["base"]["missing_pairs"], 0)

    def test_refuse_duplicate_or_inconsistent_decisions(self):
        for changes in ({"ticker": "XNAS:002"}, {"issuer": "Company-3"},
                        {"ticker": "NSE:001"}, {"outlay": 0}, {"proceeds": -1},
                        {"known": "2023-02-03"}, {"cost": -1}, {"maturity": "2023-02-14"},
                        {"rank": True}, {"rank": 1.5}, {"up": 1}, {"state": "unresolved"},
                        {"known": "2025-03-01"}, {"maturity": "2025-03-01"}):
            trial = example()
            trial["rows"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.report(trial)

    def test_no_observations_never_implies_perfect_ordering(self):
        result = self.report({**example(), "rows": []})
        self.assertIsNone(result["overall"]["base"]["ordering"])
        self.assertIsNone(result["overall"]["base"]["difference_bounds"])
        self.assertIsNone(result["overall"]["top"]["largest_share"])

    def test_generated_archives_compare_the_actual_baseline_and_the_pool(self):
        cli = parser()
        for market, venue in (("india", "NSE"), ("uk", "XLON"), ("us", "XNAS"), ("japan", "XTKS")):
            with self.subTest(market=market):
                manifest = self.path.with_name(f"{market}.json")
                args = cli.parse_args(["demo", "--market", market, "--format", "ranking", "--output", str(manifest)])
                self.assertEqual(run(args)["exchange"], venue)
                original = manifest.read_bytes()
                with self.assertRaises(FileExistsError):
                    run(args)
                path = manifest.with_suffix(".html")
                options = cli.parse_args(["review-ranking", "--manifest", str(manifest),
                                          "--ranking-dashboard", str(path)])
                review = run(options)
                self.assertEqual(review, review_ranking(manifest))
                self.assertEqual(review["kind"], "synthetic")
                self.assertIn(venue, path.read_text(encoding="utf8"))
                for case in ("base", "double"):
                    summary = review["overall"][case]
                    self.assertEqual(summary["top_1"]["both_complete"], 3)
                    self.assertGreater(summary["top_1"]["model"]["mean_return_pct"],
                                       summary["pool"]["mean_return_pct"])
                    self.assertAlmostEqual(summary["top_1"]["difference"]["mean_return_pp"], -19 / 30)
                    self.assertEqual(summary["top_3"]["membership_changed_dates"], 2)
                    self.assertIsNone(summary["top_1"]["return_uncertainty"]["blocks"])
                with self.assertRaises(FileExistsError):
                    run(options)
                self.assertEqual(original, manifest.read_bytes())

    def test_archive_and_dashboard_outputs_cannot_alter_a_forecast_book(self):
        from stock_pick_lab.forecasts import _PLAN, _VERSION

        self.path.with_name(_PLAN).write_text(json.dumps({"format": 1, "experiment": _VERSION}))
        with self.assertRaisesRegex(ValueError, "outside.*forecast"):
            write_ranking_demo(self.path, "us")
        with self.assertRaisesRegex(ValueError, "outside.*forecast"):
            run(parser().parse_args(["review-ranking", "--manifest", str(self.path),
                                     "--ranking-dashboard", str(self.path.with_suffix(".html"))]))
        self.assertEqual([p.name for p in self.path.parent.iterdir()], [_PLAN])
