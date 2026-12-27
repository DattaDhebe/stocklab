"""Missing market evidence stays unavailable, even if a visible test already fails."""

import json
import unittest
from fractions import Fraction
from unittest.mock import patch

from stock_pick_lab.market_filter import FilterHistory
from stock_pick_lab.validation import _digest
from tests.test_evidence import fixture
from tests.test_market_conditions import _price, _stock, inspect
from tests.test_market_filter import market, offer, panel, study


def counts(*, weak=0, failed=0, unknown=0, incomplete=0):
    return {"breadth_failed": weak, "observed_index_failed": failed,
            "index_unknown": unknown, "insufficient_evidence": incomplete}


class CoverageTests(unittest.TestCase):
    def test_two_clocks_keep_their_original_observations_and_vetoes(self):
        data, secondary = panel()
        secondary[253]["received_at"] = data["sessions"][254]["open"]
        view = market(data)
        report = study(view, {254: [offer(view, 254)]})
        history = report["market_filter"]
        self.assertEqual(history["coverage"]["prior_market"]["by_outcome"], counts(unknown=1))
        self.assertEqual(history["coverage"]["same_market"]["by_outcome"], counts())
        self.assertFalse(report["automatic_promotion"] or report["trading_authority"] or report["verified_accuracy"])
        for case in report["scenarios"]:
            prior, same = (case["market_checks"][k] for k in ("prior_market", "same_market"))
            self.assertEqual((prior["unavailable"], prior["refused"], same["allowed"]), (1, 0, 1))
            self.assertEqual(case["prior_market"]["reasons"], {"market_unavailable": 1})
            self.assertEqual(case["same_market"]["sales"], case["original"]["sales"])
            row, = prior["coverage"]["details"]
            self.assertEqual(row["as_of"], data["sessions"][253]["date"])
            self.assertEqual(row["signal_date"], data["sessions"][254]["date"])
            self.assertEqual(row["outcome"], "index_unknown")
            self.assertEqual(row["reasons"], ["market_index_gap"])
            self.assertEqual(row["observation_digest"], history["details"][0]["prior_market"]["digest"])
            self.assertEqual(same["coverage"]["unavailable"], 0)
        json.dumps(report, allow_nan=False)

    def test_dates_offers_and_actual_omitted_sales_are_three_different_totals(self):
        data = fixture(count=292)
        _price(data["bars"][2 * 253], 122)  # Below only the short average.
        data["bars"][2 * 256]["low"] = 118  # A stop, followed by a separate profitable sale.
        view = market(data)
        batches = {254: [offer(view, 254)], 255: [offer(view, 255)],
                   258: [offer(view, 258, original="below_half")], 272: [offer(view, 272)]}
        report, hidden = study(view, batches), study(view, batches, detail=0)
        self.assertEqual(report["comparison_id"], hidden["comparison_id"])
        dates = report["market_filter"]["coverage"]
        self.assertEqual(dates, hidden["market_filter"]["coverage"])
        self.assertEqual(dates["prior_market"]["by_outcome"], counts(weak=1, unknown=3))
        self.assertEqual(dates["same_market"]["by_outcome"], counts(unknown=4))
        for case, trimmed in zip(report["scenarios"], hidden["scenarios"], strict=True):
            check = case["market_checks"]["prior_market"]
            coverage = check["coverage"]
            self.assertEqual((check["proposals"], check["unavailable"], coverage["unavailable"]), (3, 3, 3))
            self.assertEqual(coverage["by_outcome"], counts(weak=1, unknown=2))
            sale_groups = coverage["original_sales"]
            self.assertEqual(sum(g["completed"] for g in sale_groups.values()), 2)
            self.assertEqual(sale_groups["breadth_failed"]["completed"], 1)
            self.assertEqual(sale_groups["breadth_failed"]["wins"], 0)
            self.assertEqual(sale_groups["index_unknown"]["wins"], 1)
            effect = check["attribution"]["cash"]["unavailable_effect"]
            self.assertEqual(sum(Fraction(g["net_pnl"]) for g in sale_groups.values()), -Fraction(effect))
            first, skipped, last = coverage["details"]
            self.assertEqual((first["measured"], first["above_sma50"], first["above_sma200"]), (1, 0, 1))
            self.assertEqual(first["original_net_pnl"], sale_groups["breadth_failed"]["net_pnl"])
            self.assertIsNone(skipped["original_net_pnl"])
            self.assertEqual(last["original_net_pnl"], sale_groups["index_unknown"]["net_pnl"])
            self.assertEqual(trimmed["market_checks"]["prior_market"]["coverage"],
                             dict(coverage, details=[], omitted=3))

    def test_exact_half_is_sufficient_but_a_visible_index_can_already_fail(self):
        data = fixture("XTKS", "Asia/Tokyo", "JPY", count=255)
        _stock(data, "SECOND", "SECOND", lambda i: 500 - i)
        _price(data["bars"][2 * 253 + 1], 100)
        history = FilterHistory(1)
        view = market(data)
        history.record(view.at(253).market())
        history.record(view.at(254).market())
        summary = history.report()
        prior = summary["coverage"]["prior_market"]
        self.assertEqual(prior["by_outcome"], counts(failed=1, unknown=1))
        self.assertEqual(prior["unavailable"], summary["prior_market"]["unavailable"])
        self.assertEqual(summary["omitted"], 1)

    def test_weak_breadth_takes_precedence_once_when_reasons_overlap(self):
        data = fixture(count=254)
        for row in data["bars"]:
            _price(row, 100)
        history = FilterHistory(1)
        pair = history.record(market(data))
        self.assertEqual(len(pair["prior_market"]["reasons"]), 5)
        self.assertEqual(history.report()["coverage"]["prior_market"]["by_outcome"], counts(weak=1))

    def test_short_history_stale_actions_and_empty_breadth_never_count_as_failures(self):
        for case in ("short", "actions", "inactive"):
            with self.subTest(case=case):
                data = fixture(count=250 if case == "short" else 254)
                if case == "actions":
                    del data["sessions"][10]["actions_reviewed_at"]
                if case == "inactive":
                    data["bars"][20]["volume"] = 0
                history = FilterHistory(0)
                history.record(market(data))
                for row in history.report()["coverage"].values():
                    self.assertEqual(row["by_outcome"], counts(incomplete=1))

    def test_pending_sales_never_appear_as_zero_profit(self):
        view = market(fixture(count=275), 257)
        case = study(view, {254: [offer(view, 254)]})["scenarios"][0]
        for check in case["market_checks"].values():
            self.assertIsNone(check["attribution"])
            self.assertIsNone(check["coverage"]["original_sales"])
            self.assertIsNone(check["coverage"]["details"][0]["original_net_pnl"])

    def test_mismatched_counts_cannot_invent_a_breadth_failure(self):
        data = fixture(count=254)
        row = inspect(data)
        row["breadth"]["above_sma200"] = 0
        row["digest"] = _digest({k: v for k, v in row.items() if k != "digest"})
        with (patch("stock_pick_lab.market_filter.market_conditions", side_effect=[row, inspect(data, index=253)]),
              self.assertRaisesRegex(ValueError, "breadth")):
            FilterHistory(1).record(market(data))
