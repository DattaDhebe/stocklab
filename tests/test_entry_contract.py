"""Entry review input validation, agent parity and stale shortlist checks."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import _Manifest
from stock_pick_lab.picks import pick_stocks
from tests.test_entry_reviews import market, review, tape


class EntryContractTests(unittest.TestCase):
    def test_venue_quote_hours_require_a_reviewed_local_interval(self):
        data = tape()
        session = data["sessions"][-1]
        session.update(quote_open=session["open"], quote_close=session["close"])
        _Manifest(data)
        for change in ({"quote_close": session["open"]}, {"quote_open": session["decision"]},
                       {"quote_open": data["sessions"][-2]["close"]}, {"quote_open": 0},
                       {"quote_close": session["date"] + "T17:00:00+01:00"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                _Manifest({**data, "sessions": [*data["sessions"][:-1], {**session, **change}]})
        for missing in ({"quote_open"}, {"quote_close"}, {"calendar_known_at", "calendar_expires_at"}):
            incomplete = {k: v for k, v in session.items() if k not in missing}
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                _Manifest({**data, "sessions": [*data["sessions"][:-1], incomplete]})

    def test_demo_has_visible_block_missing_expiry_and_coverage_before_sizing(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "actions.json"
            command = parser()
            info = run(command.parse_args(["demo", "--format", "entry-review", "--output", str(path)]))
            self.assertTrue(info["synthetic"])
            source = _Manifest(json.loads(path.read_bytes()))
            current = source.calendar[max(source.calendar)]
            self.assertTrue(current.valid_at(current.decision))
            common = ["pick-stocks", "--evidence", str(path), "--as-of", info["as_of"],
                      "--affordable-first", "--limit", "8"]
            report = run(command.parse_args(common))
            self.assertEqual(report["entry_checks"]["reasons"],
                             {"action_announced": 1, "review_expired": 1, "review_missing": 1})
            strict = run(command.parse_args(common + ["--require-entry-review"]))
            self.assertEqual((report["universe"], report["matched"], strict["matched"]), (8, 4, 1))
            self.assertEqual(strict["affordability"]["reviewed"], strict["matched"])
            self.assertEqual(strict["direction_counts"], report["direction_counts"])
            self.assertEqual(strict["entry_checks"]["excluded"], 3)
            window = strict["matches"][0]["current"]["entry_review"]
            self.assertEqual(window["opens_at"], "2025-12-31T03:55:00+00:00")
            self.assertEqual(window["expires_at"], "2025-12-31T09:45:00+00:00")
            self.assertEqual(window["coverage_expires_at"], "2025-12-31T10:00:00+00:00")
            self.assertTrue(strict["matches"])
            self.assertTrue(all(item["current"]["entry_review"]["status"] == "covered"
                                for item in strict["matches"]))

    def test_manifest_is_strict_even_for_future_reviews(self):
        data = tape()
        valid = review(data)
        _Manifest(data)
        for change in ({"complete": 1}, {"complete": "yes"}, {"unknown": 1}, {"from": "2040-01-01"},
                       {"issuer": None}, {"ticker": "OTHER:007.A"}, {"received_at": valid["through"]},
                       {"reviewed_at": valid["expires_at"]}, {"expires_at": valid["reviewed_at"]},
                       {"basis_expires_at": valid["received_at"]}, {"source_expires_at": "2025-01-01T12:00:00"},
                       {"reviewed_at": valid["through"] + "T20:00:00+02:60"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                _Manifest({**data, "entry_reviews": [valid, {**valid, **change}]})
        for field in valid:
            with self.subTest(missing=field), self.assertRaises(ValueError):
                _Manifest({**data, "entry_reviews": [{k: v for k, v in valid.items() if k != field}]})

    def test_strict_flag_and_dated_cli(self):
        data = tape()
        review(data)
        view = market(data)
        with self.assertRaises(ValueError):
            pick_stocks(view, require_entry_review=1)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "review.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            args = parser().parse_args(["pick-stocks", "--evidence", str(path), "--as-of",
                                        str(view.as_of), "--require-entry-review"])
            self.assertEqual(run(args), pick_stocks(view, require_entry_review=True))

    def test_review_cannot_change_under_a_shortlist(self):
        data = tape()
        review(data)
        view = market(data)
        from stock_pick_lab.picks import select_affordable

        def swap(*args):
            result = select_affordable(*args)
            view.evidence._source.entry_reviews = ()
            return result

        with patch("stock_pick_lab.picks.select_affordable", swap), self.assertRaisesRegex(ValueError, "changed"):
            pick_stocks(view, require_entry_review=True, affordable_first=True)
