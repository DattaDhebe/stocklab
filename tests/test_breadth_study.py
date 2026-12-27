"""Historical breadth correction and release timing on fictional data."""

import json
import unittest
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.horizon_walk import WalkForward
from stock_pick_lab.training_spacing import TrainingSpacing
from stock_pick_lab.validation import _digest
from tests.test_deviation_review import PLAN, _report
from tests.test_horizon_walk import SALE, VIEW
from tests.test_positive_feedback import LOSS, MISS, POSITIVE


def cli(*args):
    return run(parser().parse_args(list(args)))


def line(signal, fast, slow):
    previous = str(signal - timedelta(days=1))
    gap = fast - slow
    data = {
        "kind": "prior-breadth-gap-v1", "signal_date": str(signal), "as_of": previous,
        "cutoff": previous + "T21:01:00+00:00", "exchange": "XNAS", "timezone": "America/New_York",
        "calendar_id": "CAL", "lookback": 253, "input_id": _digest(previous), "synthetic": True,
        "population": 100, "measured": 100, "above_sma50": fast, "above_sma200": slow, "excluded": {},
        "gap_pp": float(gap), "feature": max(-4., min(4., gap / 10)),
    }
    return dict(data, digest=_digest(data))


def advance(study, walk, day, strong, offers):
    row = line(day, 70 if strong else 30, 50)
    study.begin(day, breadth=row)
    walk.begin(day)
    end = day + timedelta(days=15)
    observations = []
    for rank, (issuer, result) in enumerate(offers, 1):
        item = {"issuer": issuer, "ticker": f"XNAS:STOCK{rank}"}
        original = walk.project(.55, .55, POSITIVE)
        study.project(rank, item, POSITIVE, original, end)
        observations.append((rank, original, dict(VIEW, normal=result, doubled=LOSS)))
    for rank, original, results in observations:
        walk.record(original, end, results)
        study.observe(rank, end, results, False)
    return row


class BreadthStudyTests(unittest.TestCase):
    def test_a_changed_positive_label_cannot_override_exact_probabilities(self):
        from stock_pick_lab.breadth_study import check_vote
        from tests.test_spacing_metrics import offer

        row = offer()
        pair = {k: row["spacing_models"][k] for k in ("prior", "original", "spaced")}
        row.update(breadth="kept", breadth_digest=_digest("test"),
                   breadth_models=dict(pair, breadth=dict(pair["spaced"], sale_rise=Decimal(0), profit=Decimal(0))))
        with self.assertRaises(ValueError):
            check_vote(row)

    def test_prior_gap_is_attached_to_its_own_release_and_repeat_cannot_retrain(self):
        walk = WalkForward()
        study = TrainingSpacing(4, 2022, breadth_gap=True, recency=True)
        start = date(2022, 10, 1)
        for i in range(120):
            positive = i % 2 == 0
            offers = [(f"I{i}_{j}", SALE if positive else LOSS) for j in range(3 if i < 60 else 2)]
            advance(study, walk, start + timedelta(days=i), positive, offers)
        advance(study, walk, start + timedelta(days=134), False, [("repeat", MISS)])
        row = advance(study, walk, start + timedelta(days=135), True, [("repeat", LOSS)])
        advance(study, walk, start + timedelta(days=136), False, [("repeat", SALE)])
        report = study.breadth.report()
        self.assertEqual((report["training"]["released_sales"], report["training"]["released_dates"]), (300, 120))
        self.assertEqual(study.recent.report()["training"]["first_adjusted"], report["training"]["first_adjusted"])
        early, up, down = report["details"][-3:]
        self.assertEqual(early["training_dates"], 119)
        self.assertEqual(early["models"]["spaced"], early["models"]["breadth"])
        self.assertEqual(up["training_through"], str(start + timedelta(days=134)))
        self.assertEqual(up["breadth_digest"], row["digest"])
        self.assertFalse(up["training_reserved"] or down["training_reserved"])
        self.assertEqual(up["models"]["spaced"], down["models"]["spaced"])
        self.assertEqual(up["models"]["spaced"]["gross"], down["models"]["breadth"]["gross"])
        self.assertGreater(up["models"]["breadth"]["profit"], up["models"]["spaced"]["profit"])
        self.assertLess(down["models"]["breadth"]["profit"], down["models"]["spaced"]["profit"])
        self.assertEqual(up["models"]["breadth"]["judgment"], "kept")
        self.assertNotEqual(down["models"]["breadth"]["judgment"], "kept")
        self.assertEqual(report["comparison"]["overall"]["normal"]["all"]["unresolved"], 1)
        yearly = report["comparison"]["by_signal_year"]
        self.assertEqual(sum(row["normal"]["all"]["completed"] for row in yearly.values()), 302)
        self.assertEqual(yearly["2023"]["normal"]["all"]["models"]["breadth"]["profit"]["scored"],
                         yearly["2023"]["normal"]["all"]["completed"])
        self.assertIsNone(yearly["2022"]["normal"]["all"]["breadth_minus_spaced"]["lower_profit_brier"])
        self.assertEqual(yearly["2023"]["doubled"]["all"]["completed"],
                         yearly["2023"]["normal"]["all"]["completed"] + 1)
        advance(study, walk, start + timedelta(days=152), False, [])
        self.assertEqual(study.breadth.report()["training"]["released_sales"], 300)

    def test_missing_or_stale_input_fails_before_advancing_any_training_clock(self):
        study = TrainingSpacing(1, 2022, breadth_gap=True)
        signal = date(2023, 2, 2)
        data = line(signal, 42, 31)
        for bad in (None, line(signal - timedelta(days=1), 42, 31), dict(data, measured=75)):
            with self.assertRaises(ValueError):
                study.begin(signal, breadth=bad)
        study.begin(signal, breadth=data)
        self.assertEqual(study.report()["signal_dates"], 1)

    def test_spaced_control_and_four_year_review_do_not_accept_missing_or_idle_accounts(self):
        from stock_pick_lab.feedback_review import breadth_review
        example = json.loads(json.dumps(_report()).replace("forecast_deviation", "breadth_gap")
                             .replace("deviation", "breadth").replace("refit", "spaced"))
        self.assertEqual(breadth_review(example, schedule=PLAN)["passed"], 12)
        earlier, stress, later = example["funded"]["scenarios"]
        earlier["breadth_vs_refit"] = earlier.pop("breadth_vs_spaced")
        stress["spaced"]["complete"] = False
        later["breadth"]["sales"]["completed"] = 0
        result = breadth_review(example, schedule=PLAN)
        self.assertIsNone(result["checks"]["higher_positive_net"])
        self.assertIsNone(result["checks"]["doubled_positive_net"])
        self.assertIs(result["checks"]["follow_up_positive_net"], False)
        self.assertFalse(result["verified_accuracy"])

    def test_demo_frozen_controls_and_stale_votes(self):
        from stock_pick_lab.breadth_study import check_vote
        from stock_pick_lab.horizon_funding import compare_accounts

        with TemporaryDirectory() as folder:
            demo = cli("demo", "--format", "market-replay", "--market", "uk", "--output", str(Path(folder) / "lab"))
            market = ("--evidence", demo["evidence"], "--as-of", demo["as_of"], "--selector", "full")
            args = (*market, "--book", demo["book"], "--study-id", demo["study_id"])
            with self.assertRaisesRegex(ValueError, "horizon-replay"):
                cli("serve", *args, "--breadth-gap")
            plain = cli("pick-stocks", *market)
            enriched = cli("pick-stocks", *market, "--breadth-context")
            self.assertEqual(enriched.pop("prior_breadth"), cli("overview", *market, "--breadth-context")["prior_breadth"])
            self.assertEqual(enriched, plain)
            base = ("replay-horizons", *args, "--funded-horizons", "--market-filter", "--recency", "--order-review")
            ordinary = cli(*base)
            with patch("stock_pick_lab.horizon_replay.compare_accounts", wraps=compare_accounts) as mock:
                report = cli(*base, "--breadth-gap")
            hidden = cli(*base, "--breadth-gap", "--detail-limit", "0")
            self.assertEqual(report["breadth_review"]["unknown"], 12)
            self.assertEqual(report["evidence_id"], hidden["evidence_id"])
            self.assertEqual(report["breadth_history"]["signal_dates"], 6)
            self.assertEqual(hidden["breadth_history"]["omitted"], 6)
            self.assertEqual(hidden["breadth_history"]["details"], [])
            self.assertNotEqual(report["evidence_id"], ordinary["evidence_id"])
            self.assertEqual(ordinary["reservation_set_id"], report["reservation_set_id"])
            for name in ("swing", "positional"):
                for key in ("training_spacing", "recency"):
                    self.assertEqual(ordinary[name][key], report[name][key])
                self.assertIsNone(report[name]["breadth_gap"]["training"]["first_adjusted"])
            for old, new in zip(ordinary["funded"]["scenarios"], report["funded"]["scenarios"], strict=True):
                for key in ("spaced", "recent", "prior_market", "same_market", "original", "recency_matches"):
                    self.assertEqual(old[key], new[key])
                self.assertEqual(new["breadth"]["sales"], new["spaced"]["sales"])
                if new["horizon"] == "swing":
                    self.assertEqual(new["breadth"]["halt"]["reason"], "exit_capacity_or_limit")
                    self.assertIsNone(new["breadth_vs_spaced"])
                else:
                    self.assertEqual(new["breadth_vs_spaced"]["return_change_pp"], 0)
                self.assertTrue(new["order_review"]["breadth"]["reconciled"])
                for key in ("spaced", "breadth"):
                    self.assertEqual(new["breadth_matches"][key]["completed"], new[key]["sales"]["completed"])
                    funnel = new["breadth_orders"][key]
                    self.assertEqual(funnel["considered"], new[key]["considered"])
                    self.assertEqual(funnel["confirmed"], sum(funnel["isolated"].values()))
                    self.assertGreaterEqual(funnel["annual_positive"], funnel["confirmed"])
                    self.assertGreaterEqual(funnel["confirmed"], funnel["sized"])
                    self.assertEqual(funnel["sized"], new["order_review"][key]["proposed"])
                    self.assertEqual(funnel["funded_sales"], new[key]["sales"]["completed"])
            original = mock.call_args
            batches = original.args[2]["swing"]
            first, second = sorted(batches)[:2]
            offer = batches[first][0]
            check_vote(offer)
            invalid = deepcopy(offer)
            invalid["breadth_models"]["breadth"] = dict(invalid["breadth_models"]["breadth"], gross=1)
            with self.assertRaises(ValueError):
                check_vote(invalid)
            original_result = offer.pop("isolated")
            with self.assertRaisesRegex(ValueError, "isolated"):
                compare_accounts(*original.args, **original.kwargs)
            offer["isolated"] = original_result
            offer["breadth_digest"] = batches[second][0]["breadth_digest"]
            with self.assertRaisesRegex(ValueError, "breadth"):
                compare_accounts(*original.args, **original.kwargs)
            json.dumps(report, allow_nan=False)
