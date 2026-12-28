"""Matched forecast scores and fixed-fill concentration on fictional shortlist accounts."""

import json
import math
import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal, Inexact, localcontext

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_account import Account
from stock_pick_lab.horizons import fictional_models, freeze_horizons
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer
from tests.test_omission_metrics import book, sale


def projection(ticker, issuer, *, close=100):
    models = fictional_models(date(2024, 12, 30))
    model = models["models"]["swing"]
    model.update(profit_weight=1, sale_rise_weight=1, profit=[.4, .5, 0, 0, 0, 0, 0],
                 sale_rise=[.7, 0, 0, 0, 0, 0, 0])
    row = {"ticker": ticker, "issuer": issuer, "status": "WATCH", "close": close,
           "features": {"sma_200": 100, "sma_50": 100, "momentum_63_pct": 10,
                        "log_volatility_20_pct": 1, "drawdown_from_63_high_pct": 1,
                        "volatility_adjusted_momentum": 1}}
    return freeze_horizons(models, [row], [ticker])[0]["swing"]


def sample(rows, skipped=()):
    account = book(rows, skipped)
    account.confirmation = None
    entries = {}
    for key, (_, reason, slot) in account.trail.items():
        close = 90 if reason == "original_rejection" else 100
        entries[key] = {"rank": slot, "screen_rank": slot, "forecast": projection(*key[1:], close=close)}
    return account, entries


def metrics(*args, **kwargs):
    from stock_pick_lab.slot_metrics import slot_sales
    return slot_sales(*args, **kwargs)


class SlotMetricsTests(unittest.TestCase):
    def test_issuer_omission_follows_a_rename_and_keeps_the_next_owner_of_the_old_symbol(self):
        rows = [sale(0, "OLD", "10", issuer="ALPHA"), sale(9, "NEW", "8", issuer="ALPHA"),
                sale(20, "OLD", "-6", issuer="BETA")]
        result = metrics(*sample(rows), settled=True)
        self.assertEqual(result["without_best_listing"]["remaining_net_pnl"], "2")
        self.assertTrue(result["without_best_listing"]["positive_net"])
        self.assertEqual(result["without_best_issuer"], {
            "fixed_quantities": True, "removed": {"issuer": "ALPHA", "completed": 2, "net_pnl": "18"},
            "remaining_completed": 1, "remaining_net_pnl": "-6", "positive_net": False})

    def test_issuer_ties_use_the_identifier_and_preserve_small_cash_remainders(self):
        rows = [sale(0, "Z", "5", issuer="ALPHA"), sale(9, "Y", "-1", issuer="ALPHA"),
                sale(20, "A", "4", issuer="BETA"), sale(30, "B", "-3.999999999999999999999999999999")]
        account, forecasts = sample(rows)
        with localcontext(prec=3) as hostile:
            hostile.traps[Inexact] = True
            result = metrics(account, forecasts, settled=True)
        self.assertEqual(result["without_best_listing"]["removed"]["ticker"], "XTEST:Z")
        review = result["without_best_issuer"]
        self.assertEqual(review["removed"], {"issuer": "ALPHA", "completed": 2, "net_pnl": "4"})
        self.assertEqual(Decimal(review["remaining_net_pnl"]), Decimal("1e-30"))
        self.assertTrue(review["positive_net"])

    def test_issuer_omission_needs_settlement_a_positive_contributor_and_other_sales(self):
        rows = [sale(0, "OLD", "10", issuer="ONE"), sale(9, "NEW", "-3", issuer="ONE")]
        sole = metrics(*sample(rows), settled=True)["without_best_issuer"]
        self.assertEqual((sole["remaining_completed"], sole["remaining_net_pnl"]), (0, "0"))
        self.assertIsNone(sole["positive_net"])
        for trades, settled in (([], True), (rows[1:], True), (rows, False)):
            review = metrics(*sample(trades), settled=settled)["without_best_issuer"]
            self.assertEqual(review, {"fixed_quantities": True, "removed": None, "remaining_completed": None,
                                      "remaining_net_pnl": None, "positive_net": None})

    def test_chart_checks_purchases_and_after_cost_win_rate(self):
        from stock_pick_lab.horizon_account_metrics import sales_summary
        from stock_pick_lab.order_dashboard import _sales, _slot_panel

        account, entries = sample([sale(0, "A", "4"), sale(6, "B", "-2")])
        results = sales_summary(account.sales)
        self.assertIn("50.00%", _sales(results, "USD"))
        for change in ({"net_win_rate_pct": 100}, {"wins": 2}, {"breakeven": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                _sales(dict(results, **change), "USD")
        names = ("original", "qualified", "affordable")
        matched = metrics(account, entries, settled=True)
        case = {k: {"sales": results, "considered": 2, "complete": True} for k in names}
        case["slot_sales"] = {k: deepcopy(matched) for k in names}
        self.assertIn("Before the first three", _slot_panel(case, "USD"))
        for field in ("purchases", "wins", "reserved"):
            changed = deepcopy(case)
            changed["slot_sales"]["affordable"][field] = 0
            with self.subTest(field=field), self.assertRaises(ValueError):
                _slot_panel(changed, "USD")

    def test_grade_both_targets_and_priors_only_on_funded_sales(self):
        rows = [sale(0, "A", "4"), sale(6, "B", "-.5"), sale(12, "C", "-2")]
        skipped = [(sale(19, "D", "0"), "original_rejection"), (sale(24, "E", "0"), "opening_gap"),
                   (sale(32, "F", "0"), "budget_limit")]
        account, entries = sample(rows, skipped)
        for key, item in entries.items():
            if key[2] in ("B", "C", "F"):
                item["screen_rank"] = 12
        saved = deepcopy(entries)
        result = metrics(account, entries, settled=True)
        self.assertEqual(entries, saved)
        self.assertEqual((result["offers"], result["reserved"], result["purchases"]), (6, 4, 3))
        self.assertEqual((result["completed"], result["wins"], result["sale_rises"]), (3, 1, 2))
        self.assertEqual(result["net_pnl"], "1.5")
        rise, profit = result["sale_rise"], result["profit"]
        self.assertEqual((rise["forecast"]["correct"], rise["prior"]["correct"]), (2, 1))
        self.assertEqual((profit["forecast"]["correct"], profit["prior"]["correct"]), (2, 2))
        self.assertAlmostEqual(rise["forecast"]["brier"], (2 * .3**2 + .7**2) / 3)
        self.assertAlmostEqual(rise["prior"]["brier"], (2 * .52**2 + .48**2) / 3)
        self.assertAlmostEqual(rise["brier_change"], rise["forecast"]["brier"] - rise["prior"]["brier"])
        self.assertAlmostEqual(rise["accuracy_change_pp"], 100 / 3)
        self.assertAlmostEqual(profit["forecast"]["log_loss"], -(math.log(.4) + 2 * math.log(.6)) / 3)
        self.assertAlmostEqual(profit["prior"]["log_loss"], -(math.log(.32) + 2 * math.log(.68)) / 3)
        self.assertEqual(profit["forecast"]["scored"], 3)
        lower = result["below_top_three"]
        self.assertEqual((lower["offers"], lower["completed"], lower["net_pnl"]), (3, 2, "-2.5"))
        self.assertEqual(lower["sale_rise"]["forecast"]["scored"], 2)
        self.assertEqual(lower["profit"]["prior"]["correct"], 2)
        self.assertAlmostEqual(lower["completed_share_pct"], 200 / 3)
        self.assertFalse(result["without_best_listing"]["positive_net"])
        json.dumps(result, allow_nan=False)

    def test_omission_aggregates_all_sales_per_listing_and_preserves_exact_residual(self):
        rows = [sale(0, "Z", "5"), sale(9, "Z", "-1"), sale(20, "A", "4"),
                sale(30, "Z", "-3.999999999999999999999999999999", issuer="NEW")]
        account, forecasts = sample(rows)
        with localcontext(prec=3) as hostile:
            hostile.traps[Inexact] = True
            review = metrics(account, forecasts, settled=True)["without_best_listing"]
        self.assertTrue(review["fixed_quantities"] and review["positive_net"])
        self.assertEqual(review["removed"]["ticker"], "XTEST:A")
        self.assertEqual(review["remaining_completed"], 3)
        self.assertEqual(Decimal(review["remaining_net_pnl"]), Decimal("1e-30"))
        rows[2] = sale(20, "A", "3")
        changed = metrics(*sample(rows), settled=True)["without_best_listing"]
        self.assertEqual(changed["removed"], {"ticker": "XTEST:Z", "issuer": "Z", "completed": 2, "net_pnl": "4"})
        self.assertFalse(changed["positive_net"])

    def test_no_best_listing_no_remainder_and_unfinished_schedule_withhold_check(self):
        for rows in ([], [sale(0, "ONE", "-2")], [sale(0, "ONE", "0")], [sale(0, "ONE", "2")]):
            with self.subTest(rows=len(rows)):
                result = metrics(*sample(rows), settled=True)
                self.assertIsNone(result["without_best_listing"]["positive_net"])
                self.assertIsNone(result["below_top_three"]["profit"]["prior"]["brier"])
                self.assertIsNone(result["below_top_three"]["sale_rise"]["forecast"]["log_loss"])
        account, forecasts = sample([sale(0, "A", "1"), sale(9, "B", "2")])
        self.assertIsNone(metrics(account, forecasts, settled=False)["without_best_listing"]["positive_net"])
        account.stop(account.last, "missing_reservation")
        self.assertIsNone(metrics(account, forecasts)["without_best_listing"]["positive_net"])
        with self.assertRaises(ValueError):
            metrics(account, forecasts, settled=True)

    def test_rounded_display_call_and_impossible_outcome_use_the_exact_probability(self):
        account, entries = sample([sale(0, "A", "-2")])
        frozen = next(iter(entries.values()))["forecast"]
        frozen.update(profit_probability=.5, profit_probability_exact="0.4999999999999999999999999",
                      sale_rise_probability=1, sale_rise_probability_exact="1")
        result = metrics(account, entries)
        self.assertEqual(result["profit"]["forecast"]["correct"], 1)
        self.assertIsNone(result["sale_rise"]["forecast"]["log_loss"])
        self.assertEqual(result["sale_rise"]["forecast"]["impossible_outcomes"], 1)

    def test_abstentions_and_notices_keep_their_places_without_becoming_sales(self):
        notice, absent = sale(0, "A", "0"), sale(0, "B", "0", rank=2)
        account, entries = sample([], [(notice, "issuer_notice"), (absent, "original_rejection")])
        account.notices = {("XTEST:A", "A"): {date.fromisoformat(notice["signal_date"])}}
        for item in entries.values():
            frozen = item["forecast"]
            frozen.update(judgment="abstained", expected_gross=None, feature_id=None,
                          profit_probability=None, sale_rise_probability=None)
            del frozen["profit_probability_exact"], frozen["sale_rise_probability_exact"]
        report = metrics(account, entries, settled=True)
        self.assertEqual((report["offers"], report["completed"]), (2, 0))
        self.assertIsNone(report["profit"]["forecast"]["accuracy_pct"])
        account.notices.clear()
        with self.assertRaises(ValueError):
            metrics(account, entries, settled=True)

    def test_duplicate_reordered_missing_and_conflicting_slots_fail(self):
        account, entries = sample([sale(0, "A", "3"), sale(0, "B", "2", rank=2)])
        first, second = entries
        for key, field, value in ((first, "rank", True), (second, "rank", 1),
                                  (first, "screen_rank", False), (first, "screen_rank", 4),
                                  (first, "screen_rank", 2), (second, "screen_rank", 1)):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                metrics(account, {**entries, key: dict(entries[key], **{field: value})})
        for bad in ({first: entries[first]}, {**entries, (first[0], "XTEST:C", "C"): entries[second]}):
            with self.assertRaises(ValueError):
                metrics(account, bad)
        account.sales[0]["rank"] = 3
        with self.assertRaises(ValueError):
            metrics(account, entries)

    def test_invalid_forecasts_are_rejected_including_a_withheld_offer(self):
        account, entries = sample([sale(0, "A", "3")], [(sale(4, "B", "0"), "original_rejection")])
        first, second = entries
        for key, field, value in ((first, "released_on", "2025-01-01"), (first, "profit_probability_exact", ".9"),
                                  (first, "sale_rise_prior", True), (first, "judgment", "below_half"),
                                  (first, "feature_id", None), (second, "profit_probability_exact", None),
                                  (second, "judgment", "kept"), (second, "horizon_sessions", 90),
                                  (second, "expected_gross", float("nan"))):
            with self.subTest(field=field), self.assertRaises(ValueError):
                bad = deepcopy(entries)
                bad[key]["forecast"][field] = value
                metrics(account, bad)
        account.trail = None
        with self.assertRaises(ValueError):
            metrics(account, entries)

    def test_live_account_lifecycle_counts_a_reservation_an_open_lot_and_one_sale(self):
        view = market(fixture(count=275))
        row = offer(view, 254)
        estimate = freeze_horizons(fictional_models(view.sessions[253]), [row], [row["ticker"]])[0]["swing"]
        row.update(original=estimate["judgment"], expected_gross=estimate["expected_gross"])
        key = str(view.sessions[254]), row["ticker"], row["issuer"]
        entries = {key: {"rank": 1, "screen_rank": 13, "forecast": estimate}}
        account = Account(Decimal(100000), _terms(view, None, 100000), "rank", False, {}, "original", 0, track=True)
        for i in range(254, 270):
            prefix = view.at(i).market(selector="full")
            account.close(prefix)
            if i == 254:
                account.reserve(prefix, [row], view.sessions[255:270], {})
            if i in (254, 255, 269):
                result = metrics(account, entries, settled=i == 269)["below_top_three"]
                self.assertEqual(Decimal(result["open_entry_cost"]) > 0, 254 < i < 269)
                self.assertEqual((result["reserved"], result["purchases"], result["completed"]),
                                 (1, int(i > 254), int(i == 269)))
                if i < 269:
                    with self.assertRaises(ValueError):
                        metrics(account, entries, settled=True)
