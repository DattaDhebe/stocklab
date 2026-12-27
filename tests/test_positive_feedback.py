"""Fictional paired probabilities, cost cases and chronological label releases."""

import json
import unittest
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import _day, load_evidence
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.horizon_recovery import Recovery
from stock_pick_lab.positive_metrics import PairedSales
from tests.test_horizon_walk import FORECAST, SALE, VIEW

POSITIVE = dict(FORECAST, profit_probability=.6, profit_probability_exact="0.6",
                sale_rise_probability=.7, sale_rise_probability_exact="0.7", judgment="kept")
LOSS = dict(SALE, gross_return=-.02, net_return=-.03, net_pnl=-3, win=False, sale_rise=False)
MISS = {"status": "unresolved"}
REFUSAL = {"status": "unfilled"}


def models():
    original = {"gross": Decimal(".05"), "sale_rise": Decimal(".6"), "profit": Decimal(".5"), "judgment": "kept"}
    return {"original": original, "refit": original.copy(),
            "feedback": dict(original, profit=Decimal(".49999999999999999999999"), judgment="below_prior")}


class PairedTests(unittest.TestCase):
    def test_same_sales_negative_control_and_unknown_bounds(self):
        audit = PairedSales()
        with localcontext() as ctx:
            ctx.prec = 2
            ctx.traps[Inexact] = True
            audit.add(models(), "completed", True, False, adjusted=True, net_pnl=Decimal("-.01"))
            audit.add(models(), "completed", False, False, adjusted=True, net_pnl=0)
            audit.add(None, "completed", True, True, net_pnl=300)
            for state in ("unfilled", "skipped", "unresolved"):
                audit.add(models(), state)
            report = audit.report()
        self.assertEqual(report["raw_statuses"]["completed"], 3)
        self.assertEqual(report["completed"], 2)
        self.assertEqual(report["abstained"], 1)
        self.assertEqual(report["net_pnl"], -.01)
        self.assertEqual(report["wins"], 0)
        self.assertEqual(report["sale_rises"], 1)
        self.assertEqual(report["models"]["feedback"]["profit"]["correct"], 2)
        self.assertEqual(report["models"]["refit"]["profit"]["correct"], 0)
        self.assertEqual(report["models"]["refit"]["profit"]["always_negative_accuracy_pct"], 100)
        self.assertEqual(report["models"]["original"]["sale_rise"]["always_negative_brier"], .5)
        delta = report["feedback_minus_refit"]
        self.assertTrue(delta["lower_profit_brier"])
        self.assertTrue(delta["no_higher_sale_rise_brier"])
        self.assertLess(delta["profit"]["observed"], 0)
        self.assertGreater(delta["profit"]["upper"], delta["profit"]["observed"])
        json.dumps(report, allow_nan=False)

    def test_no_sale_or_forecast_fabricated(self):
        audit = PairedSales()
        self.assertIsNone(audit.report()["models"]["refit"]["profit"]["brier"])
        self.assertIsNone(audit.report()["feedback_minus_refit"]["lower_profit_brier"])
        self.assertIsNone(audit.report()["net_pnl"])
        for status in ("unresolved", "skipped", "unfilled", "pending"):
            with self.assertRaises(ValueError):
                audit.add(models(), status, False, False, net_pnl=0)
        for invalid in ({}, dict(models(), feedback=None), dict(models(), extra="added"),
                        dict(models(), refit=dict(models()["refit"], profit=.6))):
            with self.assertRaises(ValueError):
                audit.add(invalid, "completed", False, False, net_pnl=0)
        with self.assertRaises(ValueError):
            audit.add(models(), "completed", True, True, net_pnl=0)
        self.assertEqual(audit.report()["completed"], 0)


class FeedbackTests(unittest.TestCase):
    def cohort(self, research, day, examples, *, horizon=15):
        research.begin(day)
        batch = []
        for rank, (frozen, normal, doubled) in enumerate(examples, 1):
            row = {"ticker": "XNAS:TEST" + str(rank), "issuer": str(rank)}
            both = dict(VIEW, normal=normal, doubled=doubled, benchmark={"normal": None, "doubled": None})
            entry = {"rank": rank, "forecast": frozen, "original": both}
            earlier = research.walk.project(.5, .5, frozen)
            refit = research.project(rank, row, .5, .5, frozen, earlier)
            batch.append((row, entry, earlier, refit))
        period = (day + timedelta(days=horizon),)
        for row, entry, earlier, refit in batch:
            research.observe(None, row, period, None, None, None, entry, earlier, refit)
        return research.feedback.projections()

    def test_strict_release_equal_date_mass_and_no_learning_from_adjusted_or_stressed_outcomes(self):
        research = Recovery(5, positive_feedback=True)
        other = (FORECAST, LOSS, SALE)
        positive = (POSITIVE, SALE, LOSS)
        for i in range(120):
            day = date(2021, 1, 1) + timedelta(days=i)
            rows = [positive if i < 24 else other, other, other]
            self.cohort(research, day, rows)
        # One date of weight despite two sales. The unresolved ordinary
        # outcome supplies no error even though its stressed sale completed.
        rows = [(POSITIVE, LOSS, SALE), (POSITIVE, LOSS, SALE), (POSITIVE, MISS, SALE)]
        warm = self.cohort(research, date(2021, 12, 17), rows)
        self.assertEqual(warm[0]["status"], "warmup_year")
        equal, = self.cohort(research, date(2022, 1, 1), [(POSITIVE, REFUSAL, SALE)])
        self.assertEqual(equal["status"], "insufficient_positive_dates")
        self.assertEqual(equal["training_dates"], 24)
        self.assertEqual(equal["models"]["refit"], equal["models"]["feedback"])
        first, rejected = self.cohort(research, date(2022, 1, 2), [positive, other])
        self.assertEqual(first["status"], "adjusted")
        self.assertEqual((first["training_sales"], first["training_dates"]), (26, 25))
        self.assertEqual(first["training_through"], "2022-01-01")
        self.assertAlmostEqual(first["offsets"]["profit"], (24 * .4 - .6) / 145)
        self.assertAlmostEqual(first["offsets"]["sale_rise"], (24 * .3 - .7) / 145)
        self.assertEqual(rejected["status"], "not_positive")
        self.assertEqual(rejected["models"]["refit"], rejected["models"]["feedback"])
        self.assertEqual(first["models"]["refit"]["gross"], first["models"]["feedback"]["gross"])
        base = first["models"]["refit"]["profit"]
        self.assertAlmostEqual(first["models"]["feedback"]["profit"], base + 9 / 145)
        due, = self.cohort(research, date(2022, 1, 17), [(POSITIVE, REFUSAL, SALE)])
        self.assertEqual(due["offsets"], first["offsets"])
        later, = self.cohort(research, date(2022, 1, 18), [(POSITIVE, MISS, LOSS)])
        self.assertAlmostEqual(later["offsets"]["profit"], (9 + 1 - base) / 146)
        self.assertEqual(later["training_dates"], 26)
        self.cohort(research, date(2023, 12, 30), [positive])
        self.cohort(research, date(2024, 1, 2), [(POSITIVE, LOSS, REFUSAL)])
        self.cohort(research, date(2025, 1, 2), [positive])
        result = research.feedback.report()
        self.assertEqual(result["main_years"], [2022, 2023])
        self.assertEqual(result["follow_up_year"], 2024)
        main = result["comparison"]["main"]
        matched = main["normal"]["annual_positive"]
        self.assertEqual(matched["completed"], 2)
        self.assertEqual(matched["adjusted"], 2)
        self.assertEqual((matched["unresolved"], matched["unfilled"]), (1, 2))
        self.assertTrue(matched["feedback_minus_refit"]["lower_profit_brier"])
        self.assertEqual(main["normal"]["all"]["completed"], 3)
        self.assertEqual(main["doubled"]["annual_positive"]["completed"], 5)
        follow = result["comparison"]["follow_up"]
        self.assertEqual(follow["normal"]["annual_positive"]["completed"], 1)
        self.assertFalse(follow["normal"]["annual_positive"]["feedback_minus_refit"]["lower_profit_brier"])
        self.assertIsNone(follow["doubled"]["annual_positive"]["feedback_minus_refit"]["lower_profit_brier"])
        self.assertEqual(follow, result["comparison"]["by_signal_year"]["2024"])
        self.assertFalse(result["automatic_promotion"] or result["verified_accuracy"])
        json.dumps(result, allow_nan=False)

    def test_original_exact_positive_gate_and_score_support_are_independent(self):
        research = Recovery(0, positive_feedback=True)
        on_edge = dict(POSITIVE, profit_probability=.5, profit_probability_exact="0.5",
                       sale_rise_probability=.5, sale_rise_probability_exact="0.5")
        below = dict(on_edge, sale_rise_probability_exact="0.499999999999999999999",
                     profit_probability=.48, profit_probability_exact="0.48", judgment="below_half")
        invalid = dict(on_edge, profit_probability_exact="0.500000000000000000001",
                       judgment="profit_above_sale_rise")
        for i in range(25):
            rows = self.cohort(research, date(2021, 1, 1) + timedelta(days=i),
                               [(f, SALE, LOSS) for f in (on_edge, below, invalid)], horizon=90)
            self.assertEqual([r["annual_positive"] for r in rows], [True, False, False])
        current, abstain = self.cohort(research, date(2022, 1, 1),
                                       [(POSITIVE, SALE, LOSS), ({"judgment": "abstained"}, LOSS, SALE)], horizon=90)
        self.assertEqual(current["training_dates"], 25)
        self.assertEqual(current["status"], "insufficient_history")
        self.assertEqual(current["models"]["feedback"], current["models"]["refit"])
        self.assertIsNone(abstain["models"])
        self.assertEqual(abstain["status"], "abstained")
        report = research.feedback.report()
        self.assertFalse(report["details"] or report["last_projections"])
        self.assertEqual(report["comparison"]["normal"]["all"]["completed_without_model"], 1)

    def test_outside_calendar_drops_preceding_pending_projection(self):
        from stock_pick_lab.horizon_replay import _observe, _Period

        audit = _Period(15, 5, recover_sales=True, feedback_year=2021)
        batch = {}
        panel = SimpleNamespace(sessions=(date(2021, 6, 1), date(2021, 6, 2)))
        history = SimpleNamespace(_schedule=(0, 1), _prior=.5, horizon_calendar_sessions=16)
        candidate = {"ticker": "XNAS:SIM", "issuer": "ABC"}
        projection = SimpleNamespace(probability=.55, horizons={"swing": POSITIVE})
        ranked = [(1, candidate, projection, None)]
        audit.begin(panel.sessions[0])
        _observe(panel, 0, "swing", audit, ranked, None, history, batch, None)
        previous, = audit.recovery.feedback.projections()
        self.assertEqual(previous["signal_date"], "2021-06-01")
        self.assertEqual(set(batch[0][0]["feedback_models"]), {"original", "refit", "feedback"})
        self.assertIsNone(batch[0][0]["isolated"])
        audit.begin(panel.sessions[1])
        _observe(panel, 1, "swing", audit, ranked, None, history, batch, None)
        self.assertIsNone(batch[1])
        self.assertEqual(audit.recovery.feedback.projections(), [])
        self.assertEqual(audit.recovery.feedback.report()["last_projections"], [])

    def test_optional_replay_retains_every_control_and_indexes_only_original_projections(self):
        from stock_pick_lab.horizon_replay import replay_horizons

        class Index:
            def __init__(self):
                self.rows = {}

            def record(self, name, day, items):
                self.rows[name, day] = items

        with TemporaryDirectory() as folder:
            args = ["demo", "--format", "interrupted", "--market", "us", "--output", str(Path(folder) / "example")]
            demo = run(parser().parse_args(args))
            market = load_evidence(demo["evidence"], _day(demo["as_of"])).market(selector="full")
            book = Path(demo["book"])
            history = load_forecast_history(market, book, demo["study_id"])
            before = {p: p.read_bytes() for p in book.iterdir()}
            base = market.at(history.planned_indexes[0] - 1).market(selector="full")
            empty = load_forecast_history(base, book, demo["study_id"])
            initial = replay_horizons(base, empty, positive_feedback=True)
            self.assertEqual(initial["feedback_review"]["warmup_year"], _day(demo["first_signal"]).year)
            self.assertEqual(initial["swing"]["positive_feedback"]["projected"], 0)
            options = {"retry_after_receipt": True, "rsi_momentum": True, "peer_momentum": True, "detail_limit": 0}
            with self.assertRaises(ValueError):
                replay_horizons(market, history, positive_feedback=1)
            control = replay_horizons(market, history, **options)
            index = Index()
            result = replay_horizons(market, history, positive_feedback=True, _feedback_index=index, **options)
            self.assertEqual(before, {p: p.read_bytes() for p in book.iterdir()})
        self.assertNotEqual(result["evidence_id"], control["evidence_id"])
        self.assertEqual(result["reservation_set_id"], control["reservation_set_id"])
        self.assertIn("feedback_review", result)
        for name in ("swing", "positional"):
            self.assertEqual(control[name], {k: v for k, v in result[name].items() if k != "positive_feedback"})
            audit = result[name]["positive_feedback"]
            self.assertFalse(audit["last_projections"] or audit["details"])
            self.assertEqual(audit["comparison"]["interrupted"], result[name]["recovery"]["comparison"]["interrupted"])
            projections = [p for (n, day), batch in index.rows.items() if name == n for p in batch]
            self.assertEqual(len(projections), audit["projected"])
            self.assertEqual(projections[-1]["signal_date"], demo["last_signal"])
            self.assertEqual(projections[-1]["models"]["refit"], projections[-1]["models"]["feedback"])
            for cost in ("normal", "doubled"):
                sample = audit["comparison"][cost]["all"]
                original = result[name]["recovery"]["comparison"][cost]["expanded"]
                self.assertEqual(sample["raw_statuses"], original["raw_statuses"])
                self.assertEqual(sample["completed"], original["completed"])
                self.assertEqual(sample["models"]["refit"]["profit"]["brier"],
                                 original["models"]["refit"]["profit"]["brier"])
