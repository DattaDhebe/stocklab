"""Independent issuer sensitivity checks for a fixed population of reaction groups."""

import json
import random
import unittest
from statistics import median

from stock_pick_lab.reaction_concentration import concentration


def _row(issuer, price=None, excess=None, *, ticker="ONE", status="priced", width=5):
    result = {"status": status, "stock_return_pct": price, "excess_pp": excess}
    return {"ticker": ticker, "issuer": issuer, "horizons": {str(width): result}}


def _reference(rows, width):
    results = [r["horizons"][str(width)] for r in rows]
    prices = [r["stock_return_pct"] for r in results if r["status"] == "priced"]
    pairs = [r["excess_pp"] for r in results if r["excess_pp"] is not None]
    rises = len([x for x in prices if x > 0])
    beats = len([x for x in pairs if x > 0])
    return {
        "groups": len(rows), "priced": len(prices), "paired": len(pairs),
        "unavailable": sum(r["status"] == "unavailable" for r in results),
        "pending": sum(r["status"] == "pending" for r in results),
        "missing_price": len(rows) - len(prices), "missing_benchmark": len(prices) - len(pairs),
        "rose": rises, "beat_benchmark": beats,
        "rise_rate_pct": 100 * rises / len(prices) if prices else None,
        "beat_rate_pct": 100 * beats / len(pairs) if pairs else None,
        "median_return_pct": median(prices) if prices else None,
        "median_excess_pp": median(pairs) if pairs else None,
    }


class ConcentrationTests(unittest.TestCase):
    def test_shared_identity_independent_benchmark_and_missing_groups(self):
        rows = [
            _row("A", 10, 5), _row("A", 10, ticker="TWO"), _row("A", 10), _row("A", 10),
            _row("B", -4, -2), _row("B", 0, 0), _row("C", -2, -1),
            _row("D", status="pending"), _row("A", status="unavailable"),
        ]
        report = concentration(rows, 5)
        self.assertEqual((report["groups"], report["issuers"]), (9, 4))
        self.assertEqual((report["priced_issuers"], report["paired_issuers"]), (3, 3))
        self.assertEqual(report["top_priced"], {
            "issuer": "A", "groups": 4, "share_pct": 400 / 7, "tied_issuers": 1,
        })
        self.assertEqual(report["top_paired"], {
            "issuer": "B", "groups": 2, "share_pct": 50, "tied_issuers": 1,
        })
        self.assertEqual(report["median_return_pct"], 10)
        self.assertEqual(report["median_excess_pp"], -.5)
        self.assertEqual(report["issuer_balanced"], {"median_return_pct": -2, "median_excess_pp": -1})
        self.assertEqual(report["missing_price"], 2)
        self.assertEqual(report["missing_benchmark"], 3)
        self.assertEqual(report["leave_one_issuer_out"]["omissions"], 4)
        self.assertEqual(report["leave_one_issuer_out"]["rise_rate_pct"]["min_omitted"], "A")
        self.assertEqual(report["leave_one_issuer_out"]["beat_rate_pct"]["max_omitted"], "B")

    def test_undefined_when_one_or_no_issuer_remaining_contributes(self):
        empty = concentration([], 3)
        self.assertEqual(empty["leave_one_issuer_out"]["omissions"], 0)
        self.assertIsNone(empty["leave_one_issuer_out"]["priced"]["min"])
        for sample in (empty, concentration([_row("P", status="pending")], 5)):
            for key in ("top_paired", "top_priced", "rise_rate_pct", "beat_rate_pct"):
                self.assertIsNone(sample[key])
            self.assertIsNone(sample["issuer_balanced"]["median_return_pct"])
            self.assertIsNone(sample["issuer_balanced"]["median_excess_pp"])
            json.dumps(sample, allow_nan=False)

        rows = [_row("B", 0, 0), _row("B", -1, .5)]
        one = concentration(rows, 5)["leave_one_issuer_out"]
        self.assertEqual(one["priced"]["min"], 0)
        for key in ("rise_rate_pct", "beat_rate_pct", "median_return_pct", "median_excess_pp"):
            self.assertEqual(one[key]["undefined"], 1)
            self.assertIsNone(one[key]["min"])
            self.assertIsNone(one[key]["max_omitted"])
        two = concentration([*rows, _row("C", 1)], 5)["leave_one_issuer_out"]
        self.assertEqual(two["rise_rate_pct"]["undefined"], 0)
        self.assertEqual(two["beat_rate_pct"]["undefined"], 1)
        self.assertEqual(two["beat_rate_pct"]["min"], 50)
        self.assertEqual(two["beat_rate_pct"]["min_omitted"], "C")

    def test_width_strict_sign_ties_and_order_independence(self):
        rows = [_row("Z", -0., 1e-25, width=1), _row("A", 1e-25, -0., width=1)]
        for row in rows:
            row["horizons"]["5"] = _row("A", 0, 0)["horizons"]["5"]
        report = concentration(rows, 1)
        for key in ("top_priced", "top_paired"):
            self.assertEqual(report[key], {"issuer": "A", "groups": 1, "share_pct": 50, "tied_issuers": 2})
        self.assertEqual((report["rose"], report["beat_benchmark"]), (1, 1))
        self.assertEqual(report, concentration(rows[::-1], 1))
        flat = concentration(rows, 5)
        self.assertEqual(flat["rise_rate_pct"], 0)
        self.assertEqual(flat["beat_rate_pct"], 0)
        self.assertEqual(flat["leave_one_issuer_out"]["median_excess_pp"]["max_omitted"], "A")

    def test_every_range_matches_brute_force_recalculation(self):
        rng = random.Random(81)
        for n in (1, 2, 6, 17, 66, 137):
            for width in (1, 3, 5):
                rows = []
                for _ in range(n):
                    issuer = rng.choice("AAABBCDEFG")
                    status = rng.choice(["pending", "unavailable", *["priced"] * 5])
                    price = rng.randrange(-5, 6) if status == "priced" else None
                    excess = rng.choice([None, 0, -1, 1, 2]) if price is not None else None
                    rows.append(_row(issuer, price, excess, status=status, width=width))
                report = concentration(rows, width)
                omitted = {i: _reference([r for r in rows if r["issuer"] != i], width)
                           for i in sorted({r["issuer"] for r in rows})}
                for key, value in _reference(rows, width).items():
                    self.assertEqual(report[key], value)
                    bucket = report["leave_one_issuer_out"][key]
                    known = {i: v[key] for i, v in omitted.items() if v[key] is not None}
                    self.assertEqual(bucket["undefined"], len(omitted) - len(known))
                    for name, fn in (("min", min), ("max", max)):
                        driver = fn(known, key=known.get, default=None)
                        self.assertEqual(bucket[name + "_omitted"], driver)
                        self.assertEqual(bucket[name], known.get(driver))

    def test_many_singletons_have_bounded_output(self):
        rows = [_row(f"ID{i:05}", i, -i) for i in range(5000)]
        report = concentration(rows, 5)
        self.assertEqual(report["top_paired"]["tied_issuers"], 5000)
        medians = report["leave_one_issuer_out"]["median_return_pct"]
        self.assertEqual((medians["min"], medians["max"]), (2499, 2500))
        self.assertLess(len(json.dumps(report, allow_nan=False)), 5000)

    def test_reject_inconsistent_status_or_nonfinite_return(self):
        for row in (_row("A", 0, None, status="pending"), _row("A", None, 2),
                    _row("A", True, 1), _row("A", 0, float("nan")), _row("A", status="other")):
            with self.assertRaises(ValueError):
                concentration([row], 5)
        for width in (False, True, 2, 3.0, "5"):
            with self.assertRaises(ValueError):
                concentration([], width)
