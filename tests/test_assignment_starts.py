"""Assignment changes are separate from price continuity and issuer exposure."""

import json
import unittest
from unittest.mock import patch

from stock_pick_lab.evidence import load_evidence
from tests import test_forecasts
from tests.test_evidence import fixture


def start(data, index, disclosed=None):
    sessions = data["sessions"]
    return {"ticker": data["listings"][0]["ticker"], "issuer": "CITY",
            "from": sessions[index]["date"],
            "known_at": sessions[index if disclosed is None else disclosed]["decision"]}


class AssignmentTests(unittest.TestCase):
    def prepare(self, *venues, starts=(), cadence=5, others=(), configure=None):
        def configured(*args, **kwargs):
            data = fixture(*args, **kwargs)
            data["assignment_starts"] = [start(data, *times) for times in starts]
            prices = [r for r in data["bars"] if r["issuer"] == "CITY"]
            for symbol in others:
                identity = {"ticker": data["exchange"] + ":" + symbol, "issuer": symbol}
                data["listings"].append(dict(data["listings"][0], **identity))
                data["bars"].extend(dict(row, **identity) for row in prices)
            if configure:
                configure(data)
            return data

        case = test_forecasts.ForecastTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        with patch.object(test_forecasts, "fixture", side_effect=configured):
            case.prepare(*venues, cadence=cadence)
        return case

    def reload(self, case):
        case.evidence.write_text(json.dumps(case.data), encoding="utf8")
        case.market = load_evidence(case.evidence, case.days[-1]).market(selector="full")

    def test_new_assignment_with_stable_symbol_and_issuer_across_markets(self):
        for venue in (("NSE", "Asia/Kolkata", "INR"), ("XTKS", "Asia/Tokyo", "JPY"),
                      ("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP")):
            with self.subTest(venue=venue):
                c = self.prepare(*venue, starts=((258,), (253,)))
                c.reserve(253)
                c.reserve(258)
                full, hidden = c.review(), c.review(window_limit=0)
                self.assertEqual(full["evidence_id"], hidden["evidence_id"])
                self.assertEqual(hidden["window_audit"]["windows"], [])
                windows = full["window_audit"]["windows"]
                self.assertIsNone(windows[0]["assignment_continuity"])
                self.assertEqual([w["selections"][0]["assignment_from"] for w in windows],
                                 [str(c.days[i]) for i in (253, 258)])
                change = windows[1]["assignment_continuity"]
                self.assertEqual(change["previous_signal_date"], str(c.days[253]))
                for name in ("all", "disjoint"):
                    schedule = full[name]
                    self.assertEqual(schedule, hidden[name])
                    self.assertEqual(schedule, full["due_date_comparison"][name])
                    for arm in ("calls", "rank", "trend", "momentum"):
                        for depth in ("top_1", "top_3"):
                            row = schedule["assignment_continuity"][arm][depth]
                            self.assertEqual((row["distinct_assignments"], row["known_places"]), (2, 2))
                            self.assertEqual((row["retained"], row["added"], row["departed"]), (0, 1, 1))
                            self.assertEqual(change["changes"][arm][depth]["new_fraction"], 1)
                            self.assertEqual(schedule["listing_continuity"][arm][depth]["retained"], 1)
                            issuer = schedule["issuer_outcomes"]["normal"][arm][depth]
                            self.assertEqual(issuer["offered_issuers"], 1)

    def test_late_disclosure_never_fills_an_earlier_selection(self):
        c = self.prepare("XNAS", "America/New_York", "USD", starts=((253, 254),))
        c.reserve(253)
        c.reserve(258)
        self.assertIsNone(c.review(253)["all"]["assignment_continuity"])
        result = c.review()
        first, last = result["window_audit"]["windows"]
        self.assertIsNone(first["selections"][0]["assignment_from"])
        self.assertEqual(last["selections"][0]["assignment_from"], str(c.days[253]))
        self.assertIsNone(last["assignment_continuity"]["changes"]["rank"]["top_3"])
        row = result["all"]["assignment_continuity"]["calls"]["top_1"]
        self.assertEqual((row["selected_places"], row["known_places"], row["unknown_places"]), (2, 1, 1))
        self.assertEqual(row["compared_dates"], 0)
        self.assertIsNone(row["new_fraction"])

    def test_only_effective_and_visible_changes_bind_the_reserved_input(self):
        c = self.prepare("XLON", "Europe/London", "GBP", starts=((252,),))
        c.reserve(253)
        c.reserve(258)
        report = c.review(258)
        self.assertEqual(report["all"]["assignment_continuity"]["calls"]["top_1"]["retained"], 1)
        c.data["assignment_starts"].extend([start(c.data, 259, 253), start(c.data, 254, 260)])
        self.reload(c)
        self.assertEqual(c.review(258), report)
        self.assertEqual(c.review()["all"]["assignment_continuity"], report["all"]["assignment_continuity"])
        c.data["assignment_starts"][-1]["known_at"] = c.data["sessions"][258]["open"]
        self.reload(c)
        with self.assertRaisesRegex(ValueError, "original study inputs"):
            c.review()

    def test_disjoint_schedule_and_missed_capture_never_invent_mappings(self):
        c = self.prepare("XTKS", "Asia/Tokyo", "JPY", starts=((253,), (254,)), cadence=1)
        c.reserve(253)
        self.assertEqual(c.review()["all"]["assignment_continuity"]["rank"]["top_1"]["recorded_dates"], 1)
        c.reserve(254)
        report = c.review()
        self.assertEqual(report["all"]["assignment_continuity"]["rank"]["top_3"]["changed_dates"], 1)
        self.assertEqual(report["disjoint"]["assignment_continuity"]["rank"]["top_3"]["compared_dates"], 0)

    def test_partial_coverage_compares_only_complete_depths_and_never_changes_grades(self):
        control, mapped = [self.prepare("XLON", "Europe/London", "GBP", starts=rows, others=("BBB", "CCC"))
                           for rows in ((), ((253,), (258,)))]
        for c in (control, mapped):
            c.reserve(253)
            c.reserve(258)
        before, after = control.review(), mapped.review()
        for key in ("listing_continuity", "direction", "economics", "issuer_outcomes", "execution_counts"):
            self.assertEqual(before["all"][key], after["all"][key])
        self.assertIsNone(before["all"]["assignment_continuity"])
        levels = after["all"]["assignment_continuity"]["rank"]
        self.assertEqual(levels["top_1"]["known_places"], 2)
        self.assertEqual(levels["top_1"]["new_fraction"], 1)
        self.assertEqual(levels["top_3"]["unknown_places"], 4)
        self.assertEqual(levels["top_3"]["compared_dates"], 0)
        self.assertIsNone(levels["top_3"]["new_fraction"])
        changes = after["window_audit"]["windows"][1]["assignment_continuity"]["changes"]["rank"]
        self.assertIsNone(changes["top_3"])
        self.assertEqual(changes["top_1"]["added"], 1)

    def test_late_older_start_cannot_roll_back_the_latest_effective_assignment(self):
        c = self.prepare("NSE", "Asia/Kolkata", "INR", starts=((253,), (250, 258)))
        c.reserve(253)
        c.reserve(258)
        before = c.review()
        c.data["assignment_starts"].reverse()
        self.reload(c)
        self.assertEqual(before, c.review())
        stats = before["all"]["assignment_continuity"]["calls"]["top_3"]
        self.assertEqual((stats["distinct_assignments"], stats["retained"]), (1, 1))
        self.assertEqual(before["window_audit"]["windows"][1]["selections"][0]["assignment_from"],
                         str(c.days[253]))

    def test_old_assignment_cannot_cross_a_relisting_before_its_history_is_disclosed(self):
        def relist(data):
            listing, = data["listings"]
            sessions = data["sessions"]
            data["listings"].append(dict(listing, through=sessions[0]["date"],
                                         known_at=sessions[260]["decision"]))
            listing["from"] = sessions[1]["date"]
            data["bars"] = [r for r in data["bars"] if r["ticker"] != listing["ticker"]
                            or r["date"] >= listing["from"]]

        c = self.prepare("XNAS", "America/New_York", "USD", starts=((0,), (258,)), configure=relist)
        c.reserve(253)
        c.reserve(258)
        self.assertIsNone(c.review(253)["all"]["assignment_continuity"])
        report = c.review(258)
        first, last = report["window_audit"]["windows"]
        self.assertIsNone(first["selections"][0]["assignment_from"])
        self.assertEqual(last["selections"][0]["assignment_from"], str(c.days[258]))
        counts = report["all"]["assignment_continuity"]["rank"]["top_1"]
        self.assertEqual((counts["known_places"], counts["compared_dates"]), (1, 0))
        self.assertEqual(c.view(260).evidence.assignment_from, {})
        # The earlier disclosure remains bound to the inputs even though no pick can use it.
        c.data["assignment_starts"].pop(0)
        self.reload(c)
        with self.assertRaisesRegex(ValueError, "input history or calendar changed"):
            c.review(258)

    def test_unknown_or_ambiguous_mapping_is_rejected(self):
        c = self.prepare("NSE", "Asia/Kolkata", "INR")
        row = start(c.data, 253)
        for rows in ([dict(row, ticker="XLON:007.A")], [dict(row, issuer="OTHER")],
                     [row, dict(row, known_at=c.data["sessions"][254]["open"])],
                     [dict(row, provider_id="not-supported")], [dict(row, known_at="2025-01-01")],
                     [dict(row, **{"from": "2024-01-01"})]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                c.data["assignment_starts"] = rows
                self.reload(c)
