"""Sector evidence may block a new reservation without canceling an earlier sale."""

import unittest

from stock_pick_lab.economics import _Portfolio, _terms, compare_strategies
from tests.test_economics import Tape
from tests.test_evidence import fixture
from tests.test_funding import market_for


def reviewed_market(received, reviewed, expires):
    data = fixture(count=215)
    listing, = data["listings"]
    del listing["sector"]
    sessions = data["sessions"]
    data["sector_reviews"] = [{
        "ticker": listing["ticker"], "issuer": listing["issuer"], "sector": "utilities",
        "received_at": sessions[received]["close"], "reviewed_at": sessions[reviewed]["decision"],
        "expires_at": sessions[expires]["decision"],
    }]
    return market_for(data)


class SectorFundingTests(unittest.TestCase):
    def test_unavailable_reviews_block_only_shared_capital_at_both_costs(self):
        tape = Tape()
        legacy = compare_strategies(tape)
        for state in ("pending", "expired", "conflict"):
            tape.rows[0].update(sector=None, sector_review=state)
            result = compare_strategies(tape)
            for cost in ("normal", "doubled"):
                with self.subTest(state=state, cost=cost):
                    account = result[cost]["shared_cash"]
                    self.assertEqual(account["outcomes"], {"sector_unavailable": 1})
                    self.assertEqual((account["skipped"], account["unresolved"]), (1, 0))
                    self.assertEqual(account["ending_cash"], 100000)
                    self.assertEqual(result[cost]["top_3"], legacy[cost]["top_3"])
                    self.assertEqual(result[cost]["eligible_pool"], legacy[cost]["eligible_pool"])
        tape.rows[0].update(sector="utilities", sector_review="current")
        self.assertEqual(compare_strategies(tape)["normal"]["shared_cash"], legacy["normal"]["shared_cash"])

    def test_unavailable_offer_consumes_no_cash_or_correlation_slot(self):
        tape = Tape(names=("A", "B"))
        tape.rows[0].update(sector=None, sector_review="expired")
        tape.rows[1].update(sector="materials", sector_review="current")
        terms = _terms(tape, None, 100000)
        book = _Portfolio(100000)
        first, second = book.step(tape, 199, tape.sessions[200:], tape.rows, terms, tape.series, None)
        self.assertEqual((first.status, first.reason, first.day), ("skipped", "sector_unavailable", tape.sessions[199]))
        self.assertEqual((second.status, second.quantity), ("completed", 99))
        self.assertEqual(book.cash, book.initial + second.profit)

    def test_current_review_and_legacy_classification_share_one_sector_limit(self):
        tape = Tape(names=("A", "B"))
        for i, row in enumerate(tape.rows):
            row["sector"] = "utilities"
            tape.edit(-10 - i, row["ticker"], close=101)
        expected = compare_strategies(tape)["normal"]["shared_cash"]
        self.assertEqual(expected["completed"], 1)
        tape.rows[0]["sector_review"] = "current"
        self.assertEqual(compare_strategies(tape)["normal"]["shared_cash"], expected)
        tape.rows[0]["sector"] = "materials"
        self.assertEqual(compare_strategies(tape)["normal"]["shared_cash"]["completed"], 2)

    def test_existing_funding_halt_keeps_priority(self):
        tape = Tape(n=10)
        tape.edit(5, volume=0)
        terms = _terms(tape, None, 100000)
        book = _Portfolio(100000)
        book.step(tape, 199, tape.sessions[200:205], tape.rows, terms, tape.series, None)
        self.assertEqual(book.block, "unknown_exposure")
        tape.rows[0].update(sector=None, sector_review="pending")
        blocked, = book.step(tape, 204, tape.sessions[205:], tape.rows, terms, tape.series, None)
        self.assertEqual(blocked.reason, "unknown_exposure")
        self.assertIsNone(book.report()["ending_cash"])

    def test_late_receipt_preserves_exit_and_completed_review_reopens_funding(self):
        market = reviewed_market(202, 209, 214)
        self.assertNotIn("sector_review", market.candidates(199)[0])
        self.assertEqual(market.candidates(204)[0]["sector_review"], "pending")
        self.assertEqual(market.candidates(209)[0]["sector_review"], "current")
        result = compare_strategies(market)
        for cost in ("normal", "doubled"):
            account = result[cost]["shared_cash"]
            self.assertEqual(account["outcomes"], {"time": 2, "sector_unavailable": 1})
            self.assertEqual(account["complete_windows"], 3)
            self.assertIsNone(account["halt"])
            self.assertEqual(result[cost]["top_3"]["completed"], 3)

    def test_exact_review_and_expiry_at_signal_decisions(self):
        market = reviewed_market(198, 199, 204)
        self.assertEqual(market.candidates(199)[0]["sector_review"], "current")
        self.assertEqual(market.candidates(204)[0]["sector_review"], "expired")
        result = compare_strategies(market)["normal"]
        self.assertEqual(result["shared_cash"]["outcomes"], {"time": 1, "sector_unavailable": 2})
        self.assertEqual(result["top_3"]["completed"], 3)
