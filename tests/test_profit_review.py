"""Synthetic first profitable swing closes, contrasting later auctions and full-period holds."""

import json
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import date
from fractions import Fraction
from unittest.mock import patch

from stock_pick_lab.exit_metrics import ExitMetrics
from stock_pick_lab.horizon_sale import replay_sale
from stock_pick_lab.profit_review import ProfitReview, _verdict
from tests import test_horizon_replay
from tests.test_exit_metrics import offer
from tests.test_horizon_sale import action, bar, history, inputs


def example(data, *, change=None, limit=10, **kwargs):
    view, row, signal, period, normal, capital, levels = inputs(data, **kwargs)
    terms = {"normal": normal, "doubled": inputs(data, multiple=2)[4]}
    original = {k: replay_sale(view, row, signal, period, t, capital, levels) for k, t in terms.items()}
    if change:
        change(original)
    review = ProfitReview(signal.year, limit)
    review.begin(signal)
    review.include(view, row, period, terms, capital, levels, 1, True, original)
    review.finish(period[-1])
    return review.report()


def normal(data):
    return example(data)["details"][0]["normal"]


class ProfitVerdictTests(unittest.TestCase):
    def verdict(self, replacements):
        reports = {}
        for cost in ("normal", "doubled"):
            metrics = ExitMetrics(2020)
            for year in range(2021, 2025):
                rows = [offer(-3, 3, .06, .02), offer(4, 1, -.03, .02)]
                metrics.add(date(year, 6, 1), replacements.get((cost, year), rows))
            reports[cost] = {"comparison": metrics.report()}
        result = _verdict(reports, 2020)
        self.assertEqual(result["passed"] + result["unknown"] + result["failed"], 20)
        return result

    def test_a_missing_year_of_doubled_pairs_cannot_pass_on_other_years(self):
        self.assertEqual(self.verdict({})["passed"], 20)
        missing = [offer(-3, None, .06, .02), offer(4, None, -.03, .02)]
        result = self.verdict({("doubled", 2022): missing})
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIsNone(result["checks"]["main"]["year_coverage"])
        self.assertIsNone(result["checks"]["main"]["higher_than_hold_doubled"])
        self.assertTrue(all(result["checks"]["follow_up"].values()))

    def test_each_cost_needs_a_pair_in_every_signal_year(self):
        for cost in ("normal", "doubled"):
            for year, period in ((2022, "main"), (2024, "follow_up")):
                with self.subTest(cost=cost, year=year):
                    result = self.verdict({(cost, year): [offer(status="unfilled")]})
                    self.assertIsNone(result["checks"][period]["year_coverage"])
                    self.assertEqual(result["status"], "insufficient_evidence")

    def test_a_partial_stress_year_cannot_establish_an_advantage_or_erase_a_failure(self):
        missing = offer(4, None, -.03, .02)
        cases = ((3, "insufficient_evidence", None), (-3, "failed", False), (-4, "failed", False))
        for outcome, status, check in cases:
            with self.subTest(outcome=outcome):
                rows = [offer(-3, outcome, .06, .02), missing]
                result = self.verdict({("doubled", 2024): rows})
                self.assertIs(result["checks"]["follow_up"]["higher_than_hold_doubled"], check)
                self.assertEqual(result["status"], status)

    def test_unresolved_offers_and_known_refusals_have_different_coverage(self):
        for cost in ("normal", "doubled"):
            for state in ("unresolved", "skipped", "unfilled"):
                with self.subTest(cost=cost, state=state):
                    rows = [offer(-3, 3, .06, .02), offer(status=state)]
                    checks = self.verdict({(cost, 2022): rows})["checks"]["main"]
                    self.assertIs(checks["year_coverage"], None if state == "unresolved" else True)


class ProfitPathTests(unittest.TestCase):
    def test_damaged_auction_inputs_never_create_a_profitable_exit_or_retry(self):
        prefix = ProfitReview._prefix
        for offset in (2, 3):
            data = history()
            bar(data, 1, close=101)
            if offset == 3:
                bar(data, 2, volume=500)
            for changes, reason in (
                    ({"volume": 100000.5}, "invalid_volume"), ({"volume": True}, "invalid_volume"),
                    ({"volume": 10**18}, "invalid_volume"), ({"open": 105}, "invalid_ohlc"),
                    ({"open": True}, "invalid_ohlc"), ({"high": -1}, "invalid_ohlc"),
                    ({}, "missing_price_receipt")):
                def damaged(review, day, data=data, offset=offset, changes=changes):
                    view = prefix(review, day)
                    if str(day) == data["sessions"][199 + offset]["date"]:
                        key = data["listings"][0]["ticker"]
                        if changes:
                            view.series[key][day] = replace(view.series[key][day], **changes)
                        else:
                            del view.evidence.received[key][day]
                    return view

                with self.subTest(offset=offset, changes=changes), patch.object(ProfitReview, "_prefix", damaged):
                    report = example(data)
                    for name in ("normal", "doubled"):
                        detail = report["details"][0][name]
                        self.assertIsNotNone(detail["review"])
                        self.assertEqual(detail["book"]["reason"], reason)
                        self.assertEqual(len(detail["attempts"]), offset - 2)
                        self.assertIsNone(detail["book"]["net_pnl"])
                        self.assertIsNone(detail["book"]["quantity"])
                        metrics = report["costs"][name]["comparison"]["all"]["all"]
                        self.assertEqual((metrics["paired"], metrics["unresolved_reviewed"]), (0, 1))

    def test_fractional_split_adjusted_signal_volume_is_not_a_bad_raw_auction(self):
        data = history()
        action(data, 2, kind="split", numerator=1, denominator=3)
        for n in range(2, 16):
            bar(data, n, open=304, low=296, high=310, close=305)
        detail = normal(data)
        self.assertEqual(detail["review"]["date"], data["sessions"][201]["date"])
        self.assertEqual(detail["book"]["quantity"], 33)
        self.assertEqual(detail["book"]["reason"], "profit_open")

    def test_net_threshold_and_later_open_never_assume_a_close_fill(self):
        data = history()
        bar(data, 2, close=100.40)
        bar(data, 3, open=99, close=101)
        bar(data, 4, open=104, low=103, high=106, close=105)
        bar(data, 5, high=109)
        report = example(data)
        detail, = report["details"]
        ordinary, doubled = detail["normal"], detail["doubled"]
        self.assertEqual(ordinary["review"]["date"], data["sessions"][201]["date"])
        self.assertEqual(doubled["review"]["date"], data["sessions"][202]["date"])
        self.assertEqual(ordinary["book"]["date"], data["sessions"][202]["date"])
        self.assertAlmostEqual(ordinary["book"]["price"], 99 * .9995)
        self.assertLess(ordinary["book"]["net_pnl"], 0)
        self.assertGreater(ordinary["hold"]["net_pnl"], 0)
        self.assertEqual(ordinary["learned_action"], "hold")
        self.assertIsNone(ordinary["prediction"])
        self.assertEqual(doubled["book"]["price"], 104 * .999)
        self.assertTrue(ordinary["early"])
        primary = report["costs"]["normal"]["comparison"]["all"]["annual_positive"]
        self.assertEqual(primary["effects"]["book"]["missed_gains"], 1)
        self.assertEqual(primary["learned_minus_hold"], 0)
        self.assertEqual(report["verdict"]["status"], "insufficient_evidence")
        json.dumps(report, allow_nan=False)

    def test_even_zero_net_flat_zero_volume_and_the_terminal_close_cannot_trigger(self):
        data = history(cost_bps=0)
        bar(data, 1, open=99.95, close=100.05)
        bar(data, 2, open=102, high=102, low=102, close=102)
        bar(data, 3, close=100.40, volume=0)
        bar(data, 15, close=101)
        item = normal(data)
        self.assertEqual(item["status"], "no_review")
        self.assertEqual(item["hold"], item["book"])
        self.assertIsNone(item["review"])
        self.assertIsNone(item["prediction"])

    def test_original_protection_and_locked_target_retry_take_precedence(self):
        for low, quantity, reason in ((95, 100000, "stop"), (99, 100000, "target"), (99, 15000, "target_retry")):
            data = history()
            bar(data, 1, close=104, low=low, high=109, volume=quantity)
            item = normal(data)
            self.assertEqual(item["hold"]["reason"], reason)
            self.assertIsNone(item["review"])

    def test_book_retries_capped_openings_with_volume_limits_and_adjusted_shares(self):
        data = history()
        bar(data, 1, close=101)
        bar(data, 2, open=102, low=102, high=102, close=102)
        bar(data, 3, volume=1000)
        bar(data, 4, open=110, high=110, limit_down=90, limit_up=110)
        action(data, 5, kind="split", numerator=2, denominator=1)
        bar(data, 5, open=56, high=56, low=49, close=50)
        item = normal(data)
        self.assertEqual([r["blocked_by"] for r in item["attempts"]], ["locked", "volume", "price_limit", None])
        self.assertEqual(item["book"]["quantity"], 198)
        self.assertAlmostEqual(item["book"]["price"], 54 * .9995)
        self.assertFalse(item["early"])

    def test_no_capacity_at_a_stop_cannot_be_repaired_with_later_prices(self):
        data = history()
        bar(data, 1, close=101)
        bar(data, 2, volume=500, low=93)
        bar(data, 3, open=104, high=105)
        result = example(data)
        item = result["details"][0]["normal"]
        self.assertEqual(item["status"], "reviewed")
        self.assertIsNone(item["book"]["net_pnl"])
        sample = result["costs"]["normal"]["comparison"]["all"]["all"]
        self.assertEqual((sample["paired"], sample["unresolved_reviewed"]), (0, 1))

    def test_fixed_daily_charges_apply_on_both_legs_at_actual_quantity_and_quote_scale(self):
        line = {"name": "ticket", "increment": .01, "fixed": 1}
        schedule = {"version": 2, "buy": [line], "sell": [line], "session": [dict(line, name="daily", fixed=2)]}
        data = history(cost_bps=0, charges=schedule, unit_scale=.01, lot_size=10)
        bar(data, 0, volume=10500)
        bar(data, 1, close=101)
        bar(data, 2, close=107, high=107)
        bar(data, 3, open=107, high=107)
        item = normal(data)
        self.assertEqual(item["review"]["date"], data["sessions"][201]["date"])
        self.assertAlmostEqual(item["review"]["net_pnl"], 107 * .9995 - 100.05 - 6)
        self.assertAlmostEqual(item["book"]["net_pnl"], item["review"]["net_pnl"])

    def test_features_use_only_the_review_close_and_original_sizing(self):
        data = history()
        bar(data, 1, close=100.5, high=102, volume=300000)
        first = normal(data)
        decision = first["review"]
        self.assertEqual(len(decision["features"]), 7)
        self.assertTrue(all(-3 <= v <= 3 for v in decision["features"]))
        self.assertEqual(decision["features"][1:3], [.125, 0])
        self.assertEqual(decision["features"][3], 0)
        self.assertEqual(decision["features"][5], 1/15)
        bar(data, 2, open=92, low=90)
        self.assertEqual(normal(data)["review"], decision)
        # A correction received on day 4 cannot erase an earlier instruction.
        data["bars"].append(dict(data["bars"][400], close=99.1, revision=1,
                                 received_at=data["sessions"][203]["decision"]))
        corrected = normal(data)
        self.assertEqual(corrected["review"], decision)
        self.assertIsNone(corrected["hold"]["net_pnl"])

    def test_incomplete_history_and_missing_input_do_not_learn_winners(self):
        data = history()
        bar(data, 1, close=101)
        del data["bars"][2 * 208]
        result = example(data)
        case = result["costs"]["normal"]["comparison"]["all"]["all"]
        self.assertEqual((case["unresolved_reviewed"], case["paired"]), (1, 0))
        self.assertIsNone(case["policies"]["learned"]["win_rate_pct"])
        data = history()
        bar(data, 1, close=101, received_at=data["sessions"][201]["decision"])
        lost = normal(data)
        self.assertEqual(lost["status"], "unresolved")
        self.assertIsNone(lost["review"])

    def test_yet_unpaid_dividend_cannot_activate_a_close_decision(self):
        data = history()
        payment = data["sessions"][205]
        action(data, 2, kind="dividend", amount=5, pay_date=payment["date"], settled_at=payment["close"])
        bar(data, 2, open=95, low=94, high=98, close=97)
        item = normal(data)
        self.assertIsNone(item["review"])
        self.assertEqual(item["status"], "unresolved")

    def test_missing_next_open_keeps_scheduled_date_and_both_unknowns(self):
        data = history()
        bar(data, 1, close=101)
        bar(data, 2, received_at=data["sessions"][202]["decision"])
        report = example(data)
        item = report["details"][0]["normal"]
        self.assertEqual(item["book"]["date"], data["sessions"][201]["date"])
        self.assertIsNone(item["book"]["net_pnl"])
        self.assertEqual(item["attempts"], [])
        sample = report["costs"]["normal"]["comparison"]["all"]["all"]
        self.assertEqual((sample["missing_opening"], sample["unresolved_holding"]), (1, 1))

    def test_control_must_match_complete_original_receipt(self):
        data = history()
        bar(data, 1, close=101)
        for change in (lambda r: r["normal"].update(net_pnl=999),
                       lambda r: r["doubled"].update(quantity=True),
                       lambda r: r["normal"]["attempts"][0].update(opening=123)):
            with self.assertRaisesRegex(ValueError, "original sale"):
                example(data, change=change)

    def test_identical_capped_openings_cannot_create_a_gain_from_recurring_price_rounding(self):
        data = history()
        bar(data, 1, close=101)
        bar(data, 2, open=110, high=111, close=110)
        report = example(data, levels=(Fraction(673, 7), Fraction(754, 7)))
        for name in ("normal", "doubled"):
            sample = report["costs"][name]["comparison"]["all"]["all"]
            change = sample["effects"]["book"]
            self.assertEqual((change["improved"], change["deteriorated"]), (0, 0))
            self.assertEqual(sample["policies"]["book"]["early_sales"], 0)

    def test_profitable_opening_on_a_losing_trade_is_only_a_hindsight_count(self):
        data = history()
        bar(data, 2, open=101, high=102)
        bar(data, 3, open=102, high=103)
        bar(data, 4, low=95)
        report = example(data)
        item = report["details"][0]["normal"]
        self.assertIsNone(item["review"])
        self.assertEqual(item["hold"], item["book"])
        diagnostics = report["costs"]["normal"]["comparison"]["all"]["annual_positive"]["hindsight"]
        self.assertEqual(diagnostics["non_winners"], 1)
        self.assertEqual(diagnostics["above_entry"], 1)
        self.assertEqual(diagnostics["above_break_even"], 1)
        self.assertEqual(diagnostics["stopped"], 1)

    def test_first_surplus_after_a_flat_bar_can_fall_below_the_previous_peak(self):
        data = history()
        bar(data, 2, open=102, low=102, high=102, close=102)
        bar(data, 3, high=102, close=101)
        report = example(data)
        sample = report["costs"]["normal"]["comparison"]["all"]["all"]
        self.assertEqual(sample["below_prior_peak"], 1)
        self.assertEqual(report["details"][0]["normal"]["review"]["features"][2], -.25)

    def test_prediction_must_be_strictly_positive_and_can_change_only_the_learned_sale(self):
        data = history()
        bar(data, 1, close=101)
        bar(data, 2, open=104, high=105)
        original = deepcopy(data)
        for score in (-.01, 0., .01):
            with patch("stock_pick_lab.exit_learning.ExitLearning.predict", return_value=score), patch(
                    "stock_pick_lab.exit_learning.ExitLearning.prior", .0):
                result = example(data)
            item = result["details"][0]["normal"]
            self.assertEqual(item["learned_action"], "book" if score > 0 else "hold")
            sample = result["costs"]["normal"]["comparison"]["all"]["all"]
            self.assertEqual(sample["policies"]["learned"]["early_sales"], int(score > 0))
            self.assertEqual(sample["policies"]["hold"]["early_sales"], 0)
            self.assertEqual(sample["policies"]["book"]["early_sales"], 1)
        self.assertEqual(data, original)


class ProfitIntegrationTests(unittest.TestCase):
    def test_opt_in_keeps_original_grades_and_pending_dates_out_of_the_fit(self):
        case = test_horizon_replay.HistoricalHorizonTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.create()
        frozen = {p: p.read_bytes() for p in case.book.iterdir()}
        baseline = case.replay()
        self.assertNotIn("profit_review", baseline)
        expanded = case.replay("--profit-review")
        compact = case.replay("--profit-review", "--detail-limit", "0")
        self.assertEqual(expanded["evidence_id"], compact["evidence_id"])
        self.assertNotEqual(baseline["evidence_id"], compact["evidence_id"])
        self.assertEqual(baseline["swing"], expanded["swing"])
        self.assertEqual(baseline["positional"], expanded["positional"])
        review = expanded["profit_review"]
        self.assertEqual(len(review["details"]), expanded["swing"]["mature"])
        self.assertEqual(review["detail_digest"], compact["profit_review"]["detail_digest"])
        self.assertEqual(compact["profit_review"]["details"], [])
        signal = expanded["swing"]["details"][0]["signal_date"]
        early = case.replay("--profit-review", day=signal)
        self.assertGreater(early["swing"]["pending"], 0)
        self.assertEqual(early["profit_review"]["details"], [])
        self.assertEqual(early["profit_review"]["costs"]["normal"]["training"]["annual"], {})
        self.assertEqual(frozen, {p: p.read_bytes() for p in case.book.iterdir()})
        self.assertFalse(review["verified_accuracy"] or review["trading_authority"] or review["automatic_promotion"])
