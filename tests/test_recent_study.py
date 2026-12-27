"""Compare date weighting with the same historical offers and locked controls."""

import json
import unittest
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.horizon_walk import WalkForward
from stock_pick_lab.recency import check_vote, funded_sales
from stock_pick_lab.training_spacing import TrainingSpacing
from tests.test_deviation_metrics import settled
from tests.test_deviation_review import PLAN, _report
from tests.test_horizon_walk import SALE, VIEW
from tests.test_positive_feedback import LOSS, MISS, POSITIVE
from tests.test_spacing_metrics import offer


def day(study, walk, start, i, offers):
    signal = start + timedelta(days=i)
    end = signal + timedelta(days=15)
    study.begin(signal)
    walk.begin(signal)
    records = []
    for rank, (issuer, sale) in enumerate(offers, 1):
        row = {"issuer": issuer, "ticker": f"XLON:S{i}.{rank}"}
        control = walk.project(.55, .55, POSITIVE)
        study.project(rank, row, POSITIVE, control, end)
        result = dict(VIEW, normal=sale, doubled=LOSS)
        records.append((rank, control, result))
    for rank, control, result in records:
        walk.record(control, end, result)
        study.observe(rank, end, result, False)


def sample():
    data = json.dumps(_report()).replace("forecast_deviation", "recency")
    return json.loads(data.replace("deviation", "recent").replace("refit", "spaced"))


class RecentStudyTests(unittest.TestCase):
    def test_releases_prior_to_signal_only_and_repricing_cannot_change_gross(self):
        study, walk = TrainingSpacing(3, 2022, recency=True), WalkForward()
        start = date(2022, 1, 1)
        for i in range(120):
            # Many old wins, then recent losses. Equal calendar dates have the same weight
            # in the control even when only one of the day's offers could be filled.
            ix = i if i < 90 else i + 1080
            names = [(f"issuer_{i}_{j}", SALE if i < 90 else LOSS) for j in range(3 if i < 90 else 1)]
            day(study, walk, start, ix, names)
        day(study, walk, start, 1214, [("next", SALE)])
        day(study, walk, start, 1215, [("next", LOSS)])
        recent = study.recent.report()
        control = study.report()
        self.assertEqual(recent["training"]["released_sales"], 300)
        self.assertEqual(recent["training"]["released_dates"], 120)
        self.assertLess(recent["training"]["effective_dates"], 100)
        previous, current = recent["details"][-2:]
        self.assertEqual(previous["training_dates"], 119)
        self.assertEqual(previous["models"]["recent"], previous["models"]["spaced"])
        self.assertEqual(current["status"], "adjusted")
        self.assertEqual(current["training_through"], str(start + timedelta(days=1214)))
        self.assertFalse(current["training_reserved"])
        self.assertEqual(control["training"]["first_spaced"], recent["training"]["first_adjusted"])
        self.assertEqual(current["models"]["spaced"], control["details"][-1]["models"]["spaced"])
        self.assertAlmostEqual(current["models"]["spaced"]["profit"], .675)
        self.assertLess(current["models"]["recent"]["profit"], .5)
        self.assertEqual(current["models"]["recent"]["gross"], current["models"]["spaced"]["gross"])
        all_sales = recent["comparison"]["overall"]["normal"]["all"]
        self.assertEqual((all_sales["completed"], all_sales["adjusted"]), (302, 1))
        self.assertTrue(all_sales["recent_minus_spaced"]["lower_profit_brier"])
        vote = study.funding(1)
        self.assertNotEqual(vote["spaced"], vote["recent"])
        self.assertEqual(vote["spaced"], "kept")
        self.assertFalse(recent["automatic_promotion"] or recent["verified_accuracy"])
        json.dumps(recent, allow_nan=False)

    def test_unknown_and_repeated_names_never_enter_the_residuals(self):
        study, walk = TrainingSpacing(2, 2021, recency=True), WalkForward()
        start = date(2021, 6, 1)
        day(study, walk, start, 0, [("X", MISS), ("X", SALE)])
        day(study, walk, start, 15, [("X", SALE)])
        day(study, walk, start, 31, [("X", LOSS)])
        day(study, walk, start, 47, [("Y", LOSS)])
        report = study.recent.report()
        self.assertEqual(report["training"]["released_sales"], 1)
        self.assertEqual(report["training"]["effective_dates"], 1)
        self.assertIsNone(report["training"]["first_adjusted"])
        self.assertEqual(report["comparison"]["overall"]["normal"]["all"]["unresolved"], 1)
        self.assertEqual(report["comparison"]["overall"]["doubled"]["all"]["completed"], 5)
        study.begin(start + timedelta(days=63))
        released = study.recent.report()["training"]
        self.assertEqual(released["released_dates"], 2)
        self.assertGreater(released["effective_dates"], 1)

    def test_fixed_checks_compare_spaced_only_and_idle_fails(self):
        from stock_pick_lab.feedback_review import recency_review
        example = sample()
        self.assertEqual(recency_review(example, schedule=PLAN)["passed"], 12)
        first, _, last = example["funded"]["scenarios"]
        first["recent_vs_refit"] = first["recent_vs_spaced"]
        del first["recent_vs_spaced"]
        last["recent"]["sales"]["completed"] = 0
        check = recency_review(example, schedule=PLAN)
        self.assertFalse(check["checks"]["follow_up_positive_net"])
        self.assertEqual(check["unknown"], 4)
        self.assertEqual(check["failed"], 1)
        self.assertEqual(check["status"], "failed")
        self.assertFalse(check["verified_accuracy"] or check["automatic_promotion"])
        last["spaced"]["sales"]["completed"] = 0
        idle = recency_review(example, schedule=PLAN)
        self.assertIs(idle["checks"]["follow_up_positive_net"], False)
        last["recent"]["complete"] = False
        self.assertIsNone(recency_review(example, schedule=PLAN)["checks"]["follow_up_positive_net"])

    def test_both_predictions_use_each_accounts_own_purchases(self):
        raw = offer()
        pair = {k: raw["spacing_models"][k] for k in ("prior", "original", "spaced")}
        pair["recent"] = dict(pair["spaced"], profit=Decimal(".75"))
        row = dict(raw, recency_models=pair, recent="kept")
        offers = {("2025-02-03", "XTKS:001", "DELTA"): row}
        accounts = {"recent": SimpleNamespace(sales=[settled("3")]),
                    "spaced": SimpleNamespace(sales=[settled("-2")])}
        results = funded_sales(offers, accounts)
        self.assertAlmostEqual(results["recent"]["recent_minus_spaced"]["profit"]["observed"], -.1875)
        self.assertAlmostEqual(results["spaced"]["recent_minus_spaced"]["profit"]["observed"], .3125)
        for key in ("spaced", "original", "recent"):
            changed = deepcopy(row)
            changed["recency_models"][key] = dict(pair[key], gross=Decimal(".2"))
            with self.assertRaises(ValueError):
                check_vote(changed)
        with self.assertRaises(ValueError):
            check_vote(dict(row, recent="below_half"))
        inactive = offer(False)
        pair = {k: inactive["spacing_models"][k] for k in ("prior", "original", "spaced")}
        with self.assertRaises(ValueError):
            check_vote(dict(inactive, recency_models=dict(pair, recent=row["recency_models"]["recent"]),
                            recent="kept"))

    def test_frozen_replay_hidden_details_and_complete_funded_accounts(self):
        def cli(*args):
            return run(parser().parse_args(list(args)))

        with TemporaryDirectory() as tmp:
            d = cli("demo", "--market", "us", "--format", "horizon-replay",
                    "--compress", "--output", str(Path(tmp) / "study"))
            args = ("--evidence", d["evidence"], "--selector", "full", "--as-of", d["as_of"],
                    "--book", d["book"], "--study-id", d["study_id"])
            with self.assertRaisesRegex(ValueError, "horizon-replay"):
                cli("serve", *args, "--recency")
            base = ("replay-horizons", *args, "--funded-horizons", "--stop-correction")
            original = cli(*base)
            after = cli(*base, "--recency")
            hidden = cli(*base, "--recency", "--detail-limit", "0")
        self.assertNotIn("recency_review", original)
        self.assertEqual(original["reservation_set_id"], after["reservation_set_id"])
        self.assertNotEqual(after["evidence_id"], original["evidence_id"])
        self.assertEqual(after["evidence_id"], hidden["evidence_id"])
        self.assertEqual(after["recency_review"]["unknown"], 12)
        self.assertEqual(after["recency_review"], hidden["recency_review"])
        for name in ("swing", "positional"):
            for control in ("training_spacing", "gross_correction", "stop_correction"):
                self.assertEqual(original[name][control], after[name][control])
            self.assertTrue(after[name]["recency"]["details"])
            self.assertEqual(hidden[name]["recency"]["details"], [])
        for a, b in zip(original["funded"]["scenarios"], after["funded"]["scenarios"], strict=True):
            for key in ("original", "confirmed", "spaced", "stop_fit", "spacing_matches", "stop_matches"):
                self.assertEqual(a[key], b[key])
            self.assertEqual(b["recent"]["sales"], b["spaced"]["sales"])
            self.assertEqual(b["recent_vs_spaced"]["return_change_pp"], 0)
            for method in ("spaced", "recent"):
                self.assertEqual(b["recency_matches"][method]["completed"], b[method]["sales"]["completed"])
        json.dumps(after, allow_nan=False)
