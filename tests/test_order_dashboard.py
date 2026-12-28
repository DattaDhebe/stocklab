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


def _lot_report(mode="closed"):
    report = _report(mode=mode, detail=0)
    case = report["funded"]["scenarios"][0]
    order = case["order_review"]["original"]
    effect = {"net_change": "0", "removed_only": "0", "subsequent_change": "0", "drawdown_change_pp": 0.0}
    case["lot_comparison"] = {"original": {
        "filtered": deepcopy(case["original"]), "filtered_review": deepcopy(order),
        "effect": effect if mode == "closed" else None, "digest": "b" * 64}}
    return report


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

    def test_lot_test_uses_only_aggregate_history_and_distinguishes_zero(self):
        report = _lot_report()
        comparison = report["funded"]["scenarios"][0]["lot_comparison"]["original"]
        comparison["filtered_review"]["details"].append({"ticker": "PRIVATE_ORDER"})
        comparison["filtered"]["last_events"].append({"issuer": "PRIVATE_EVENT"})
        html = self.render(report)
        for raw in ("PRIVATE_ORDER", "PRIVATE_EVENT", "XNAS:007.A", "CITY", comparison["digest"]):
            self.assertNotIn(raw, html)
        text = " ".join(_Page(html).text)
        for label in ("One lot less", "One lot only", "No positive gain", "Positive gain",
                      "Filtered account", "Net change", "No change", "No completed sales"):
            self.assertIn(label, text)

    def test_lot_comparison_withholds_effect_for_unsettled_accounts(self):
        for mode in ("pending", "halted"):
            self.path = self.path.with_name(mode + ".html")
            text = " ".join(_Page(self.render(_lot_report(mode))).text)
            self.assertIn("Comparison incomplete", text)
            self.assertNotIn("Net change", text)
            self.assertNotIn("No change", text)

    def test_filtered_replay_compares_settled_cash_without_exposing_trade_details(self):
        from tests.test_lot_comparison import compare

        report, data = _report(), history()
        bar(data, 0, volume=100)
        bar(data, 1, low=95)
        pages = []
        for limit in (0, 5):
            self.path = self.path.with_name(f"order-{limit}.html")
            report["funded"]["scenarios"] = [compare(data, [{"volume": 100}], detail=limit)]
            pages.append(self.render(report))
        self.assertEqual(*pages)
        page = _Page(pages[0])
        text = " ".join(page.text)
        self.assertEqual(text.count("One lot less"), 2)
        self.assertEqual(text.count("Filtered account"), 2)
        self.assertIn("Orders vetoed · 1", text)
        self.assertIn("Removing those sales alone", text)
        self.assertIn("Other account changes", text)
        self.assertIn("Maximum drawdown change", text)
        self.assertTrue(any(tag == "i" and a.get("class") == "single_lot" and "100." in a["style"]
                            for tag, a in page.tags))
        self.assertNotIn("XNAS:007.A", pages[0])

    def test_skipping_a_loss_can_leave_less_cash_after_other_purchases(self):
        from tests.test_lot_comparison import replacement

        report = _report()
        report["funded"]["scenarios"] = [replacement()]
        text = " ".join(_Page(self.render(report)).text)
        for item in ("+9.09", "-13.19", "-4.10", "+0.0041 pp", "No change"):
            self.assertIn(item, text)

    def test_lot_review_is_optional_for_legacy_reports(self):
        report = _lot_report()
        case = report["funded"]["scenarios"][0]
        del case["lot_comparison"]
        del case["order_review"]["original"]["lot_test"]
        html = self.render(report)
        self.assertIn("Cost test", html)
        self.assertNotIn("One lot less", html)

    def test_rejects_arithmetic_errors_and_unsettled_effects(self):
        for mode, key in (("closed", "removed_only"), ("closed", "net_change"),
                          ("closed", "subsequent_change"), ("pending", "net_change")):
            report = _lot_report(mode)
            replay = report["funded"]["scenarios"][0]["lot_comparison"]["original"]
            replay["effect"] = {**(replay["effect"] or {}), key: "0.0000000000001"}
            with self.subTest(mode=mode, key=key), self.assertRaises(ValueError):
                write_order_dashboard(report, self.path)
            self.assertFalse(self.path.exists())

    def test_lot_counts_must_reconcile_before_writing(self):
        report = _lot_report()
        for field, value in (("reserved", 2), ("completed", 2), ("wins", 2), ("wins", 1), ("rises", True),
                             ("open", 1), ("pending", 1), ("unfilled", -1), ("unresolved", 1), ("net_pnl", None)):
            broken = deepcopy(report)
            broken["funded"]["scenarios"][0]["order_review"]["original"]["lot_test"]["positive"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                write_order_dashboard(broken, self.path)
            self.assertFalse(self.path.exists())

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
