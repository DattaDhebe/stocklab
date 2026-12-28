"""Decision-time checks on fictional announcements and next-session reviews."""

import unittest
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

from stock_pick_lab import picks
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.picks import pick_stocks
from stock_pick_lab.research import Market
from tests.test_evidence import fixture


def shift(value, **delta):
    return (datetime.fromisoformat(value).astimezone(UTC) + timedelta(**delta)).isoformat()


def tape(*venue):
    data = fixture(*venue, count=207)
    for session in data["sessions"][-3:]:
        session.update(calendar_known_at=data["sessions"][-5]["open"],
                       calendar_expires_at=shift(data["sessions"][-1]["decision"], days=2))
    return data


def review(data, *, index=-2, listing=0, **changes):
    symbol = data["listings"][listing]
    signal, entry = data["sessions"][index], data["sessions"][index + 1]
    row = {"ticker": symbol["ticker"], "issuer": symbol["issuer"],
           "from": entry["date"], "through": entry["date"], "complete": True,
           "received_at": signal["close"], "reviewed_at": signal["decision"],
           "expires_at": shift(entry["decision"], hours=1),
           "source_expires_at": shift(entry["decision"], hours=2),
           "basis_expires_at": shift(entry["decision"], hours=3), **changes}
    data.setdefault("entry_reviews", []).append(row)
    return row


def market(data, index=-2, cutoff=None):
    return Evidence(_Manifest(data), date.fromisoformat(data["sessions"][index]["date"]), cutoff).market()


def signal(data, **kwargs):
    pick, = pick_stocks(market(data, **kwargs), ticker=data["listings"][0]["ticker"])["matches"]
    return pick["current"]["entry_review"]


def announce(data, **terms):
    listing = data["listings"][0]
    row = {"ticker": listing["ticker"], "issuer": listing["issuer"],
           "known_at": data["sessions"][-2]["decision"], "ex_date": data["sessions"][-1]["date"], **terms}
    data["actions"].append(row)
    return row


class QuoteWindowTests(unittest.TestCase):
    def test_review_expiring_at_open_has_no_time_for_a_quote(self):
        data = tape()
        entry = data["sessions"][-1]
        receipt = review(data, expires_at=entry["open"])
        row = signal(data)
        self.assertEqual((row["status"], row["reason"]), ("unavailable", "no_quote_window"))
        self.assertIsNone(row["expires_at"])
        self.assertEqual(row["coverage_expires_at"], shift(entry["open"]))
        strict = pick_stocks(market(data), require_entry_review=True)
        self.assertEqual(strict["matches"], [])
        self.assertEqual(strict["entry_checks"]["reasons"], {"no_quote_window": 1})
        self.assertEqual(strict["entry_checks"]["excluded"], 1)
        receipt["expires_at"] = shift(entry["open"], microseconds=1)
        allowed = signal(data)
        self.assertEqual(allowed["status"], "covered")
        self.assertEqual(allowed["opens_at"], shift(entry["open"]))
        self.assertEqual(allowed["expires_at"], receipt["expires_at"])
        self.assertEqual(allowed["coverage_expires_at"], receipt["expires_at"])

    def test_quote_bounds_only_shorten_the_ordinary_session(self):
        data = tape()
        review(data)
        entry = data["sessions"][-1]
        full = signal(data)
        self.assertEqual(full["opens_at"], shift(entry["open"]))
        self.assertEqual(full["coverage_expires_at"], shift(entry["close"]))
        entry.update(quote_open=shift(entry["open"], hours=-1), quote_close=shift(entry["close"], hours=1))
        wider = signal(data)
        self.assertEqual((wider["opens_at"], wider["expires_at"]), (full["opens_at"], full["expires_at"]))
        self.assertNotEqual(wider["review_id"], full["review_id"])
        entry["quote_close"] = shift(entry["close"], hours=2)
        extended = signal(data)
        self.assertEqual(extended["expires_at"], wider["expires_at"])
        self.assertNotEqual(extended["review_id"], wider["review_id"])
        entry.update(quote_open=shift(entry["open"], minutes=8), quote_close=shift(entry["close"], minutes=-5))
        narrow = signal(data)
        self.assertEqual(narrow["opens_at"], entry["quote_open"])
        self.assertEqual(narrow["expires_at"], entry["quote_close"])
        self.assertEqual(narrow["coverage_expires_at"], full["coverage_expires_at"])
        self.assertNotEqual(narrow["review_id"], wider["review_id"])

    def test_late_quote_open_must_precede_each_deadline_even_by_one_microsecond(self):
        data = tape()
        session = data["sessions"][-1]
        start = shift(session["open"], minutes=45)
        session.update(quote_open=start, quote_close=shift(start, hours=1))
        receipt = review(data, basis_expires_at=start)
        empty = signal(data)
        self.assertEqual(empty["reason"], "no_quote_window")
        self.assertEqual(empty["coverage_expires_at"], start)
        self.assertIsNone(empty["expires_at"])
        receipt["basis_expires_at"] = shift(start, microseconds=1)
        allowed = signal(data)
        self.assertEqual((allowed["status"], allowed["opens_at"]), ("covered", start))
        self.assertEqual(allowed["expires_at"], receipt["basis_expires_at"])
        self.assertNotEqual(allowed["review_id"], empty["review_id"])

    def test_disjoint_windows_do_not_roll_forward_to_a_later_opening(self):
        for side in ("preopen", "postclose"):
            with self.subTest(side=side):
                data = tape()
                friday, monday = data["sessions"][-2:]
                if side == "preopen":
                    friday.update(quote_open=shift(friday["open"], hours=-1), quote_close=friday["open"])
                else:
                    friday.update(quote_open=friday["close"], quote_close=shift(friday["close"], hours=1))
                expiry = monday["decision"]
                review(data, index=-3, through=monday["date"], expires_at=expiry,
                       basis_expires_at=expiry, source_expires_at=expiry)
                rejected = signal(data, index=-3)
                self.assertEqual(rejected["session"], friday["date"])
                self.assertEqual(rejected["reason"], "no_quote_window")
                self.assertEqual(rejected["coverage_expires_at"], shift(friday["close"]))
                self.assertIsNone(rejected["expires_at"])
                pick, = pick_stocks(market(data), require_entry_review=True)["matches"]
                self.assertEqual(pick["previous"]["entry_review"], rejected)
                self.assertEqual(pick["current"]["entry_review"]["session"], monday["date"])

    def test_calendar_review_cutoff_hides_later_quote_hours_and_digest(self):
        data = tape()
        review(data)
        session = data["sessions"][-1]
        later = shift(data["sessions"][-2]["decision"], microseconds=1)
        session["calendar_known_at"] = later
        original = pick_stocks(market(data))
        session.update(quote_open=shift(session["open"], minutes=1), quote_close=shift(session["close"], minutes=-1))
        self.assertEqual(pick_stocks(market(data)), original)
        visible = signal(data, cutoff=datetime.fromisoformat(later))
        self.assertEqual(visible["opens_at"], session["quote_open"])
        self.assertEqual(visible["expires_at"], session["quote_close"])

    def test_quote_hours_use_the_exchange_date_and_normalize_equivalent_offsets(self):
        data = tape("XTKS", "Asia/Tokyo", "JPY", 1, 100)
        review(data)
        session = data["sessions"][-1]
        # Sunday in UTC is already Monday in Tokyo.
        session.update(quote_open="2025-10-19T23:50:00Z", quote_close="2025-10-20T03:00:00Z")
        utc = signal(data)
        self.assertEqual(utc["opens_at"], "2025-10-20T00:00:00+00:00")
        self.assertEqual(utc["expires_at"], "2025-10-20T03:00:00+00:00")
        session.update(quote_open="2025-10-20T08:50:00+09:00", quote_close="2025-10-20T12:00:00+09:00")
        self.assertEqual(signal(data), utc)
        session["quote_close"] = "2025-10-20T15:00:00Z"  # Tuesday midnight in Tokyo
        with self.assertRaises(ValueError):
            market(data)

    def test_invalid_or_unreviewed_quote_hours_do_not_become_assumed_session_hours(self):
        for defect in ("start_only", "end_only", "equal", "reversed", "wrong_offset", "unreviewed"):
            with self.subTest(defect=defect), self.assertRaises(ValueError):
                data = tape()
                session = data["sessions"][-1]
                session.update(quote_open=session["open"], quote_close=session["close"])
                if defect == "start_only":
                    del session["quote_close"]
                elif defect == "end_only":
                    del session["quote_open"]
                elif defect == "equal":
                    session["quote_close"] = session["open"]
                elif defect == "reversed":
                    session["quote_close"] = shift(session["open"], microseconds=-1)
                elif defect == "wrong_offset":
                    session["quote_open"] = "2025-10-20T09:00:00-05:00"
                else:
                    del session["calendar_known_at"], session["calendar_expires_at"]
                market(data)


class EntryReviewTests(unittest.TestCase):
    def test_supplied_calendar_alone_does_not_establish_review_coverage(self):
        data = tape()
        missing = signal(data)
        self.assertEqual((missing["status"], missing["reason"]), ("unavailable", "review_missing"))
        self.assertIsNone(missing["expires_at"])
        review(data)
        checked = signal(data)
        self.assertEqual((checked["status"], checked["reason"]), ("covered", "covered"))
        self.assertEqual(checked["session"], data["sessions"][-1]["date"])
        self.assertNotEqual(checked["review_id"], missing["review_id"])

    def test_strict_mode_excludes_unreviewed_names(self):
        data = tape()
        report = pick_stocks(market(data), require_entry_review=True)
        self.assertEqual(report["matches"], [])
        checks = report["entry_checks"]
        self.assertTrue(checks["required"])
        self.assertEqual((checks["examined"], checks["covered"], checks["excluded"]), (1, 0, 1))
        self.assertEqual(checks["reasons"], {"review_missing": 1})

    def test_session_dates_are_local_and_the_next_close_caps_each_review(self):
        for venue in (("XLON", "Europe/London", "GBP", .01, 1), ("NSE", "Asia/Kolkata", "INR", 1, 1),
                      ("XTKS", "Asia/Tokyo", "JPY", 1, 100), ("XNAS", "America/New_York", "USD", 1, 1)):
            with self.subTest(exchange=venue[0]):
                data = tape(*venue)
                review(data)
                row = signal(data)
                self.assertEqual(row["status"], "covered")
                # Friday's signal is checked against the supplied Monday session.
                self.assertEqual(row["session"], "2025-10-20")
                self.assertEqual(row["expires_at"], shift(data["sessions"][-1]["close"]))
                self.assertEqual(row["actions"], [])
                self.assertIsInstance(row["review_id"], str)
                self.assertTrue(row["review_id"])

    def test_invisible_action_review_terms_and_future_prices_cannot_change_a_pick(self):
        data = tape()
        baseline = pick_stocks(market(data))
        decision = data["sessions"][-2]["decision"]
        later = shift(decision, microseconds=1)
        review(data, reviewed_at=later)
        announce(data, kind="bonus", numerator=1, denominator=1, known_at=later)
        data["bars"][-2]["volume"] = 1
        self.assertEqual(pick_stocks(market(data)), baseline)
        visible = signal(data, cutoff=datetime.fromisoformat(later))
        self.assertEqual((visible["status"], visible["reason"]), ("blocked", "action_announced"))
        self.assertNotEqual(visible["review_id"], baseline["matches"][0]["current"]["entry_review"]["review_id"])

    def test_previous_signal_keeps_its_own_cutoff_even_if_review_arrives_today(self):
        data = tape()
        prior, current = data["sessions"][-3:-1]
        review(data, index=-3, reviewed_at=shift(prior["decision"], microseconds=1))
        review(data)
        before = signal(data, index=-3)
        self.assertEqual(before["reason"], "review_missing")
        pick, = pick_stocks(market(data))["matches"]
        self.assertEqual(pick["previous"]["entry_review"], before)
        self.assertEqual(before["session"], current["date"])
        self.assertEqual(pick["current"]["entry_review"]["status"], "covered")
        self.assertFalse(pick_stocks(market(data), require_entry_review=True)["entry_checks"]["excluded"])

    def test_visible_announcement_blocks_with_or_without_a_complete_review(self):
        for terms in ({"kind": "split", "numerator": 2, "denominator": 1},
                      {"kind": "bonus", "numerator": 1, "denominator": 2}, {"kind": "dividend", "amount": 1.25}):
            with self.subTest(kind=terms["kind"]):
                data = tape()
                original = pick_stocks(market(data))["matches"][0]["current"]
                item = announce(data, **terms)
                self.assertEqual(signal(data)["status"], "blocked")
                review(data)
                now = pick_stocks(market(data))["matches"][0]["current"]
                self.assertEqual({k: v for k, v in now.items() if k != "entry_review"},
                                 {k: v for k, v in original.items() if k != "entry_review"})
                check = now["entry_review"]
                self.assertEqual((check["status"], check["reason"]), ("blocked", "action_announced"))
                self.assertIsNone(check["expires_at"])
                event, = check["actions"]
                self.assertEqual(event["kind"], terms["kind"])
                self.assertEqual(event["ex_date"], item["ex_date"])
                self.assertEqual(event["known_at"], shift(item["known_at"]))
                self.assertFalse(pick_stocks(market(data), require_entry_review=True)["matches"])

    def test_dividend_receipts_and_payment_dates_are_not_announcement_evidence(self):
        data = tape()
        review(data)
        event = announce(data, kind="dividend", amount=1.25)
        before = signal(data)
        entry = data["sessions"][-1]
        event.update(pay_date=entry["date"], settled_at=entry["close"], settlement_reviewed_at=entry["decision"])
        self.assertEqual(signal(data), before)
        self.assertTrue({"settled_at", "settlement_reviewed_at", "pay_date"}.isdisjoint(before["actions"][0]))

    def test_changed_share_ratio_changes_the_review_id_without_rewriting_historical_prices(self):
        data = tape()
        review(data)
        event = announce(data, kind="bonus", numerator=1, denominator=2)
        before = signal(data)
        first = market(data).signal_series(205)
        event["numerator"] = 3
        after = signal(data)
        self.assertEqual(before["reason"], after["reason"])
        self.assertNotEqual(before["review_id"], after["review_id"])
        self.assertEqual(first, market(data).signal_series(205))

    def test_changed_visible_announcement_during_sizing_cannot_publish_stale_coverage(self):
        data = tape()
        review(data)
        original = market(data)
        announce(data, kind="split", numerator=2, denominator=1)
        action, = market(data).evidence._source.actions
        levels = picks._levels

        def changed(*args, **kwargs):
            original.evidence._source.actions[:] = [action]
            return levels(*args, **kwargs)

        with patch.object(picks, "_levels", changed), self.assertRaises(ValueError):
            pick_stocks(original, require_entry_review=True)

    def test_latest_complete_review_wins_but_tied_conflicts_do_not(self):
        data = tape()
        cutoff = data["sessions"][-2]["decision"]
        older = review(data, reviewed_at=shift(cutoff, minutes=-1))
        old = signal(data)
        newer = review(data)
        current = signal(data)
        self.assertEqual(current["status"], "covered")
        self.assertNotEqual(old["review_id"], current["review_id"])
        data["entry_reviews"].append(deepcopy(newer))
        self.assertEqual(signal(data), current)
        data["entry_reviews"][-1]["complete"] = False
        disputed = signal(data)
        self.assertNotEqual(disputed["status"], "covered")
        self.assertIsNone(disputed["expires_at"])
        data["entry_reviews"].reverse()
        self.assertEqual(signal(data), disputed)
        data["entry_reviews"] = [older, dict(newer, complete=False)]
        self.assertNotEqual(signal(data)["status"], "covered")

    def test_a_newer_expired_review_never_restores_an_older_claim(self):
        data = tape()
        cutoff = data["sessions"][-2]["decision"]
        review(data, reviewed_at=shift(cutoff, minutes=-2))
        newest = review(data, reviewed_at=shift(cutoff, minutes=-1), expires_at=cutoff)
        expired = signal(data)
        self.assertEqual(expired["reason"], "review_expired")
        self.assertIsNone(expired["expires_at"])
        newest["expires_at"] = shift(cutoff, microseconds=1)
        early = signal(data)
        self.assertEqual(early["reason"], "no_quote_window")
        self.assertEqual(early["coverage_expires_at"], newest["expires_at"])
        self.assertIsNone(early["expires_at"])

    def test_each_of_the_review_clocks_can_shorten_the_window(self):
        for key in ("expires_at", "source_expires_at", "basis_expires_at", "calendar_expires_at"):
            with self.subTest(key=key):
                data = tape()
                receipt = review(data)
                row = data["sessions"][-1] if key == "calendar_expires_at" else receipt
                row[key] = shift(data["sessions"][-2]["decision"], minutes=3)
                early = signal(data)
                self.assertEqual(early["reason"], "no_quote_window")
                self.assertEqual(early["coverage_expires_at"], row[key])
                self.assertIsNone(early["expires_at"])
                row[key] = shift(data["sessions"][-1]["open"], minutes=3)
                self.assertEqual(signal(data)["expires_at"], row[key])

    def test_no_forward_session_or_reviewed_calendar_means_no_coverage(self):
        data = tape()
        missing = signal(data, index=-1)
        self.assertEqual(missing["reason"], "session_missing")
        self.assertIsNone(missing["session"])
        review(data)
        entry = data["sessions"][-1]
        entry["calendar_known_at"] = shift(data["sessions"][-2]["decision"], microseconds=1)
        self.assertEqual(signal(data)["reason"], "calendar_unavailable")
        del entry["calendar_known_at"], entry["calendar_expires_at"]
        self.assertEqual(signal(data)["reason"], "calendar_unavailable")

    def test_weekend_as_of_cannot_reuse_a_covered_friday_signal(self):
        data = tape()
        review(data)
        self.assertEqual(signal(data)["status"], "covered")
        saturday = date.fromisoformat(data["sessions"][-2]["date"]) + timedelta(days=1)
        view = Evidence(_Manifest(data), saturday, None).market()
        ticker = data["listings"][0]["ticker"]
        pick, = pick_stocks(view, ticker=ticker)["matches"]
        self.assertEqual(pick["current"]["reasons"], ["cutoff_missing"])
        current = pick["current"]["entry_review"]
        self.assertEqual(current["status"], "unavailable")
        self.assertIsNone(current["expires_at"])
        self.assertEqual(pick_stocks(view, ticker=ticker, require_entry_review=True)["matches"], [])

    def test_a_known_action_one_session_beyond_entry_does_not_change_coverage(self):
        data = tape()
        review(data, index=-3)
        before = signal(data, index=-3)
        self.assertEqual(before["status"], "covered")
        # Announced on Thursday, effective Monday. Friday's entry is unaffected.
        announce(data, kind="split", numerator=2, denominator=1, known_at=data["sessions"][-3]["decision"])
        self.assertEqual(signal(data, index=-3), before)
        self.assertEqual(signal(data)["status"], "blocked")

    def test_seven_local_days_are_allowed_but_eight_are_not(self):
        for delay in (7, 8):
            with self.subTest(days=delay):
                data = tape()
                entry = data["sessions"][-1]
                gap = timedelta(days=delay - 3)
                entry["date"] = (date.fromisoformat(entry["date"]) + gap).isoformat()
                for key in ("open", "close", "decision", "calendar_expires_at", "actions_reviewed_at"):
                    entry[key] = (datetime.fromisoformat(entry[key]) + gap).isoformat()
                del data["bars"][-2:]
                review(data)
                result = signal(data)
                self.assertEqual(result["status"] == "covered", delay == 7)
                self.assertEqual(result["expires_at"] is None, delay == 8)

    def test_review_must_cover_the_next_day_and_belong_to_this_issuer(self):
        data = tape()
        row = review(data, issuer="ANOTHER")
        self.assertNotEqual(signal(data)["status"], "covered")
        row["issuer"] = data["listings"][0]["issuer"]
        row["from"] = row["through"] = data["sessions"][-2]["date"]
        self.assertNotEqual(signal(data)["status"], "covered")
        row["through"] = data["sessions"][-1]["date"]
        self.assertEqual(signal(data)["status"], "covered")

    def test_reassignment_or_lot_change_matters_only_once_known(self):
        for change in ({"issuer": "OTHER"}, {"lot_size": 10}, {"eligible": False}):
            with self.subTest(change=change):
                data = tape()
                review(data)
                covered = signal(data)
                signal_day, entry = data["sessions"][-2:]
                current = data["listings"][0]
                successor = {**current, "from": entry["date"], **change,
                             "known_at": shift(signal_day["decision"], microseconds=1)}
                data["listings"].append(successor)
                self.assertEqual(signal(data), covered)
                successor["known_at"] = signal_day["decision"]
                current["through"] = signal_day["date"]
                changed = signal(data)
                self.assertNotEqual(changed["status"], "covered")
                self.assertIsNone(changed["expires_at"])
                self.assertNotEqual(changed["review_id"], covered["review_id"])

    def test_current_and_previous_csv_signals_have_no_inferred_action_inventory(self):
        source = market(tape())
        plain = Market(source.evidence.raw_bars, source.as_of, source.benchmark)
        pick, = pick_stocks(plain)["matches"]
        self.assertIsNone(pick["current"]["entry_review"])
        self.assertIsNone(pick["previous"]["entry_review"])

    def test_required_review_filters_before_limit_and_examples_stay_bounded(self):
        data = tape()
        first = data["listings"][0]
        bars = [r for r in data["bars"] if r["ticker"] == first["ticker"]]
        for n in range(1, 8):
            identity = {"ticker": f"XNAS:F{n}", "issuer": f"F{n}"}
            data["listings"].append({**first, **identity})
            data["bars"].extend({**row, **identity} for row in bars)
        baseline = pick_stocks(market(data), limit=8)
        last = baseline["matches"][-1]["ticker"]
        review(data, listing=next(i for i, r in enumerate(data["listings"]) if r["ticker"] == last))
        optional = pick_stocks(market(data), limit=1)
        self.assertEqual(optional["matches"][0]["ticker"], baseline["matches"][0]["ticker"])
        self.assertFalse(optional["entry_checks"]["required"])
        self.assertEqual(optional["entry_checks"]["excluded"], 0)
        strict = pick_stocks(market(data), limit=1, require_entry_review=True)
        self.assertEqual([r["ticker"] for r in strict["matches"]], [last])
        checks = strict["entry_checks"]
        self.assertEqual((checks["examined"], checks["covered"], checks["excluded"]), (8, 1, 7))
        self.assertEqual(checks["reasons"], {"review_missing": 7})
        self.assertEqual(len(checks["examples"]), 5)
        self.assertTrue(all(r["ticker"] != last and r["reason"] == "review_missing" for r in checks["examples"]))
