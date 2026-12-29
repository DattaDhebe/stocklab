"""Retained decisions can restrict a proposal without hiding the value of holdings."""

import json
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.demo import write_evidence_demo
from stock_pick_lab.evidence import Evidence, _Manifest, load_evidence
from stock_pick_lab.portfolio_risk import review_risk, write_risk_demo
from tests.test_evidence import fixture
from tests.test_portfolio_risk import account, snapshot
from tests.test_quote_disputes import at, case, selection
from tests.test_quotes import SESSION, stamp
from tests.test_stop_budget import _OTHER, _book, _pair


def restored(version=2, times=(0,)):
    data = (_book(*[_pair(i) for i in times]) if version == 2 else account(*(snapshot(i, 100) for i in times)))
    data["proposal"]["entry_history"] = {
        "proposal_id": "REQUEST-1", "recovered_at": stamp(-4), "last_consumed_at": None,
        "steps": [], "decisions": [],
    }
    return data


def record(data, kind, **changes):
    proposal = data["proposal"]
    details = ({"event_at": stamp(-20), "received_at": stamp(-17), "replaced_at": None}
               if kind == "quote_refusal" else {"accepted": True})
    return {"proposal_id": "REQUEST-1", "id": "PRIVATE-STEP", "kind": kind, "issuer": proposal["issuer"],
            "ticker": proposal["ticker"], "observed_at": stamp(-15), **details, **changes}


class EntryHistoryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "example.json"
        source = fixture(count=1)
        source["listings"].append({**source["listings"][0], **_OTHER})
        self.market = Evidence(_Manifest(source), SESSION, None).market()

    def review(self, data, pin=None):
        original = json.dumps(data)
        self.path.write_text(original, encoding="utf8")
        report = review_risk(self.market, self.path, prior_risk_id=pin)
        self.assertEqual(self.path.read_text(encoding="utf8"), original)
        self.assertFalse(report["trading_authority"])
        output = json.dumps(report, allow_nan=False)
        self.assertNotIn("PRIVATE-STEP", output)
        self.assertNotIn("REQUEST-1", output)
        return report

    def withheld(self, row, reason):
        self.assertIsNone(row.get("joint_quantity"))
        self.assertTrue(any(issue.endswith("/" + reason) for issue in row["proposal_reasons"]))
        for side in ("primary", "secondary"):
            self.assertNotIn("proposal", row[side])
            self.assertTrue(row[side]["positions"])

    def test_volume_refusals_need_a_real_shortage_with_strict_quote_clocks(self):
        valid = {"session_volume": 7, "required_shares": 8}
        for invalid in (None, {}, {"required_shares": 3}, dict(valid, note="unverified"),
                        dict(valid, session_volume=None), dict(valid, session_volume=False),
                        dict(valid, session_volume=-1), dict(valid, required_shares=8.5),
                        dict(valid, required_shares=7), dict(valid, required_shares=6),
                        dict(valid, required_shares=10**15 + 1)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                data = restored()
                data["proposal"]["entry_history"]["steps"].append(record(data, "quote_refusal", shortage=invalid))
                self.review(data)
        for change in ({"event_at": None}, {"received_at": None}, {"replaced_at": "bad"},
                       {"received_at": stamp(-21)}, {"observed_at": stamp(-18)}, {"observed_at": stamp(6)}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                data = restored()
                item = record(data, "quote_refusal", shortage=valid, **change)
                data["proposal"]["entry_history"]["decisions"].append(item)
                self.review(data)
        for version, kind in ((1, "quote_refusal"), (2, "approval"), (2, "release")):
            with self.subTest(version=version, kind=kind), self.assertRaises(ValueError):
                data = restored(version=version)
                data["proposal"]["entry_history"]["steps"].append(record(data, kind, shortage=valid))
                self.review(data)

    def test_a_retained_terminal_decision_survives_another_approval(self):
        for version in (1, 2):
            for kind in ("rejection", "cancellation", "release", "expiry", "supersession", "fill"):
                data = restored(version, (-1, 0))
                history = data["proposal"]["entry_history"]
                history["steps"].append(record(data, kind, observed_at=stamp(-30 if kind == "rejection" else -5)))
                history["decisions"].append(record(data, "approval", id="old"))
                for row in self.review(data)["reviews"]:
                    self.assertEqual((row["status"], row["entry_check"]), ("clear", "proposal_unavailable"))
                    self.assertEqual(row["entry_history"]["terminal"], [kind])
                    self.withheld(row, "entry_closed")

    def test_failed_rejection_and_unrelated_proposals_do_not_cancel_the_current_check(self):
        data = restored()
        original = deepcopy(data)
        del original["proposal"]["entry_history"]
        plain = self.review(original)["reviews"][0]
        self.assertNotIn("entry_history", plain)
        history = data["proposal"]["entry_history"]
        history["steps"] = [record(data, "rejection", accepted=False),
                            record(data, "fill", proposal_id="UNRELATED"),
                            record(data, "quote_refusal", proposal_id="DIFFERENT", replaced_at=stamp(1))]
        history["decisions"] = history["steps"][:1]
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["joint_quantity"], plain["joint_quantity"])
        self.assertGreater(row["joint_quantity"], 0)
        self.assertEqual(row["entry_history"]["matched"], 1)
        self.assertIsNone(row["entry_history"]["last_consumed_at"])
        self.assertEqual(row["primary"], plain["primary"])

    def test_each_retained_clock_consumes_a_tied_quote_but_not_a_new_trade(self):
        for field in ("recovered_at", "last_consumed_at", "event_at", "observed_at", "received_at", "replaced_at"):
            with self.subTest(field=field):
                data = restored(times=(-1, 0))
                history = data["proposal"]["entry_history"]
                refusal = record(data, "quote_refusal")
                history["steps"].append(refusal)
                (history if field in history else refusal)[field] = stamp(-1)
                first, later = self.review(data)["reviews"]
                self.assertEqual(first["entry_history"]["last_consumed_at"], stamp(-1))
                self.assertTrue(first["entry_history"]["replayed_quote"])
                self.withheld(first, "entry_quote_consumed")
                self.assertFalse(later["entry_history"]["replayed_quote"])
                self.assertGreater(later["joint_quantity"], 0)

    def test_either_source_must_advance_even_without_a_surviving_evaluation(self):
        for side in ("primary", "secondary"):
            data = restored()
            history = data["proposal"]["entry_history"]
            history["recovered_at"] = "2025-01-05T11:59:59.00000000001-05:00"
            history["decisions"].append(record(data, "quote_refusal", event_at=None, received_at=None))
            quote = data["snapshots"][0][side]["quotes"][1]
            quote["event_at"] = stamp(-1)
            row = self.review(data)["reviews"][0]
            self.withheld(row, "entry_quote_consumed")
            self.assertEqual(row["entry_history"]["last_consumed_at"], "2025-01-05T16:59:59.00000000001+00:00")
            quote["event_at"] = stamp(-1, 1)
            self.assertGreater(self.review(data)["reviews"][0]["joint_quantity"], 0)

    def test_marker_alone_and_ordinary_budget_checks_survive_recovery(self):
        data = restored(1, (-1, 0))
        data["proposal"]["entry_history"]["last_consumed_at"] = stamp(-1)
        data["proposal"]["quantity"] = 20
        first, second = self.review(data)["reviews"]
        self.withheld(first, "entry_quote_consumed")
        self.assertEqual(second["entry_check"], "insufficient_cash")
        data["snapshots"][1] = snapshot(0, 90)
        self.assertEqual(self.review(data)["reviews"][1]["entry_check"], "suspended")

    def test_conflicting_copies_stay_withheld_and_old_pin_requires_original_records(self):
        data = restored(times=(-1, 0))
        history = data["proposal"]["entry_history"]
        history["steps"].append(record(data, "quote_refusal"))
        history["decisions"].append(record(data, "quote_refusal", received_at=stamp(-12)))
        first = self.review(dict(data, snapshots=data["snapshots"][:1]))
        full = self.review(data, first["risk_id"])
        self.assertEqual(first["reviews"], full["reviews"][:1])
        for row in full["reviews"]:
            self.withheld(row, "entry_history_conflict")
        history["decisions"].clear()
        with self.assertRaises(ValueError):
            self.review(data, first["risk_id"])

    def test_one_matching_receipt_closes_without_a_step_and_preserves_holding_limits(self):
        data = restored()
        history = data["proposal"]["entry_history"]
        history["decisions"].append(record(data, "fill"))
        data["snapshots"] = [_pair(held=90)]
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["entry_check"], "suspended")
        self.assertEqual(row["entry_history"]["decision_only"], 1)
        self.assertTrue(row["primary"]["positions"][0]["stop_reached"])
        self.withheld(row, "entry_closed")

    def test_failed_and_successful_copies_do_not_cancel_each_other_out(self):
        data = restored()
        history = data["proposal"]["entry_history"]
        history["decisions"].append(record(data, "rejection", accepted=False))
        history["steps"].append(record(data, "rejection"))
        row = self.review(data)["reviews"][0]
        self.withheld(row, "entry_closed")
        self.withheld(row, "entry_history_conflict")
        history["steps"].append(record(data, "approval"))
        with self.assertRaises(ValueError):
            self.review(data)

    def test_missing_partial_quote_fields_cannot_erase_a_later_clock(self):
        data = restored()
        history = data["proposal"]["entry_history"]
        history["steps"].append(record(data, "quote_refusal", received_at=None))
        history["decisions"].append(record(data, "quote_refusal", replaced_at=stamp(1)))
        row = self.review(data)["reviews"][0]
        self.withheld(row, "entry_quote_consumed")
        self.assertEqual(row["entry_history"]["matched"], 1)
        self.assertEqual(row["entry_history"]["last_consumed_at"], stamp(1))

    def test_replacement_trade_and_delivery_each_consume_their_own_instant(self):
        for version in (1, 2):
            for field in ("replacement_event_at", "replacement_received_at"):
                with self.subTest(version=version, field=field):
                    data = restored(version, (-1, 0))
                    history = data["proposal"]["entry_history"]
                    refusal = record(data, "quote_refusal", replacement_event_at=None, replacement_received_at=None)
                    refusal[field] = stamp(-1)
                    history["decisions"].append(refusal)
                    first, later = self.review(data)["reviews"]
                    self.withheld(first, "entry_quote_consumed")
                    self.assertEqual(first["entry_history"]["last_consumed_at"], stamp(-1))
                    self.assertNotIn("malformed_clocks", first["entry_history"])
                    self.assertIn("proposal", later["primary"])

    def test_damaged_refusal_requires_both_trades_after_the_first_comparison(self):
        for field, damaged in (("observed_at", None), ("received_at", "broken"), ("event_at", []),
                               ("replaced_at", 1), ("replacement_event_at", {}),
                               ("replacement_received_at", "2025-01-05T16:59:30-00:00")):
            with self.subTest(field=field):
                data = restored(times=(-20, -15, 0))
                history = data["proposal"]["entry_history"]
                history["recovered_at"] = stamp(-40)
                refusal = record(data, "quote_refusal", observed_at=stamp(-18), replacement_event_at=stamp(-24),
                                 replacement_received_at=stamp(-22))
                refusal[field] = damaged
                history["steps"].append(refusal)
                first, tie, later = self.review(data)["reviews"]
                for row in (first, tie):
                    self.withheld(row, "entry_quote_consumed")
                    self.assertEqual(row["entry_history"]["last_consumed_at"], first["compared_at"])
                    self.assertEqual(row["entry_history"]["malformed_clocks"], 1)
                self.assertGreater(later["joint_quantity"], 0)
                self.assertFalse(later["entry_history"]["replayed_quote"])

    def test_damaged_copies_keep_the_other_clocks_and_preserve_conflicts(self):
        data = restored(times=(-20, 0))
        history = data["proposal"]["entry_history"]
        history["recovered_at"] = stamp(-40)
        refusal = record(data, "quote_refusal", replacement_event_at=stamp(-21), replacement_received_at="bad")
        history["steps"].append(refusal)
        history["decisions"].append(dict(refusal, received_at="damaged", replacement_received_at=stamp(-18)))
        reviewed = self.review(data)
        first, later = reviewed["reviews"]
        self.assertEqual(first["entry_history"]["malformed_clocks"], 2)
        self.assertEqual(first["entry_history"]["matched"], 1)
        self.assertGreater(later["joint_quantity"], 0)
        refusal["replacement_event_at"] = stamp(-21).replace("+00:00", ".000000001Z")
        with self.assertRaises(ValueError):
            self.review(data, reviewed["risk_id"])
        for row in self.review(data)["reviews"]:
            self.withheld(row, "entry_history_conflict")

    def test_damaged_refusal_cannot_erase_a_stop_or_delay_another_proposal(self):
        data = restored()
        history = data["proposal"]["entry_history"]
        refused = record(data, "quote_refusal", observed_at="damaged", replaced_at=stamp(1))
        history["decisions"].append(dict(refused, proposal_id="unrelated"))
        row = self.review(data)["reviews"][0]
        self.assertGreater(row["joint_quantity"], 0)
        self.assertIsNone(row["entry_history"]["last_consumed_at"])
        self.assertNotIn("malformed_clocks", row["entry_history"])
        history["steps"].append(refused)
        data["snapshots"] = [_pair(held=90)]
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["entry_check"], "suspended")
        self.assertTrue(row["primary"]["positions"][0]["stop_reached"])
        self.assertEqual(row["entry_history"]["malformed_clocks"], 1)

    def test_refusal_recovery_does_not_waive_cutoff_schema_identity_or_decision_checks(self):
        data = restored()
        history = data["proposal"]["entry_history"]
        refused = record(data, "quote_refusal", event_at="damaged")
        future = stamp(5).replace("+00:00", ".000000001Z")
        for invalid in (dict(refused, received_at=future), dict(refused, observed_at=future),
                        dict(refused, replacement_event_at=future, replacement_received_at=None),
                        dict(refused, replacement_event_at=stamp(-12)), dict(refused, issuer="OTHER"),
                        record(data, "approval", observed_at="bad"), record(data, "release", observed_at=None)):
            history["steps"] = [invalid]
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.review(data)

    def test_future_records_wrong_identity_and_untyped_flags_are_invalid(self):
        for changes in ({"issuer": "OTHER"}, {"ticker": "XNAS:ELSE"}, {"accepted": 1}, {"kind": "unknown"},
                        {"observed_at": stamp(6)}, {"observed_at": "2025-01-05T16:59:59-00:00"}, {"extra": 1}):
            data = restored()
            data["proposal"]["entry_history"]["steps"].append(dict(record(data, "rejection"), **changes))
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.review(data)
        for field in ("last_consumed_at", "recovered_at"):
            data = restored()
            data["proposal"]["entry_history"][field] = stamp(6)
            with self.assertRaises(ValueError):
                self.review(data)

    def test_documented_retained_step_withholds_only_the_first_uk_quote(self):
        text = (Path(__file__).parents[1] / "docs/portfolio_risk.md").read_text(encoding="utf8")
        section = text.split("## Review retained entry decisions", 1)[1]
        example = json.loads(section.split("```json\n", 1)[1].split("```", 1)[0])
        evidence = self.path.with_name("evidence.json")
        write_evidence_demo(evidence, "uk")
        write_risk_demo(self.path, "uk", sizing=True)
        data = json.loads(self.path.read_text(encoding="utf8"))
        self.market = load_evidence(evidence, date.fromisoformat(data["session"])).market()
        data["proposal"].update(example)
        result = self.review(data)
        self.assertEqual([r["joint_quantity"] for r in result["reviews"]], [None, 99, 36])

    def test_a_changed_selection_prevents_sizing_without_hiding_loss_limits(self):
        for offset in (-2, -3):
            source, pair = case(offset)
            data = account(pair)
            data["session"] = pair["session"]
            day = date.fromisoformat(data["session"])
            self.market = Evidence(_Manifest(source), day, None).market()
            self.assertEqual(self.review(data)["reviews"][0]["entry_check"], "within_limits")
            source["bars"].append(dict(source["bars"][-6], volume=1, received_at=pair["compared_at"]))
            self.market = Evidence(_Manifest(source), day, None).market()
            row = self.review(data)["reviews"][0]
            self.withheld(row, "selection_changed")
            self.assertEqual(row["selection"]["first_changed"], "quote")
            self.assertEqual((row["status"], row["entry_check"]), ("clear", "proposal_unavailable"))
            for side in ("primary", "secondary"):
                pair[side]["quotes"][0]["price"] = 90
            self.assertEqual(self.review(data)["status"], "suspended")

    def test_a_supplied_selection_cannot_disappear_or_change_after_an_earlier_mark(self):
        source, second = case()
        first = deepcopy(second)
        first["compared_at"] = at(source, -5)
        for side in ("primary", "secondary"):
            first[side]["reported_at"] = at(source, -8)
            first[side]["quotes"][0].update(event_at=at(source, -10), received_at=at(source, -9))
        data = account(first, second)
        data["session"] = first["session"]
        self.market = Evidence(_Manifest(source), date.fromisoformat(data["session"]), None).market()
        self.assertEqual(self.review(data)["status"], "clear")
        second["listings"][0]["selection"] = selection(source, -3)
        with self.assertRaises(ValueError):
            self.review(data)
        del second["listings"][0]["selection"]
        with self.assertRaises(ValueError):
            self.review(data)
        del data["proposal"]
        with self.assertRaises(ValueError):
            self.review(data)
