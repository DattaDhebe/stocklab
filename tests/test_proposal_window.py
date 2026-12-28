"""Check the common expiry of a proposed paper position and its frozen holdings."""

import unittest
from datetime import date
from unittest.mock import patch

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.portfolio_risk import _review
from tests import test_risk_entry_review as fixtures
from tests.test_portfolio_risk import account, snapshot
from tests.test_quotes import SESSION, stamp
from tests.test_stop_budget import _book, _pair


class ProposalWindowTests(unittest.TestCase):
    def setUp(self):
        case = self.case = fixtures.RiskEntryReviewTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.review = case.review

    def cover(self, data):
        data["proposal"]["require_holding_reviews"] = True
        own = self.case.coverage(data)
        for position in data["positions"]:
            if position["ticker"] != own["ticker"]:
                self.case.source["entry_reviews"].append(
                    dict(own, ticker=position["ticker"], issuer=position["issuer"])
                )
        return self.case.source["entry_reviews"]

    def window(self, row, deadline=None):
        result = row["proposal_window"]
        self.assertEqual(result["status"], "available" if deadline else "withheld")
        self.assertEqual(result["expires_at"], deadline)

    def test_only_an_opted_in_proposal_requests_the_shared_window(self):
        for data in (account(snapshot(-120, 100)), _book(_pair(-120))):
            proposal = data["proposal"]
            self.cover(data)
            proposal["require_holding_reviews"] = False
            for own in (False, True):
                proposal["require_entry_review"] = own
                row, = self.review(data)["reviews"]
                self.assertEqual("entry_review" in row, own)
                self.assertNotIn("holding_reviews", row)
                self.assertNotIn("proposal_window", row)
            for bad in (0, 1, "yes", [], {}, None):
                proposal["require_holding_reviews"] = bad
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    self.review(data)
            proposal["require_holding_reviews"] = True
            proposal["require_entry_review"] = False
            with self.assertRaises(ValueError):
                self.review(data)
            del proposal["require_holding_reviews"]
            data["positions"][0]["require_holding_reviews"] = True
            with self.assertRaises(ValueError):
                self.review(data)

    def test_both_formats_include_the_proposal_and_every_held_ticker(self):
        for data in (account(snapshot(-120, 100)), _book(_pair(-120))):
            self.cover(data)
            for explicit in (False, True):
                if explicit:
                    data["proposal"]["require_entry_review"] = True
                with self.subTest(version=data["format"], explicit=explicit):
                    row, = self.review(data)["reviews"]
                    self.assertEqual(row["entry_check"], "within_limits")
                    self.assertEqual(row["entry_review"]["expires_at"], stamp())
                    ticker = data["positions"][0]["ticker"]
                    self.assertEqual(set(row["holding_reviews"]), {ticker})
                    held = row["holding_reviews"][ticker]
                    self.assertEqual(held["status"], "covered")
                    if data["format"] == 1:
                        self.assertEqual(held, row["entry_review"])
                    else:
                        self.assertNotEqual(held["review_id"], row["entry_review"]["review_id"])
                    self.window(row, stamp(-30, 1))

    def test_expiry_uses_the_oldest_trade_even_with_a_new_receipt(self):
        for side in ("primary", "secondary"):
            for index in (0, 1):
                data = _book(_pair(-120))
                self.cover(data)
                pair = data["snapshots"][0]
                trade = pair[side]["quotes"][index]
                # Compare at -115. The older price is exactly 90 seconds old.
                trade["event_at"] = stamp(-205)
                with self.subTest(side=side, listing=index):
                    row, = self.review(data)["reviews"]
                    self.window(row, stamp(-115, 1))
                    self.assertEqual(row["joint_quantity"], 10)
                    pair["compared_at"] = stamp(-115, 1)
                    late, = self.review(data)["reviews"]
                    self.window(late)
                    self.assertIsNone(late["joint_quantity"])
                    self.assertEqual(late["status"], "withheld" if index == 0 else "clear")

    def test_held_review_source_and_basis_expire_at_the_declared_instant(self):
        for field in ("expires_at", "source_expires_at", "basis_expires_at"):
            data = _book(_pair(-60), _pair(-30))
            own, held = self.cover(data)
            held[field] = stamp(-25)
            with self.subTest(field=field):
                a, b = self.review(data)["reviews"]
                self.window(a, stamp(-25))
                self.assertEqual(a["entry_review"]["expires_at"], stamp())
                self.assertEqual(a["holding_reviews"][held["ticker"]]["expires_at"], stamp(-25))
                self.window(b)
                self.assertEqual(b["compared_at"], stamp(-25))
                self.assertEqual(b["holding_reviews"][held["ticker"]]["reason"], "review_expired")
                self.assertIn(held["ticker"] + "/entry_review_unavailable", b["proposal_reasons"])
                self.assertIsNone(b["joint_quantity"])
                self.assertEqual(b["primary"]["equity"], "2000")
                own["expires_at"] = stamp(-35)
                self.window(self.review(data)["reviews"][0], stamp(-35))

    def test_closing_boundaries_end_a_window_even_when_all_prices_are_new(self):
        for end in (-25, 0):
            data = _book(_pair(end - 10), _pair(end - 5))
            self.cover(data)
            self.case.today.update(quote_open=stamp(-60), quote_close=stamp(end))
            with self.subTest(end=end):
                a, b = self.review(data)["reviews"]
                self.window(a, stamp(end))
                self.window(b)
                self.assertEqual(b["compared_at"], stamp(end))
                self.assertIsNone(b["joint_quantity"])

    def test_a_preopening_holding_price_affects_only_the_proposal(self):
        self.case.today.update(quote_open=stamp(-60), quote_close=stamp())
        for side in ("primary", "secondary"):
            data = _book(_pair(-60), _pair(-30))
            _, held = self.cover(data)
            data["snapshots"][0][side]["quotes"][0]["event_at"] = stamp(-61, 999999)
            with self.subTest(side=side):
                early, fresh = self.review(data)["reviews"]
                self.window(early)
                self.assertEqual(early["status"], "clear")
                self.assertEqual(early["entry_check"], "proposal_unavailable")
                self.assertIn(f"{held['ticker']}/{side}_event_before_quote_open", early["proposal_reasons"])
                self.assertEqual(early[side]["equity"], "2000")
                self.assertNotIn("proposal", early[side])
                self.window(fresh, stamp())

    def test_a_missing_or_conflicting_review_cannot_be_replaced_by_the_other_listing(self):
        data = _book(_pair(-60))
        own, held = self.cover(data)
        for missing, present in ((own, held), (held, own)):
            for records, reason in (([present], "review_missing"),
                                    ([present, missing, dict(missing, complete=False)], "review_conflict")):
                self.case.source["entry_reviews"] = records
                with self.subTest(ticker=missing["ticker"], reason=reason):
                    row, = self.review(data)["reviews"]
                    self.window(row)
                    self.assertEqual(row["status"], "clear")
                    self.assertIn(missing["ticker"] + "/entry_review_unavailable", row["proposal_reasons"])
                    self.assertIsNone(row["joint_quantity"])
                    affected = row["entry_review"] if missing is own else row["holding_reviews"][held["ticker"]]
                    self.assertEqual(affected["reason"], reason)

    def test_multiple_positions_all_limit_the_window(self):
        data = _book(_pair(-120))
        other = {"ticker": "XNAS:SECOND", "issuer": "SECOND"}
        source = self.case.source
        source["listings"].append({**source["listings"][0], **other})
        position = data["positions"][0]
        position["quantity"] = 5
        data["positions"].append({**position, **other})
        pair = data["snapshots"][0]
        pair["listings"].append(other)
        for side in ("primary", "secondary"):
            pair[side]["quotes"].append({**pair[side]["quotes"][0], **other})
        _, first, second = self.cover(data)
        second["basis_expires_at"] = stamp(-100)
        for _ in range(2):
            row, = self.review(data)["reviews"]
            self.assertEqual(set(row["holding_reviews"]), {first["ticker"], second["ticker"]})
            self.window(row, stamp(-100))
            data["positions"].reverse()
            pair["listings"].reverse()
            for side in ("primary", "secondary"):
                pair[side]["quotes"].reverse()

    def test_only_visible_requested_reviews_affect_a_restarted_prefix(self):
        data = _book(_pair(-120))
        _, held = self.cover(data)
        source = self.case.source
        other = {"ticker": "XNAS:UNRELATED", "issuer": "UNRELATED"}
        source["listings"].append({**source["listings"][0], **other})
        before = self.review(data)
        source["entry_reviews"].extend([
            {**held, **other, "complete": False},
            dict(held, received_at=stamp(-90), reviewed_at=stamp(-85), complete=False),
        ])
        source["entry_reviews"].reverse()
        data["snapshots"].append(_pair(-75))
        extended = self.review(data, before["risk_id"])
        self.assertTrue(extended["prior_verified"])
        self.assertEqual(before["reviews"][0], extended["reviews"][0])
        self.window(extended["reviews"][1])
        # Even a change outside the binding minimum must change the prefix.
        held["expires_at"] = stamp(3601)
        with self.assertRaisesRegex(ValueError, "prior"):
            self.review(data, before["risk_id"])

    def test_reread_detects_an_edit_to_only_the_held_review(self):
        data = _book(_pair(-120))
        _, held = self.cover(data)

        def edit(market, *args, **kwargs):
            result = _review(market, *args, **kwargs)
            source = market.evidence._source
            source.entry_reviews = tuple(r for r in source.entry_reviews if r.ticker != held["ticker"])
            return result

        with patch("stock_pick_lab.portfolio_risk._review", edit), self.assertRaisesRegex(ValueError, "changed"):
            self.review(data)

    def test_no_window_for_reduced_size_or_unresolved_protection(self):
        reduced = _book(_pair(-60))
        reduced["proposal"]["quantity"] = 100
        self.cover(reduced)
        row, = self.review(reduced)["reviews"]
        self.assertEqual(row["entry_check"], "size_reduced")
        self.window(row)
        for data in (account(snapshot(-60, 100)), _book(_pair(-60))):
            self.cover(data)
            prior = self.case.prior
            evidence = Evidence(_Manifest(self.case.source), date.fromisoformat(prior["date"]), None)
            data["snapshots"][0]["listings"][0]["protection"] = {
                "signal_date": prior["date"], "input_id": evidence.input_id, "observed_at": prior["decision"],
                "stop": 96, "target": 110, "pending": "stop",
            }
            row, = self.review(data)["reviews"]
            self.assertEqual(row["entry_check"], "protection_unresolved")
            self.window(row)

    def test_legacy_account_must_include_protection_on_a_different_listing(self):
        pair = _pair(-60)
        data = account(pair)
        data["proposal"].update(pair["listings"][1], stop=35)
        self.cover(data)
        baseline, = self.review(data)["reviews"]
        self.assertEqual(baseline["entry_check"], "within_limits")
        self.window(baseline, stamp())
        prior = self.case.prior
        evidence = Evidence(_Manifest(self.case.source), date.fromisoformat(prior["date"]), None)
        held = pair["listings"][0]
        held["protection"] = {
            "signal_date": prior["date"], "input_id": evidence.input_id, "observed_at": prior["decision"],
            "stop": 96, "target": 110, "pending": "stop",
        }
        row, = self.review(data)["reviews"]
        self.assertEqual(row["status"], "clear")
        self.assertEqual(row["protection"][held["ticker"]]["status"], "pending")
        self.assertEqual(row["entry_check"], "protection_unresolved")
        self.window(row)

    def test_announced_action_blocks_a_window_without_clearing_an_existing_loss(self):
        data = _book(_pair(-60, held=90), _pair(-30))
        _, held = self.cover(data)
        self.case.source["actions"] = [{
            "ticker": held["ticker"], "issuer": held["issuer"], "kind": "split", "ex_date": str(SESSION),
            "numerator": 2, "denominator": 1, "known_at": self.case.prior["decision"],
        }]
        result = self.review(data)
        self.assertEqual(result["first_breaches"], {"daily_loss": stamp(-55)})
        for row in result["reviews"]:
            self.assertEqual(row["holding_reviews"][held["ticker"]]["reason"], "action_announced")
            self.assertEqual(row["status"], "suspended")
            self.assertIsNone(row["joint_quantity"])
            self.window(row)
