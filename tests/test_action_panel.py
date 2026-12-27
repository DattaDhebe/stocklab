"""Optional, aggregate-only bonus comparisons on the offline order dashboard."""

import re
import unittest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.order_dashboard import write_order_dashboard
from tests.test_action_scenario import scenario
from tests.test_dashboard import _Page
from tests.test_order_dashboard import _report


def example(*, close=1100, control="4300"):
    result = scenario(close=close, control_cash=Decimal(control) if control is not None else None)
    return dict(result, previous_close=1500., close=float(close), high=1200., quantity=200,
                numerator=1, denominator=2, rank=1, screen_rank=6, control_cash=control)


def panel(audit):
    from stock_pick_lab.order_dashboard import _action_panel
    return _action_panel({"action_audit": audit}, "GBP")


class BonusPanelTests(unittest.TestCase):
    def test_optional_section_and_aggregate_labels_keep_evidence_private(self):
        report = _report(mode="halted")
        case = report["funded"]["scenarios"][0]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "plain.html"
            write_order_dashboard(report, path)
            self.assertNotIn("Bonus issue", path.read_text(encoding="utf-8"))
            case["action_audit"] = {"original": dict(example(control=None), ticker="PRIVATE_COMPANY",
                                                    issuer="SECRET", proposal_id="PRIVATE_OFFER")}
            saved = deepcopy(report)
            asset = Path(folder) / "audit.html"
            write_order_dashboard(report, asset)
            self.assertEqual(report, saved)
            html = asset.read_text(encoding="utf-8")
            text = " ".join(_Page(html).text)
            for label in ("Bonus issue", "Hypothetical sale at the high", "Delivery unverified",
                          "No equity credit", "Raw price", "Share-adjusted", "Control unavailable",
                          "4,206.30", "-26.67%", "+10.00%"):
                self.assertIn(label, text)
            for private in ("PRIVATE_COMPANY", "PRIVATE_OFFER", "SECRET", "conditional_quantity", "screen_rank"):
                self.assertNotIn(private, html)

    def test_two_accounts_use_one_zero_axis_and_one_scale(self):
        html = panel({"qualified": example(), "affordable": example(close=900)})
        text = " ".join(_Page(html).text)
        for label in ("Qualified", "Affordable", "Shortfall", "GBP", "93.70", "-40.00%", "-10.00%", "0%"):
            self.assertIn(label, text)
        bars = [(float(x), float(w)) for x, w in re.findall(r'left:([0-9.]+)%;width:([0-9.]+)%', html)]
        self.assertEqual(len(bars), 4)
        self.assertAlmostEqual(bars[0][0] + bars[0][1], 50)
        self.assertEqual(bars[1:], [(50, 12.5), (0, 50), (37.5, 12.5)])

    def test_above_control_equal_and_unavailable_are_distinct(self):
        self.assertEqual(panel({}), "")
        above = panel({"affordable": example(control="4200")})
        self.assertIn("Above control", above)
        self.assertIn("6.30", above)
        equal = panel({"qualified": example(close=1000, control="4206.3027")})
        self.assertIn("Matches control", equal)
        self.assertIn("0.00%", equal)
        tiny = panel({"qualified": example(control="4206.30270000000000000000000001")})
        self.assertIn("Shortfall", tiny)
        self.assertNotIn("Matches control", tiny)
        unavailable = {"status": "unavailable", "credited": False, "execution_verified": False,
                       "reason": "fractional_shares"}
        html = panel({"qualified": unavailable})
        self.assertIn("Unavailable", html)
        self.assertIn("fractional", html.lower())
        self.assertNotIn("0.00%", html)
        self.assertNotIn("PRIVATE", panel({"original": dict(unavailable, reason="PRIVATE<script>")}))

    def test_invalid_receipts_fail_before_creating_the_file(self):
        report = _report(mode="halted")
        case = report["funded"]["scenarios"][0]
        row = example(control=None)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "invalid.html"
            for bad in (None, [], {"other": row}, {"original": None}, {"original": {}},
                        {"original": dict(row, credited=True)}, {"original": dict(row, execution_verified=True)},
                        {"original": dict(row, status="unsupported")}, {"original": dict(row, reason="delivered")},
                        {"original": dict(row, shortfall="0")}, {"original": dict(row, at_least_control=False)}):
                with self.subTest(value=type(bad)), self.assertRaises(ValueError):
                    case["action_audit"] = bad
                    write_order_dashboard(report, path)
                self.assertFalse(path.exists())

    def test_amounts_percentages_and_share_math_must_reconcile(self):
        row = example()
        for key, value in (("rank", 0), ("quantity", True), ("conditional_quantity", 301),
                           ("screen_rank", 0), ("numerator", -1), ("denominator", 0),
                           ("previous_close", 0), ("close", float("nan")), ("high", 1000),
                           ("adjusted_change_pct", .01), ("raw_change_pct_exact", "0/0"),
                           ("gross_proceeds", "-1"), ("charges", "4"), ("slippage", "0"),
                           ("net_proceeds", "0"), ("required_proceeds", "4"), ("conditional_cash", "12"),
                           ("control_cash", "0"), ("at_least_control", True), ("shortfall", "0"),
                           ("shortfall", "nan"), ("shortfall", "0<script>")):
            with self.subTest(field=key), self.assertRaises(ValueError):
                panel({"qualified": dict(row, **{key: value})})
        for key in row:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                panel({"qualified": {k: v for k, v in row.items() if k != key}})
