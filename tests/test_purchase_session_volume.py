"""Session share counts carried between separately approved paper purchases."""

import unittest
from copy import deepcopy

from tests import test_purchase_checks as checks
from tests.test_sale_chain import records, stamp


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
