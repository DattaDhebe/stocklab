"""Synthetic paired Brier scores on the offline order dashboard."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.order_dashboard import write_order_dashboard
from tests.test_dashboard import _Page
from tests.test_order_dashboard import _report
from tests.test_stop_dashboard import _study


def _data():
    report = _report()
    case, = report["funded"]["scenarios"]
    case["recent"] = deepcopy(case["original"])
    case["order_review"]["recent"] = deepcopy(case["order_review"]["original"])
    flags = [True] * 7 + [False] + [None] * 4
    report["recency_review"] = {"horizon": "swing", "status": "failed", "checks": dict(enumerate(flags)),
                                "passed": 7, "failed": 1, "unknown": 4, "accounts": ["HIDDEN_ACCOUNT"]}
    for name, n in (("swing", 90), ("positional", 0)):
        training = {"released_dates": 160 if n else 0, "released_sales": 381 if n else 0,
                    "effective_dates": 132.75 if n else None, "first_adjusted": "2024-03-15" if n else None}
        sample = {"completed": n, "adjusted": n // 2, "models": {
            "spaced": {"profit": {"brier": .2156 if n else None}, "sale_rise": {"brier": .1999 if n else None}},
            "recent": {"profit": {"brier": .2155 if n else None}, "sale_rise": {"brier": .2012 if n else None}},
        }}
        report[name] = {"recency": {"training": training, "details": [{"ticker": "HIDDEN_TICKER"}],
                                    "comparison": {"overall": {"normal": {"all": sample}}}}}
    return report


class RecencyDashboardTests(unittest.TestCase):
    def render(self, report):
        original = deepcopy(report)
        with TemporaryDirectory() as root:
            output = Path(root) / "orders.html"
            write_order_dashboard(report, output)
            self.assertEqual(original, report)
            return output.read_text(encoding="utf-8")

    def test_optional_paired_summary_and_all_switches_unchanged(self):
        report = _data()
        html = self.render(report)
        del report["recency_review"]
        base = self.render(report)
        self.assertNotIn("Recency weighting", base)
        self.assertEqual(html.split("<script>")[1], base.split("<script>")[1])
        self.assertEqual(html.count("<article"), base.count("<article"))
        self.assertIn("<option>Recent</option>", html)
        self.assertNotIn("HIDDEN_", html)
        text = " ".join(" ".join(_Page(html).text).split())
        for fragment in ("Recency weighting", "12 historical swing checks", "7 passed", "1 failed", "4 unknown",
                         "Normal costs", "90 paired sales", "45 adjusted", "Spaced", "Recent", "Net profit",
                         "Sale rise", "Brier", "381 sales", "160 dates", "132.75 effective dates", "2024-03-15",
                         "concentration", "365 days", "No paired sales"):
            self.assertIn(fragment, text)
        self.assertIn("<td>0.2156</td><td>0.2155</td>", html)
        self.assertIn("<td>0.1999</td><td>0.2012</td>", html)
        self.assertIn("<td>—</td><td>—</td>", html)

    def test_unadjusted_pairs_do_not_establish_an_effect(self):
        data = _data()
        data["recency_review"].update(status="insufficient_evidence", passed=0, failed=0, unknown=12,
                                      checks=dict.fromkeys(range(12)))
        section = data["swing"]["recency"]
        section["training"]["first_adjusted"] = None
        sample = section["comparison"]["overall"]["normal"]["all"]
        sample["adjusted"] = 0
        sample["models"]["recent"] = deepcopy(sample["models"]["spaced"])
        text = " ".join(" ".join(_Page(self.render(data)).text).split())
        for fragment in ("Insufficient evidence", "12 unknown", "0 adjusted", "No adjusted sales",
                         "unchanged", "0.2156"):
            self.assertIn(fragment, text)
        self.assertNotIn("0 of 0", text)

    def test_coexists_with_stop_summary_and_preserves_tiny_errors(self):
        data, other = _data(), _study()
        data["stop_review"] = other["stop_review"]
        for name in ("swing", "positional"):
            data[name].update(other[name])
        sample = data["swing"]["recency"]["comparison"]["overall"]["normal"]["all"]
        sample["models"]["recent"]["profit"]["brier"] = 1e-9
        html = self.render(data)
        self.assertIn("1e-09", html)
        self.assertIn("Recency weighting", html)
        self.assertIn("Stop distance correction", html)
        self.assertEqual(html.count(".stop-grid{display:grid"), 1)

    def test_reject_inconsistent_counts_training_and_errors(self):
        for alter in (
            lambda r, t, s: r.update(passed=8),
            lambda r, t, s: t.update(effective_dates=161.),
            lambda r, t, s: t.update(released_dates=True),
            lambda r, t, s: t.update(first_adjusted="HIDDEN_INPUT"),
            lambda r, t, s: s.update(adjusted=91),
            lambda r, t, s: s["models"]["recent"]["profit"].update(brier=1.01),
            lambda r, t, s: s["models"]["spaced"]["sale_rise"].update(brier=float("nan")),
        ):
            data = _data()
            section = data["swing"]["recency"]
            alter(data["recency_review"], section["training"], section["comparison"]["overall"]["normal"]["all"])
            with self.subTest(alter=alter), self.assertRaises(ValueError):
                self.render(data)
