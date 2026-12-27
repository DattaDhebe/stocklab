"""Optional, dated sale and net forecasts must stay bound to the original model and screen."""

import json
import unittest
from datetime import timedelta
from unittest.mock import patch

from stock_pick_lab import forecasts
from stock_pick_lab.__main__ import parser, run
from stock_pick_lab.history import load_forecast_history
from stock_pick_lab.picks import pick_stocks
from tests import test_forecasts


class ProfitBookTests(unittest.TestCase):
    def setUp(self):
        case = test_forecasts.ForecastTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case
        self.reference = case.root / "training.json"
        self.model = "c3" * 32
        self.reference.write_text(json.dumps({
            "format": 1, "model_id": self.model, "trained_through": str(case.days[245]),
            "dates": [{"date": str(case.days[200]), "known_on": str(case.days[205]),
                       "wins": 1, "sale_rises": 2, "completed": 4},
                      {"date": str(case.days[220]), "known_on": str(case.days[225]),
                       "wins": 11, "sale_rises": 14, "completed": 20}]}))
        self.original = case.book, case.study_id
        case.book = case.root / "funding"
        plan = forecasts.prepare_forecasts(case.base, case.book, 2, case.model_id, case.days[249], .46,
                                           profit_reference=self.reference)
        case.study_id = plan["study_id"]
        self.plan = plan["plan"]
        self.symbol = case.data["listings"][0]["ticker"]

    def make_files(self, i, net=.4, sale=.8, rise=.75):
        snapshot, request = self.case.inputs(i, rise)
        body = json.loads(request.read_bytes())
        body.update(format=2, profit_model_id=self.model)
        for row in body["forecasts"]:
            row.update(profit_probability=net, sale_rise_probability=sale)
        request.write_text(json.dumps(body))
        return snapshot, request

    def reserve(self, i, *scores):
        c = self.case
        files = self.make_files(i, *scores)
        with patch.object(forecasts, "_now", return_value=c.market.at(i).cutoff):
            return forecasts.reserve_forecast(c.view(i), c.book, c.study_id, *files)

    def register_joint(self):
        c = self.case
        previous = c.study_id
        c.book = c.root / "joint"
        result = run(parser().parse_args([
            "prepare-forecasts", "--evidence", str(c.evidence), "--selector", "full",
            "--book", str(c.book), "--as-of", str(c.days[252]), "--windows", "2",
            "--model-id", c.model_id, "--trained-through", str(c.days[249]), "--rise-prior", ".46",
            "--profit-reference", str(self.reference), "--joint",
        ]))
        c.study_id = result["study_id"]
        self.assertNotEqual(previous, c.study_id)
        self.assertIn("joint_policy", result["plan"])

    def test_joint_registration_and_two_successive_decisions_are_bound_to_the_book(self):
        c = self.case
        self.register_joint()
        self.assertEqual(self.reserve(253, .42, .5)["kept_for_joint"], 1)
        pending = c.review(253)["funded_profit"]["joint"]
        self.assertIn("study_in_progress", pending["blocked_by"])
        self.assertIsNone(pending["normal"])
        second = self.reserve(258, .63, .61)
        self.assertEqual((second["kept_for_funding"], second["kept_for_joint"]), (1, 0))
        self.assertTrue(self.reserve(258, .63, .61)["reused"])
        current = c.view(258)
        query = {"history": load_forecast_history(current, c.book, c.study_id), "ticker": self.symbol}
        item, = pick_stocks(current, **query, profit_filter="joint_removed")["matches"]
        self.assertTrue(item["previous"]["forecast"]["kept_for_joint"])
        self.assertEqual(item["previous"]["forecast"]["joint_reason"], "kept")
        self.assertFalse(item["current"]["forecast"]["kept_for_joint"])
        self.assertEqual(item["current"]["forecast"]["joint_reason"], "profit_above_sale_rise")
        self.assertFalse(pick_stocks(current, **query, profit_filter="joint_kept")["matched"])
        report = c.review()
        self.assertEqual(report["funded_profit"]["joint"]["coverage"]["survivors"], 1)
        self.assertEqual(report["primary"], "disjoint.calls")
        self.assertFalse(report["verified_accuracy"])
        path = c.book / f"{c.days[258]}.reservation.json"
        saved = json.loads(path.read_bytes())
        for change in ({"joint_shortlist": [self.symbol]}, {"joint_verdicts": {self.symbol: "kept"}}):
            path.write_text(json.dumps({**saved, **change}))
            with self.assertRaises(ValueError):
                load_forecast_history(current, c.book, c.study_id)
            with self.assertRaises(ValueError):
                c.review()

    def test_no_retrospective_joint_comparison_or_filter(self):
        c = self.case
        for flag in (True, 1, "yes"):
            with self.assertRaises(ValueError):
                forecasts.prepare_forecasts(c.base, c.root / "bad", 2, c.model_id, c.days[249], .46,
                                            joint=flag, profit_reference=None if flag is True else self.reference)
        self.assertFalse((c.root / "bad").exists())
        self.reserve(253, .49, .81)
        self.assertNotIn("joint", c.review()["funded_profit"])
        current = c.view(253)
        history = load_forecast_history(current, c.book, c.study_id)
        self.assertNotIn("kept_for_joint", history.at(current, 253)[self.symbol])
        with self.assertRaisesRegex(ValueError, "joint"):
            pick_stocks(current, history=history, profit_filter="joint_kept")

    def test_forecast_does_not_round_through_a_frozen_threshold(self):
        c = self.case
        self.register_joint()
        market = c.view(253)
        snapshot, request = self.make_files(253, .45, .5)
        original = request.read_text()
        for number in ("0.499999999999999999", "1.00000000000000001", "-1e-500"):
            request.write_text(original.replace('"sale_rise_probability": 0.5', '"sale_rise_probability": ' + number))
            with patch.object(forecasts, "_now", return_value=c.market.at(253).cutoff):
                with self.assertRaisesRegex(ValueError, "precision"):
                    forecasts.forecast_status(market, c.book, c.study_id, snapshot=snapshot, forecasts=request)
                with self.assertRaisesRegex(ValueError, "precision"):
                    forecasts.reserve_forecast(market, c.book, c.study_id, snapshot, request)
        self.assertEqual(len(list(c.book.iterdir())), 1)

    def test_control_and_challenger_share_the_same_ranked_snapshot(self):
        c = self.case
        self.assertEqual(self.plan["profit_reference"]["profit_prior"], .4)
        first = self.reserve(253)
        self.assertEqual(first["kept_for_funding"], 0)
        self.assertTrue(self.reserve(253)["reused"])
        with self.assertRaises(ValueError):
            self.reserve(253, .41)
        second = self.reserve(258, .401, .3)
        self.assertEqual(second["kept_for_funding"], 1)
        self.reference.write_text("{}")
        report = c.review()
        trial = report["funded_profit"]
        self.assertTrue(trial["all_windows_mature"])
        self.assertEqual(trial["coverage"]["original_offers"], 2)
        self.assertEqual(trial["coverage"]["filtered_offers"], 1)
        self.assertEqual(trial["coverage"]["at_or_below_prior"], 1)
        self.assertEqual(report["reservation_coverage"]["scored"], 2)
        self.assertEqual(trial["reference"], self.plan["profit_reference"])
        for stress in ("normal", "doubled"):
            self.assertEqual(trial[stress]["common_horizon"]["common_windows"], 2)
        self.assertFalse(trial["automatic_promotion"])
        self.assertFalse(report["verified_accuracy"])
        self.assertFalse(report["automatic_promotion"])

    def test_malformed_forecasts_and_undeclared_model_never_write(self):
        c = self.case
        market = c.view(253)
        with patch.object(forecasts, "_now", return_value=market.evidence.cutoff):
            with self.assertRaises(ValueError):
                forecasts.reserve_forecast(market, c.book, c.study_id, *c.inputs(253))
            with self.assertRaises(ValueError):
                forecasts.reserve_forecast(market, *self.original, *self.make_files(253))
            for change in ("absent", "model", "bool", "negative", "nan", "unknown"):
                snapshot, request = self.make_files(253)
                body = json.loads(request.read_bytes())
                row = body["forecasts"][0]
                if change == "absent":
                    del row["profit_probability"]
                elif change == "model":
                    body["profit_model_id"] = "db" * 32
                elif change == "bool":
                    row["sale_rise_probability"] = True
                elif change == "negative":
                    row["profit_probability"] = -.01
                elif change == "nan":
                    row["profit_probability"] = float("nan")
                else:
                    row["outcome"] = True
                request.write_text(json.dumps(body))
                with self.subTest(change=change), self.assertRaises(ValueError):
                    forecasts.reserve_forecast(market, c.book, c.study_id, snapshot, request)
        self.assertEqual(len(list(c.book.iterdir())), 1)

    def test_profit_filter_does_not_cast_a_direction_vote_or_replace_abstention(self):
        c = self.case
        self.reserve(253, None, None, .75)
        self.reserve(258, .8, .7, None)
        current = c.view(258)
        history = load_forecast_history(current, c.book, c.study_id)
        query = {"history": history, "ticker": self.symbol, "basis": "forecast"}
        report = pick_stocks(current, **query, min_profit_probability=.8, profit_filter="kept")
        match, = report["matches"]
        self.assertEqual(match["current"]["direction"], "unavailable")
        self.assertIsNone(match["current"]["levels"])
        self.assertIsNone(match["profit_change_pp"])
        self.assertIsNone(match["previous"]["forecast"]["profit_probability"])
        self.assertTrue(match["current"]["forecast"]["kept_for_funding"])
        self.assertFalse(pick_stocks(current, **query, min_profit_probability=.9)["matched"])
        self.assertFalse(pick_stocks(current, **query, profit_filter="removed")["matched"])
        frozen = history.at(current, 258)
        frozen[self.symbol]["profit_probability"] = 1.
        self.assertEqual(history.at(current, 258)[self.symbol]["profit_probability"], .8)
        self.assertEqual(c.review()["funded_profit"]["coverage"]["abstained"], 1)
        for option in ({"min_profit_probability": False}, {"profit_filter": "high"}):
            with self.assertRaises(ValueError):
                pick_stocks(current, **query, **option)

    def test_prior_change_and_future_record_do_not_change_earlier_picks(self):
        c = self.case
        self.reserve(253, .7)
        def picks(i, **args):
            market = c.view(i)
            return pick_stocks(market, ticker=self.symbol, history=load_forecast_history(market, c.book, c.study_id),
                               **args)
        earlier = picks(253)
        self.reserve(258, .3)
        self.assertEqual(earlier, picks(253))
        match, = picks(258, profit_filter="removed")["matches"]
        self.assertEqual(match["profit_change_pp"], -40)
        self.assertEqual(match["forecast_change_pp"], 0)
        self.assertTrue(match["previous"]["forecast"]["kept_for_funding"])
        self.assertFalse(match["current"]["forecast"]["above_profit_prior"])

    def test_changed_probability_or_frozen_survivor_is_rejected_before_scoring(self):
        c = self.case
        self.reserve(253, .8)
        file, = c.book.glob("*.reservation.json")
        saved = json.loads(file.read_bytes())
        for key in ("profit_scores", "profit_shortlist"):
            changed = dict(saved)
            changed[key] = {} if key == "profit_scores" else []
            file.write_text(json.dumps(changed))
            with (self.assertRaises(ValueError), patch("stock_pick_lab.shortlist.audit_shortlists",
                                                       side_effect=AssertionError("graded"))):
                c.review()
            with self.assertRaises(ValueError):
                load_forecast_history(c.market, c.book, c.study_id)

    @unittest.skipUnless(test_forecasts.Ed25519PrivateKey, "Install the witness extra")
    def test_witness_binds_independent_probabilities_even_if_kept_names_are_identical(self):
        c = self.case
        key = test_forecasts.Ed25519PrivateKey.generate()
        public = key.public_key().public_bytes_raw().hex()
        first = self.reserve(253, .8, .65)
        self.reserve(258, .7)
        plan = c.study_id

        def sign(part, when):
            stamp = when.isoformat()
            message = f"stock-pick-lab/study-v1/{plan}/{part}/{stamp}".encode("ascii")
            return {"seen_utc": stamp, "signature": key.sign(message).hex()}

        path = c.root / "witness.json"
        captures = []
        for i in (253, 258):
            date = str(c.days[i])
            marker = json.loads((c.book / f"{date}.receipt.json").read_bytes())
            digest = forecasts._digest(marker)
            receipt = sign(f"capture/{date}/{digest}", c.market.at(i).cutoff + timedelta(seconds=60))
            captures.append(dict(receipt, date=date, record_sha256=digest))
        self.assertEqual(captures[0]["record_sha256"], first["reservation_id"])
        path.write_text(json.dumps({"format": 1, "study_id": plan,
                                    "registration": sign("registration", c.base.evidence.cutoff),
                                    "captures": captures}))
        witnessed = c.review(receipts=path, witness_key=public)
        self.assertEqual(witnessed["witnessed_dates"], 2)
        self.assertFalse(witnessed["verified_accuracy"])
        c.book = c.root / "alternate"
        same = forecasts.prepare_forecasts(c.base, c.book, 2, c.model_id, c.days[249], .46,
                                           profit_reference=self.reference)
        self.assertEqual(same["study_id"], plan)
        other = self.reserve(253, .8, .7)
        self.assertEqual(first["kept_for_funding"], other["kept_for_funding"])
        self.assertNotEqual(first["reservation_id"], other["reservation_id"])
        self.reserve(258, .7)
        with (patch("stock_pick_lab.funding.audit_funding", side_effect=AssertionError("graded")),
              self.assertRaisesRegex(ValueError, "different forecast")):
            c.review(receipts=path, witness_key=public)

    def test_pending_and_missing_do_not_turn_into_losses(self):
        c = self.case
        self.reserve(258, .6)
        early = c.review(252)["funded_profit"]
        self.assertFalse(early["all_windows_mature"])
        self.assertEqual(early["coverage"]["scheduled"], 0)
        self.assertIsNone(early["normal"])
        late = c.review(258)["funded_profit"]
        self.assertFalse(late["all_windows_mature"])
        self.assertEqual(late["coverage"]["pending"], 1)
        self.assertEqual(late["coverage"]["missing_mature_dates"], [str(c.days[253])])
        self.assertIsNone(late["normal"]["filtered"]["ending_cash"])
        self.assertIn("incomplete_normal_funding", late["blocked_by"])

    def test_cli_and_replay_are_tied_to_the_same_model_commitment(self):
        c = self.case
        args = ["--evidence", str(c.evidence), "--selector", "full", "--book", str(c.root / "cli")]
        reg = run(parser().parse_args(["prepare-forecasts", *args, "--as-of", str(c.days[252]),
                                       "--model-id", c.model_id, "--trained-through", str(c.days[249]),
                                       "--rise-prior", ".46", "--profit-reference", str(self.reference),
                                       "--windows", "2"]))
        self.assertEqual(reg["study_id"], c.study_id)
        s, f = self.make_files(253, .63)
        args.extend(["--study-id", c.study_id, "--as-of", str(c.days[253])])
        with patch.object(forecasts, "_now", return_value=c.market.at(253).cutoff + timedelta(seconds=1)):
            inputs = ["--snapshot", str(s), "--forecasts", str(f)]
            status = run(parser().parse_args(["forecast-status", *args, *inputs]))
            self.assertTrue(status["preflight"]["ready"])
            run(parser().parse_args(["reserve-forecast", *args, *inputs]))
        report = run(parser().parse_args(["pick-stocks", *args, "--profit-filter", "above_prior",
                                         "--min-profit-probability", ".63"]))
        match, = report["matches"]
        self.assertEqual(match["current"]["forecast"]["profit_probability"], .63)
        self.assertEqual(report["profit_reference"]["model_id"], self.model)

    def test_four_market_example_preserves_baseline_and_exposes_the_test_separately(self):
        case = self.case
        for market in ("us", "uk", "india", "japan"):
            with self.subTest(market=market):
                demo = run(parser().parse_args(["demo", "--format", "funded", "--market", market,
                                                "--output", str(case.root / market)]))
                self.assertTrue(demo["synthetic"])
                study = ["--evidence", demo["evidence"], "--selector", "full", "--as-of", demo["as_of"],
                         "--book", demo["book"], "--study-id", demo["study_id"]]
                result = run(parser().parse_args(["review-forecasts", *study]))
                self.assertEqual(result["primary"], "disjoint.calls")
                self.assertIn("profit_reference_unverified", result["limitations"])
                self.assertEqual(result["funded_profit"]["coverage"]["disjoint"], 2)
                self.assertIsNotNone(result["funded_profit"]["normal"]["common_horizon"])
                self.assertIn("synthetic_inputs", result["limitations"])
                self.assertFalse(result["verified_accuracy"])
