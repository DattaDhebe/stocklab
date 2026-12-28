"""A new paper session cannot use a later mark or a reset high water mark."""

import json
import unittest
from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import ROUND_DOWN, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.demo import DEMO_MARKETS, write_evidence_demo
from stock_pick_lab.evidence import Evidence, _Manifest, load_evidence
from stock_pick_lab.portfolio_risk import review_risk, write_risk_demo
from tests.test_evidence import fixture
from tests.test_portfolio_risk import account, snapshot
from tests.test_quotes import SESSION, stamp
from tests.test_stop_budget import _OTHER, _book, _pair


def closing(session, sequence, equity=2000, peak=2000):
    return {"session": session["date"], "sequence": sequence, "equity": equity, "peak": peak,
            "observed_at": session["close"], "received_at": session["decision"]}


class PriorBalancesTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "book.json"
        self.source = fixture(count=1)
        self.source["listings"].append({**self.source["listings"][0], **_OTHER})
        # Thursday and Friday precede an exceptional Sunday review.
        previous = [{"date": day, "open": day + "T09:30:00-05:00", "close": day + "T16:00:00-05:00",
                     "actions_reviewed_at": day + "T16:02:00-05:00", "decision": day + "T16:05:00-05:00"}
                    for day in ("2025-01-02", "2025-01-03")]
        self.source["sessions"][:0] = previous
        self.history = [closing(previous[0], 1, 1900), closing(previous[1], 2)]

    def review(self, data, pin=None, market=None):
        if market is None:
            market = Evidence(_Manifest(self.source), SESSION, None).market()
        self.path.write_text(json.dumps(data) if isinstance(data, dict) else data, encoding="utf-8")
        return review_risk(market, self.path, prior_risk_id=pin)

    def test_valid_rollover_matches_legacy_valuations_in_both_formats_and_chains_the_history(self):
        for data in (account(snapshot(-60, 100), snapshot(0, 90)), _book(_pair(-60), _pair())):
            legacy = self.review(data)
            self.assertNotIn("rollover", legacy)
            data["prior_balances"] = self.history
            pin = self.review({**data, "snapshots": data["snapshots"][:1]})["risk_id"]
            result = self.review(data, pin)
            self.assertEqual(result["rollover"]["status"], "consistent")
            self.assertEqual(result["rollover"]["prior_session"], "2025-01-03")
            self.assertTrue(result["prior_verified"])
            self.assertNotEqual(result["risk_id"], legacy["risk_id"])
            for left, right in zip(result["reviews"], legacy["reviews"], strict=True):
                self.assertNotEqual(left.pop("risk_id"), right.pop("risk_id"))
                self.assertEqual(left, right)
            changed = deepcopy(data)
            changed["prior_balances"][0]["equity"] += 1
            with self.assertRaisesRegex(ValueError, "prior"):
                self.review(changed, pin)
            del data["prior_balances"]
            with self.assertRaisesRegex(ValueError, "prior"):
                self.review(data, pin)

    def test_complete_history_cannot_replace_a_missing_opening_after_restart(self):
        for data in (account(snapshot(-120, 120), snapshot(-60, 98), snapshot(0, 120)),
                     _book(_pair(-120, held=120), _pair(-60, held=98), _pair(held=120))):
            with self.subTest(version=data["format"]):
                data.update(opening_equity=None, prior_balances=self.history)
                prefix = self.review(dict(data, snapshots=data["snapshots"][:2]))
                review = self.review(data, prefix["risk_id"])
                self.assertTrue(review["prior_verified"])
                self.assertEqual(review["rollover"]["status"], "withheld")
                self.assertEqual(review["rollover"]["reason"], "opening_equity_missing")
                self.assertEqual(review["first_incomplete_at"], stamp(-10800))
                self.assertEqual(review["first_breaches"], {"drawdown": stamp(-55)})
                self.assertEqual(review["reviews"][:2], prefix["reviews"])
                for row, status, loss in zip(review["reviews"], ("withheld", "suspended", "suspended"),
                                             ("0", "220", "0"), strict=True):
                    self.assertEqual(row["entry_check"], status)
                    self.assertIsNone(row.get("joint_quantity"))
                    for side in ("primary", "secondary"):
                        self.assertEqual(row[side]["peak"], "2200")
                        self.assertEqual(row[side]["drawdown"], loss)
                        self.assertIsNone(row[side]["loss_from_open"])
                        self.assertIsNone(row[side]["daily_margin"])
                        self.assertNotIn("proposal", row[side])
                with self.assertRaisesRegex(ValueError, "prior"):
                    self.review(dict(data, opening_equity=2000), prefix["risk_id"])

    def test_missing_opening_does_not_allow_unverified_prior_marks(self):
        data = _book(_pair(held=80))
        data["opening_equity"] = None
        first, last = self.history
        for rows in ([], [first, None], [last, first], [first, dict(last, peak=2100)],
                     [first, dict(last, received_at=stamp(-60))]):
            with self.subTest(rows=rows):
                result = self.review(dict(data, prior_balances=rows))
                self.assertEqual(result["status"], "withheld")
                self.assertFalse(result["first_breaches"])
                row, = result["reviews"]
                self.assertIsNone(row["primary"])
                self.assertIsNone(row["secondary"])
                self.assertIsNone(row["joint_quantity"])
                self.assertEqual(row["unresolved_holdings"], ["XNAS:007.A"])
                self.assertIn(result["rollover"]["reason"], row["reasons"])

    def test_missing_repeated_or_reordered_records_withhold_through_recovery(self):
        first, last = self.history
        for rows in ([], [first], [last], [last, first], [first, first], [first, {**last, "sequence": 1}],
                     [None, last], [first, {**last, "equity": None}], [first, {**last, "peak": None}],
                     [first, {**last, "sequence": 3}], [first, {**last, "sequence": 0}],
                     [{**first, "sequence": True}, last], [first, {**last, "session": str(SESSION)}],
                     [first, {k: v for k, v in last.items() if k != "received_at"}]):
            with self.subTest(rows=rows):
                data = account(snapshot(-60, 100), snapshot(0, 115))
                data["prior_balances"] = rows
                result = self.review(data)
                self.assertEqual(result["status"], "withheld")
                self.assertEqual(result["rollover"]["status"], "withheld")
                self.assertEqual(result["first_incomplete_at"], stamp(-10800))
                for row in result["reviews"]:
                    self.assertEqual(row["entry_check"], "withheld")
                    self.assertIsNone(row["primary"])
                    self.assertIsNone(row["secondary"])
                    self.assertIn(result["rollover"]["reason"], row["reasons"])

    def test_peak_and_closing_balance_are_exact_and_cannot_be_reset(self):
        data = account(snapshot(0, 110))
        first, last = self.history
        for rows in ([{**first, "peak": 2300}, last], [{**first, "equity": 2001}, last],
                     [first, {**last, "equity": 1900}], [first, {**last, "peak": 2100}]):
            self.assertEqual(self.review({**data, "prior_balances": rows})["status"], "withheld")
        data.update(prior_peak=2300, prior_balances=[{**row, "peak": 2300} for row in self.history])
        result = self.review(data)
        self.assertEqual(result["status"], "suspended")
        self.assertEqual(result["first_breaches"], {"drawdown": stamp(-10800)})
        changed = json.dumps(data).replace('"equity": 2000', '"equity": 2000.' + "0" * 95 + "1")
        with localcontext() as context:
            context.prec, context.rounding = 4, ROUND_DOWN
            self.assertEqual(self.review(changed)["status"], "withheld")

    def test_offset_and_submicrosecond_order_are_exact_at_both_boundaries(self):
        row = {**self.history[-1], "sequence": 1,
               "observed_at": "2025-01-04T06:00:00.000000102+09:00",
               "received_at": "2025-01-03T16:00:00.000000103-05:00"}
        data = account(snapshot(0, 100))
        self.assertEqual(self.review({**data, "prior_balances": [row]})["status"], "clear")
        for field, bad in (("observed_at", "2025-01-03T20:59:59.999999999Z"),
                           ("observed_at", "2025-01-03T21:00:00.000000104Z"),
                           ("received_at", "2025-01-03T21:05:00.000000001+00:00"),
                           ("received_at", "2025-01-03T21:00:00"),
                           ("received_at", "2025-01-03T16:00:00-05:60"),
                           ("received_at", "2025-01-05T08:00:00-05:00")):
            with self.subTest(field=field, bad=bad):
                self.assertEqual(self.review({**data, "prior_balances": [{**row, field: bad}]})["status"], "withheld")

    def test_empty_history_preserves_a_carried_exit_and_current_stop_without_sizing(self):
        data = _book(_pair(-60, held=95), _pair())
        data["prior_balances"] = []
        for pair in data["snapshots"]:
            pair["listings"][0]["protection"] = {
                "signal_date": "2025-01-03", "observed_at": "2025-01-03T23:00:00Z",
                "input_id": "0" * 64, "stop": 96, "target": 105, "pending": "stop",
            }
        a, b = self.review(data)["reviews"]
        self.assertEqual(a["protection"]["XNAS:007.A"]["trigger"], "stop")
        self.assertIsNone(b["joint_quantity"])
        self.assertEqual(b["status"], "withheld")
        for pair in data["snapshots"]:
            del pair["listings"][0]["protection"]
        self.assertEqual(self.review(data)["reviews"][-1]["unresolved_holdings"], ["XNAS:007.A"])

    def test_prior_calendar_must_exist_and_have_been_reviewable_when_used(self):
        data = {**account(snapshot(0, 100)), "prior_balances": self.history}
        day = self.source["sessions"][-2]
        day.update(calendar_known_at="2025-01-03T22:00:00Z", calendar_expires_at="2025-01-07T22:00:00Z")
        self.assertEqual(self.review(data)["status"], "withheld")
        del self.source["sessions"][:-1]
        self.assertEqual(self.review(data)["status"], "withheld")

    def test_exchange_session_controls_the_boundary_across_markets(self):
        for venue in DEMO_MARKETS:
            with self.subTest(venue=venue):
                evidence = self.path.with_name(venue + ".json")
                book = self.path.with_name(venue + ".risk.json")
                write_evidence_demo(evidence, venue)
                write_risk_demo(book, venue, sizing=True)
                data = json.loads(book.read_text())
                market = load_evidence(evidence, date.fromisoformat(data["session"])).market()
                prior = json.loads(evidence.read_text())["sessions"][-2]
                row = closing(prior, 1, 20000, 20000)
                row["received_at"] = datetime.fromisoformat(prior["decision"]).astimezone(UTC).isoformat()
                data["prior_balances"] = [row]
                self.assertEqual(self.review(data, market=market)["status"], "clear")
                zone = market.evidence._source.zone
                midnight = datetime.combine(market.as_of, datetime.min.time(), zone)
                row["received_at"] = midnight.astimezone(UTC).isoformat()
                self.assertEqual(self.review(data, market=market)["status"], "withheld")

    def test_refuse_unrecognized_ledger_fields_and_invalid_money(self):
        for change in ({"note": "extra"}, {"peak": True}, {"equity": -1}, {"equity": "2000"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.review({**account(snapshot(0, 100)), "prior_balances": [{**self.history[1], **change}]})
