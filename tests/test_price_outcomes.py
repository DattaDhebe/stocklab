"""Synthetic fifth-close labels paired with the same independent simulated offers."""

import json
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from stock_pick_lab.economics import _Fill, _fill, _terms
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.replay import backtest
from stock_pick_lab.shortlist import (
    _check_direction,
    _direction,
    audit_shortlists,
    freeze_shortlists,
)
from tests import test_history
from tests.test_economics import Tape
from tests.test_evidence import fixture
from tests.test_replay import Tape as CsvTape


def audit(data, scores, **kwargs):
    cutoff = date.fromisoformat(data["sessions"][-1]["date"])
    market = Evidence(_Manifest(data), cutoff, None).market()
    schedule = {}
    for i, p in scores.items():
        day = market.sessions[i]
        if p == "missed":
            schedule[day] = None
            continue
        watch = [r for r in market.candidates(i) if r["status"] == "WATCH"]
        probabilities = {r["ticker"]: p for r in watch}
        schedule[day] = {"probabilities": probabilities, "shortlists": freeze_shortlists(watch, probabilities)}
    return audit_shortlists(market, schedule, **kwargs)


class PriceOutcomesTest(unittest.TestCase):
    def check_cash(self, outcome, ledger):
        self.assertTrue(outcome["amounts_available"])
        rows = outcome["by_direction"]
        self.assertEqual(set(rows), {"rise", "flat", "fall", "unknown", "unfilled"})
        for field in ("offered", "completed", "unfilled", "skipped", "unresolved", "wins", "losses", "breakeven"):
            self.assertEqual(sum(r[field] for r in rows.values()), ledger[field])
        self.assertAlmostEqual(sum(r["net"] for r in rows.values()), ledger["net"])
        for row in rows.values():
            self.assertAlmostEqual(row["gross_after_slippage"] - row["costs"], row["net"])
            self.assertEqual(row["wins"] + row["breakeven"] + row["losses"], row["completed"])

    def check_blocked(self, outcome):
        self.assertFalse(outcome["amounts_available"])
        for row in outcome["by_direction"].values():
            for key in ("gross_after_slippage", "costs", "net"):
                self.assertIsNone(row[key])

    def test_stopped_trade_rebounds_and_separate_cost_paths_reconcile(self):
        data = fixture(count=210)
        data["bars"][400]["low"] = 115
        report = audit(data, {199: .5, 200: .75, 204: .8, 209: .9})
        json.dumps(report, allow_nan=False)
        for scope, mature in (("disjoint", 2), ("all", 3)):
            view = report[scope]
            for case in ("normal", "doubled"):
                for arm in ("rank", "calls", "trend", "momentum"):
                    result = view["price_outcomes"][case][arm]
                    self.check_cash(result, view["economics"][case][arm])
                    self.assertEqual(result["offered"], mature)
                    self.assertEqual(result["matched_sales"], mature)
                    self.assertEqual(result["correct"], mature)
                    self.assertEqual(result["stopped_then_rose"], 1)
                    self.assertEqual(result["correct_but_lost"], 1 if case == "normal" else mature)
                    self.assertEqual(result["by_direction"]["rise"]["losses"], result["correct_but_lost"])

    def test_direct_cost_arithmetic_and_exact_breakeven(self):
        data = fixture()
        result = audit(data, {199: .8})["disjoint"]["price_outcomes"]["normal"]["calls"]
        rise = result["by_direction"]["rise"]
        entry = Decimal(120) * Decimal("1.0005") * 83
        sale = Decimal("120.4") * Decimal(".9995") * 83
        self.assertEqual(rise["gross_after_slippage"], float(sale - entry))
        self.assertEqual(rise["costs"], float((entry + sale) * Decimal(".00085")))
        data["cost_bps"] = 0
        data["bars"][400].update(open=119.94)
        data["bars"][408].update(close=120.06, low=119.95)
        pairs = audit(data, {199: .8})["all"]["price_outcomes"]
        self.assertEqual(pairs["normal"]["calls"]["by_direction"]["rise"]["breakeven"], 1)
        self.assertEqual(pairs["normal"]["calls"]["correct_but_lost"], 0)
        self.assertEqual(pairs["doubled"]["calls"]["correct_but_lost"], 1)

    def test_non_rise_forecasts_are_graded_only_where_selected(self):
        data = fixture()
        data["bars"][408].update(close=120.06, low=119.95)
        view = audit(data, {199: .499})["disjoint"]
        for case, direction in (("normal", "flat"), ("doubled", "fall")):
            pairs = view["price_outcomes"][case]
            self.assertEqual(pairs["calls"]["offered"], 0)
            for arm in ("rank", "trend", "momentum"):
                result = pairs[arm]
                self.assertEqual(result["correct"], 1)
                self.assertEqual(result["correct_but_lost"], 1)
                self.assertEqual(result["by_direction"][direction]["losses"], 1)
                self.assertEqual(result["stopped_then_rose"], 0)

    def test_itemized_charges_and_distributions_reconcile_in_local_cash(self):
        data = fixture("XLON", "Europe/London", "GBP", .01, 10)
        del data["cost_bps"]
        data["charges"] = {"version": 1, "buy": [{"name": "entry", "fixed": .6, "increment": .01}],
                           "sell": [{"name": "sale", "fixed": .35, "increment": .01}]}
        data["actions"] = [{
            "ticker": data["listings"][0]["ticker"], "issuer": "CITY",
            "kind": "dividend", "amount": .2, "known_at": data["sessions"][200]["close"],
            "ex_date": data["sessions"][201]["date"], "pay_date": data["sessions"][203]["date"],
            "settled_at": data["sessions"][203]["close"],
        }]
        view = audit(data, {199: .8})["disjoint"]
        for scenario, cost in (("normal", .95), ("doubled", 1.9)):
            pairs = view["price_outcomes"][scenario]["calls"]
            self.check_cash(pairs, view["economics"][scenario]["calls"])
            self.assertEqual(pairs["matched_sales"], 0)
            self.assertEqual(pairs["by_direction"]["unknown"]["costs"], cost)
        # Prior volume permits 3,000 shares. The settled dividend contributes six pounds.
        gross = (120.4 * .9995 + .2 - 120 * 1.0005) * 3000 * .01
        unknown = view["price_outcomes"]["normal"]["calls"]["by_direction"]["unknown"]
        self.assertAlmostEqual(unknown["gross_after_slippage"], gross)

    def test_unfilled_reasons_and_unknown_terminal_price_never_become_matched_sales(self):
        data = fixture()
        view = audit(data, {199: .8}, capital=100)["disjoint"]
        result = view["price_outcomes"]["normal"]["calls"]
        self.assertEqual(result["by_direction"]["rise"]["unfilled"], 1)
        self.assertEqual((result["matched_sales"], result["correct"]), (0, 0))
        data["bars"][400].update(open=124, high=125)
        result = audit(data, {199: .8})["disjoint"]["price_outcomes"]["normal"]["calls"]
        self.assertEqual(result["by_direction"]["unfilled"]["unfilled"], 1)
        data["bars"][400].update(open=120, high=121, low=115)
        del data["bars"][408]
        view = audit(data, {199: .8})["disjoint"]
        result = view["price_outcomes"]["normal"]["calls"]
        self.check_cash(result, view["economics"]["normal"]["calls"])
        self.assertEqual(result["by_direction"]["unknown"]["losses"], 1)
        self.assertEqual((result["matched_sales"], result["stopped_then_rose"]), (0, 0))

    def test_aliased_session_or_listing_invalidates_entire_price_path(self):
        data = fixture()
        cutoff = date.fromisoformat(data["sessions"][-1]["date"])
        market = Evidence(_Manifest(data), cutoff, None).market()
        row, = market.candidates(199)
        signal, period = market.sessions[199], market.sessions[200:205]
        terms = _terms(market, None, 100000)
        bars = market.series[row["ticker"]]
        self.assertEqual(_direction(market, row, signal, period, terms), "rise")
        for day in period:
            original = bars[day]
            for wrong in (replace(original, date=signal), replace(original, symbol="OTHER")):
                bars[day] = wrong
                self.assertEqual(_direction(market, row, signal, period, terms), "unknown")
            bars[day] = original

    def test_mismatched_sale_cannot_be_attached_to_a_price_path(self):
        data = fixture()
        for changes in ({"ticker": "XNAS:OTHER"}, {"day": date.fromisoformat(data["sessions"][200]["date"])}):
            def misplaced(*args, changed=changes):
                return replace(_fill(*args), **changed)

            with (self.subTest(changes=changes),
                  patch("stock_pick_lab.shortlist._fill", side_effect=misplaced), self.assertRaises(ValueError)):
                audit(data, {199: .8})

    def test_missed_overlap_cost_gaps_and_unresolved_sales_withhold_amounts_only(self):
        data = fixture(count=210)
        report = audit(data, {199: .75, 200: "missed", 204: .6})
        self.check_blocked(report["all"]["price_outcomes"]["normal"]["calls"])
        self.assertEqual(report["all"]["price_outcomes"]["normal"]["calls"]["completed"], 2)
        self.assertTrue(report["disjoint"]["price_outcomes"]["normal"]["calls"]["amounts_available"])
        data["bars"][418]["volume"] = 1
        report = audit(data, {199: .75, 204: .25})["disjoint"]["price_outcomes"]
        self.check_blocked(report["normal"]["calls"])
        rank = report["normal"]["rank"]
        self.check_blocked(rank)
        self.assertEqual(rank["by_direction"]["rise"]["unresolved"], 1)
        self.assertEqual(rank["matched_sales"], 1)
        del data["cost_bps"]
        result = audit(data, {199: .8})["disjoint"]["price_outcomes"]["normal"]["rank"]
        self.check_blocked(result)
        self.assertEqual(result["by_direction"]["rise"]["unresolved"], 1)

    def test_skipped_and_unitemized_fills_preserve_counts_without_assumed_totals(self):
        data = fixture()
        signal = date.fromisoformat(data["sessions"][199]["date"])
        skipped = _Fill(data["listings"][0]["ticker"], "skipped", "invalid_stop", signal)
        with patch("stock_pick_lab.shortlist._fill", return_value=skipped):
            result = audit(data, {199: .8})["disjoint"]["price_outcomes"]["normal"]["rank"]
        self.check_blocked(result)
        self.assertEqual(result["by_direction"]["rise"]["skipped"], 1)
        self.assertEqual(result["matched_sales"], 0)

        def unitemized(*args):
            return replace(_fill(*args), gross_pnl=None)

        with patch("stock_pick_lab.shortlist._fill", side_effect=unitemized):
            result = audit(data, {199: .8})["disjoint"]["price_outcomes"]["normal"]["calls"]
        self.check_blocked(result)
        self.assertEqual(result["by_direction"]["rise"]["wins"], 1)
        self.assertEqual(result["matched_sales"], 1)

    def test_issuer_keeps_disjoint_groups_missing_windows_and_changed_identities(self):
        case = test_history.HistoryTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.data["bars"][2 * 254]["low"] = 110
        case.data["bars"][2 * 268].update(close=126.4632, low=126.4)
        case.market = case.read(case.data)
        case.reserve(253, .75)

        def record():
            history = load_forecast_history(case.market, case.book, case.study)
            with patch.object(Path, "open", side_effect=AssertionError("Unexpected file read")):
                return history.track_record(case.market, case.ticker)

        missing = record()["price_outcomes"]["normal"]["scored"]
        self.check_blocked(missing)
        self.assertEqual(missing["matched_sales"], 1)
        with (patch("stock_pick_lab.history._fill", side_effect=lambda *a: replace(_fill(*a), ticker="XNAS:B")),
              self.assertRaises(ValueError)):
            record()
        case.reserve(258, None)
        case.reserve(263, .25)
        report = record()
        for costs in ("normal", "doubled"):
            pairs = report["price_outcomes"][costs]
            for group, expected in (("scored", 2), ("calls", 1)):
                self.check_cash(pairs[group], report["economics"][costs][group])
                self.assertEqual(pairs[group]["matched_sales"], expected)
                self.assertEqual(pairs[group]["correct_but_lost"], expected)
                self.assertEqual(pairs[group]["stopped_then_rose"], 1)
        case.data["listings"].append({**case.data["listings"][0], "issuer": "OTHER",
                                      "from": case.days[266].isoformat(),
                                      "known_at": case.data["sessions"][266]["decision"]})
        case.market = case.read(case.data)
        changed = record()["price_outcomes"]["normal"]["scored"]
        self.check_blocked(changed)
        self.assertEqual(changed["offered"], 0)


def direction(tape):
    signal, *period = tape.sessions[-6:]
    terms = _terms(tape, None, 100000)
    view = SimpleNamespace(series=tape.series, evidence=SimpleNamespace(issuers={"XNAS:A": "A"}),
                           actions_between=tape.actions_between)
    return _direction(view, tape.rows[0], signal, period, terms)


class DamagedPriceTests(unittest.TestCase):
    def test_damaged_bars_never_generate_a_purchase_stop_or_terminal_grade(self):
        for offset, change in (
            (1, {"open": 0}), (1, {"open": False}), (1, {"open": None}),
            (1, {"high": 99}), (2, {"high": float("inf")}), (3, {"low": -1}),
            (4, {"low": "90"}), (5, {"close": 105}), (5, {"close": True}),
            (5, {"close": float("nan")}), (5, {"close": 1e-9}), (5, {"high": 1e13}),
        ):
            with self.subTest(offset=offset, change=change):
                tape = Tape()
                tape.edit(offset, **change)
                sale = tape.outcome()
                self.assertEqual((sale["status"], sale["reason"]), ("unresolved", "invalid_ohlc"))
                self.assertEqual(sale["date"], str(tape.sessions[offset - 6]))
                self.assertEqual(sale["entry"] is not None, offset > 1)
                for key in ("net_pct", "exit", "sale_above_entry", "label_available_at"):
                    self.assertIsNone(sale[key])
                self.assertEqual(direction(tape), "unknown")

    def test_known_direction_cannot_be_joined_to_a_damaged_receipt(self):
        fill = SimpleNamespace(reason="invalid_ohlc", entry=100)
        _check_direction("unknown", fill)
        for state in ("rise", "flat", "fall"):
            with self.subTest(state=state), self.assertRaises(ValueError):
                _check_direction(state, fill)

    def test_early_exit_preserves_sale_but_direction_still_needs_five_sessions(self):
        tape = Tape()
        tape.edit(2, low=95)
        original = tape.outcome()
        self.assertEqual(original["reason"], "stop")
        tape.edit(4, high=98)
        self.assertEqual(tape.outcome(), original)
        self.assertEqual(direction(tape), "unknown")

    def test_valid_opening_can_rule_out_entry_before_the_daily_range_is_known(self):
        tape = Tape()
        tape.edit(1, open=101, high=None, low=False, close=float("nan"))
        self.assertEqual(tape.outcome()["reason"], "open_gap")
        self.assertEqual(direction(tape), "unknown")
        replay = CsvTape(2)
        replay.bar(0, opening=89, high=None, low=False, close=float("nan"))
        self.assertEqual(backtest(replay, 1, 2)["picks"]["outcomes"], {"open_outside_plan": 1})

    def test_unusable_index_never_supplies_a_paired_return(self):
        for offset in (1, 3, 5):
            with self.subTest(offset=offset):
                tape = Tape()
                tape.edit(offset, tape.benchmark, close=105)
                terms = _terms(tape, None, 100000)
                self.assertIsNone(terms.benchmark_return(tape, tape.sessions[-5:]))
                self.assertEqual(tape.outcome()["status"], "completed")
        for change in ({"close": 105}, {"low": -10}, {"volume": True}, None):
            with self.subTest(change=change):
                replay = CsvTape(3, benchmark="INDEX:X")
                if change is None:
                    del replay.series[replay.benchmark][replay.sessions[-2]]
                else:
                    replay.bar(1, replay.benchmark, **change)
                result = backtest(replay, 1, 3)
                self.assertEqual(result["picks"]["resolved_trades"], 1)
                self.assertIsNone(result["benchmark"]["total_return_pct"])
                self.assertEqual(result["vs_benchmark"]["matched_windows"], 0)

    def test_replay_checks_each_held_quote_only_through_exit(self):
        for at, field in ((0, {"opening": 0}), (1, {"low": -1}), (2, {"close": 111})):
            with self.subTest(at=at, field=field):
                replay = CsvTape(3)
                replay.bar(at, **field)
                result = backtest(replay, 1, 3)
                for group in ("picks", "watch_pool"):
                    self.assertEqual(result[group]["outcomes"], {"invalid_ohlc": 1})
                    self.assertEqual(result[group]["unresolved"], 1)
                    self.assertIsNone(result[group]["total_return_pct"])
                self.assertEqual(result["recent_picks"][0]["entry"], 100 if at else None)
        replay = CsvTape(3)
        replay.bar(0, high=121)
        replay.bar(1, low=-1)
        self.assertEqual(backtest(replay, 1, 3)["picks"]["outcomes"], {"target": 1})
