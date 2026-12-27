"""An affordable fourth-ranked listing crosses a bonus date in four fictional markets."""

import json
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.demo import DEMO_MARKETS


def cli(*args):
    with redirect_stderr(StringIO()):
        return run(parser().parse_args(list(args)))


def example(root, venue):
    flags = ["--compress"] if venue in ("japan", "uk") else []
    return cli("demo", "--format", "bonus-replay", "--output", str(root), "--market", venue, *flags)


class BonusDemoTests(unittest.TestCase):
    def test_interrupted_holding_and_untouched_control_cash(self):
        for venue in DEMO_MARKETS:
            with self.subTest(venue=venue), TemporaryDirectory() as folder:
                demo = example(Path(folder) / "demo", venue)
                data = json.loads(Path(demo["evidence"]).read_bytes())
                action, = data["actions"]
                ticker = demo["bonus_ticker"]
                self.assertEqual((demo["first_signal"], demo["entry_date"], demo["ex_date"]),
                                 ("2025-08-20", "2025-08-21", "2025-08-22"))
                self.assertTrue(demo["synthetic"] and data["synthetic"])
                self.assertEqual(ticker, data["exchange"] + ":SPL_BONUS")
                self.assertEqual((action["kind"], action["numerator"], action["denominator"]), ("bonus", 1, 1))
                self.assertEqual((action["ticker"], action["ex_date"]), (ticker, demo["ex_date"]))
                sessions = {row["date"]: row for row in data["sessions"]}
                self.assertEqual(action["known_at"], sessions[demo["entry_date"]]["decision"])
                bars = {bar["date"]: bar for bar in data["bars"] if bar["ticker"] == ticker}
                self.assertEqual(bars[demo["ex_date"]]["open"] * 2, bars[demo["entry_date"]]["close"])
                result = cli("replay-horizons", "--evidence", demo["evidence"], "--book", demo["book"],
                             "--study-id", demo["study_id"], "--as-of", demo["as_of"], "--selector", "full",
                             "--slot-study", "--funded-horizons", "--order-review")
                self.assertFalse(result["verified_accuracy"])
                study = result["funded"]
                screen = study["slot_screen"]["swing"]
                self.assertEqual((screen["original_positive"], screen["feasible"]), (3, 1))
                self.assertEqual(screen["from_below_third"]["affordable"], 1)
                for case in study["scenarios"]:
                    original = case["original"]
                    self.assertTrue(original["complete"])
                    self.assertEqual((original["reserved"], original["ending_cash"]), (0, 100000))
                    if case["horizon"] != "swing":
                        continue
                    book = case["affordable"]
                    self.assertFalse(book["complete"])
                    self.assertIsNone(book["ending_cash"])
                    self.assertEqual(book["halt"], {"date": demo["ex_date"], "ticker": ticker,
                                                   "reason": "unsupported_action"})
                    self.assertEqual((book["reserved"], book["unresolved"]), (1, 1))
                    subset = case["slot_sales"]["affordable"]["below_top_three"]
                    self.assertEqual((subset["purchases"], subset["completed"], subset["open_positions"]), (1, 0, 1))
                    self.assertIsNone(case["affordable_vs_original"])

    def test_repeated_generation_is_identical_and_never_overwrites(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            first, second = (example(root / key, "us") for key in ("one", "two"))
            self.assertEqual(first["study_id"], second["study_id"])
            for key in ("evidence", "horizon_models"):
                self.assertEqual(Path(first[key]).read_bytes(), Path(second[key]).read_bytes())
            books = [{p.name: p.read_bytes() for p in Path(item["book"]).iterdir()} for item in (first, second)]
            self.assertEqual(*books)
            with self.assertRaises(FileExistsError):
                example(root / "one", "us")
