"""Only complete, elapsed price paths can enter the historical diagnostic."""

import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.__main__ import parser, run


class HistoricalHorizonTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.cli = parser()

    def invoke(self, *args):
        return run(self.cli.parse_args(list(args)))

    def create(self, mode="horizon-replay"):
        self.demo = self.invoke("demo", "--market", "us", "--format", mode, "--output", str(self.root / "demo"))
        self.book = Path(self.demo["book"])
        self.evidence = Path(self.demo["evidence"])
        self.inputs = ["--book", str(self.book), "--study-id", self.demo["study_id"],
                       "--selector", "full", "--evidence", str(self.evidence)]

    def replay(self, *args, day=None):
        return self.invoke("replay-horizons", *self.inputs, "--as-of", day or self.demo["as_of"], *args)

    def test_first_per_issuer_uses_signal_order_even_without_details(self):
        self.create()
        complete = self.replay()
        # Only the first two swing windows have elapsed. The unfilled offer's
        # scheduled end is still tomorrow, even though its opening has passed.
        partial = self.replay("--detail-limit", "0", day=complete["swing"]["details"][0]["end_date"])
        compact = self.replay("--detail-limit", "0")
        for name in ("swing", "positional"):
            section = complete[name]
            first = section["first_per_issuer"]
            self.assertEqual(first, compact[name]["first_per_issuer"])
            self.assertEqual(compact[name]["details"], [])
            self.assertNotIn("first_per_issuer", section["details"][0])
            self.assertEqual(section["reservations"], 12)
            updates = section["walk_forward"]["annual_updates"]
            self.assertEqual(updates, compact[name]["walk_forward"]["annual_updates"])
            self.assertEqual(updates, partial[name]["walk_forward"]["annual_updates"])
            self.assertEqual(sum(y["all"]["offers"] for y in updates.values()), 12)
            self.assertEqual(sum(y["first_per_issuer"]["offers"] for y in updates.values()), 3)
            for year in updates.values():
                for group in ("all", "first_per_issuer"):
                    rows = year[group]
                    self.assertEqual(rows["offers"], rows["uncompared"] + rows["abstained"])
                    self.assertIsNone(rows["rolling_rate_change_pp"])
            self.assertEqual((first["reservations"], first["overlapping"]), (3, 9))
            self.assertEqual((first["mature"], first["pending"], first["outside_calendar"]), (3, 0, 0))
            self.assertEqual(sum(first["walk_forward"]["mature_forecasts"].values()), first["mature"])
            self.assertEqual(first["walk_forward"]["by_signal_year"], {})
            self.assertIsNone(first["walk_forward"]["normal"]["score_minus_original"]["profit_brier_change"])
            preview = partial[name]["first_per_issuer"]
            self.assertEqual((preview["reservations"], preview["overlapping"]), (3, 9))
            elapsed = 2 if name == "swing" else 0
            self.assertEqual(sum(preview["walk_forward"]["mature_forecasts"].values()), elapsed)
            self.assertEqual((preview["mature"], preview["pending"], preview["outside_calendar"]),
                             (elapsed, 3 - elapsed, 0))
            self.assertRegex(first["selection_digest"], r"^[a-f0-9]{64}$")
            self.assertEqual(first["selection_digest"], preview["selection_digest"])
            # Three distinct issuers appear in the first three ranks across two dates.
            # The third offer is unfilled even though its next appearance could fill.
            selected = section["details"][:3]
            self.assertEqual(len({r["issuer"] for r in selected}), 3)
            for vintage in ("original", "latest"):
                self.assertEqual(first[vintage]["complete_paths"], 3)
                self.assertEqual(first[vintage]["excluded_paths"], 0)
                for cost in ("normal", "doubled"):
                    before = preview[vintage][cost]["all"]
                    self.assertEqual(sum(before["states"].values()), elapsed)
                    if not elapsed:
                        self.assertIsNone(before["net_win_rate_pct"])
                    sales = [r[vintage][cost] for r in selected]
                    self.assertEqual(sales[-1]["status"], "unfilled")
                    metrics = first[vintage][cost]["all"]
                    self.assertEqual(sum(metrics["states"].values()), 3)
                    self.assertEqual(metrics["states"]["unfilled"], 1)
                    closed = [s for s in sales if s["status"] == "completed"]
                    self.assertEqual(metrics["completed"], len(closed))
                    self.assertEqual(metrics["wins"], sum(s["win"] for s in closed))
                    self.assertEqual(metrics["profit_forecast"]["scored"], len(closed))
                    kept = first[vintage][cost]["kept"]
                    self.assertEqual(sum(kept["states"].values()), 3 if name == "swing" else 0)

    def test_opening_comparison_requires_funding_and_keeps_the_independent_offers(self):
        self.create()
        with self.assertRaisesRegex(ValueError, "funded-horizons"):
            self.replay("--opening-cap")
        with self.assertRaisesRegex(ValueError, "horizon-replay"):
            self.invoke("serve", *self.inputs, "--as-of", self.demo["as_of"], "--funded-horizons", "--opening-cap")
        base = self.replay("--funded-horizons", "--recover-sales")
        replay = self.replay("--funded-horizons", "--opening-cap")
        self.assertNotIn("opening_review", base)
        self.assertEqual(replay["evidence_id"], base["evidence_id"])
        self.assertNotEqual(replay["funded"]["comparison_id"], base["funded"]["comparison_id"])
        self.assertEqual(replay["opening_review"]["unknown"], 8)
        self.assertEqual(replay["opening_review"]["status"], "insufficient_evidence")
        for old, new in zip(base["funded"]["scenarios"], replay["funded"]["scenarios"], strict=True):
            self.assertEqual({k: new[k] for k in old}, old)
            self.assertTrue(new["capped"]["complete"])
            self.assertIsNotNone(new["opening_audit"])

    def test_earlier_exit_recovery_is_a_separate_mature_sample(self):
        self.create("interrupted")
        before = {p: p.read_bytes() for p in self.book.iterdir()}
        base = self.replay("--funded-horizons")
        options = ["--recover-sales", "--funded-horizons"]
        replay = self.replay(*options)
        zero = self.replay(*options, "--detail-limit", "0")
        self.assertNotEqual(base["evidence_id"], replay["evidence_id"])
        self.assertEqual(zero["evidence_id"], replay["evidence_id"])
        self.assertFalse(replay["grading_enabled"] or replay["automatic_promotion"])
        for name in ("swing", "positional"):
            self.assertNotIn("recovery", base[name])
            self.assertEqual(base[name], {k: v for k, v in replay[name].items() if k != "recovery"})
            recovery = replay[name]["recovery"]
            self.assertEqual(recovery["comparison"], zero[name]["recovery"]["comparison"])
            self.assertEqual(recovery["comparison"]["mature"], base[name]["mature"])
            self.assertFalse(zero[name]["recovery"]["details"])
            self.assertFalse(zero[name]["recovery"]["last_projections"])
            self.assertEqual(recovery["comparison"]["interrupted"], base[name]["original"]["excluded_paths"])
            self.assertEqual(recovery["training"]["released_sales"], 0)
        section = replay["positional"]["recovery"]
        normal = section["comparison"]["normal"]
        self.assertEqual(normal["expanded"]["completed"] - normal["original"]["completed"], 4)
        for cost, closed in (("normal", 4), ("doubled", 3)):
            interrupted = section["interrupted"][cost]
            expanded = section["expanded"][cost]
            self.assertEqual(interrupted["completed"], closed)
            self.assertEqual(interrupted["losses"], closed)
            self.assertEqual(interrupted["states"]["unresolved"], 1)
            self.assertEqual(expanded["completed"], expanded["benchmark"]["matched"])
            self.assertEqual(expanded["completed"], closed + base["positional"]["original"][cost]["all"]["completed"])
            self.assertEqual(expanded["wins"], 0)
            self.assertEqual(section["comparison"][cost]["expanded"]["models"]["refit"]["profit"]["positive_calls"], 0)
        self.assertGreater(normal["expanded"]["unresolved"], 0)
        self.assertEqual(normal["expanded"]["models"]["earlier"], normal["expanded"]["models"]["refit"])
        self.assertEqual(normal["expanded"]["refit_minus_earlier"]["profit"]["observed"], 0)
        self.assertEqual(len(section["details"]), section["comparison"]["interrupted"])
        for row in section["details"]:
            self.assertEqual(row["first_gap"], self.demo["gap_date"])
            self.assertLessEqual(row["first_gap"], row["end_date"])
            if row["normal"]["status"] == "completed":
                self.assertLess(row["normal"]["day"], row["first_gap"])
                self.assertEqual(row["normal"]["reason"], "stop")
        for old, new in zip(base["funded"]["scenarios"], replay["funded"]["scenarios"], strict=True):
            self.assertEqual(new["original"], old["original"])
            self.assertEqual(new["confirmed"], old["confirmed"])
            self.assertEqual(new["refit"]["sales"], old["confirmed"]["sales"])
        self.assertEqual(before, {p: p.read_bytes() for p in self.book.iterdir()})
        with self.assertRaisesRegex(ValueError, "horizon-replay"):
            self.invoke("serve", *self.inputs, "--as-of", self.demo["as_of"], "--recover-sales")

    def test_recovery_does_not_use_a_later_terminal_revision_or_grade_early(self):
        self.create()
        pending = self.replay("--recover-sales", day=self.demo["last_signal"])
        prior = self.replay("--recover-sales")
        for name in ("swing", "positional"):
            preview = pending[name]["recovery"]
            self.assertEqual(preview["comparison"]["mature"], 0)
            self.assertEqual(preview["last_projections"], prior[name]["recovery"]["last_projections"])
            self.assertFalse(preview["details"])
        row = next(v for v in prior["positional"]["details"] if v["original"]["normal"]["status"] == "completed"
                   and v["original"]["normal"]["day"] < v["end_date"] < self.demo["as_of"])
        data = json.loads(self.evidence.read_bytes())
        original = next(b for b in data["bars"] if b["date"] == row["end_date"] and b["ticker"] == row["ticker"])
        data["bars"].append(dict(original, revision=1, withdrawn=True, received_at=data["sessions"][-1]["open"]))
        self.evidence.write_text(json.dumps(data))
        result = self.replay("--recover-sales")["positional"]
        self.assertGreater(result["coverage_lost"], 0)
        self.assertFalse(any(r["end_date"] < self.demo["as_of"] for r in result["recovery"]["details"]))
        self.assertEqual(result["recovery"]["last_projections"], prior["positional"]["recovery"]["last_projections"])

    def test_funded_option_pairs_independent_cash_paths_and_leaves_recorded_sales_intact(self):
        self.create()
        base = self.replay("--detail-limit", "0")
        funded = self.replay("--detail-limit", "0", "--funded-horizons",
                             "--reservation-set-id", base["reservation_set_id"])
        self.assertNotIn("funded", base)
        self.assertEqual(funded["evidence_id"], base["evidence_id"])
        self.assertEqual(funded["swing"], base["swing"])
        self.assertEqual(funded["positional"], base["positional"])
        study = funded["funded"]
        self.assertEqual(len(study["scenarios"]), 4)
        self.assertFalse(study["automatic_promotion"] or study["verified_accuracy"])
        for pair in study["scenarios"]:
            self.assertTrue(pair["complete"])
            self.assertEqual(pair["original"], pair["confirmed"])
            self.assertEqual(pair["difference"]["net_change"], 0)
            self.assertFalse(pair["confirmed"]["last_events"])
        self.assertGreater(study["scenarios"][0]["original"]["sales"]["completed"], 0)
        with self.assertRaisesRegex(ValueError, "funded-horizons"):
            self.replay("--scenario-grid")

    def test_peer_replay_keeps_small_panel_and_falls_back_to_frozen_models(self):
        self.create()
        base = self.replay()
        enabled = self.replay("--peer-momentum", "--funded-horizons")
        self.assertNotEqual(enabled["evidence_id"], base["evidence_id"])
        for name in ("swing", "positional"):
            self.assertNotIn("peer_momentum", base[name])
            self.assertEqual(enabled[name]["original"], base[name]["original"])
            section = enabled[name]["peer_momentum"]
            self.assertEqual(section["projected"], base[name]["mature"])
            self.assertEqual(section["comparison"]["mature"], base[name]["mature"])
            self.assertFalse(section["automatic_promotion"])
            for row in enabled[name]["details"]:
                projection = row["peer_momentum"]
                self.assertLess(projection["context"]["through"], row["signal_date"])
                self.assertIsNone(projection["market_feature"])
                self.assertEqual(projection["models"]["original"], projection["models"]["peers"])
        for case in enabled["funded"]["scenarios"]:
            self.assertEqual(case["market"]["sales"], case["original"]["sales"])
            self.assertEqual(case["peers_vs_original"]["net_change"], 0)
        with self.assertRaisesRegex(ValueError, "horizon-replay"):
            self.invoke("serve", *self.inputs, "--as-of", self.demo["as_of"], "--peer-momentum")

    def test_fixed_index_fees_use_the_whole_independent_budget(self):
        from stock_pick_lab.horizon_replay import _benchmark_terms
        from tests.test_horizon_sale import history, inputs

        fee = {"name": "ticket", "increment": .01, "fixed": 5}
        data = history(cost_bps=0, charges={"version": 1, "buy": [fee], "sell": [fee]})
        for multiple in (1, 2):
            view, _, _, period, model, capital, _ = inputs(data, multiple)
            terms = _benchmark_terms(model, capital)
            self.assertEqual(terms.report()["benchmark_gross_notional"], capital)
            self.assertGreater(terms.benchmark_return(view, period), model.benchmark_return(view, period))
            model.check(view, None, capital)

    def test_historical_comparison_keeps_ranks_and_forward_grades_separate(self):
        self.create()
        saved = {p: p.read_bytes() for p in self.book.iterdir()}
        standard = self.invoke("review-forecasts", *self.inputs, "--as-of", self.demo["as_of"])
        report = self.replay("--reservation-set-id", standard["reservation_set_id"])
        self.assertEqual(report["kind"], "historical_horizon_replay")
        self.assertFalse(report["verified_accuracy"] or report["verified_forward"] or report["automatic_promotion"])
        self.assertTrue(report["reservation_set_pinned"])
        compact = self.replay("--detail-limit", "0")
        self.assertEqual(report["evidence_id"], compact["evidence_id"])
        self.assertEqual(report["recorded_dates"], 6)
        for name in ("swing", "positional"):
            section = report[name]
            self.assertFalse(compact[name]["details"])
            self.assertEqual(compact[name]["latest"], section["latest"])
            original = standard["horizons"][name]
            self.assertIsNone(original["accuracy"])
            self.assertEqual(original["graded_sales"], 0)
            self.assertEqual(section["reservations"], original["reservations"])
            self.assertEqual(section["pending"], 0)
            self.assertEqual(section["mature"], original["reservations"])
            self.assertEqual(len(section["details"]), section["reservations"])
            for vintage in ("original", "latest"):
                summary = section[vintage]
                self.assertEqual(summary["complete_paths"], section["mature"])
                for multiple in ("normal", "doubled"):
                    metrics = summary[multiple]["all"]
                    self.assertEqual(sum(metrics["states"].values()), section["mature"])
                    self.assertGreater(metrics["completed"], 0)
                    self.assertEqual(metrics["completed"], metrics["profit_forecast"]["scored"])
                    self.assertIsNotNone(metrics["wilson_95_pct"])
                    self.assertIsNotNone(metrics["mean_net_return_pct"])
                    self.assertEqual(metrics["benchmark"]["matched"], metrics["completed"])
                    self.assertLessEqual(metrics["wins"], metrics["completed"])
                    self.assertNotIn("max_drawdown_pct", metrics)
                    if name == "positional":
                        self.assertIsNone(summary[multiple]["kept"]["net_win_rate_pct"])
            self.assertEqual(section["original"], section["latest"])
            for detail in section["details"]:
                self.assertIn(detail["rank"], (1, 2, 3))
                self.assertEqual(detail["original"], detail["latest"])
        self.assertEqual(saved, {p: p.read_bytes() for p in self.book.iterdir()})
        json.dumps(report, allow_nan=False)

    def test_no_partial_sale_and_independent_maturity_clocks(self):
        self.create()
        with patch("stock_pick_lab.horizon_replay.replay_sale", side_effect=AssertionError("premature exit")):
            pending = self.replay(day="2025-08-27")
        for name in ("swing", "positional"):
            section = pending[name]
            self.assertEqual(section["pending"], section["reservations"])
            self.assertEqual(section["mature"], 0)
            self.assertEqual(section["details"], [])
            self.assertIsNone(section["original"]["normal"]["all"]["net_win_rate_pct"])
            preview = section["walk_forward"]["last_projections"]
            self.assertTrue(preview)
            self.assertTrue(all(r["signal_date"] == "2025-08-27" and r["training_sales"] == 0 for r in preview))
            self.assertTrue(all("net_return" not in r and "win" not in r for r in preview))
        partial = self.replay(day="2025-10-01")
        self.assertEqual(partial["swing"]["pending"], 0)
        self.assertEqual(partial["positional"]["mature"], 0)
        self.assertEqual(partial["swing"]["walk_forward"]["last_projections"],
                         pending["swing"]["walk_forward"]["last_projections"])

    def test_missed_date_and_edited_reservation_cannot_be_hidden(self):
        self.create()
        first, second, *_ = sorted(self.book.glob("*.reservation.json"))
        initial = self.replay()
        first.unlink()
        first.with_name(first.name.replace("reservation", "receipt")).unlink()
        with self.assertRaisesRegex(ValueError, "reservation"):
            self.replay("--reservation-set-id", initial["reservation_set_id"])
        later = self.replay("--detail-limit", "0")
        self.assertEqual(later["missed_dates"], [first.name.split(".")[0]])
        self.assertEqual(later["recorded_dates"], 5)
        self.assertEqual(later["swing"]["details"], [])
        self.assertLess(later["swing"]["reservations"], initial["swing"]["reservations"])
        record = json.loads(second.read_bytes())
        record["horizon_forecasts"][0]["rank"] = 4
        second.write_text(json.dumps(record))
        with self.assertRaises(ValueError):
            self.replay()

    def test_overlapping_windows_respect_each_terminal_decision_on_a_late_withdrawal(self):
        self.create()
        original = self.replay()
        section = original["positional"]
        row = next(row for row in section["details"]
                   if row["original"]["normal"]["status"] == "completed"
                   and row["original"]["normal"]["day"] < row["end_date"] < original["context"]["as_of"])
        data = json.loads(self.evidence.read_bytes())
        bar = next(b for b in data["bars"] if b["ticker"] == row["ticker"] and b["date"] == row["end_date"])
        data["bars"].append(dict(bar, revision=1, withdrawn=True, received_at=data["sessions"][-1]["open"]))
        self.evidence.write_text(json.dumps(data))
        revised = self.replay()["positional"]
        # The last window sees the withdrawal before its own terminal decision.
        # Earlier terminal views must remain exactly as they were.
        for before, after in zip(section["details"], revised["details"], strict=True):
            if before["end_date"] < original["context"]["as_of"]:
                self.assertEqual(before["original"], after["original"])
            else:
                self.assertEqual(after["original"], after["latest"])
        self.assertGreater(revised["original"]["excluded_paths"], 0)
        self.assertGreater(revised["coverage_lost"], 0)
        self.assertEqual(revised["walk_forward"]["last_projections"],
                         section["walk_forward"]["last_projections"])
        self.assertLess(revised["latest"]["complete_paths"], section["latest"]["complete_paths"])
        audit = next(v for v in revised["details"] if v["signal_date"] == row["signal_date"]
                     and v["ticker"] == row["ticker"])
        self.assertFalse(audit["latest"]["coverage"]["complete"])
        self.assertEqual(audit["latest"]["coverage"]["first_gap"], row["end_date"])
        self.assertEqual(audit["original"]["normal"], audit["latest"]["normal"])
        self.assertGreater(revised["latest"]["normal"]["excluded_completed"], 0)
        # The withdrawn close belongs to a retained issuer. The repeated
        # offers cannot replace it, even if they later have better evidence.
        first = revised["first_per_issuer"]
        prior = section["first_per_issuer"]
        self.assertEqual(first["selection_digest"], prior["selection_digest"])
        self.assertEqual(first["original"], prior["original"])
        self.assertEqual(first["latest"]["excluded_paths"], 1)
        for cost in ("normal", "doubled"):
            self.assertEqual(first["latest"][cost]["excluded_completed"], 1)
            self.assertEqual(first["latest"][cost]["all"]["completed"], 1)

    def test_book_without_horizon_forecasts_is_rejected(self):
        self.create("forecasts")
        with self.assertRaisesRegex(ValueError, "horizon"):
            self.replay()

    def test_calendar_cannot_be_extended_after_the_signal_to_unblock_learning(self):
        from stock_pick_lab.forecasts import prepare_forecasts
        from stock_pick_lab.horizons import fictional_models
        from tests import test_forecasts
        from tests.test_evidence import fixture

        case = test_forecasts.ForecastTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        through = case.base.as_of
        models = self.root / "models.json"
        models.write_text(json.dumps(fictional_models(through)))
        case.book = self.root / "limited"
        plan = prepare_forecasts(case.base, case.book, 2, case.model_id, through, .4, horizon_models=models)
        case.study_id = plan["study_id"]
        self.assertEqual(plan["plan"]["horizon_calendar"]["sessions"], 11)
        case.reserve(253)
        case.reserve(258)
        extended = fixture(count=354)
        case.evidence.write_text(json.dumps(extended))
        replay = self.invoke("replay-horizons", "--as-of", extended["sessions"][-1]["date"],
                             "--selector", "full", "--book", str(case.book), "--study-id", case.study_id,
                             "--evidence", str(case.evidence), "--detail-limit", "0")
        for name in ("swing", "positional"):
            period = replay[name]
            self.assertGreater(period["reservations"], 0)
            self.assertEqual(period["outside_calendar"], period["reservations"])
            self.assertEqual(period["pending"] + period["mature"], 0)
            self.assertEqual(period["walk_forward"]["released_sales"], 0)
            self.assertFalse(period["walk_forward"]["last_projections"])
            self.assertEqual(period["reservations"], 2)
            first = period["first_per_issuer"]
            self.assertEqual((first["reservations"], first["overlapping"]), (1, 1))
            self.assertEqual((first["outside_calendar"], first["pending"], first["mature"]), (1, 0, 0))
            for vintage in ("original", "latest"):
                self.assertEqual(first[vintage]["complete_paths"], 0)
                self.assertEqual(first[vintage]["normal"]["all"]["completed"], 0)

    def test_replay_changes_beyond_the_fifth_session_require_the_original_calendar(self):
        self.create()
        report = self.replay()
        for name in ("swing", "positional"):
            view = report[name]
            self.assertEqual(view["outside_calendar"], 0)
            self.assertEqual(view["walk_forward"]["released_sales"], 0)
            self.assertEqual(view["walk_forward"]["normal"]["completed"], 0)
            self.assertIn("gross_prior", view["details"][0]["forecast"])
            self.assertEqual(view["details"][0]["walk_forward"]["status"], "warmup_year")
        data = json.loads(self.evidence.read_bytes())
        last = data["sessions"][-1]
        last["decision"] = (datetime.fromisoformat(last["decision"]) + timedelta(seconds=1)).isoformat()
        self.evidence.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "verify forecast history"):
            self.replay()
