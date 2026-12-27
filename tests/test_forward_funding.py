"""Dated funding records must agree with the original offers and account marks."""

import unittest
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

from stock_pick_lab.economics import _Portfolio
from stock_pick_lab.profit_metrics import sales_report
from tests.test_funding import audit, book, fixture, market_for, score
from tests.test_joint import audit as joint_audit
from tests.test_profit_metrics import REFERENCE, sale


class ForwardFundingTests(unittest.TestCase):
    def test_all_dates_use_original_probabilities_before_either_cost_path_runs(self):
        market = market_for(fixture(count=215))
        schedule = book(market, *range(199, 215))
        expected = joint_audit(market, schedule, open_dates=set())
        simulate = _Portfolio.step

        def replay(*args):
            fills = simulate(*args)
            # A notebook refresh during replay must not change selection or grading.
            for scores in schedule.values():
                for pair in scores.values():
                    pair.update(score(0, 0))
            return fills

        with patch.object(_Portfolio, "step", replay):
            observed = joint_audit(market, schedule)
        self.assertEqual(observed["coverage"], expected["coverage"])
        self.assertEqual(observed, expected)

    def test_rejects_another_listing_window_or_label_clock_even_with_identical_cash(self):
        market = market_for(fixture(count=210))
        schedule = book(market, 199)
        simulate = _Portfolio.step
        terminal = market.at(204).standard_decision
        for changed in ({"ticker": "XNAS:OTHER"}, {"day": market.sessions[205]}, {"_receipt": None},
                        {"label_available_at": None},
                        {"label_available_at": terminal + timedelta(microseconds=1)},
                        {"label_available_at": terminal - timedelta(microseconds=1)},
                        {"reason": "issuer_notice_exit", "notice_reviewed_on": market.sessions[203]}):
            def replay(*args, changed=changed):
                fill, = simulate(*args)
                return [replace(fill, **changed)]

            with self.subTest(changed=changed), patch.object(_Portfolio, "step", replay), self.assertRaises(ValueError):
                audit(market, schedule)

    def test_rejects_displaced_window_and_inconsistent_returns_even_on_empty_arms(self):
        market = market_for(fixture(count=210))
        schedule = book(market, 199)
        schedule[market.sessions[199]]["XNAS:007.A"] = score(.1)
        simulate = _Portfolio.step
        for field in ("mark", "return", "cash", "hit_rate", "wins", "block"):
            def replay(account, *args, field=field):
                fills = simulate(account, *args)
                if field == "mark":
                    account.marks[-1] = replace(account.marks[-1], signal=market.sessions[198])
                elif not fills:
                    if field == "return":
                        account.stats.windows[-1] = .5
                    elif field == "hit_rate":
                        account.stats.hit_rates[-1] = 0.
                    elif field == "wins":
                        account.stats.wins += 1
                    elif field == "block":
                        account.block = "unknown_exposure"
                    else:
                        account.cash += 1
                return fills

            with self.subTest(field=field), patch.object(_Portfolio, "step", replay), self.assertRaises(ValueError):
                audit(market, schedule)

    def test_changed_refusal_is_not_interchangeable_with_the_recorded_reason(self):
        data = fixture()
        data["bars"][2 * 200]["volume"] = 1
        market = market_for(data)
        schedule = book(market, 199)
        self.assertEqual(audit(market, schedule)["normal"]["original"]["outcomes"], {"entry_capacity": 1})
        simulate = _Portfolio.step

        def replay(*args):
            refused, = simulate(*args)
            return [type(refused)(refused.ticker, "unfilled", "open_gap", refused.day, proxy_quantity=0)]

        with patch.object(_Portfolio, "step", replay), self.assertRaises(ValueError):
            audit(market, schedule)

    def test_one_listing_per_signal_in_a_single_ledger(self):
        old = sale(0, "1", "101", .7, .6)
        changed = sale(0, "-2", "99", .7, .6, issuer="NEW")
        with self.assertRaises(ValueError):
            sales_report([old, changed], REFERENCE)
        subsequent = sale(7, "-2", "99", .7, .6, issuer="NEW")
        self.assertEqual(sales_report([old, subsequent], REFERENCE)["completed"], 2)
