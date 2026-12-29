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


def shortage(data, count=15, **changes):
    fields = {"proposal_id": "PREVIOUS", "shortage": {"session_volume": count, "required_shares": count + 9}}
    item = record(data, "quote_refusal", **{**fields, **changes})
    history = data["proposal"]["entry_history"]
    for source in ("steps", "decisions"):
        history[source].append(deepcopy(item))
    return history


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

    def test_replacement_needs_fresh_counts_on_both_feeds_after_a_refused_request(self):
        data = restored(times=(-3, -2, -1, 0))
        history = shortage(data)
        shortage(data, 12, proposal_id="OLDER")
        history["decisions"].reverse()
        _, second, third, fourth = data["snapshots"]
        readings(second, 15, 14)
        readings(third, 14, 16)
        readings(fourth, 15, 16)
        prefix = self.review({**data, "snapshots": [data["snapshots"][0]]})
        result = self.review(data, prefix["risk_id"])
        self.assertTrue(result["prior_verified"])
        a, b, c, d = result["reviews"]
        self.assertEqual(a, prefix["reviews"][0])
        for side in ("primary", "secondary"):
            self.restricted(a, side + "_volume_missing")
        self.assertEqual(a["proposal_volume"]["shortage_floor"], 15)
        self.assertEqual(a["proposal_volume"]["shortages"], 2)
        self.assertIsNone(a["proposal_volume"]["floor"])
        self.restricted(b, "secondary_volume_regressed")
        self.restricted(c, "primary_volume_regressed")
        self.assertEqual(d["joint_quantity"], 10)
        history["steps"][0]["shortage"]["required_shares"] += 1
        with self.assertRaisesRegex(ValueError, "prior"):
            self.review(data, prefix["risk_id"])

    def test_refused_trade_or_recovery_cannot_be_replayed_on_a_new_proposal(self):
        for clock in ("observed_at", "replaced_at", "recovered_at"):
            with self.subTest(clock=clock):
                data = restored(times=(-1, 0))
                history = shortage(data, **({clock: stamp(-1)} if clock != "recovered_at" else {}))
                if clock == "recovered_at":
                    history[clock] = stamp(-1)
                readings(data["snapshots"][0], 90, 90)
                readings(data["snapshots"][1], 15, 15)
                stale, fresh = self.review(data)["reviews"]
                for side in ("primary", "secondary"):
                    self.restricted(stale, side + "_volume_stale")
                self.assertEqual(fresh["joint_quantity"], 10)

    def test_unconfirmed_shortage_never_supplies_a_floor_or_allows_sizing(self):
        for defect in ("steps", "decisions", "amount", "request", "issuer", "time", "owner", "id", "absent"):
            with self.subTest(defect=defect):
                data = restored()
                history = shortage(data)
                other = history["decisions"][0]
                if defect in ("steps", "decisions"):
                    history[defect].clear()
                elif defect == "amount":
                    other["shortage"]["session_volume"] -= 1
                elif defect == "request":
                    other["shortage"]["required_shares"] += 1
                elif defect == "time":
                    other["observed_at"] = stamp(-14)
                elif defect == "absent":
                    del other["shortage"]
                else:
                    other["proposal_id" if defect == "owner" else defect] = "OTHER"
                readings(data["snapshots"][0], 100, 100)
                row = self.review(data)["reviews"][0]
                self.restricted(row, "shortage_unconfirmed")
                self.assertIsNone(row["proposal_volume"]["shortage_floor"])

    def test_shortages_do_not_cross_sessions_or_listing_identities(self):
        data = restored()
        shortage(data, 40, id="old", event_at=stamp(-86420), received_at=stamp(-86417),
                 observed_at=stamp(-86415))
        shortage(data, 100, id="new-name", issuer="OTHER")
        shortage(data, 100, id="different", ticker="XNAS:ANOTHER")
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["joint_quantity"], 10)
        self.assertNotIn("proposal_volume", row)

    def test_zero_is_a_reading_and_the_new_quantity_still_has_to_fit(self):
        data = restored(times=(-2, -1, 0))
        shortage(data, 0)
        readings(data["snapshots"][1], 9, 10)
        readings(data["snapshots"][2], 10, 10)
        absent, short, ok = self.review(data)["reviews"]
        self.restricted(absent, "primary_volume_missing")
        self.assertEqual(absent["proposal_volume"]["shortage_floor"], 0)
        self.restricted(short, "primary_volume_shortfall")
        self.assertEqual(ok["joint_quantity"], 10)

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

    def test_shortfall_and_stop_survive_a_volume_only_recovery_and_restart(self):
        for side in ("primary", "secondary"):
            with self.subTest(side=side):
                data = restored(times=(-3, -2, -1, 0))
                first, stopped, _, last = data["snapshots"]
                for pair in (first, stopped):
                    for name in ("primary", "secondary"):
                        pair[name]["quotes"][1]["price"] = 35 if name == side else 35.1
                    readings(pair, 10, 10)
                first[side]["quotes"][1]["session_volume"] = 9
                readings(last, 10, 10)
                prefix = self.review({**data, "snapshots": [first, stopped]})
                full = self.review(data, prefix["risk_id"])
                self.assertEqual(full["reviews"][:2], prefix["reviews"])
                first, stopped, absent, cleared = full["reviews"]
                self.restricted(first, side + "_volume_shortfall")
                self.assertEqual(first["proposal_reasons"], [
                    _OTHER["ticker"] + "/" + side + "_volume_shortfall",
                    _OTHER["ticker"] + "/" + side + "_stop_reached",
                ])
                self.assertEqual(stopped[side]["proposal"]["check"], "stop_reached")
                self.assertEqual(stopped["joint_quantity"], 0)
                self.restricted(absent, side + "_volume_missing")
                self.assertEqual(cleared["joint_quantity"], 10)

    def test_disputed_prices_keep_the_warning_and_the_new_feed_high(self):
        data = restored(times=(-5, -4, -3, -2, -1, 0))
        del data["proposal"]["entry_history"]
        first, disputed, _, lower, enough, _ = data["snapshots"]
        for pair in (first, disputed):
            pair["secondary"]["quotes"][1]["price"] = 42
        readings(first, 2, 10)
        readings(disputed, 15, 10)
        readings(lower, 14, 10)
        readings(enough, 15, 10)
        a, b, c, d, e, f = self.review(data)["reviews"]
        self.restricted(a, "primary_volume_shortfall")
        self.restricted(a, "discrepancy")
        self.restricted(b, "discrepancy")
        self.restricted(c, "primary_volume_missing")
        self.restricted(d, "primary_volume_regressed")
        self.assertEqual(e["joint_quantity"], 10)
        self.assertEqual(f["joint_quantity"], 10)
        self.assertNotIn("proposal_volume", f)

    def test_a_stop_on_the_other_feed_preserves_the_warning_in_local_units(self):
        for venue in ("uk", "japan", "india", "us"):
            with self.subTest(venue=venue):
                evidence = self.path.with_name(venue + "-evidence.json")
                book = self.path.with_name(venue + "-book.json")
                write_evidence_demo(evidence, venue)
                write_risk_demo(book, venue, sizing=True)
                data = json.loads(book.read_bytes())
                self.market = load_evidence(evidence, date.fromisoformat(data["session"])).market()
                first, second, _ = data["snapshots"]
                for pair in (first, second):
                    pair["primary"]["quotes"][1]["price"] = data["proposal"]["stop"]
                    pair["secondary"]["quotes"][1]["price"] = 35.5 / pair["secondary"]["unit_scale"]
                readings(first, 200, 199)
                readings(second, 200, 200)
                a, b, c = self.review(data)["reviews"]
                ticker = data["proposal"]["ticker"]
                self.assertEqual(a["proposal_reasons"], [ticker + "/secondary_volume_shortfall",
                                                        ticker + "/primary_stop_reached"])
                self.assertEqual(b["joint_quantity"], 0)
                self.assertEqual(c["proposal_reasons"], [ticker + "/secondary_volume_missing"])
                self.assertIsNone(c["joint_quantity"])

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

    def test_replacement_keeps_a_cancelled_grants_reading_without_inheriting_its_decision(self):
        for kind in ("cancellation", "release", "expiry", "supersession", "rejection"):
            with self.subTest(kind=kind):
                data = restored(times=(-2, -1, 0))
                prior = approval(data, 150, proposal_id="old")
                approval(data, 40, id="replacement", event=-8, observed_at=stamp(-6))
                closure = record(data, kind, proposal_id="old", id="done", observed_at=stamp(-10))
                for source in ("steps", "decisions"):
                    prior[source].append(deepcopy(closure))
                prior["decisions"].reverse()
                first, _, third = data["snapshots"]
                readings(first, 149, 150)
                readings(third, 150, 150)
                prefix = self.review({**data, "snapshots": [first]})
                result = self.review(data, prefix["risk_id"])
                self.assertTrue(result["prior_verified"])
                low, missing, fresh = result["reviews"]
                self.restricted(low, "primary_volume_regressed")
                self.restricted(missing, "secondary_volume_missing")
                self.assertEqual(fresh["entry_history"]["terminal"], [])
                self.assertEqual(fresh["proposal_volume"]["floor"], 150)
                self.assertEqual(fresh["proposal_volume"]["approvals"], 2)
                self.assertEqual(fresh["joint_quantity"], 10)

    def test_retired_approval_stays_in_its_exchange_session_despite_a_restored_offset(self):
        for venue in ("us", "uk", "japan", "india"):
            with self.subTest(venue=venue):
                panel = self.path.with_name(venue + "-panel.json")
                book = self.path.with_name(venue + "-book.json")
                write_evidence_demo(panel, venue)
                write_risk_demo(book, venue, sizing=True)
                data = json.loads(book.read_bytes())
                self.market = load_evidence(panel, date.fromisoformat(data["session"])).market()
                first = data["snapshots"][0]
                trade = datetime.fromisoformat(first["primary"]["quotes"][1]["event_at"])
                start = trade - timedelta(seconds=30)
                proposal = data["proposal"]
                prior = proposal["entry_history"] = {
                    "proposal_id": "new", "recovered_at": (trade - timedelta(seconds=5)).isoformat(),
                    "last_consumed_at": None, "steps": [], "decisions": []}
                for source, offset in (("steps", -12), ("decisions", 14)):
                    quote = start.astimezone(timezone(timedelta(hours=offset))).isoformat()
                    prior[source].extend([
                        record(data, "approval", proposal_id="old", observed_at=quote,
                               approval_quote={"event_at": quote, "received_at": quote, "session_volume": 300}),
                        record(data, "cancellation", proposal_id="old", id="done",
                               observed_at=(start + timedelta(seconds=1)).isoformat()),
                    ])
                readings(first, 299, 300)
                result = self.review(data)["reviews"][0]
                self.assertIn(proposal["ticker"] + "/primary_volume_regressed", result["proposal_reasons"])
                self.assertEqual(result["proposal_volume"]["floor"], 300)

    def test_conflicting_or_unrelated_retired_approval_cannot_be_a_new_minimum(self):
        data = restored()
        history = approval(data, 100, proposal_id="old")
        for source in ("steps", "decisions"):
            history[source].append(record(data, "release", proposal_id="old", id="done", observed_at=stamp(-5)))
        history["decisions"][0]["approval_quote"]["session_volume"] = 99
        readings(data["snapshots"][0], 120, 120)
        self.restricted(self.review(data)["reviews"][0], "approval_unconfirmed")
        for source in ("steps", "decisions"):
            history[source][0]["issuer"] = "unrelated"
        row = self.review(data)["reviews"][0]
        self.assertIsNone(row["proposal_volume"]["floor"])
        self.assertEqual(row["joint_quantity"], 10)

    def test_retry_cannot_reuse_the_previous_approval_trade_or_export_its_clock_to_another_session(self):
        for shift in (0, -86400):
            with self.subTest(shift=shift):
                data = restored(times=(-1, 0))
                history = approval(data, 150, proposal_id="old", event=shift - 1, observed_at=stamp(shift - 1))
                for source in ("steps", "decisions"):
                    history[source][0]["approval_quote"]["received_at"] = stamp(shift - 1)
                    history[source].append(record(data, "cancellation", proposal_id="old", id="done",
                                                  observed_at=stamp(shift - 1)))
                readings(data["snapshots"][0], 200, 200)
                readings(data["snapshots"][1], 150, 150)
                first, second = self.review(data)["reviews"]
                self.assertIsNone(first["entry_history"]["last_consumed_at"])
                if shift:
                    self.assertEqual(first["joint_quantity"], 10)
                    self.assertIsNone(first["proposal_volume"]["floor"])
                else:
                    self.restricted(first, "primary_volume_stale")
                    self.assertEqual(second["joint_quantity"], 10)

    def test_retired_approval_requires_a_confirmed_closure_and_valid_saved_times(self):
        data = restored()
        history = approval(data, 150, proposal_id="old")
        closure = record(data, "release", proposal_id="old", id="done", observed_at=stamp(-5))
        history["steps"].append(closure)
        readings(data["snapshots"][0], 160, 160)
        self.restricted(self.review(data)["reviews"][0], "approval_unconfirmed")
        history["decisions"].append(deepcopy(closure))
        for invalid in (None, 1, "10:15", "2025-06-02T12:30:00-00:00", "Z" * 65):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                history["decisions"][0]["approval_quote"]["event_at"] = invalid
                self.review(data)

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
