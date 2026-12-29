"""Attribute the last equity that each pair of fictional shortlists could both value."""

import unittest
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.demo import DEMO_MARKETS
from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import _Pair
from stock_pick_lab.slot_screen import SlotScreen
from tests.test_bonus_demo import cli, example
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer
from tests.test_slot_metrics import projection
from tests.test_slot_replay import arguments

PAIRS = ("affordable_vs_original", "qualified_vs_original", "affordable_vs_qualified")


def replay(*, halt=258, target=False, detail=0):
    """All three arms buy the same stock. Only one stops receiving prices."""
    data = fixture(count=275)
    sessions = data["sessions"]
    data["actions"].append({"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "dividend", "amount": .1,
                            "known_at": sessions[255]["decision"], "ex_date": sessions[257]["date"],
                            "pay_date": sessions[257]["date"], "settled_at": sessions[257]["close"]})
    if target:
        data["bars"][2 * 260]["high"] = 140
    view = market(data)
    days, capital, terms = view.sessions, Decimal(100000), _terms(view, None, 100000)
    row = offer(view, 254)
    estimate = projection(row["ticker"], row["issuer"])
    row.update(original=estimate["judgment"], expected_gross=estimate["expected_gross"])
    candidate = dict(row, screen_rank=1, direction_probability=.7, horizons={"swing": estimate})
    pair = _Pair(days, "all", (254,), "swing", 15, "normal", terms, capital, ("rank", "standard", "none"),
                 {}, detail, ("original", "confirmed", "qualified", "affordable"), None, days[254].year)
    for i in range(254, 270):
        close = view.at(i).market(selector="full")
        if i == halt:
            pair.books["original"].stop(days[i], "missing_price", row["ticker"])
        choices = None
        if i == 254:
            choices = SlotScreen(detail).freeze(close, [candidate], "swing", [row], terms, capital)
        pair.step(i, close, {254: [row]}, days[i + 1:i + 16], set(), {}, selections=choices)
    return pair.report()


class SlotMarksTests(unittest.TestCase):
    def amount(self, text):
        self.assertIsInstance(text, str)
        return Fraction(Decimal(text))

    def reconcile(self, case):
        self.assertCountEqual(case["slot_marks"], PAIRS)
        for name, mark in case["slot_marks"].items():
            common = case[name + "_last_common_close"]
            if common is None:
                self.assertIsNone(mark)
                continue
            after, before = name.split("_vs_")
            self.assertEqual(mark["date"], common["date"])
            self.assertIs(mark["settled"], case[before]["complete"] and case[after]["complete"])
            old, new = mark["before"], mark["after"]
            for arm, key, extra in ((old, before, "omitted"), (new, after, "added")):
                self.assertEqual(arm["completed"], common[key]["completed"])
                self.assertEqual(arm["completed"] + arm["open"], mark["shared"]["purchases"] + mark[extra]["purchases"])
                cash, equity, closed, held, price, income, fees = (
                    self.amount(arm[k]) for k in ("cash", "equity", "closed_net", "open_change",
                                                  "price_change", "income", "open_fees"))
                self.assertEqual(float(equity), common[key]["equity"])
                self.assertEqual(equity, 100000 + closed + held)
                self.assertEqual(held, price + income - fees)
                if not arm["open"]:
                    self.assertEqual(cash, equity)
                    self.assertEqual((held, price, income, fees), (0, 0, 0, 0))
            change = self.amount(mark["equity_change"])
            self.assertEqual(change, self.amount(new["equity"]) - self.amount(old["equity"]))
            self.assertEqual(change, sum(self.amount(mark[k]["change"]) for k in ("added", "shared", "omitted")))
            for k in ("added", "shared", "omitted"):
                group = mark[k]
                self.assertEqual(self.amount(group["change"]),
                                 self.amount(group["closed_change"]) + self.amount(group["open_change"]))
            for k in ("closed_net", "open_change"):
                field = "closed_change" if k == "closed_net" else k
                self.assertEqual(self.amount(new[k]) - self.amount(old[k]),
                                 sum(self.amount(mark[g][field]) for g in ("added", "shared", "omitted")))
            if mark["settled"]:
                self.assertEqual(mark["excluded_sessions"], 0)
                self.assertEqual(mark["date"], case["due"])
                for group, label in (("shared", "shared"), ("added", "added"), ("omitted", "removed")):
                    self.assertEqual(mark[group]["purchases"], case["slot_purchases"][name][group])
                    self.assertEqual(float(mark[group]["change"]), case[name]["bridge"][label]["net_change"])

    def test_bonus_halt_preserves_the_last_ordinary_close_across_markets(self):
        for venue in DEMO_MARKETS:
            with self.subTest(market=venue), TemporaryDirectory() as folder:
                demo = example(Path(folder) / "demo", venue)
                report = cli("replay-horizons", "--evidence", demo["evidence"], "--book", demo["book"],
                             "--study-id", demo["study_id"], "--as-of", demo["as_of"], "--selector", "full",
                             "--slot-study", "--funded-horizons", "--detail-limit", "0")
                for case in report["funded"]["scenarios"]:
                    self.reconcile(case)
                    if case["horizon"] != "swing":
                        continue
                    mark = case["slot_marks"]["affordable_vs_original"]
                    self.assertEqual(mark["date"], demo["entry_date"])
                    self.assertEqual(mark["sessions"], 2)
                    self.assertGreater(mark["excluded_sessions"], 0)
                    self.assertFalse(mark["settled"])
                    self.assertIsNone(mark["matched_cash_change"])
                    self.assertEqual(mark["after"]["open"], 1)
                    self.assertEqual(mark["after"]["completed"], 0)
                    self.assertEqual(mark["added"]["purchases"], 1)
                    self.assertEqual(mark["added"]["change"], mark["equity_change"])
                    self.assertIsNone(case["affordable_vs_original"])

    def test_settled_demo_matches_the_existing_sales_comparison(self):
        with TemporaryDirectory() as folder:
            report = cli("replay-horizons", *arguments(Path(folder)), "--slot-study", "--funded-horizons")
        for case in report["funded"]["scenarios"]:
            self.reconcile(case)
            self.assertTrue(case["slot_marks"]["affordable_vs_qualified"]["settled"])

    def test_later_sale_cannot_change_a_shared_open_mark_or_its_settled_dividend(self):
        baseline, changed = replay(), replay(target=True)
        self.assertEqual(baseline["slot_marks"], replay(detail=5)["slot_marks"])
        for case in (baseline, changed):
            self.reconcile(case)
            self.assertIsNone(case["affordable_vs_original"])
            mark = case["slot_marks"]["affordable_vs_original"]
            self.assertEqual((mark["sessions"], mark["excluded_sessions"]), (4, 12))
            self.assertIsNone(mark["matched_cash_change"])
            self.assertEqual(mark["shared"], {"purchases": 1, "change": "0", "closed_change": "0",
                                              "open_change": "0", "open_before": 1, "open_after": 1})
            self.assertEqual(mark["before"], mark["after"])
            side = mark["after"]
            self.assertEqual((side["completed"], side["open"]), (0, 1))
            self.assertEqual(side["income"], "7.9")
            self.assertEqual(side["open_fees"], "8.43355416975")
            self.assertEqual(side["price_change"], "10.841565")
            self.assertEqual(side["equity"], "100010.30801083025")
        for pair in ("qualified_vs_original", "affordable_vs_original"):
            self.assertEqual(baseline["slot_marks"][pair], changed["slot_marks"][pair])
        remaining = "affordable_vs_qualified"
        self.assertNotEqual(baseline["slot_marks"][remaining], changed["slot_marks"][remaining])
        self.assertEqual(baseline["affordable"]["sales"]["exit_counts"], {"time": 1})
        self.assertEqual(changed["affordable"]["sales"]["exit_counts"], {"target": 1})

    def test_no_shared_valuation_is_distinct_from_equal_equity(self):
        case = replay(halt=254)
        self.reconcile(case)
        self.assertIsNone(case["slot_marks"]["affordable_vs_original"])
        self.assertIsNone(case["slot_marks"]["qualified_vs_original"])
        self.assertEqual(case["slot_marks"]["affordable_vs_qualified"]["equity_change"], "0")
