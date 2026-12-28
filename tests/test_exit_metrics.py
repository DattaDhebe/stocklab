"""Matched swing outcomes and separate date weights for cash and predictions."""

import json
import unittest
from datetime import date, datetime
from fractions import Fraction
from math import inf, nan

from stock_pick_lab.exit_metrics import ExitMetrics


def offer(hold=None, book=None, prediction=None, prior=None, *, status="reviewed", positive=True, early=None):
    return {"annual_positive": positive, "status": status,
            "hold_net": Fraction(hold) if hold is not None else None,
            "book_net": Fraction(book) if book is not None else None,
            "buy": Fraction(100) if status in ("reviewed", "no_review") else None,
            "prediction": prediction, "prior": prior,
            "early": status == "reviewed" and book is not None if early is None else early}


class ExitMetricsTests(unittest.TestCase):
    def test_equal_signal_dates_and_distinct_error_sample(self):
        audit = ExitMetrics(2020)
        audit.add(date(2021, 2, 1), [offer(-3, 3, .06, .02), offer(4, 1, -.02, .02),
                                     offer(5, 5, status="no_review")])
        audit.add(date(2021, 2, 2), [offer(-2, -1, .005, 0.)])
        data = audit.report()
        row = data["main"]["annual_positive"]
        self.assertEqual(row, data["by_signal_year"]["2021"]["all"])
        self.assertEqual((row["paired"], row["paired_dates"]), (4, 2))
        self.assertEqual((row["scored"], row["scored_dates"]), (3, 2))
        self.assertEqual(row["reviewed_pairs"], 3)
        for name, net, wins, early in (("hold", 4, 2, 0), ("book", 8, 3, 3), ("learned", 11, 3, 2)):
            policy = row["policies"][name]
            self.assertEqual((policy["completed"], policy["wins"], policy["early_sales"]), (4, wins, early))
            self.assertEqual(policy["net_pnl"], net)
            self.assertEqual(policy["mean_net_pnl"], net / 4)
        self.assertAlmostEqual(row["learned_minus_hold"], .015)
        self.assertAlmostEqual(row["learned_minus_book"], .005)
        self.assertAlmostEqual(row["mse"]["learned"], .0000375)
        self.assertAlmostEqual(row["mse"]["zero"], .001175)
        self.assertAlmostEqual(row["mse"]["prior"], .001075)
        self.assertTrue(all(row["checks"].values()))
        json.dumps(data, allow_nan=False)

    def test_paired_outcomes_only_and_unresolved_reviews_never_supply_an_error(self):
        audit = ExitMetrics(2020)
        audit.add(date(2023, 3, 1), [offer(-4, None, .1, .1), offer(None, 9, -.1, .1), offer(3, -1)])
        audit.add(date(2023, 3, 2), [offer(status="unfilled"), offer(status="skipped"), offer(status="unresolved")])
        row = audit.report()["all"]["all"]
        self.assertEqual(row["statuses"], {"reviewed": 3, "no_review": 0, "skipped": 1,
                                           "unfilled": 1, "unresolved": 1})
        self.assertEqual((row["offers"], row["signal_dates"], row["incomplete_dates"], row["partial_dates"]),
                         (6, 2, 2, 1))
        self.assertEqual((row["unresolved_reviewed"], row["reviewed_pairs"]), (2, 1))
        self.assertEqual((row["supported"], row["scored"], row["scored_dates"]), (2, 0, 0))
        self.assertEqual(row["policies"]["learned"]["net_pnl"], 3)
        self.assertIsNone(row["mse"]["learned"])
        self.assertIsNone(row["checks"]["lower_mse_than_prior"])
        self.assertFalse(row["checks"]["no_unresolved_reviewed"])
        self.assertFalse(row["checks"]["early_sale"])

    def test_zero_and_unsupported_predictions_hold_and_effects_stay_separate(self):
        audit = ExitMetrics(2020)
        audit.add(date(2021, 1, 1), [offer(-4, 2, 0., -.02), offer(9, -3, .01, 0.), offer(2, 4)])
        row = audit.report()["all"]["all"]
        self.assertEqual(row["scored"], 2)
        self.assertEqual(row["policies"]["learned"]["net_pnl"], -5)
        self.assertEqual(row["policies"]["learned"]["early_sales"], 1)
        self.assertFalse(row["checks"]["positive_mean_cash"])
        self.assertFalse(row["checks"]["higher_than_book"])
        self.assertFalse(row["checks"]["no_fewer_wins"])
        self.assertEqual(row["effects"]["book"]["improved_cash"], 8)
        self.assertEqual(row["effects"]["book"]["deteriorated_cash"], 12)
        self.assertEqual(row["effects"]["learned"]["improved_cash"], 0)
        self.assertEqual(row["effects"]["learned"]["deteriorated_cash"], 12)

    def test_unobserved_annual_selection_and_break_even_are_different(self):
        audit = ExitMetrics(None)
        empty = audit.report()
        self.assertFalse(empty["by_signal_year"])
        self.assertTrue(all(v is None for v in empty["all"]["annual_positive"]["checks"].values()))
        audit = ExitMetrics(2020)
        audit.add(date(2021, 1, 1), [offer(0, 0, status="no_review", positive=False)])
        result = audit.report()["main"]
        selected = result["annual_positive"]
        self.assertEqual(selected["offers"], 0)
        self.assertIsNone(selected["policies"]["hold"]["net_pnl"])
        self.assertIsNone(selected["learned_minus_hold"])
        settled = result["all"]["policies"]["hold"]
        self.assertEqual((settled["net_pnl"], settled["wins"], settled["breakeven"]), (0, 0, 1))
        self.assertFalse(result["all"]["checks"]["positive_mean_cash"])

    def test_fixed_years_and_denominators_do_not_shift_to_fill_missing_dates(self):
        audit = ExitMetrics(2019)
        for year in (2019, 2021, 2022, 2023, 2024):
            audit.add(date(year, 1, 1), [offer(-1, 1, .01, 0.), offer(2, 3, positive=False)])
        data = audit.report()
        for key, dates in (("earlier", 1), ("main", 2), ("follow_up", 1), ("all", 5)):
            self.assertEqual(data[key]["all"]["offers"], 2 * dates)
            self.assertEqual(data[key]["annual_positive"]["offers"], dates)
        self.assertNotIn("2020", data["by_signal_year"])
        self.assertEqual(data["follow_up"], data["by_signal_year"]["2023"])
        data["follow_up"]["all"]["offers"] = -1
        self.assertEqual(audit.report()["follow_up"]["all"]["offers"], 2)

    def test_cash_change_and_error_checks_precede_display_rounding(self):
        audit = ExitMetrics(2020)
        gain = Fraction(1, 10**30)
        row = offer(100, 100 + gain, .01, 0.)
        audit.add(date(2021, 1, 1), [row])
        row.update(hold_net=Fraction(-1))
        result = audit.report()["all"]["all"]
        self.assertEqual(result["policies"]["hold"]["equal_date_return"],
                         result["policies"]["learned"]["equal_date_return"])
        self.assertTrue(result["checks"]["higher_than_hold"])
        self.assertGreater(result["learned_minus_hold"], 0)
        self.assertFalse(result["checks"]["higher_than_book"])
        self.assertFalse(result["checks"]["lower_mse_than_zero"])

    def test_turnover_and_date_weight_are_local_to_each_selection(self):
        audit = ExitMetrics(2021)
        a = dict(offer(-1, 2, .03, 0.), buy=Fraction(50))
        b = dict(offer(3, -1, .02, 0., positive=False), buy=Fraction(400))
        audit.add(date(2022, 2, 1), [a, b])
        audit.add(date(2022, 2, 2), [offer(4, 4, status="no_review", positive=False)])
        result = audit.report()["main"]
        whole, selected = result["all"], result["annual_positive"]
        self.assertEqual(whole["learned_minus_hold"], .0125)
        self.assertEqual(selected["learned_minus_hold"], .06)
        self.assertEqual((selected["paired_dates"], selected["dates_without_offers"]), (1, 1))
        changes = whole["effects"]["learned"]
        self.assertEqual((changes["avoided_losses"], changes["missed_gains"]), (1, 1))
        self.assertEqual((changes["improved"], changes["deteriorated"]), (1, 1))
        self.assertEqual(whole["policies"]["book"]["net_pnl"], 5)
        self.assertEqual(selected["policies"]["book"]["net_pnl"], 2)

    def test_no_eligible_pair_does_not_turn_unsettled_forecasts_into_flat_sales(self):
        audit = ExitMetrics(2021)
        audit.add(date(2022, 1, 1), [offer(None, 1, .00001, -.1)])
        result = audit.report()["main"]["all"]
        self.assertEqual((result["supported"], result["book_choices"], result["paired"]), (1, 1, 0))
        self.assertIsNone(result["checks"]["higher_than_hold"])
        self.assertIsNone(result["checks"]["early_sale"])
        self.assertIs(result["checks"]["no_unresolved_reviewed"], False)
        self.assertIsNone(result["effects"]["book"]["improved_cash"])
        for policy in result["policies"].values():
            self.assertEqual(policy["completed"], 0)
            for key in ("win_rate_pct", "wilson_95_pct", "equal_date_return", "net_pnl", "mean_net_pnl"):
                self.assertIsNone(policy[key])

    def test_inconsistent_rows_fail_without_advancing_or_partially_counting_a_date(self):
        audit = ExitMetrics(2019)
        day = date(2020, 3, 1)
        row = offer(1, 2, .01, 0.)
        for changes in ({"status": "pending"}, {"annual_positive": 1}, {"early": 1},
                        {"buy": Fraction(0)}, {"hold_net": 1.}, {"book_net": None}, {"prediction": True},
                        {"prediction": nan}, {"prior": inf}, {"prior": None}, {"prediction": None},
                        {"status": "no_review"}, {"status": "skipped"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                audit.add(day, [row, dict(row, **changes)])
        for invalid in (datetime(2020, 3, 1), date(2018, 1, 1)):
            with self.assertRaises(ValueError):
                audit.add(invalid, [row])
        audit.add(day, [row])
        for invalid in (day, date(2020, 1, 1)):
            with self.assertRaises(ValueError):
                audit.add(invalid, [row])
        self.assertEqual(audit.report()["all"]["all"]["offers"], 1)
