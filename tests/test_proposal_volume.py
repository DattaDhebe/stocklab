"""Synthetic proposal receipts and cumulative session readings for a paper risk review."""

import json
import unittest
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.demo import write_evidence_demo
from stock_pick_lab.evidence import Evidence, _Manifest, load_evidence
from stock_pick_lab.portfolio_risk import review_risk, write_risk_demo
from tests.test_entry_history import record, restored
from tests.test_evidence import fixture
from tests.test_quotes import SESSION, stamp
from tests.test_stop_budget import _OTHER


def approval(data, volume=100, *, event=-20, **changes):
    quote = {"event_at": stamp(event), "received_at": stamp(event + 1), "session_volume": volume}
    item = record(data, "approval", approval_quote=quote, **changes)
    history = data["proposal"]["entry_history"]
    for source in ("steps", "decisions"):
        history[source].append(deepcopy(item))
    return history


def readings(pair, primary, secondary):
    for side, value in (("primary", primary), ("secondary", secondary)):
        pair[side]["quotes"][1]["session_volume"] = value


class ProposalVolumeTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "risk.json"
        source = fixture(count=1)
        source["listings"].append({**source["listings"][0], **_OTHER})
        self.market = Evidence(_Manifest(source), SESSION, None).market()

    def review(self, data, prior=None):
        original = json.dumps(data)
        self.path.write_text(original, encoding="utf8")
        result = review_risk(self.market, self.path, prior_risk_id=prior)
        self.assertEqual(self.path.read_text(encoding="utf8"), original)
        self.assertFalse(result["trading_authority"])
        self.assertNotRegex(json.dumps(result, allow_nan=False), "PRIVATE-STEP|REQUEST-1|approval_quote")
        return result

    def restricted(self, row, reason):
        self.assertEqual((row["status"], row["entry_check"]), ("clear", "proposal_unavailable"))
        self.assertIn(_OTHER["ticker"] + "/" + reason, row["proposal_reasons"])
        self.assertIsNone(row["joint_quantity"])
        for side in ("primary", "secondary"):
            self.assertNotIn("proposal", row[side])
            self.assertEqual(row[side]["equity"], "2000")

    def test_session_high_survives_a_decline_a_gap_and_restart(self):
        data = restored(times=(-4, -3, -2, -1, 0))
        approval(data, 100)
        for pair, value in zip(data["snapshots"], (150, 120, None, 145, 150), strict=True):
            readings(pair, value, 110)
        prefix = self.review({**data, "snapshots": data["snapshots"][:2]})
        result = self.review(data, prefix["risk_id"])
        self.assertTrue(result["prior_verified"])
        self.assertEqual(result["reviews"][:2], prefix["reviews"])
        first, lower, absent, still_lower, recovered = result["reviews"]
        self.assertEqual(first["joint_quantity"], 10)
        for row in (lower, still_lower):
            self.restricted(row, "primary_volume_regressed")
            self.assertEqual(row["proposal_volume"]["floor"], 100)
        self.restricted(absent, "primary_volume_missing")
        self.assertEqual(recovered["joint_quantity"], 10)
        self.assertEqual(recovered["proposal_reasons"], [])

    def test_optional_counts_cannot_erase_prior_observations_or_clear_a_shortage(self):
        data = restored(times=(-5, -4, -3, -2, -1, 0))
        del data["proposal"]["entry_history"]
        first, _, lower, _, short, recovered = data["snapshots"]
        readings(first, 300, 150)
        readings(lower, 301, 149)
        readings(short, 301, 9)
        readings(recovered, 301, 151)
        a, b, c, d, e, f = self.review(data)["reviews"]
        for row in (a, b, f):
            self.assertEqual(row["joint_quantity"], 10)
        self.assertNotIn("proposal_volume", b)
        self.restricted(c, "secondary_volume_regressed")
        self.restricted(d, "secondary_volume_missing")
        self.restricted(e, "secondary_volume_shortfall")
        self.assertEqual(len(e["proposal_reasons"]), 1)
        self.assertIsNone(c["proposal_volume"]["floor"])
        self.assertIsNone(d["proposal_volume"]["secondary"])

    def test_only_the_valid_feed_advances_its_own_minimum(self):
        for valid, damaged in (("primary", "secondary"), ("secondary", "primary")):
            with self.subTest(valid=valid):
                data = restored(times=(-2, -1, 0))
                first, second, third = data["snapshots"]
                readings(first, 500, 500)
                first[damaged]["quotes"][1]["received_at"] = stamp(2)
                readings(second, 300, 300)
                readings(third, 500, 500)
                a, b, c = self.review(data)["reviews"]
                self.assertIsNone(a["proposal_volume"][damaged])
                self.assertEqual(a["proposal_volume"][valid], 500)
                self.restricted(b, valid + "_volume_regressed")
                self.assertEqual(len(b["proposal_reasons"]), 1)
                self.assertEqual(c["joint_quantity"], 10)

    def test_consumed_quotes_do_not_raise_the_floor_for_a_fresh_attempt(self):
        data = restored(times=(-1, 0))
        history = approval(data, 100, event=-1, observed_at=stamp(-1))
        for source in ("steps", "decisions"):
            history[source][0]["approval_quote"]["received_at"] = stamp(-1)
        readings(data["snapshots"][0], 800, 900)
        readings(data["snapshots"][1], 100, 100)
        consumed, fresh = self.review(data)["reviews"]
        self.restricted(consumed, "entry_quote_consumed")
        self.assertEqual(fresh["joint_quantity"], 10)

    def test_highest_matched_reading_survives_prefix_replay_and_recovery(self):
        data = restored(times=(-2, -1, 0))
        history = approval(data, 120, event=-55, observed_at=stamp(-50))
        approval(data, 80, id="later")
        approval(data, 900, id="old", event=-86420, observed_at=stamp(-86415))
        approval(data, 950, proposal_id="ANOTHER")
        history["decisions"].reverse()
        quote = history["steps"][0]["approval_quote"]
        for key in ("event_at", "received_at"):
            quote[key] = datetime.fromisoformat(quote[key]).astimezone(timezone(timedelta(hours=-5))).isoformat()
        first, second, third = data["snapshots"]
        readings(first, 119, 120)
        readings(second, 120, 100)
        readings(third, 120, 121)
        prefix = self.review({**data, "snapshots": [first]})
        result = self.review(data, prefix["risk_id"])
        self.assertTrue(result["prior_verified"])
        a, b, c = result["reviews"]
        self.assertEqual(a, prefix["reviews"][0])
        self.assertEqual(a["proposal_volume"], {"floor": 120, "approvals": 2, "primary": 119, "secondary": 120})
        self.restricted(a, "primary_volume_regressed")
        self.restricted(b, "secondary_volume_regressed")
        self.assertEqual(c["joint_quantity"], 10)
        self.assertFalse(c["proposal_reasons"])
        for changed in ("current", "saved"):
            edited = deepcopy(data)
            if changed == "current":
                readings(edited["snapshots"][0], 118, 120)
            else:
                for copies in ("steps", "decisions"):
                    for row in edited["proposal"]["entry_history"][copies]:
                        if row["id"] == "later":
                            row["approval_quote"]["session_volume"] += 1
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "prior"):
                self.review(edited, prefix["risk_id"])

    def test_shortfall_precedes_regression_and_each_feed_must_supply_a_reading(self):
        for side in ("primary", "secondary"):
            for amount, reason in ((0, "shortfall"), (9, "shortfall"), (10, "regressed"),
                                   (None, "missing"), ("absent", "missing"), ("missing quote", "missing")):
                data = restored()
                approval(data)
                pair = data["snapshots"][0]
                readings(pair, 100, 100)
                quotes = pair[side]["quotes"]
                if amount == "missing quote":
                    quotes.pop()
                elif amount == "absent":
                    quotes[1].pop("session_volume")
                else:
                    quotes[1]["session_volume"] = amount
                with self.subTest(side=side, amount=amount):
                    row = self.review(data)["reviews"][0]
                    self.restricted(row, f"{side}_volume_{reason}")
                    volume_issues = [r for r in row["proposal_reasons"] if "_volume_" in r]
                    self.assertEqual(len(volume_issues), 1)

    def test_untrusted_primary_never_supplies_a_reading(self):
        for defect in ("future report", "late receipt", "future event", "plain first", "plain last"):
            data = restored()
            approval(data)
            pair = data["snapshots"][0]
            readings(pair, 99, 120)
            report = pair["primary"]
            quote = report["quotes"][1]
            if defect == "future report":
                report["reported_at"] = stamp(6)
            elif defect == "late receipt":
                quote["received_at"] = stamp(3)
            elif defect == "future event":
                quote["event_at"] = stamp(6)
            else:
                plain = {k: v for k, v in quote.items() if k != "session_volume"}
                report["quotes"].insert(1 if defect == "plain first" else 2, plain)
            with self.subTest(defect=defect):
                row = self.review(data)["reviews"][0]
                self.assertEqual(row["proposal_volume"], {"floor": 100, "approvals": 1, "primary": None,
                                                          "secondary": 120})
                self.assertNotIn(_OTHER["ticker"] + "/primary_volume_regressed", row["proposal_reasons"])
                self.assertIsNone(row["joint_quantity"])

    def test_combined_demo_keeps_holding_and_proposal_evidence_independent(self):
        evidence = self.path.with_name("evidence.json")
        write_evidence_demo(evidence, "uk")
        write_risk_demo(self.path, "uk", trades=True, volume=True)
        data = json.loads(self.path.read_bytes())
        self.market = load_evidence(evidence, date.fromisoformat(data["session"])).market()
        result = self.review(data)
        first, forming, closed = rows = result["reviews"]
        self.assertFalse(result["first_breaches"])
        self.assertEqual([r["status"] for r in rows], ["clear", "clear", "withheld"])
        self.assertTrue(all(r["joint_quantity"] is None for r in rows))
        self.assertEqual([r["proposal_volume"]["floor"] for r in rows], [1000] * 3)
        self.assertEqual([r["trade_audit"]["pending"] for r in rows], [1, 1, 0])
        ticker = data["proposal"]["ticker"]
        self.assertEqual(first["proposal_reasons"], [ticker + "/primary_volume_missing"])
        self.assertEqual(forming["proposal_reasons"], [ticker + "/secondary_volume_regressed"])
        self.assertFalse(closed["proposal_reasons"])
        self.assertEqual(closed["trade_audit"]["conflicts"], 1)
        self.assertIn(data["positions"][0]["ticker"] + "/primary_size_above_volume", closed["reasons"])

    def test_volume_recovery_cannot_clear_a_retained_loss(self):
        data = restored(times=(-1, 0))
        approval(data)
        first, second = data["snapshots"]
        for side in ("primary", "secondary"):
            first[side]["quotes"][0]["price"] = 90
        readings(first, 99, 120)
        readings(second, 110, 120)
        result = self.review(data)
        self.assertEqual(result["first_breaches"], {"daily_loss": first["compared_at"]})
        loss, recovery = result["reviews"]
        self.assertIn(_OTHER["ticker"] + "/primary_volume_regressed", loss["proposal_reasons"])
        self.assertFalse(recovery["proposal_reasons"])
        for row in (loss, recovery):
            self.assertEqual(row["status"], "suspended")
            self.assertIsNone(row["joint_quantity"])

    def test_unidentified_issuer_or_unknown_offset_rejects_the_reading(self):
        for saved in (True, False):
            for key in ("issuer", "event_at", "received_at"):
                data = restored()
                history = approval(data)
                pair = data["snapshots"][0]
                readings(pair, 100, 100)
                if saved:
                    records = [history[side][0] for side in ("steps", "decisions")]
                    if key != "issuer":
                        records = [r["approval_quote"] for r in records]
                else:
                    records = [pair["primary"]["quotes"][1]]
                for row in records:
                    row[key] = "OTHER" if key == "issuer" else row[key].replace("+00:00", "-00:00")
                with self.subTest(saved=saved, key=key), self.assertRaises(ValueError):
                    self.review(data)

    def test_manual_and_unreported_approvals_supply_no_minimum(self):
        data = restored()
        history = data["proposal"]["entry_history"]
        for source in ("steps", "decisions"):
            history[source].append(record(data, "approval", id="manual"))
        plain = self.review(data)["reviews"][0]
        self.assertNotIn("proposal_volume", plain)
        approval(data, None)
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["proposal_volume"], {"floor": None, "approvals": 0, "primary": None, "secondary": None})
        self.assertEqual(row["joint_quantity"], plain["joint_quantity"])
        data["proposal"].pop("entry_history")
        readings(data["snapshots"][0], 9, 10**15)
        current = self.review(data)["reviews"][0]
        self.assertIsNone(current["proposal_volume"]["floor"])
        self.restricted(current, "primary_volume_shortfall")

    def test_lone_or_contradictory_approval_never_sets_a_floor(self):
        for defect in ("steps", "decisions", "manual", "amount", "time"):
            data = restored()
            history = approval(data)
            other = history["decisions"][0]
            if defect in ("steps", "decisions"):
                history[defect].clear()
            elif defect == "manual":
                del other["approval_quote"]
            elif defect == "amount":
                other["approval_quote"]["session_volume"] += 1
            else:
                other["approval_quote"]["received_at"] = stamp(-18)
            readings(data["snapshots"][0], 100, 100)
            with self.subTest(defect=defect):
                row = self.review(data)["reviews"][0]
                self.restricted(row, "approval_unconfirmed" if defect in ("steps", "decisions")
                                else "entry_history_conflict")
                self.assertEqual(row["proposal_volume"]["approvals"], 0)
                self.assertIsNone(row["proposal_volume"]["floor"])

    def test_a_fresh_receipt_cannot_refresh_an_approval_trade(self):
        data = restored(times=(-1, 0))
        history = approval(data, 0, event=-1, observed_at=stamp(-1))
        for source in ("steps", "decisions"):
            history[source][0]["approval_quote"]["received_at"] = stamp(-1)
        for pair in data["snapshots"]:
            readings(pair, 10, 10)
        tied, advanced = self.review(data)["reviews"]
        self.restricted(tied, "entry_quote_consumed")
        self.assertEqual(advanced["proposal_volume"]["floor"], 0)
        self.assertEqual(advanced["joint_quantity"], 10)

    def test_release_closes_the_proposal_but_preserves_the_earlier_floor(self):
        data = restored()
        history = approval(data)
        history["decisions"].append(record(data, "release", id="closed", observed_at=stamp(-5)))
        readings(data["snapshots"][0], 100, 100)
        row = self.review(data)["reviews"][0]
        self.restricted(row, "entry_closed")
        self.assertEqual(row["proposal_volume"]["floor"], 100)

    def test_invalid_volume_and_approval_records_fail_closed(self):
        for amount in (False, True, -1, 1.5, "100", 10**15 + 1):
            for saved in (False, True):
                data = restored()
                if saved:
                    approval(data, amount)
                else:
                    readings(data["snapshots"][0], amount, 100)
                with self.subTest(saved=saved, amount=amount), self.assertRaises(ValueError):
                    self.review(data)
        for defect in ("legacy", "failed", "release", "duplicate", "missing", "extra", "early",
                       "late", "future", "holding", "legacy_current"):
            data = restored(version=1 if defect.startswith("legacy") else 2)
            if defect in ("holding", "legacy_current"):
                data["snapshots"][0]["primary"]["quotes"][0]["session_volume"] = 100
            else:
                history = approval(data)
                for side in ("steps", "decisions"):
                    row = history[side][0]
                    quote = row["approval_quote"]
                    if defect == "duplicate":
                        history[side].append(deepcopy(row))
                    elif defect == "failed":
                        row["accepted"] = False
                    elif defect == "release":
                        row["kind"] = "release"
                    elif defect == "missing":
                        del quote["session_volume"]
                    elif defect == "extra":
                        quote["trade_size"] = 1
                    elif defect == "early":
                        quote["received_at"] = stamp(-21)
                    elif defect == "late":
                        quote["received_at"] = stamp(-14)
                    elif defect == "future":
                        row["observed_at"] = stamp(6)
            with self.subTest(defect=defect), self.assertRaises(ValueError):
                self.review(data)
