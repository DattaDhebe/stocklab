"""Paired price-only comparisons must preserve missing outcomes and displaced names."""

import json
import unittest
from copy import deepcopy
from datetime import date, datetime, timedelta

from stock_pick_lab.rename_metrics import summarize


def arm(*items, venue="XTKS", prior=.4):
    return {f"{venue}:00{name}": {
        "issuer": f"company-{name}", "rank": rank, "probability": probability,
        "prior": prior if probability is not None else None,
        "normal": normal, "doubled": stress[0] if stress else normal,
    } for rank, (name, probability, normal, *stress) in enumerate(items, 1)}


DAY = date(2025, 12, 29)


class RenameMetricsTests(unittest.TestCase):
    def test_three_year_coverage_alone_cannot_pass_the_followup(self):
        trials = [(date(year, 6, 1), arm(("A", .6, "rise")), arm(("A", .8, "rise"), ("B", .7, "rise")))
                  for year in range(2020, 2024)]
        self.assertEqual(summarize(trials[:3])["comparison"]["status"], "insufficient_evidence")
        self.assertEqual(summarize(trials)["comparison"]["status"], "research_only")
        trials[-1][-1]["XTKS:00B"]["normal"] = trials[-1][-1]["XTKS:00B"]["doubled"] = "fall"
        result = summarize(trials)["comparison"]
        self.assertEqual(result["primary"]["known_change"], 3)
        self.assertTrue(result["primary"]["lower_added_brier"])
        self.assertFalse(result["later"]["lower_added_brier"])
        self.assertEqual(result["status"], "criteria_not_met")
        trials[1] = (trials[1][0], {}, {})
        self.assertEqual(summarize(trials)["comparison"]["status"], "insufficient_evidence")

    def test_shared_labels_and_displaced_names_not_just_new_coverage(self):
        for venue in ("XNAS", "XLON", "XTKS", "NSE"):
            original = arm(("A", .8, "fall"), ("B", .5, "rise", "flat"), ("C", .4, "unknown"),
                           ("D", .25, "rise", "unfilled"), venue=venue)
            linked = arm(("D", .9, "rise", "unfilled"), ("E", .7, "flat", "fall"), ("B", .6, "rise", "flat"),
                         ("C", .4, "unknown"), ("F", .1, "fall"), venue=venue, prior=.3)
            trials = [(DAY, original, linked)]
            before = deepcopy(trials)
            result = summarize(trials)
            json.dumps(result, allow_nan=False)
            self.assertEqual(trials, before)
            self.assertFalse(result["automatic_promotion"])
            self.assertEqual(result["years"]["2025"], result["overall"])
            base = result["overall"]["normal"]
            self.assertEqual(base["slippage_bps"], 5)
            self.assertEqual(base["known_change"], 1)
            self.assertEqual(base["original"]["known"], 3)
            self.assertEqual(base["linked"]["known"], 4)
            self.assertEqual(base["added"]["known"], 2)
            self.assertEqual(base["displaced"]["known"], 1)
            self.assertEqual(base["added"]["model"]["accuracy"], .5)
            self.assertEqual(base["added"]["model"]["half_brier"], .25)
            self.assertAlmostEqual(base["added"]["model"]["brier"], (.49 + .01) / 2)
            self.assertAlmostEqual(base["added"]["model"]["prior_brier"], .09)
            common = base["shared"]
            self.assertEqual(common["original"]["rows"], 3)
            self.assertEqual(common["linked"]["unknown"], 1)
            self.assertEqual(common["original"]["model"]["accuracy"], .5)
            self.assertEqual(common["original"]["model"]["accuracy_bounds"], [1 / 3, 2 / 3])
            self.assertEqual(common["linked"]["model"]["accuracy_bounds"], [2 / 3, 1])
            self.assertAlmostEqual(common["paired_brier"]["mean_excess"], (.01 + .16 - .25 - .75**2) / 2)
            slots = base["top_three"]
            self.assertEqual(slots["shared"]["original"]["rows"], 1)
            self.assertEqual(slots["displaced"]["unknown"], 1)
            self.assertEqual(slots["added"]["known"], 2)
            self.assertEqual(slots["known_change"], 1)
            stress = result["overall"]["doubled"]
            self.assertEqual(stress["slippage_bps"], 10)
            self.assertEqual(stress["shared"]["original"]["unfilled"], 1)
            self.assertEqual(stress["shared"]["linked"]["flat"], 1)
            self.assertEqual(stress["shared"]["linked"]["model"]["accuracy_bounds"], [0, .5])

    def test_missing_model_or_missing_label_is_not_a_zero_error(self):
        pending = arm(("A", None, "pending"))
        rows = arm(("A", None, "rise"), ("C", None, "unknown"), ("B", None, "unfilled"))
        result = summarize([(DAY, {}, rows), (DAY + timedelta(days=4), pending, pending)])
        self.assertEqual(result["overall"]["dates"], 2)
        base = result["overall"]["normal"]
        self.assertEqual(base["linked"]["missing_forecasts"], 4)
        self.assertEqual(base["linked"]["rows"], 4)
        self.assertEqual(base["linked"]["known"], 1)
        self.assertEqual(base["linked"]["pending"], 1)
        self.assertIsNone(base["linked"]["model"])
        self.assertIsNone(base["shared"]["paired_brier"])
        self.assertEqual(result["years"]["2026"]["normal"]["known_change"], 0)
        self.assertEqual(result["years"]["2025"]["normal"]["known_change"], 1)
        self.assertEqual(summarize([(DAY, {}, {})])["overall"]["normal"]["original"]["rows"], 0)

    def test_priors_compare_identical_labels_and_do_not_cross_years(self):
        first = arm(("A", .9, "rise"))
        later = arm(("A", .8, "fall"), ("B", .6, "fall"), prior=None)
        pending = arm(("A", .9, "pending"), prior=None)
        trials = [(DAY, first, first), (date(2026, 1, 2), later, later), (date(2026, 1, 5), pending, pending)]
        report = summarize(trials)
        model = report["overall"]["normal"]["linked"]["model"]
        self.assertEqual(model["known"], 3)
        self.assertEqual(model["accuracy_bounds"], [1 / 3, 1 / 3])
        self.assertAlmostEqual(model["brier"], (.01 + .64 + .36) / 3)
        self.assertEqual(model["prior_known"], 1)
        self.assertAlmostEqual(model["prior_brier"], .36)
        self.assertAlmostEqual(model["matched_brier"], .01)
        self.assertIsNone(report["years"]["2026"]["normal"]["linked"]["model"]["prior_brier"])

    def test_unmodeled_year_does_not_enter_accuracy_or_bounds(self):
        first = arm(("A", None, "fall"), ("B", None, "unknown"))
        second = arm(("A", .8, "rise"), ("B", .7, "unknown"))
        result = summarize([(DAY, first, first), (date(2026, 1, 2), second, second)])
        group = result["overall"]["normal"]["original"]
        self.assertEqual((group["known"], group["unknown"], group["missing_forecasts"]), (2, 2, 2))
        self.assertEqual((group["model"]["known"], group["model"]["unknown"]), (1, 1))
        self.assertEqual(group["model"]["accuracy_bounds"], [.5, 1])
        self.assertEqual(result["overall"]["normal"]["shared"]["paired_brier"]["missing"], 1)

    def test_uncertainty_weights_dates_equally_and_never_drops_a_missing_date(self):
        trials = []
        for i in range(80):
            names = "A" if i % 2 else "BC"
            a = arm(*[(k, .5, "rise") for k in names])
            b = arm(*[(k, 1 if i % 2 else .5, "rise") for k in names])
            trials.append((date(2025, 1, 1) + timedelta(days=i), a, b))
        report = summarize(trials)["overall"]["normal"]["shared"]["paired_brier"]
        self.assertEqual(report["dates"], 80)
        self.assertEqual(report["mean_excess"], -.125)
        self.assertEqual([b["length"] for b in report["blocks"]], [5, 10, 20])
        trials.append((DAY, {}, arm(("A", .5, "rise"))))
        report = summarize(trials)["overall"]["normal"]["shared"]["paired_brier"]
        self.assertEqual(report["reason"], "missing_pair")
        self.assertIsNone(report["mean_excess"])
        self.assertIsNone(report["blocks"])

    def test_reject_shared_conflicts_or_different_model_availability(self):
        original = arm(("A", .8, "rise"), ("B", .5, "fall"))
        for edit in ({"issuer": "renamed"}, {"normal": "fall", "doubled": "fall"}, {"doubled": "flat"},
                     {"probability": None}, {"prior": .6}, {"rank": 2}, {"rank": True}, {"rank": 4},
                     {"probability": .3}, {"probability": True}, {"probability": float("nan")},
                     {"prior": 1.01}, {"issuer": None}, {"issuer": "company-B"}, {"unexpected": True}):
            linked = deepcopy(original)
            linked["XTKS:00A"].update(edit)
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                summarize([(DAY, original, linked)])
        for linked in (arm(("C", None, "rise")), arm(("C", .6, "rise"), venue="NSE"),
                       arm(("C", .5, "won")), arm(("C", .5, "fall", "rise")),
                       arm(("C", .5, "unfilled", "fall")), arm(("C", .5, "unknown", "rise")),
                       arm(("C", .5, "pending", "unknown")), arm(("D", .4, "fall"), ("C", .4, "rise"))):
            with self.subTest(linked=linked), self.assertRaises(ValueError):
                summarize([(DAY, original, linked)])

    def test_top_three_reordering_is_visible_even_when_membership_is_unchanged(self):
        original = arm(("A", .8, "unknown"), ("B", .5, "unknown"))
        linked = arm(("B", .9, "unknown"), ("A", .6, "unknown"))
        slots = summarize([(DAY, original, linked)])["overall"]["normal"]["top_three"]
        self.assertEqual(slots["changed_dates"], 0)
        self.assertEqual(slots["rank_changed_dates"], 1)
        self.assertIsNone(slots["linked"]["model"]["accuracy"])
        self.assertEqual(slots["linked"]["model"]["accuracy_bounds"], [0, 1])
        self.assertIsNone(slots["linked"]["model"]["brier"])

    def test_reject_repeated_reversed_and_malformed_dates_and_annual_prior_changes(self):
        first = arm(("A", .5, "rise"))
        later = arm(("A", .6, "rise"), prior=.3)
        for day in (DAY, DAY - timedelta(days=1), datetime(2026, 1, 1), "2026-01-01"):
            with self.subTest(day=day), self.assertRaises(ValueError):
                summarize([(DAY, first, first), (day, first, first)])
        with self.assertRaises(ValueError):
            summarize([(DAY, first, first), (DAY + timedelta(days=1), first, later)])
        for invalid in (None, [DAY], [(DAY, None, {})], [(DAY, {"00A": first["XTKS:00A"]}, {})]):
            with self.assertRaises(ValueError):
                summarize(invalid)
