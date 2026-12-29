"""A shorter policy can finish after the last common decision date."""

import json
import unittest
from copy import deepcopy
from decimal import Decimal as D

from stock_pick_lab.cash_reservations import Offer, compare_reservations
from stock_pick_lab.exit_windows import checked_windows
from stock_pick_lab.hold_review import HoldStudy
from stock_pick_lab.tool_results import ExitWindows
from tests.test_evidence import fixture
from tests.test_hold_review import setup


def run_windows(raw, *, missing=False, limit=3, drop=False):
    v, first, terms, sizes = setup(raw, 342)
    days = v.sessions
    last = len(days) - 16
    _, row, _, extra = setup(raw, last)

    def offer(name, r, q):
        return {"challenger": Offer(name, r, tuple(q[k]["quantity"] for k in terms), (D(10), D(8)))}

    schedule = {252: {}, 342: {h: offer(h, first, sizes) for h in ("swing", "positional")},
                last: None if missing else {}, last + 1: {}}
    split = days[last]
    control = compare_reservations(v, days, schedule, terms, 100000, split, "two_stage", "11"*32, limit,
                                   study_id="22"*32)
    study = HoldStudy(v, days, terms, days[252], split, limit, 100000, exit_windows=True)
    for name in ("swing", "positional"):
        study.record(342, name, [(first, 1, sizes)])
    if not missing:
        study.record(last, "swing", [(row, 1, extra)])
        if not drop:
            study.windows.capture(last, offer("swing", row, extra))
    original = study.finish(schedule, control, None)
    result = study.windows.report(original)
    return {"study_id": control["study_id"], "context": control["context"], "cash_reservations": control,
            "hold_review": original, "exit_windows": result}


class WindowTests(unittest.TestCase):
    def test_display_limit_cannot_change_evidence_and_retained_sales_are_bound(self):
        report = run_windows(fixture(count=445), limit=1)
        reduced = run_windows(fixture(count=445), limit=0)
        full, brief = report["exit_windows"], reduced["exit_windows"]
        self.assertEqual(full["review_id"], brief["review_id"])
        self.assertNotEqual(full["details_id"], brief["details_id"])
        sales = full["accounts"]["restart"]["full_swing"]["costs"]["normal"]["accounts"]["original"]["extra"]
        sales["sales"][0]["reason"] = "stop"
        with self.assertRaises(ValueError):
            checked_windows(report)

    def test_exact_fifteenth_follower_is_included_and_fourteen_are_not(self):
        report = run_windows(fixture(count=445))
        original = report["hold_review"]
        self.assertEqual(original["control_count"], 16)
        w = report["exit_windows"]
        self.assertEqual(w, ExitWindows.model_validate(w).model_dump(mode="json"))
        self.assertEqual(w, checked_windows(json.loads(json.dumps(report))))
        self.assertFalse(w["verified_accuracy"] or w["automatic_promotion"] or w["trading_authority"])
        self.assertEqual(w["holding_id"], original["review_id"])
        self.assertEqual([w["coverage"][k] for k in ("scheduled", "joint", "extra_swing", "immature")],
                         [4, 2, 1, 1])
        self.assertEqual(w["rolling"]["swing"]["normal"]["no_fit"], 2)
        self.assertEqual(w["rolling"]["positional"]["doubled"]["no_fit"], 1)
        for window in ("restart", "continuous"):
            cases = w["accounts"][window]
            for key in ("costs", "adverse_costs"):
                for cost in ("normal", "doubled"):
                    full = cases["full_swing"][key][cost]
                    joint = cases["joint_swing"][key][cost]
                    a = full["accounts"]
                    self.assertEqual(len(a), 7)
                    self.assertEqual(a["original"]["sales"]["completed"], 1 + (window == "continuous"))
                    self.assertEqual(a["rolling"]["ledger_id"], a["original"]["ledger_id"])
                    self.assertEqual(a["reviewed"]["ledger_id"], a["original"]["ledger_id"])
                    self.assertEqual(a["rolling"]["unsupported"], 1 + (window == "continuous"))
                    self.assertEqual(a["all"]["review_sales"], 1 + (window == "continuous"))
                    self.assertTrue(a["original"]["complete"])
                    self.assertEqual(a["original"]["extra"]["completed"], 1)
                    self.assertEqual(a["original"]["extra"]["sales"][0]["reason"], "time")
                    self.assertEqual(joint["accounts"]["original"]["sales"]["completed"], int(window == "continuous"))
                    self.assertEqual(joint["accounts"]["original"]["complete"], window == "continuous")
                    self.assertEqual(full["common"]["through"], joint["common"]["through"])
                    self.assertEqual(full["common"]["through"], w["coverage"]["through"])
        bad = deepcopy(report)
        bad["exit_windows"]["coverage"]["joint"] += 1
        with self.assertRaisesRegex(ValueError, "exit window"):
            checked_windows(bad)

    def test_unknown_added_signal_prevents_a_complete_full_return(self):
        w = run_windows(fixture(count=445), missing=True)["exit_windows"]
        self.assertEqual(w["coverage"]["missing"], 1)
        one = w["accounts"]["continuous"]
        self.assertIsNone(one["full_swing"]["costs"]["normal"]["accounts"]["original"]["return_pct"])
        self.assertTrue(one["joint_swing"]["costs"]["normal"]["accounts"]["original"]["complete"])

    def test_lost_capture_is_not_an_abstention(self):
        with self.assertRaisesRegex(ValueError, "Missing frozen swing selection"):
            run_windows(fixture(count=445), drop=True)

    def test_disrupted_extra_mark_limits_both_scopes_to_the_same_close(self):
        raw = fixture(count=445)
        raw["bars"][2 * 436]["received_at"] = raw["sessions"][437]["open"]
        report = run_windows(raw, limit=0)
        w = report["exit_windows"]
        self.assertEqual(w["last_reviews"], [])
        for scope in ("full_swing", "joint_swing"):
            case = w["accounts"]["continuous"][scope]["costs"]["normal"]
            self.assertEqual(case["common"]["through"], raw["sessions"][435]["date"])
        account = w["accounts"]["continuous"]["full_swing"]["costs"]["normal"]["accounts"]
        self.assertIsNone(account["original"]["return_pct"])
        self.assertTrue(account["all"]["complete"])
