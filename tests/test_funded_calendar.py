"""Exchange-local closing equity and realized sales on the same funded path."""

import unittest
from decimal import Decimal

from tests.test_evidence import fixture
from tests.test_horizon_funding import compare, market, offer


class FundedCalendarTests(unittest.TestCase):
    def test_purchase_and_sale_in_different_years_across_local_markets(self):
        for profile in (("XNAS", "America/New_York", "USD", 1, 1), ("NSE", "Asia/Kolkata", "INR", 1, 1),
                        ("XLON", "Europe/London", "GBP", .01, 1), ("XTKS", "Asia/Tokyo", "JPY", 1, 10)):
            data = fixture(*profile, count=270)
            view = market(data)
            row = dict(offer(view, 252), refit="kept")
            report = compare(view, {252: [row]}, recover_sales=True)
            self.assertEqual(report["currency"], profile[2])
            for case in report["scenarios"]:
                with self.subTest(venue=profile[0], costs=case["costs"]):
                    book = case["original"]
                    self.assertIn("calendar", book)
                    calendar = book["calendar"]
                    self.assertEqual(calendar, case["confirmed"]["calendar"])
                    self.assertEqual(calendar, case["refit"]["calendar"])
                    self.assertTrue(calendar["complete"])
                    dec, jan = calendar["years"]
                    self.assertEqual([(y["year"], y["first_close"], y["last_close"], y["closes"]) for y in (dec, jan)],
                                     [(2025, "2025-12-23", "2025-12-31", 7), (2026, "2026-01-01", "2026-01-13", 9)])
                    self.assertEqual((dec["open_positions"], jan["open_positions"], jan["carried_sales"]), (1, 0, 1))
                    self.assertEqual((dec["completed"], dec["wins"], dec["charges"], dec["net_pnl"]), (0, 0, 0, 0))
                    self.assertEqual((jan["completed"], jan["sale_rises"], jan["wins"]), (1, 1, 1))
                    # An independent calculation from the auction prices, units and confirmed share count.
                    shares = book["last_events"][1]["quantity"]
                    units = shares * Decimal(str(profile[3]))
                    multiple = 1 if case["costs"] == "normal" else 2
                    slip, fee = Decimal(".0005") * multiple, Decimal(".00085") * multiple
                    buy = Decimal("125.33") * units * (1 + slip)
                    sell = Decimal("126.73") * units * (1 - slip)
                    charges = (buy + sell) * fee
                    carried = Decimal("125.8") * units - buy * (1 + fee)
                    net = sell - buy - charges
                    self.assertEqual(dec["opening_equity"], 100000)
                    self.assertAlmostEqual(dec["open_pnl_change"], float(carried))
                    self.assertAlmostEqual(dec["equity_change"], float(carried))
                    self.assertEqual(jan["opening_equity"], dec["closing_equity"])
                    self.assertAlmostEqual(jan["opening_equity"], float(100000 + carried))
                    self.assertAlmostEqual(jan["charges"], float(charges))
                    self.assertAlmostEqual(jan["net_pnl"], float(net))
                    self.assertAlmostEqual(jan["open_pnl_change"], -float(carried))
                    self.assertAlmostEqual(jan["equity_change"], float(net - carried))
                    self.assertAlmostEqual(jan["return_pct"], float(100 * (net - carried) / (100000 + carried)))
                    self.assertEqual(jan["closing_equity"], book["ending_cash"])
                    self.assertAlmostEqual((1 + dec["return_pct"] / 100) * (1 + jan["return_pct"] / 100),
                                           1 + book["return_pct"] / 100)

    def test_signal_before_new_year_does_not_count_as_a_carried_purchase(self):
        view = market(fixture(count=275))
        for case in compare(view, {258: [offer(view, 258)]}, detail=0)["scenarios"]:
            dec, jan = case["original"]["calendar"]["years"]
            self.assertEqual((dec["closes"], dec["open_positions"], dec["equity_change"]), (1, 0, 0))
            self.assertEqual((jan["completed"], jan["carried_sales"]), (1, 0))

    def test_split_accounts_begin_with_fresh_cash_even_when_their_valuations_overlap(self):
        view = market(fixture(count=270))
        batches = {i: [offer(view, i)] for i in (252, 253)}
        continuous = compare(view, batches)["scenarios"]
        split = compare(view, batches, split_on=view.sessions[253])["scenarios"]
        for case in continuous:
            earlier, later = [s for s in split if s["costs"] == case["costs"]]
            self.assertLess(later["first_signal"], earlier["due"])
            for run in (case, earlier, later):
                account = run["original"]
                dec, jan = account["calendar"]["years"]
                self.assertEqual((dec["first_close"], dec["opening_equity"]), (run["first_signal"], 100000))
                self.assertEqual((jan["last_close"], jan["closing_equity"]), (run["due"], account["ending_cash"]))
                self.assertEqual((dec["completed"], jan["completed"]), (0, 1))
            self.assertEqual(case["original"]["reasons"], {"duplicate_ticker": 1})

    def test_drawdown_in_january_keeps_the_december_peak(self):
        data = fixture(count=270)
        data["bars"][2 * 256].update(close=127.2, high=127.5)
        data["bars"][2 * 258].update(close=125, low=124.7)
        data["bars"][2 * 259].update(open=124, close=124, low=123.6)
        view = market(data)
        for case in compare(view, {252: [offer(view, 252)]})["scenarios"]:
            book = case["original"]
            dec, jan = book["calendar"]["years"]
            entry = book["last_events"][1]
            peak = 100000 - entry["debit"] + 127.2 * entry["quantity"]
            self.assertAlmostEqual(dec["max_drawdown_pct"], 100 * 2.2 * entry["quantity"] / peak)
            self.assertAlmostEqual(jan["max_drawdown_pct"], 100 * 3.2 * entry["quantity"] / peak)
            self.assertEqual(jan["max_drawdown_pct"], book["max_drawdown_pct"])

    def test_split_and_settled_dividend_enter_the_mark_and_final_net_once(self):
        data = fixture(count=270)
        dates = data["sessions"]
        who = {"ticker": data["listings"][0]["ticker"], "issuer": "CITY"}
        data["actions"] = [
            dict(who, kind="split", numerator=2, denominator=1, known_at=dates[253]["decision"],
                 ex_date=dates[254]["date"]),
            dict(who, kind="dividend", amount=4, known_at=dates[254]["decision"], ex_date=dates[255]["date"],
                 pay_date=dates[255]["date"], settled_at=dates[255]["close"]),
        ]
        for i, bar in enumerate(data["bars"][2 * 254::2], 254):
            for key in ("open", "high", "low", "close"):
                bar[key] = bar[key] / 2 - (4 if i >= 255 else 0)
        view = market(data)
        for case in compare(view, {252: [offer(view, 252)]})["scenarios"]:
            account = case["original"]
            dec, jan = account["calendar"]["years"]
            _, entry, sale = account["last_events"]
            mark = 2 * entry["quantity"] * (data["bars"][2 * 258]["close"] + 4) - entry["debit"]
            self.assertAlmostEqual(dec["equity_change"], mark)
            self.assertAlmostEqual(jan["equity_change"], sale["net_pnl"] - mark)
            self.assertEqual((jan["completed"], jan["sale_rises"], jan["wins"]), (1, 0, 1))
            self.assertEqual(jan["net_pnl"], account["sales"]["net_pnl"])

    def test_withdrawal_keeps_the_preceding_mark_and_other_accounts_keep_valuing(self):
        data = fixture(count=270)
        row = dict(offer(market(data), 252), score="below_half")
        pending = compare(market(data, 258), {252: [row]})["scenarios"]
        data["bars"].append(dict(data["bars"][2 * 259], withdrawn=True, revision=1,
                                 received_at=data["sessions"][259]["decision"]))
        halted = compare(market(data), {252: [row]})["scenarios"]
        for before, after in zip(pending, halted, strict=True):
            self.assertEqual(after["original"]["halt"]["reason"], "missing_session")
            calendar = after["original"]["calendar"]
            self.assertEqual(before["original"]["calendar"], calendar)
            self.assertFalse(calendar["complete"])
            dec, = calendar["years"]
            self.assertEqual((dec["last_close"], dec["open_positions"], dec["completed"]), ("2025-12-31", 1, 0))
            self.assertEqual(dec["closing_equity"], after["original"]["last_equity"])
            self.assertIsNone(calendar["best_quarter"])
            self.assertIsNone(calendar["net_without_best_quarter"])
            idle = after["confirmed"]["calendar"]
            self.assertTrue(idle["complete"])
            self.assertEqual((idle["selling_years"], idle["profitable_years"]), (0, 0))
            self.assertIsNone(idle["best_quarter"])
            self.assertEqual([y["closes"] for y in idle["years"]], [7, 9])
            self.assertTrue(all(y["return_pct"] == y["max_drawdown_pct"] == 0 for y in idle["years"]))

    def test_no_valuation_for_missing_costs(self):
        data = fixture(count=270)
        del data["cost_bps"]
        view = market(data)
        for case in compare(view, {252: [offer(view, 252)]})["scenarios"]:
            calendar = case["original"]["calendar"]
            self.assertFalse(calendar["complete"])
            self.assertEqual(calendar["years"], [])

    def test_best_quarter_uses_all_realized_sales_and_never_extrapolates_a_prefix(self):
        data = fixture(count=340)
        data["bars"][2 * 336].update(close=132.5, low=132.2)
        view = market(data)
        batches = {i: [offer(view, i)] for i in (252, 270, 321)}
        full = compare(view, batches)["scenarios"]
        partial = compare(market(data, 325), batches)["scenarios"]
        for settled, pending in zip(full, partial, strict=True):
            account = settled["original"]
            calendar = account["calendar"]
            first, second, loss = [e["net_pnl"] for e in account["last_events"] if "net_pnl" in e]
            self.assertLess(loss, 0)
            best = calendar["best_quarter"]
            self.assertEqual((best["quarter"], best["completed"]), ("2026-Q1", 2))
            self.assertAlmostEqual(best["net_pnl"], first + second)
            self.assertAlmostEqual(calendar["net_without_best_quarter"], loss)
            self.assertEqual((calendar["selling_years"], calendar["profitable_years"]), (1, 1))
            prefix = pending["original"]["calendar"]
            self.assertFalse(prefix["complete"])
            self.assertEqual(prefix["years"][-1]["completed"], 2)
            self.assertIsNone(prefix["best_quarter"])
            self.assertIsNone(prefix["net_without_best_quarter"])

    def test_price_rise_with_a_net_loss_cannot_supply_a_best_positive_quarter(self):
        data = fixture(count=270)
        data["bars"][2 * 267].update(close=125.55, low=125.4)
        view = market(data)
        account = compare(view, {252: [offer(view, 252)]})["scenarios"][0]["original"]
        self.assertLess(account["sales"]["net_pnl"], 0)
        self.assertEqual(account["sales"]["sale_rises"], 1)
        calendar = account["calendar"]
        self.assertTrue(calendar["complete"])
        self.assertEqual((calendar["selling_years"], calendar["profitable_years"]), (1, 0))
        self.assertIsNone(calendar["best_quarter"])
