"""A paper shortlist may receive a price correction after the signal and before a quote."""

import json
import unittest
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.quotes import review_quotes
from tests.test_evidence import fixture
from tests.test_quotes import reports


def at(data, seconds, micros=0):
    close = datetime.fromisoformat(data["sessions"][-1]["close"])
    return (close + timedelta(seconds=seconds, microseconds=micros)).isoformat()


def selection(data, offset=-2):
    day = date.fromisoformat(data["sessions"][offset]["date"])
    signal = Evidence(_Manifest(data), day, None)
    return {"signal_date": str(day), "input_id": signal.input_id,
            "admitted_at": at(data, -60), "published_at": at(data, -30)}


def case(offset=-2):
    data, pair = fixture(count=256), reports()
    pair.update(session=data["sessions"][-1]["date"], compared_at=at(data, 5))
    for side in ("primary", "secondary"):
        pair[side]["reported_at"] = at(data, 2)
        pair[side]["quotes"][0].update(event_at=at(data, 0), received_at=at(data, 1))
    pair["listings"][0]["selection"] = selection(data, offset)
    return data, pair


class DisputeTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "quotes.json"

    def review(self, data, pair):
        view = Evidence(_Manifest(data), date.fromisoformat(pair["session"]), None).market()
        raw = json.dumps(pair)
        self.path.write_text(raw, encoding="utf-8")
        report = review_quotes(view, self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), raw)
        self.assertFalse(report["trading_authority"] or report["replaces_prices"])
        json.dumps(report, allow_nan=False)
        return report["rows"][0]

    def test_direct_and_carried_windows_end_at_the_signal_even_after_an_intervening_close(self):
        for offset, kind in ((-2, "direct"), (-3, "carried")):
            data, pair = case(offset)
            row = self.review(data, pair)
            check = row.pop("selection")
            self.assertEqual((check["kind"], check["status"]), (kind, "unchanged"))
            self.assertEqual(check["signal_date"], data["sessions"][offset]["date"])
            self.assertEqual(check["window_start"], data["sessions"][offset - 252]["date"])
            self.assertFalse(check["reasons"] or check["trading_authority"])
            self.assertEqual(set(check["checks"]), {"decision", "admission", "publication", "quote"})
            self.assertEqual({s["count"] for s in check["checks"].values()}, {253})
            self.assertEqual(len({s["digest"] for s in check["checks"].values()}), 1)
            del pair["listings"][0]["selection"]
            self.assertEqual(row, self.review(data, pair))

    def test_first_visible_disagreement_stays_visible_at_each_later_clock(self):
        for offset in (-2, -3):
            for time, first in ((-60, "admission"), (-30, "publication"), (5, "quote")):
                with self.subTest(offset=offset, time=time):
                    data, pair = case(offset)
                    data["bars"].append(dict(data["bars"][20], volume=10, received_at=at(data, time)))
                    row = self.review(data, pair)
                    self.assertEqual(row["status"], "within_tolerance")
                    result = row["selection"]
                    self.assertEqual((result["status"], result["first_changed"]), ("withheld", first))
                    self.assertIn("price_conflict", result["reasons"])
                    self.assertEqual(result["checks"]["quote"]["conflicts"], 1)
                    self.assertEqual(result["checks"]["quote"]["count"], 254)
                    self.assertEqual(result["checks"]["decision"]["count"], 253)

    def test_scope_excludes_later_receipts_other_listings_and_days_outside_the_frozen_window(self):
        data, pair = case(-3)
        expected = self.review(data, pair)["selection"]
        for index in (0, 21, -4):
            data["bars"].append(dict(data["bars"][index], volume=2, received_at=at(data, 1)))
        data["bars"].append(dict(data["bars"][20], received_at=at(data, 2)))
        data["bars"].append(dict(data["bars"][20], volume=3, received_at=at(data, 5, 1)))
        self.assertEqual(self.review(data, pair)["selection"], expected)
        data["bars"][-1]["received_at"] = at(data, 5)
        self.assertEqual(self.review(data, pair)["selection"]["status"], "withheld")

    def test_existing_unresolved_variants_are_not_a_price_review(self):
        for change in ({"volume": 5}, {"issuer": "OTHER"}, {"revision": 2}, {"revision": 1, "withdrawn": True}):
            with self.subTest(change=change):
                data, pair = case()
                prior = data["sessions"][-2]
                data["bars"].append(dict(data["bars"][20], received_at=prior["decision"], **change))
                pair["listings"][0]["selection"] = selection(data)
                result = self.review(data, pair)["selection"]
                self.assertEqual(result["status"], "withheld")
                self.assertTrue("price_withdrawn" in result["reasons"] or "price_conflict" in result["reasons"])

    def test_valid_historical_revision_preserves_frozen_price_until_a_new_revision_arrives(self):
        data, pair = case(-3)
        change = dict(data["bars"][20], revision=1, volume=50, received_at=data["sessions"][-3]["decision"])
        data["bars"].append(change)
        pair["listings"][0]["selection"] = selection(data, -3)
        reviewed = self.review(data, pair)["selection"]
        self.assertEqual(reviewed["status"], "unchanged")
        self.assertEqual(reviewed["checks"]["decision"]["revised"], 1)
        data["bars"].append(dict(change, revision=2, volume=500, received_at=at(data, 4)))
        updated = self.review(data, pair)["selection"]
        self.assertIn("price_window_changed", updated["reasons"])
        self.assertEqual(updated["checks"]["quote"]["conflicts"], 0)
        self.assertEqual(updated["status"], "withheld")

    def test_same_count_changed_saved_receipt_and_incomplete_history_do_not_pass(self):
        data, pair = case()
        original = self.review(data, pair)["selection"]["checks"]["decision"]
        data["bars"][20]["received_at"] = data["sessions"][10]["decision"]
        changed = self.review(data, pair)["selection"]
        self.assertIn("snapshot_mismatch", changed["reasons"])
        after = changed["checks"]["decision"]
        self.assertEqual(after["count"], original["count"])
        self.assertNotEqual(after["digest"], original["digest"])
        del data["bars"][20]
        pair["listings"][0]["selection"] = selection(data)
        missing = self.review(data, pair)["selection"]
        self.assertIn("price_history_incomplete", missing["reasons"])

    def test_fresh_protection_is_independent_of_a_late_dispute(self):
        data, pair = case()
        data["sessions"][-1]["actions_reviewed_at"] = at(data, 1)
        item = pair["listings"][0]
        item["selection"] = selection(data)
        previous = data["sessions"][-2]
        item["protection"] = {"signal_date": previous["date"], "input_id": item["selection"]["input_id"],
                              "observed_at": previous["decision"], "stop": 103, "target": 120, "pending": None}
        data["bars"].append(dict(data["bars"][20], volume=5, received_at=at(data, 1)))
        status = self.review(data, pair)
        self.assertEqual(status["selection"]["status"], "withheld")
        self.assertEqual(status["protection"]["trigger"], "stop")

    def test_malformed_snapshot_and_nonchronological_publication_fail_closed(self):
        data, pair = case()
        for field, value in (("input_id", "bad"), ("signal_date", pair["session"]),
                             ("admitted_at", at(data, -20)), ("published_at", at(data, 6)),
                             ("published_at", "2026-01-01T12:10:23-05:60"), ("extra", 1)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                bad = deepcopy(pair)
                bad["listings"][0]["selection"][field] = value
                self.review(data, bad)
        terms = pair["listings"][0]["selection"]
        terms["published_at"] = datetime.fromisoformat(terms["published_at"]).astimezone(UTC).isoformat()
        self.assertEqual(self.review(data, pair)["selection"]["status"], "unchanged")
        terms["published_at"] = at(data, 0, 1)
        self.assertIn("quote_before_publication", self.review(data, pair)["selection"]["reasons"])
