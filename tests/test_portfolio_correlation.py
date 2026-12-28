"""Optional proposal limits on paired returns at the preceding decision."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.portfolio_risk import review_risk
from tests.test_evidence import fixture
from tests.test_portfolio_risk import account, snapshot
from tests.test_quotes import SESSION, stamp
from tests.test_stop_budget import _OTHER, _book, _pair

_HELD = {"ticker": "XNAS:007.A", "issuer": "CITY"}
_EXTRA = {"ticker": "XNAS:H", "issuer": "HILL"}
_LIMIT = "max_abs_correlation_bps"


def _capped(*snapshots, limit=8000):
    book = _book(*snapshots)
    book["proposal"][_LIMIT] = limit
    return book


class PortfolioCorrelationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "account.json"
        self.source = fixture(count=23)
        self.days = self.source["sessions"]
        self.today = self.days[-1]["date"]
        for day in self.days:
            day.update(calendar_known_at=self.days[0]["open"], calendar_expires_at="2025-03-01T00:00:00Z")
        self.source["listings"].append({**self.source["listings"][0], **_OTHER})
        bars = self.source["bars"]
        bars.extend(dict(b, **_OTHER) for b in bars[::2])
        self.path_for(_OTHER, 10)
        self.path_for(_HELD, 5)

    def path_for(self, listing, overlap):
        # Both series have ten +50% moves and ten flat days. Sharing nine
        # moves gives +0.8, one gives -0.8. Prices round-trip exactly in JSON.
        rows = [r for r in self.source["bars"] if r["ticker"] == listing["ticker"]]
        values = [17, 1]
        for i in range(20):
            moved = i < overlap or 10 <= i < 20 - overlap
            values.append(values[-1] * (1.5 if moved else 1))
        values.append(111)
        for row, value in zip(rows, values, strict=True):
            row.update(open=value, low=value - .25, high=value + .25, close=value)
        return rows

    def review(self, book, prior=None):
        market = Evidence(_Manifest(self.source), date.fromisoformat(self.today), None).market()
        self.path.write_text(json.dumps(book).replace(str(SESSION), self.today), encoding="utf-8")
        return review_risk(market, self.path, prior_risk_id=prior)

    def test_either_sign_blocks_at_the_exact_magnitude_ceiling(self):
        around = ((7999, "limit"), (8000, "limit"), (8001, "clear"))
        for overlap, coefficient in ((9, .8), (1, -.8), (10, 1), (0, -1)):
            self.path_for(_HELD, overlap)
            cases = around if abs(coefficient) < 1 else ((10000, "limit"),)
            for limit, expected in cases:
                with self.subTest(coefficient=coefficient, limit=limit):
                    row, = self.review(_capped(limit=limit))["reviews"]
                    audit = row["correlation"]
                    self.assertEqual((audit["status"], audit[_LIMIT]), (expected, limit))
                    self.assertEqual((audit["first_session"], audit["last_session"]),
                                     (self.days[1]["date"], self.days[-2]["date"]))
                    self.assertTrue(audit["reference_id"])
                    pair, = audit["pairs"]
                    self.assertEqual((pair["ticker"], pair["issuer"]), ("XNAS:007.A", "CITY"))
                    self.assertEqual((pair["observations"], pair["status"]), (20, expected))
                    self.assertAlmostEqual(pair["coefficient"], coefficient)
                    self.assertEqual(row["status"], "clear")
                    if expected == "clear":
                        self.assertIsNone(pair["reason"])
                        self.assertEqual(row["joint_quantity"], 10)
                    else:
                        self.assertIn("XNAS:007.A/correlation_limit", row["proposal_reasons"])
                        self.assertEqual(row["entry_check"], "proposal_unavailable")
                        self.assertIsNone(row["joint_quantity"])

    def test_only_21_preceding_closes_count_and_zero_is_measured(self):
        rows = self.path_for(_HELD, 5)
        for index in (0, -1):
            rows[index].update(volume=0)
        row, = self.review(_capped(limit=1))["reviews"]
        pair, = row["correlation"]["pairs"]
        self.assertEqual((pair["observations"], pair["coefficient"], pair["status"]), (20, 0, "clear"))
        rows[1]["volume"] = 0
        row, = self.review(_capped(limit=1))["reviews"]
        pair, = row["correlation"]["pairs"]
        self.assertEqual((pair["observations"], pair["coefficient"], pair["status"]), (0, None, "unknown"))
        self.assertTrue(pair["reason"])
        self.assertIsNone(row["joint_quantity"])

    def test_constant_active_closes_cannot_supply_a_zero_correlation(self):
        for bar in self.path_for(_OTHER, 10)[1:-1]:
            bar.update(open=40, low=39, high=41, close=40)
        row, = self.review(_capped())["reviews"]
        pair, = row["correlation"]["pairs"]
        self.assertEqual((pair["status"], pair["coefficient"]), ("unknown", None))
        self.assertTrue(pair["reason"])
        self.assertIn("XNAS:007.A/correlation_unknown", row["proposal_reasons"])
        self.assertIsNone(row["joint_quantity"])

    def test_one_missing_holding_history_does_not_hide_the_good_pair_or_balances(self):
        self.source["listings"].append({**self.source["listings"][0], **_EXTRA})
        book = _capped()
        book["positions"].append({**book["positions"][0], **_EXTRA, "quantity": 1})
        snapshot, = book["snapshots"]
        snapshot["listings"].append(_EXTRA.copy())
        for side in ("primary", "secondary"):
            quotes = snapshot[side]["quotes"]
            quotes.append({**quotes[0], **_EXTRA})
        row, = self.review(book)["reviews"]
        self.assertEqual(row["correlation"]["status"], "unknown")
        pairs = {p["ticker"]: p for p in row["correlation"]["pairs"]}
        self.assertEqual((pairs["XNAS:007.A"]["status"], pairs["XNAS:H"]["status"]), ("clear", "unknown"))
        self.assertIn("XNAS:H/correlation_unknown", row["proposal_reasons"])
        self.assertEqual((row["status"], row["reasons"], row["joint_quantity"]), ("clear", [], None))
        for side in ("primary", "secondary"):
            self.assertEqual(row[side]["equity"], "2100")
            self.assertEqual(len(row[side]["positions"]), 2)
            self.assertNotIn("proposal", row[side])

    def test_prior_price_correction_invalidates_only_comparisons_that_can_see_it(self):
        rows = self.path_for(_HELD, 5)
        when = stamp(-60).replace(str(SESSION), self.today)
        self.source["bars"].append(dict(rows[-2], revision=1, received_at=when, high=121, close=121))
        a, b = self.review(_capped(_pair(-120), _pair()))["reviews"]
        self.assertEqual((a["correlation"]["status"], a["joint_quantity"]), ("clear", 10))
        self.assertEqual((b["correlation"]["status"], b["joint_quantity"]), ("unknown", None))
        self.assertIn("XNAS:007.A/correlation_unknown", b["proposal_reasons"])
        self.assertEqual(a["primary"]["positions"], b["primary"]["positions"])

    def test_unusable_dividend_adjustment_blocks_only_affected_intervals(self):
        event = dict(_HELD, kind="dividend", ex_date=self.days[-3]["date"],
                     known_at=self.days[0]["decision"], amount=100)
        self.source["actions"].append(event)
        row, = self.review(_capped())["reviews"]
        pair, = row["correlation"]["pairs"]
        self.assertEqual((pair["status"], pair["reason"]), ("unknown", "holding_actions_unavailable"))
        self.assertIsNone(row["joint_quantity"])
        self.assertEqual(row["primary"]["equity"], "2000")
        # On the first close the payment affects only prices before this window.
        event["ex_date"] = self.days[1]["date"]
        self.assertEqual(self.review(_capped())["reviews"][0]["joint_quantity"], 10)

    def test_repeated_receipt_and_new_action_have_different_effects(self):
        when = stamp(-60).replace(str(SESSION), self.today)
        bars = self.path_for(_OTHER, 10)
        self.source["bars"].append(dict(bars[-2], received_at=when))
        book = _capped(_pair(-120), _pair())
        self.assertEqual([r["joint_quantity"] for r in self.review(book)["reviews"]], [10, 10])
        self.source["actions"].append(dict(_OTHER, kind="split", numerator=2, denominator=1,
                                           known_at=when, ex_date=self.days[-2]["date"]))
        early, late = self.review(book)["reviews"]
        self.assertEqual((early["joint_quantity"], late["joint_quantity"]), (10, None))
        self.assertEqual(late["correlation"]["pairs"][0]["reason"], "proposal_reference_changed")

    def test_short_prior_calendar_retains_loss_checks(self):
        self.source["sessions"] = self.days[-21:]
        self.source["bars"] = [r for r in self.source["bars"] if r["date"] >= self.days[2]["date"]]
        row, = self.review(_capped(_pair(held=90)))["reviews"]
        self.assertEqual(row["correlation"]["status"], "unknown")
        self.assertIsNone(row["correlation"]["first_session"])
        self.assertEqual(row["entry_check"], "suspended")

    def test_a_blocked_proposal_cannot_erase_reached_stops_or_prior_loss_breaches(self):
        self.path_for(_HELD, 0)
        book = _capped(_pair(-120, held=90), _pair(-60, held=80), _pair())
        result = self.review(book)
        first, second, _ = result["reviews"]
        self.assertEqual(result["first_breaches"], {"daily_loss": first["compared_at"],
                                                   "drawdown": second["compared_at"]})
        for row, equity in zip(result["reviews"], ("1900", "1800", "2000"), strict=True):
            self.assertIn("XNAS:007.A/correlation_limit", row["proposal_reasons"])
            self.assertEqual((row["status"], row["entry_check"], row["joint_quantity"]),
                             ("suspended", "suspended", None))
            self.assertEqual(row["unresolved_holdings"], ["XNAS:007.A"])
            self.assertEqual(row["secondary"]["equity"], equity)
        self.assertTrue(first["primary"]["positions"][0]["stop_reached"])

    def test_limit_and_reference_are_bound_to_the_saved_prefix(self):
        book = _capped(_pair(-120))
        initial = self.review(book)
        book["snapshots"].append(_pair())
        extended = self.review(book, initial["risk_id"])
        self.assertTrue(extended["prior_verified"])
        self.assertEqual(extended["reviews"][0], initial["reviews"][0])
        book["proposal"][_LIMIT] += 1
        with self.assertRaisesRegex(ValueError, "prior"):
            self.review(book, initial["risk_id"])
        book["proposal"][_LIMIT] -= 1
        self.path_for(_HELD, 9)
        with self.assertRaisesRegex(ValueError, "prior"):
            self.review(book, initial["risk_id"])

    def test_only_format_two_proposals_can_request_a_strict_integer_ceiling(self):
        self.assertNotIn("correlation", self.review(_book())["reviews"][0])
        for invalid in (None, 0, -1, 10001, True, 8000.0, "8000"):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                self.review(_capped(limit=invalid))
        version_one = account(snapshot(0, 100))
        version_one["proposal"][_LIMIT] = 8000
        holding = _book()
        holding["positions"][0][_LIMIT] = 8000
        for book in (version_one, holding):
            with self.assertRaises(ValueError):
                self.review(book)
