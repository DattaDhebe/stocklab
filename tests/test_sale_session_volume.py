"""Session readings on independent execution receipts, using only fictional fills."""

import unittest
from copy import deepcopy
from unittest.mock import patch

from tests import test_purchase_session_volume as fixtures
from tests.test_purchase_checks import automatic
from tests.test_sale_chain import records, stamp


class SaleSessionVolumeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PurchaseSessionVolumeTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.case = self.fixture.case
        self.book = self.case.book
        self.row = self.fixture.row

    def closed(self, code="B", *, buy=-60, sell=-20, purchase=80, volume=120, delay=1):
        check = self.fixture.another(code, purchase, buy)
        lot = self.book["lots"][-1]
        sold = stamp(self.fixture.bought, seconds=sell)
        lot["exit"] = dict(self.case.exit, id="sale-" + code, filled_at=sold, received_at=stamp(sold, seconds=delay))
        hold, fill = records(lot, stamp(sold, seconds=-5), "105", "2", "1")
        hold["id"] = fill["position_id"] = "hold-" + code
        fill["id"] = lot["exit"]["execution_id"] = "fill-" + code
        fill.update(session_volume=volume, volume=2)
        self.book["positions"].append(hold)
        self.book["executions"].append(fill)
        return check, fill, lot

    def test_lower_count_withholds_sale_without_removing_the_original_purchase_floor(self):
        _, fill, _ = self.closed(purchase=120, volume=119)
        report = self.case.audit()
        self.assertEqual(report["reasons"], {"sale_volume": 1, "purchase_volume": 1})
        self.assertEqual(report["chain"]["disputed_sales"], 2)
        for kind in ("price", "economic"):
            self.assertEqual(report[kind]["completed"], 0)
        self.assertEqual(self.row("B")["sale_volume"],
                         {"floor": 120, "reported": 119, "required": 4})
        self.assertEqual(self.row()["purchase_volume"]["floor"], 120)
        fill["session_volume"] = 120
        self.assertEqual(self.row("B")["status"], "completed")
        self.assertEqual(self.case.audit()["price"]["wins"], 1)

    def test_exit_can_raise_the_floor_for_another_approval_and_purchase(self):
        self.closed()
        self.assertEqual(self.row()["purchase_volume"],
                         {"stage": "purchase", "floor": 120, "reported": 100, "required": 6})
        automatic(self.fixture.current, 119)
        self.fixture.current["session_volume"] = 150
        self.assertEqual(self.row()["purchase_volume"]["stage"], "approval")
        automatic(self.fixture.current, 120)
        report = self.case.audit()
        self.assertEqual(report["economic"]["wins"], 2)
        for name in ("purchase_checks", "lots", "positions", "executions"):
            self.book[name].reverse()
        self.assertEqual(self.case.audit(), report)
        self.assertEqual(self.case.audit(limit=0)["review_id"], report["review_id"])

    def test_print_volume_is_separate_and_session_counts_remain_optional(self):
        _, fill, _ = self.closed(volume=None)
        fill["volume"] = 175
        baseline = self.case.audit()
        self.assertEqual(baseline["price"]["completed"], 2)
        self.assertEqual(self.row()["purchase_volume"]["floor"], 80)
        self.assertNotIn("sale_volume", self.row("B"))
        del fill["session_volume"]
        self.assertEqual(baseline["details"], self.case.audit()["details"])
        fill["session_volume"] = 174
        self.assertEqual(self.row("B")["reason"], "sale_volume")
        self.assertEqual(self.row("B")["sale_volume"]["required"], 175)
        fill["volume"] = 1
        self.assertEqual(self.row("B")["reason"], "execution_volume")
        del fill["volume"]
        self.assertEqual(self.row("B")["status"], "completed")

    def test_sale_without_a_purchase_inventory_still_requires_a_valid_session_count(self):
        del self.book["purchase_checks"]
        for count in (0, 1, -1, 1.5, 2.0, True, "100", 201, 10**15 + 1):
            with self.subTest(count=count):
                self.case.fill["session_volume"] = count
                self.case.unavailable("sale_volume")
        self.case.fill["session_volume"] = 2
        row = self.row()
        self.assertEqual(row["status"], "completed")
        self.assertEqual(row["sale_volume"], {"floor": None, "required": 2, "reported": 2})
        self.assertEqual(self.case.audit()["price"]["wins"], 1)

    def test_simultaneous_purchase_counts_as_shares_but_cannot_supply_an_earlier_reading(self):
        _, fill, _ = self.closed(sell=0, purchase=None, volume=5, delay=0)
        self.assertEqual(self.row("B")["reason"], "sale_volume")
        self.assertEqual(self.row("B")["sale_volume"], {"floor": None, "required": 6, "reported": 5})
        fill["session_volume"] = 130
        self.assertEqual(self.row()["status"], "completed")
        self.assertIsNone(self.row()["purchase_volume"]["floor"])
        self.fixture.another("C", 125, 30)
        self.assertEqual(self.row("C")["purchase_volume"]["floor"], 130)

    def test_later_sale_count_requires_the_sale_receipt_as_well_as_the_print(self):
        _, fill, lot = self.closed(delay=21)
        fill["received_at"] = stamp(fill["print_at"], seconds=1)
        self.assertEqual(self.row()["status"], "completed")
        self.assertEqual(self.row()["purchase_volume"]["floor"], 80)
        lot["exit"]["received_at"] = self.fixture.bought
        self.assertEqual(self.row()["reason"], "purchase_volume")
        lot["exit"]["received_at"] = stamp(self.fixture.bought, microseconds=1)
        self.assertEqual(self.row()["status"], "completed")
        fill["received_at"] = stamp(self.fixture.bought, seconds=2)
        self.assertEqual(self.row("B")["reason"], "chain_clock")

    def test_distinct_sales_share_only_valid_received_counts_even_without_purchase_checks(self):
        self.closed(buy=-100, sell=-70, volume=150)
        _, fill, _ = self.closed("C", buy=-50, volume=140)
        del self.book["purchase_checks"]
        self.assertEqual(self.row("C")["sale_volume"], {"floor": 150, "required": 8, "reported": 140})
        self.assertEqual(self.row("C")["reason"], "sale_volume")
        fill["session_volume"] = 150
        self.assertEqual(self.case.audit()["price"]["completed"], 3)

    def test_delayed_earlier_sale_cannot_lower_the_highest_verified_count(self):
        self.closed(buy=-105, sell=-80, volume=120, delay=60)
        self.closed("C", buy=-66, sell=-45, volume=150)
        self.assertEqual(self.row("B")["status"], "completed")
        self.assertEqual(self.row("C")["status"], "completed")
        self.assertEqual(self.row()["purchase_volume"]["floor"], 150)

    def test_sale_with_excessive_charges_cannot_raise_a_later_minimum(self):
        _, fill, lot = self.closed(volume=170)
        fill["fee"] = "203"
        lot["exit"].update(fee="203", reported_price_pnl="-201", reported_price_return_pct="-100.5")
        self.assertEqual(self.row("B")["reason"], "charges_exceed_proceeds")
        self.assertEqual(self.row()["purchase_volume"]["floor"], 80)
        self.assertEqual(self.case.audit()["price"]["wins"], 1)

    def test_rejected_purchase_or_disputed_execution_cannot_raise_the_floor(self):
        check, fill, _ = self.closed(volume=170)
        check["quantity"] += 1
        self.assertEqual(self.row("B")["reason"], "purchase_unverified")
        self.assertIsNone(self.row()["purchase_volume"]["floor"])
        check["quantity"] -= 1
        fill["quantity"] += 1
        self.assertEqual(self.row("B")["reason"], "execution_mismatch")
        self.assertEqual(self.row()["purchase_volume"]["floor"], 80)
        fill["quantity"] -= 1
        self.book["executions"].append(deepcopy(fill))
        self.assertEqual(self.row("B")["reason"], "ambiguous_chain")
        self.assertEqual(self.row()["purchase_volume"]["floor"], 80)

    def test_purchase_dispute_stops_sale_processing_even_with_a_reading(self):
        self.case.fill["session_volume"] = 100
        self.fixture.current["quantity"] += 1
        with patch("stock_pick_lab.sale_chain._income") as holding, patch("stock_pick_lab.paper_sales._income") as sale:
            self.case.unavailable("purchase_unverified")
            holding.assert_not_called()
            sale.assert_not_called()

    def test_other_issuer_or_session_cannot_inherit_a_sale_floor(self):
        self.closed()
        self.assertEqual(self.row()["purchase_volume"]["floor"], 120)
        for code, changes in (("C", {"ticker": "XNAS:OTHER"}), ("D", {"issuer": "OTHER"})):
            self.fixture.another(code, 100, 60, **changes)
            self.assertIsNone(self.row(code)["purchase_volume"]["floor"])
        self.fixture.another("E", 100, 86400)
        self.assertIsNone(self.row("E")["purchase_volume"]["floor"])

    def test_receipt_after_cutoff_cannot_change_prior_views(self):
        original = self.case.audit(2)
        self.case.fill["session_volume"] = 0
        self.assertEqual(self.case.audit(2), original)
        self.case.unavailable("sale_volume")
        self.case.fill["session_volume"] = 2
        self.assertIsNone(self.row()["sale_volume"]["floor"])


if __name__ == "__main__":
    unittest.main()
