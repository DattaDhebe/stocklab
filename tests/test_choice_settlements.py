"""Independent reservations, exact settlement checks and missing decision dates."""

import unittest
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from stock_pick_lab.choice_replay import _Case, _outcome, review_choices


class ChoiceSettlementTests(unittest.TestCase):
    def test_benchmark_pairs_only_complete_dates_with_index_evidence(self):
        case = _Case()
        pool = {"a": (12, True), "b": (0, None), "c": (0, None), "d": (0, None)}
        arm = {"chosen": ("a", "b", "c"), "reference": ("b", "c", "d"), "pool": tuple(pool)}
        frozen = {"ranking": arm, "purchase": arm, "after_cut": ()}
        reasons = dict.fromkeys(pool, "time")
        examples = ((pool, .02), (dict(pool, a=(60, True)), None), (dict(pool, d=None), .4))
        first = {"profit_first": arm["chosen"], "direction_first": arm["reference"]}
        for i, (records, benchmark) in enumerate(examples):
            case.add(frozen, records, reasons, benchmark, 16 * i, 16 * i + 15, first)
        matched = case.report(100)["paired_benchmark"]["purchase"]
        self.assertEqual(matched["dates"], 1)
        self.assertEqual(matched["missing_index"], 1)
        self.assertEqual(matched["mean_index_return_pct"], 2)
        self.assertEqual(matched["mean_excess_pp"], {"chosen": 2, "reference": -2, "uniform": 1, "cash": -2})

    def test_recorded_cash_remains_exact_and_fixed_quantity_used(self):
        sale = {"status": "completed", "reason": "time", "sale_rise": True, "net_pnl": 1.0,
                "sale_labels": {"economic": {"net_pnl": "1.00000000000000001"}}}
        plan = {"quantity": 12, "reserved": Decimal(100)}
        with patch("stock_pick_lab.choice_replay._simulate", return_value=sale) as replay:
            result, _ = _outcome(None, {"levels": ()}, None, (), SimpleNamespace(bps=10), plan, None, True)
            self.assertEqual(replay.call_args.kwargs["reservation"], plan)
            self.assertTrue(replay.call_args.kwargs["retry_after_receipt"])
            self.assertEqual(result[0], Decimal("1.00000000000000001"))

    def test_profit_factor_checked_before_rounding(self):
        case = _Case()
        names = ("a", "b", "c")
        pool = {"a": (Decimal("1.50000000000000000001"), True), "b": (-1, False),
                "c": (0, None), "d": (Decimal("1.5"), True)}
        arm = {"chosen": names, "reference": ("d", "b", "c"), "pool": tuple(pool)}
        first = {"profit_first": names, "direction_first": arm["reference"]}
        case.add({"ranking": arm, "purchase": arm, "after_cut": ()}, pool, dict.fromkeys(pool, "time"),
                 None, 0, 15, first)
        result = case.report(100)
        self.assertEqual(result["sales"]["profit_first"]["profit_factor"], 1.5)
        self.assertTrue(result["checks"]["profit_factor_above_1_5"])
        self.assertTrue(result["checks"]["beats_reference"])
        self.assertFalse(result["checks"]["beats_uniform"])

    def test_zero_ticket_and_unknowns_never_consume_a_price(self):
        model = SimpleNamespace(bps=0)
        with patch("stock_pick_lab.choice_replay._simulate") as replay:
            for terms, quantity, gap, expected in ((model, 0, "missing_session", (0, None)),
                                                   (model, 10, "missing_session", None),
                                                   (SimpleNamespace(bps=None), 0, None, None)):
                result, _ = _outcome(None, {}, None, (), terms, {"quantity": quantity, "reason": "size_below_lot"},
                                     gap, False)
                self.assertEqual(result, expected)
            replay.assert_not_called()

    def test_an_open_session_cannot_share_the_review_id_of_a_missed_session(self):
        days = tuple(date(2025, 1, 2) + timedelta(days=i) for i in range(20))
        market = SimpleNamespace(evidence=SimpleNamespace(currency="EUR"))
        history = SimpleNamespace(study_id="example", horizon_models_id="models", _schedule=(0,), study_capital=1000,
                                  _records={}, open_dates=[])
        terms = {"normal": None, "doubled": None}
        with patch("stock_pick_lab.choice_replay._mature_sessions", return_value=days):
            def audit():
                return review_choices(market, history, terms, days[-1], days, {"swing": 15}, 0,
                                      retry_after_receipt=False)

            missing = audit()
            history.open_dates = [str(days[0])]
            opened = audit()
        self.assertEqual(missing["swing"]["released"]["missing_dates"], 1)
        self.assertEqual(opened["swing"]["released"]["open_dates"], 1)
        self.assertNotEqual(missing["review_id"], opened["review_id"])
