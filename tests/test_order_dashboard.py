"""Offline order summaries from a fictional account, with no embedded evidence."""

import unittest
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.order_dashboard import write_order_dashboard
from tests.test_dashboard import _Page
from tests.test_order_review import account, bar, history


def _report(*, mode="closed", **params):
    data = history()
    if mode == "closed":
        bar(data, 1, low=95)
    elif mode == "halted":
        del data["bars"][400]
    book, day = account(data, **params)
    if mode != "pending":
        book.close(day)
    benchmark = 1.1 if mode == "closed" else None
    account_data = book.report(day.as_of, benchmark)
    case = {"cohort": "all", "horizon": "swing", "costs": "normal", "allocation": "rank", "stop": "standard",
            "review": "none", "first_signal": "2025-10-09", "last_signal": "2025-10-09", "planned_dates": 1,
            "original": account_data, "benchmark_return_pct": benchmark,
            "order_review": {"original": book.order_report()}}
    return {"context": day.context(), "funded": {"currency": "USD", "initial_cash": 100000,
                                                "order_review": True, "scenarios": [case]}}


class OrderDashboardTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "orders.html"

    def render(self, report):
        original = deepcopy(report)
        self.assertIsNone(write_order_dashboard(report, self.path))
        self.assertEqual(report, original)
        return self.path.read_text(encoding="utf-8")

    def test_scenario_account_choices_and_signed_snapshot(self):
        report = _report()
        case = report["funded"]["scenarios"][0]
        case["confirmed"] = deepcopy(case["original"])
        case["order_review"]["confirmed"] = deepcopy(case["order_review"]["original"])
        report["funded"]["scenarios"].append(dict(case, costs="doubled"))
        page = _Page(self.render(report))
        selectors = {a["id"] for tag, a in page.tags if tag == "select"}
        self.assertEqual(selectors, {"account", "scenario"})
        self.assertEqual(selectors, {a["for"] for tag, a in page.tags if tag == "label"})
        self.assertEqual(sum(tag == "article" for tag, _ in page.tags), 4)
        text = " ".join(page.text)
        for item in ("Synthetic", "Original", "Confirmed", "Normal", "Doubled", "USD", "XNAS",
                     "INDEX:LOCAL", "-0.43%", "+1.10%", "-1.53 pp", "-425.11", "19.40"):
            self.assertIn(item, text)

    def test_pending_and_halted_do_not_display_unknown_returns_as_zero(self):
        for mode, expected in (("pending", "Pending"), ("halted", "Halted")):
            self.path = self.path.with_name(mode + ".html")
            text = " ".join(_Page(self.render(_report(mode=mode))).text)
            self.assertIn(expected, text)
            self.assertIn("Unavailable", text)
            self.assertNotIn("+0.00%", text)
            self.assertIn("No completed sales", text)
            self.assertIn("Unresolved", text)

    def test_user_panel_without_an_index_withholds_only_the_comparison(self):
        report = _report()
        report["context"].update(data_kind="local", benchmark=None)
        case = report["funded"]["scenarios"][0]
        case["benchmark_return_pct"] = None
        case["original"]["excess_vs_benchmark_pp"] = None
        text = " ".join(_Page(self.render(report)).text)
        self.assertIn("Unverified local inputs", text)
        self.assertNotIn("Synthetic", text)
        self.assertIn("Not supplied", text)
        self.assertIn("Unavailable vs benchmark", text)
        self.assertIn("-0.43%", text)

    def test_zero_and_unsized_remain_separate_with_no_details(self):
        report = _report(detail=0, volume=1)
        other = _report(detail=0, original="rejected")["funded"]["scenarios"][0]
        case = report["funded"]["scenarios"][0]
        case["confirmed"] = other["original"]
        case["order_review"]["confirmed"] = other["order_review"]["original"]
        text = " ".join(_Page(self.render(report)).text)
        self.assertIn("Zero quantity", text)
        self.assertIn("Not sized", text)
        self.assertIn("Size below lot", text)
        self.assertIn("No completed sales", text)
        self.assertIn("Fixed charges decisive", text)
        self.assertIn("Charges inseparable", text)

    def test_escaped_aggregate_only_and_pinned_offline_script(self):
        report = _report()
        injection = '</script><img src="file:///bad" onerror="alert(1)">'
        report["context"]["benchmark"] = injection
        case = report["funded"]["scenarios"][0]
        case["order_review"]["original"]["details"].append({"secret": "PRIVATE_RECORD"})
        case["original"]["last_events"].append({"secret": "PRIVATE_EVENT"})
        text = self.render(report)
        for item in ("PRIVATE_RECORD", "PRIVATE_EVENT", "XNAS:007.A", "CITY", injection):
            self.assertNotIn(item, text)
        page = _Page(text)
        self.assertIn(injection, " ".join(page.text))
        for tag, attrs in page.tags:
            self.assertNotIn(tag, ("img", "iframe", "object", "form", "link", "a"))
            self.assertFalse(any(name.startswith("on") or name in ("src", "href") for name in attrs))
        script = text.split("<script>")[1].split("</script>")[0]
        token = b64encode(sha256(script.encode()).digest()).decode()
        self.assertIn("script-src 'sha256-" + token + "'", text)
        self.assertIn("default-src 'none'", text)
        self.assertNotIn("innerHTML", script)

    def test_exclusive_creation_and_missing_or_unreconciled_review(self):
        report = _report()
        case = report["funded"]["scenarios"][0]
        with self.assertRaises(ValueError):
            write_order_dashboard(report, self.path.with_suffix(".svg"))
        for invalid in ({}, {"funded": {"scenarios": []}}):
            with self.assertRaises(ValueError):
                write_order_dashboard(invalid, self.path)
        case["order_review"]["original"]["reconciled"] = False
        with self.assertRaises(ValueError):
            write_order_dashboard(report, self.path)
        self.assertFalse(self.path.exists())
        case["order_review"]["original"]["reconciled"] = True
        self.path.write_text("existing")
        with self.assertRaises(FileExistsError):
            write_order_dashboard(report, self.path)
        self.assertEqual(self.path.read_text(), "existing")
