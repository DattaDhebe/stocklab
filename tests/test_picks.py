"""Agent decisions from fictional point-in-time history."""

import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.data import read_bars
from stock_pick_lab.demo import write_demo
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.forecasts import write_forecast_demo
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.picks import _opinion, pick_stocks
from stock_pick_lab.research import Market
from tests.test_evidence import fixture


class PickTests(unittest.TestCase):
    def test_agent_does_not_turn_a_decimal_tie_into_a_direction(self):
        from tests.test_trend_ties import _market, _tie

        for ticks, earlier in [(1282, 1.20), (1289, 1.35)]:
            with self.subTest(ticks=ticks):
                market = _market(_tie(ticks, earlier=earlier))
                report = pick_stocks(market, ticker="XNAS:0003", basis="technical")
                view = report["matches"][0]["current"]
                self.assertEqual(view["direction"], "mixed")
                self.assertEqual(view["signals"]["technical"], 0)
                self.assertIsNone(view["levels"])
                self.assertEqual(view["features"]["sma_relations"]["close_vs_sma_50"], 0)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "market.evidence.json"

    def load(self, data):
        self.file.write_text(json.dumps(data))
        return load_evidence(self.file, date.fromisoformat(data["sessions"][-1]["date"])).market()

    def test_compare_prior_sale_cost_and_estimates_independently_of_direction(self):
        from stock_pick_lab.picks import _sale_outcome

        for rose, won, expected in ((True, True, "rise_win"), (True, False, "rise_no_win"),
                                    (False, True, "no_rise_win"), (False, False, "no_rise_no_win")):
            self.assertEqual(_sale_outcome({"status": "completed", "sale_above_entry": rose, "net_win": won}), expected)
        self.assertEqual(_sale_outcome({"status": "unresolved"}), "unresolved")
        self.assertEqual(_sale_outcome({}), "unavailable")
        demo = write_forecast_demo(self.root / "practice", "us", joint=True)
        end = load_evidence(Path(demo["evidence"]), date.fromisoformat(demo["as_of"])).market(selector="full")
        end_history = load_forecast_history(end, Path(demo["book"]), demo["study_id"])
        unfilled = pick_stocks(end, history=end_history, prior_sale="unfilled", prior_sale_accuracy="unknown")
        self.assertEqual([r["ticker"] for r in unfilled["matches"]], ["XNAS:SPL_THIN"])
        market = load_evidence(Path(demo["evidence"]), date(2025, 12, 29)).market(selector="full")
        history = load_forecast_history(market, Path(demo["book"]), demo["study_id"])
        for options in ({"prior_sale": "rise_win"}, {"prior_profit_accuracy": "unknown"},
                        {"prior_sale_accuracy": "incorrect"}, {"prior_sale": "rise"}):
            with self.assertRaises(ValueError):
                pick_stocks(market, **options)
        with self.assertRaises(ValueError):
            pick_stocks(market, history=history, prior_sale="win")
        rows = []
        for name in ("rise_win", "rise_no_win", "no_rise_win", "no_rise_no_win", "unresolved",
                     "unfilled", "skipped", "unavailable"):
            report = pick_stocks(market, history=history, prior_sale=name, limit=50)
            for row in report["matches"]:
                self.assertEqual(row["prior_sale"], name)
                rows.append(row)
        self.assertEqual(len({r["ticker"] for r in rows}), report["universe"])
        self.assertEqual(len(rows), report["universe"])
        graded = [r for r in rows if r["prior_sale"].endswith("_win")]
        self.assertTrue(graded)
        for row in graded:
            verdict = row["last_mature"]["sale_forecast"]["normal"]
            names = {True: "correct", False: "incorrect", None: "unknown"}
            query = {"prior_sale": row["prior_sale"], "prior_profit_accuracy": names[verdict["profit_correct"]],
                     "prior_sale_accuracy": names[verdict["sale_rise_correct"]]}
            result = pick_stocks(market, history=history, ticker=row["ticker"], capital=1, **query)
            self.assertEqual(result["matched"], 1)
            self.assertEqual(result["matches"][0]["last_mature"], row["last_mature"])
            for key in ("prior_profit_accuracy", "prior_sale_accuracy"):
                other = {**query, key: "incorrect" if query[key] == "correct" else "correct"}
                self.assertEqual(pick_stocks(market, history=history, ticker=row["ticker"], **other)["matched"], 0)

    def test_secondary_receipt_controls_changed_news_filter_and_explanation(self):
        data = fixture(count=205)
        initial, latest = data["sessions"][-2:]
        data["sentiment"] = [{
            "issuer": "CITY", "ticker": data["listings"][0]["ticker"], "id": "synthetic", "score": -.6,
            "published_at": initial["open"], "received_at": initial["close"],
            "verification_received_at": latest["close"],
        }]
        match, = pick_stocks(self.load(data), basis="reports", updated="news", direction="fall")["matches"]
        self.assertIsNone(match["previous"]["reports"]["news"])
        self.assertEqual(match["current"]["reports"]["news"]["with_secondary_receipt"], 1)
        self.assertTrue(match["news_updated"])
        self.assertIsNone(match["current"]["levels"])

    def test_current_and_previous_rise_forecast_and_fall_in_score(self):
        info = write_forecast_demo(self.root / "demo", "us")
        day = date(2025, 12, 24)
        market = load_evidence(info["evidence"], day).market(selector="full")
        book = Path(info["book"])
        history = load_forecast_history(market, book, info["study_id"])
        report = pick_stocks(market, history=history, ticker="XNAS:SPL_THIN", basis="forecast")
        pick, = report["matches"]
        self.assertEqual(pick["current"]["forecast"]["probability"], .4)
        self.assertEqual(pick["previous"]["forecast"]["probability"], .6)
        self.assertAlmostEqual(pick["forecast_change_pp"], -20)
        self.assertEqual(pick["current"]["direction"], "non_rise")
        self.assertEqual(pick["previous"]["direction"], "rise")
        self.assertEqual(pick["change"], "weakened")
        reversal = pick_stocks(market, history=history, basis="forecast", previous_direction="rise",
                               direction="non_rise", change="weakened")
        self.assertEqual([item["ticker"] for item in reversal["matches"]], ["XNAS:SPL_THIN"])
        self.assertEqual(pick["changed_signals"], ["forecast"])
        self.assertIsNone(pick["current"]["levels"])
        self.assertIsNotNone(pick["previous"]["levels"]["target"])
        self.assertEqual(report["previous_date"], "2025-12-23")
        self.assertEqual(pick_stocks(market, history=history, min_rise_probability=.7)["matches"], [])
        self.assertEqual(pick_stocks(market, history=history, basis="forecast", direction="fall")["matches"], [])
        args = ["pick-stocks", "--as-of", day.isoformat(), "--evidence", info["evidence"],
                "--book", str(book), "--study-id", info["study_id"], "--selector", "full",
                "--basis", "forecast", "--ticker", "XNAS:SPL_THIN"]
        self.assertEqual(report, run(parser().parse_args(args)))

    def test_previous_is_the_actual_visible_cross_section(self):
        data = fixture(count=205)
        stock = data["listings"][0]
        data["sentiment"] = [{"id": "late", "ticker": stock["ticker"], "issuer": stock["issuer"],
                              "published_at": data["sessions"][-2]["open"],
                              "received_at": data["sessions"][-1]["close"], "score": -1}]
        market = self.load(data)
        before = market.screen(3)
        report = pick_stocks(market, ticker=stock["ticker"], basis="reports")
        pick, = report["matches"]
        self.assertEqual(pick["current"]["direction"], "fall")
        self.assertEqual(pick["previous"]["direction"], "unavailable")
        self.assertIsNone(pick["previous"]["reports"]["news"])
        self.assertTrue(pick["news_updated"])
        self.assertEqual(pick_stocks(market, updated="news")["matched"], 1)
        self.assertEqual(pick_stocks(market, updated="filing")["matched"], 0)
        self.assertEqual(pick["changed_signals"], ["news"])
        self.assertEqual(pick["added_signals"], ["news"])
        self.assertEqual(pick["change"], "new")
        self.assertIsNone(pick["current"]["levels"])
        self.assertEqual(pick_stocks(market, basis="combined")["matches"][0]["current"]["direction"], "mixed")
        self.assertEqual(before, market.screen(3))

    def test_previous_direction_and_latest_completed_result_use_independent_dates(self):
        info = write_forecast_demo(self.root / "demo", "us")
        options = ["pick-stocks", "--evidence", info["evidence"], "--selector", "full",
                   "--book", info["book"], "--study-id", info["study_id"]]

        def query(day, *flags):
            return run(parser().parse_args([*options, "--as-of", day, *flags]))

        found = query("2025-12-29", "--prior-accuracy", "correct", "--prior-result", "loss", "--limit", "1")
        row, = found["matches"]
        self.assertEqual(row["ticker"], "XNAS:SPL_FLAT")
        self.assertEqual(found["previous_date"], "2025-12-24")
        self.assertEqual(row["last_mature"]["signal_date"], "2025-12-22")
        self.assertEqual(row["last_mature"]["end_date"], found["signal_date"])
        self.assertLess(row["last_mature"]["normal"]["net_pnl"], 0)
        self.assertEqual(row["last_mature"]["normal"]["direction"], "rise")
        overrides = query("2025-12-29", "--ticker", row["ticker"], "--capital", "100", "--cost-bps", "999")
        self.assertEqual(row["last_mature"], overrides["matches"][0]["last_mature"])
        withheld = query("2025-12-23", "--prior-accuracy", "unknown", "--prior-result", "unavailable")
        self.assertEqual(withheld["matched"], withheld["universe"])
        self.assertEqual(withheld["matches"][0]["last_mature"]["status"], "no_mature_window")
        self.assertEqual(query("2025-12-23", "--prior-result", "win")["matched"], 0)
        missed = query("2025-12-29", "--prior-accuracy", "incorrect", "--prior-result", "non_call")
        self.assertEqual(missed["matched"], 2)
        for item in missed["matches"]:
            self.assertIsNone(item["last_mature"]["normal"]["net_pnl"])

    def test_net_negative_forecast_is_not_a_decline_when_other_votes_cancel(self):
        votes = {"technical": 1, "news": -1, "forecast": -1, "filing": None}
        self.assertEqual(_opinion(votes), "non_rise")
        self.assertEqual(_opinion(dict(votes, filing=-1)), "fall")

    def test_expired_bad_news_is_distinct_from_new_support(self):
        data = fixture(count=205)
        stock = data["listings"][0]
        known = data["sessions"][-6]["decision"]
        data["sentiment"] = [{"id": "old", "ticker": stock["ticker"], "issuer": stock["issuer"],
                              "published_at": known, "received_at": known, "score": -1}]
        market = self.load(data)
        pick, = pick_stocks(market, ticker=stock["ticker"])["matches"]
        self.assertEqual(pick["change"], "improved")
        self.assertFalse(pick["news_updated"])
        self.assertEqual(pick["lost_signals"], ["news"])
        self.assertEqual(pick["added_signals"], [])

    def test_non_session_cutoff_withholds_dated_signal(self):
        data = fixture(count=205)
        day = self.load(data).as_of + timedelta(days=1)
        stale = load_evidence(self.file, day).market()
        self.assertEqual(stale.evidence.input_id, stale.reproject().evidence.input_id)
        pick, = pick_stocks(stale, ticker=data["listings"][0]["ticker"])["matches"]
        self.assertEqual(pick["current"]["reasons"], ["cutoff_missing"])
        self.assertEqual(pick["current"]["direction"], "unavailable")
        self.assertIsNone(pick["current"]["levels"])

    def test_qualified_risk_chart_and_price_trend_without_a_model(self):
        for venue in (("XLON", "Europe/London", "GBP"), ("NSE", "Asia/Kolkata", "INR"),
                      ("XTKS", "Asia/Tokyo", "JPY"), ("XNAS", "America/New_York", "USD")):
            market = self.load(fixture(*venue))
            report = pick_stocks(market, basis="technical", direction="rise", reward_risk=3,
                                 compare_sessions=3)
            pick, = report["matches"]
            now = pick["current"]
            self.assertIsNone(now["forecast"])
            self.assertFalse(report["verified_accuracy"])
            self.assertEqual(now["direction"], "rise")
            self.assertEqual(pick["change"], "unchanged")
            self.assertEqual(report["previous_date"], market.sessions[-4].isoformat())
            levels = now["levels"]
            self.assertAlmostEqual(levels["target"], now["close"] + 3 * (now["close"] - levels["stop_loss"]))
            self.assertGreater(levels["quantity"], 0)
            self.assertEqual(pick_stocks(market, basis="forecast")["matches"], [])

    def test_decline_is_visible_without_a_long_entry(self):
        data = fixture()
        for i, row in enumerate(data["bars"][::2]):
            price = 140 - i * .1 + i % 2 * .03
            row.update(open=price, high=price + .2, low=price - .2, close=price)
        market = self.load(data)
        pick, = pick_stocks(market, direction="fall")["matches"]
        self.assertEqual(pick["current"]["direction"], "fall")
        self.assertEqual(pick["current"]["screen_status"], "NO_TRADE")
        self.assertIsNone(pick["current"]["levels"])
        self.assertEqual(pick_stocks(market)["matches"], [])

    def test_newly_reviewed_financials_are_not_backdated(self):
        data = fixture(count=210)
        sessions = data["sessions"]
        latest = sessions[-1]["close"]
        known = sessions[-4]["open"]
        fields = {"ticker": data["listings"][0]["ticker"], "issuer": "CITY", "period": "quarter",
                  "basis": "test", "currency": "USD", "scope": "group",
                  "published_at": known, "received_at": known, "reviewed_at": known}
        data["filings"] = [
            {**fields, "period_end": "2024-09-30", "revenue": 100, "net_profit": 10},
            {**fields, "period_end": "2025-09-30", "reviewed_at": latest, "revenue": 150, "net_profit": 13},
        ]
        m = self.load(data)
        pick, = pick_stocks(m, basis="reports", updated="filing", change="new")["matches"]
        self.assertTrue(pick["filing_updated"])
        self.assertEqual(pick["current"]["direction"], "rise")
        self.assertEqual(pick["changed_signals"], ["filing"])
        self.assertEqual(pick["current"]["reports"]["filing"]["revenue_growth_yoy"], .5)
        self.assertIsNone(pick["previous"]["levels"])

    def test_csv_and_stale_session_never_invent_reports_or_probabilities(self):
        path = self.root / "d.csv"
        write_demo(path, "us")
        bars = read_bars(path)
        market = Market(bars, date(2025, 12, 31))
        self.assertEqual(pick_stocks(market, basis="reports")["matches"], [])
        self.assertEqual(pick_stocks(market, min_rise_probability=0)["matches"], [])
        stale = Market(bars, date(2026, 1, 1))
        result = pick_stocks(stale, ticker="XNAS:ALPHA")["matches"][0]
        self.assertEqual(result["current"]["direction"], "unavailable")
        self.assertIsNone(result["current"]["levels"])
        self.assertEqual(result["current"]["reasons"], ["cutoff_missing"])

    def test_reject_filters_and_no_unrelated_ticker(self):
        market = self.load(fixture())
        for kwargs in ({"compare_sessions": 0}, {"compare_sessions": True}, {"news_days": 0},
                       {"prior_accuracy": "correct"}, {"prior_result": "loss"}, {"prior_result": "unknown"},
                       {"basis": "unknown"}, {"limit": 51}, {"min_rise_probability": float("nan")},
                       {"ticker": "NSE:007.A"}, {"reward_risk": -1}, {"report_days": 0},
                       {"cost_bps": -1}, {"capital": 0}, {"direction": "buy"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                pick_stocks(market, **kwargs)
