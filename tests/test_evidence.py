"""Synthetic local calendars and receipt-time assertions."""

import json
import unittest
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from stock_pick_lab.evidence import load_evidence


def fixture(exchange="XNAS", zone="America/New_York", currency="USD", unit_scale=1,
            lot_size=1, count=205):
    start = date(2025, 1, 5)  # exceptional Sunday open
    ticker = exchange + ":007.A"
    data = {
        "version": 1, "source_id": "fictional", "synthetic": True,
        "exchange": exchange, "timezone": zone, "calendar_id": "example",
        "currency": currency, "unit_scale": unit_scale, "lot_size": lot_size,
        "cost_bps": 17, "price_basis": "raw", "benchmark": "INDEX:LOCAL",
        "sessions": [], "actions": [], "bars": [], "filings": [], "sentiment": [],
        "listings": [{"ticker": ticker, "issuer": "CITY", "sector": "utilities",
                      "from": start.isoformat(), "eligible": True,
                      "known_at": "2025-01-01T01:30:00Z"}],
    }
    day = start
    for i in range(count):
        stamp = datetime.combine(day, time(9), ZoneInfo(zone))
        close = stamp + timedelta(hours=7 if i else 3)
        receipt = (close + timedelta(minutes=1)).isoformat()
        data["sessions"].append({
            "date": day.isoformat(), "open": stamp.isoformat(), "close": close.isoformat(),
            "decision": (close + timedelta(minutes=5)).isoformat(), "actions_reviewed_at": receipt,
        })
        price = 100 + i / 10 + i % 2 * .03
        for name, issuer in ((ticker, "CITY"), ("INDEX:LOCAL", "LOCAL")):
            data["bars"].append({
                "date": day.isoformat(), "ticker": name, "issuer": issuer,
                "open": price, "high": price + .3, "low": price - .3,
                "close": price, "volume": 300000, "received_at": receipt,
            })
        day += timedelta(days=1)
        while day.weekday() > 4:
            day += timedelta(days=1)
    return data


class EvidenceTests(unittest.TestCase):
    def test_benchmark_dispute_changes_the_input_identity_without_a_listing_block(self):
        data = fixture(count=3)
        clean = self.load(data)
        index = next(row for row in data["bars"] if row["ticker"] == data["benchmark"])
        index["disputed"] = True
        disputed = self.load(data)
        self.assertNotEqual(clean.input_id, disputed.input_id)
        self.assertEqual(clean.blocked, disputed.blocked)
        self.assertEqual(disputed.counts["unresolved"], 1)
        self.assertNotIn(date.fromisoformat(index["date"]), disputed.market().series[data["benchmark"]])

    def test_visible_dispute_survives_identical_retries_and_later_numeric_revisions(self):
        for profile in (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
                        ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR")):
            with self.subTest(profile=profile):
                data = fixture(*profile)
                original = data["bars"][404]
                key = original["ticker"]
                before = self.load(data, 202)
                clean = self.load(data).input_id
                original["disputed"] = False
                self.assertEqual(self.load(data).input_id, clean)
                # A later revision can change a quote but cannot certify a disputed history.
                dispute = dict(original, disputed=True, revision=1, received_at=data["sessions"][203]["open"])
                correction = dict(original, revision=2, received_at=data["sessions"][204]["open"])
                data["bars"].extend([correction, dispute, dict(dispute)])
                self.assertEqual(self.load(data, 202).input_id, before.input_id)
                for index in (203, 204):
                    gap = self.load(data, index)
                    self.assertIn("price_conflict", gap.blocked[key])
                    self.assertNotIn(before.as_of, gap.market().series[key])
                data["bars"][-1]["withdrawn"] = True
                with self.assertRaisesRegex(ValueError, "dispute"):
                    self.load(data)

    def test_full_history_health_uses_all_reviews_and_active_prices(self):
        data = fixture(count=254)
        del data["sessions"][2]["actions_reviewed_at"]
        market = self.load(data).market(selector="full")
        self.assertFalse(market.health()["history_sufficient"])
        self.assertEqual(market.explain("XNAS:007.A")["history"]["break_reason"], "actions_unknown")
        data["bars"][30]["volume"] = 0
        market = self.load(data).market(selector="full")
        self.assertEqual(market.explain("XNAS:007.A")["history"]["break_reason"], "inactive_session")
        self.assertTrue(self.load(data).market().health()["history_sufficient"])

    def test_issuer_and_market_review_clocks_never_accept_normalized_offsets(self):
        data = fixture(count=1)
        for clock in ("2025-01-05T23:20:00+04:60", "2025-01-05X23:20:00+00:00",
                      "2025-01-05T23:20:00+24:00", "2025-01-05T23:20:00.1250001Z"):
            stamp = "2025-01-04T18:00:00Z"
            for kind, field in (("sentiment", "published_at"), ("filings", "reviewed_at"),
                                ("bars", "received_at")):
                issuer = {"ticker": "XNAS:007.A", "issuer": "CITY", "published_at": stamp}
                item = {**data, "sentiment": [{**issuer, "id": "a", "score": 0,
                                               "received_at": "2025-01-06T18:00:00Z"}],
                        "filings": [{**issuer, "basis": "cash", "scope": "group", "period": "quarter",
                                     "period_end": "2024-12-31", "currency": "USD",
                                     "received_at": stamp, "reviewed_at": stamp}],
                        "bars": [dict(data["bars"][0])]}
                self.load(item)
                item[kind][0][field] = clock
                with self.subTest(kind=kind, clock=clock), self.assertRaises(ValueError):
                    self.load(item)

    def test_withdrawal_and_later_review_preserve_historical_decisions(self):
        data = fixture(count=205)
        before = self.load(data, 202)
        original = data["bars"][404]
        key = original["ticker"]
        withdrawn = dict(original, withdrawn=True, revision=1,
                         received_at=data["sessions"][203]["open"])
        reviewed = dict(original, volume=345678, revision=2,
                        received_at=data["sessions"][204]["open"])
        data["bars"].extend([withdrawn, reviewed])
        self.assertEqual(before.input_id, self.load(data, 202).input_id)
        gap = self.load(data, 203)
        self.assertEqual(gap.counts["unresolved"], 2)
        self.assertIn("price_withdrawn", gap.blocked[key])
        self.assertNotIn(before.as_of, gap.market().series[key])
        final = self.load(data)
        self.assertNotIn(key, final.blocked)
        self.assertEqual(final.market().series[key][before.as_of].volume, 345678)
        self.assertEqual(final.counts["excluded"], 2)
        withdrawn["withdrawn"] = 1
        with self.assertRaises(ValueError):
            self.load(data)

    def test_itemized_charges_are_bound_to_the_input_and_isolated(self):
        data = fixture(count=3)
        del data["cost_bps"]
        rate = {"name": "commission", "bps": 4, "increment": 0.01}
        data["charges"] = {"version": 1, "buy": [rate], "sell": [dict(rate)]}
        base = self.load(data)
        market = base.market()
        self.assertEqual(market.cost_bps, 0)
        self.assertEqual(market.context()["charges"]["buy"][0]["bps"], 4)
        base.health()["charges"]["buy"][0]["bps"] = 19
        market.context()["charges"]["buy"][0]["bps"] = 27
        self.assertEqual(market.charges["buy"][0]["bps"], 4)
        rate["bps"] += 1
        self.assertNotEqual(base.input_id, self.load(data).input_id)
        for key in ("buy_tax_bps", "sell_tax_bps", "cost_bps"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "charges"):
                self.load(dict(data, **{key: 1}))

    def test_review_receipt_must_have_arrived_by_its_own_review_clock(self):
        profiles = [("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
                    ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR")]
        for profile in profiles:
            with self.subTest(profile=profile):
                data = fixture(*profile, count=3)
                prior = self.load(data, 0)
                day = data["sessions"][1]
                opened = datetime.fromisoformat(day["open"]).astimezone(UTC)
                day.update(calendar_known_at=day["open"], calendar_received_at=opened.isoformat(),
                           calendar_expires_at=data["sessions"][2]["open"])
                snapshot = self.load(data)
                self.assertEqual(snapshot.market().at(0).input_id, prior.input_id)
                self.assertTrue(snapshot.calendar_allows_fill(snapshot.sessions[1]))
                self.assertEqual(snapshot.health()["calendar_receipts"], 1)
                day["calendar_received_at"] = (opened - timedelta(microseconds=1)).isoformat()
                self.assertNotEqual(snapshot.input_id, self.load(data).input_id)
                day["calendar_received_at"] = (opened + timedelta(microseconds=1)).isoformat()
                with self.assertRaisesRegex(ValueError, "receipt"):
                    self.load(data)

    def test_late_review_cannot_validate_an_earlier_open_or_expired_history(self):
        data = fixture(count=253)
        day = data["sessions"][2]
        day.update(calendar_known_at=day["close"], calendar_expires_at=data["sessions"][4]["open"])
        snapshot = self.load(data)
        self.assertFalse(snapshot.calendar_allows_fill(snapshot.sessions[2]))
        with self.assertRaisesRegex(ValueError, "actions_unknown"):
            snapshot.market().actions_between("XNAS:007.A", snapshot.sessions[1], snapshot.sessions[2])
        self.assertEqual(snapshot.market(selector="full").screen()["watch_count"], 1)
        # A later replay cannot rescue an expired historical decision in this selector's window.
        day["calendar_expires_at"] = day["decision"]
        replay = self.load(data)
        self.assertEqual(replay.health()["first_invalid_calendar_session"], day["date"])
        self.assertEqual(replay.market().screen()["watch_count"], 1)
        full = replay.market(selector="full")
        self.assertFalse(full.health()["history_sufficient"])
        self.assertIn("calendar_history_gap", full.analyze("XNAS:007.A")["reasons"])

    def test_unavailable_receipt_does_not_change_historical_identity(self):
        data = fixture(count=3)
        first, second, third = data["sessions"]
        first.update(calendar_received_at=second["open"], calendar_known_at=second["close"],
                     calendar_expires_at=third["decision"])
        late = self.load(data, 0)
        self.assertFalse(late.health()["calendar_review_current"])
        self.assertEqual(late.health()["calendar_receipts"], 0)
        first["calendar_received_at"] = second["close"]
        first["calendar_expires_at"] = third["open"]
        self.assertEqual(late.input_id, self.load(data).market().at(0).input_id)
        del first["calendar_known_at"]
        del first["calendar_expires_at"]
        with self.assertRaises(ValueError):
            self.load(data)

    def test_receipt_clock_rejects_nonstandard_separators_and_offsets(self):
        data = fixture(count=1)
        session = data["sessions"][0]
        session.update(calendar_known_at=session["open"], calendar_expires_at=session["decision"])
        for stamp in ("2025-01-01X00:00:00Z", "2025-01-01T00:00:00-00:73",
                      "2025-01-01T00:00:00.0000009Z+00:00", "2025-01-01T00:00:00+24:00"):
            session["calendar_received_at"] = stamp
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                self.load(data)

    def test_time_limited_calendar_and_gap_repair_scope(self):
        data = fixture()
        last = data["sessions"][-1]
        last.update(calendar_known_at=last["open"], calendar_expires_at=last["decision"])
        market = self.load(data).market()
        self.assertIn("calendar_expired", market.analyze("XNAS:007.A")["reasons"])
        self.assertEqual(market.candidates(203)[0]["status"], "WATCH")
        data["bars"].pop(36)
        health = self.load(data).health()
        self.assertEqual(health["first_missing"]["XNAS:007.A"], data["sessions"][18]["date"])
        del last["calendar_expires_at"]
        with self.assertRaises(ValueError):
            self.load(data)

    def test_side_specific_charges_and_unambiguous_offsets(self):
        data = fixture(count=2)
        adjusted = self.load(dict(data, buy_tax_bps=3, sell_tax_bps=12))
        self.assertEqual(adjusted.market().buy_tax_bps, 3)
        self.assertEqual(adjusted.market().sell_tax_bps, 12)
        self.assertNotEqual(adjusted.input_id, self.load(data).input_id)
        for field, value in (("buy_tax_bps", True), ("sell_tax_bps", -1)):
            with self.assertRaises(ValueError):
                self.load({**data, field: value})
        data["sessions"][0]["open"] = "2025-01-05T09:30:00-04:90"
        with self.assertRaises(ValueError):
            self.load(data)

    def load(self, data, index=-1, cutoff=None):
        with TemporaryDirectory() as root:
            path = Path(root, "example.json")
            path.write_text(json.dumps(data), encoding="utf-8")
            day = date.fromisoformat(data["sessions"][index]["date"])
            return load_evidence(path, day, cutoff)

    def test_global_local_clocks_quotes_and_lots(self):
        for profile in [
            ("XNAS", "America/New_York", "USD", 1, 1),
            ("XLON", "Europe/London", "GBP", .01, 1),
            ("XTKS", "Asia/Tokyo", "JPY", 1, 100),
            ("NSE", "Asia/Kolkata", "INR", 1, 1),
            ("XHKG", "Asia/Hong_Kong", "HKD", 1, 200),
        ]:
            with self.subTest(profile=profile):
                data = fixture(*profile)
                data["bars"][-2].update(limit_down=50, limit_up=200)
                evidence = self.load(data)
                market = evidence.market()
                pick = market.screen()["watchlist"][0]
                self.assertEqual(pick["ticker"], profile[0] + ":007.A")
                self.assertEqual(pick["issuer"], "CITY")
                self.assertEqual(pick["lot_size"], profile[-1])
                self.assertEqual(market.unit_scale, profile[3])
                self.assertEqual(market.price_limits[pick["ticker"]][market.as_of], (50, 200))
                self.assertEqual(market.sessions[0].weekday(), 6)
                self.assertEqual(market.cost_bps, 17)
                self.assertTrue(market.synthetic)
                self.assertEqual(evidence.input_id, self.load(data).input_id)
                json.dumps(evidence.health(), allow_nan=False)

    def test_late_correction_does_not_change_prior_decision_or_hash(self):
        data = fixture()
        earlier = self.load(data, -2)
        data["bars"].append(dict(data["bars"][-4], revision=1, close=120.5,
                                 received_at=data["bars"][-2]["received_at"]))
        market = self.load(data).market()
        self.assertEqual(market.at(203).input_id, earlier.input_id)
        self.assertEqual(market.input_digest(earlier.as_of), earlier.market().input_digest(earlier.as_of))
        self.assertEqual(market.candidates(203), earlier.market().candidates(203))
        self.assertEqual(market.series["XNAS:007.A"][market.sessions[-2]].close, 120.5)

    def test_missing_whole_session_and_unknown_actions_prevent_ranking(self):
        data = fixture()
        del data["bars"][-20:-18]
        self.assertIn("history_gap", self.load(data).market().analyze("XNAS:007.A")["reasons"])
        data = fixture()
        del data["sessions"][-1]["actions_reviewed_at"]
        market = self.load(data).market()
        self.assertIn("actions_unknown", market.analyze("XNAS:007.A")["reasons"])
        with self.assertRaisesRegex(ValueError, "actions_unknown"):
            market.actions_between("XNAS:007.A", market.sessions[-2], market.as_of)

    def test_full_window_inventory_and_issuer_exclusions_before_ranking(self):
        data = fixture(count=253)
        data["listings"].append(dict(data["listings"][0], ticker="XNAS:007.B"))
        data["bars"].extend([dict(row, ticker="XNAS:007.B") for row in data["bars"][::2]])
        for policy, expected in (("legacy", 50), ("full", 100)):
            market = self.load(data).market(selector=policy)
            self.assertEqual(market.screen()["watch_count"], 1)
            self.assertEqual(market.analyze("XNAS:007.A")["score"], expected)
            self.assertIn("duplicate_issuer", market.analyze("XNAS:007.B")["reasons"])
        del data["sessions"][0]["actions_reviewed_at"]
        self.assertEqual(self.load(data).market(selector="full").screen()["watch_count"], 0)
        self.assertEqual(self.load(data).market().screen()["watch_count"], 1)

    def test_breadth_counts_only_one_class_even_if_the_other_fails_the_trend_filter(self):
        data = fixture(count=253)
        data["listings"].append(dict(data["listings"][0], ticker="XNAS:007.B"))
        data["bars"].extend([dict(row, ticker="XNAS:007.B", open=100, high=101, low=99, close=100)
                             for row in data["bars"][::2]])
        result = self.load(data).market().overview()
        self.assertEqual(result["regime"]["population"], 1)
        self.assertEqual(result["breadth_at_last_session"]["sma200"]["measured"], 1)
        self.assertEqual(result["watch"], 1)

    def test_sector_clock_and_raw_liquidity_are_separate_from_adjusted_trend(self):
        data = fixture()
        ticker = "XNAS:007.A"
        data["listings"][0]["sector_index"] = "INDEX:POWER"
        data["bars"].extend([dict(row, ticker="INDEX:POWER", issuer="P")
                             for row in data["bars"][1::2]])
        data["actions"] = [
            {"ticker": ticker, "issuer": "CITY", "kind": "dividend", "amount": 2,
             "ex_date": data["sessions"][-3]["date"], "known_at": data["sessions"][-4]["close"]},
            {"ticker": ticker, "issuer": "CITY", "kind": "split", "numerator": 2,
             "denominator": 1, "ex_date": data["sessions"][-2]["date"],
             "known_at": data["sessions"][-3]["close"]},
        ]
        market = self.load(data).market()
        features = market.analyze(ticker)["features"]
        self.assertAlmostEqual(features["relative_strength_63_pct"], 100)
        self.assertAlmostEqual(features["sector_relative_strength_63_pct"], 100)
        self.assertEqual(features["relative_volume"], 1)
        turnover = sum(market.series[ticker][d].close * 300000 for d in market.sessions[-20:]) / 20
        self.assertAlmostEqual(features["mean_traded_value_20_proxy"], turnover)
        del data["bars"][-10]
        revised = self.load(data).market().analyze(ticker)["features"]
        self.assertIsNone(revised["sector_relative_strength_63_pct"])

    def test_missing_current_observation_or_stale_calendar_withholds_watch(self):
        data = fixture()
        evidence = self.load(data)
        with TemporaryDirectory() as root:
            path = Path(root, "stale.json")
            path.write_text(json.dumps(data), encoding="utf-8")
            stale = load_evidence(path, evidence.as_of + timedelta(days=3)).market()
        self.assertEqual(stale.screen()["watch_count"], 0)
        data["bars"][-2]["received_at"] = (evidence.cutoff + timedelta(seconds=1)).isoformat()
        self.assertEqual(self.load(data).market().screen()["watch_count"], 0)
        self.assertFalse(self.load(data).market().health()["latest_session_matches_cutoff"])
        self.assertEqual(self.load(data, cutoff=evidence.cutoff + timedelta(seconds=1))
                         .market().screen()["watch_count"], 1)

    def test_disagreement_duplicate_and_ineligible_listing(self):
        data = fixture()
        data["bars"].append(data["bars"][-4])
        data["bars"].append(dict(data["bars"][-3], close=120.5))
        evidence = self.load(data)
        counts = evidence.health()["rows"]
        self.assertEqual(counts["source"], 412)
        self.assertEqual(counts["accepted"], 409)
        self.assertEqual(counts["duplicates"], 1)
        self.assertEqual(counts["unresolved"], 2)
        self.assertEqual(evidence.market().screen()["watchlist"], [])
        data = fixture()
        data["listings"][0]["eligible"] = False
        self.assertIn("listing_ineligible", self.load(data).market().analyze("XNAS:007.A")["reasons"])

    def test_listing_not_known_or_disagrees_with_observation(self):
        data = fixture()
        data["listings"][0]["known_at"] = data["sessions"][-1]["decision"]
        market = self.load(data).market()
        self.assertEqual(market.candidates(203)[0]["status"], "NO_TRADE")
        self.assertEqual(market.candidates(204)[0]["status"], "WATCH")
        data["bars"][-2]["issuer"] = "DIFFERENT"
        self.assertEqual(self.load(data).market().screen()["watchlist"], [])

    def test_exact_ties_survive_split_and_cash_adjustments(self):
        for action in [{"kind": "split", "numerator": 3, "denominator": 1},
                       {"kind": "dividend", "amount": .2}]:
            with self.subTest(kind=action["kind"]):
                data = fixture(count=2)
                first, second = data["sessions"]
                key = "XNAS:007.A"
                data["actions"] = [dict(action, ticker=key, issuer="CITY", ex_date=second["date"],
                                        known_at=first["decision"])]
                for bar, price in ((data["bars"][0], .3), (data["bars"][2], .1)):
                    bar.update(open=price, high=price, low=price, close=price)
                market = self.load(data).market()
                earlier, later = market.sessions
                self.assertEqual(market.signal_series(0)[key][earlier].close, .3)
                self.assertEqual(market.series[key][earlier].close, .3)
                history = market.signal_series(1)[key]
                self.assertEqual(history[earlier].close, history[later].close)
                self.assertEqual(history[earlier].high, .1)
                self.assertEqual(history[earlier].low, .1)

    def test_raw_execution_and_adjusted_split_dividend_separate(self):
        data = fixture(count=4)
        stock = "XNAS:007.A"
        first, split, dividend, last = data["sessions"]
        data["actions"] = [
            {"ticker": stock, "issuer": "CITY", "kind": "split", "ex_date": split["date"],
             "numerator": 2, "denominator": 1, "known_at": first["decision"]},
            {"ticker": stock, "issuer": "CITY", "kind": "dividend", "ex_date": dividend["date"],
             "amount": 2, "known_at": split["decision"], "pay_date": last["date"],
             "settled_at": last["close"]},
        ]
        market = self.load(data).market()
        a, b, c, d = market.sessions
        self.assertEqual(market.series[stock][a].close, 100)
        self.assertEqual(market.signal_series(0)[stock][a].close, 100)
        self.assertEqual(market.signal_series(1)[stock][a].close, 50)
        self.assertEqual(market.signal_series(1)[stock][a].volume, 600000)
        self.assertAlmostEqual(market.signal_series(2)[stock][b].close,
                               market.series[stock][b].close - 2)
        early = self.load(data, 2).market()
        self.assertFalse(early.actions_between(stock, b, c)[0]["settled"])
        self.assertFalse(market.actions_between(stock, b, c, as_of=c)[0]["settled"])
        self.assertTrue(market.actions_between(stock, b, d)[0]["settled"])
        data["actions"][1].pop("settled_at")
        data["actions"][1].pop("pay_date")
        self.assertEqual(early.input_digest(c), self.load(data, 2).input_id)
        data["actions"][1]["pay_date"] = last["date"]
        data["actions"][1]["settled_at"] = dividend["close"]
        with self.assertRaises(ValueError):
            self.load(data)

    def test_later_unreviewed_event_does_not_contaminate_a_completed_period(self):
        data = fixture(count=3)
        third = data["sessions"][-1]
        ticker = "XNAS:007.A"
        data["actions"] = [{"ticker": ticker, "issuer": "CITY", "kind": "split",
                            "numerator": 2, "denominator": 1, "ex_date": third["date"],
                            "known_at": third["decision"]}]
        market = self.load(data).market()
        a, b, c = market.sessions
        self.assertEqual(market.actions_between(ticker, a, b), [])
        with self.assertRaisesRegex(ValueError, "actions_unknown"):
            market.actions_between(ticker, b, c)

    def test_announcement_excludes_future_ex_date_even_when_known_today(self):
        data = fixture()
        saved = self.load(data, -2)
        data["actions"] = [{"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "split",
                            "numerator": 3, "denominator": 2,
                            "ex_date": data["sessions"][-1]["date"],
                            "known_at": data["sessions"][-4]["decision"]}]
        market = self.load(data).market()
        self.assertEqual(saved.input_id, market.input_digest(saved.as_of))
        self.assertEqual(saved.market().screen(), market.at(203).market().screen())
        self.assertEqual(saved.market().signal_series(203), market.signal_series(203))
        self.assertFalse(market.at(203).actions)
        self.assertTrue(market.evidence.actions)
        data["actions"][0]["ex_date"] = "2026-03-02"
        self.assertEqual(saved.input_id, self.load(data, -2).input_id)

    def test_reject_an_impossible_local_clock_or_duplicate_session(self):
        data = fixture(count=1)
        session = data["sessions"][0]
        data["sessions"].append(session)
        with self.assertRaises(ValueError):
            self.load(data)
        data["sessions"].pop()
        session["open"] = "2025-01-05T09:00:00-04:00"
        with self.assertRaises(ValueError):
            self.load(data)
        session["open"] = "2025-01-05T14:00:00Z"
        self.assertEqual(self.load(data).counts["accepted"], 2)
        with self.assertRaises(ValueError):
            self.load(data, cutoff=datetime.fromisoformat(session["open"]))

    def test_filing_review_and_news_receipt_delays(self):
        data = fixture(count=2)
        first, last = data["sessions"]
        identity = {"ticker": "XNAS:007.A", "issuer": "CITY", "published_at": first["close"]}
        data["filings"] = [dict(identity, received_at=first["decision"], reviewed_at=last["close"],
                                period_end="2024-12-31", period="annual", currency="USD",
                                scope="group", basis="A", revenue=100, net_profit=5,
                                total_debt=15, total_equity=30, cash_and_equivalents=3,
                                operating_cash_flow=8)]
        data["filings"].append(dict(data["filings"][0], period_end="2023-12-31",
                                    revenue=80, net_profit=-10))
        item = dict(identity, id="event1", received_at=last["close"], score=-.3)
        data["sentiment"] = [item, item]
        market = self.load(data).market()
        prior = market.candidates(0)[0]["facts"]
        self.assertIsNone(prior["filing"])
        self.assertIsNone(prior["sentiment_7d"])
        facts = market.candidates(1)[0]["facts"]
        self.assertEqual(facts["filing"]["net_profit_margin"], .05)
        self.assertEqual(facts["filing"]["cash_conversion"], 1.6)
        self.assertEqual(facts["filing"]["debt_to_equity"], .5)
        self.assertEqual(facts["filing"]["net_debt_to_equity"], .4)
        self.assertEqual(facts["filing"]["revenue_growth_yoy"], .25)
        self.assertEqual(facts["filing"]["net_profit_change_yoy"], 1.5)
        self.assertEqual(facts["sentiment_7d"]["count"], 1)
        self.assertEqual(facts["sentiment_7d"]["mean"], -.3)
        data["filings"][1]["basis"] = "B"
        latest = self.load(data).facts["XNAS:007.A"]["filing"]
        self.assertIsNone(latest["revenue_growth_yoy"])
        data["filings"].append(dict(data["filings"][0], revenue=101))
        self.assertIsNone(self.load(data).facts["XNAS:007.A"]["filing"])

    def test_malformed_metadata_and_clocks(self):
        for change in [
            {"price_basis": "unknown"}, {"lot_size": False}, {"unit_scale": 0},
            {"timezone": "Unknown/Atlantis"}, {"version": True}, {"cost_bps": -1},
            {"source_id": "folder/prices.csv"}, {"calendar_id": "C:calendar"},
            {"timezone": "../localtime"},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.load({**fixture(count=1), **change})
        for change in [
            {"ticker": "XLON:007.A"}, {"received_at": "2025-01-05T17:00:00"},
            {"received_at": "2025-01-05T00:00:00Z"}, {"volume": 1.2},
            {"high": 0}, {"limit_up": 20, "limit_down": 10},
            {"currency": "JPY"}, {"unit_scale": .01}, {"volume": 1e16},
        ]:
            data = fixture(count=1)
            data["bars"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.load(data)
