"""A visible bonus on a held lot can explain a discontinuity without resolving the sale."""

import json
import unittest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_account import Account
from tests.test_bonus_outcomes import _bonus
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer
from tests.test_slot_replay import cli


def held(index=254, *, late=False):
    data = fixture(count=270)
    _bonus(data, index)
    if late:
        data["actions"][0]["known_at"] = data["sessions"][index]["decision"]
    tape = market(data)
    view = tape.at(252).market(selector="full")
    book = Account(Decimal(100000), _terms(view, None, 100000), "rank", False, {}, "original", 0, track=True)
    row = offer(tape, 252)
    slots = {(str(view.as_of), row["ticker"], row["issuer"]): {"rank": 1, "screen_rank": 8}}
    book.close(view)
    book.reserve(view, [row], tape.sessions[253:268], {})
    for i in range(253, index + 1):
        view = tape.at(i).market(selector="full")
        book.close(view)
    return book, view, slots


class ActionAuditTests(unittest.TestCase):
    def test_reconciles_actual_cash_and_held_units_even_when_events_are_hidden(self):
        from stock_pick_lab.action_audit import bonus_halt, price_halt

        book, view, slots = held()
        before = deepcopy(book.report(None, None))
        row = bonus_halt(book, view, slots)
        estimate = price_halt(row, book.terms, Decimal(100000))
        self.assertEqual(estimate["status"], "conditional")
        self.assertEqual(estimate["screen_rank"], 8)
        self.assertEqual(estimate["conditional_quantity"], book.lots[0].plan["quantity"] * 2)
        self.assertEqual(Decimal(estimate["required_proceeds"]), book.lots[0].position.cost)
        self.assertEqual(Decimal(estimate["cash"]), book.cash)
        self.assertFalse(estimate["credited"] or estimate["execution_verified"])
        self.assertEqual(book.report(None, None), before)
        self.assertIsNone(price_halt(row, book.terms, None)["shortfall"])
        self.assertIsNone(price_halt(row, book.terms, None)["at_least_control"])

    def test_no_inference_from_unheld_late_or_other_positions(self):
        from stock_pick_lab.action_audit import bonus_halt

        self.assertIsNone(bonus_halt(*held(253)))
        late = bonus_halt(*held(late=True))
        self.assertEqual((late["status"], late["reason"]), ("unavailable", "action_timing"))
        book, view, slots = held()
        book.lots.append(book.lots[0])
        self.assertEqual(bonus_halt(book, view, slots)["reason"], "other_open_orders_or_holdings")
        book.halt["ticker"] = "XNAS:OTHER"
        self.assertIsNone(bonus_halt(book, view, slots))

    def test_disputed_prior_price_or_wrong_cash_cannot_create_a_comparison(self):
        from stock_pick_lab.action_audit import bonus_halt

        book, view, slots = held()
        del view.series[book.halt["ticker"]][book.last]
        self.assertEqual(bonus_halt(book, view, slots)["reason"], "unavailable_prices")
        book, view, slots = held()
        book.cash += Decimal("0.01")
        with self.assertRaisesRegex(ValueError, "cash"):
            bonus_halt(book, view, slots)
        book, view, slots = held()
        book.lots[0].position._lot.shares += 1
        with self.assertRaisesRegex(ValueError, "holding"):
            bonus_halt(book, view, slots)

    def test_every_demo_venue_counts_one_event_and_keeps_both_cost_paths_open(self):
        for venue in ("us", "uk", "india", "japan"):
            with self.subTest(venue=venue), TemporaryDirectory() as tmp:
                demo = cli("demo", "--format", "bonus-replay", "--market", venue, "--output", str(Path(tmp) / "book"))
                args = ["replay-horizons", "--book", demo["book"], "--study-id", demo["study_id"],
                        "--selector", "full", "--as-of", demo["as_of"], "--evidence", demo["evidence"],
                        "--funded-horizons", "--slot-study"]
                result = cli(*args)
                summary = result["slot_review"]["action_audit"]
                self.assertEqual((summary["distinct_events"], summary["halts"], summary["compared"]), (1, 2, 2))
                self.assertEqual(summary["below_control"] + summary["at_least_control"], 2)
                self.assertFalse(summary["credited"] or summary["training_allowed"])
                for case in result["funded"]["scenarios"]:
                    if case["horizon"] == "positional":
                        self.assertNotIn("action_audit", case)
                        continue
                    record = case["action_audit"]["affordable"]
                    self.assertEqual(record["ex_date"], demo["ex_date"])
                    self.assertTrue(record["raw_change_pct"] < -40 < record["adjusted_change_pct"])
                    self.assertEqual(case["slot_sales"]["affordable"]["completed"], 0)
                    self.assertFalse(case["affordable"]["complete"])
                    self.assertIsNone(case["affordable_vs_original"])
                    self.assertIsNone(record["reason"])
                json.dumps(result, allow_nan=False)
                if venue == "us":
                    hidden = cli(*args, "--detail-limit", "0")
                    self.assertEqual(hidden["funded"]["comparison_id"], result["funded"]["comparison_id"])
                    self.assertEqual(hidden["slot_review"], result["slot_review"])
