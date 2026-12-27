"""Fictional, receipt-dated cross sections for lagged market and peer momentum."""

import json
import unittest
from datetime import date
from unittest.mock import patch

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.peer_context import peer_context
from tests.test_evidence import fixture


def key(i):
    return f"XNAS:{i:03d}"


def targets(*indexes):
    return {key(i): f"I{i}" for i in indexes}


def panel(size):
    data = fixture(count=255)
    dates = data["sessions"]
    template, = data["listings"]
    quotes, data["bars"], data["listings"] = data["bars"][::2], [], []
    for k in reversed(range(size)):
        identity = {"ticker": key(k), "issuer": f"I{k}"}
        listing = dict(template, **identity)
        if k >= 99:
            listing["from"] = dates[1]["date"]
        data["listings"].append(listing)
        for i, original in enumerate(quotes):
            # At index 253, use returns from 106..232, then the change 232..252.
            price = 100
            if 106 <= i <= 232:
                if k < 12:
                    price += i % 2
                elif k < 14:
                    price -= i % 2
            elif i == 252:
                price = 100 + k if 1 <= k <= 10 else 104
                if k == 11:
                    price = 30
            elif i >= 253:
                price = 500 if k < 12 else 10
            data["bars"].append(dict(original, **identity, open=price, high=price + 1,
                                     low=price - 1, close=price))
    return data


def history(data):
    end = date.fromisoformat(data["sessions"][-1]["date"])
    return Evidence(_Manifest(data), end, None).market()


def split(data, k, ex, receipt, issuer=None):
    dates = data["sessions"]
    data["actions"].append({"ticker": key(k), "issuer": issuer or f"I{k}",
                            "ex_date": dates[ex]["date"], "known_at": dates[receipt]["open"],
                            "kind": "split", "numerator": 2, "denominator": 1})


class PreviousCloseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = panel(101)
        # Adverse news about an earlier session is first visible on signal day.
        split(data, 0, 175, 253)
        old = next(b for b in data["bars"] if b["ticker"] == key(1)
                   and b["date"] == data["sessions"][175]["date"])
        data["bars"].append(dict(old, revision=1, volume=0, received_at=data["sessions"][253]["open"]))
        cls.market = history(data)

    def test_median_peer_ties_signal_lag_and_shared_prefix(self):
        market = self.market
        with patch.object(market, "at", wraps=market.at) as project:
            result = peer_context(market, 253, targets(0, 1, 2))
        project.assert_called_once_with(252)
        self.assertEqual(result["through"], str(market.sessions[252]))
        self.assertEqual(result["eligible"], 101)
        self.assertEqual(result["exclusions"], {})
        self.assertAlmostEqual(result["market_return"], .04)
        first = result["listings"][key(0)]
        self.assertEqual(first["issuer"], "I0")
        self.assertIsNone(first["reason"])
        self.assertEqual(first["peers"], [key(i) for i in range(1, 11)])
        self.assertAlmostEqual(first["peer_return"], .055)
        self.assertAlmostEqual(first["market_feature"], .8)
        self.assertAlmostEqual(first["peer_feature"], .3)
        self.assertEqual(result["listings"][key(1)]["peers"][0], key(0))
        self.assertNotIn(key(1), result["listings"][key(1)]["peers"])
        json.dumps(result, allow_nan=False)

    def test_no_substitution_of_later_bar_or_action(self):
        targets_today = targets(0, 1)
        before = peer_context(self.market, 253, targets_today)
        after = peer_context(self.market, 254, targets_today)
        self.assertEqual(before, peer_context(self.market, 253, targets_today))
        self.assertEqual(after["eligible"], 99)
        self.assertIsNone(after["market_return"])
        self.assertEqual(after["exclusions"], {"corporate_action": 1, "inactive_session": 1})
        for row in after["listings"].values():
            self.assertIsNone(row["market_feature"])
            self.assertIsNone(row["peer_feature"])

    def test_zero_variation_and_too_few_positive_neighbors_retain_only_market(self):
        result = peer_context(self.market, 253, targets(12, 14))
        for row in result["listings"].values():
            self.assertAlmostEqual(row["market_feature"], .8)
            self.assertIsNone(row["peer_feature"])
            self.assertIsNone(row["peer_return"])
            self.assertEqual(row["reason"], "insufficient_peers")
            self.assertEqual(row["peers"], [])

    def test_unavailable_issuer_and_unknown_symbol_never_inherit_market(self):
        unknowns = {key(0): "REASSIGNED", key(999): "I0"}
        result = peer_context(self.market, 253, unknowns)
        self.assertEqual(result["eligible"], 101)
        self.assertAlmostEqual(result["market_return"], .04)
        for k, reason in ((0, "issuer_mismatch"), (999, "listing_unknown")):
            row = result["listings"][key(k)]
            self.assertEqual(row["reason"], reason)
            self.assertIsNone(row["market_feature"])
            self.assertIsNone(row["peer_feature"])
            self.assertEqual(row["peers"], [])

    def test_insufficient_prior_sessions_or_population(self):
        early = peer_context(self.market, 0, targets(0))
        self.assertIsNone(early["through"])
        self.assertEqual(early["eligible"], 0)
        for i in (251, 252):
            result = peer_context(self.market, i, targets(0))
            self.assertEqual(result["eligible"], 0 if i == 251 else 99)
            self.assertIsNone(result["market_return"])
            self.assertIsNone(result["listings"][key(0)]["market_feature"])
        for index in (-1, 255, True):
            with self.assertRaises(ValueError):
                peer_context(self.market, index, targets(0))


class EligibilityTests(unittest.TestCase):
    def test_only_the_126_returns_before_the_20_session_move_can_select_peers(self):
        data = panel(100)
        dates = data["sessions"]
        # Only the first and last eligible returns vary, with an opposite
        # shock on either side of the correlation window. Targets use the
        # same endpoints but their intervening moves differ from the rest.
        for b in data["bars"]:
            k = int(b["ticker"].split(":")[1])
            if k > 10:
                continue
            price = {dates[105]["date"]: 40 if k else 200, dates[106]["date"]: 110,
                     dates[232]["date"]: 120, dates[233]["date"]: 200 if k else 40,
                     dates[252]["date"]: 180}.get(b["date"], 100)
            b.update(open=price, high=price + 1, low=price - 1, close=price)
        market = history(data)
        result = peer_context(market, 253, targets(0))
        self.assertEqual(result["eligible"], 100)
        row = result["listings"][key(0)]
        self.assertEqual(row["peers"], [key(i) for i in range(1, 11)])
        self.assertAlmostEqual(row["peer_return"], .5)
        self.assertEqual(row["peer_feature"], 3.)
        result = peer_context(market, 254, targets(12))
        self.assertEqual(result["listings"][key(12)]["market_feature"], -3.)

    def test_duplicate_issuers_ambiguous_history_conflicts_and_gaps(self):
        data = panel(10)
        listing = {r["ticker"]: r for r in data["listings"]}
        listing[key(0)]["eligible"] = False
        listing[key(1)]["issuer"] = "I2"
        data["listings"].append(dict(listing[key(3)], issuer="Other"))
        data["listings"].remove(listing[key(4)])
        for b in data["bars"]:
            if b["ticker"] == key(1):
                b["issuer"] = "I2"
            if b["ticker"] == key(5) and b["date"] == data["sessions"][1]["date"]:
                b["issuer"] = "Other"
        data["bars"] = [b for b in data["bars"] if (b["ticker"], b["date"]) !=
                        (key(6), data["sessions"][2]["date"])]
        split(data, 7, 1, 0)
        split(data, 8, 5, 4, issuer="Wrong")
        split(data, 9, 0, 0)  # Outside the 252 supplied sessions.
        result = peer_context(history(data), 253, targets(3, 6, 7))
        self.assertEqual(result["eligible"], 1)
        self.assertEqual(sum(result["exclusions"].values()), 9)
        self.assertEqual(result["exclusions"]["duplicate_issuer"], 2)
        self.assertEqual(result["exclusions"]["ambiguous_listing"], 1)
        self.assertEqual(result["listings"][key(3)]["reason"], "ambiguous_listing")
        self.assertEqual(result["listings"][key(6)]["reason"], "history_gap")
        self.assertEqual(result["listings"][key(7)]["reason"], "corporate_action")

    def test_calendar_and_action_inventory_must_cover_full_lookback(self):
        for reason in ("actions_unknown", "calendar_history_gap"):
            data = panel(2)
            old = data["sessions"][1]
            if reason == "actions_unknown":
                del old["actions_reviewed_at"]
            else:
                old.update(calendar_known_at=old["open"], calendar_expires_at=old["decision"])
            market = history(data)
            result = peer_context(market, 253, targets(0))
            self.assertEqual(result["eligible"], 0)
            self.assertEqual(result["exclusions"], {reason: 2})
            self.assertEqual(peer_context(market, 254, targets(0))["eligible"], 2)
