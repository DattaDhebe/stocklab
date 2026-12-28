"""Fictional receipts for checking executed prints against completed market bars."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.portfolio_risk import review_risk
from tests.test_evidence import fixture
from tests.test_portfolio_risk import account, snapshot
from tests.test_quotes import SESSION, stamp
from tests.test_stop_budget import _book, _pair


def _held(*pairs, entry=True):
    data = _book(*pairs)
    position = data["positions"][0]
    position["opened_at"] = stamp(-420)
    if entry:
        # Raw print differs from the execution basis of 101.
        position["entry_print"] = {"event_at": stamp(-422), "received_at": stamp(-421),
                                   "price": 100, "quantity": 10}
    return data


def _bar(start=-480, end=-420, **changes):
    return {"ticker": "XNAS:007.A", "issuer": "CITY", "opened_at": stamp(-420),
            "start": stamp(start), "end": stamp(end), "low": 95, "high": 100, "volume": 10,
            "observed_at": stamp(end), "received_at": stamp(end + 1), **changes}


def _trade(pair, side="primary", size=5):
    pair[side]["quotes"][0]["trade_size"] = size
    return pair


class TradeBarTests(unittest.TestCase):
    def setUp(self):
        source = fixture(count=1)
        proposal = _book()["proposal"]
        source["listings"].append({**source["listings"][0], "ticker": proposal["ticker"],
                                   "issuer": proposal["issuer"]})
        source.pop("cost_bps")
        source["charges"] = {
            "version": 1, "buy": [{"name": "purchase", "fixed": .145, "increment": .001}],
            "sell": [{"name": "sale", "fixed": 4.5, "increment": .01}],
        }
        self.source = source
        self.market = Evidence(_Manifest(source), SESSION, None).market()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "risk.json"

    def review(self, data, prior=None):
        self.path.write_text(json.dumps(data), encoding="utf-8")
        return review_risk(self.market, self.path, prior_risk_id=prior)

    def test_bar_covers_raw_entry_not_slipped_basis_and_cannot_trigger_stop(self):
        pair = _pair(-300)
        pair["trade_bars"] = [_bar()]
        report = self.review(_held(pair))
        row = report["reviews"][0]
        self.assertEqual(row["trade_audit"], {"retained": 1, "checked": 1, "forming": 0,
                                              "pending": 0, "conflicts": 0})
        self.assertEqual((row["status"], row["joint_quantity"]), ("clear", 10))
        for side in ("primary", "secondary"):
            mark = row[side]["positions"][0]
            self.assertEqual(mark["entry_debit"], "1012")
            self.assertIs(mark["stop_reached"], False)
        self.assertFalse(report["trading_authority"])

    def test_same_session_holding_reserves_the_higher_rounded_stop_bill(self):
        # The purchase and sale each owe less than half a unit when billed
        # separately. Their combined turnover crosses the rounding threshold.
        self.source["charges"].update(version=2, session=[{"name": "duty", "bps": 4, "increment": 1}])
        self.market = Evidence(_Manifest(self.source), SESSION, None).market()
        data = _held(_pair(-300))
        before = self.review(_book(_pair(-300)))["reviews"][0]["primary"]["positions"][0]
        now = self.review(data)["reviews"][0]["primary"]["positions"][0]
        self.assertEqual(before["stop_proceeds"], "955.02")
        self.assertEqual(now["stop_proceeds"], "954.02")
        self.assertEqual(now["open_risk"], "57.98")
        data["positions"][0]["entry"] = None
        missing = self.review(data)["reviews"][0]
        self.assertIsNone(missing["primary"]["positions"][0]["stop_proceeds"])
        self.assertIsNone(missing["primary"]["mark_to_stop"])
        self.assertIsNone(missing["joint_quantity"])

    def test_closed_print_conflict_remains_after_the_quote_recovers(self):
        first = _pair(-300)
        first["trade_bars"] = [_bar(high=99)]
        report = self.review(_held(first, _pair(-180)))
        row, later = report["reviews"]
        self.assertIn("XNAS:007.A/entry_price_outside_bar", row["reasons"])
        self.assertEqual(row["trade_audit"]["conflicts"], 1)
        for review in (row, later):
            self.assertEqual(review["status"], "withheld")
            self.assertIsNone(review["joint_quantity"])

    def test_bar_ending_at_event_excludes_it_and_next_bar_includes_it(self):
        first = _trade(_pair(-300))
        first["trade_bars"] = [_bar(-360, -300, high=99, volume=1)]
        second = _pair(-180)
        second["trade_bars"] = [_bar(-300, -240, low=100, volume=5)]
        report = self.review(_held(first, second, entry=False))
        before, after = report["reviews"]
        self.assertEqual(before["trade_audit"], {"retained": 1, "checked": 0, "forming": 0,
                                                 "pending": 1, "conflicts": 0})
        self.assertEqual(after["trade_audit"], {"retained": 1, "checked": 1, "forming": 0,
                                                "pending": 0, "conflicts": 0})
        self.assertEqual(after["joint_quantity"], 10)

    def test_delayed_forming_bar_cannot_dispute_a_print_until_observed_closed(self):
        first = _trade(_pair(-300), "secondary")
        second, third = _pair(-180), _pair(-60)
        second["trade_bars"] = [_bar(-300, -240, high=99, observed_at=stamp(-241), received_at=stamp(-179))]
        third["trade_bars"] = [_bar(-300, -240, high=99, observed_at=stamp(-170), received_at=stamp(-65))]
        report = self.review(_held(first, second, third, entry=False))
        _, forming, closed = report["reviews"]
        self.assertEqual(forming["trade_audit"], {"retained": 1, "checked": 0, "forming": 1,
                                                  "pending": 1, "conflicts": 0})
        self.assertEqual((forming["status"], forming["joint_quantity"]), ("clear", 10))
        self.assertEqual(closed["trade_audit"]["conflicts"], 1)
        self.assertIn("XNAS:007.A/secondary_price_outside_bar", closed["reasons"])
        self.assertEqual(closed["status"], "withheld")
        self.assertIsNone(closed["joint_quantity"])

    def test_cumulative_prints_and_missing_current_quotes_preserve_prefix_and_size_dispute(self):
        first = _trade(_trade(_pair(-300), "secondary", 2), "primary", 8)
        first["trade_bars"] = [_bar()]
        prior = self.review(_held(first))
        second = _pair(-180)
        for side in ("primary", "secondary"):
            second[side]["quotes"].pop(0)
        second["trade_bars"] = [_bar(-300, -240, volume=7)]
        data = _held(first, second)
        result = self.review(data, prior["risk_id"])
        self.assertTrue(result["prior_verified"])
        before, after = result["reviews"]
        self.assertEqual(before, prior["reviews"][0])
        self.assertEqual(before["trade_audit"]["pending"], 2)
        self.assertEqual(after["trade_audit"]["retained"], 3)
        self.assertEqual(after["trade_audit"]["conflicts"], 1)
        self.assertIn("XNAS:007.A/primary_size_above_volume", after["reasons"])
        self.assertNotIn("XNAS:007.A/secondary_size_above_volume", after["reasons"])
        self.assertIn("XNAS:007.A/secondary_missing", after["reasons"])
        self.assertIsNone(after["joint_quantity"])
        self.assertEqual(after["status"], "withheld")
        for change in ("entry", "quote", "bar"):
            edited = deepcopy(data)
            start = edited["snapshots"][0]
            if change == "entry":
                edited["positions"][0]["entry_print"]["price"] = 99
            elif change == "quote":
                start["primary"]["quotes"][0]["trade_size"] = 9
            else:
                start["trade_bars"][0]["volume"] += 1
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "prior"):
                self.review(edited, prior["risk_id"])

    def test_disputed_print_cannot_clear_an_earlier_daily_loss_breach(self):
        first = _trade(_pair(-300, held=90))
        second = _pair(-180)
        second["trade_bars"] = [_bar(-300, -240)]
        report = self.review(_held(first, second, entry=False))
        row = report["reviews"][-1]
        self.assertEqual(report["first_breaches"]["daily_loss"], first["compared_at"])
        self.assertEqual(row["status"], "suspended")
        self.assertIsNone(row["joint_quantity"])
        self.assertIn("XNAS:007.A/primary_price_outside_bar", row["reasons"])

    def test_each_valid_quote_marks_its_own_stop_even_with_a_pending_print(self):
        for side in ("primary", "secondary"):
            first = _trade(_pair(-300, held=97), side)
            first[side]["quotes"][0]["price"] = 96
            second = _pair(-180)
            second["trade_bars"] = [_bar(-300, -240)]
            with self.subTest(side=side):
                mark, recovered = self.review(_held(first, second, entry=False))["reviews"]
                for source in ("primary", "secondary"):
                    self.assertIs(mark[source]["positions"][0]["stop_reached"], source == side)
                self.assertEqual(recovered["trade_audit"]["conflicts"], 0)
                self.assertEqual(recovered["entry_check"], "protection_unresolved")
                self.assertIsNone(recovered["joint_quantity"])

    def test_disputed_current_trade_cannot_establish_a_loss_or_hide_an_independent_stop(self):
        for second_price, unresolved in ((97, []), (96, ["XNAS:007.A"])):
            pair = _trade(_pair(-300, held=96), size=50)
            pair["secondary"]["quotes"][0]["price"] = second_price
            pair["trade_bars"] = [_bar(-301, -299)]
            data = _held(pair)
            data["daily_loss_bps"] = 100
            report = self.review(data)
            review = report["reviews"][0]
            self.assertEqual(review["unresolved_holdings"], unresolved)
            self.assertEqual(report["first_breaches"], {})
            self.assertEqual(review["status"], "withheld")
            self.assertIsNone(review["primary"])
            self.assertIsNone(review["secondary"])

    def test_prior_dispute_allows_new_loss_check_but_no_proposal_on_either_feed(self):
        first = _trade(_pair(-300), size=20)
        second = _pair(-180, held=90)
        second["trade_bars"] = [_bar(-300, -240)]
        result = self.review(_held(first, second, _pair(-60)))
        self.assertEqual(result["first_breaches"]["daily_loss"], second["compared_at"])
        for review in result["reviews"][1:]:
            self.assertEqual(review["status"], "suspended")
            self.assertIsNone(review["joint_quantity"])
            for side in ("primary", "secondary"):
                self.assertNotIn("proposal", review[side])

    def test_repeated_closed_bars_cannot_multiply_or_reverse_a_conflict(self):
        first, second = _pair(-300), _pair(-180)
        first["trade_bars"] = [_bar(high=99, volume=1)]
        second["trade_bars"] = [dict(first["trade_bars"][0], received_at=stamp(-181))]
        data = _held(first, second)
        data["positions"][0]["entry_print"]["price"] = 100.25
        result = self.review(data)
        self.assertNotIn("entry_print", json.dumps(result, allow_nan=False))
        review = result["reviews"][-1]
        self.assertEqual(review["trade_audit"]["conflicts"], 1)
        self.assertEqual(len(review["reasons"]), 2)
        for replacement in (_bar(), _bar(-490, -425)):
            second["trade_bars"] = [replacement]
            with self.assertRaisesRegex(ValueError, "Ambiguous"):
                self.review(data)

    def test_delayed_trade_can_match_an_already_observed_bar(self):
        first, second = _pair(-300), _trade(_pair(-240))
        first["trade_bars"] = [_bar(-300, -299, high=99)]
        second["primary"]["quotes"][0]["event_at"] = stamp(-300, 1)
        result = self.review(_held(first, second, entry=False))
        earlier, later = result["reviews"]
        self.assertEqual(earlier["trade_audit"]["checked"], 0)
        self.assertEqual(later["trade_audit"]["conflicts"], 1)
        self.assertIsNone(later["joint_quantity"])

    def test_bar_requires_matching_lot_session_units_and_receipt_chronology(self):
        for change in ({"opened_at": stamp(-420).replace("+00:00", ".0000000001+00:00")},
                       {"ticker": "XNAS:NEW"}, {"issuer": "GROVE"}, {"start": stamp(-10801)},
                       {"end": stamp(1)}, {"start": stamp(-420)}, {"end": stamp(-481)},
                       {"received_at": stamp(-421)}, {"received_at": stamp(-294)},
                       {"low": 101}, {"low": 0}, {"volume": True}, {"volume": -1},
                       {"volume": 1.5}, {"unit_scale": .01}):
            pair = _pair(-300)
            pair["trade_bars"] = [{**_bar(), **change}]
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.review(_held(pair))
        for bars in ([], None, [_bar()]):
            pair = _pair(-300)
            pair["trade_bars"] = bars
            with self.subTest(bars=bars), self.assertRaises(ValueError):
                self.review(_book(pair) if bars else _held(pair))

    def test_sum_distinct_trades_on_each_feed_without_adding_the_two_feeds(self):
        for size, conflicts in ((4, 0), (6, 2)):
            first = _trade(_trade(_pair(-300), size=6), "secondary", 6)
            second = _trade(_trade(_pair(-289), size=size), "secondary", 4)
            third = _pair(-180)
            third["trade_bars"] = [_bar(-300, -240, volume=10)]
            data = _held(first, second, third, entry=False)
            report = self.review(data)
            earlier, pending, final = report["reviews"]
            self.assertEqual((earlier["status"], pending["status"]), ("clear", "clear"))
            self.assertEqual(final["trade_audit"]["checked"], 4)
            self.assertEqual(final["trade_audit"]["conflicts"], conflicts)
            if conflicts:
                self.assertEqual(final["reasons"], ["XNAS:007.A/primary_total_size_above_volume"])
                self.assertIsNone(final["joint_quantity"])
            else:
                self.assertEqual(final["joint_quantity"], 10)

    def test_trade_clocks_require_known_offsets_before_quote_normalization(self):
        for key in ("event_at", "received_at"):
            pair = _trade(_pair(-300))
            quote = pair["primary"]["quotes"][0]
            quote[key] = quote[key].replace("+00:00", "-00:00")
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.review(_held(pair))

    def test_entry_and_later_prints_require_distinct_clocks_and_positive_sizes(self):
        for change in ({"event_at": stamp(-10801)}, {"event_at": stamp(-420)},
                       {"received_at": stamp(-419)}, {"quantity": True}, {"quantity": 0},
                       {"quantity": 1.25}, {"price": False}, {"price": 0}):
            data = _held(_pair(-300))
            data["positions"][0]["entry_print"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.review(data)
        for value in (True, 0, 1.25, -1, None):
            with self.subTest(size=value), self.assertRaises(ValueError):
                self.review(_held(_trade(_pair(-300), size=value)))
        for fault in ("missing_event", "report_scale", "proposal", "before_open", "at_open",
                      "late_open", "no_open", "legacy"):
            pair = _trade(_pair(-300), "secondary")
            data = _held(pair, entry=False)
            position = data["positions"][0]
            if fault == "missing_event":
                pair["secondary"]["quotes"][0].pop("event_at")
            elif fault == "report_scale":
                pair["secondary"]["unit_scale"] = .01
            elif fault == "proposal":
                pair["secondary"]["quotes"][1]["trade_size"] = 1
            elif fault == "no_open":
                position.pop("opened_at")
            elif fault == "legacy":
                data = account(snapshot(-300, 100))
                data["positions"][0]["opened_at"] = stamp(-420)
            else:
                position["opened_at"] = stamp({"before_open": -299, "at_open": -300, "late_open": -294}[fault])
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                self.review(data)
