"""A restored quote refusal is evidence of an unresolved paper exit, never a fill."""

import json
import unittest
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.portfolio_risk import review_risk
from stock_pick_lab.quotes import review_quotes
from tests.test_evidence import fixture
from tests.test_portfolio_risk import account
from tests.test_stop_budget import _OTHER, _book, _pair


def at(seconds):
    return (datetime(2025, 1, 6, 21, tzinfo=UTC) + timedelta(seconds=seconds)).isoformat()


def refusal(**changes):
    return {"id": "s1", "lot_id": "lot1", "proposal_id": "pick1", "opened_at": at(-8000),
            "ticker": "XNAS:007.A", "issuer": "CITY", "trigger": "stop", "reason": "volume",
            "event_at": at(-120), "received_at": at(-119), "decided_at": at(-118), **changes}


class ExitHistoryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "review.json"
        source = fixture(count=2)
        source["listings"].append({**source["listings"][0], **_OTHER})
        prior, today = source["sessions"]
        today["actions_reviewed_at"] = at(-600)
        self.market = Evidence(_Manifest(source), date.fromisoformat(today["date"]), None).market()
        self.history = {"lot_id": "lot1", "proposal_id": "pick1", "opened_at": at(-8000),
                        "steps": [refusal()], "decisions": []}
        self.terms = {"signal_date": prior["date"], "input_id": self.market.at(0).input_id,
                      "observed_at": prior["decision"], "stop": 96, "target": 105,
                      "pending": None, "exit_history": self.history}

    def pair(self, price, seconds=0):
        data = _pair(held=price)
        data.update(session=str(self.market.as_of), compared_at=at(seconds + 5))
        data["listings"][0]["protection"] = self.terms
        for side in ("primary", "secondary"):
            data[side]["reported_at"] = at(seconds + 2)
            for quote in data[side]["quotes"]:
                quote.update(event_at=at(seconds), received_at=at(seconds + 1))
        return data

    def quote(self, pair):
        self.path.write_text(json.dumps(pair), encoding="utf8")
        result = review_quotes(self.market, self.path)
        self.assertFalse(result["trading_authority"])
        return result["rows"][0]["protection"]

    def book(self, version, *pairs, pin=None):
        data = _book(*pairs)
        if version == 1:
            data = account(*pairs)
            data["proposal"].update(_OTHER, stop=35)
        data["session"] = str(self.market.as_of)
        self.path.write_text(json.dumps(data), encoding="utf8")
        return review_risk(self.market, self.path, prior_risk_id=pin)

    def test_detached_step_preserves_unresolved_volume_without_reconstructing_a_sale(self):
        result = self.quote(self.pair(100))
        self.assertEqual((result["status"], result["trigger"]), ("withheld", None))
        audit = result["exit_history"]
        self.assertEqual((audit["unmatched_steps"], audit["unmatched_decisions"]), (1, 0))
        self.assertTrue(audit["same_session_volume_required"])
        self.assertFalse(audit["replayed_quote"])
        for price, trigger in ((96, "stop"), (105, "target")):
            result = self.quote(self.pair(price))
            self.assertEqual((result["status"], result["trigger"]), ("observed", trigger))
            self.assertTrue(result["exit_history"]["same_session_volume_required"])

    def test_both_events_must_be_strictly_after_quote_receipt_and_retry_decision(self):
        self.history["steps"].append(refusal(id="s2", event_at=at(-45), received_at=at(-40),
                                             reason="price_limit", decided_at="2025-01-06T15:59:50-05:00"))
        for side in ("primary", "secondary"):
            pair = self.pair(88)
            pair[side]["quotes"][0]["event_at"] = at(-10)
            result = self.quote(pair)
            self.assertTrue(result["exit_history"]["replayed_quote"])
            self.assertIsNone(result["trigger"])
            self.assertEqual(result["status"], "withheld")
            row = self.book(1, pair)["reviews"][0]
            self.assertEqual(row["status"], "withheld")
            self.assertIsNone(row["primary"])
        self.assertEqual(self.quote(self.pair(88, -9))["trigger"], "stop")
        self.history["steps"][1].update(received_at=at(0), decided_at=at(0))
        self.assertIsNone(self.quote(self.pair(88))["trigger"])

    def test_matching_parent_requires_all_terms_and_equivalent_instants(self):
        self.history["decisions"] = [refusal(status="refused", opened_at="2025-01-06T13:46:40-05:00")]
        self.terms["pending"] = "stop"
        result = self.quote(self.pair(100))
        self.assertEqual((result["status"], result["trigger"]), ("pending", "stop"))
        self.assertEqual(result["exit_history"]["unmatched_steps"], 0)
        self.history["decisions"][0].update(trigger="target")
        result = self.quote(self.pair(100))
        self.assertEqual((result["status"], result["trigger"]), ("withheld", None))
        self.assertEqual(result["exit_history"]["unmatched_decisions"], 1)
        self.terms["pending"] = None
        self.history["decisions"][0].update(trigger="stop")
        self.assertIsNone(self.quote(self.pair(100))["trigger"])

    def test_orphan_quote_receipt_and_submicrosecond_retry_both_consume_their_clocks(self):
        self.history["steps"] = [refusal(received_at=at(-60), decided_at=None)]
        self.assertIsNone(self.quote(self.pair(90, -60))["trigger"])
        self.assertEqual(self.quote(self.pair(90, -59))["trigger"], "stop")
        self.history["steps"][0].update(reason="price_limit")
        with self.assertRaises(ValueError):
            self.quote(self.pair(90))
        self.history["steps"][0].update(decided_at="2025-01-06T20:59:50.0000001Z")
        audit = self.quote(self.pair(90, -10))["exit_history"]
        self.assertTrue(audit["replayed_quote"])
        self.assertEqual(audit["last_consumed_at"], "2025-01-06T20:59:50.0000001+00:00")

    def test_parent_without_step_prevents_a_rebound_from_restoring_access(self):
        self.history["steps"].clear()
        self.history["decisions"] = [refusal(status="refused")]
        self.terms["pending"] = "stop"
        result = self.quote(self.pair(100))
        self.assertEqual((result["status"], result["trigger"]), ("withheld", None))
        self.assertEqual(result["exit_history"]["unmatched_decisions"], 1)
        self.assertEqual(self.book(1, self.pair(100))["reviews"][0]["entry_check"], "protection_unresolved")

    def test_malformed_or_wrong_lot_history_is_rejected_even_on_a_new_breach(self):
        original = deepcopy(self.history)
        for changes in ({"ticker": "XNAS:ELSE"}, {"issuer": "OTHER"}, {"lot_id": "lot2"},
                        {"proposal_id": "pick2"}, {"opened_at": at(-7999)}, {"event_at": at(-8001)},
                        {"received_at": at(-130)}, {"decided_at": "2025-01-06T23:57:59+03:00"},
                        {"decided_at": at(6)}, {"reason": "filled"}, {"trigger": "trend"}, {"id": ""}):
            self.terms["exit_history"] = {**original, "steps": [refusal(**changes)]}
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.quote(self.pair(90))
        for steps in ([], [refusal(), refusal()], [refusal(), refusal(id="s2")]):
            self.terms["exit_history"] = {**original, "steps": steps}
            with self.assertRaises(ValueError):
                self.quote(self.pair(90))

    def test_halt_new_exposure_on_another_ticker_but_keep_losses_and_restarts_visible(self):
        for version in (1, 2):
            clear = self.pair(100, -30)
            first = self.book(version, clear)
            row = first["reviews"][0]
            self.assertEqual(row["entry_check"], "protection_unresolved")
            self.assertIsNone(row.get("joint_quantity"))
            self.assertEqual(row["primary"]["equity"], "2000")
            self.assertNotIn("proposal", row["primary"])
            later = self.book(version, clear, self.pair(85), pin=first["risk_id"])
            self.assertEqual(later["status"], "suspended")
            self.assertEqual(later["reviews"][-1]["protection"]["XNAS:007.A"]["trigger"], "stop")
            changed = deepcopy(clear)
            changed["listings"][0]["protection"].pop("exit_history")
            with self.assertRaisesRegex(ValueError, "prior risk ID"):
                self.book(version, changed, pin=first["risk_id"])

    def test_legacy_quote_without_history_has_no_recovery_fields(self):
        self.terms.pop("exit_history")
        result = self.quote(self.pair(96))
        self.assertNotIn("exit_history", result)
        self.assertEqual((result["status"], result["trigger"]), ("observed", "stop"))
