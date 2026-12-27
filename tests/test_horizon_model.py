"""Independent fictional model profiles and close-only inputs."""

import json
import math
import unittest
from copy import deepcopy
from datetime import date, datetime
from decimal import Inexact, localcontext

from stock_pick_lab.horizon_model import check_models, estimate

BASE = date(2024, 12, 31)


def fixed(intercept):
    return [intercept, 0, 0, 0, 0, 0, 0]


def profile(sessions=15):
    return {
        "horizon_sessions": sessions, "model_id": ("a1" if sessions == 15 else "b2") * 32,
        "trained_through": "2024-12-26", "released_on": "2024-12-31",
        "completed": 300, "distinct_dates": 120, "cohort_span_days": 1095,
        "profit_prior": .4, "sale_rise_prior": .5, "gross_prior": -.01,
        "profit_weight": 1, "sale_rise_weight": 1, "gross_weight": 1,
        "profit": fixed(.45), "sale_rise": fixed(.60), "gross": fixed(-.02),
    }


def models():
    return {"format": 1, "models": {"swing": profile(), "positional": profile(90)}}


def watch():
    return {
        "status": "WATCH", "close": 120.,
        "features": {"sma_200": 80., "sma_50": 100., "momentum_63_pct": 15.,
                     "log_volatility_20_pct": 1.25, "drawdown_from_63_high_pct": -2.5,
                     "volatility_adjusted_momentum": 3.},
    }


class HorizonModelTests(unittest.TestCase):
    def test_independent_frozen_profiles_and_exact_date_bounds(self):
        data = models()
        data["models"]["positional"]["trained_through"] = BASE.isoformat()
        checked = check_models(data, BASE)
        self.assertEqual(checked, data)
        data["models"]["positional"]["gross"][1] = 10
        self.assertEqual(checked["models"]["positional"]["gross"][1], 0)
        json.dumps(checked, allow_nan=False)
        for through in (date(2024, 12, 30), "2024-12-31", datetime(2025, 1, 1), None):
            with self.subTest(through=through), self.assertRaises(ValueError):
                check_models(models(), through)

    def test_closed_schema_disallows_swapped_names_reused_ids_and_unknown_fields(self):
        data = models()
        a, b = data["models"].values()
        for invalid in (None, [], {}, dict(data, format=True), dict(data, format=1.0), dict(data, fitted=True),
                        dict(data, models={"swing": a}), dict(data, models={"swing": b, "positional": a}),
                        dict(data, models=dict(data["models"], intraday=a)),
                        dict(data, models={"swing": a, "positional": dict(b, model_id=a["model_id"])})):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                check_models(invalid, BASE)
        for key in a:
            invalid = models()
            del invalid["models"]["swing"][key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_models(invalid, BASE)

    def test_training_support_and_external_inputs_are_strict(self):
        for key, value in (
            ("unknown", 1), ("trained_through", "20250101"), ("trained_through", "2025-01-01"),
            ("released_on", "2024-12-25"), ("trained_through", None), ("released_on", "2024-02-30"),
            ("model_id", "AB" * 32), ("model_id", "a" * 63), ("model_id", 123),
            ("completed", 299), ("completed", 300.), ("distinct_dates", 119), ("distinct_dates", 301),
            ("cohort_span_days", 1094), ("cohort_span_days", 10**8), ("horizon_sessions", 15.),
            ("profit_prior", 1.01), ("sale_rise_prior", -.01), ("gross_prior", -1.1),
            ("profit_weight", True), ("sale_rise_weight", math.inf), ("gross_weight", 1.1),
            ("profit", fixed(.5)[:-1]), ("sale_rise", fixed(None)), ("gross", fixed(math.nan)),
            ("profit", fixed(-math.inf)), ("gross", fixed(10**1000)), ("sale_rise", tuple(fixed(.5))),
        ):
            invalid = models()
            invalid["models"]["swing"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_models(invalid, BASE)
        invalid = models()
        invalid["models"]["swing"].update(distinct_dates=1097, completed=1200)
        with self.assertRaises(ValueError):
            check_models(invalid, BASE)

    def test_intercept_and_the_six_clipped_inputs_need_no_stop(self):
        row = watch()
        for position, expected in enumerate((1., 2., 2., .75, .5, -.25, 1.5)):
            model = profile()
            model["gross"] = fixed(0)
            model["gross"][position] = 1
            with self.subTest(position=position):
                self.assertAlmostEqual(estimate(model, row)["expected_gross"], expected)
        row["features"].update(momentum_63_pct=300, volatility_adjusted_momentum=-20)
        model["gross"] = [0, 0, 0, 2, 0, 0, 1]
        self.assertEqual(estimate(model, row)["expected_gross"], 4)

    def test_raw_probability_clipping_precedes_independent_shrinkage(self):
        model = dict(profile(), profit=fixed(4), sale_rise=fixed(-3), gross=fixed(3),
                     profit_weight=.25, sale_rise_weight=.75, gross_weight=.5)
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            result = estimate(model, watch())
        self.assertEqual(result["profit_probability"], .55)
        self.assertEqual(result["sale_rise_probability"], .125)
        self.assertEqual(result["expected_gross"], 1.495)
        self.assertEqual(result["judgment"], "profit_above_sale_rise")
        model.update(profit_weight=0, sale_rise_weight=0, gross_weight=0)
        result = estimate(model, watch())
        self.assertEqual((result["profit_probability"], result["sale_rise_probability"],
                          result["expected_gross"]), (.4, .5, -.01))
        self.assertEqual(result["judgment"], "at_prior")
        json.dumps(result, allow_nan=False)

    def test_gate_order_ties_and_nearby_scores_do_not_depend_on_signed_expectation(self):
        for p, q, verdict in ((.25, .2, "profit_above_sale_rise"), (.3, .4, "below_prior"),
                              (.4, .9, "at_prior"), (.45, .49, "below_half"),
                              (math.nextafter(.4, 1), .5, "kept"), (.5, .5, "kept")):
            model = dict(profile(), profit=fixed(p), sale_rise=fixed(q))
            result = estimate(model, watch())
            self.assertEqual(result["judgment"], verdict)
            self.assertEqual(result["expected_gross"], -.02)

    def test_comparisons_precede_rounding_to_display_precision(self):
        model = dict(profile(), sale_rise=fixed(math.nextafter(.5, 0)), sale_rise_weight=.4)
        result = estimate(model, watch())
        self.assertEqual(result["sale_rise_probability"], .5)
        self.assertEqual(result["judgment"], "below_half")
        self.assertEqual(result["sale_rise_probability_exact"], "0.499999999999999976")
        model["profit"] = fixed(.5)
        self.assertEqual(estimate(model, watch())["judgment"], "profit_above_sale_rise")
        model = dict(profile(), profit=fixed(math.nextafter(.4, 1)), profit_weight=.1)
        result = estimate(model, watch())
        self.assertEqual(result["profit_probability"], .4)
        self.assertEqual(result["judgment"], "kept")

    def test_gross_loss_limit_applies_after_shrinkage_and_invalid_model_raises(self):
        model = dict(profile(), gross=fixed(-2), gross_prior=0, gross_weight=.5)
        self.assertEqual(estimate(model, watch())["expected_gross"], -1)
        for invalid in (dict(model, gross_weight=.51), dict(model, gross=[1e308] * 7),
                        dict(model, profit=fixed(True)), dict(model, sale_rise=fixed(math.nan))):
            with self.assertRaises(ValueError):
                estimate(invalid, watch())

    def test_large_cancelling_projections_preserve_the_intercept_and_strict_gate(self):
        row = watch()
        row["features"]["log_volatility_20_pct"] = 1.875
        model = dict(profile(), profit=[.45, 0, 0, 1e308, -1e308, 0, 0])
        result = estimate(model, row)
        self.assertEqual(result["profit_probability"], .45)
        self.assertEqual(result["judgment"], "kept")

    def test_digest_tracks_raw_measurements_only_and_outputs_are_repeatable(self):
        row = watch()
        row["features"]["momentum_63_pct"] = 200.
        copy = deepcopy(row)
        model = profile()
        first = estimate(model, row)
        self.assertEqual(row, copy)
        self.assertEqual(first, estimate(profile(), copy))
        digest = first["feature_id"]
        self.assertRegex(digest, r"^[a-f0-9]{64}$")
        row.update(stop=107, target=140, ticker="XLON:DEMO", rank=99)
        row["features"].update(atr_14=1000, unrelated=0)
        self.assertEqual(estimate(profile(90), row)["feature_id"], digest)
        row["features"]["momentum_63_pct"] = math.nextafter(200., math.inf)
        self.assertNotEqual(estimate(model, row)["feature_id"], digest)

    def test_no_trade_missing_or_invalid_measurements_abstain_even_for_constant_models(self):
        blank = dict.fromkeys(("feature_id", "profit_probability", "sale_rise_probability", "expected_gross"))
        rows = [None, {}, dict(watch(), status="NO_TRADE"), dict(watch(), close=0), dict(watch(), features={})]
        for name, value in (("sma_200", 0), ("sma_50", None), ("momentum_63_pct", True),
                            ("log_volatility_20_pct", math.nan), ("drawdown_from_63_high_pct", -math.inf),
                            ("volatility_adjusted_momentum", None)):
            row = watch()
            row["features"][name] = value
            rows.append(row)
        for row in rows:
            with self.subTest(row=row):
                self.assertEqual(estimate(profile(), row), dict(blank, judgment="abstained"))
