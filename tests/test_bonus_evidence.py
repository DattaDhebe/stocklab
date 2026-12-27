"""Dated unit changes on fictional venues, with no share delivery or cash receipt."""

import json
import unittest
from copy import deepcopy
from datetime import date
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.collection import extend_evidence
from stock_pick_lab.evidence import Evidence, _Manifest, load_evidence
from tests.test_evidence import fixture
from tests.test_reaction_prices import observe, prices


def bonus(data, index, n=1, d=1, **changes):
    sessions = data["sessions"]
    return {"ticker": data["listings"][0]["ticker"], "issuer": "CITY", "kind": "bonus",
            "ex_date": sessions[index]["date"], "known_at": sessions[index - 1]["decision"],
            "numerator": n, "denominator": d, **changes}


def view(data, index=-1):
    return Evidence(_Manifest(data), date.fromisoformat(data["sessions"][index]["date"]), None).market()


def flat(row, price):
    row.update(open=price, low=price, high=price, close=price)


class BonusEvidenceTests(unittest.TestCase):
    def test_one_for_one_scales_signal_units_only_and_never_implies_a_receipt(self):
        for venue in ((), ("XTKS", "Asia/Tokyo", "JPY"), ("XLON", "Europe/London", "GBP", .01),
                      ("NSE", "Asia/Kolkata", "INR")):
            with self.subTest(venue=venue):
                data = fixture(*venue, count=3)
                row = bonus(data, 1)
                key = row["ticker"]
                flat(data["bars"][0], 90)
                flat(data["bars"][2], 45)
                saved = view(data, 0)
                data["actions"] = [row]
                market = view(data)
                a, b, c = market.sessions
                self.assertEqual(market.at(0).input_id, saved.evidence.input_id)
                self.assertEqual(market.signal_series(0)[key][a].close, 90)
                self.assertEqual(market.series[key][a].volume, 300000)
                self.assertEqual(market.series[key][a].close, 90)
                adjusted = market.signal_series(1)[key]
                self.assertEqual((adjusted[a].close, adjusted[a].volume), (45, 600000))
                self.assertEqual((adjusted[b].close, adjusted[b].volume), (45, 300000))
                self.assertEqual(market.actions_between(key, b, c), [])
                event, = market.actions_between(key, a, b)
                self.assertTrue(event["known_before_open"])
                self.assertEqual((event["kind"], event["numerator"], event["denominator"]), ("bonus", 1, 1))
                self.assertTrue({"factor", "settled", "settled_at", "credit"}.isdisjoint(event))

    def test_additional_units_and_split_factors_compose_exactly(self):
        from stock_pick_lab.evidence import share_factor

        data = fixture(count=4)
        first = bonus(data, 1, 2, 6)
        second = bonus(data, 2, 3, 2, kind="split")
        self.assertEqual(share_factor(first), Fraction(4, 3))
        self.assertEqual(share_factor(second), Fraction(3, 2))
        data["actions"] = [second, first]
        key = first["ticker"]
        for index, price in enumerate((.30, .225, .15)):
            flat(data["bars"][index * 2], price)
        market = view(data)
        signal = market.signal_series(3)[key]
        self.assertEqual([signal[d].close for d in market.sessions[:3]], [.15] * 3)
        self.assertEqual([signal[d].volume for d in market.sessions[:3]], [600000, 450000, 300000])
        event = market.evidence.actions[key][0]
        self.assertEqual((event["numerator"], event["denominator"]), (2, 6))
        changed = deepcopy(data)
        changed["actions"][1].update(numerator=1, denominator=3)
        self.assertNotEqual(view(changed).evidence.input_id, market.evidence.input_id)

    def test_relative_strength_excludes_dividends_and_preserves_fractional_bonus_ties(self):
        data = fixture(count=255)
        data["listings"][0]["sector_index"] = "INDEX:GROUP"
        for i, row in enumerate(data["bars"][::2]):
            flat(row, .30 if i < 250 else .18)
        for row in data["bars"][1::2]:
            flat(row, 17)
        data["bars"].extend([dict(row, ticker="INDEX:GROUP", issuer="SECTOR") for row in data["bars"][1::2]])
        data["actions"] = [bonus(data, 250, 2, 3),
                           {"ticker": "XNAS:007.A", "issuer": "CITY", "kind": "dividend", "amount": .01,
                            "ex_date": data["sessions"][252]["date"], "known_at": data["sessions"][251]["decision"]}]
        features = view(data).analyze("XNAS:007.A")["features"]
        self.assertEqual(features["relative_strength_63_pct"], 0)
        self.assertEqual(features["sector_relative_strength_63_pct"], 0)
        self.assertEqual(features["relative_volume"], 1)
        self.assertEqual(features["mean_traded_value_20_proxy"], 81000)
        data["actions"][0]["ex_date"] = data["sessions"][-64]["date"]
        data["actions"][0]["known_at"] = data["sessions"][-65]["decision"]
        self.assertAlmostEqual(view(data).analyze("XNAS:007.A")["features"]["relative_strength_63_pct"], -40)

    def test_prior_signal_unchanged_until_both_the_ex_date_and_receipt_are_visible(self):
        data = fixture(count=4)
        early = view(data, 1)
        data["actions"] = [bonus(data, 1, known_at=data["sessions"][2]["open"])]
        market = view(data)
        self.assertEqual(market.at(1).input_id, early.evidence.input_id)
        self.assertEqual(market.signal_series(1), early.signal_series(1))
        key = data["listings"][0]["ticker"]
        self.assertIn("action_review_stale", market.evidence.blocked[key])
        with self.assertRaisesRegex(ValueError, "actions_unknown"):
            market.actions_between(key, *market.sessions[:2])
        data["actions"][0]["known_at"] = data["sessions"][1]["open"]
        event, = view(data).actions_between(key, *market.sessions[:2])
        self.assertFalse(event["known_before_open"])

    def test_compensating_share_actions_still_compare_exact_index_growth(self):
        data = fixture(count=255)
        data["actions"] = [bonus(data, 220), bonus(data, 240, 1, 2, kind="split")]
        for i, row in enumerate(data["bars"][::2]):
            flat(row, 20 if i < 220 else 10 if i < 240 else 41)
            flat(data["bars"][2 * i + 1], 60 if i < 240 else 123)
        features = view(data).analyze("XNAS:007.A")["features"]
        self.assertEqual(features["relative_strength_63_pct"], 0)

    def test_conflicting_listing_or_action_cannot_scale_the_wrong_history(self):
        for defect in ("issuer", "membership", "ambiguous"):
            with self.subTest(defect=defect):
                data = fixture(count=3)
                row = bonus(data, 1)
                key = row["ticker"]
                if defect == "issuer":
                    row["issuer"] = "UNKNOWN"
                elif defect == "membership":
                    data["listings"][0]["from"] = data["sessions"][2]["date"]
                else:
                    data["listings"].append(dict(data["listings"][0], issuer="OTHER"))
                data["actions"] = [row]
                market = view(data)
                self.assertNotIn(key, market.evidence.actions)
                self.assertIn("action_identity_unknown", market.evidence.blocked[key])
        data = fixture(count=3)
        data["actions"] = [bonus(data, 1), bonus(data, 1, n=2, kind="split")]
        with self.assertRaisesRegex(ValueError, "Multiple actions"):
            view(data)

    def test_invalid_ratios_cash_credits_and_non_session_dates_are_rejected(self):
        data = fixture(count=7)
        for field, value in (("numerator", 0), ("denominator", -1), ("numerator", True), ("denominator", 2.0),
                             ("numerator", 10**9 + 1), ("amount", 1), ("pay_date", "2025-01-07"),
                             ("settled_at", data["sessions"][2]["open"]), ("credited", True),
                             ("settlement_reviewed_at", data["sessions"][2]["close"]),
                             ("known_at", "2025-01-05T13:00:00+04:60"), ("ex_date", "2025-01-11")):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                view(dict(data, actions=[bonus(data, 1, **{field: value})]))
        with self.assertRaises(ValueError):
            view(dict(data, actions=[bonus(data, 1, kind="split")]))

    def test_collection_preserves_old_decisions_and_exact_terms_and_rejects_replacements(self):
        data = fixture(count=3)
        before = dict(data, sessions=data["sessions"][:-1], bars=data["bars"][:-2])
        data["actions"] = [bonus(data, 2, 2, 4)]
        with TemporaryDirectory() as folder:
            base, batch, out = [Path(folder) / name for name in ("old", "delta", "new")]
            base.write_text(json.dumps(before))
            batch.write_text(json.dumps(data))
            result = extend_evidence(base, batch, out)
            day = date.fromisoformat(before["sessions"][-1]["date"])
            self.assertEqual(result["groups"]["actions"]["new"], 1)
            self.assertEqual(load_evidence(out, day).input_id, load_evidence(base, day).input_id)
            self.assertEqual(json.loads(out.read_text())["actions"], data["actions"])
            self.assertFalse(extend_evidence(base, batch, out)["written"])
            data["actions"] = [bonus(data, 2, 1, 2)]
            batch.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "Conflicting actions"):
                extend_evidence(out, batch, Path(folder) / "changed")
            data["actions"] = [bonus(data, 1)]
            batch.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "earlier decision"):
                extend_evidence(base, batch, Path(folder) / "backdated")

    def test_announcement_baseline_does_not_mix_raw_share_volume_units(self):
        data = prices()
        data["actions"] = [bonus(data, 23)]
        self.assertIsNone(observe(data)["relative_volume"])
        data["actions"] = [bonus(data, 26)]
        self.assertEqual(observe(data)["horizons"]["3"]["reason"], "corporate_action")
