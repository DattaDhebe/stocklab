"""Integrate frozen synthetic lists with separate funded accounts and closing marks."""

import unittest
from decimal import Decimal

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import _Pair
from stock_pick_lab.slot_screen import LISTS, SlotScreen
from stock_pick_lab.slot_stress import StressScreen
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer
from tests.test_slot_metrics import projection
from tests.test_slot_screen import original

_FIRST = 254
_MARGINAL = .004  # The fixture charges 17 bps round trip and slips 5 bps each way.
_ARMS = ("guarded", "rescreened", "ranked")
_MARKS = ("guarded_vs_affordable", "rescreened_vs_affordable", "ranked_vs_affordable",
          "rescreened_vs_guarded", "ranked_vs_rescreened")


def run_case(moves=(.02,), *, multiple=1, detail=4, notices=(), dispute=False, missing=False, control=False):
    data = fixture(count=275)
    source = offer(market(data), _FIRST)
    candles = data["bars"][::2]
    pool = []
    for rank, move in enumerate(moves, 1):
        item = data["listings"][0]
        if rank > 1:
            item = dict(item, ticker=f"XNAS:ALT{rank}", issuer=f"ALT{rank}")
            data["listings"].append(item)
            data["bars"].extend(dict(b, ticker=item["ticker"], issuer=item["issuer"]) for b in candles)
        forecast = dict(projection(item["ticker"], item["issuer"]), expected_gross=move)
        pool.append(dict(source, ticker=item["ticker"], issuer=item["issuer"], screen_rank=rank,
                         direction_probability=.7, horizons={"swing": forecast}))
    if dispute:
        data["bars"].append(dict(candles[_FIRST + 3], volume=1))
    view = market(data)
    days = view.sessions
    signals = (_FIRST, _FIRST + 4) if missing else (_FIRST,)
    flags = {(row["ticker"], row["issuer"]): {days[_FIRST + shift]}
             for row, shift in zip(pool, notices, strict=False)}
    cost = "normal" if multiple == 1 else "doubled"
    capital = Decimal(100000)
    pair = _Pair(days, "all", signals, "swing", 15, cost, _terms(view, None, 100000, multiple),
                 capital, ("rank", "standard", "none"), flags, detail, (*LISTS, "confirmed"),
                 None, days[_FIRST].year, stress_study=not control)
    batch = {_FIRST: original(pool)}
    for i in range(_FIRST, pair.end + 1):
        close = view.at(i).market(selector="full")
        choices = None
        if i == _FIRST:
            options = {} if control else {"stress": StressScreen(0)}
            choices = SlotScreen(0).freeze(close, pool, "swing", batch[i], _terms(view, None, 100000),
                                           capital, **options)
        pair.step(i, close, batch, days[i + 1:i + 16], set(), {}, selections=choices)
    return pair.report()


class StressAccountTests(unittest.TestCase):
    def test_control_counts_frozen_tickets_and_fills_separately(self):
        for multiple in (1, 2):
            case = run_case((_MARGINAL,), multiple=multiple, detail=0)
            test = case["slot_stress"]["control_hurdle"]
            for stage in ("reserved", "purchased", "completed"):
                self.assertEqual(test[stage], {"count": 1, "positive": 0, "break_even": 0, "negative": 1})
            self.assertEqual((test["unfilled"]["count"], test["pending"]["count"]), (0, 0))
        withheld = run_case((_MARGINAL,), notices=(0,))["slot_stress"]["control_hurdle"]
        self.assertTrue(all(not row["count"] for row in withheld.values()))
        partial = run_case((_MARGINAL,), dispute=True)["slot_stress"]["control_hurdle"]
        self.assertEqual(partial["purchased"]["negative"], 1)
        self.assertEqual(partial["completed"]["count"], 0)

    def test_controls_and_settled_cash_keep_their_actual_invoice(self):
        cash = []
        for multiple in (1, 2):
            case = run_case(multiple=multiple)
            stress = case.pop("slot_stress")
            self.assertEqual(case, run_case(multiple=multiple, control=True))
            self.assertFalse(stress["training_allowed"])
            self.assertEqual((stress["charged_costs"], stress["hurdle_costs"]), (case["costs"], "doubled"))
            self.assertCountEqual(stress["marks"], _MARKS)
            self.assertCountEqual(stress["accounts"], _ARMS)
            self.assertCountEqual(stress["orders"], _ARMS)
            for arm in _ARMS:
                self.assertEqual(stress["accounts"][arm]["ending_cash"], case["affordable"]["ending_cash"])
                self.assertEqual(stress["orders"][arm]["completed"], 1)
            for mark in stress["marks"].values():
                self.assertTrue(mark["settled"])
                self.assertEqual((mark["shared"]["purchases"], mark["equity_change"]), (1, "0"))
            cash.append(stress["accounts"]["guarded"]["ending_cash"])
        self.assertGreater(*cash)

    def test_guarded_keeps_an_offer_that_fails_only_the_doubled_hurdle(self):
        case = run_case((_MARGINAL,))
        self.assertEqual(case["affordable"]["sales"]["completed"], 1)
        stress = case["slot_stress"]
        self.assertEqual(stress["orders"]["guarded"]["reasons"], {"cost_hurdle": 1})
        self.assertEqual(stress["marks"]["guarded_vs_affordable"]["omitted"]["purchases"], 1)
        for arm in ("rescreened", "ranked"):
            self.assertEqual(stress["orders"][arm]["considered"], 0)
        hidden = run_case((_MARGINAL,), detail=0)["slot_stress"]
        self.assertEqual(hidden["digest"], stress["digest"])
        self.assertEqual(hidden["orders"]["guarded"]["details"], [])

    def test_current_notices_do_not_refill_lists_and_stale_notices_do_not_veto(self):
        stress = run_case((_MARGINAL, .02, .03, .04, .05), notices=(0, 0, 0, 0, -1))["slot_stress"]
        for arm, ranks in zip(_ARMS, ((1, 2, 3), (2, 3, 4), (5, 4, 3)), strict=True):
            orders = stress["orders"][arm]
            self.assertEqual([r["ticker"] for r in orders["details"]],
                             ["XNAS:007.A" if i == 1 else f"XNAS:ALT{i}" for i in ranks])
            self.assertEqual(orders["reasons"], {"issuer_notice": 2 if arm == "ranked" else 3})
            self.assertEqual(orders["completed"], int(arm == "ranked"))
        self.assertEqual(stress["marks"]["ranked_vs_rescreened"]["added"]["purchases"], 1)

    def test_disputed_mark_and_missing_signal_keep_only_the_known_prefix(self):
        stress = run_case(dispute=True, missing=True)["slot_stress"]
        for arm in _ARMS:
            account = stress["accounts"][arm]
            self.assertFalse(account["complete"])
            self.assertEqual(account["halt"]["reason"], "missing_session")
            self.assertEqual(account["unresolved"], 1)
            self.assertIsNone(account["ending_cash"])
            self.assertEqual(stress["orders"][arm]["completed"], 0)
        for row in stress["marks"].values():
            self.assertEqual((row["sessions"], row["excluded_sessions"]), (3, 17))
            self.assertFalse(row["settled"])
            self.assertIsNone(row["matched_cash_change"])
            self.assertEqual(row["shared"]["open_after"], 1)

    def test_a_disputed_control_does_not_shorten_independent_comparisons(self):
        case = run_case((_MARGINAL,), dispute=True)
        self.assertEqual(case["affordable"]["unresolved"], 1)
        for name, mark in case["slot_stress"]["marks"].items():
            partial = name.endswith("_vs_affordable")
            self.assertEqual(mark["settled"], not partial)
            self.assertEqual(mark["sessions"], 3 if partial else 16)
            self.assertEqual(mark["omitted"]["open_before"], int(partial))

    def test_a_missing_reservation_halts_even_the_empty_accounts(self):
        stress = run_case((_MARGINAL,), missing=True)["slot_stress"]
        for arm, account in stress["accounts"].items():
            self.assertEqual(account["halt"]["reason"], "missing_reservation")
            self.assertIsNone(account["ending_cash"])
            self.assertEqual(account["considered"], int(arm == "guarded"))
        self.assertTrue(all(not m["settled"] for m in stress["marks"].values()))
