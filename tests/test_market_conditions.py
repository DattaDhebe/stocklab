"""Two independent index series and a preselection universe on fictional calendars."""

import json
import math
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.collection import extend_evidence
from stock_pick_lab.evidence import Evidence, _Manifest
from tests.test_evidence import fixture


def dual(*venue, count=254):
    data = fixture(*venue, count=count)
    data["market_index"] = "INDEX:002.A"
    for bar in data["bars"][1::2]:
        data["bars"].append(dict(bar, ticker=data["market_index"], issuer="SECOND", volume=0))
    return data


def _quotes(data, ticker):
    return [b for b in data["bars"] if b["ticker"] == ticker]


def _price(bar, value):
    bar.update(open=value, low=value, high=value, close=value)


def _view(data, cutoff=None):
    end = date.fromisoformat(data["sessions"][-1]["date"])
    return Evidence(_Manifest(data), end, cutoff).market()


def inspect(data, *, index=252, cutoff=None):
    from stock_pick_lab.market_conditions import market_conditions

    return market_conditions(_view(data, cutoff), index)


def _stock(data, label, issuer, closing):
    key = f"{data['exchange']}:{label}"
    original = data["listings"][0]
    data["listings"].append(dict(original, ticker=key, issuer=issuer))
    for i, bar in enumerate(_quotes(data, original["ticker"])):
        copy = dict(bar, ticker=key, issuer=issuer)
        _price(copy, closing(i))
        data["bars"].append(copy)


class EvidenceTests(unittest.TestCase):
    def test_legacy_digest_and_absence_do_not_enable_a_market_rule(self):
        old = fixture(count=3)
        prefix = _view(old).evidence
        self.assertNotIn("market_index", prefix._source.profile)
        self.assertEqual(prefix.input_id, _view(json.loads(json.dumps(old))).evidence.input_id)
        self.assertNotIn("market_index", prefix.health())
        data = fixture(count=253)
        first = inspect(data)
        self.assertEqual(first["status"], "unavailable")
        self.assertEqual(first["reasons"], ["market_index_missing"])
        self.assertIsNone(first["indices"]["market_index"]["ticker"])
        del data["benchmark"]
        data["bars"] = data["bars"][::2]
        both = inspect(data)
        self.assertEqual(set(both["reasons"]), {"market_index_missing", "benchmark_missing"})

    def test_only_a_canonical_separate_index_is_an_accepted_profile(self):
        data = dual(count=3)
        self.assertEqual(_view(data).evidence.health()["market_index"], "INDEX:002.A")
        for value in ("INDEX:LOCAL", "index:local", "index:002.a", "XNAS:A", "INDEX:", "INDEX:ABC:D",
                      None, [], True, 2):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _view(dict(data, market_index=value))
        bad = dict(data["bars"][-1], ticker="INDEX:OTHER")
        with self.assertRaises(ValueError):
            _view(dict(data, bars=data["bars"] + [bad]))

    def test_import_retries_missing_secondary_index_and_earlier_receipt_guards(self):
        data = dual(count=4)
        missing = data["bars"].pop(-2)
        last = data["sessions"][-1]["date"]
        history = dict(data, sessions=data["sessions"][:-1], bars=[b for b in data["bars"] if b["date"] != last])
        with TemporaryDirectory() as folder:
            base, delta, output = (Path(folder) / name for name in ("base", "batch", "new"))
            base.write_text(json.dumps(history))
            delta.write_text(json.dumps(data))
            report = extend_evidence(base, delta, output)
            self.assertEqual(report["added"], 4)
            self.assertEqual(report["gaps"], {data["market_index"]: [
                {"first": missing["date"], "last": missing["date"], "sessions": 1}]})
            self.assertEqual(extend_evidence(base, delta, output)["added"], 0)
            delta.write_text(json.dumps(dict(data, market_index="INDEX:NEW")))
            with self.assertRaisesRegex(ValueError, "profile"):
                extend_evidence(base, delta, output)
            delta.write_text(json.dumps(dict(data, bars=data["bars"] + [missing])))
            with self.assertRaisesRegex(ValueError, "earlier decision"):
                extend_evidence(base, delta, output)


class MarketConditionTests(unittest.TestCase):
    def test_reproduces_index_means_and_population_log_volatility_in_four_markets(self):
        for venue in (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
                      ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR")):
            data = dual(*venue)
            second = _quotes(data, data["market_index"])
            for i, bar in enumerate(second):
                _price(bar, 500 + i * 2 + i % 3)
            with self.subTest(venue=venue):
                report = inspect(data)
                self.assertEqual(report["as_of"], data["sessions"][252]["date"])
                self.assertEqual(report["exchange"], venue[0])
                self.assertEqual(report["status"], "allowed")
                self.assertFalse(report["reasons"] or report["trading_authority"])
                self.assertEqual(len(report["digest"]), 64)
                self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
                for key in ("benchmark", "market_index"):
                    values = [b["close"] for b in _quotes(data, data[key])[:253]]
                    check = report["indices"][key]
                    self.assertEqual(check["ticker"], data[key])
                    self.assertEqual(check["sessions"], 253)
                    self.assertEqual(check["close"], values[-1])
                    for n in (50, 200):
                        self.assertAlmostEqual(check[f"sma{n}"], sum(values[-n:]) / n)
                        self.assertTrue(check[f"above_sma{n}"])
                    returns = [math.log(values[i]) - math.log(values[i-1]) for i in range(-20, 0)]
                    mean = sum(returns) / 20
                    sigma = math.sqrt(sum((value - mean) ** 2 for value in returns) / 20)
                    self.assertAlmostEqual(check["log_volatility_20_pct"], sigma * 100)

    def test_weak_index_and_breadth_reasons_accumulate_even_with_missing_evidence(self):
        data = dual(count=253)
        for row in data["bars"]:
            _price(row, 100)
        _price(_quotes(data, data["market_index"])[-1], 75)
        report = inspect(data)
        self.assertEqual(report["status"], "refused")
        self.assertCountEqual(report["reasons"], [
            "benchmark_not_above_sma50", "market_index_not_above_sma50",
            "benchmark_not_above_sma200", "market_index_not_above_sma200",
            "market_index_high_volatility", "breadth_below_half_sma50", "breadth_below_half_sma200"])
        data["bars"].pop(1)
        gap = inspect(data)
        self.assertEqual(gap["status"], "unavailable")
        self.assertIn("benchmark_gap", gap["reasons"])
        self.assertIn("market_index_high_volatility", gap["reasons"])
        self.assertIn("breadth_below_half_sma50", gap["reasons"])
        self.assertIsNone(gap["indices"]["benchmark"]["sma50"])

    def test_mean_ties_and_volatility_bands_use_the_supplied_decimal_quotes(self):
        data = dual(count=253)
        for bar in data["bars"]:
            _price(bar, 100)
        for ticker in (data["benchmark"], data["market_index"], data["listings"][0]["ticker"]):
            _price(_quotes(data, ticker)[-2], 99.99999999999999)
        # Both displayed means round to the final close. The actual means are smaller.
        self.assertEqual(inspect(data)["status"], "allowed")

        # Twenty alternating log moves have population deviation exactly log(high/low).
        # Float division alone puts the first two ratios on the wrong side of a cutoff.
        for low, high, reason in ((.01, .01015113064615719, "market_index_elevated_volatility"),
                                  (.03, .030606040200802674, "market_index_elevated_volatility"),
                                  (.01, .010151130646157188, None)):
            for i, bar in enumerate(_quotes(data, data["market_index"])):
                _price(bar, high if i % 2 == 0 else low)
            with self.subTest(high=high):
                report = inspect(data)
                self.assertEqual(report["reasons"], [reason] if reason else [])
                self.assertEqual(report["status"], "refused" if reason else "allowed")

    def test_no_stale_index_or_truncated_history_even_outside_the_moving_averages(self):
        data = dual()
        short = inspect(data, index=251)
        self.assertEqual(short["status"], "unavailable")
        self.assertIn("insufficient_sessions", short["reasons"])
        first = data["bars"].pop(-254)
        gap = inspect(data)
        self.assertEqual(gap["indices"]["market_index"]["first_missing"], first["date"])
        self.assertEqual(gap["status"], "unavailable")
        self.assertEqual(inspect(data, index=253)["status"], "allowed")
        latest = data["bars"].pop()
        gap = inspect(data, index=253)
        self.assertEqual(gap["status"], "unavailable")
        self.assertEqual(gap["indices"]["market_index"]["first_missing"], latest["date"])

    def test_breadth_uses_all_eligible_histories_before_ranking_and_includes_half(self):
        data = dual()
        _stock(data, "FLAT", "OTHER", lambda _: 25)
        report = inspect(data)
        self.assertEqual(report["status"], "allowed")
        self.assertEqual(report["breadth"]["measured"], 2)
        for n in (50, 200):
            self.assertEqual(report["breadth"][f"above_sma{n}"], 1)
            self.assertEqual(report["breadth"][f"sma{n}_pct"], 50)
        _stock(data, "SLOW", "SLOW", lambda i: 100 if i < 252 else 90)
        self.assertEqual(inspect(data)["status"], "refused")
        _stock(data, "OTHER", "OTHER", lambda _: 20)
        self.assertEqual(inspect(data)["breadth"]["excluded"], {"duplicate_issuer": 2})
        self.assertEqual(inspect(data)["status"], "allowed")

    def test_only_full_active_action_free_histories_count(self):
        data = dual()
        _stock(data, "NEW", "IPO", lambda i: 200 - i / 10)
        data["listings"][-1]["from"] = data["sessions"][1]["date"]
        _stock(data, "IDLE", "IDLE", lambda i: 200 - i / 10)
        _quotes(data, "XNAS:IDLE")[0]["volume"] = 0
        split = {"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "split", "numerator": 2, "denominator": 1,
                 "ex_date": data["sessions"][0]["date"], "known_at": data["sessions"][0]["open"]}
        data["actions"] = [split]
        report = inspect(data)
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(report["breadth"]["measured"], 0)
        self.assertEqual(report["breadth"]["excluded"], {"corporate_action": 1, "inactive_session": 1,
                                                         "short_history": 1})
        self.assertIsNone(report["breadth"]["sma50_pct"])
        self.assertEqual(inspect(data, index=253)["breadth"]["measured"], 3)

    def test_action_receipt_and_calendar_limits_apply_on_the_earliest_day(self):
        data = dual()
        session = data["sessions"][0]
        del session["actions_reviewed_at"]
        first = inspect(data)
        self.assertEqual(first["status"], "unavailable")
        self.assertEqual(first["breadth"]["excluded"], {"actions_unknown": 1})
        self.assertEqual(inspect(data, index=253)["status"], "allowed")
        session.update(actions_reviewed_at=session["close"], calendar_known_at=session["open"],
                       calendar_expires_at=session["decision"])
        result = inspect(data)
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("calendar_unavailable", result["reasons"])
        self.assertEqual(inspect(data, index=253)["status"], "allowed")

    def test_historical_views_hide_later_corrections_and_future_prices(self):
        data = dual()
        original = inspect(data)
        row = _quotes(data, data["market_index"])[252]
        correction = dict(row, received_at=data["sessions"][253]["open"], revision=1, withdrawn=True)
        data["bars"].append(correction)
        _price(_quotes(data, data["benchmark"])[253], 20)
        self.assertEqual(original, inspect(data))
        current = inspect(data, index=253)
        self.assertEqual(current["status"], "unavailable")
        self.assertIn("market_index_gap", current["reasons"])
        self.assertIn("benchmark_high_volatility", current["reasons"])
        correction.update(received_at=data["sessions"][252]["decision"])
        changed = inspect(data)
        self.assertNotEqual(original["digest"], changed["digest"])
        self.assertEqual(changed["status"], "unavailable")

    def test_updated_metadata_never_grants_late_price_or_action_access(self):
        data = dual(count=253)
        last = data["sessions"][-1]
        cutoff = datetime.fromisoformat(last["decision"])
        late = cutoff + timedelta(seconds=1)
        row = _quotes(data, data["market_index"])[-1]
        row.update(received_at=late.isoformat())
        self.assertEqual(inspect(data, cutoff=late), inspect(data))
        self.assertEqual(inspect(data, cutoff=late)["status"], "unavailable")
        row.update(received_at=cutoff.isoformat())
        self.assertEqual(inspect(data, cutoff=late)["status"], "allowed")
        self.assertEqual(inspect(data, cutoff=cutoff - timedelta(seconds=1))["status"], "unavailable")

    def test_conflicting_index_owners_and_prices_cannot_be_resolved_by_row_order(self):
        data = dual(count=253)
        damaged = _quotes(data, data["benchmark"])[100]
        conflicting = dict(damaged, high=500, close=500)
        data["bars"].append(conflicting)
        self.assertEqual(inspect(data)["status"], "unavailable")
        data["bars"].reverse()
        self.assertEqual(inspect(data)["status"], "unavailable")
        data["bars"].remove(conflicting)
        damaged["issuer"] = "OTHER"
        result = inspect(data)
        self.assertEqual(result["indices"]["benchmark"]["sessions"], 0)
        self.assertEqual(result["status"], "unavailable")

    def test_only_daily_dated_session_positions_are_accepted(self):
        from stock_pick_lab.market_conditions import market_conditions

        market = _view(dual(count=3))
        for key in (-1, 3, True, "0", 0.0):
            with self.subTest(index=key), self.assertRaises(ValueError):
                market_conditions(market, key)
        with self.assertRaises(ValueError):
            market_conditions({}, 0)
