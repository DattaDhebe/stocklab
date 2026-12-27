"""Synthetic signal-date reservations. No opening or sale observations."""

import unittest
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal as D
from decimal import Inexact, localcontext
from unittest.mock import patch

from stock_pick_lab.economics import _terms
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.horizon_allocation import allocate
from tests.test_evidence import fixture


def market(**profile):
    data = fixture(count=128)
    data.update(cost_bps=0)
    data.update(profile)
    if data["cost_bps"] is None:
        del data["cost_bps"]
    template, = data["listings"]
    prices, data["bars"] = data["bars"][::2], data["bars"][1::2]
    data["listings"] = []
    # A and B move together. Other returns vary on unrelated cycles.
    for name, cycle in zip("ABCDH", [2, 2, 5, 7, 11], strict=True):
        ticker = "XNAS:" + name
        listing = dict(template, ticker=ticker, issuer=name, sector=name)
        if name == "D":
            del listing["sector"]
        data["listings"].append(listing)
        for i, bar in enumerate(prices):
            p = 100 - (127 - i) % cycle / 10
            data["bars"].append(dict(bar, ticker=ticker, issuer=name, open=p, close=p, high=p + 1, low=p - 1))
    return Evidence(_Manifest(data), date.fromisoformat(data["sessions"][-1]["date"]), None).market()


def offer(name="A", rank=1, **extra):
    row = {"ticker": "XNAS:" + name, "issuer": name, "rank": rank, "status": "WATCH",
           "sector": name if name != "D" else None, "expected_gross": .05,
           "close": 100, "volume": 300000, "stop": 97}
    return dict(row, **extra)


def holding(name="H", exposure=5000, risk=100, **extra):
    return dict({"ticker": "XNAS:" + name, "issuer": name, "sector": name,
                 "exposure": D(exposure), "risk": D(risk)}, **extra)


def plans(view, offers, held=(), *, allocation="rank", cash=100000, equity=100000,
          peak=100000, initial=100000, multiple=1, returns_cache=None):
    return allocate(view, offers, held, _terms(view, None, initial, multiple),
                    D(cash), D(equity), D(peak), D(initial), allocation=allocation,
                    returns_cache=returns_cache)


class HorizonAllocationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.view = market()

    def test_order_keeps_original_rank_gaps_and_never_mutates_records(self):
        rows = [offer("C"), offer("D", 3)]
        held = [holding(exposure=6000)]
        before = deepcopy((rows, held))
        first, second = plans(self.view, rows, held)
        self.assertEqual((rows, held), before)
        self.assertEqual((first["ticker"], second["ticker"]), ("XNAS:C", "XNAS:D"))
        self.assertEqual((first["allocation_rank"], second["allocation_rank"]), (1, 2))
        self.assertEqual((first["quantity"], second["quantity"]), (99, 40))
        self.assertEqual(first["reserved"], D("9949.5"))
        self.assertEqual(first["planned_stop_loss"], 99 * D("3.5485"))
        self.assertEqual(plans(self.view, []), [])

    def test_slot_retention_after_refused_lot_or_hurdle(self):
        for changes, reason in (({"volume": 99}, "size_below_lot"), ({"expected_gross": 0}, "cost_hurdle")):
            rows = [offer(**changes), offer("B", 2)]
            for method in ("rank", "skip", "optimize"):
                with self.subTest(method=method, reason=reason):
                    first, second = plans(self.view, rows, allocation=method)
                    self.assertEqual((first["quantity"], first["reason"]), (0, reason))
                    if method == "rank":
                        self.assertEqual(second["reason"], "correlation_limit")
                    else:
                        self.assertEqual(second["quantity"], 99)

    def test_optimization_orders_by_total_projected_local_gain_then_original_ranks(self):
        rows = [offer(expected_gross=.03), offer("B", 2, expected_gross=.09), offer("C", 3)]
        before = deepcopy(rows)
        for method in ("rank", "skip"):
            self.assertEqual([p["quantity"] for p in plans(self.view, rows, allocation=method)], [99, 0, 99])
        best = plans(self.view, rows, allocation="optimize")
        self.assertEqual(rows, before)
        self.assertEqual([p["ticker"] for p in best], ["XNAS:A", "XNAS:B", "XNAS:C"])
        self.assertEqual([p["quantity"] for p in best], [0, 99, 99])
        self.assertEqual([p["allocation_rank"] for p in best], [2, 1, 3])
        # A much higher return on one share is worth less than the full A reservation.
        rows[1].update(volume=100, expected_gross=.2)
        best = plans(self.view, rows, allocation="optimize")
        self.assertEqual([p["allocation_rank"] for p in best], [1, 2, 3])
        self.assertEqual([p["quantity"] for p in best], [99, 0, 99])
        rows[1] = offer("B", 2, expected_gross=.03)
        self.assertEqual([p["allocation_rank"] for p in plans(self.view, rows, allocation="optimize")],
                         [1, 2, 3])

    def test_only_prior_adjusted_returns_with_correct_listing_and_session_count(self):
        view = market()
        row = offer("A")
        self.assertEqual(plans(view, [row], [holding("B")])[0]["reason"], "correlation_limit")
        signals = view.signal_series(127)
        # One day outside the 126-return window is immaterial. One day inside is essential.
        del signals["XNAS:H"][view.sessions[0]]
        with patch.object(view, "signal_series", return_value=signals) as source:
            self.assertEqual(plans(view, [row], [holding()])[0]["quantity"], 99)
            source.assert_called_once_with(127)
            signals["XNAS:H"][view.sessions[1]] = signals["XNAS:A"][view.sessions[1]]
            self.assertEqual(plans(view, [row], [holding()])[0]["reason"], "correlation_unknown")
        changed = [holding(issuer="Previous")]
        self.assertEqual(plans(view, [row], changed)[0]["reason"], "correlation_unknown")

    def test_shared_cache_reuses_only_same_view_with_original_identity(self):
        view, cache = market(), {}
        with patch.object(view, "signal_series", wraps=view.signal_series) as source:
            for method in ("rank", "skip", "optimize"):
                rows = [offer(), offer("C", 2)]
                pair = plans(view, rows, [holding()], allocation=method, returns_cache=cache)
                self.assertTrue(all(p["quantity"] for p in pair))
                pair = plans(view, rows, [holding(issuer="Old")], allocation=method, returns_cache=cache)
                self.assertEqual([p["reason"] for p in pair], ["correlation_unknown"] * 2)
            source.assert_called_once_with(127)
        with self.assertRaises(ValueError):
            plans(self.view, [offer()], [holding()], returns_cache=cache)

    def test_standing_identifiers_and_original_sector_limits(self):
        row = offer()
        for standing, reason in ((holding("A"), "duplicate_ticker"),
                                 (holding(issuer="A"), "duplicate_issuer"),
                                 (holding(sector="A", exposure=10000), "sector_limit"),
                                 (holding(exposure=20000), "budget_limit"),
                                 (holding(risk=1000), "budget_limit")):
            self.assertEqual(plans(self.view, [row], [standing])[0]["reason"], reason)
        self.assertEqual(plans(self.view, [row], [holding(sector="A", exposure=9500)])[0]["quantity"], 4)
        self.assertEqual(plans(self.view, [offer("D")], [holding(sector=None)])[0]["quantity"], 99)
        for status in ("expired", "conflict", "pending", "current"):
            stale = offer("D", sector_review=status)
            self.assertEqual(plans(self.view, [stale])[0]["reason"], "sector_unavailable")
        accepted = offer(sector_review="current")
        self.assertEqual(plans(self.view, [accepted])[0]["quantity"], 99)
        self.assertEqual(plans(self.view, [offer(issuer="Previous")])[0]["reason"], "issuer_changed")

    def test_omitted_or_replaced_sector_claim_cannot_bypass_dated_review(self):
        review = {"ticker": "XNAS:A", "issuer": "A", "sector": "renewables",
                  "received_at": "2025-01-03T05:00:00Z", "reviewed_at": "2025-01-03T06:00:00Z",
                  "expires_at": "2025-04-01T05:00:00Z"}
        expired = market(sector_reviews=[review])
        self.assertEqual(plans(expired, [offer()])[0]["reason"], "sector_unavailable")
        review["expires_at"] = "2026-04-01T05:00:00Z"
        current = market(sector_reviews=[review])
        self.assertEqual(plans(current, [offer(sector_review="current")])[0]["reason"], "sector_unavailable")
        row = offer(sector_review="current", sector="renewables")
        self.assertEqual(plans(current, [row])[0]["quantity"], 99)

    def test_active_limits_cash_base_combined_and_individual_risk_drawdown(self):
        for amounts, expected in (({"cash": 201}, 2), ({"cash": 0}, 0), ({"equity": 95000}, 94),
                                  ({"equity": 120000, "peak": 120000}, 99),
                                  ({"equity": 90012}, 3), ({"equity": 90000}, 0)):
            with self.subTest(amounts=amounts):
                self.assertEqual(plans(self.view, [offer()], **amounts)[0]["quantity"], expected)
        self.assertEqual(plans(self.view, [offer()], [holding(risk=989)])[0]["quantity"], 3)
        self.assertEqual(plans(self.view, [offer()], [holding(risk=10)], equity=90012)[0]["quantity"], 0)
        self.assertEqual(plans(self.view, [offer(stop=90)])[0]["quantity"], 47)
        self.assertEqual(plans(self.view, [offer(stop=89)])[0]["reason"], "invalid_stop")

    def test_expected_sale_must_strictly_cover_round_trip_from_lowest_open(self):
        # One share. 99.5 * (1.01 * 0.9995 - 1.0005) exactly equals the sale fee.
        fee = {"name": "ticket", "increment": .0000001, "fixed": .8950025}
        view = market(charges={"version": 1, "buy": [], "sell": [fee]})
        for move, quantity in ((.01, 0), (.010000000000000002, 1), (.009999999999999998, 0)):
            plan, = plans(view, [offer(expected_gross=move, volume=100)])
            self.assertEqual(plan["quantity"], quantity)
            if not quantity:
                self.assertEqual(plan["reason"], "cost_hurdle")

    def test_costlier_session_invoice_and_local_quote_units(self):
        # Rounding produces a larger combined invoice for the proportional fee,
        # while two independent sessions are more expensive for a fixed ticket.
        for rule, move in (({"bps": 40}, .01), ({"fixed": 1}, .018)):
            charge = {"name": "session", "increment": 1, **rule}
            schedule = {"version": 2, "buy": [], "sell": [], "session": [charge]}
            view = market(charges=schedule, unit_scale=.01, lot_size=100)
            plan, = plans(view, [offer(volume=19999, expected_gross=move)])
            self.assertEqual((plan["quantity"], plan["reason"]), (0, "cost_hurdle"))
            accepted, = plans(view, [offer(volume=19999, expected_gross=.04)])
            reserve = D("101.5") if "fixed" in rule else D("100.5")
            self.assertEqual((accepted["quantity"], accepted["reserved"]), (100, reserve))

    def test_stress_resizes_with_actual_fees_but_hurdle_uses_ordinary_costs(self):
        view = market(cost_bps=20, buy_tax_bps=20, sell_tax_bps=10)
        for multiple, quantity in ((1, 99), (2, 98)):
            accepted, = plans(view, [offer(expected_gross=.007)], multiple=multiple)
            self.assertEqual(accepted["quantity"], quantity)
            rejected, = plans(view, [offer(expected_gross=.006)], multiple=multiple)
            self.assertEqual(rejected["reason"], "cost_hurdle")
        self.assertEqual(plans(market(cost_bps=None), [offer()])[0]["reason"], "costs_unknown")

    def test_unchanged_decimal_context_and_no_unverified_reservation(self):
        rows = [offer(), offer("C", 2)]
        normal = plans(self.view, rows, allocation="optimize")
        with localcontext() as narrow:
            narrow.prec = 4
            narrow.traps[Inexact] = True
            self.assertEqual(plans(self.view, rows, allocation="optimize"), normal)
        for field in ("reserved", "planned_stop_loss", "quantity", "ticker"):
            forged = dict(normal[0], **{field: 1})
            with patch("stock_pick_lab.horizon_allocation._size", return_value=forged), self.assertRaises(ValueError):
                plans(self.view, [offer()])

    def test_invalid_inputs_do_not_reorder_or_restore_filtered_names(self):
        for rows in ([offer(rank=2), offer("C")], [offer(rank=4)], [offer(rank=True)],
                     [offer(expected_gross=float("nan"))], [offer(status="NO_TRADE")]):
            with self.assertRaises(ValueError):
                plans(self.view, rows)
        with self.assertRaises(ValueError):
            plans(self.view, [offer()], allocation="best")
        with self.assertRaises(ValueError):
            plans(self.view, [offer()], [holding(risk=-1)])
        with self.assertRaises(ValueError):
            plans(self.view, [offer()], equity=125000, peak=120000)
        evidence = self.view.evidence
        late = Evidence(evidence._source, evidence.as_of, evidence.cutoff + timedelta(minutes=1)).market()
        with self.assertRaises(ValueError):
            plans(late, [offer()])
