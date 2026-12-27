"""Original study limits and physical storage are independent for gzip books."""

import asyncio
import gzip
import unittest
from datetime import timedelta
from importlib.util import find_spec
from unittest.mock import patch

from stock_pick_lab import forecasts
from stock_pick_lab.forecast_capacity import forecast_capacity
from stock_pick_lab.forecast_codec import STORED_OVERHEAD
from stock_pick_lab.history import load_forecast_history
from tests import test_forecasts


class CompressedCapacityTests(unittest.TestCase):
    def setUp(self):
        self.case = test_forecasts.ForecastTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def compressed(self):
        c = self.case
        c.book = c.root / "compressed"
        study = forecasts.prepare_forecasts(c.base, c.book, 2, c.model_id, c.days[249], .46, compress=True)
        c.study_id = study["study_id"]

    def history(self, market):
        with patch.object(forecasts, "_now", return_value=market.evidence.cutoff + timedelta(seconds=3)):
            return load_forecast_history(market, self.case.book, self.case.study_id)

    def test_new_study_uses_stored_bytes_only_for_disk(self):
        budget = 2 * (1000 + 2048)
        options = {"windows": 2, "reservation_bytes": 4000, "free_bytes": budget}
        plain = forecast_capacity(self.case.base, **options)
        packed = forecast_capacity(self.case.base, **options, stored_bytes=1000)
        self.assertNotIn("storage", plain["inventory"])
        self.assertEqual(plain["schedule"]["additional"], 1)
        self.assertEqual(packed["schedule"]["additional"], 2)
        self.assertEqual(packed["assumptions"]["reservation_encoding"], "gzip-v1")
        self.assertEqual(packed["assumptions"]["stored_basis"], "supplied")
        self.assertEqual(packed["projection"]["new_reservation_bytes"], 8000)
        self.assertEqual(packed["projection"]["new_stored_bytes"], 2000)
        self.assertEqual(packed["projection"]["book_growth_bytes"], budget)
        self.assertEqual(packed["projection"]["remaining_free_bytes"], 0)
        self.assertNotEqual(packed["projection_id"], plain["projection_id"])
        shared = forecast_capacity(self.case.base, **options, stored_bytes=1000, source_bytes=1)
        self.assertEqual(shared["schedule"]["additional"], 1)
        self.assertIn("book_space", shared["projection"]["blocked_by"])

    def test_compression_cannot_bypass_logical_limits_and_can_expand(self):
        def project(raw, stored):
            return forecast_capacity(self.case.base, windows=2, reservation_bytes=raw, stored_bytes=stored)

        with (patch.object(forecasts, "_LIMIT", 4000), patch.object(forecasts, "_BYTE_LIMIT", 8000)):
            ceiling = 4000 + STORED_OVERHEAD
            allowed = project(4000, ceiling)
            self.assertEqual(allowed["schedule"]["additional"], 2)
            self.assertEqual(allowed["projection"]["new_stored_bytes"], 2 * ceiling)
            self.assertEqual(project(4000, ceiling + 1)["projection"]["blocked_by"], ["stored_file_limit"])
            self.assertEqual(project(3999, ceiling)["projection"]["blocked_by"], ["stored_file_limit"])
            self.assertEqual(project(4001, 1000)["projection"]["blocked_by"], ["file_limit"])
            with patch.object(forecasts, "_BYTE_LIMIT", 7999):
                short = project(4000, 1000)
                self.assertEqual(short["schedule"]["additional"], 1)
                self.assertEqual(short["projection"]["blocked_by"], ["byte_limit"])
            with patch.object(forecasts, "_ROW_LIMIT", 1):
                self.assertEqual(project(4000, 1000)["projection"]["blocked_by"], ["row_limit"])

    def test_only_positive_integer_scenarios_and_no_conversion_of_existing_plain_books(self):
        market = self.case.base
        for value in (True, False, -1, 0, 1000.0, "500", 2**53):
            with self.subTest(value=value), self.assertRaises(ValueError):
                forecast_capacity(market, windows=1, stored_bytes=value)
        with self.assertRaisesRegex(ValueError, "compressed"):
            forecast_capacity(market, history=self.history(market), stored_bytes=2000)

    def test_unmeasured_compressed_book_budgets_codec_overhead(self):
        self.compressed()
        market = self.case.base
        history = self.history(market)
        report = forecast_capacity(market, history=history)
        self.assertEqual(report["inventory"]["storage"]["stored_bytes"], 0)
        self.assertEqual(report["assumptions"]["stored_basis"], "original_plus_overhead")
        self.assertEqual(report["assumptions"]["stored_bytes"], forecasts._LIMIT + STORED_OVERHEAD)
        supplied = forecast_capacity(market, history=history, reservation_bytes=3000)
        self.assertEqual(supplied["assumptions"]["stored_bytes"], 3000 + STORED_OVERHEAD)
        self.assertEqual(supplied["projection"]["new_stored_bytes"], 2 * (3000 + STORED_OVERHEAD))

    def test_retained_gzip_inventory_preserves_both_sizes_and_reservation_identity(self):
        self.compressed()
        c = self.case
        c.reserve(253, None)
        market = c.view(253)
        history = self.history(market)
        contents = {p: p.read_bytes() for p in c.book.iterdir()}
        packed, = (value for value in contents.values() if value.startswith(b"\x1f\x8b"))
        stored, raw = len(packed), len(gzip.decompress(packed))
        self.assertLess(stored, raw)
        report = forecast_capacity(market, history=history, free_bytes=stored + 2048)
        inventory = report["inventory"]
        self.assertEqual(inventory["retained_bytes"], sum(map(len, contents.values())))
        self.assertEqual(inventory["used_bytes"], raw)
        self.assertEqual(inventory["largest_stored_bytes"], stored)
        self.assertEqual(inventory["storage"]["stored_bytes"], stored)
        self.assertEqual(inventory["storage"]["saved_bytes"], raw - stored)
        self.assertEqual(report["assumptions"]["stored_basis"], "observed_maximum")
        self.assertEqual(report["assumptions"]["stored_bytes"], stored)
        self.assertEqual(report["projection"]["new_reservation_bytes"], raw)
        self.assertEqual(report["projection"]["new_stored_bytes"], stored)
        self.assertEqual(report["schedule"]["additional"], 1)
        self.assertEqual(report["reservation_set_id"], c.review(253)["reservation_set_id"])
        changed = forecast_capacity(market, history=history, reservation_bytes=raw + 1)
        self.assertEqual(changed["assumptions"]["stored_bytes"], raw + 1 + STORED_OVERHEAD)
        estimate = forecast_capacity(market, history=history, stored_bytes=stored + 1, free_bytes=stored + 2048)
        self.assertEqual(estimate["schedule"]["additional"], 0)
        self.assertEqual(estimate["reservation_set_id"], report["reservation_set_id"])
        self.assertNotEqual(estimate["projection_id"], report["projection_id"])
        self.assertEqual(contents, {p: p.read_bytes() for p in c.book.iterdir()})

    @unittest.skipUnless(find_spec("mcp"), "Install the mcp extra to exercise the agent tool")
    def test_mcp_exposes_the_same_independent_size_assumptions(self):
        from mcp.server.fastmcp import FastMCP

        from stock_pick_lab.server import serve

        options = {"windows": 2, "reservation_bytes": 4000, "stored_bytes": 1500, "free_bytes": 8000}
        with patch.object(FastMCP, "run", autospec=True) as start:
            serve(self.case.base, capacity_enabled=True)
        server = start.call_args.args[0]
        _, report = asyncio.run(server.call_tool("forecast_capacity", options))
        self.assertEqual(report, forecast_capacity(self.case.base, **options))
