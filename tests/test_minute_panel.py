"""Raw minute panels with fictional exchanges, identities and clocks."""

import json
import unittest
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction

from stock_pick_lab.minute_panel import demo_panel, parse_panel

SCALE = 100_000_000
TICKER = "XNAS:0007"


def fixture():
    # One 110-minute segment has just one signal, at minute 105.
    start = datetime(2024, 1, 1, 15, tzinfo=UTC)
    base = [[100, 101, 99, 100, 100, 0, 1_000_000] for _ in range(100)]
    signal = [[100, 102, 100, 102, 100, 0, 1_000_000] for _ in range(5)]
    rows = base + signal + [[102, 103, 101, 102, 20, 1, 0] for _ in range(5)]
    sessions = []
    for i in range(241):
        day = start + timedelta(days=i)
        sessions.append({"start": day.isoformat(), "end": (day + timedelta(minutes=110)).isoformat(),
                         "observations": {TICKER: [minute.copy() for minute in rows]}})
    return {
        "format": 1, "exchange": "XNAS", "currency": "USD", "timezone": "America/New_York",
        "synthetic": True, "capital": 100_000, "cost_bps": 20, "fixed_fee": 0.02,
        "minimum_turnover": 51_000, "reward_multiple": 2,
        "test_start": sessions[-1]["start"][:10],
        "listings": [{"ticker": TICKER, "issuer": "ISSUER-7", "lot_size": 10}],
        "sessions": sessions,
    }


def last(data):
    return data["sessions"][-1]["observations"][TICKER]


class MinutePanelTests(unittest.TestCase):
    def test_exact_levels_clocks_and_future_print_independence(self):
        data = fixture()
        last(data)[104][-1] = 10_000_000
        last(data)[103][-1] = 70_000_000
        before = deepcopy(data)
        panel = parse_panel(data)
        self.assertEqual(data, before)
        self.assertEqual(panel.issuers, {TICKER: "ISSUER-7"})
        self.assertEqual(panel.lots[TICKER], 10)
        self.assertEqual((panel.capital, panel.fixed_fee), (100_000 * SCALE, 2_000_000))
        session = panel.sessions[-1]
        self.assertEqual(session.date, data["test_start"])
        self.assertEqual(session.start.tzinfo, UTC)
        self.assertEqual(session.end - session.start, timedelta(minutes=110))
        self.assertEqual(list(session.signals), [105])
        self.assertEqual(session.excluded, {})
        candidate, = session.signals[105]
        self.assertEqual((candidate.ticker, candidate.signal, candidate.pattern), (TICKER, 105, "breakout"))
        self.assertEqual((candidate.close, candidate.stop, candidate.target, candidate.turnover),
                         (102 * SCALE, 98 * SCALE, 110 * SCALE, 51_000 * SCALE))
        self.assertEqual(candidate.score, Fraction(102, 4))
        last(data)[105] = [500, 700, 100, 500, 1, 59_999_999, 86_400_000_000]
        delayed = parse_panel(data)
        self.assertEqual(delayed.sessions[-1].signals, session.signals)
        self.assertEqual(delayed.latest_receipt, session.start + timedelta(days=1, minutes=106))

    def test_late_or_untraded_setup_inputs_are_counted_without_shortening_the_schedule(self):
        for index, column, value, reason in (
            (104, 6, 10_000_001, "late_receipt"), (4, 6, 6_010_000_001, "late_receipt"),
            (104, 4, 0, "untraded_close"), (0, 4, 0, "untraded_endpoint"),
            (102, 4, 0, "untraded_extreme"), (102, 4, 99, "relative_volume"),
        ):
            with self.subTest(index=index, value=value):
                data = fixture()
                minute = last(data)[index]
                minute[column] = value
                if not value:
                    minute[5] = None
                    if index == 102:
                        minute[1] = 104
                session = parse_panel(data).sessions[-1]
                self.assertEqual(session.signals, {105: []})
                self.assertEqual(session.excluded, {reason: 1})

    def test_pool_eligibility_precedes_intersection_and_does_not_erase_test_gaps(self):
        data = fixture()
        for ticker in ("XNAS:SHORT", "XNAS:ALPHA"):
            data["listings"].append({"ticker": ticker, "issuer": ticker.split(":")[1], "lot_size": 1})
        for i, session in enumerate(data["sessions"]):
            obs = session["observations"]
            obs["XNAS:ALPHA"] = obs[TICKER]
            if i < 239:
                obs["XNAS:SHORT"] = obs[TICKER]
        extra = deepcopy(data["sessions"][0])
        for field in ("start", "end"):
            extra[field] = (datetime.fromisoformat(extra[field]) - timedelta(days=1)).isoformat()
        extra["observations"] = {TICKER: extra["observations"][TICKER]}
        data["sessions"].insert(0, extra)
        del data["sessions"][1]["observations"][TICKER]
        panel = parse_panel(data)
        self.assertEqual(panel.coverage["eligible"], [TICKER, "XNAS:ALPHA"])
        self.assertEqual(panel.coverage["excluded"], ["XNAS:SHORT"])
        self.assertEqual(panel.coverage["listings"]["XNAS:SHORT"]["training_sessions"], 239)
        self.assertEqual(panel.coverage["excluded_dates"], [extra["start"][:10], "2024-01-01"])
        self.assertEqual(panel.coverage["training_sessions"], 239)
        self.assertEqual(panel.coverage["test_sessions"], 1)
        self.assertEqual(list(panel.sessions[0].rows), panel.coverage["eligible"])
        self.assertEqual([c.ticker for c in panel.sessions[0].signals[105]], panel.coverage["eligible"])
        matched = panel.individual(TICKER, matched=True)
        own = panel.individual(TICKER, matched=False)
        self.assertEqual([s.date for s in matched.sessions], [s.date for s in panel.sessions])
        self.assertEqual(len(own.sessions), len(matched.sessions) + 1)
        self.assertEqual(own.coverage["excluded_dates"], ["2024-01-01"])
        self.assertEqual(matched.lots, {TICKER: 10})
        self.assertEqual(own.sessions[-1].signals[105], [panel.sessions[-1].signals[105][0]])
        with self.assertRaises(ValueError):
            panel.individual("XNAS:SHORT", matched=False)  # No test session for this listing.
        data["listings"].reverse()
        self.assertEqual(parse_panel(data), panel)
        del data["sessions"][-1]["observations"]["XNAS:ALPHA"]
        with self.assertRaisesRegex(ValueError, "test"):
            parse_panel(data)

    def test_individual_controls_keep_short_histories_outside_primary_selection(self):
        data = fixture()
        short = "XNAS:SHORT"
        data["listings"].append({"ticker": short, "issuer": "SMALL", "lot_size": 100})
        for session in data["sessions"][-21:]:
            session["observations"][short] = [r.copy() for r in last(data)]
        # Own history includes one test session and a later close receipt.
        data["sessions"][-1]["observations"][short][104][-1] = 500_000_000
        panel = parse_panel(data)
        self.assertEqual(panel.latest_receipt, panel.sessions[-1].start + timedelta(minutes=105, seconds=500))
        self.assertNotIn(short, panel.lots)
        self.assertEqual(panel.sessions[-1].excluded, {})
        own = panel.individual(short, matched=False)
        self.assertEqual(own.lots, {short: 100})
        self.assertEqual(own.issuers, {short: "SMALL"})
        self.assertEqual((own.coverage["training_sessions"], own.coverage["test_sessions"]), (20, 1))
        self.assertEqual(own.sessions[-1].signals, {105: []})
        self.assertEqual(own.sessions[-1].excluded, {"late_receipt": 1})
        self.assertEqual(own.latest_receipt, panel.latest_receipt)
        for source, ticker, flag in ((panel, short, True), (own, short, True), (panel, short, 1),
                                     (panel, "XNAS:ABSENT", False)):
            with self.assertRaises(ValueError):
                source.individual(ticker, matched=flag)
        del data["sessions"][-21]["observations"][short]
        with self.assertRaises(ValueError):
            parse_panel(data).individual(short, matched=False)

    def test_inputs_reject_bad_calendar_boundaries_order_and_duplicate_identity(self):
        data = fixture()
        first = data["sessions"][0]
        for changed in (
            dict(data, format=True), dict(data, synthetic=1), dict(data, currency="US"),
            dict(data, cost_bps=0.5), dict(data, fixed_fee=-1), dict(data, capital=0),
            dict(data, minimum_turnover=1.000000001), dict(data, exchange="XLON"),
            dict(data, timezone="localtime"), dict(data, reward_multiple=True), dict(data, extra=True),
            dict(data, sessions=data["sessions"][1:]), dict(data, sessions=data["sessions"][:-1]),
            dict(data, sessions=[first, *data["sessions"]]),
            dict(data, listings=data["listings"] * 2),
            dict(data, listings=[*data["listings"], dict(data["listings"][0], ticker="XNAS:OTHER")]),
            dict(data, test_start=date(2024, 9, 1)), dict(data, test_start="20240901"),
        ):
            with self.assertRaises(ValueError):
                parse_panel(changed)
        for edit in ({"start": first["start"].replace("+00:00", "+01:00")},
                     {"start": first["start"].replace("+00:00", ".000000001Z")},
                     {"end": first["end"].replace(":50:", ":51:")},
                     {"observations": {"XNAS:OTHER": last(data)}}, {"observations": {TICKER: last(data)[1:]}},
                     {"observations": {TICKER: last(data) + [None]}}, {"extra": 1}):
            with self.assertRaises(ValueError):
                parse_panel(dict(data, sessions=[{**first, **edit}, *data["sessions"][1:]]))

    def test_compact_rows_require_exact_prices_volume_and_receipt_offsets(self):
        data = fixture()
        first = data["sessions"][0]["observations"][TICKER]
        for row in (
            [100, 101, 99, 100, 1, 1], [100, 101, 99, 100, 1, 1, 1, 1], None,
            [100, 101, 99, 100, 0, 1, 1], [100, 101, 99, 100, 1, None, 1],
            [100, 101, 99, 100, 1, 60_000_000, 1], [100, 101, 99, 100, 1, 1, -1],
            [100, 101, 99, 100, 1, False, 0], [100, 101, 99, 100, True, 0, 1],
            [100, 101, 99, 100, 1, 0, 0.1], [100, 101, 99, 100, 1, 0, 86_400_000_001],
            [100, 101, 99, 102, 1, 0, 1], [100, 101, 99, float("nan"), 1, 0, 1],
            [100, 101, 99, 100.000000001, 1, 0, 1], [True, 101, 1, 100, 1, 0, 1],
        ):
            first[1] = row
            with self.subTest(row=row), self.assertRaises(ValueError):
                parse_panel(data)

    def test_four_market_demos_are_compact_complete_and_have_competing_ranks(self):
        for venue, currency in (("us", "USD"), ("uk", "GBP"), ("india", "INR"), ("japan", "JPY")):
            with self.subTest(venue=venue):
                data = demo_panel(venue)
                raw = json.dumps(data, allow_nan=False)
                self.assertLess(len(raw), 16_000_000)
                panel = parse_panel(json.loads(raw))
                self.assertEqual(panel.currency, currency)
                self.assertLess(panel.latest_receipt, datetime(2025, 12, 31, tzinfo=UTC))
                self.assertTrue(panel.synthetic)
                self.assertEqual(panel.coverage["training_sessions"], 240)
                self.assertGreaterEqual(panel.coverage["test_sessions"], 2)
                for session in panel.sessions:
                    self.assertEqual(list(session.signals), list(range(105, 146, 5)))
                    denominator = len(session.rows) * len(session.signals)
                    self.assertEqual(sum(map(len, session.signals.values())) + sum(session.excluded.values()),
                                     denominator)
                opening = panel.sessions[240].signals[105]
                self.assertEqual(len(opening), 3)
                self.assertNotEqual(max(opening, key=lambda c: c.score), max(opening, key=lambda c: c.turnover))
                self.assertIn(1, [s.rows[opening[0].ticker][110].bar.volume for s in panel.sessions[240:]])
                json.dumps(panel.coverage, allow_nan=False)
        with self.assertRaises(ValueError):
            demo_panel("other")

    def test_reserved_demo_identity_cannot_be_relabelled_as_real(self):
        data = demo_panel("us")
        data["synthetic"] = False
        self.assertTrue(parse_panel(data).synthetic)
        ordinary = fixture()
        ordinary["synthetic"] = False
        self.assertFalse(parse_panel(ordinary).synthetic)
        ordinary["listings"][0]["issuer"] = "demo-B"
        self.assertTrue(parse_panel(ordinary).synthetic)
        ordinary["listings"][0].update(ticker="XNAS:SPL_A", issuer="OTHER")
        for session in ordinary["sessions"]:
            observed = session["observations"]
            observed["XNAS:SPL_A"] = observed.pop(TICKER)
        self.assertTrue(parse_panel(ordinary).synthetic)
