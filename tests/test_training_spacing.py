"""Separate admission to the training sample from the population that is evaluated."""

import json
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.feedback_review import spacing_review
from stock_pick_lab.horizon_walk import WalkForward
from stock_pick_lab.spacing_metrics import check_vote
from stock_pick_lab.training_spacing import TrainingSpacing
from tests.test_deviation_review import PLAN, _report
from tests.test_horizon_walk import SALE, VIEW
from tests.test_positive_feedback import LOSS, MISS, POSITIVE, REFUSAL


class TrainingSpacingTests(unittest.TestCase):
    def setUp(self):
        self.start = date(2024, 10, 1)
        self.control = WalkForward()
        self.study = TrainingSpacing(10, 2024)

    def batch(self, i, offers):
        day = self.start + timedelta(days=i)
        end = day + timedelta(days=15)
        self.control.begin(day)
        self.study.begin(day)
        pending = []
        for rank, (issuer, normal) in enumerate(offers, 1):
            row = {"ticker": f"XTKS:T{i}.{rank}", "issuer": issuer}
            control = self.control.project(.55, .55, POSITIVE)
            self.study.project(rank, row, POSITIVE, control, end)
            vote = self.study.funding(rank)
            check_vote(dict(vote, original="kept", refit=control.models["score"]["judgment"]))
            pending.append((rank, control, dict(VIEW, normal=normal, doubled=LOSS)))
        for rank, control, result in pending:
            self.control.record(control, end, result)
            self.study.observe(rank, end, result, False)

    def test_first_window_includes_terminal_across_ticker_changes_and_unfilled_offers(self):
        for first in (SALE, REFUSAL, MISS, LOSS):
            with self.subTest(first=first):
                self.setUp()
                self.batch(0, [("A", first), ("A", SALE), ("B", SALE)])
                self.batch(15, [("A", SALE)])
                self.batch(16, [("A", LOSS)])
                report = self.study.report()
                rows = report["details"]
                self.assertEqual([r["training_reserved"] for r in rows], [True, False, True, False, True])
                self.assertEqual(rows[3]["training_sales"], 0)
                self.assertEqual(rows[4]["training_sales"], 1 + int(first["status"] == "completed"))
                self.assertEqual(rows[4]["training_dates"], 1)
                self.assertEqual(rows[4]["training_through"], str(self.start + timedelta(days=15)))
                self.assertEqual(report["training"]["skipped_repeats"], 2)
                self.assertEqual(report["training"]["dates_without_training_sale"], 1)
                self.assertEqual(report["training"]["awaiting_release"], 1)
                self.assertEqual(report["comparison"]["overall"]["normal"]["all"]["offers"], 5)
                self.assertEqual(report["comparison"]["overall"]["doubled"]["all"]["completed"], 5)
                self.assertFalse(report["automatic_promotion"])

    def test_weight_one_per_date_release_at_120_dates_and_preserve_gross_estimate(self):
        # First 100 dates contribute three labels each. Twenty later dates
        # with one loss each must carry the same weight per date as the triples.
        for i in range(100):
            self.batch(i, [(str(i * 3 + j), SALE) for j in range(3)])
        for i in range(100, 120):
            self.batch(i, [(str(300 + i), LOSS)])
        self.batch(134, [("NEXT", SALE)])
        self.batch(135, [("NEXT", SALE)])
        data = self.study.report()
        a, b = data["details"][-2:]
        self.assertEqual((a["training_dates"], a["training_sales"], a["status"]),
                         (119, 319, "insufficient_history"))
        self.assertEqual((b["training_dates"], b["training_sales"], b["status"]), (120, 320, "adjusted"))
        self.assertEqual(b["models"]["delayed"], b["models"]["refit"])
        self.assertAlmostEqual(b["models"]["spaced"]["profit"], .6 + (100 * .4 - 20 * .6) / 240)
        self.assertEqual(b["models"]["spaced"]["gross"], b["models"]["refit"]["gross"])
        self.assertFalse(b["training_reserved"])
        self.assertEqual(data["training"]["first_spaced"], b["signal_date"])

    def test_earlier_control_activation_remains_separate_from_issuer_spacing(self):
        for i in range(136):
            self.batch(i, [("A", LOSS), ("B", LOSS), ("C", LOSS)])
        end = self.study.report()
        item = end["details"][-1]
        self.assertEqual((item["refit_status"], item["status"]), ("adjusted", "insufficient_history"))
        self.assertLess(item["models"]["refit"]["profit"], .45)
        for name in ("spaced", "delayed"):
            model = item["models"][name]
            self.assertEqual(model["profit"], .6)
            self.assertEqual(model["gross"], item["models"]["refit"]["gross"])
        self.assertIsNotNone(end["training"]["first_refit"])
        self.assertIsNone(end["training"]["first_spaced"])
        self.assertEqual(end["training"]["reserved"], 27)

    def test_wrong_end_repeated_rank_and_out_of_order_offer_refused(self):
        self.batch(0, [("A", SALE)])
        day = self.start + timedelta(days=1)
        self.control.begin(day)
        self.study.begin(day)
        row = {"ticker": "XNAS:X", "issuer": "A"}
        decision = self.control.project(.55, .55, POSITIVE)
        end = day + timedelta(days=15)
        with self.assertRaises(ValueError):
            self.study.project(1, row, POSITIVE, decision, day)
        self.study.project(1, row, POSITIVE, decision, end)
        with self.assertRaises(ValueError):
            self.study.project(1, row, POSITIVE, decision, end)
        with self.assertRaises(ValueError):
            self.study.observe(1, end + timedelta(days=1), VIEW, False)
        self.study.observe(1, end, VIEW, False)
        with self.assertRaises(ValueError):
            self.study.project(2, row, POSITIVE, decision, end)
        with self.assertRaises(ValueError):
            self.study.observe(1, end, VIEW, False)

    def test_cli_frozen_forecasts_same_accounts_for_all_inactive_corrections(self):
        def cli(*args):
            return run(parser().parse_args(list(args)))

        with TemporaryDirectory() as tmp:
            d = cli("demo", "--format", "horizon-replay", "--market", "us",
                    "--compress", "--output", str(Path(tmp) / "trial"))
            args = ("--evidence", d["evidence"], "--selector", "full", "--as-of", d["as_of"],
                    "--book", d["book"], "--study-id", d["study_id"])
            with self.assertRaisesRegex(ValueError, "horizon-replay"):
                cli("serve", *args, "--training-spacing")
            args = ("replay-horizons", *args, "--forecast-deviation", "--funded-horizons")
            before = cli(*args)
            after = cli(*args, "--training-spacing")
            hidden = cli(*args, "--training-spacing", "--detail-limit", "0")
            self.assertEqual(after["reservation_set_id"], before["reservation_set_id"])
            self.assertNotEqual(after["evidence_id"], before["evidence_id"])
            self.assertEqual(after["evidence_id"], hidden["evidence_id"])
            self.assertEqual(after["spacing_review"]["status"], "insufficient_evidence")
            self.assertEqual(after["spacing_review"]["unknown"], 12)
            for name in ("swing", "positional"):
                self.assertEqual(hidden[name]["training_spacing"]["details"], [])
                self.assertEqual(before[name]["forecast_deviation"], after[name]["forecast_deviation"])
                self.assertEqual(before[name]["recovery"], after[name]["recovery"])
            for a, b in zip(before["funded"]["scenarios"], after["funded"]["scenarios"], strict=True):
                for key in ("original", "confirmed", "deviation", "deviation_matches", "refit"):
                    self.assertEqual(a[key], b[key])
                for account in ("refit", "delayed", "spaced"):
                    self.assertEqual(b[account]["sales"], b["refit"]["sales"])
                    self.assertEqual(b["spacing_matches"][account]["completed"], b[account]["sales"]["completed"])
                self.assertEqual(Decimal(b["spacing_attribution"]["spaced_minus_refit"]), 0)
            json.dumps(after, allow_nan=False)

    def test_delayed_control_cannot_rescue_failed_spaced_scenario_or_missing_support(self):
        original = json.dumps(_report()).replace("forecast_deviation", "training_spacing")
        report = json.loads(original.replace("deviation", "spaced"))
        cases = report["funded"]["scenarios"]
        self.assertEqual(spacing_review(report, schedule=PLAN)["passed"], 12)
        cases[0]["delayed_vs_refit"] = {"checks": {"higher_net": True}}
        cases[0]["spaced_vs_refit"]["checks"]["higher_net"] = False
        failed = spacing_review(report, schedule=PLAN)
        self.assertEqual(failed["failed"], 1)
        self.assertFalse(failed["checks"]["higher_positive_net"])
        cases[2]["spaced"]["sales"]["completed"] = 0
        partial = spacing_review(report, schedule=PLAN)
        self.assertEqual(partial["unknown"], 1)
        self.assertEqual(partial["status"], "failed")
        report["missed_dates"] = [str(PLAN[0])]
        gap = spacing_review(report, schedule=PLAN)
        self.assertEqual((gap["failed"], gap["unknown"]), (1, 11))
        self.assertFalse(gap["verified_accuracy"] or gap["automatic_promotion"] or gap["trading_authority"])
