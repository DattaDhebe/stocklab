"""Fictional, point-in-time participation in two moving averages."""

import json
import unittest
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, Inexact, localcontext

from stock_pick_lab.arithmetic import research_arithmetic
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.validation import _digest
from tests.test_evidence import fixture


def panel(*venue, count=254, shapes=("fast", "both", "flat")):
    data = fixture(*venue, count=count)
    data.pop("benchmark")
    listing, = data["listings"]
    bars = data["bars"][::2]
    data.update(listings=[], bars=[])
    for n, shape in enumerate(shapes):
        owner = {"ticker": f"{data['exchange']}:{n:03}", "issuer": f"ISSUE{n}"}
        data["listings"].append(dict(listing, **owner))
        for i, row in enumerate(bars):
            # Before the prior session, let fast and slow trends disagree.
            price = {"fast": 90 if i >= count - 51 else 120,
                     "slow": 110 if i >= count - 51 else 80,
                     "both": 90, "flat": 100}[shape]
            if i >= count - 2:
                price = 100 if i == count - 2 else 50
            data["bars"].append(dict(row, **owner, open=price, low=price, high=price, close=price))
    return data


def market(data, day=None):
    end = day or date.fromisoformat(data["sessions"][-1]["date"])
    return Evidence(_Manifest(data), end, None).market(selector="full")


def measure(data):
    from stock_pick_lab.breadth_input import breadth_input
    return breadth_input(market(data))


class PriorBreadthTests(unittest.TestCase):
    def test_four_exchanges_no_index_and_signal_prices_do_not_enter_the_measurement(self):
        from stock_pick_lab.breadth_input import feature

        for profile in (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
                        ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR")):
            with self.subTest(profile=profile):
                data = panel(*profile)
                row = measure(data)
                prior, signal = data["sessions"][-2:]
                self.assertEqual(row["signal_date"], signal["date"])
                self.assertEqual(row["as_of"], prior["date"])
                self.assertEqual(row["cutoff"], datetime.fromisoformat(prior["decision"]).astimezone(UTC).isoformat())
                self.assertEqual(row["input_id"], market(data).at(252).input_id)
                self.assertEqual((row["population"], row["measured"]), (3, 3))
                self.assertEqual((row["above_sma50"], row["above_sma200"]), (2, 1))
                self.assertEqual(row["excluded"], {})
                self.assertEqual(row["gap_pp"], 100 / 3)
                self.assertEqual(row["feature"], 10 / 3)
                self.assertTrue(row["synthetic"])
                with research_arithmetic():
                    precise = Decimal(10) / 3
                with localcontext() as ctx:
                    ctx.prec = 3
                    ctx.traps[Inexact] = True
                    self.assertEqual(feature(json.loads(json.dumps(row, allow_nan=False))), precise)
                    self.assertEqual(measure(data), row)
                for bar in data["bars"]:
                    if bar["date"] == signal["date"]:
                        bar.update(open=180, high=180, low=180, close=180, volume=0)
                self.assertEqual(measure(data), row)

    def test_units_clipping_sign_and_exact_ties(self):
        from stock_pick_lab.breadth_input import feature

        for shapes, gap, value in ((("fast",), 100, 4), (("slow",), -100, -4),
                                   (("both", "flat"), 0, 0), (("slow", "flat", "both", "both"), -25, -2.5),
                                   (("fast", "fast", "flat", "flat", "flat"), 40, 4)):
            with self.subTest(shapes=shapes):
                row = measure(panel(shapes=shapes))
                self.assertEqual(row["gap_pp"], gap)
                self.assertIs(type(row["gap_pp"]), float)
                self.assertIs(type(row["feature"]), float)
                self.assertEqual(feature(row), Decimal(str(value)))
        data = panel(shapes=("flat",))
        data["bars"][-3].update(open=99.99999999999999, close=99.99999999999999, low=99.99999999999999)
        row = measure(data)
        self.assertEqual((row["above_sma50"], row["above_sma200"]), (1, 1))

    def test_previous_local_session_across_weekend_and_year_boundary(self):
        for count, prior, signal in ((257, "2025-12-26", "2025-12-29"), (260, "2025-12-31", "2026-01-01")):
            row = measure(panel("XTKS", "Asia/Tokyo", "JPY", count=count))
            self.assertEqual((row["as_of"], row["signal_date"]), (prior, signal))

    def test_reject_short_empty_or_missing_calendar_and_action_inventory(self):
        from stock_pick_lab.breadth_input import breadth_input

        for data in (panel(count=253), panel(count=1), panel(shapes=())):
            with self.assertRaises(ValueError):
                measure(data)
        data = panel(shapes=("both",))
        first = data["sessions"][0]
        receipt = first.pop("actions_reviewed_at")
        with self.assertRaises(ValueError):
            measure(data)
        first["actions_reviewed_at"] = data["sessions"][-1]["open"]
        with self.assertRaises(ValueError):
            measure(data)
        first.update(actions_reviewed_at=receipt, calendar_known_at=first["open"],
                     calendar_expires_at=first["decision"])
        with self.assertRaises(ValueError):
            measure(data)
        first["calendar_expires_at"] = data["sessions"][1]["open"]
        self.assertEqual(measure(data)["measured"], 1)
        with self.assertRaises(ValueError):
            breadth_input(market(data, date.fromisoformat(data["sessions"][-1]["date"]) + timedelta(days=1)))
        with self.assertRaises(ValueError):
            breadth_input(None)

    def test_missing_exact_observation_never_rolls_to_an_earlier_day(self):
        data = panel(count=260, shapes=("both",))
        data["bars"][-2]["received_at"] = data["sessions"][-1]["open"]
        with self.assertRaises(ValueError):
            measure(data)
        data["bars"][-2]["received_at"] = data["sessions"][-2]["decision"]
        self.assertEqual(measure(data)["measured"], 1)
        data["bars"].pop(-254)
        with self.assertRaises(ValueError):
            measure(data)

    def test_excluded_listings_cannot_change_the_common_denominator(self):
        data = panel(shapes=("fast",) + ("slow",) * 7)
        data["listings"][1]["issuer"] = "ISSUE2"
        data["listings"][3]["eligible"] = False
        data["listings"][4]["from"] = data["sessions"][1]["date"]
        data["bars"][254 * 5]["volume"] = 0
        data["bars"].pop(254 * 6)
        changed = data["listings"][7]
        data["actions"] = [{"ticker": changed["ticker"], "issuer": changed["issuer"], "kind": "split",
                            "ex_date": data["sessions"][20]["date"], "known_at": data["sessions"][20]["open"],
                            "numerator": 2, "denominator": 1}]
        result = measure(data)
        self.assertEqual(result["population"], 8)
        self.assertEqual(result["measured"], 1)
        self.assertEqual(result["gap_pp"], 100)
        self.assertEqual(result["excluded"], {"duplicate_issuer": 2, "listing_ineligible": 1, "short_history": 1,
                                               "inactive_session": 1, "history_gap": 1, "corporate_action": 1})

    def test_signal_day_reports_revisions_and_action_claims_never_rewrite_yesterday(self):
        data = panel()
        before = measure(data)
        prior, signal = data["sessions"][-2:]
        later = signal["open"]
        stock = data["listings"][0]
        terms = {"ticker": stock["ticker"], "issuer": stock["issuer"], "received_at": later,
                 "published_at": prior["close"]}
        data["sentiment"].append(dict(terms, id="delayed", score=-1))
        data["filings"].append(dict(terms, reviewed_at=later, period_end="2025-09-30", period="quarter",
                                    scope="group", currency="USD", basis="local", revenue=240))
        data["actions"].append({"ticker": stock["ticker"], "issuer": stock["issuer"], "known_at": later,
                                "ex_date": prior["date"], "kind": "split", "numerator": 2, "denominator": 1})
        data["bars"].append(dict(data["bars"][252], revision=1, received_at=later, withdrawn=True))
        self.assertEqual(measure(data), before)
        data["bars"][-1]["received_at"] = prior["decision"]
        changed = measure(data)
        self.assertEqual(changed["measured"], 2)
        self.assertNotEqual(changed["digest"], before["digest"])

    def test_bad_or_resigned_shape_counts_and_recomputed_displays_are_rejected(self):
        from stock_pick_lab.breadth_input import feature

        row = measure(panel())
        payload = dict(row)
        self.assertEqual(payload.pop("digest"), _digest(payload))
        for invalid in (None, {}, dict(row, digest="0"*64), dict(row, synthetic=False), dict(row, extra=2)):
            with self.assertRaises(ValueError):
                feature(invalid)
        for update in ({"population": True}, {"measured": 0}, {"above_sma50": 4},
                       {"above_sma200": -1}, {"above_sma50": 2.0}, {"lookback": 252},
                       {"kind": "other"}, {"signal_date": row["as_of"]}, {"as_of": "2025-10-20"},
                       {"signal_date": "invalid"}, {"signal_date": None}, {"cutoff": "2025-12-24T00:00:00Z"},
                       {"exchange": "INVALID.X"}, {"exchange": "INDEX"}, {"timezone": "fake/zone"},
                       {"input_id": "F"*64}, {"calendar_id": "../file"}, {"synthetic": 1},
                       {"excluded": {"history_gap": True}}, {"excluded": {"other": 1}, "population": 4},
                       {"excluded": {"history_gap": 1}}, {"feature": row["feature"] + 1e-10},
                       {"gap_pp": -1}, {"feature": True}):
            candidate = dict(payload, **update)
            with self.subTest(update=update), self.assertRaises(ValueError):
                feature(dict(candidate, digest=_digest(candidate)))
