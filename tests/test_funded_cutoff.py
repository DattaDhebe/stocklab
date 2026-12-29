"""An independent account for offers whose full windows end before the boundary."""

import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.economics import _terms
from stock_pick_lab.evidence import Evidence
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer
from tests.test_slot_replay import arguments, cli


def run_books(view, indexes, before=None, *, options=None, missing=(), lengths=None, span=None, **flags):
    lengths = lengths or {"swing": 15}
    terms = {k: _terms(view, None, 100000, i) for i, k in enumerate(("normal", "doubled"), 1)}
    batches = {i: [dict(offer(view, i), refit="kept")] for i in indexes if i not in missing}
    return compare_accounts(view, indexes, {k: batches for k in lengths}, lengths, terms, 100000,
                            options or FundingOptions(), 4, set(), original_span=span,
                            recover_sales=True, release_before=before, **flags)


class FundedCutoffTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture(count=290)
        self.view = market(self.data)
        self.days = self.view.sessions

    def test_original_splits_stay_intact_and_release_excludes_equal_terminal(self):
        indexes = (252, 253, 268)
        settings = FundingOptions(split_on=self.days[253], grid=True)
        flags = {"options": settings, "market_filter": True, "order_review": True, "opening_cap": True}
        base = run_books(self.view, indexes, **flags)
        updated = run_books(self.view, indexes, self.days[268], **flags)
        release = updated.pop("release_review")
        self.assertEqual(base, updated)
        self.assertEqual(release["before"], str(self.days[268]))
        self.assertEqual(release["through"], str(self.days[267]))
        dates = release["horizons"]["swing"]
        self.assertEqual((dates["eligible_dates"], dates["excluded_dates"], dates["crossing_dates"],
                          dates["later_dates"]), (1, 2, 1, 1))
        self.assertEqual(len(release["scenarios"]), 12)
        earlier = [s for s in base["scenarios"] if s["cohort"] == "earlier"]
        for row, control in zip(release["scenarios"], earlier, strict=True):
            self.assertEqual(row, dict(control, cohort="released"))
            self.assertEqual(row["planned_dates"], 1)
            self.assertEqual(row["original"]["considered"], 1)
            self.assertEqual(row["original"]["last_valued"], str(self.days[267]))
        json.dumps(release, allow_nan=False)

    def test_sparse_calendar_marks_through_last_session_before_nontrading_boundary(self):
        friday = next(i for i in range(268, 280) if self.days[i].weekday() == 4)
        before = self.days[friday] + timedelta(days=2)
        indexes = (252, friday)
        result = run_books(self.view, indexes, before)
        release = result["release_review"]
        self.assertEqual(release["through"], str(self.days[friday]))
        row = release["scenarios"][0]
        self.assertEqual(row["last_signal"], str(self.days[252]))
        self.assertEqual(row["due"], str(self.days[friday]))
        self.assertTrue(row["original"]["complete"])
        self.assertEqual(row["original"]["last_valued"], str(self.days[friday]))
        self.data["bars"][2 * (friday + 1)]["volume"] = 0
        self.data["bars"][2 * (friday + 1) + 1].update(close=77, low=76)
        revised = run_books(market(self.data), indexes, before)
        self.assertEqual(revised["release_review"], release)
        self.assertNotEqual(revised["scenarios"], result["scenarios"])

    def test_early_exit_does_not_rescue_crossing_offer(self):
        self.data["bars"][2 * 254].update(low=95)
        report = run_books(market(self.data), (253,), self.days[268])
        self.assertEqual(report["scenarios"][0]["original"]["sales"]["exit_counts"], {"stop": 1})
        release = report["release_review"]
        self.assertEqual(release["scenarios"], [])
        self.assertEqual(release["horizons"]["swing"]["unavailable"], "no_full_windows")

    def test_missing_eligible_reservation_halts_and_crossing_gap_does_not(self):
        for missing, halted in ((252, True), (253, False)):
            report = run_books(self.view, (252, 253), self.days[268], missing=(missing,))
            for row in report["release_review"]["scenarios"]:
                account = row["original"]
                self.assertEqual(account["complete"], not halted)
                if halted:
                    self.assertEqual(account["halt"]["reason"], "missing_reservation")
                    self.assertIsNone(account["ending_cash"])

    def test_blocked_sale_never_receives_a_later_price(self):
        self.data["bars"][2 * 267]["volume"] = 500
        report = run_books(market(self.data), (252, 253), self.days[268])
        for row in report["release_review"]["scenarios"]:
            self.assertIsNone(row["difference"])
            self.assertEqual(row["original"]["unresolved"], 1)
            self.assertEqual(row["original"]["halt"]["reason"], "exit_capacity_or_limit")
            self.assertIsNone(row["original"]["ending_cash"])

    def test_separate_horizon_lengths_and_unobserved_future_calendar(self):
        view = market(self.data, 256)
        report = run_books(view, (252, 253), self.days[268], lengths={"swing": 15, "positional": 90})
        release = report["release_review"]
        self.assertEqual(release["horizons"]["positional"]["eligible_dates"], 0)
        self.assertEqual(release["horizons"]["swing"]["eligible_dates"], 1)
        for case in release["scenarios"]:
            self.assertEqual(case["horizon"], "swing")
            self.assertEqual(case["original"]["last_valued"], str(self.days[256]))
            self.assertIsNone(case["original"]["ending_cash"])

    def test_original_calendar_and_strict_date_boundaries(self):
        for before in (self.days[252], self.days[274], self.days[-1], "2025-12-31", True, datetime(2026, 1, 1)):
            with self.subTest(before=before), self.assertRaisesRegex(ValueError, "release"):
                run_books(self.view, (252,), before, span=22)
        result = run_books(self.view, (252,), self.days[273], span=22)
        self.assertEqual(result["release_review"]["through"], str(self.days[272]))
        self.assertEqual(result["release_review"]["scenarios"][0]["original"]["last_valued"], str(self.days[272]))

    def test_partial_terminal_session_does_not_settle_early_sale_account(self):
        day = self.days[267]
        self.data["bars"][2 * 254].update(low=95)
        source = market(self.data).evidence._source
        cutoff = source.calendar[day].decision - timedelta(microseconds=1)
        view = Evidence(source, day, cutoff).market(selector="full")
        report = run_books(view, (252,), self.days[268],
                           options=FundingOptions(date_controls=True, stop_fill_review=True))
        for case in report["release_review"]["scenarios"] + report["scenarios"]:
            self.assertEqual(case["original"]["sales"]["completed"], 1)
            self.assertEqual(case["original"]["last_valued"], str(self.days[266]))
            self.assertIsNone(case["original"]["ending_cash"])
            self.assertFalse(case["complete"])
            self.assertIsNone(case["date_controls"]["effects"])
            self.assertEqual(case["date_controls"]["rotations"]["status"], "unavailable")
            self.assertIsNone(case["stop_fill_review"]["original"]["net_change"])

    def test_open_lot_still_requires_original_session_clock(self):
        day = self.days[267]
        source = self.view.evidence._source
        cutoff = source.calendar[day].decision - timedelta(microseconds=1)
        view = Evidence(source, day, cutoff).market(selector="full")
        for before in (None, self.days[268]):
            with self.assertRaisesRegex(ValueError, "standard decision"):
                run_books(view, (252,), before)

    def test_shortlist_stress_uses_its_own_accounts(self):
        seen = []

        def evaluate(view, schedule, *args, **kwargs):
            kwargs["release_before"] = tuple(view.evidence._source.calendar)[schedule[0] + 16]
            report = compare_accounts(view, schedule, *args, **kwargs)
            seen.append(report.pop("release_review"))
            return report

        with TemporaryDirectory() as tmp, patch("stock_pick_lab.horizon_replay.compare_accounts", evaluate):
            cli("replay-horizons", *arguments(Path(tmp)), "--funded-horizons", "--slot-study", "--detail-limit", "0")
        release, = seen
        self.assertEqual(len(release["scenarios"]), 2)
        for case in release["scenarios"]:
            self.assertEqual(case["planned_dates"], 1)
            for variant in case["slot_stress"]["accounts"].values():
                self.assertEqual(variant["last_valued"], release["through"])
