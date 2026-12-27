"""Score five forecasts on identical purchases and bind the delayed control."""

import unittest
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace

from stock_pick_lab.spacing_metrics import SpacingSample, check_vote, funded_sales
from tests.test_deviation_metrics import models, settled


def offer(active=True):
    forecasts = models()
    candidate = forecasts.pop("deviation")
    forecasts["spaced"] = candidate if active else forecasts["original"]
    forecasts["delayed"] = forecasts["refit" if active else "original"]
    return {"rank": 1, "ticker": "XTKS:001", "issuer": "DELTA", "spacing_models": forecasts,
            "original": "kept", "refit": "kept", "delayed": "kept", "spaced": "kept",
            "spacing_active": active, "refit_active": True}


class SpacingMetricTests(unittest.TestCase):
    def test_score_every_control_and_candidate_on_the_same_account_purchases(self):
        books = {k: SimpleNamespace(sales=[settled(net)] if net else [])
                 for k, net in (("refit", "3"), ("delayed", None), ("spaced", "-2"))}
        key = ("2025-02-03", "XTKS:001", "DELTA")
        row = offer()
        result = funded_sales({key: row}, books)
        self.assertEqual(set(result), set(books))
        self.assertEqual(set(result["spaced"]["models"]), set(row["spacing_models"]))
        self.assertEqual(result["delayed"]["completed"], 0)
        self.assertIsNone(result["delayed"]["models"]["spaced"]["profit"]["accuracy_pct"])
        self.assertAlmostEqual(result["refit"]["spaced_minus_refit"]["profit"]["observed"], .09)
        self.assertAlmostEqual(result["spaced"]["spaced_minus_refit"]["profit"]["observed"], -.11)
        books["refit"].sales.append(settled())
        with self.assertRaises(ValueError):
            funded_sales({key: row}, books)

    def test_inactive_estimate_or_altered_control_cannot_be_substituted(self):
        for active in (False, True):
            row = offer(active)
            check_vote(row)
            for key in ("spaced", "delayed", "refit", "spacing_active"):
                with self.subTest(active=active, key=key), self.assertRaises(ValueError):
                    check_vote({**row, key: "below_half" if key != "spacing_active" else not active})
            for field in ("profit", "gross"):
                changed = deepcopy(row)
                table = changed["spacing_models"]
                table["delayed"] = dict(table["delayed"], **{field: Decimal(".25")})
                with self.assertRaises(ValueError):
                    check_vote(changed)
        with self.assertRaises(ValueError):
            check_vote(dict(offer(), refit_active=False))

    def test_unknown_outcome_cannot_create_profit_or_success(self):
        result = SpacingSample()
        result.add(offer(False)["spacing_models"], "unresolved")
        result.add(None, "completed", True, Decimal(1))
        totals = result.report()
        self.assertEqual(totals["unresolved"], 1)
        self.assertEqual(totals["completed_without_model"], 1)
        self.assertIsNone(totals["spaced_minus_refit"]["lower_profit_brier"])
        self.assertIsNone(totals["net_pnl"])
