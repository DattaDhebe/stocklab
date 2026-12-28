"""Synthetic settled sales on a common account observation period."""

import json
import math
import unittest
from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext

from stock_pick_lab.horizon_account_metrics import compare_sales, sales_summary


def sale(offset, net, charges=".5", *, ticker="XNAS:A", issuer="ALPHA", reason="time"):
    signal = date(2025, 2, 3) + timedelta(days=offset)
    with localcontext(prec=150):
        pnl, fees = Decimal(net), Decimal(charges)
        gross = pnl + fees
        return {
            "signal_date": signal.isoformat(), "ticker": ticker, "issuer": issuer,
            "entry_day": (signal + timedelta(days=1)).isoformat(), "day": (signal + timedelta(days=3)).isoformat(),
            "quantity": 10, "reason": reason, "sale_rise": gross > 0, "entry": 100., "exit": float(100 + gross / 10),
            "net_pnl": pnl, "charges": fees, "gross_pnl": gross, "net_return": pnl / 1000,
        }


class HorizonAccountMetricsTests(unittest.TestCase):
    def test_entry_session_cannot_invent_income_even_without_an_exit_quantity(self):
        row = sale(0, "1e-25", reason="target")
        row["day"] = row["entry_day"]
        for extra in ({}, {"exit_quantity": 10}):
            for change in ({"exit": 99.99, "sale_rise": False},
                           {"exit": 100., "sale_rise": False},
                           {"exit": 100.01}, {"exit": 101.}):
                disputed = {**row, **extra, **change}
                with self.subTest(extra=extra, change=change), self.assertRaises(ValueError):
                    sales_summary([disputed])
                with self.assertRaises(ValueError):
                    compare_sales([row], [disputed])
            self.assertEqual(sales_summary([{**row, **extra}])["wins"], 1)

    def test_gross_cannot_undercut_the_split_adjusted_gain(self):
        for net in ("-1", "-.5", "-.49"):
            # Twenty shares sold for 51 each against ten bought at 100.
            row = dict(sale(0, net), exit_quantity=20, exit=51., sale_rise=True)
            with self.subTest(net=net), self.assertRaises(ValueError):
                sales_summary([row])
        # Income earned after purchase may add to a price gain or offset a drop.
        for price in (51., 49.):
            row = dict(sale(0, "22"), exit_quantity=20, exit=price, sale_rise=price > 50)
            self.assertEqual(sales_summary([row])["wins"], 1)
        older = dict(sale(0, "-.5"), exit=101., sale_rise=True)
        with self.assertRaises(ValueError):
            sales_summary([older])

    def test_full_debit_can_be_lost_but_never_more(self):
        for extra in ({}, {"exit_quantity": 10}):
            row = {**sale(0, "-1000", "500"), **extra}
            self.assertEqual(sales_summary([row])["mean_net_return_pct"], -100.)
            with self.assertRaises(ValueError):
                sales_summary([dict(row, net_return=Decimal("-1.00000000000000000000001"))])

    def test_exact_cash_overrides_rounded_price_ties_and_fee_cancellations(self):
        for net, expected in (("1e-80", "wins"), ("0", "breakeven"), ("-1e-80", "losses")):
            for charges in ("0", ".5"):
                row = dict(sale(0, net, charges, reason="target"), exit_quantity=10)
                row["day"] = row["entry_day"]
                with localcontext(prec=3) as ctx:
                    ctx.traps[Inexact] = True
                    self.assertEqual(sales_summary([row])[expected], 1)
        for net in ("1e-400", "-1e-400"):
            with self.assertRaises(ValueError):
                sales_summary([sale(0, net, "0")])

    def test_issuer_contribution_follows_a_rename_but_keeps_a_reassigned_ticker_separate(self):
        rows = [sale(0, "10", ticker="XNAS:OLD"), sale(7, "8", ticker="XNAS:NEW"),
                sale(14, "-6", ticker="XNAS:OLD", issuer="BETA")]
        report = sales_summary(rows)
        self.assertEqual(report["net_without_best_listing"], 2)
        self.assertEqual(report["best_issuer"], {"issuer": "ALPHA", "completed": 2, "net_pnl": 18.})
        self.assertEqual(report["net_without_best_issuer"], -6)
        self.assertEqual(report["completed_without_best_issuer"], 1)
        self.assertEqual(report, sales_summary(rows[::-1]))

    def test_issuer_ties_and_residuals_are_exact_before_display(self):
        rows = [sale(0, "5", ticker="XNAS:Z"), sale(7, "-1", ticker="XNAS:Y"),
                sale(14, "4", ticker="XNAS:A", issuer="BETA"),
                sale(21, "-3.999999999999999999999999999999", issuer="OTHER")]
        with localcontext(prec=2) as hostile:
            hostile.traps[Inexact] = True
            report = compare_sales([], rows)["added"]
        self.assertEqual(report["best_issuer"]["issuer"], "ALPHA")
        self.assertEqual(report["completed_without_best_issuer"], 2)
        self.assertEqual(report["net_without_best_issuer"], 1e-30)
        # An actual difference below display precision still resolves the tie.
        rows[2] = sale(14, "4.000000000000000000000000000001", issuer="BETA")
        self.assertEqual(sales_summary(rows)["best_issuer"]["issuer"], "BETA")

    def test_an_empty_or_single_issuer_account_has_no_remaining_sales(self):
        empty = sales_summary([])
        self.assertIsNone(empty["best_issuer"])
        self.assertIsNone(empty["net_without_best_issuer"])
        self.assertEqual(empty["completed_without_best_issuer"], 0)
        for amount in ("2", "-2"):
            report = sales_summary([sale(0, amount), sale(7, amount, ticker="XNAS:B")])
            self.assertEqual(report["best_issuer"]["completed"], 2)
            self.assertEqual((report["completed_without_best_issuer"], report["net_without_best_issuer"]), (0, 0.))

    def test_removing_a_contributor_and_removing_only_a_profit(self):
        from stock_pick_lab.horizon_account_metrics import concentration

        for rows, largest, profitable in (
            ([], None, 0.0), ([sale(0, "-3.5")], 0.0, -3.5),
            ([sale(0, "-2"), sale(7, "1")], 0.0, -1.0),
            ([sale(0, "5"), sale(7, "-2", issuer="REASSIGNED")], -2.0, -2.0),
            ([sale(0, "2"), sale(7, "1e-30", issuer="REASSIGNED")], 1e-30, 1e-30),
        ):
            result = concentration(sales_summary(rows))
            self.assertEqual(result["net_without_largest_contributor"], largest)
            self.assertEqual(result["net_without_largest_profit"], profitable)

    def test_issuer_totals_keep_price_rises_separate_from_net_wins(self):
        # A distribution makes the first sale profitable. Charges erase the next two price rises.
        rows = [dict(sale(0, "10", reason="target"), sale_rise=False, exit=99.),
                sale(7, "-2", "3", reason="stop"), sale(14, "0", ticker="XNAS:B", issuer="BETA"),
                sale(21, "6", issuer="REASSIGNED", reason="target_retry")]
        result = sales_summary(rows)
        self.assertEqual((result["completed"], result["wins"], result["losses"], result["breakeven"]), (4, 2, 1, 1))
        self.assertEqual(result["net_win_rate_pct"], 50.)
        self.assertEqual(result["wilson_95_pct"], [15.0039, 84.9961])
        self.assertEqual((result["sale_rises"], result["sale_rise_fraction"]), (3, .75))
        self.assertEqual((result["net_pnl"], result["gross_pnl"], result["charges"]), (14., 18.5, 4.5))
        self.assertEqual((result["mean_net_pnl"], result["mean_net_return_pct"]), (3.5, .35))
        self.assertEqual((result["mean_win_pnl"], result["mean_loss_pnl"], result["profit_factor"]), (8., -2., 8.))
        self.assertEqual(result["best_listing"], {"ticker": "XNAS:A", "issuer": "ALPHA",
                                                  "completed": 2, "net_pnl": 8.})
        self.assertEqual(result["net_without_best_listing"], 6.)
        self.assertEqual(result["exit_counts"], {"time": 1, "stop": 1, "target": 1, "target_retry": 1})
        self.assertEqual(result, sales_summary(rows[::-1]))
        json.dumps(result, allow_nan=False)

    def test_bridge_reconciles_disjoint_and_resized_shared_sales_by_original_offer(self):
        removed = sale(0, "-2")
        old = dict(sale(7, "1.20", ".25"), rank=2)
        revised = dict(sale(7, "-.15", ".30", reason="issuer_notice_exit"), rank=2,
                       entry_day="2025-02-12", day="2025-02-14", quantity=15, entry=101.)
        added = sale(14, "4.25", ".75", ticker="XNAS:B", issuer="BRAVO")
        result = compare_sales([removed, old], [added, revised])
        for group, expected in (("removed", -2), ("shared_before", 1.2), ("shared_after", -.15), ("added", 4.25)):
            self.assertEqual((result[group]["completed"], result[group]["net_pnl"]), (1, expected))
        self.assertEqual((result["original"]["net_pnl"], result["confirmed"]["net_pnl"]), (-.8, 4.1))
        self.assertEqual((result["net_change"], result["charges_change"], result["gross_change"]), (4.9, .3, 5.2))
        self.assertEqual(result["bridge"]["removed"]["net_change"], 2.)
        self.assertEqual(result["bridge"]["removed"]["charges_change"], -.5)
        self.assertEqual(result["bridge"]["shared"]["net_change"], -1.35)
        self.assertEqual(result["bridge"]["shared"]["charges_change"], .05)
        for key in ("net_change", "charges_change", "gross_change"):
            self.assertAlmostEqual(sum(group[key] for group in result["bridge"].values()), result[key])
        for key in ("quantity", "entry_day", "day", "reason", "entry", "exit", "win"):
            self.assertEqual(result["shared_changes"][key], 1)
        self.assertEqual(result["shared_changes"]["sale_rise"], 0)
        self.assertEqual(result, compare_sales([old, removed], [revised, added]))
        json.dumps(result, allow_nan=False)

    def test_decimal_deltas_are_computed_before_display_and_ignore_ambient_rounding(self):
        base = sale(0, "2", ".125")
        extra = sale(7, "1e-30", "1e-34")
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            change = compare_sales([base], [base, extra])
            result = sales_summary([base, extra])
        self.assertEqual(change["net_change"], 1e-30)
        self.assertEqual(change["charges_change"], 1e-34)
        self.assertEqual(result["wins"], 2)
        self.assertIsNone(result["profit_factor"])
        self.assertEqual(change["added"]["net_without_best_listing"], 0.)
        self.assertTrue(all(v == 0 for v in change["shared_changes"].values()))

    def test_repeating_returns_do_not_eclipse_an_exact_fee_change(self):
        with localcontext(prec=80):
            gross = Decimal(5) / 3
        with localcontext(prec=200):
            old = dict(sale(0, "1"), gross_pnl=gross, net_pnl=gross - Decimal(".5"),
                       net_return=(gross - Decimal(".5")) / 999)
            new = dict(old, charges=old["charges"] + Decimal("1e-90"),
                       net_pnl=old["net_pnl"] - Decimal("1e-90"))
            new["net_return"] = new["net_pnl"] / 999
        result = compare_sales([old], [new])
        self.assertEqual(result["gross_change"], 0.)
        self.assertEqual(result["charges_change"], 1e-90)
        self.assertEqual(result["net_change"], -1e-90)
        self.assertEqual(result["bridge"]["shared"]["net_change"], -1e-90)
        with self.assertRaises(ValueError):
            sales_summary([dict(new, net_pnl=old["net_pnl"])])

    def test_best_listing_ties_are_deterministic_and_include_all_its_sales(self):
        rows = [sale(0, "-1.4", ticker="XNAS:B"), sale(7, "-1"), sale(14, "-.4")]
        result = sales_summary(rows)
        self.assertEqual(result["best_listing"]["ticker"], "XNAS:A")
        self.assertEqual(result["net_without_best_listing"], -1.4)
        self.assertEqual(result["profit_factor"], 0)
        self.assertIsNone(result["mean_win_pnl"])

    def test_empty_accounts_do_not_have_performance_rates(self):
        result = compare_sales([], [])
        self.assertEqual((result["net_change"], result["charges_change"], result["gross_change"]), (0., 0., 0.))
        for group in ("original", "confirmed", "removed", "added", "shared_before", "shared_after"):
            report = result[group]
            self.assertEqual(report["completed"], 0)
            self.assertEqual(report["net_pnl"], 0.)
            for key in ("best_listing", "net_without_best_listing", "net_win_rate_pct", "wilson_95_pct",
                        "sale_rise_fraction", "profit_factor", "mean_net_return_pct", "mean_net_pnl",
                        "mean_win_pnl", "mean_loss_pnl"):
                self.assertIsNone(report[key])

    def test_conflicts_cannot_turn_one_original_offer_into_two_sales(self):
        base = dict(sale(0, "1.2"), rank=1)
        for conflict in (dict(base, rank=2), dict(base, issuer="OTHER"), dict(base, ticker="XNYS:A")):
            with self.subTest(conflict=conflict), self.assertRaises(ValueError):
                compare_sales([base], [conflict])
        for repeated in (base, dict(base, issuer="OTHER"), dict(base, reason="target_retry")):
            with self.subTest(repeated=repeated), self.assertRaises(ValueError):
                sales_summary([base, repeated])
        for before, after in (([base, base], []), ([], [base, base])):
            with self.assertRaises(ValueError):
                compare_sales(before, after)

    def test_malformed_sales_and_invalid_cash_identities_are_rejected(self):
        base = sale(0, "1.2")
        for key, value in (
            ("signal_date", "20250203"), ("entry_day", base["signal_date"]), ("day", base["signal_date"]),
            ("day", "2025-02-30"), ("issuer", ""), ("ticker", "INDEX:A"), ("ticker", "XNAS:a"),
            ("quantity", True), ("quantity", 0), ("rank", False), ("reason", ""), ("sale_rise", 1),
            ("entry", math.nan), ("exit", math.inf), ("entry", False), ("exit", 0),
            ("net_pnl", 1.2), ("gross_pnl", Decimal("1.7001")), ("gross_pnl", Decimal("NaN")),
            ("charges", Decimal("-.1")), ("charges", Decimal("Infinity")), ("net_return", Decimal("-.12")),
            ("net_return", Decimal(0)),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                sales_summary([{**base, key: value}])
        for key in base:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                sales_summary([{k: v for k, v in base.items() if k != key}])
