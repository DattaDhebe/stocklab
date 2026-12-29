"""Keep dated sale outcomes on the correct side of a frozen forecast."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from stock_pick_lab import horizon_replay
from stock_pick_lab.horizon_metrics import summarize
from tests.test_evidence import fixture
from tests.test_horizon_coverage import market
from tests.test_horizon_metrics import estimate_pair, sale
from tests.test_horizon_sale import bar, history, run_sale
from tests.test_replay_reads import book
from tests.test_training_identity import cohort


class HorizonSignalDateTests(unittest.TestCase):
    def test_forecast_date_alone_constrains_a_compact_sale_before_ranking(self):
        high = dict(estimate_pair(.9), signal_date="2025-01-10")
        low = dict(estimate_pair(.1), signal_date="2025-01-10")
        loser = low, dict(sale(-1, -.01, False), day="2025-01-13"), None
        for day in ("2024-12-31", "2025-01-10", "2025-02-29", 20250113, None):
            with self.subTest(day=day), self.assertRaises(ValueError):
                summarize([loser, (high, dict(sale(), day=day), None)])
        result = summarize([loser, (high, dict(sale(), day="2025-01-13"), None)])
        self.assertEqual(result["profit_forecast"]["ranking"]["within_date_auc"], 1)

    def test_incomplete_outcomes_cannot_predate_either_source_of_the_signal(self):
        signal = {"signal_date": "2025-01-10"}
        for status in ("skipped", "unfilled", "unresolved"):
            for source in ("forecast", "outcome"):
                forecast = estimate_pair() | (signal if source == "forecast" else {})
                row = {"status": status} | (signal if source == "outcome" else {})
                with self.subTest(status=status, source=source), self.assertRaises(ValueError):
                    summarize([(forecast, dict(row, day="2025-01-09"), None)])
                result = summarize([(forecast, dict(row, day="2025-01-10"), None)])
                self.assertEqual(result["states"][status], 1)
                self.assertEqual(result["completed"], 0)

    def test_a_later_exit_does_not_make_an_earlier_purchase_eligible(self):
        data = history()
        result = run_sale(data)
        for i in (200, 201):
            forecast = dict(estimate_pair(), signal_date=data["sessions"][i]["date"])
            with self.subTest(i=i), self.assertRaises(ValueError):
                summarize([(forecast, result, None)])
        original = dict(estimate_pair(), signal_date=data["sessions"][199]["date"])
        self.assertEqual(summarize([(original, result, None)])["completed"], 1)

    def test_undated_observations_stay_undated_even_with_an_exit_session(self):
        report = summarize([(estimate_pair(), sale(), None),
                            (estimate_pair(), dict(sale(), day="2025-01-10"), None)])
        ranking = report["profit_forecast"]["ranking"]
        self.assertEqual((report["completed"], ranking["undated"], ranking["scored_dates"]), (2, 2, 0))


class LatestReceiptTests(unittest.TestCase):
    def test_latest_outcomes_must_match_their_own_cost_case_before_any_grade(self):
        data = history()
        bar(data, 15, close=100.45)
        baseline, record, _, _ = cohort(data)
        record()
        latest = baseline.report()["latest"]
        self.assertEqual([latest[c]["all"]["wins"] for c in ("normal", "doubled")], [1, 0])
        simulate = horizon_replay.replay_sale
        for multiple in (1, 2):
            for fault in ("cost", "replacement", "refusal"):
                audit, record, _, _ = cohort(data)
                original = {}

                def swap(view, row, signal, period, terms, *args, multiple=multiple, fault=fault,
                         original=original, **kwargs):
                    if terms.multiple not in original:
                        original[terms.multiple] = simulate(view, row, signal, period, terms, *args, **kwargs)
                        return original[terms.multiple]
                    if terms.multiple == multiple and fault == "cost":
                        terms = replace(terms, multiple=3 - multiple)
                    result = simulate(view, row, signal, period, terms, *args, **kwargs)
                    if terms.multiple == multiple:
                        if fault == "replacement":
                            return original[3 - multiple]
                        if fault == "refusal":
                            return {"status": "unfilled", "reason": "open_gap"}
                    return result

                with self.subTest(multiple=multiple, fault=fault), patch.object(horizon_replay, "replay_sale", swap):
                    with self.assertRaises(ValueError):
                        record()
                    self.assertEqual(audit.mature, 0)
                    self.assertFalse(audit.walk.report()["mature_forecasts"])

    def test_revision_after_the_terminal_close_is_valid_only_in_the_latest_view(self):
        data = fixture(count=346)
        close = data["bars"][2 * 270]
        data["bars"].append(dict(close, close=close["low"], revision=1, received_at=data["sessions"][271]["open"]))
        tape = market(data)
        report = horizon_replay.replay_horizons(tape, book(tape, schedule=(255,)))
        row, = report["swing"]["details"]
        for cost in ("normal", "doubled"):
            old, new = row["original"][cost], row["latest"][cost]
            self.assertEqual((old["status"], new["status"]), ("completed", "completed"))
            self.assertLess(new["net_pnl"], old["net_pnl"])
            self.assertEqual(report["swing"]["latest"][cost]["all"]["completed"], 1)
