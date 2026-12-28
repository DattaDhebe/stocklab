"""Match six paper accounts at one closing instant and attribute exact cash changes."""

import unittest
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import _Pair
from stock_pick_lab.slot_costs import CostHistory
from stock_pick_lab.slot_screen import LISTS, SlotScreen
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer
from tests.test_slot_metrics import projection

_CHANGES = ("normal_change", "fee_effect", "slippage_effect", "fixed_change", "decision_effect", "doubled_change")
_GROUPS = ("shared", "added", "omitted")
_COSTS = ("normal", "doubled")
_FIRST = 254


def _pairs(view, capital=100000, *, detail=0, stops=("standard",), cohort="all", first=_FIRST):
    # Deliberately group by cost before stop, as in the public scenario grid.
    return [
        _Pair(view.sessions, cohort, (first,), "swing", 15, cost, _terms(view, None, capital, multiple),
              Decimal(capital), ("rank", stop, "none"), {}, detail, (*LISTS, "confirmed"), None,
              view.sessions[first].year)
        for multiple, cost in enumerate(_COSTS, 1) for stop in stops
    ]


def _walk(view, pairs, *, halt=None, fourth=False, until=269):
    row = offer(view, _FIRST)
    estimate = projection(row["ticker"], row["issuer"])
    row.update(original=estimate["judgment"], expected_gross=estimate["expected_gross"])
    candidate = dict(row, screen_rank=1, direction_probability=.7, horizons={"swing": estimate})
    pool, offers = [candidate], [row]
    if fourth:
        # Missing scores at the top leave only the alternatives a purchasable name.
        pool = [dict(candidate, ticker=f"XNAS:GAP{i}", issuer=f"GAP{i}", screen_rank=i,
                     direction_probability=None) for i in (1, 2, 3)] + [dict(candidate, screen_rank=4)]
        offers = []
    ordinary = next(p.books["original"] for p in pairs if p.settings["costs"] == "normal")
    history = CostHistory(pairs)
    days = view.sessions
    for i in range(_FIRST, until + 1):
        close = view.at(i).market(selector="full")
        choices = None
        if i == _FIRST:
            choices = SlotScreen(0).freeze(close, pool, "swing", offers, ordinary.terms, ordinary.initial)
        for pair in pairs:
            if halt and (i, pair.settings["costs"], pair.settings["stop"]) == halt[:3]:
                pair.books[halt[3]].stop(days[i], "missing_price", row["ticker"])
            pair.step(i, close, {_FIRST: offers}, days[i + 1:i + 16], set(), {}, selections=choices)
        history.observe(i, days[i])
    return history.report()


class SlotCostsTests(unittest.TestCase):
    def money(self, value):
        self.assertIsInstance(value, str)
        return Fraction(Decimal(value))

    def reconcile(self, common, capital=100000):
        self.assertCountEqual(common["accounts"], LISTS)
        for account in common["accounts"].values():
            normal, fee, slip, fixed, decision, doubled = (self.money(account[k]) for k in _CHANGES)
            self.assertEqual(normal + fee + slip, fixed)
            self.assertEqual(fixed + decision, doubled)
            self.assertEqual(sum(self.money(account[k]["change"]) for k in _GROUPS), decision)
            shared = account["shared"]
            self.assertEqual(self.money(shared["size_effect"]) + self.money(shared["exit_effect"]),
                             self.money(shared["change"]))
            for cost, change, group in (("normal", normal, "omitted"), ("doubled", doubled, "added")):
                arm = account[cost]
                self.assertEqual(self.money(arm["equity"]), capital + change)
                self.assertEqual(self.money(arm["closed_net"]) + self.money(arm["open_change"]), change)
                self.assertEqual(arm["completed"] + arm["open"],
                                 account["shared"]["purchases"] + account[group]["purchases"])
                if not arm["completed"]:
                    self.assertEqual((arm["rises"], arm["net_wins"]), (0, 0))
                    self.assertIsNone(arm["profit_factor"])
                    self.assertIsNone(arm["expectancy"])
            for key in ("resized", "different_exit", "excess_charges"):
                self.assertIs(type(account[key]), int)
        self.assertCountEqual(common["comparisons"], (
            "qualified_vs_original", "affordable_vs_original", "affordable_vs_qualified"))
        self.assertCountEqual(common["shared_effects"], common["comparisons"])
        for name, changes in common["comparisons"].items():
            after, before = (common["accounts"][k] for k in name.split("_vs_"))
            self.assertCountEqual(changes, (*_CHANGES, *_GROUPS))
            for k in _CHANGES:
                self.assertEqual(self.money(changes[k]), self.money(after[k]) - self.money(before[k]))
            for k in _GROUPS:
                self.assertEqual(self.money(changes[k]),
                                 self.money(after[k]["change"]) - self.money(before[k]["change"]))
            for k in ("size_effect", "exit_effect"):
                self.assertEqual(self.money(common["shared_effects"][name][k]),
                                 self.money(after["shared"][k]) - self.money(before["shared"][k]))

    def test_a_single_halt_freezes_all_six_before_later_sales(self):
        data = fixture(count=275)
        days = data["sessions"]
        data["actions"].append({"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "dividend", "amount": .1,
                                "known_at": days[255]["decision"], "ex_date": days[257]["date"],
                                "pay_date": days[257]["date"], "settled_at": days[257]["close"]})
        reports = []
        for high, reason in ((127, "time"), (140, "target")):
            data["bars"][2 * 260]["high"] = high
            view = market(data)
            pairs = _pairs(view)
            reports.append(_walk(view, pairs, halt=(258, "doubled", "standard", "original")))
            # The separate pair can continue after the six-way cutoff.
            sale, = pairs[0].books["affordable"].sales
            self.assertEqual(sale["reason"], reason)
        self.assertEqual(reports[0]["settings"][0]["common"], reports[1]["settings"][0]["common"])
        setting, = reports[0]["settings"]
        common = setting["common"]
        self.reconcile(common)
        self.assertFalse(common["settled"])
        self.assertEqual(common["date"], days[257]["date"])
        self.assertEqual((common["sessions"], common["excluded_sessions"]), (4, 12))
        for account in common["accounts"].values():
            for name in _COSTS:
                self.assertEqual((account[name]["completed"], account[name]["open"]), (0, 1))
                self.assertEqual(account[name]["income"], "7.9")
            self.assertEqual(self.money(account["normal_change"]), Fraction("10.30801083025"))
            self.assertEqual(self.money(account["slippage_effect"]), -79 * Fraction("125.53") / 2000)
            self.assertEqual(self.money(account["fee_effect"]),
                             self.money(account["normal"]["open_fees"]) - self.money(account["doubled"]["open_fees"]))
            self.assertEqual(self.money(account["decision_effect"]), 0)

    def test_no_close_idle_signal_and_unrelated_halt_are_distinct(self):
        view = market(fixture(count=275))
        missing, = _walk(view, _pairs(view), halt=(_FIRST, "normal", "standard", "qualified"))["settings"]
        self.assertIsNone(missing["common"])
        first, = _walk(view, _pairs(view), halt=(_FIRST + 1, "doubled", "standard", "affordable"))["settings"]
        common = first["common"]
        self.assertEqual(common["date"], first["first_signal"])
        self.assertEqual((common["sessions"], common["excluded_sessions"]), (1, 15))
        self.assertFalse(common["settled"])
        self.reconcile(common)
        self.assertEqual(common["accounts"]["original"]["shared"]["purchases"], 0)
        other = _walk(view, _pairs(view), halt=(_FIRST, "normal", "standard", "confirmed"))
        self.assertTrue(other["settings"][0]["common"]["settled"])

    def test_later_sales_only_change_the_extension_of_a_surviving_pair(self):
        data = fixture(count=275)
        settings = []
        for high in (127, 140):
            data["bars"][2 * 260]["high"] = high
            view = market(data)
            pairs = _pairs(view)
            setting, = _walk(view, pairs, halt=(258, "doubled", "standard", "qualified"), fourth=True)["settings"]
            settings.append(setting)
            name = "affordable_vs_original"
            change = setting["common"]["comparisons"][name]
            for pair in pairs:
                cost = pair.settings["costs"]
                extension = setting["extensions"][cost][name]
                self.assertEqual(extension["extra_sessions"], 12)
                final = pair.books["affordable"].sales[0]["net_pnl"]
                self.assertEqual(self.money(change[cost + "_change"]) + self.money(extension["later_change"]),
                                 Fraction(final))
            self.assertEqual(setting["extensions"]["doubled"]["affordable_vs_qualified"]["extra_sessions"], 0)
        self.assertEqual(settings[0]["common"], settings[1]["common"])
        self.assertNotEqual(settings[0]["extensions"], settings[1]["extensions"])

    def test_nonadjacent_grid_mates_keep_separate_dates_and_ignore_detail(self):
        view = market(fixture(count=275))
        stops = ("standard", "adverse")
        halt = (258, "normal", "adverse", "qualified")
        report = _walk(view, _pairs(view, stops=stops), halt=halt)
        self.assertEqual(report, _walk(view, _pairs(view, stops=stops, detail=4), halt=halt))
        self.assertEqual(report, _walk(view, _pairs(view, stops=stops)[::-1], halt=halt))
        self.assertEqual(report["policy"], "shortlist-costs-v1")
        self.assertFalse(report["training_allowed"])
        self.assertEqual(len(report["digest"]), 64)
        standard, adverse = (next(s for s in report["settings"] if s["stop"] == k) for k in stops)
        self.assertEqual(len(report["settings"]), 2)
        self.assertEqual(adverse["common"]["date"], str(view.sessions[257]))
        self.assertEqual(standard["common"]["date"], standard["due"])
        self.assertTrue(standard["common"]["settled"])
        self.assertFalse(adverse["common"]["settled"])
        self.assertNotEqual(report["digest"], _walk(view, _pairs(view, stops=stops))["digest"])

    def test_normal_and_stressed_charges_are_separate_from_resizing(self):
        view = market(fixture(count=275))
        for capital, quantity in ((100000, 79), (99700, 78)):
            with self.subTest(capital=capital):
                setting, = _walk(view, _pairs(view, capital), fourth=True)["settings"]
                common = setting["common"]
                self.assertTrue(common["settled"])
                self.reconcile(common, capital)
                account = common["accounts"]["affordable"]
                self.assertEqual(account["shared"]["purchases"], 1)
                self.assertEqual(account["resized"], int(quantity != 79))
                self.assertEqual((account["excess_charges"], account["different_exit"]), (0, 0))
                self.assertEqual(common["accounts"]["original"]["normal"]["completed"], 0)
                # Ordinary and stressed entry and sale prices include 5 or 10 bp of
                # slippage per leg. Round-trip fees of 17 bp apply to both turnovers.
                buy, sale = Fraction("125.53"), Fraction("126.93")
                normal_fees = 79 * (buy * 2001 + sale * 1999) / 2000 * 17 / 20000
                fixed_fees = 79 * (buy * 1001 + sale * 999) / 1000 * 17 / 10000
                fixed = 79 * (sale * 999 - buy * 1001) / 1000 - fixed_fees
                self.assertEqual(self.money(account["fee_effect"]), normal_fees - fixed_fees)
                self.assertEqual(self.money(account["slippage_effect"]), -79 * (buy + sale) / 2000)
                self.assertEqual(self.money(account["fixed_change"]), fixed)
                self.assertEqual(self.money(account["doubled_change"]), fixed * quantity / 79)
                self.assertEqual(self.money(account["shared"]["change"]), fixed * (quantity - 79) / 79)
                self.assertEqual(self.money(account["shared"]["size_effect"]), fixed * (quantity - 79) / 79)
                self.assertEqual(self.money(account["shared"]["exit_effect"]), 0)
                for cost in _COSTS:
                    arm = account[cost]
                    self.assertEqual((arm["rises"], arm["net_wins"], arm["completed"]), (1, 1, 1))
                    self.assertIsNone(arm["profit_factor"])
                    self.assertEqual(arm["expectancy"], float(arm["closed_net"]))

    def test_changed_fill_is_counted_once_at_its_correct_sign(self):
        for group, bar in (("added", {"volume": 7800}), ("omitted", {"open": 125.94, "high": 126})):
            with self.subTest(group=group):
                data = fixture(count=275)
                data["bars"][2 * 255].update(bar)
                view = market(data)
                setting, = _walk(view, _pairs(view, 99700), fourth=True)["settings"]
                common = setting["common"]
                self.reconcile(common, 99700)
                account = common["accounts"]["affordable"]
                self.assertEqual(account[group]["purchases"], 1)
                self.assertEqual(account["shared"]["purchases"], 0)
                self.assertEqual(account["resized"], 0)
                value = self.money(account[group]["change"])
                if group == "added":
                    self.assertGreater(value, 0)
                    self.assertEqual(value, self.money(account["doubled_change"]))
                else:
                    self.assertLess(value, 0)
                    self.assertEqual(value, -self.money(account["fixed_change"]))

    def test_volume_limited_target_changes_exit_day_but_not_purchase_identity(self):
        data = fixture(count=275)
        data["bars"][2 * 260].update(high=140, volume=7800)
        view = market(data)
        pairs = _pairs(view, 99700)
        setting, = _walk(view, pairs)["settings"]
        self.reconcile(setting["common"], 99700)
        for name in LISTS:
            self.assertEqual([p.books[name].sales[0]["reason"] for p in pairs], ["target_retry", "target"])
            account = setting["common"]["accounts"][name]
            self.assertEqual((account["shared"]["purchases"], account["resized"], account["different_exit"]),
                             (1, 1, 1))
            self.assertGreater(self.money(account["decision_effect"]), 0)
            # Reprice the original retry at 78 shares first. Only then compare the earlier target.
            self.assertEqual(self.money(account["shared"]["size_effect"]), -self.money(account["fixed_change"]) / 79)
            self.assertGreater(self.money(account["shared"]["exit_effect"]), 0)

    def test_recurring_exit_prices_do_not_create_a_spurious_exit_effect(self):
        for trigger in ({"high": 140}, {"low": 120}):
            with self.subTest(trigger=trigger):
                data = fixture(count=275)
                data["bars"][2 * 260].update(trigger)
                view = market(data)
                setting, = _walk(view, _pairs(view, 99700))["settings"]
                account = setting["common"]["accounts"]["original"]
                self.assertEqual((account["resized"], account["different_exit"]), (1, 0))
                self.assertEqual(self.money(account["shared"]["exit_effect"]), 0)
                self.assertEqual(self.money(account["shared"]["size_effect"]), self.money(account["decision_effect"]))

    def test_incomplete_data_cannot_be_extended_to_the_planned_exit(self):
        view = market(fixture(count=275))
        setting, = _walk(view, _pairs(view), until=256)["settings"]
        self.assertEqual(setting["due"], str(view.sessions[269]))
        common = setting["common"]
        self.reconcile(common)
        self.assertEqual(common["date"], str(view.sessions[256]))
        self.assertEqual((common["sessions"], common["excluded_sessions"]), (3, 0))
        self.assertFalse(common["settled"])

    def test_resizing_requires_a_fresh_rounded_bill_for_each_charged_session(self):
        for same_day, fees in ((False, 6), (True, 3)):
            with self.subTest(same_day=same_day):
                data = fixture(count=275)
                data.update(cost_bps=0, charges={"version": 2, "buy": [], "sell": [], "session": [
                    {"name": "venue", "fixed": 2.5, "increment": 1}]})
                if same_day:
                    data["bars"][2 * 255]["high"] = 140
                view = market(data)
                pairs = _pairs(view, 99600)
                setting, = _walk(view, pairs)["settings"]
                common = setting["common"]
                self.reconcile(common, 99600)
                account = common["accounts"]["original"]
                self.assertEqual([p.books["original"].sales[0]["quantity"] for p in pairs], [79, 78])
                self.assertEqual(self.money(account["normal"]["closed_fees"]), fees)
                self.assertEqual(self.money(account["doubled"]["closed_fees"]), 2 * fees)
                self.assertEqual(self.money(account["fee_effect"]), -fees)
                self.assertEqual(self.money(account["shared"]["exit_effect"]), 0)
                effect = self.money(account["shared"]["size_effect"])
                self.assertNotEqual(effect, -self.money(account["fixed_change"]) / 79)
                if not same_day:
                    self.assertEqual(effect, -(self.money(account["fixed_change"]) + 2 * fees) / 79)

    def test_split_changes_the_mark_units_without_rebilling_the_purchase(self):
        data = fixture(count=275)
        original = market(data)
        before, = _walk(original, _pairs(original), until=257)["settings"]
        days = data["sessions"]
        data["actions"].append({"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "split", "numerator": 2,
                                "denominator": 1, "known_at": days[256]["decision"], "ex_date": days[257]["date"]})
        for bar in data["bars"][2 * 257::2]:
            for field in ("open", "high", "low", "close"):
                bar[field] /= 2
        split = market(data)
        after, = _walk(split, _pairs(split), until=257)["settings"]
        self.reconcile(after["common"])
        self.assertEqual(before["common"]["accounts"], after["common"]["accounts"])

    def test_fees_above_proceeds_on_an_omitted_purchase_are_hypothetical(self):
        data = fixture(count=275)
        data.update(cost_bps=0, charges={"version": 1, "buy": [], "sell": [
            {"name": "venue", "fixed": 45, "increment": 1}]})
        # Only the ordinary order fits the entry band. The next open would
        # produce less than the doubled invoice on those original shares.
        data["bars"][2 * 255].update(open=125.94, high=126)
        data["bars"][2 * 256].update(open=.8, low=.7, high=.9, close=.8)
        view = market(data)
        setting, = _walk(view, _pairs(view, 99700))["settings"]
        common = setting["common"]
        self.reconcile(common, 99700)
        account = common["accounts"]["original"]
        self.assertEqual((account["excess_charges"], account["omitted"]["purchases"]), (1, 1))
        self.assertEqual((account["normal"]["completed"], account["doubled"]["completed"]), (1, 0))
        self.assertEqual(self.money(account["doubled_change"]), 0)
        self.assertEqual(self.money(account["omitted"]["change"]), -self.money(account["fixed_change"]))

    def test_price_rises_are_not_automatically_net_wins(self):
        data = fixture(count=275)
        data["bars"][2 * 269].update(open=125.8, low=125.5, high=126, close=125.8)
        view = market(data)
        setting, = _walk(view, _pairs(view))["settings"]
        for cost in _COSTS:
            arm = setting["common"]["accounts"]["original"][cost]
            self.assertEqual((arm["rises"], arm["net_wins"], arm["profit_factor"]), (1, 0, 0))
            self.assertLess(arm["expectancy"], 0)

    def test_a_missing_first_observation_cannot_start_a_later_window(self):
        view = market(fixture(count=275))
        history = CostHistory(_pairs(view))
        with self.assertRaises(ValueError):
            history.observe(_FIRST + 1, view.sessions[_FIRST + 1])

    def test_overlapping_cohorts_have_independent_session_counts(self):
        view = market(fixture(count=275))
        pairs = _pairs(view, cohort="earlier") + _pairs(view, cohort="later", first=256)
        history = CostHistory(pairs)
        for i in range(_FIRST, 272):
            close = view.at(i).market(selector="full")
            for pair in pairs:
                if pair.first <= i <= pair.end:
                    pair.step(i, close, {pair.first: []}, view.sessions[i + 1:i + 16], set(), {},
                              selections={name: [] for name in LISTS})
            history.observe(i, view.sessions[i])
        groups = {s["cohort"]: s for s in history.report()["settings"]}
        self.assertCountEqual(groups, ("earlier", "later"))
        for cohort, end in (("earlier", 269), ("later", 271)):
            common = groups[cohort]["common"]
            self.assertEqual(common["date"], str(view.sessions[end]))
            self.assertEqual((common["sessions"], common["excluded_sessions"]), (16, 0))
            self.assertTrue(common["settled"])

    def test_reject_unmatched_settings_wrong_terms_and_repeated_costs(self):
        view = market(fixture(count=275))
        normal, doubled = _pairs(view)
        alternative = _pairs(view, stops=("adverse",))[1]
        for group in ([normal], [doubled], [normal, alternative], [normal, normal, doubled]):
            with self.subTest(count=len(group)), self.assertRaises(ValueError):
                CostHistory(group)
        for book in doubled.books.values():
            book.terms = replace(book.terms, bps=book.terms.bps + 1)
        with self.assertRaises(ValueError):
            CostHistory([normal, doubled])
