"""Fictional panel replays. Never substitute a submitted order for a completed sale."""

import json
import unittest
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.minute_account import Sale
from stock_pick_lab.minute_panel import demo_panel, parse_panel
from stock_pick_lab.minute_replay import _pair, _prior_test, _Training, replay_intraday


class SummaryTests(unittest.TestCase):
    def test_strict_receipt_clock_changes_an_early_retry_and_preserves_the_control(self):
        data = demo_panel("us")
        minutes = data["sessions"][240]["observations"]["XNAS:SPL_A"]
        minutes[116] = [102, 103, 96, 97, 1000, 1_000_000, 2_000_000]
        minutes[117] = [105, 106, 104, 105, 1_000_000, 1_000_000, 2_000_000]
        minutes[118] = [92, 93, 91, 92, 1_000_000, 1_000_000, 2_000_000]
        control = replay_intraday(data, detail_limit=100)
        strict = replay_intraday(data, detail_limit=100, retry_after_receipt=True)
        self.assertTrue(control["precommitted_exit_retries"])
        self.assertFalse(strict["precommitted_exit_retries"])
        self.assertNotEqual(control["replay_id"], strict["replay_id"])
        self.assertEqual(control["input_id"], strict["input_id"])
        fixed = strict["accounts"][0]
        self.assertLess(fixed["net_on_sales"], control["accounts"][0]["net_on_sales"])
        self.assertEqual(fixed["reasons"]["stop_retry_not_yet_known"], 1)
        self.assertEqual(fixed["completed"], 2)
        with self.assertRaises(ValueError):
            replay_intraday(data, retry_after_receipt=1)

    def test_receipt_covers_vetoes_orders_and_all_costs(self):
        data = demo_panel("uk")
        report = replay_intraday(data, detail_limit=2)
        self.assertTrue(report["synthetic"])
        self.assertFalse(report["verified_accuracy"])
        self.assertFalse(report["trading_authority"])
        self.assertEqual(len(report["accounts"]), 8)
        control = report["accounts"][0]
        self.assertEqual(control["counts"]["buy_rejected"], 1)
        self.assertEqual(control["last_events"][-1]["reason"], "participation")
        self.assertEqual(control["completed"], 2)
        self.assertEqual(control["wins"], 1)
        self.assertEqual(control["closing_cash"], report["initial_cash"] + control["net_on_sales"])
        self.assertGreater(control["closing_drawdown_pct"], 0)
        # The final session leaves cash unchanged. Keep the first date of the tied low.
        self.assertEqual(control["observed_drawdown"], {
            "closes": 3, "through": report["last_date"], "max_drawdown_pct": control["closing_drawdown_pct"],
            "worst_date": data["sessions"][241]["start"][:10],
        })
        self.assertLess(report["accounts"][2]["net_on_sales"], control["net_on_sales"])
        self.assertTrue(control["decision_digest"])
        self.assertGreater(control["completed"], 0)
        self.assertEqual(control["completed"], control["wins"] + control["losses"] + control["breakeven"])
        self.assertGreater(report["opportunities"]["contested"], 0)
        for account in report["accounts"]:
            self.assertLessEqual(len(account["last_events"]), 2)
            self.assertFalse(account["unresolved"])
        report["accounts"][0]["last_events"].pop()
        with self.assertRaisesRegex(ValueError, "differ"):
            replay_intraday(data, detail_limit=2, record=report)

    def test_exact_zero_does_not_pass_and_a_late_sale_cannot_change_the_cutoff(self):
        cutoff = datetime(2025, 2, 7, tzinfo=UTC)
        before = cutoff - timedelta(microseconds=1)
        rows = [Sale("A", "breakout", 1, 2, 3, before),
                Sale("A", "breakout", -2, -1, 6, before)] * 10
        rows.append(Sale("A", "breakout", 2, 3, 3, cutoff))
        rows.extend([Sale("B", "reversal", 1, 2, 3, before)] * 19)
        training = _Training()
        means, audit = training.freeze(rows, cutoff)
        self.assertEqual(means, {})
        self.assertEqual(audit["published_sales"], 39)
        means, later = training.freeze(rows, cutoff + timedelta(microseconds=1))
        self.assertEqual(means, {("A", "breakout"): Fraction(2, 63)})
        self.assertEqual(later["published_sales"], 40)
        self.assertEqual(training.freeze(rows, cutoff + timedelta(minutes=1))[1]["published_digest"],
                         later["published_digest"])
        self.assertEqual(audit["published_sales"], 39)

    def test_prior_high_cost_check_requires_twenty_visible_traded_opens(self):
        data = demo_panel("us")
        ticker = data["listings"][0]["ticker"]
        # Even a spectacular test day high cannot enter its own cost estimate.
        for day in data["sessions"][220:240]:
            for bar in day["observations"][ticker][111:]:
                bar[:4] = [102] * 4
        data["sessions"][240]["observations"][ticker][111][1] = 900
        panel = parse_panel(data)
        args = ticker, 111, 102 * 10**8, 50
        result = _prior_test(panel, 240, 1, "profitable")(*args)
        self.assertEqual(result["mean_high_factor"], 1)
        self.assertEqual(result["reason"], "cost_veto")
        self.assertIsNone(_prior_test(panel, 240, 1, "complete")(*args)["reason"])
        data["sessions"][238]["observations"][ticker][111][4:6] = [0, None]
        missing = _prior_test(parse_panel(data), 240, 1, "complete")(*args)
        self.assertEqual(missing, {"sessions": 19, "reason": "window_unknown"})

    def test_late_liquidation_cannot_withdraw_an_earlier_fold_or_change_its_digest(self):
        data = demo_panel("us")
        minutes = data["sessions"][239]["observations"]["XNAS:SPL_A"]
        minutes[111][4] = 10_000_000
        for i in range(116, 150):
            minutes[i] = [102, 103, 101, 102, 200_000, 1_000_000, 2_000_000]
        minutes[140][4] = 1
        minutes[145][-1] = 86_400_000_000
        settings = {"policy": "delayed", "ranking": "technical", "stress": 1}
        minutes[145][4] = 10_000_000
        _, sold = _pair(parse_panel(data), settings, 1)
        minutes[145][4] = 1
        _, unresolved = _pair(parse_panel(data), settings, 1)
        self.assertTrue(sold["training"]["complete"])
        self.assertFalse(unresolved["training"]["complete"])
        self.assertEqual(sold["folds"], 1)
        for field in ("fold_digest", "last_fold", "decision_digest", "completed"):
            self.assertEqual(sold[field], unresolved[field])

    def test_training_halt_and_no_sale_are_distinct_from_a_loss(self):
        data = demo_panel("japan")
        ticker = data["listings"][0]["ticker"]
        for bar in data["sessions"][0]["observations"][ticker][112:]:
            bar[4:6] = [0, None]
        report = replay_intraday(data, detail_limit=0)
        fixed, learned = report["accounts"][:2]
        self.assertTrue(fixed["complete"])
        self.assertEqual(fixed["completed"], 2)
        self.assertEqual(fixed["last_events"], [])
        self.assertFalse(learned["complete"])
        self.assertEqual(learned["unresolved"]["reason"], "training_halted")
        self.assertEqual(learned["evaluated_dates"], 0)
        self.assertIsNone(learned["closing_cash"])
        self.assertIsNone(learned["net_win_rate_pct"])
        self.assertIsNone(learned["closing_drawdown_pct"])
        self.assertEqual(learned["observed_drawdown"], {
            "closes": 0, "through": None, "max_drawdown_pct": None, "worst_date": None,
        })
        self.assertEqual(learned["training"]["unresolved"]["tickers"], [ticker])

    def test_pending_settlement_does_not_supply_a_closing_valuation(self):
        data = demo_panel("india")
        ticker = data["listings"][0]["ticker"]
        session = data["sessions"][241]
        session["observations"][ticker][116][-1] = 86_400_000_000
        settings = {"policy": "delayed", "ranking": "technical", "stress": 1}
        fixed, _ = _pair(parse_panel(data), settings, 0)
        self.assertEqual(fixed["pending_cash_dates"], 1)
        self.assertEqual(fixed["observed_drawdown"], {
            "closes": 2, "through": session["start"][:10], "worst_date": session["start"][:10],
            "max_drawdown_pct": fixed["closing_drawdown_pct"],
        })

    def test_first_close_loss_survives_a_later_unresolved_position(self):
        data = demo_panel("us")
        ticker = data["listings"][0]["ticker"]
        first, second = data["sessions"][240:242]
        first["observations"][ticker][116:] = [row[:] for row in second["observations"][ticker][116:]]
        for bar in second["observations"][ticker][112:]:
            bar[4:6] = [0, None]
        report = replay_intraday(data, detail_limit=0)
        fixed = report["accounts"][0]
        self.assertEqual((fixed["completed"], fixed["net_on_sales"]), (1, -408.4))
        self.assertIsNone(fixed["closing_drawdown_pct"])
        self.assertEqual(fixed["observed_drawdown"], {
            "closes": 1, "through": report["test_start"], "worst_date": report["test_start"],
            "max_drawdown_pct": 0.4084,
        })

    def test_later_halt_keeps_previous_sale_but_withholds_final_account_performance(self):
        data = demo_panel("us")
        ticker = data["listings"][0]["ticker"]
        for bar in data["sessions"][241]["observations"][ticker][112:]:
            bar[4:6] = [0, None]
        for strict in (False, True):
            with self.subTest(strict=strict):
                report = replay_intraday(data, retry_after_receipt=strict, detail_limit=100)
                fixed = report["accounts"][0]
                self.assertEqual((fixed["evaluated_dates"], fixed["counts"]["buy_filled"]), (2, 2))
                self.assertEqual((fixed["completed"], fixed["wins"], fixed["losses"]), (1, 1, 0))
                sold, = [event for event in fixed["last_events"]
                         if event["kind"] == "sell" and event["status"] == "filled"]
                self.assertEqual(sold["date"], report["test_start"])
                self.assertGreater(fixed["net_on_sales"], 0)
                self.assertEqual(fixed["observed_drawdown"], {
                    "closes": 1, "through": report["test_start"], "max_drawdown_pct": 0, "worst_date": None,
                })
                self.assertFalse(fixed["complete"])
                self.assertEqual(fixed["unresolved"], {"date": data["sessions"][241]["start"][:10],
                                                       "reason": "open_position", "tickers": [ticker]})
                for field in ("closing_cash", "return_pct", "closing_drawdown_pct"):
                    self.assertIsNone(fixed[field])

    def test_declared_input_and_order_bytes_change_even_when_cash_does_not(self):
        data = demo_panel("india")
        original = replay_intraday(data, detail_limit=0)
        first = original["accounts"][0]
        # Zero-volume execution replaces a submitted rejection with another rejection.
        ticker = data["listings"][0]["ticker"]
        data["sessions"][-1]["observations"][ticker][111][4:6] = [0, None]
        changed = replay_intraday(data, detail_limit=0)
        other = changed["accounts"][0]
        self.assertEqual(first["closing_cash"], other["closing_cash"])
        self.assertNotEqual(original["input_id"], changed["input_id"])
        self.assertNotEqual(first["decision_digest"], other["decision_digest"])
        self.assertEqual(original["accounts"][1]["fold_digest"], changed["accounts"][1]["fold_digest"])
        self.assertNotEqual(original["replay_id"], changed["replay_id"])

    def test_controls_match_dates_without_changing_the_primary_account(self):
        data = demo_panel("us")
        short = data["listings"][-1]["ticker"]
        del data["sessions"][0]["observations"][short]
        report = replay_intraday(data, policy="reserve", controls=True)
        controls = report["listing_controls"]
        self.assertEqual(len(controls), 6)
        self.assertEqual(controls[-2]["status"], "insufficient_history")
        self.assertEqual(controls[-1]["training_sessions"], 239)
        self.assertEqual(controls[0]["training_sessions"], 240)
        self.assertEqual(controls[0]["accounts"][0]["decision_digest"],
                         controls[1]["accounts"][0]["decision_digest"])
        self.assertEqual(report["coverage"]["excluded"], [short])

    def test_cli_saved_report_can_be_rechecked_but_never_overwritten(self):
        def cli(*args):
            return run(parser().parse_args(list(map(str, args))))

        with TemporaryDirectory() as tmp:
            panel = Path(tmp) / "sample.intraday.json"
            record = Path(tmp) / "record.intraday.json"
            cli("demo", "--format", "minute-panel", "--market", "uk", "--output", panel)
            args = "replay-intraday", "--input", panel, "--minute-policy", "immediate"
            first = cli(*args, "--output", record)
            self.assertEqual(first, json.loads(record.read_bytes()))
            self.assertEqual(cli(*args, "--minute-record", record), first)
            with self.assertRaises(FileExistsError):
                cli(*args, "--output", record)
            for invalid in ("null", '{"a":1,"a":2}'):
                record.write_text(invalid)
                with self.assertRaises(ValueError):
                    cli(*args, "--minute-record", record)

    @unittest.skipUnless(find_spec("mcp"), "Install the mcp extra")
    def test_preloaded_panel_requires_the_same_market_and_no_later_receipt(self):
        from datetime import date

        from stock_pick_lab.demo import write_evidence_demo
        from stock_pick_lab.evidence import load_evidence
        from stock_pick_lab.server import serve

        report = replay_intraday(demo_panel("uk"))
        with TemporaryDirectory() as tmp:
            for venue, cutoff in (("uk", "2025-12-18"), ("us", "2025-12-31")):
                path = Path(tmp) / (venue + ".evidence.json")
                write_evidence_demo(path, venue)
                market = load_evidence(path, date.fromisoformat(cutoff)).market()
                with self.assertRaisesRegex(ValueError, "matching dated evidence"):
                    serve(market, minute_replay=report)
