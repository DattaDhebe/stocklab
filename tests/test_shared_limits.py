"""One original issuer, review and correlation history for a funded screen."""

import json
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab import economics, portfolio_risk
from tests.test_economics import Tape
from tests.test_evidence import fixture
from tests.test_funding import market_for
from tests.test_portfolio_risk import account, snapshot
from tests.test_quotes import stamp


def signal(venue=("XNAS", "America/New_York", "USD"), *, state="current"):
    data = fixture(*venue)
    first = data["listings"][0]
    second = dict(first, ticker=venue[0] + ":SECOND", issuer="SECOND", sector="materials")
    data["listings"].append(second)
    data["bars"].extend(dict(r, ticker=second["ticker"], issuer=second["issuer"])
                        for r in data["bars"][::2])
    sessions = data["sessions"]
    claim = {"ticker": first["ticker"], "issuer": first["issuer"], "sector": "mining",
             "received_at": sessions[198]["close"], "reviewed_at": sessions[198]["decision"],
             "expires_at": sessions[199 if state == "expired" else 203]["decision"]}
    data["sector_reviews"] = [claim]
    if state == "pending":
        claim["reviewed_at"] = sessions[200]["decision"]
    if state == "conflict":
        data["sector_reviews"].append(dict(claim, sector="transport"))
    return market_for(data)


def fund(market, account, rows, bars):
    vintage = market.at(204) if hasattr(market, "at") else None
    return account.step(market, 199, market.sessions[200:205], rows,
                        economics._terms(market, None, 100000), bars, vintage)


class SharedLimitTests(unittest.TestCase):
    def test_legacy_supplied_sector_is_bound_without_making_an_absent_sector_mandatory(self):
        for supplied in (True, False):
            data = fixture()
            if not supplied:
                del data["listings"][0]["sector"]
            market = market_for(data)
            rows = market.candidates(199)
            rows[0]["sector"] = "other"
            fill, = fund(market, economics._Portfolio(100000), rows, market.signal_series(199))
            self.assertEqual(fill.reason, "sector_unavailable" if supplied else "time")

    def test_omitted_or_substituted_sector_terms_cannot_reopen_one_listing(self):
        for venue in (("XNAS", "America/New_York", "USD"), ("NSE", "Asia/Kolkata", "INR"),
                      ("XTKS", "Asia/Tokyo", "JPY"), ("XLON", "Europe/London", "GBP")):
            for state in ("pending", "expired", "conflict", "current"):
                with self.subTest(venue=venue[0], state=state):
                    market = signal(venue, state=state)
                    rows = market.candidates(199)
                    self.assertEqual(rows[0]["sector_review"], state)
                    if state == "current":
                        rows[0]["sector"] = "unrelated"
                    else:
                        rows[0].pop("sector_review")
                    first, second = fund(market, economics._Portfolio(100000), rows, market.signal_series(199))
                    self.assertEqual((first.status, first.reason), ("skipped", "sector_unavailable"))
                    self.assertEqual(second.status, "completed")

    def test_future_expiry_and_new_claims_do_not_rewrite_the_original_decision(self):
        market = signal()
        rows = market.candidates(199)
        self.assertEqual(market.evidence.sector_reviews[rows[0]["ticker"]], "expired")
        source = market.evidence._source
        first, = source.sector_reviews
        later = source.calendar[market.sessions[199]].decision + timedelta(microseconds=1)
        source.sector_reviews += (first._replace(sector="new", received_at=later, reviewed_at=later),)
        results = fund(market, economics._Portfolio(100000), rows, market.signal_series(199))
        self.assertEqual([r.reason for r in results], ["time", "correlation_limit"])

    def test_shared_change_on_a_later_candidate_discards_the_entire_screen(self):
        for change in ("review", "earlier_row", "history"):
            with self.subTest(change=change):
                market = signal()
                rows = market.candidates(199)
                bars, source = market.signal_series(199), market.evidence._source
                account = economics._Portfolio(100000)
                correlated = economics._correlation_gate

                def gate(returns, held, change=change, source=source, rows=rows, bars=bars,
                         market=market, correlated=correlated):
                    if held:
                        if change == "review":
                            source.sector_reviews = ()
                        elif change == "earlier_row":
                            rows[0]["sector"] = "changed"
                        else:
                            del bars[rows[0]["ticker"]][market.sessions[100]]
                    return correlated(returns, held)

                with patch.object(economics, "_correlation_gate", gate), self.assertRaises(ValueError):
                    fund(market, account, rows, bars)
                self.assertFalse(account.marks or account.stats.windows or account.stats.states)
                self.assertEqual(account.cash, account.initial)

    def test_comparison_cannot_release_one_valid_cost_case_then_change_its_screen(self):
        market = signal()
        original = economics._Scenario.step

        def change(case, *args):
            original(case, *args)
            if case.terms.multiple == 1:
                market.evidence._source.sector_reviews = ()

        with patch.object(economics._Scenario, "step", change), self.assertRaises(ValueError):
            economics.compare_strategies(market)

    def test_ordinary_and_doubled_limits_reuse_one_review_and_one_return_series_per_name(self):
        market = signal()
        with (patch.object(economics, "_sector_snapshot", wraps=economics._sector_snapshot) as sectors,
              patch.object(economics, "_moves", wraps=economics._moves) as returns):
            result = economics.compare_strategies(market)
        self.assertEqual(result["windows"], 1)
        self.assertEqual(sectors.call_count, 1)
        self.assertEqual(returns.call_count, 2)

    def test_editing_an_earlier_cached_view_cannot_hide_an_identical_price_history(self):
        market = signal()
        control = economics.compare_strategies(market)
        prefix = market.at(199)
        prefix.bars = [replace(b, close=b.close + (.10 if i % 4 != 2 else -.10))
                       if b.key == "XNAS:SECOND" and b.date != prefix.as_of else b
                       for i, b in enumerate(prefix.bars)]
        replay = economics.compare_strategies(market)
        self.assertEqual(replay["context"]["input_id"], control["context"]["input_id"])
        for cost in ("normal", "doubled"):
            self.assertEqual(replay[cost]["shared_cash"]["outcomes"], {"time": 1, "correlation_limit": 1})
            self.assertEqual(replay[cost], control[cost])

    def test_invalid_pair_does_not_consume_a_reservation_or_poison_later_pairs(self):
        for close in (0, float("nan"), float("inf")):
            with self.subTest(close=close):
                tape = Tape(names=("A", "B", "C"))
                tape.edit(-11, "XNAS:A", close=101)
                tape.edit(-15, "XNAS:B", close=close)
                tape.edit(-21, "XNAS:C", close=101)
                result = fund(tape, economics._Portfolio(100000), tape.rows, tape.series)
                self.assertEqual([r.reason for r in result], ["time", "correlation_unknown", "time"])

    def test_nonfinite_pair_estimate_is_never_permission_to_add_exposure(self):
        for result in (float("nan"), float("inf"), -float("inf")):
            with patch.object(economics, "correlation", return_value=result):
                self.assertEqual(economics._correlation_gate([1, 2], [[1, 2]]), "correlation_unknown")


class SharedRiskTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "risk.json"
        self.path.write_text(json.dumps(account(snapshot(-60, 100), snapshot(0, 100))), encoding="utf8")

    def test_cached_classification_cannot_hide_a_disputed_holding_at_review(self):
        source = fixture(count=1)
        source["listings"].append(dict(source["listings"][0], issuer="OTHER", known_at=stamp(6)))
        market = market_for(source)
        original = portfolio_risk.review_risk(market, self.path)
        self.assertEqual([r["entry_check"] for r in original["reviews"]], ["withheld"] * 2)
        market.evidence.blocked.clear()
        self.assertEqual(portfolio_risk.review_risk(market, self.path), original)

    def test_edited_lot_cannot_make_an_ineligible_proposal_pass(self):
        market = market_for(fixture(count=1, lot_size=10))
        market.evidence.lots["XNAS:007.A"] = 1
        with self.assertRaisesRegex(ValueError, "lot"):
            portfolio_risk.review_risk(market, self.path)

    def test_reassignment_during_review_invalidates_every_comparison(self):
        market = market_for(fixture(count=1))
        compare = portfolio_risk._compare

        def reassign(*args):
            result = compare(*args)
            records = market.evidence._source.listings
            if len(records) == 1:
                records.append((records[0][0], "OTHER", *records[0][2:]))
            return result

        with patch.object(portfolio_risk, "_compare", reassign), self.assertRaises(ValueError):
            portfolio_risk.review_risk(market, self.path)
