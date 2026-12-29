"""Keep original training offers and interrupted sales tied to their own evidence."""

import unittest
from datetime import timedelta

from stock_pick_lab.horizon_interruptions import interrupt
from stock_pick_lab.horizon_walk import WalkForward, _TrainingWindow
from tests.test_horizon_interruptions import observation
from tests.test_horizon_sale import bar, history
from tests.test_horizon_walk import FORECAST


class TrainingCoverageTests(unittest.TestCase):
    def check_release(self, inputs, expected, *, changed=None, prefix=None, changed_prefix=None):
        view, row, signal, period, terms, capital, levels, original = inputs
        window = _TrainingWindow(view, row, period, terms, capital, levels, False)
        walk = WalkForward()
        walk.begin(signal)
        decision = walk.project(.5, .5, FORECAST)
        end = period[-1]
        if changed is not None or changed_prefix is not None:
            with self.assertRaises(ValueError):
                walk.record(decision, end, changed if changed is not None else original,
                            pre_gap=changed_prefix, window=window)
            self.assertEqual(walk.report()["mature_forecasts"], {})
        # Reuse the same decision and window. A rejected receipt must not
        # consume the offer, alter the retry or leave a queued training row.
        walk.record(decision, end, original, pre_gap=prefix, window=window)
        self.assertEqual(walk.report()["mature_forecasts"], {"warmup_year": 1})
        walk.begin(end)
        self.assertEqual(walk.report()["released_sales"], 0)
        walk.begin(end + timedelta(days=1))
        self.assertEqual(walk.report()["released_sales"], expected)

    def test_unavailable_open_cannot_displace_a_completed_sale(self):
        data = history()
        clean = observation(data)
        bar(data, 1, volume=0)
        locked = observation(data)
        self.assertEqual(clean[-1]["coverage"], locked[-1]["coverage"])
        self.check_release(locked, 0)
        for cost in ("normal", "doubled"):
            with self.subTest(cost=cost):
                self.assertEqual(clean[-1][cost]["status"], "completed")
                self.assertEqual(locked[-1][cost]["reason"], "entry_locked_or_limited")
                self.check_release(clean, 1, changed={**clean[-1], cost: locked[-1][cost]})

    def test_an_early_exit_does_not_make_coverage_interchangeable(self):
        data = history()
        bar(data, 1, high=109)
        complete = observation(data)
        broken = observation(data, gap=14)
        self.assertEqual(broken[-1]["coverage"]["reason"], "missing_session")
        for cost in ("normal", "doubled"):
            self.assertEqual(complete[-1][cost]["reason"], "target")
            self.assertEqual(complete[-1][cost], broken[-1][cost])
        for actual, other, eligible in ((broken, complete, 0), (complete, broken, 1)):
            with self.subTest(eligible=eligible):
                changed = dict(actual[-1], coverage=other[-1]["coverage"])
                self.check_release(actual, eligible, changed=changed)
        self.check_release(broken, 1, prefix=interrupt(*broken))

    def test_pre_gap_sale_cannot_be_replaced_by_a_later_receipt(self):
        data = history()
        bar(data, 1, high=109)
        early = observation(data, gap=6)
        bar(data, 1, received_at=data["sessions"][-1]["decision"])
        late = observation(data, gap=6)
        self.assertEqual(early[-1]["coverage"], late[-1]["coverage"])
        sold, blocked = interrupt(*early), interrupt(*late)
        self.assertEqual(sold["normal"]["status"], "completed")
        self.assertEqual(blocked["normal"]["reason"], "late_price_receipt")
        self.check_release(late, 0, prefix=blocked, changed_prefix=sold)
        self.check_release(early, 1, prefix=sold, changed_prefix=blocked)
