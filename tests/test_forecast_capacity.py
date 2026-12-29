"""Storage and calendar ceilings on fictional opening schedules."""

import json
import unittest
from datetime import timedelta
from unittest.mock import patch

from stock_pick_lab import forecasts
from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.evidence import load_evidence
from stock_pick_lab.forecast_capacity import forecast_capacity
from stock_pick_lab.history import load_forecast_history
from tests import test_forecasts, test_horizon_scope
from tests.test_evidence import fixture
from tests.test_funding import fixture as horizon_fixture
from tests.test_funding import market_for


class CapacityTests(unittest.TestCase):
    def setUp(self):
        self.c = test_forecasts.ForecastTests()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()

    def history(self, index):
        return load_forecast_history(self.c.view(index), self.c.book, self.c.study_id)

    def test_new_plan_counts_actual_session_boundaries_and_disjoint_samples(self):
        c = self.c
        report = forecast_capacity(c.view(252), windows=7, cadence=1, candidate_rows=4, reservation_bytes=3500)
        self.assertTrue(report["planning_only"])
        self.assertFalse(report["verified_accuracy"])
        self.assertEqual(report["schedule"]["calendar_shortfall"], 1)
        self.assertEqual(report["schedule"]["additional"], 6)
        self.assertEqual(report["schedule"]["planned"], 7)
        self.assertEqual(report["schedule"]["unavailable_dates"], 1)
        self.assertEqual(report["projection"]["new_rows"], 24)
        self.assertEqual(report["projection"]["new_reservation_bytes"], 21000)
        direction = report["horizons"]["direction"]
        self.assertEqual(direction["with_terminal"], 6)
        self.assertEqual(direction["disjoint_with_terminal"], 2)
        self.assertEqual(direction["with_followup"], 1)
        self.assertEqual(direction["last_terminal_date"], str(c.days[-1]))
        self.assertEqual(report["horizons"]["swing"]["with_terminal"], 0)
        self.assertEqual(report["horizons"]["positional"]["missing_sessions"], 86)
        self.assertIsNone(report["study_id"])
        self.assertIsNone(report["reservation_set_id"])

    def test_exact_long_boundaries_and_calendar_extensions(self):
        c = self.c
        # The final supplied day is the 90th opening after the first planned signal.
        for count, swing, positional in ((268, 0, 0), (269, 1, 0), (343, 5, 0), (344, 5, 1), (349, 5, 2)):
            data = fixture("XTKS", "Asia/Tokyo", "JPY", count=count)
            c.evidence.write_text(json.dumps(data), encoding="utf-8")
            market = load_evidence(c.evidence, c.days[252]).market(selector="full")
            h = forecast_capacity(market, windows=5)["horizons"]
            self.assertEqual(h["swing"]["with_terminal"], swing)
            self.assertEqual(h["positional"]["with_terminal"], positional)
            self.assertEqual(h["positional"]["with_followup"], max(0, positional - 1))
            self.assertEqual(h["swing"]["disjoint_with_terminal"], 2 if swing == 5 else swing)
            self.assertTrue(h["swing"]["proposed"])

    def test_actual_book_binds_all_candidates_bytes_and_receipts_without_changes(self):
        c = self.c
        c.reserve(253, None)
        original = {p: p.read_bytes() for p in c.book.iterdir()}
        saved = next(len(b) for p, b in original.items() if p.name.endswith(".reservation.json"))
        with patch.object(forecasts, "_now", return_value=c.view(253).evidence.cutoff + timedelta(seconds=7)):
            history = self.history(253)
            report = forecast_capacity(c.view(253), history=history)
        self.assertEqual(report["reservation_set_id"], c.review(253)["reservation_set_id"])
        self.assertEqual(report["inventory"]["used_rows"], 1)
        self.assertEqual(report["inventory"]["used_bytes"], saved)
        self.assertEqual(report["inventory"]["retained_bytes"], sum(map(len, original.values())))
        self.assertEqual(report["assumptions"]["reservation_bytes"], saved)
        self.assertEqual(report["schedule"]["additional"], 1)
        self.assertEqual(report["schedule"]["recorded"], 1)
        self.assertEqual(report["horizons"]["direction"]["with_terminal"], 2)
        self.assertIsNone(report["horizons"]["swing"])
        self.assertEqual(original, {p: p.read_bytes() for p in c.book.iterdir()})
        with self.assertRaises(ValueError):
            forecast_capacity(c.view(254), history=history)

    def test_no_backfilling_missed_dates_and_a_miss_keeps_its_disjoint_position(self):
        c = self.c
        c.prepare("XLON", "Europe/London", "GBP", cadence=1)
        c.reserve(254)
        report = forecast_capacity(c.view(263), history=self.history(263))
        self.assertEqual(report["schedule"]["missed"], 1)
        self.assertEqual(report["schedule"]["recorded"], 1)
        self.assertEqual(report["schedule"]["additional"], 0)
        self.assertEqual(report["horizons"]["direction"]["with_terminal"], 1)
        self.assertEqual(report["horizons"]["direction"]["disjoint_with_terminal"], 0)
        with self.assertRaises(ValueError):
            forecast_capacity(c.view(253), history=self.history(253))

    def test_actual_clock_at_deadline_does_not_count_a_stale_preopen_slot(self):
        c = self.c
        deadline = c.market.evidence._source.calendar[c.days[254]].opening - timedelta(seconds=30)
        for clock, additional in ((deadline - timedelta(microseconds=1), 2), (deadline, 1)):
            with patch.object(forecasts, "_now", return_value=clock):
                report = forecast_capacity(c.view(253), history=self.history(253))
            self.assertEqual(report["schedule"]["additional"], additional)
        # At an old cutoff the later scheduled day can already be expired in wall time.
        stale = forecast_capacity(c.view(252), history=self.history(252))
        self.assertEqual(stale["schedule"]["missed"], 2)

    def test_source_can_continue_after_book_limit_and_shared_storage_binds(self):
        market = self.c.view(252)
        entry = 4000 + 2048
        options = {"windows": 2, "cadence": 5, "reservation_bytes": 4000, "source_bytes": 1000}
        for budget, expected in ((entry + 6000, 1), (entry + 5999, 0)):
            report = forecast_capacity(market, **options, free_bytes=budget)
            self.assertEqual(report["schedule"]["additional"], 1)
            self.assertEqual(report["horizons"]["direction"]["with_terminal"], expected)
            self.assertEqual(report["projection"]["source_sessions"], 5 + expected)
            self.assertLessEqual(report["projection"]["book_growth_bytes"]
                                 + report["projection"]["source_growth_bytes"], budget)
        separate = forecast_capacity(market, **options, free_bytes=entry, source_free_bytes=11000)
        self.assertEqual(separate["schedule"]["additional"], 1)
        self.assertEqual(separate["projection"]["source_sessions"], 11)
        self.assertEqual(separate["horizons"]["direction"]["with_followup"], 1)
        self.assertIn("book_space", separate["projection"]["blocked_by"])
        self.assertEqual(separate["projection"]["book_growth_bytes"], entry)
        self.assertEqual(separate["projection"]["source_growth_bytes"], 11000)

    def test_appended_sessions_cannot_create_a_spurious_long_term_budget_failure(self):
        setup = test_horizon_scope.HorizonScopeTests()
        self.addCleanup(setup.doCleanups)
        case = setup.study(263)
        case.market = market_for(horizon_fixture(count=350))
        base = case.view(252)
        with patch.object(forecasts, "_now", return_value=base.evidence.cutoff):
            book = load_forecast_history(base, case.book, case.study_id)
        report = forecast_capacity(base, history=book, source_bytes=1000, source_free_bytes=16000)
        self.assertEqual(report["projection"]["blocked_by"], [])
        self.assertEqual(report["projection"]["source_sessions"], 16)
        self.assertEqual(report["horizons"]["direction"]["with_terminal"], 2)
        for name in ("swing", "positional"):
            self.assertEqual(report["horizons"][name]["outside_calendar"], 2)

    def test_shared_space_reuses_the_capture_workspace_before_writing_the_reservation(self):
        market = self.c.view(252)
        options = {"windows": 1, "reservation_bytes": 4000, "stored_bytes": 1000,
                   "source_bytes": 1000, "source_metadata_bytes": 64, "source_scratch_bytes": 3048}
        # The workspace happens to equal one stored reservation and its receipt.
        at_limit = forecast_capacity(market, **options, free_bytes=4112)
        self.assertEqual(at_limit["schedule"]["additional"], 1)
        p = at_limit["projection"]
        self.assertEqual((p["source_peak_bytes"], p["combined_peak_bytes"]), (4112, 4112))
        self.assertEqual((p["book_growth_bytes"], p["source_growth_bytes"]), (3048, 1064))
        self.assertEqual((p["source_metadata_growth_bytes"], p["remaining_free_bytes"]), (64, 0))
        self.assertEqual(p["first_limit_date"], str(self.c.days[254]))
        self.assertEqual(p["blocked_by"], ["source_space"])
        short = forecast_capacity(market, **options, free_bytes=4111)
        self.assertEqual(short["projection"]["blocked_by"], ["source_scratch_space"])
        self.assertEqual(short["projection"]["first_limit_date"], str(self.c.days[253]))
        self.assertEqual(short["projection"]["source_limit_date"], str(self.c.days[253]))
        self.assertEqual(short["projection"]["source_shortfall_bytes"], 1)
        self.assertEqual(short["schedule"]["additional"], 0)
        self.assertEqual(short["projection"]["source_sessions"], 0)
        self.assertEqual(short["projection"]["remaining_free_bytes"], 4111)
        self.assertEqual(short["projection"]["combined_peak_bytes"], 0)

    def test_running_out_of_source_space_after_the_book_fills_keeps_both_dates(self):
        options = {"windows": 2, "cadence": 1, "reservation_bytes": 4000, "source_bytes": 100,
                   "source_metadata_bytes": 10, "source_scratch_bytes": 50}
        report = forecast_capacity(self.c.view(252), **options, free_bytes=6048 + 5 * 110 + 50)
        p = report["projection"]
        self.assertEqual(report["schedule"]["additional"], 1)
        self.assertEqual(p["blocked_by"], ["book_space", "source_space"])
        self.assertEqual(p["first_limit_date"], str(self.c.days[254]))
        self.assertEqual(p["source_limit_date"], str(self.c.days[258]))
        self.assertEqual(p["source_shortfall_bytes"], 110)
        self.assertEqual(p["source_sessions"], 5)
        self.assertEqual(report["horizons"]["direction"]["missing_source"], 1)
        unlimited = forecast_capacity(self.c.view(252), **options)["projection"]
        self.assertIsNone(unlimited["source_limit_date"])
        self.assertIsNone(unlimited["source_shortfall_bytes"])

    def test_one_more_metadata_byte_per_session_can_exclude_a_positional_terminal(self):
        c = self.c
        data = fixture("XTKS", "Asia/Tokyo", "JPY", lot_size=100, count=350)
        c.evidence.write_text(json.dumps(data), encoding="utf8")
        market = load_evidence(c.evidence, c.days[252]).market(selector="full")
        options = {"windows": 1, "reservation_bytes": 4000, "free_bytes": 6048, "source_bytes": 1000,
                   "source_free_bytes": 91 * 1001 + 2000, "source_scratch_bytes": 2000}
        ids = set()
        for metadata, sessions, terminal in ((1, 91, 1), (2, 90, 0)):
            result = forecast_capacity(market, **options, source_metadata_bytes=metadata)
            ids.add(result["projection_id"])
            self.assertEqual(result["schedule"]["additional"], 1)
            self.assertEqual(result["horizons"]["positional"]["with_terminal"], terminal)
            self.assertEqual(result["horizons"]["positional"]["missing_source"], 1 - terminal)
            p = result["projection"]
            retained = sessions * (1000 + metadata)
            self.assertEqual(p["source_sessions"], sessions)
            self.assertEqual(p["source_growth_bytes"], retained)
            self.assertEqual(p["source_metadata_growth_bytes"], sessions * metadata)
            self.assertEqual(p["source_peak_bytes"], retained + 2000)
            self.assertEqual(p["combined_peak_bytes"], retained + 2000 + 6048)
            self.assertEqual(p["remaining_source_free_bytes"], options["source_free_bytes"] - retained)
            self.assertEqual(p["remaining_free_bytes"], 0)
        self.assertEqual(len(ids), 2)

    def test_only_new_source_updates_consume_space_and_retained_records_stay_frozen(self):
        c = self.c
        c.prepare("NSE", "Asia/Kolkata", "INR", cadence=1)
        c.reserve(253)
        original = {p: p.read_bytes() for p in c.book.iterdir()}
        market = c.view(254)
        with patch.object(forecasts, "_now", return_value=market.evidence.cutoff):
            history = self.history(254)
        baseline = forecast_capacity(market, history=history)
        report = forecast_capacity(market, history=history, source_bytes=100, source_metadata_bytes=20,
                                   source_scratch_bytes=80, source_free_bytes=199)
        self.assertEqual(report["reservation_set_id"], baseline["reservation_set_id"])
        self.assertEqual(report["inventory"], baseline["inventory"])
        self.assertEqual((report["schedule"]["recorded"], report["schedule"]["additional"]), (1, 1))
        self.assertEqual(report["projection"]["source_sessions"], 0)
        self.assertEqual(report["projection"]["first_limit_date"], str(c.days[255]))
        self.assertEqual(report["projection"]["combined_peak_bytes"], report["projection"]["book_growth_bytes"])
        self.assertEqual(original, {p: p.read_bytes() for p in c.book.iterdir()})

    def test_capture_options_require_a_source_size_and_exact_nonnegative_byte_totals(self):
        market = self.c.view(252)
        for name in ("source_metadata_bytes", "source_scratch_bytes"):
            for values in ({name: 0}, *({name: n, "source_bytes": 1} for n in (-1, True, 0.1, 2**53 - 1))):
                with self.subTest(values=values), self.assertRaises(ValueError):
                    forecast_capacity(market, windows=1, **values)
        with self.assertRaises(ValueError):
            forecast_capacity(market, windows=1, source_bytes=10, source_scratch_bytes=2**53 - 100)

    def test_open_registration_checks_signal_decision_and_the_next_five_openings(self):
        c = self.c
        sessions = c.data["sessions"]
        for index, fit in ((253, 2), (254, 1)):
            sessions[253].update(calendar_known_at=sessions[index]["close"],
                                 calendar_expires_at=sessions[260]["decision"])
            c.evidence.write_text(json.dumps(c.data), encoding="utf-8")
            c.market = load_evidence(c.evidence, c.days[-1]).market(selector="full")
            market = c.view(253)
            with patch.object(forecasts, "_now", return_value=market.evidence.cutoff):
                report = forecast_capacity(market, history=self.history(253))
            self.assertEqual(report["schedule"]["additional"], fit)

    def test_startup_rechecks_deadline_after_calendar_processing(self):
        c = self.c
        deadline = c.market.evidence._source.calendar[c.days[254]].opening - timedelta(seconds=30)
        t = deadline - timedelta(seconds=1)
        original = forecasts.forecast_calendar

        def late(*args, **kwargs):
            nonlocal t
            t = deadline
            return original(*args, **kwargs)

        with (patch.object(forecasts, "_now", side_effect=lambda: t),
              patch.object(forecasts, "forecast_calendar", side_effect=late)):
            loaded = self.history(253)
        self.assertEqual(loaded.current_signal["state"], "missed")
        self.assertEqual(forecast_capacity(c.view(253), history=loaded)["schedule"]["additional"], 1)

    def test_limits_are_independent_inclusive_and_do_not_drop_unselected_rows(self):
        market = self.c.view(252)
        with (patch.object(forecasts, "_ROW_LIMIT", 8), patch.object(forecasts, "_BYTE_LIMIT", 8000),
              patch.object(forecasts, "_LIMIT", 4000)):
            for rows, size, fit, reason in ((4, 4000, 2, None), (5, 4000, 1, "row_limit"),
                                            (4, 4001, 0, "file_limit")):
                report = forecast_capacity(market, windows=2, candidate_rows=rows, reservation_bytes=size)
                self.assertEqual(report["schedule"]["additional"], fit)
                if reason:
                    self.assertIn(reason, report["projection"]["blocked_by"])
            with patch.object(forecasts, "_BYTE_LIMIT", 7999):
                short = forecast_capacity(market, windows=2, candidate_rows=4, reservation_bytes=4000)
                self.assertEqual(short["schedule"]["additional"], 1)
                self.assertIn("byte_limit", short["projection"]["blocked_by"])

    def test_limits_are_strict_and_no_cross_study_estimates(self):
        market = self.c.view(252)
        for args in ({"candidate_rows": True}, {"reservation_bytes": 0}, {"free_bytes": -1},
                     {"source_bytes": 1.0}, {"source_free_bytes": 2}, {"source_bytes": -1},
                     {"windows": 2001}, {"windows": 0}, {"windows": None}, {"cadence": 2},
                     {"free_bytes": 2**63}, {"source_bytes": 2**53 - 1}, {"history": self.history(252)}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                forecast_capacity(market, **{"windows": 1, **args})

    def test_cli_verifies_older_record_bodies_and_cannot_use_a_corrupted_book(self):
        c = self.c
        c.reserve(253)
        args = ["forecast-capacity", "--evidence", str(c.evidence), "--as-of", str(c.days[263]),
                "--selector", "full", "--book", str(c.book), "--study-id", c.study_id]
        result = run(parser().parse_args(args))
        self.assertEqual(result["schedule"]["recorded"], 1)
        record, = c.book.glob("*.reservation.json")
        record.write_bytes(record.read_bytes().replace(b'"format":1', b'"format":9', 1))
        with self.assertRaises(ValueError):
            run(parser().parse_args(args))
