"""A completed label cannot override a refusal, missing execution or pending sale."""

import unittest
from datetime import date

from stock_pick_lab.horizon_account_metrics import sales_summary
from stock_pick_lab.horizon_comparison import _outcome
from stock_pick_lab.horizon_metrics import summarize
from stock_pick_lab.horizon_walk import WalkForward
from stock_pick_lab.peer_learning import PeerWalk
from stock_pick_lab.peer_metrics import _disposition
from tests.test_horizon_account_metrics import sale
from tests.test_horizon_walk import FORECAST, SALE, VIEW
from tests.test_peer_learning import features


class ExitEvidenceTests(unittest.TestCase):
    def test_contradictory_reasons_rejected_at_all_costs_before_training(self):
        for reason in ("original_rejection", "unresolved", "target_retry_not_yet_known", "pending", None, "unknown"):
            with self.subTest(reason=reason):
                disputed = dict(SALE, reason=reason)
                for check in (_outcome, _disposition):
                    with self.assertRaisesRegex(ValueError, "exit"):
                        check(disputed)
                with self.assertRaisesRegex(ValueError, "exit"):
                    summarize([(FORECAST, disputed, None)])
                with self.assertRaisesRegex(ValueError, "exit"):
                    sales_summary([sale(0, "1", reason=reason)])
                start, end = date(2022, 1, 1), date(2022, 1, 16)
                walk = WalkForward()
                walk.begin(start)
                estimate = walk.project(.5, .5, FORECAST)
                for cost in ("normal", "doubled"):
                    with self.assertRaisesRegex(ValueError, "exit"):
                        walk.record(estimate, end, {**VIEW, cost: disputed})
                walk.begin(date(2022, 1, 17))
                self.assertEqual(walk.fit.sales, 0)
                peer = PeerWalk()
                peer.begin(start)
                projection = peer.project(FORECAST, features())
                with self.assertRaisesRegex(ValueError, "exit"):
                    peer.record(projection, end, dict(VIEW, normal=disputed))

    def test_isolated_label_requires_an_execution_consistent_with_the_exit(self):
        for reason in ("time", "target", "target_retry", "stop"):
            row = dict(SALE, reason=reason)
            self.assertGreater(_outcome(row)[2], 0)
        for disputed in (SALE | {"reason": "issuer_notice_exit"}, {k: v for k, v in SALE.items() if k != "reason"},
                         SALE | {"attempts": []}, SALE | {"attempts": [{"reason": "time", "blocked_by": "limit"}]},
                         SALE | {"attempts": [{"reason": "stop", "blocked_by": None}]}):
            with self.assertRaisesRegex(ValueError, "exit"):
                _outcome(disputed)
