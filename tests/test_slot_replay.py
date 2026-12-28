"""A second and third shortlist before financing using only the archived model."""

import json
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run


def cli(*args):
    with redirect_stderr(StringIO()):
        return run(parser().parse_args(list(args)))


def arguments(folder, market="us"):
    demo = cli("demo", "--market", market, "--output", str(folder / "data"), "--format", "slot-replay")
    return ["--book", demo["book"], "--study-id", demo["study_id"], "--selector", "full",
            "--as-of", demo["as_of"], "--evidence", demo["evidence"]]


class SlotReplayTests(unittest.TestCase):
    def test_no_funded_shortcut(self):
        with TemporaryDirectory() as tmp:
            args = arguments(Path(tmp))
            with self.assertRaisesRegex(ValueError, "funded"):
                cli("replay-horizons", *args, "--slot-study")

    def test_independent_cash_and_no_refill(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            chart = root / "order.stocklab.html"
            cmd = ["replay-horizons", *arguments(root), "--funded-horizons", "--order-review"]
            base = cli(*cmd)
            study = cli(*cmd, "--slot-study", "--order-dashboard", str(chart))
            hidden = cli(*cmd, "--slot-study", "--detail-limit", "0")
            self.assertIn("Before the first three", chart.read_text(encoding="utf-8"))
        json.dumps(study, allow_nan=False)
        self.assertNotIn("slot_review", base)
        self.assertNotEqual(study["evidence_id"], base["evidence_id"])
        stress = study["slot_review"]["stress_screen"]
        self.assertFalse(stress["training_allowed"] or stress["purchase_probability_used"])
        self.assertEqual(stress["swing"]["cohorts"]["all"]["positive"], 33)
        self.assertEqual(stress["swing"]["cohorts"]["all"]["normal"], 24)
        self.assertEqual(study["slot_review"], hidden["slot_review"])
        self.assertNotIn("details", stress["swing"])
        self.assertTrue(study["funded"]["stress_examples"]["swing"]["details"])
        self.assertEqual(hidden["funded"]["stress_examples"]["swing"], {"details": [], "omitted": 33})
        for full, brief in zip(study["funded"]["scenarios"], hidden["funded"]["scenarios"], strict=True):
            experiment = full["slot_stress"]
            self.assertEqual(experiment["digest"], brief["slot_stress"]["digest"])
            self.assertFalse(experiment["training_allowed"])
            self.assertEqual(experiment["charged_costs"], full["costs"])
            self.assertEqual(experiment["hurdle_costs"], "doubled")
            for method in ("guarded", "rescreened", "ranked"):
                account = experiment["accounts"][method]
                orders = experiment["orders"][method]
                mark = experiment["marks"][method + "_vs_affordable"]
                self.assertTrue(account["complete"] and mark["settled"])
                self.assertEqual(orders["considered"], account["considered"])
                self.assertEqual(orders["reserved"], account["reserved"])
                self.assertEqual(orders["completed"], account["sales"]["completed"])
                self.assertFalse(brief["slot_stress"]["orders"][method]["details"])
                self.assertAlmostEqual(float(mark["equity_change"]),
                                       account["ending_cash"] - full["affordable"]["ending_cash"])
            self.assertEqual(experiment["accounts"]["guarded"]["considered"], full["affordable"]["considered"])
        self.assertEqual(study["funded"]["comparison_id"], hidden["funded"]["comparison_id"])
        costs = study["slot_review"]["cost_comparisons"]
        self.assertEqual(costs, hidden["slot_review"]["cost_comparisons"])
        self.assertFalse(costs["training_allowed"])
        self.assertEqual(len(costs["settings"]), 2)
        for row in costs["settings"]:
            common = row["common"]
            self.assertTrue(common["settled"])
            self.assertEqual(common["date"], row["due"])
            for cost in ("normal", "doubled"):
                case, = [s for s in study["funded"]["scenarios"]
                         if s["costs"] == cost and s["horizon"] == row["horizon"]]
                for name, account in common["accounts"].items():
                    self.assertEqual(account[cost]["completed"], case[name]["sales"]["completed"])
                    self.assertEqual(account[cost]["open"], 0)
                for pair, comparison in common["comparisons"].items():
                    self.assertEqual(comparison[cost + "_change"], case["slot_marks"][pair]["equity_change"])
                    tail = row["extensions"][cost][pair]
                    self.assertEqual((tail["extra_sessions"], tail["later_change"]), (0, "0"))
        swing, = [r for r in costs["settings"] if r["horizon"] == "swing"]
        self.assertGreater(swing["common"]["accounts"]["affordable"]["added"]["purchases"], 0)
        marks = study["slot_review"]["mark_comparisons"]
        self.assertEqual(marks, hidden["slot_review"]["mark_comparisons"])
        self.assertFalse(marks["training_allowed"])
        self.assertEqual(len(marks["groups"]), 12)
        for group in marks["groups"]:
            self.assertEqual(group["cohort"], "all")
            self.assertEqual(group["settings"], 1)
            self.assertEqual(sum(group["settled"].values()) + sum(group["partial"].values())
                             + group["unavailable"], group["settings"])
        self.assertFalse(study["verified_accuracy"])
        self.assertEqual(study["slot_review"]["swing"]["status"], "insufficient_evidence")
        self.assertFalse(hidden["funded"]["slot_screen"]["swing"]["details"])
        for horizon in ("swing", "positional"):
            screen = study["funded"]["slot_screen"][horizon]
            self.assertEqual(screen["choices"], hidden["funded"]["slot_screen"][horizon]["choices"])
            counts = screen["choices"]["all"]
            self.assertEqual((counts["dates"], counts["eligible"]), (screen["dates"], screen["feasible"]))
            self.assertIn("gain_rank", screen["details"][0])
        for case, control in zip(study["funded"]["scenarios"], base["funded"]["scenarios"], strict=True):
            for key in ("original", "confirmed", "difference", "last_common_close"):
                self.assertEqual(case[key], control[key])
            for name in ("original", "qualified", "affordable"):
                metrics = case["slot_sales"][name]
                self.assertEqual(case[name]["considered"], metrics["offers"])
                self.assertLessEqual(metrics["offers"], 3 * case["planned_dates"])
                self.assertEqual(metrics["completed"], case[name]["sales"]["completed"])
                self.assertTrue(case["order_review"][name]["reconciled"])
            bridge = case["slot_purchases"]["affordable_vs_original"]
            self.assertEqual(bridge["shared"] + bridge["added"], case["slot_sales"]["affordable"]["purchases"])
            self.assertEqual(bridge["shared"] + bridge["omitted"], case["slot_sales"]["original"]["purchases"])
            if case["horizon"] == "swing":
                self.assertGreater(case["slot_sales"]["affordable"]["below_top_three"]["offers"], 0)
                self.assertTrue(case["affordable"]["complete"])
                self.assertIsNotNone(case["affordable_vs_qualified"])
                # A feasible preliminary proposal can still fail in a shared
                # account. Different sizing can even change who gets filled.
                self.assertEqual(case["slot_sales"]["affordable"]["below_top_three"]["completed"],
                                 0 if case["costs"] == "normal" else 1)
            else:
                self.assertEqual(case["affordable"]["considered"], 0)
                self.assertIsNone(case["affordable_vs_original"]["checks"]["no_higher_drawdown"])
        for plain, stress in zip(study["funded"]["scenarios"][::2], study["funded"]["scenarios"][1::2], strict=True):
            for arm in ("qualified", "affordable"):
                self.assertEqual(plain[arm]["considered"], stress[arm]["considered"])

    def test_pending_purchases_and_check_denominators_are_explicit(self):
        with TemporaryDirectory() as tmp:
            args = arguments(Path(tmp), "uk")
            study = cli("replay-horizons", *args, "--slot-study", "--funded-horizons")
        case = study["funded"]["scenarios"][0]
        sales = case["slot_sales"]["original"]
        self.assertEqual((sales["purchases"], sales["completed"], sales["open_positions"]), (4, 1, 3))
        self.assertGreater(float(sales["open_entry_cost"]), 0)
        self.assertIsNone(case["affordable_vs_original"])
        self.assertFalse(case["slot_purchases"]["affordable_vs_original"]["settled"])
        self.assertEqual(study["slot_review"]["swing"]["unknown"], 10)

    def test_cohort_review_separates_idle_and_incomplete_accounts(self):
        with TemporaryDirectory() as tmp:
            args = arguments(Path(tmp), "india")
            result = cli("replay-horizons", *args, "--slot-study", "--funded-horizons", "--split-on", "2025-08-25")
        review = result["slot_review"]
        self.assertEqual(len(review["mark_comparisons"]["groups"]), 24)
        settings = review["cost_comparisons"]["settings"]
        self.assertEqual({(s["cohort"], s["horizon"]) for s in settings},
                         {(c, h) for c in ("earlier", "later") for h in ("swing", "positional")})
        for horizon in ("swing", "positional"):
            screen = result["funded"]["slot_screen"][horizon]
            self.assertEqual(set(screen["choices"]), {"earlier", "later"})
            self.assertEqual(sum(c["eligible"] for c in screen["choices"].values()), screen["feasible"])
            self.assertEqual(sum(c["dates"] for c in screen["choices"].values()), screen["dates"])
            for case in result["funded"]["scenarios"]:
                if case["horizon"] == horizon:
                    self.assertEqual(screen["choices"][case["cohort"]]["dates"], case["planned_dates"])
        primary = review["swing"]
        self.assertEqual(primary["passed"] + primary["failed"] + primary["unknown"], 10)
        self.assertEqual(review["positional"]["unknown"], 10)
        self.assertEqual(review["positional"]["accounts"]["earlier_normal"]["reason"], "idle_account")
        self.assertIn("higher_net_vs_qualified", primary["checks"])
        self.assertIn("no_higher_drawdown_vs_original", primary["checks"])
        self.assertFalse(review["verified_accuracy"])
