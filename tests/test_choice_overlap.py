"""Issuer reservations cross the release boundary, but only mature outcomes enter totals."""

import json
import unittest
from math import fsum

from tests import test_choice_replay

_SIDES = ("profit_first", "direction_first")
_PARTITIONS = (("first", "repeat"), ("limited", "same", "different"))
_COUNTS = ("offers", "completed", "unknown", "no_fill", "wins", "rises")


class ChoiceOverlapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = test_choice_replay.ChoiceReplayTests
        fixture.setUpClass()
        cls.addClassCleanup(fixture.doClassCleanups)
        case = fixture.case
        data = json.loads(case.evidence.read_bytes())
        days = [row["date"] for row in data["sessions"]]
        before = days[days.index(case.demo["first_signal"]) + 1]
        opening = days[days.index(case.demo["last_signal"]) + 1]
        # Both changes follow every frozen screen. One price arrives too late
        # to grade, while a different listing has a known opening refusal.
        for row in data["bars"]:
            if row["date"] == opening:
                if row["ticker"] == "XNAS:ALPHA":
                    row["received_at"] = data["sessions"][-1]["decision"]
                if row["ticker"] == "XNAS:SPL_GLASS":
                    row["volume"] = 1
        case.evidence.write_text(json.dumps(data), encoding="utf-8")
        args = ("--rank-review", "--release-before", before)
        cls.full = case.replay(*args)["rank_review"]
        cls.compact = case.replay(*args, "--detail-limit", "0")["rank_review"]

    def test_withheld_issuers_remain_reserved_separately_for_each_list(self):
        rows = self.full["swing"]["details"]
        self.assertEqual(rows[0]["period"], "withheld")
        self.assertEqual(rows[1]["period"], "later")
        # Alpha was already selected by profit rank on the withheld date.
        self.assertIn("XNAS:ALPHA", rows[1]["first_offers"]["direction_first"])
        self.assertNotIn("XNAS:ALPHA", rows[1]["first_offers"]["profit_first"])
        for side in _SIDES:
            reserved = {}
            for row in rows:
                expected = []
                for ticker in row[side]:
                    issuer = row["listings"][ticker]["issuer"]
                    if issuer not in reserved or row["signal_date"] > reserved[issuer]:
                        expected.append(ticker)
                        reserved[issuer] = row["end_date"]
                self.assertEqual(row["first_offers"][side], expected)

    def test_inclusive_windows_and_totals_survive_hidden_details(self):
        self.assertEqual(self.full["review_id"], self.compact["review_id"])
        for name in ("swing", "positional"):
            section = self.full[name]
            self.assertFalse(self.compact[name]["details"])
            self.assertEqual(section["withheld_dates"], 1)
            for period in ("released", "later"):
                self.assertEqual(section[period], self.compact[name][period])
                eligible = [r for r in section["details"] if r["period"] == period and r["status"] == "mature"
                            and r["purchase_eligible"]]
                # All six demo signals are closer together than even the shorter horizon.
                self.assertEqual(len(eligible), 5 if (name, period) == ("swing", "later") else 0)
                for cost in ("normal", "doubled"):
                    overlap = section[period][cost]["overlap"]
                    self.assertEqual(overlap["qualifying_dates"], len(eligible))
                    self.assertEqual(overlap["disjoint_windows"], int(bool(eligible)))

    def test_group_partitions_reconcile_with_each_sale_and_both_costs(self):
        swing = self.full["swing"]
        for cost in ("normal", "doubled"):
            case = swing["later"][cost]
            for side in _SIDES:
                total = case["sales"][side]
                self.assertGreater(total["unknown"], 0)
                self.assertGreater(total["no_fill"], 0)
                groups = case["overlap"][side]
                expected = {key: [] for parts in _PARTITIONS for key in parts}
                for row in swing["details"]:
                    if row["period"] != "later" or row["status"] != "mature":
                        continue
                    same = set(row["profit_first"]) == set(row["direction_first"])
                    change = "limited" if row["purchase_eligible"] <= 3 else "same" if same else "different"
                    for ticker in row[side]:
                        item = row["listings"][ticker][cost]
                        expected[change].append(item)
                        expected["first" if ticker in row["first_offers"][side] else "repeat"].append(item)
                for parts in _PARTITIONS:
                    for field in _COUNTS:
                        self.assertEqual(sum(groups[k][field] for k in parts), total[field])
                    for key in parts:
                        with self.subTest(cost=cost, side=side, group=key):
                            self.check_group(groups[key], expected[key])

    def check_group(self, group, items):
        completed = [item for item in items if item["sale_rise"] is not None]
        unknown = sum(item["net_cash"] is None for item in items)
        net = fsum(item["net_cash"] for item in completed)
        wins = sum(item["net_cash"] > 0 for item in completed)
        rises = sum(item["sale_rise"] for item in completed)
        self.assertEqual(tuple(group[k] for k in _COUNTS),
                         (len(items), len(completed), unknown, len(items) - len(completed) - unknown, wins, rises))
        self.assertAlmostEqual(group["net_cash_completed"], net)
        if completed:
            self.assertAlmostEqual(group["mean_net_per_sale"], net / len(completed))
        else:
            self.assertIsNone(group["mean_net_per_sale"])
        n = len(completed) + unknown
        for key, count in (("win_bounds_pct", wins), ("rise_bounds_pct", rises)):
            if n:
                low, high = group[key]
                self.assertAlmostEqual(low, 100 * count / n)
                self.assertAlmostEqual(high, 100 * (count + unknown) / n)
            else:
                self.assertIsNone(group[key])
