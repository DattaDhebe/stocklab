"""A security rename must never splice an execution path or change a past screen."""

import json
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path

from stock_pick_lab.evidence import load_evidence


class RenameReview(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def panel(self, venue="us"):
        from stock_pick_lab.renames import write_rename_demo
        review = self.folder / (venue + ".renames.json")
        result = write_rename_demo(review, venue)
        self.prices = Path(result["evidence"])
        self.data = json.loads(self.prices.read_text())
        self.plan = json.loads(review.read_text())
        self.change = self.plan["changes"][0]
        self.sessions = self.data["sessions"]
        self.old, self.new = self.change["old"], self.change["new"]

    def market(self, index=-1):
        self.prices.write_text(json.dumps(self.data))
        return load_evidence(self.prices, date.fromisoformat(self.sessions[index]["date"])).market(selector="full")

    def review(self, market=None):
        from stock_pick_lab.renames import review_renames
        return review_renames(market or self.market(), self.plan)

    def test_international_paired_watch_and_original_identity(self):
        for venue in ("us", "japan", "uk", "india"):
            with self.subTest(venue=venue):
                self.panel(venue)
                m = self.market()
                end = len(m.sessions) - 1
                frozen = m.candidates(end), m.context(), sorted(m.series[self.new])
                result = self.review(m)
                self.assertEqual(frozen, (m.candidates(end), m.context(), sorted(m.series[self.new])))
                self.assertTrue(result["historical_only"])
                self.assertFalse(result["automatic_promotion"])
                self.assertEqual(result["changes"][0]["status"], "linked")
                self.assertEqual(result["changes"][0]["feature_dates"], 14)
                for case in ("normal", "doubled"):
                    pair = result["overall"][case]
                    self.assertGreater(pair["added"]["rows"], 0)
                    self.assertEqual(pair["known_change"], pair["added"]["known"] - pair["displaced"]["known"])
                    self.assertIsNone(pair["linked"]["model"])
                self.assertEqual(result["overall"]["dates"], 16)

    def test_contradictions_visible_at_first_decision_keep_the_reset(self):
        self.panel()
        for field, bad, code in (
            ("new_id", "other", "security_mismatch"),
            ("previous_close", self.change["previous_close"] + .01, "price_break"),
            ("new_received_at", self.sessions[-13]["close"], "late_evidence"),
            ("old_received_at", self.sessions[-14]["close"], "late_evidence"),
            ("issuer", "other", "owner_mismatch"),
        ):
            with self.subTest(field=field):
                original = self.change[field]
                self.change[field] = bad
                result = self.review()
                self.assertEqual(result["changes"][0]["status"], code)
                self.assertEqual(result["overall"]["normal"]["original"], result["overall"]["normal"]["linked"])
                self.change[field] = original

    def test_withdrawal_gap_extra_alias_or_action_breaks_continuity(self):
        self.panel()
        original = deepcopy(self.data)
        for issue in ("withdrawn", "gap", "alias", "action", "extra_bar", "no_review"):
            with self.subTest(issue=issue):
                self.data = deepcopy(original)
                day = self.sessions[-15]["date"]
                row = next(r for r in self.data["bars"] if r["ticker"] == self.old and r["date"] == day)
                if issue == "withdrawn":
                    row["withdrawn"] = True
                elif issue == "gap":
                    self.data["bars"].remove(row)
                elif issue == "alias":
                    self.data["listings"].append(dict(self.data["listings"][0], ticker="XNAS:MORE"))
                elif issue == "extra_bar":
                    self.data["bars"].append(dict(row, ticker="XNAS:MORE"))
                elif issue == "no_review":
                    self.data["sessions"][-15].pop("actions_reviewed_at")
                else:
                    self.data["actions"].append({"ticker": self.old, "issuer": row["issuer"], "kind": "split",
                                                 "numerator": 2, "denominator": 1, "ex_date": day,
                                                 "known_at": self.sessions[-15]["open"]})
                result = self.review()
                self.assertNotEqual(result["changes"][0]["status"], "linked")
                self.assertEqual(result["overall"]["normal"]["added"]["rows"], 0)

    def test_future_revision_never_repairs_an_earlier_conflict(self):
        self.panel()
        before = self.review(self.market(-12))
        old = next(r for r in self.data["bars"] if r["ticker"] == self.old
                   and r["date"] == self.sessions[-15]["date"])
        self.data["bars"].append(dict(old, received_at=self.sessions[-10]["close"],
                                      close=old["high"], revision=1))
        self.assertEqual(before, self.review(self.market(-12)))
        change = self.review()["changes"][0]
        self.assertEqual(change["feature_dates"], 4)
        self.assertIn("price_break", change["breaks"])

    def test_old_outcomes_not_resumed_and_unfinished_labels_not_scored(self):
        self.panel()
        result = self.review(self.market(-14))
        # The prior ticker disappears before the fifth close.
        self.assertGreater(result["overall"]["normal"]["linked"]["pending"], 0)
        self.assertEqual(result["overall"]["normal"]["linked"]["known"], 0)
        self.plan["start"] = self.sessions[-20]["date"]
        final = self.review()
        self.assertGreater(final["overall"]["normal"]["original"]["unknown"], 0)
        self.assertEqual(final["overall"]["normal"]["shared"]["linked"]["unknown"],
                         final["overall"]["normal"]["original"]["unknown"])

    def test_parent_binding_canonical_identifiers_and_intervals(self):
        self.panel()
        for field, bad in (("new", "XNAS:lower"), ("old", "XLON:ABC"), ("previous_close", True),
                           ("date", self.sessions[0]["date"]), ("old_id", None), ("new_received_at", "2025-04-01")):
            with self.subTest(field=field):
                original = self.change[field]
                self.change[field] = bad
                with self.assertRaises(ValueError):
                    self.review()
                self.change[field] = original
        self.plan["changes"].append(self.change.copy())
        with self.assertRaises(ValueError):
            self.review()
        self.plan["changes"].pop()
        self.plan["source_id"] = "other"
        with self.assertRaises(ValueError):
            self.review()

    def test_annual_model_precedes_test_window_and_uses_paired_scores(self):
        self.panel()
        model = {"model_id": "frozen", "training_start": "2020-01-01", "trained_through": "2024-12-15",
                 "released_at": "2024-12-30T12:00:00Z", "completed": 500, "distinct_dates": 150,
                 "prior": .46, "intercept": .05, "slope": .5}
        self.plan["annual"] = {"2025": {"original": model, "linked": dict(model, slope=.7)}}
        result = self.review()
        pair = result["overall"]["normal"]
        self.assertIsNotNone(pair["shared"]["original"]["model"]["brier"])
        self.assertIsNotNone(pair["added"]["model"]["prior_brier"])
        for key, bad in (("completed", 299), ("distinct_dates", 119), ("training_start", "2024-01-02"),
                         ("trained_through", "2025-01-03"), ("released_at", self.sessions[-1]["close"]),
                         ("prior", 2), ("slope", False)):
            with self.subTest(key=key):
                value = model[key]
                model[key] = bad
                with self.assertRaises(ValueError):
                    self.review()
                model[key] = value

    def test_same_security_cannot_back_a_second_pair(self):
        self.panel()
        self.plan["changes"].append(dict(self.change, old="XNAS:BD", new="XNAS:CE", issuer="other"))
        with self.assertRaises(ValueError):
            self.review()

    def test_preserve_decisions_on_a_different_terminal_price(self):
        self.panel()
        before = self.review()
        terminal = next(r for r in self.data["bars"]
                        if r["ticker"] == self.new and r["date"] == self.sessions[-1]["date"])
        terminal["close"] = terminal["low"]
        after = self.review()
        self.assertNotEqual(before["review_id"], after["review_id"])
        def earlier(result):
            return [r for r in result["recent_differences"] if r["signal_date"] < terminal["date"]]
        self.assertTrue(earlier(before))
        self.assertEqual(earlier(before), earlier(after))

    def test_cli_rejects_legacy_selector_and_never_overwrites_demo(self):
        from stock_pick_lab.__main__ import parser, run
        settings = parser()
        out = str(self.folder / "sample.renames.json")
        args = settings.parse_args(["demo", "--market", "uk", "--format", "renames", "--output", out])
        result = run(args)
        with self.assertRaises(ValueError):
            run(args)
        cli = ["review-renames", "--renames", out, "--evidence", result["evidence"], "--as-of", result["as_of"]]
        with self.assertRaises(ValueError):
            run(settings.parse_args(cli + ["--selector", "legacy"]))
        self.assertEqual(run(settings.parse_args(cli))["overall"]["dates"], 16)

    def test_liquidity_cap_removes_one_name_before_model_scoring(self):
        from stock_pick_lab.renames import _freeze
        pool = [{"ticker": f"XTKS:{k:04}", "issuer": str(k), "close": 100, "stop": 95, "status": "WATCH",
                 "features": {"mean_traded_value_20_proxy": k, "trend_strength": k,
                              "risk_adjusted_trend": k, "relative_volume": k}} for k in range(1, 502)]
        original, linked = _freeze(pool[:-1], None), _freeze(pool, None)
        self.assertEqual(len(linked), 500)
        self.assertEqual(original.keys() - linked.keys(), {"XTKS:0001"})
        self.assertEqual(linked.keys() - original.keys(), {"XTKS:0501"})
        self.assertEqual(linked["XTKS:0501"]["rank"], 1)
