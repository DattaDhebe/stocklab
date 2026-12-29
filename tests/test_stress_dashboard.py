"""The scenario dashboard distinguishes funded refusals from earlier pool exclusions."""

import unittest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.order_dashboard import write_order_dashboard
from tests.test_dashboard import _Page
from tests.test_order_dashboard import _report

_TITLE = "Would these picks cover higher costs?"
_DUE = "2025-10-10"
_EARLY = "2025-10-02"


def _account(completed, refused, *, unresolved=0):
    reserved = completed + unresolved
    total = reserved + refused
    book = {"complete": not unresolved, "considered": total, "reserved": reserved, "unfilled": 0,
            "open_positions": 0, "pending_orders": 0, "unresolved": unresolved, "sales": {"completed": completed},
            "reasons": {"cost_hurdle": refused}, "last_valued": _EARLY if unresolved else _DUE,
            "halt": {"ticker": "HIDDEN_ACCOUNT"} if unresolved else None}
    order = {"considered": total, "reserved": reserved, "completed": completed, "reconciled": True,
             "cost_hurdle": refused, "proposed": total, "reasons": {"cost_hurdle": refused},
             "details": [{"ticker": "HIDDEN_ORDER"}]}
    return book, order


def _mark(before, after, *, early=False):
    return {"date": _EARLY if early else _DUE, "sessions": 10 if early else 16,
            "excluded_sessions": 6 if early else 0, "settled": not early,
            "before": {"equity": before}, "after": {"equity": after},
            "equity_change": str(Decimal(after) - Decimal(before))}


def _study():
    report = _report()
    case, = report["funded"]["scenarios"]
    case.update(first_signal="2025-09-19", last_signal="2025-09-19", due=_DUE)
    case["affordable"] = _account(1, 0)[0]
    books = {"guarded": _account(2, 3), "rescreened": _account(1, 1, unresolved=1), "ranked": _account(0, 2)}
    case["slot_stress"] = {
        "policy": "shortlist-stress-v1", "training_allowed": False, "digest": "HIDDEN_DIGEST",
        "charged_costs": "normal", "hurdle_costs": "doubled",
        "control_hurdle": {"purchased": {"count": 1, "negative": 0, "break_even": 1, "positive": 0}},
        "accounts": {k: row[0] for k, row in books.items()}, "orders": {k: row[1] for k, row in books.items()},
        "marks": {
            "guarded_vs_affordable": _mark("100012.50", "100017"),
            "rescreened_vs_affordable": _mark("100003", "99992", early=True),
            "ranked_vs_affordable": _mark("100012.50", "100000"),
            "rescreened_vs_guarded": _mark("100002", "99992", early=True),
            "ranked_vs_rescreened": _mark("99992", "100000", early=True),
        },
    }
    return report


class StressDashboardTests(unittest.TestCase):
    def render(self, report):
        original = deepcopy(report)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "orders.html"
            write_order_dashboard(report, path)
            html = path.read_text(encoding="utf-8")
        self.assertEqual(original, report)
        self.assertNotIn("HIDDEN_", html)
        return html

    def block(self, html):
        self.assertIn(_TITLE, html)
        body = html.split(_TITLE, 1)[1].split("</section>", 1)[0]
        return " ".join(" ".join(_Page(body).text).split())

    def test_actual_cost_refusals_are_separate_from_pairwise_close_values(self):
        html = self.render(_study())
        text = self.block(html)
        self.assertIn("Affordable purchases with a projected gain at doubled costs · 0 of 1", text)
        self.assertIn("1 broke even", text)
        for phrase in ("Guarded", "Rescreened", "Ranked", "doubled costs", "charges normal costs",
                       "screen rank", "issuer review",
                       "Cost refusals 3 of 5", "Completed sales 2", "Unresolved 1", "Idle", "vs Affordable",
                       "2025-10-10", "+4.50 USD", "-12.50 USD", "2025-10-02", "-11.00 USD", "Partial"):
            self.assertIn(phrase, text)
        self.assertLess(text.index("Rescreened"), text.index("-11.00 USD"))
        self.assertLess(text.index("-11.00 USD"), text.index("Ranked"))
        self.assertNotIn("win rate", text.lower())
        self.assertIn("width:60.00000%", html)

    def test_charged_costs_follow_the_selected_scenario(self):
        report = _study()
        case, = report["funded"]["scenarios"]
        case["costs"] = case["slot_stress"]["charged_costs"] = "doubled"
        self.assertIn("charges doubled costs", self.block(self.render(report)))

    def test_control_purchase_totals_must_add_up(self):
        report = _study()
        case, = report["funded"]["scenarios"]
        case["slot_stress"]["control_hurdle"]["purchased"]["positive"] = 1
        with self.assertRaises(ValueError):
            self.render(report)

    def test_no_shared_date_is_unavailable_and_pending_orders_are_not_idle(self):
        report = _study()
        stress = report["funded"]["scenarios"][0]["slot_stress"]
        stress["accounts"]["rescreened"]["last_valued"] = None
        stress["marks"]["rescreened_vs_affordable"] = None
        stress["accounts"]["ranked"].update(complete=False, pending_orders=1, reserved=1, considered=3)
        stress["orders"]["ranked"].update(reserved=1, proposed=3, considered=3)
        stress["marks"]["ranked_vs_affordable"] = _mark("100012.50", "100000")
        stress["marks"]["ranked_vs_affordable"]["settled"] = False
        text = self.block(self.render(report))
        self.assertIn("No shared close", text)
        self.assertIn("Pending 1", text)
        self.assertNotIn("Idle", text)

    def test_no_proposals_is_distinct_from_no_cost_refusals(self):
        report = _study()
        stress = report["funded"]["scenarios"][0]["slot_stress"]
        stress["accounts"]["ranked"], stress["orders"]["ranked"] = _account(0, 0)
        text = self.block(self.render(report))
        self.assertIn("No positive sizes", text)
        self.assertNotIn("0 of 0", text)

    def test_reject_conflicting_order_counts_and_cross_date_comparisons(self):
        for field, value in (("cost_hurdle", True), ("cost_hurdle", 6), ("reserved", 3), ("completed", 1),
                             ("reconciled", False), ("proposed", 1), ("reasons", {"cost_hurdle": 1}),
                             ("date", _DUE), ("equity_change", "-9"),
                             ("equity_change", "NaN"), ("settled", True), ("policy", "other"),
                             ("training_allowed", True), ("charged_costs", "doubled"), ("hurdle_costs", "normal"),
                             ("sessions", 0), ("excluded_sessions", -1)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                report = _study()
                stress = report["funded"]["scenarios"][0]["slot_stress"]
                order = stress["orders"]["guarded"]
                mark = stress["marks"]["rescreened_vs_affordable"]
                target = order if field in order else mark if field in mark else stress
                target[field] = value
                self.render(report)

    def test_no_stress_data_means_no_extra_panel_or_changes_to_existing_scenarios(self):
        legacy = _report()
        self.assertNotIn(_TITLE, self.render(legacy))
        report = _study()
        report["funded"]["scenarios"].extend(legacy["funded"]["scenarios"])
        current, past = self.render(report).split("<article")[1:]
        self.assertIn(_TITLE, current)
        self.assertNotIn(_TITLE, past)
