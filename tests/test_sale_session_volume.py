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

    def test_sale_reusing_a_consumed_trade_cannot_raise_another_lots_volume_floor(self):
        _, fill, _ = self.closed()
        event = {k: fill[k] for k in ("lot_id", "entry_id", "opened_at", "issuer", "ticker",
                                      "quantity", "price", "received_at")}
        event.update(id="review", kind="hold", event_at=fill["print_at"])
        self.book["holding_events"] = [event]
        self.assertEqual(self.row("B")["reason"], "holding_clock")
        self.assertEqual(self.row()["purchase_volume"]["floor"], 80)
        self.assertEqual(self.case.audit()["price"]["completed"], 1)
        event["event_at"] = stamp(fill["print_at"], microseconds=-1)
        self.assertEqual(self.row("B")["status"], "completed")
        self.assertEqual(self.row()["purchase_volume"]["floor"], 120)

    def test_a_later_check_cannot_use_an_older_trade_and_then_allow_a_new_sale(self):
        self.case.fill["session_volume"] = 125
        short = self.hold_short()
        at = stamp(short["event_at"], microseconds=1)
        event = self.case.holding_event(event_at=at, received_at=at, price="100")
        self.case.unavailable("holding_clock")
        event["event_at"] = stamp(short["event_at"], microseconds=-1)
        self.assertEqual(self.case.audit()["economic"]["completed"], 1)
        retry = dict(event, id="again", kind="unfilled_exit", received_at=short["received_at"],
                     event_at=stamp(event["event_at"], microseconds=-1))
        self.book["holding_events"].append(retry)
        self.case.unavailable("holding_clock")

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

    def hold_short(self, *, lot=None, **changes):
        lot = lot or self.case.lot
        event = stamp(lot["exit"]["filled_at"], seconds=-7)
        record = {"id": "hidden-check", "lot_id": lot["id"], "entry_id": lot["entry"]["id"],
                  "ticker": lot["ticker"], "issuer": lot["issuer"], "opened_at": lot["entry"]["received_at"],
                  "event_at": event, "received_at": stamp(event, seconds=1), "quantity": 2, "session_volume": 1}
        record.update(changes)
        self.book.setdefault("holding_shortages", []).append(record)
        return record

    def test_missing_total_after_holding_shortage_cannot_be_replaced_by_print_size(self):
        self.hold_short()
        self.case.fill["volume"] = 5
        for count in (None, 4, 201):
            self.case.fill["session_volume"] = count
            self.case.unavailable("sale_volume")
        self.case.fill["session_volume"] = 5
        report = self.case.audit()
        self.assertEqual(report["economic"]["wins"], 1)
        self.assertEqual(self.row()["holding_volume"], {"checks": 1, "sale_session_checks": 1,
                                                       "last_reported": 1, "last_required": 2})
        self.assertEqual(report["chain"]["holding_shortages"], 1)
        self.assertNotIn("hidden-check", str(report))
        self.assertEqual(self.case.audit(limit=0)["review_id"], report["review_id"])

    def test_older_or_repeated_exchange_print_cannot_be_reused_after_delayed_receipt(self):
        sold = self.case.exit["filled_at"]
        self.case.fill["session_volume"] = 150
        record = self.hold_short(received_at=stamp(sold, seconds=10), recovered_at=stamp(sold, seconds=30))
        for offset in (1, 0):
            record["event_at"] = stamp(sold, microseconds=offset)
            self.case.unavailable("holding_clock")
        record["event_at"] = stamp(sold, microseconds=-1)
        self.assertEqual(self.row()["status"], "completed")
        record["recovered_at"] = stamp(sold, seconds=9)
        self.case.unavailable("holding_unverified")

    def test_prior_session_shortage_does_not_block_later_exit_or_create_a_sale(self):
        self.hold_short(event_at=self.case.days[2]["close"], received_at=self.case.days[2]["close"])
        earlier = self.case.audit(2)
        self.assertEqual(earlier["states"], {"open": 1})
        self.assertIsNone(earlier["details"][0]["sale_labels"])
        self.assertEqual(self.row()["holding_volume"]["sale_session_checks"], 0)
        self.assertEqual(self.case.audit()["economic"]["wins"], 1)

    def test_delayed_hold_cannot_change_an_earlier_review_or_an_already_recorded_sale(self):
        self.book["holding_shortages"] = []
        baseline = self.case.audit()
        earlier = self.case.audit(2)
        rec = self.hold_short(received_at=stamp(self.case.exit["received_at"], microseconds=1))
        self.assertEqual(self.case.audit(2), earlier)
        self.assertEqual(self.case.audit(), baseline)
        rec["recovered_at"] = rec["received_at"]
        rec["received_at"] = self.case.exit["filled_at"]
        self.assertEqual(self.case.audit(), baseline)
        rec["recovered_at"] = self.case.exit["received_at"]
        self.case.unavailable("sale_volume")

    def test_shortage_requires_exact_purchase_and_complete_receipt(self):
        del self.book["purchase_checks"]
        self.case.fill["session_volume"] = 100
        rec = self.hold_short()
        for field, value in (("issuer", "OTHER"), ("entry_id", "different"), ("ticker", "XLON:TEST"),
                             ("quantity", True), ("quantity", 1), ("opened_at", self.case.entry["filled_at"]),
                             ("event_at", self.case.days[1]["open"]), ("session_volume", 2),
                             ("session_volume", None), ("session_volume", False),
                             ("event_at", stamp(self.case.days[2]["close"], seconds=1))):
            with self.subTest(field=field):
                self.book["holding_shortages"] = [{**rec, field: value}]
                self.case.unavailable("holding_unverified")
        self.book["holding_shortages"] = [rec, deepcopy(rec)]
        self.case.unavailable("holding_unverified")

    def test_same_day_fills_count_but_sale_requirement_cannot_cross_lots(self):
        _, fill, lot = self.closed(purchase=None, volume=None)
        self.hold_short(lot=lot, session_volume=3)
        self.assertEqual(self.row("B")["reason"], "sale_volume")
        self.assertEqual(self.row()["status"], "completed")
        fill["session_volume"] = 4
        self.assertEqual(self.row("B")["holding_volume"]["last_required"], 4)
        self.assertEqual(self.case.audit()["price"]["completed"], 2)

    def test_unmatched_prior_lot_is_counted_but_cannot_veto_the_current_holding(self):
        self.hold_short(lot_id="older", entry_id="purchase-older")
        report = self.case.audit()
        self.assertEqual(report["chain"]["unmatched_shortages"], 1)
        self.assertEqual(report["economic"]["completed"], 1)
        self.assertNotIn("holding_volume", self.row())

    def test_invalid_holding_inventory_or_envelope_fails_before_review(self):
        for inventory in (None, {}, 0, [None], [{"received_at": self.case.days[2]["close"]}]):
            self.book["holding_shortages"] = inventory
            with self.assertRaises(ValueError):
                self.case.audit()

    def test_retained_check_follows_the_split_only_from_its_effective_date(self):
        self.case.data["actions"] = [{"ticker": self.case.lot["ticker"], "issuer": "CITY", "kind": "split",
                                     "known_at": self.case.days[2]["close"], "ex_date": self.case.days[3]["date"],
                                     "numerator": 2, "denominator": 1}]
        for bar in self.case.data["bars"][6::2]:
            for name in ("open", "high", "low", "close"):
                bar[name] /= 2
        self.case.exit.update(quantity=4, price="50.5")
        self.case.fill.update(quantity=4, price="50.5", session_volume=4)
        rec = self.hold_short()
        self.case.unavailable("holding_unverified")
        rec.update(quantity=4, session_volume=3)
        self.hold_short(id="older", event_at=self.case.days[2]["close"], received_at=self.case.days[2]["close"])
        report = self.case.audit()
        self.assertEqual(report["price"]["completed"], 1)
        self.assertEqual(self.row()["holding_volume"], {"checks": 2, "sale_session_checks": 1,
                                                       "last_reported": 3, "last_required": 4})
        self.book["holding_shortages"].reverse()
        self.assertEqual(report, self.case.audit())


if __name__ == "__main__":
    unittest.main()
