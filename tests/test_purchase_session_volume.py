"""Session share counts carried between separately approved paper purchases."""

import unittest
from copy import deepcopy

from tests import test_purchase_checks as checks
from tests.test_sale_chain import records, stamp


def shortage(receipt, when, volume=15, **changes):
    item = {"id": "failed-try", "proposal_id": "earlier", "kind": "quote_refusal",
            "ticker": receipt["ticker"], "issuer": receipt["issuer"],
            "event_at": stamp(when, seconds=-3), "received_at": stamp(when, seconds=-1),
            "observed_at": when, "replaced_at": None,
            "shortage": {"session_volume": volume, "required_shares": volume + 7}, **changes}
    history = receipt["entry_history"]
    for source in ("steps", "decisions"):
        history[source].append(deepcopy(item))
    return history


def cancelled(receipt, when, volume=120):
    decision = {"proposal_id": "retired", "ticker": receipt["ticker"], "issuer": receipt["issuer"], "accepted": True}
    quote = {"event_at": stamp(when, seconds=-4), "received_at": stamp(when, seconds=-3), "session_volume": volume}
    history = receipt["entry_history"]
    for source in ("steps", "decisions"):
        history[source].extend([
            dict(decision, kind="approval", id="granted", approval_quote=deepcopy(quote),
                 observed_at=stamp(when, seconds=-2)),
            dict(decision, kind="cancellation", id="cancelled", observed_at=when),
        ])
    return history


class PurchaseSessionVolumeTests(unittest.TestCase):
    def setUp(self):
        fixture = checks.PurchaseChecksTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.case = fixture.case
        self.current = fixture.check
        self.bought = self.case.entry["filled_at"]

    def another(self, tag, volume, seconds=-60, *, delay=1, **updates):
        lot = deepcopy(self.case.lot)
        lot.update(id=tag, exit=None, **updates)
        when = stamp(self.bought, seconds=seconds)
        lot["entry"].update(id="entry-" + tag, filled_at=when, received_at=stamp(when, seconds=delay))
        receipt = checks.purchase(lot, volume, tag=tag)
        self.case.book["lots"].append(lot)
        self.case.book["purchase_checks"].append(receipt)
        return receipt

    def row(self, code="one"):
        return next(row for row in self.case.audit()["details"] if row["id"] == code)

    def test_cancellation_preserves_the_volume_limit_on_a_replacement_purchase_and_sale(self):
        cancelled(self.current, stamp(self.bought, seconds=-20))
        for amount in (None, 118, 119):
            self.current["session_volume"] = amount
            self.assertEqual(self.row()["reason"], "purchase_volume")
            self.assertEqual(self.row()["purchase_volume"]["floor"], 120)
            self.assertEqual(self.case.audit()["economic"]["completed"], 0)
            self.assertEqual(self.case.audit(1)["chain"]["conflicted_open_lots"], 1)
        self.current["session_volume"] = 120
        self.assertEqual(self.row()["status"], "completed")
        self.current["approval_id"] = "granted"
        self.assertEqual(self.row()["reason"], "purchase_unverified")

    def test_cancellation_after_the_new_approval_cannot_rewrite_its_history(self):
        checks.automatic(self.current, 80)
        self.current["session_volume"] = 120
        history = cancelled(self.current, stamp(self.bought, seconds=-10))
        row = self.row()
        self.assertEqual(row["reason"], "purchase_volume")
        self.assertEqual(row["purchase_volume"]["stage"], "approval")
        for source in ("steps", "decisions"):
            history[source][-1]["observed_at"] = stamp(self.bought, seconds=-10).replace("+00:00", ".000000001Z")
        self.assertEqual(self.row()["status"], "completed")
        self.assertEqual(self.row()["purchase_volume"]["floor"], 120)

    def test_a_cancelled_approval_cannot_be_used_across_sessions_or_without_a_matching_record(self):
        history = cancelled(self.current, stamp(self.bought, seconds=-86420))
        self.assertEqual(self.row()["status"], "completed")
        cancelled(self.current, stamp(self.bought, seconds=-25))
        for source in ("steps", "decisions"):
            for item in history[source][-2:]:
                item["proposal_id"] = "next"
        history["steps"].pop(-2)
        self.assertEqual(self.row()["reason"], "purchase_unverified")

    def test_manual_approval_needs_a_new_count_after_another_request_was_short(self):
        shortage(self.current, stamp(self.bought, seconds=-20))
        for count in (None, 14):
            self.current["session_volume"] = count
            row = self.row()
            self.assertEqual(row["reason"], "purchase_volume")
            self.assertEqual(row["purchase_volume"]["floor"], 15)
            self.assertEqual(row["purchase_volume"]["required"], 2)
        self.current["session_volume"] = 15
        self.assertEqual(self.row()["status"], "completed")

    def test_earlier_fills_and_a_higher_approval_still_count_after_shortage(self):
        self.another("B", 60)
        shortage(self.current, stamp(self.bought, seconds=-20), 65)
        checks.automatic(self.current, 64)
        row = self.row()
        self.assertEqual(row["reason"], "purchase_volume")
        self.assertEqual(row["purchase_volume"]["stage"], "approval")
        self.assertEqual(row["purchase_volume"]["required"], 4)
        self.assertEqual(row["purchase_volume"]["floor"], 65)
        checks.automatic(self.current, 110)
        self.assertEqual(self.row()["purchase_volume"]["floor"], 110)
        self.current["session_volume"] = 110
        self.assertEqual(self.row()["status"], "completed")

    def test_approval_cannot_reuse_a_refused_trade_or_see_a_later_decision(self):
        checks.automatic(self.current, 55)
        history = shortage(self.current, stamp(self.bought, seconds=-12), 50)
        self.assertEqual(self.row()["reason"], "purchase_unverified")
        for source in ("steps", "decisions"):
            history[source][-1]["observed_at"] = stamp(self.bought, seconds=-8)
            history[source][-1]["shortage"] = {"session_volume": 70, "required_shares": 72}
        self.assertEqual(self.row()["status"], "completed")
        self.assertEqual(self.row()["purchase_volume"]["floor"], 70)

    def test_a_later_replacement_does_not_rewind_an_earlier_approval(self):
        checks.automatic(self.current, 55)
        history = shortage(self.current, stamp(self.bought, seconds=-20), 50,
                           replaced_at=stamp(self.bought, seconds=-9))
        self.assertEqual(self.row()["status"], "completed")
        for source in ("steps", "decisions"):
            history[source][-1]["replaced_at"] = self.bought
        self.assertEqual(self.row()["reason"], "purchase_unverified")

    def test_ambiguous_shortages_cannot_clear_and_prior_days_do_not_carry(self):
        history = shortage(self.current, stamp(self.bought, seconds=-20))
        original = deepcopy(history)
        for defect in ("steps", "decisions", "clock", "count", "request", "amount", "future"):
            with self.subTest(defect=defect):
                history = self.current["entry_history"] = deepcopy(original)
                second = history["decisions"][-1]
                if defect in ("steps", "decisions"):
                    history[defect].pop()
                elif defect == "clock":
                    second["received_at"] = None
                elif defect == "future":
                    second["observed_at"] = stamp(self.bought, seconds=2)
                elif defect == "count":
                    second["shortage"]["session_volume"] += 1
                elif defect == "request":
                    second["shortage"]["required_shares"] -= 1
                else:
                    second["shortage"]["session_volume"] = False
                self.assertEqual(self.row()["reason"], "purchase_unverified")
        self.current["entry_history"] = original
        for source in ("steps", "decisions"):
            original[source].pop()
        shortage(self.current, stamp(self.bought, seconds=-86420), 190)
        self.current["session_volume"] = None
        self.assertEqual(self.row()["status"], "completed")

    def test_shortage_in_an_earlier_verified_receipt_follows_the_listing(self):
        prior = self.another("B", 60)
        shortage(prior, stamp(self.bought, seconds=-80), 0)
        self.current["session_volume"] = None
        report = self.case.audit()
        self.assertEqual(self.row("B")["status"], "open")
        self.assertEqual(self.row()["reason"], "purchase_volume")
        self.assertEqual(self.row()["purchase_volume"]["shortage_floor"], 0)
        for records_name in ("lots", "purchase_checks"):
            self.case.book[records_name].reverse()
        self.assertEqual(report, self.case.audit())
        self.current["session_volume"] = 75
        checks.automatic(self.current, None)
        self.assertEqual(self.row()["purchase_volume"]["stage"], "approval")
        checks.automatic(self.current, 60)
        self.assertEqual(self.row()["status"], "completed")

    def test_a_verified_sale_keeps_the_purchase_requirement_for_the_next_lot(self):
        receipt = self.another("B", 60)
        shortage(receipt, stamp(self.bought, seconds=-80), 30)
        prior = self.case.book["lots"][-1]
        sold = stamp(self.bought, seconds=-20)
        prior["exit"] = dict(self.case.exit, id="out", filled_at=sold, received_at=stamp(sold, seconds=1))
        hold, fill = records(prior, stamp(sold, seconds=-10), "105", "2", "1")
        hold["id"] = fill["position_id"] = "earlier-hold"
        fill["id"] = prior["exit"]["execution_id"] = "earlier-sale"
        fill["session_volume"] = 70
        self.case.book["positions"].append(hold)
        self.case.book["executions"].append(fill)
        self.current["session_volume"] = None
        self.assertEqual(self.row("B")["status"], "completed")
        self.assertEqual(self.row()["reason"], "purchase_volume")
        self.assertEqual(self.row()["purchase_volume"]["shortage_floor"], 30)
        self.assertEqual(self.row()["purchase_volume"]["floor"], 70)

    def test_later_or_disputed_receipts_cannot_backdate_a_shortage(self):
        prior = self.another("B", 60, delay=65)
        shortage(prior, stamp(self.bought, seconds=-80))
        disputed = self.another("C", 65, -45)
        shortage(disputed, stamp(self.bought, seconds=-70), id="second")
        disputed["quantity"] += 1
        later = self.another("D", 70, 30)
        shortage(later, stamp(self.bought, seconds=10), id="third")
        self.current["session_volume"] = None
        self.assertEqual(self.row()["status"], "completed")
        self.assertEqual(self.row("C")["reason"], "purchase_unverified")
        self.assertEqual(self.row("D")["status"], "open")

    def test_earlier_purchase_sets_a_minimum_even_when_all_fills_fit(self):
        self.another("B", 120)
        report = self.case.audit()
        self.assertEqual(report["states"], {"open": 1, "unavailable": 1})
        self.assertEqual(report["reasons"]["purchase_volume"], 1)
        self.assertEqual(report["price"]["completed"], 0)
        self.assertEqual(report["economic"]["completed"], 0)
        self.assertEqual(self.row()["purchase_volume"],
                         {"stage": "purchase", "reported": 100, "floor": 120, "required": 4})
        for name in ("lots", "purchase_checks"):
            self.case.book[name].reverse()
        self.assertEqual(report, self.case.audit())
        self.current["session_volume"] = 120
        self.assertEqual(self.case.audit()["economic"]["wins"], 1)

    def test_lower_approval_is_disputed_even_if_the_purchase_recovers(self):
        self.another("B", 80)
        checks.automatic(self.current, 79)
        row = self.row()
        self.assertEqual(row["reason"], "purchase_volume")
        self.assertEqual(row["purchase_volume"],
                         {"stage": "approval", "required": 4, "reported": 79, "floor": 80})
        checks.automatic(self.current, 90)
        self.assertEqual(self.row()["purchase_volume"]["floor"], 90)

    def test_missing_or_lower_readings_cannot_overwrite_a_trusted_total(self):
        self.another("B", 150, -90)
        self.another("C", None, -60)
        self.another("D", 95, -30)
        self.assertEqual(self.row("C")["status"], "open")
        self.assertEqual(self.row("D")["reason"], "purchase_volume")
        self.assertEqual(self.row()["purchase_volume"]["floor"], 150)
        self.current["session_volume"] = None
        self.assertEqual(self.row()["status"], "completed")
        checks.automatic(self.current, 150)
        self.assertEqual(self.row()["reason"], "purchase_volume")

    def test_late_receipts_do_not_rewrite_approval_or_purchase(self):
        self.another("B", 140, delay=62)
        self.assertIsNone(self.row()["purchase_volume"]["floor"])
        self.another("C", 90, -45, delay=43)
        checks.automatic(self.current, 80)
        row = self.row()
        self.assertEqual(row["status"], "completed")
        self.assertEqual(row["purchase_volume"]["floor"], 90)
        # A receipt at the new fill can support it, but only for an earlier purchase.
        self.another("D", 110, -30, delay=30)
        self.assertEqual(self.row()["purchase_volume"]["floor"], 110)

    def test_same_instant_fills_have_no_artificial_order(self):
        self.another("B", 160, 0, delay=0)
        self.another("C", 150, 0, delay=0)
        self.another("D", 120, 30)
        for code in ("B", "C", "one"):
            self.assertIsNone(self.row(code)["purchase_volume"]["floor"])
        self.assertEqual(self.row("D")["purchase_volume"]["floor"], 160)

    def test_same_day_sale_does_not_reset_purchase_total(self):
        self.another("B", 120)
        prior = self.case.book["lots"][-1]
        sold = stamp(self.bought, seconds=-20)
        prior["exit"] = dict(self.case.exit, id="prior-sale", filled_at=sold, received_at=stamp(sold, seconds=1))
        hold, fill = records(prior, stamp(sold, seconds=-10), "105", "2", "1")
        hold["id"] = fill["position_id"] = "prior-hold"
        fill["id"] = prior["exit"]["execution_id"] = "prior-fill"
        self.case.book["positions"].append(hold)
        self.case.book["executions"].append(fill)
        self.assertEqual(self.row("B")["status"], "completed")
        self.assertEqual(self.row()["purchase_volume"],
                         {"stage": "purchase", "required": 6, "reported": 100, "floor": 120})
        self.assertEqual(self.case.audit()["economic"]["completed"], 1)

    def test_other_session_listing_or_later_purchase_cannot_supply_a_floor(self):
        self.another("B", 180, -86400)
        self.another("C", 170, ticker="XNAS:008")
        self.another("D", 160, -45, issuer="DIFFERENT")
        self.another("E", 150, 30)
        first = self.row()
        self.assertEqual(first["status"], "completed")
        self.assertIsNone(first["purchase_volume"]["floor"])
        self.assertEqual(self.row("E")["purchase_volume"]["floor"], 100)

    def test_disputed_and_future_checks_do_not_create_or_replace_the_floor(self):
        self.another("B", 75, -100)
        disputed = self.another("C", 160, -80)
        disputed["quantity"] += 1
        duplicate = self.another("D", 170, -60)
        self.case.book["purchase_checks"].append(deepcopy(duplicate))
        self.another("E", 201, -40)
        self.assertEqual(self.row("C")["reason"], "purchase_unverified")
        self.assertEqual(self.row("D")["reason"], "purchase_ambiguous")
        self.assertEqual(self.row("E")["reason"], "purchase_volume")
        self.assertEqual(self.row()["purchase_volume"],
                         {"stage": "purchase", "required": 10, "floor": 75, "reported": 100})
        prefix = self.case.audit(4)
        self.case.book["purchase_checks"].append(dict(self.current, received_at=self.case.days[5]["close"]))
        self.assertEqual(self.case.audit(4), prefix)


if __name__ == "__main__":
    unittest.main()
