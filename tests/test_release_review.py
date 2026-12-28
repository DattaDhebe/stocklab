"""Frozen forecasts across a chosen exchange-local evidence boundary."""

import json
import unittest

from tests import test_horizon_replay


class ReleaseReviewTests(unittest.TestCase):
    def setUp(self):
        self.case = test_horizon_replay.HistoricalHorizonTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.case.create()
        self.replay = self.case.replay

    def test_exclude_early_exits_and_refusals_until_the_original_terminal(self):
        full = self.replay()
        self.assertNotIn("release_review", full)
        # Two exits in September and October, full windows end on Dec 24.
        for sale in full["positional"]["details"][:2]:
            self.assertLess(sale["original"]["normal"]["day"], "2025-12-24")
        cut = self.replay("--release-before", "2025-12-24")
        after = self.replay("--release-before", "2025-12-25")
        for horizon in ("swing", "positional"):
            self.assertEqual(full[horizon], cut[horizon])
        self.assertEqual(len({r["evidence_id"] for r in (full, cut, after)}), 3)
        audit = cut["release_review"]
        self.assertFalse(any(audit[k] for k in ("automatic_promotion", "verified_accuracy", "verified_forward",
                                                "trading_authority")))
        self.assertEqual(audit["through"], "2025-12-23")
        self.assertEqual(audit["swing"]["released"]["all"]["original"], full["swing"]["original"])
        prior = audit["positional"]
        self.assertEqual(prior["released"]["all"]["mature"], 0)
        self.assertEqual(prior["withheld"]["all"]["mature"], 12)
        self.assertEqual(prior["withheld"]["first_per_issuer"]["mature"], 3)
        self.assertNotIn("original", prior["withheld"]["all"])
        self.assertEqual(prior["withheld"]["details"][0]["end_date"], "2025-12-24")
        self.assertNotIn("normal", prior["withheld"]["details"][0])
        first = after["release_review"]["positional"]
        self.assertEqual(first["released"]["all"]["mature"], 2)
        self.assertEqual(first["released"]["all"]["original"]["normal"]["all"]["completed"], 2)
        self.assertEqual(first["withheld"]["first_per_issuer"]["mature"], 1)
        # A separate signal-only control measures how the cutoff changed the comparison.
        self.assertEqual(first["signal_only"]["all"]["original"], full["positional"]["original"])
        self.assertEqual(first["signal_only"]["first_per_issuer"]["original"],
                         full["positional"]["first_per_issuer"]["original"])
        self.assertEqual(first["released"]["last_planned_signal"], "2025-08-20")
        self.assertEqual(first["withheld"]["early_exits"]["normal"], 4)
        json.dumps(audit, allow_nan=False)

    def test_original_issuer_reservations_survive_cut_and_truncated_details(self):
        args = ("--release-before", "2025-08-22")
        earlier = self.replay(*args, day="2025-08-22")
        full = self.replay(*args)
        compact = self.replay(*args, "--detail-limit", "0")
        self.assertEqual(full["evidence_id"], compact["evidence_id"])
        for name in ("swing", "positional"):
            report = compact["release_review"][name]
            self.assertEqual(report["withheld"]["all"]["reservations"], 4)
            self.assertEqual(report["withheld"]["details"], [])
            self.assertEqual(report["withheld"]["details_omitted"], 4)
            self.assertEqual(report["later"]["all"]["mature"], 8)
            self.assertEqual(report["later"]["first_per_issuer"]["reservations"], 0)
            self.assertEqual(report["signal_only"]["all"]["mature"], 4)
            self.assertIsNone(report["released"]["last_planned_signal"])
            self.assertEqual(report["withheld"]["first_per_issuer"]["reservations"], 3)
            self.assertEqual(report["selection_digest"], full[name]["first_per_issuer"]["selection_digest"])
            partial = earlier["release_review"][name]
            self.assertEqual(partial["withheld"]["all"]["pending"], 4)
            self.assertEqual(partial["later"]["all"]["pending"], 2)
            self.assertEqual(partial["later"]["all"]["mature"], 0)
            self.assertEqual(partial["later"]["planned_dates"], report["later"]["planned_dates"])

    def test_past_only_matches_a_shorter_replay_and_profit_study(self):
        args = ("--release-before", "2025-09-14", "--profit-review")
        partial = self.replay(*args, day="2025-09-12")
        final = self.replay(*args)
        a, b = (r["release_review"] for r in (partial, final))
        self.assertEqual(a["through"], "2025-09-12")
        for name in ("swing", "positional"):
            self.assertEqual(a[name]["released"], b[name]["released"])
        self.assertEqual(a["profit_review"]["released"], b["profit_review"]["released"])
        self.assertEqual(b["swing"]["released"]["all"]["mature"], 6)
        self.assertEqual(b["swing"]["withheld"]["all"]["mature"], 6)
        for cost in ("normal", "doubled"):
            result = b["profit_review"]["released"][cost]["all"]
            self.assertEqual(result["offers"], 6)
            expected = partial["profit_review"]["costs"][cost]["comparison"]["all"]["all"]
            self.assertEqual(result, expected)
            self.assertEqual(final["profit_review"]["costs"][cost]["comparison"]["all"]["all"]["offers"], 12)

    def test_funded_account_comparisons_preserve_ordinary_report(self):
        args = ("--funded-horizons", "--order-review", "--split-on", "2025-08-25")
        base = self.replay(*args)
        split = self.replay(*args, "--release-before", "2025-09-14")
        extra = split["release_review"]["funded"]
        self.assertEqual(base["funded"], split["funded"])
        self.assertEqual(extra["through"], "2025-09-12")
        self.assertEqual(len(extra["scenarios"]), 2)
        for case in extra["scenarios"]:
            self.assertEqual(case["cohort"], "released")
            self.assertEqual(case["horizon"], "swing")
            self.assertEqual(case["planned_dates"], 3)
            self.assertEqual(case["due"], extra["through"])
        self.assertTrue(extra["horizons"]["positional"]["unavailable"])

    def test_refuse_invalid_boundaries_or_unrequested_server_replay(self):
        for invalid in ("2025-08-20", "2025-01-01", "2026-01-01"):
            with self.assertRaisesRegex(ValueError, "release boundary"):
                self.replay("--release-before", invalid)
        with self.assertRaisesRegex(ValueError, "horizon-replay"):
            self.case.invoke("serve", *self.case.inputs, "--as-of", self.case.demo["as_of"],
                             "--release-before", "2025-09-14")

    def test_later_price_withdrawal_cannot_rewrite_released_scores_or_account(self):
        args = ("--release-before", "2025-12-25", "--funded-horizons")
        base = self.replay(*args)
        row = base["positional"]["details"][0]
        data = json.loads(self.case.evidence.read_bytes())
        bar = next(b for b in data["bars"] if b["ticker"] == row["ticker"] and b["date"] == row["end_date"])
        data["bars"].append(dict(bar, revision=1, withdrawn=True, received_at=data["sessions"][-1]["open"]))
        self.case.evidence.write_text(json.dumps(data))
        changed = self.replay(*args)
        self.assertNotEqual(changed["positional"]["latest"], base["positional"]["latest"])
        original = base["release_review"]
        revised = changed["release_review"]
        self.assertEqual(revised["funded"], original["funded"])
        for name in ("swing", "positional"):
            self.assertEqual(revised[name]["released"], original[name]["released"])
