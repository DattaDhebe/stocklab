"""Fictional action receipt clocks, issuer conflicts and immutable evidence prefixes."""

import unittest
from datetime import UTC, date, datetime

from stock_pick_lab.economics import evaluate_choices
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.snapshot import _record
from tests.test_evidence import fixture


def market(data):
    end = date.fromisoformat(data["sessions"][-1]["date"])
    return Evidence(_Manifest(data), end, None).market()


def capture(view):
    return _record(view, view.as_of, view.evidence.cutoff.isoformat(), 3, 5, None, economic=True)


class ActionTimeTests(unittest.TestCase):
    def test_rejected_action_date_binds_valuation_without_rewriting_original_signal(self):
        data = fixture(count=206)
        sessions = data["sessions"]
        action = {"ticker": data["listings"][0]["ticker"], "issuer": "OTHER", "kind": "split",
                  "numerator": 2, "denominator": 1, "known_at": sessions[200]["decision"]}
        data["actions"] = [action]
        views = []
        for index in (201, 205):
            action["ex_date"] = sessions[index]["date"]
            views.append(market(data))
        inside, after = views
        signal = capture(inside.at(199).market())
        self.assertEqual(signal, capture(after.at(199).market()))
        for view, reason in ((inside, "actions_unknown"), (after, "time")):
            outcome, = evaluate_choices(view, signal["choices"])["outcomes"]
            self.assertEqual(outcome["reason"], reason)
        self.assertNotEqual(inside.evidence.input_id, after.evidence.input_id)
        self.assertNotEqual(capture(inside)["record_sha256"], capture(after)["record_sha256"])

    def test_future_dividend_settlement_terms_are_invisible_even_on_a_rejected_action(self):
        data = fixture()
        sessions = data["sessions"]
        for issuer in ("CITY", "OTHER"):
            action = {"ticker": data["listings"][0]["ticker"], "issuer": issuer, "kind": "dividend",
                      "amount": .1, "ex_date": sessions[201]["date"], "known_at": sessions[200]["decision"]}
            data["actions"] = [action]
            original = capture(market(data))
            for pay, late in ((203, "2026-01-02T12:00:00Z"), (204, "2026-01-03T12:00:00Z")):
                action.update(pay_date=sessions[pay]["date"], settled_at=late)
                with self.subTest(issuer=issuer, payment=pay):
                    self.assertEqual(capture(market(data)), original)

    def inputs(self, field):
        data = fixture()
        sessions = data["sessions"]
        stamp = datetime.fromisoformat(sessions[204]["decision"]).astimezone(UTC).isoformat()[:-6]
        sessions[204]["decision"] = stamp + ".123456Z"
        if field == "actions_reviewed_at":
            return data, sessions[204], stamp
        action = {"ticker": data["listings"][0]["ticker"], "issuer": "CITY"}
        data["actions"] = [action]
        if field == "known_at":
            sessions[204]["actions_reviewed_at"] = sessions[204]["decision"]
            action.update(kind="split", numerator=2, denominator=1, ex_date=sessions[204]["date"])
        else:
            action.update(kind="dividend", amount=.1, known_at=sessions[200]["decision"],
                          ex_date=sessions[201]["date"], pay_date=sessions[204]["date"])
        return data, action, stamp

    def test_exact_microsecond_counts_but_a_later_receipt_stays_outside_the_decision(self):
        for field, on_time, delayed in (("actions_reviewed_at", "time", "actions_unknown"),
                                        ("known_at", "action_timing", "time"),
                                        ("settled_at", "time", "dividend_unresolved")):
            data, row, stamp = self.inputs(field)
            row[field] = stamp + ".123456Z"
            original = market(data)
            signal = capture(original.at(199).market())
            for suffix, expected in ((".123456000Z", on_time), (".123457000Z", delayed)):
                with self.subTest(field=field, suffix=suffix):
                    row[field] = stamp + suffix
                    view = market(data)
                    self.assertEqual(capture(view.at(199).market()), signal)
                    self.assertEqual(view.evidence.input_id == original.evidence.input_id, expected == on_time)
                    outcome, = evaluate_choices(view, signal["choices"])["outcomes"]
                    self.assertEqual(outcome["reason"], expected)

    def test_invalid_offsets_and_one_nanosecond_late_are_never_rounded_into_the_decision(self):
        for field in ("actions_reviewed_at", "known_at", "settled_at"):
            data, row, stamp = self.inputs(field)
            for suffix in (".123456001Z", ".123456+00:60"):
                row[field] = stamp + suffix
                with self.subTest(field=field, suffix=suffix), self.assertRaisesRegex(ValueError, "timestamp"):
                    market(data)
