"""Aggregate omission diagnostics on a fictional order review."""

import unittest
from copy import deepcopy
from decimal import Inexact, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from stock_pick_lab.order_dashboard import write_order_dashboard
from tests.test_dashboard import _Page
from tests.test_evidence import fixture
from tests.test_horizon_funding import market
from tests.test_order_dashboard import _report
from tests.test_spacing_funding import vote


def _summary(cases, low, high, flips):
    return {"cases": cases, "min_net": low, "max_net": high, "positive_to_nonpositive": flips,
            "deeper_drawdown": cases // 2, "other_net_changed": cases // 3,
            "weakest": "HIDDEN_ISSUER", "details": [{"omitted": "HIDDEN_QUARTER", "order": "HIDDEN_ORDER"}]}


def _report_with_dependence():
    report = _report()
    normal = {"control_net": "425.37", "issuers": _summary(5, "-23.17", "534.11", 1),
              "quarters": _summary(3, "9.75", "634.09", 0)}
    doubled = {"control_net": "-18.76", "issuers": _summary(5, "-537.01", "-21.08", 0),
               "quarters": _summary(3, "-18.76", "-18.76", 0)}
    overlap = {"scenarios": 4, "complete": True, "completed": {"appearances": 31, "distinct_signal_issuer": 11},
               "accounts": [{"ticker": "HIDDEN_SYMBOL"}]}
    group = {"horizon": "swing", "cohort": "all", "overlap": overlap, "normal": normal, "doubled": doubled}
    report["funded"]["account_dependence"] = {
        "status": "complete", "controls_verified": 4, "omission_accounts": 16, "groups": [group],
    }
    return report


class DependenceDashboardTests(unittest.TestCase):
    def render(self, report):
        with TemporaryDirectory() as root:
            path = Path(root) / "review.html"
            original = deepcopy(report)
            write_order_dashboard(report, path)
            self.assertEqual(original, report)
            return path.read_text(encoding="utf-8")

    def test_summary_is_optional_and_keeps_the_original_account_switcher(self):
        report = _report_with_dependence()
        html = self.render(report)
        del report["funded"]["account_dependence"]
        base = self.render(report)
        self.assertNotIn("Account dependence", base)
        self.assertIn("Account dependence", html)
        self.assertEqual(base.split("<script>")[1], html.split("<script>")[1])
        base_page, page = _Page(base), _Page(html)
        for name in ("select", "article", "label", "option", "script"):
            self.assertEqual([tag for tag in page.tags if tag[0] == name],
                             [tag for tag in base_page.tags if tag[0] == name])
        for private in ("HIDDEN_", "XNAS:007.A", "CITY", "file://", "https://"):
            self.assertNotIn(private, html)
        text = " ".join(page.text)
        for piece in ("4 controls checked", "16 omission replays", "31 completed appearances",
                      "11 distinct", "20 repeats", "independent", "Normal costs", "Doubled costs",
                      "Control net", "+425.37", "-18.76", "One issuer", "One signal quarter",
                      "-23.17 to +534.11", "-537.01 to -21.08", "+9.75 to +634.09",
                      "Profit lost", "1 of 5", "Deeper drawdown", "2 of 5", "Other sales changed"):
            self.assertIn(piece, text)

    def test_simulated_ledger_detail_visibility_does_not_change_the_page(self):
        view = market(fixture(count=268))
        offers = {"swing": {252: [vote(view, 252, refit=True, spaced=True)]}}
        terms = {name: _terms(view, None, 100000, i) for i, name in enumerate(("normal", "doubled"), 1)}

        def review(limit):
            funded = compare_accounts(view, (252,), offers, {"swing": 15}, terms, 100000,
                                      FundingOptions(), limit, set(), order_review=True, account_dependence=True)
            return self.render({"context": view.context(), "funded": funded})

        html = review(5)
        self.assertEqual(html, review(0))
        self.assertIn("4 completed appearances", html)
        self.assertIn("1 distinct", html)
        self.assertIn("3 repeats", html)
        self.assertIn("4 omission replays", html)
        self.assertNotIn("CITY", html)
        self.assertNotIn("XNAS:007.A", html)

    def test_incomplete_group_withholds_all_omission_returns(self):
        report = _report_with_dependence()
        audit = report["funded"]["account_dependence"]
        group, = audit["groups"]
        group["cohort"] = "earlier"
        pending = deepcopy(group)
        pending.update(cohort="later", horizon="positional", normal=None, doubled=None)
        pending["overlap"]["complete"] = False
        audit.update(status="incomplete", groups=[group, pending], omission_accounts=0)
        text = " ".join(_Page(self.render(report)).text)
        for piece in ("Account dependence", "Earlier", "Later", "Positional", "Incomplete", "withheld"):
            self.assertIn(piece, text)
        for piece in ("425.37", "-18.76", "23.17", "534.11", "Profit lost"):
            self.assertNotIn(piece, text)

    def test_empty_and_zero_width_ranges_have_no_artificial_denominator(self):
        report = _report_with_dependence()
        audit = report["funded"]["account_dependence"]
        group, = audit["groups"]
        group["overlap"]["completed"].update(appearances=0, distinct_signal_issuer=0)
        audit.update(omission_accounts=2)
        for key in ("normal", "doubled"):
            group[key] = {"control_net": "0", "issuers": _summary(0, None, None, 0),
                          "quarters": _summary(1, "0", "0", 0)}
        text = " ".join(_Page(self.render(report)).text)
        self.assertIn("No completed appearances", text)
        self.assertIn("No omission cases", text)
        self.assertNotIn("0 of 0", text)
        self.assertIn("0 to 0", text)

    def test_exact_signed_amounts_and_multiple_groups_render_without_hidden_state(self):
        report = _report_with_dependence()
        audit = report["funded"]["account_dependence"]
        group, = audit["groups"]
        tiny = "0." + "0" * 39 + "1"
        group["normal"].update(control_net=tiny, issuers=_summary(5, "-" + tiny, tiny, 3))
        audit.update(controls_verified=8, omission_accounts=32, groups=[group, dict(group, horizon="positional")])
        with localcontext() as ctx:
            ctx.prec = 3
            ctx.traps[Inexact] = True
            html = self.render(report)
        self.assertIn(tiny, html)
        self.assertIn("-" + tiny, html)
        self.assertIn("Positional", html)
        self.assertIn("3 of 5", html)
        self.assertNotIn("nan%", html.lower())

    def test_malformed_aggregate_values_cannot_leak_into_labels_or_bars(self):
        for change in (
            lambda g: g.update(cohort="HIDDEN_LABEL"),
            lambda g: g["normal"].update(control_net='3"><script>bad()</script>'),
            lambda g: g["normal"]["issuers"].update(min_net="1000"),
            lambda g: g["normal"]["issuers"].update(other_net_changed=True),
            lambda g: g["doubled"]["quarters"].update(deeper_drawdown=7),
            lambda g: g["overlap"]["completed"].update(distinct_signal_issuer=32),
        ):
            report = _report_with_dependence()
            change(report["funded"]["account_dependence"]["groups"][0])
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.render(report)
