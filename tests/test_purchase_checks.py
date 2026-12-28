"""A sale cannot establish that its paper purchase had a valid approval."""

import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from tests import test_sale_chain as chain
from tests.test_sale_chain import stamp


def purchase(lot, volume=100, *, tag="A"):
    entry = lot["entry"]
    decision = {"id": f"approval-{tag}", "proposal_id": f"proposal-{tag}", "kind": "approval",
                "accepted": True, "ticker": lot["ticker"], "issuer": lot["issuer"],
                "observed_at": stamp(entry["filled_at"], seconds=-10)}
    history = {"proposal_id": decision["proposal_id"], "last_consumed_at": None,
               "recovered_at": stamp(entry["filled_at"], seconds=-5),
               "steps": [decision], "decisions": [deepcopy(decision)]}
    return {"lot_id": lot["id"], "entry_id": entry["id"], "ticker": lot["ticker"], "issuer": lot["issuer"],
            "received_at": entry["received_at"], "quantity": entry["quantity"], "session_volume": volume,
            "approval_id": decision["id"], "entry_history": history}


def automatic(check, volume=100):
    for source in ("steps", "decisions"):
        grant = check["entry_history"][source][0]
        grant["approval_quote"] = {"event_at": stamp(grant["observed_at"], seconds=-2),
                                   "received_at": stamp(grant["observed_at"], seconds=-1),
                                   "session_volume": volume}


class PurchaseChecksTests(unittest.TestCase):
    def setUp(self):
        case = self.case = chain.SaleChainTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.entry["filled_at"] = case.hold["entry_at"] = stamp(case.days[1]["open"], minutes=2)
        received = stamp(case.entry["filled_at"], seconds=1)
        case.entry["received_at"] = case.hold["opened_at"] = case.fill["opened_at"] = received
        self.check = purchase(case.lot)
        case.book["purchase_checks"] = [self.check]

    def test_manual_and_automatic_approvals_preserve_both_labels_without_exposing_receipts(self):
        self.check["session_volume"] = None
        manual = self.case.audit()
        automatic(self.check)
        self.check["session_volume"] = 100
        self.check["received_at"] = self.check["received_at"].replace("+00:00", "Z")
        checked = self.case.audit()
        self.assertNotEqual(manual["visible_book_id"], checked["visible_book_id"])
        for report in (manual, checked):
            self.assertEqual(report["price"]["wins"], 1)
            self.assertEqual(report["economic"]["wins"], 1)
            self.assertFalse(report["trading_authority"])
            self.assertNotRegex(json.dumps(report), "approval-A|proposal-A|approval_quote")

    def test_purchase_dispute_precedes_adjustments_and_sale_labels(self):
        self.check["quantity"] += 1
        with (patch("stock_pick_lab.sale_chain._income") as holding,
              patch("stock_pick_lab.paper_sales._income") as sale):
            self.case.unavailable("purchase_unverified")
            holding.assert_not_called()
            sale.assert_not_called()

    def test_volume_details_do_not_conflate_the_approval_with_required_shares(self):
        automatic(self.check, 100)
        for reading in (None, 99, 100):
            self.check["session_volume"] = reading
            report = self.case.audit()
            row, = report["details"]
            self.assertEqual(row["purchase_volume"], {"stage": "purchase", "floor": 100,
                                                        "required": 2, "reported": reading})
            self.assertEqual(row["reason"], None if reading == 100 else "purchase_volume")
            self.assertEqual(self.case.audit(limit=0)["review_id"], report["review_id"])
        self.check["quantity"] = False
        self.assertNotIn("purchase_volume", self.case.audit()["details"][0])

    def test_reported_total_cannot_exceed_completed_volume_at_approval_or_purchase(self):
        for earlier, final, stage in ((201, 201, "approval"), (200, 201, "purchase")):
            automatic(self.check, earlier)
            self.check["session_volume"] = final
            report = self.case.audit()
            self.assertEqual(report["reasons"], {"purchase_volume": 1})
            self.assertEqual(report["details"][0]["purchase_volume"]["stage"], stage)

    def test_visibility_and_duplicates_never_choose_a_convenient_purchase(self):
        checks = self.case.book["purchase_checks"]
        first = self.case.audit(4)
        later = dict(self.check, received_at=self.case.days[5]["close"])
        checks.append(later)
        self.assertEqual(first, self.case.audit(4))
        self.case.unavailable("purchase_ambiguous")
        checks.reverse()
        self.case.unavailable("purchase_ambiguous")
        checks.pop()
        self.assertEqual(self.case.audit(4)["reasons"], {"purchase_missing": 1})
        self.case.unavailable("purchase_unverified")
        checks.clear()
        self.case.unavailable("purchase_missing")
        checks.extend([self.check, deepcopy(self.check)])
        self.case.unavailable("purchase_ambiguous")

    def test_purchase_must_match_the_exact_fill_and_authorization(self):
        received = self.check["received_at"]
        for key, value in (("entry_id", "another-entry"), ("issuer", "ANOTHER"), ("ticker", "XNAS:007"),
                           ("approval_id", "another-grant"), ("quantity", True), ("quantity", 2.0),
                           ("received_at", stamp(received, microseconds=-1)),
                           ("received_at", stamp(received, microseconds=1))):
            with self.subTest(key=key, value=value):
                self.case.book["purchase_checks"] = [dict(self.check, **{key: value})]
                self.case.unavailable("purchase_unverified")

    def test_no_grant_without_two_consistent_copies_known_by_the_fill(self):
        for defect in ("steps", "decisions", "rejected", "other proposal", "late", "duplicate", "conflict",
                       "quote after decision"):
            check = purchase(self.case.lot)
            automatic(check)
            self.case.book["purchase_checks"] = [check]
            history = check["entry_history"]
            if defect in ("steps", "decisions"):
                history[defect].clear()
            elif defect == "conflict":
                history["decisions"][0]["approval_quote"]["session_volume"] = 90
            else:
                for source in ("steps", "decisions"):
                    grant = history[source][0]
                    if defect == "rejected":
                        grant.pop("approval_quote")
                        grant["accepted"] = False
                    elif defect == "other proposal":
                        grant["proposal_id"] = "different"
                    elif defect == "late":
                        grant["observed_at"] = self.case.entry["filled_at"].replace("+00:00", ".000000001Z")
                    elif defect == "duplicate":
                        history[source].append(deepcopy(grant))
                    else:
                        grant["approval_quote"]["received_at"] = stamp(grant["observed_at"], microseconds=1)
            with self.subTest(defect=defect):
                self.case.unavailable("purchase_unverified")

    def test_latest_grant_for_the_proposal_is_required_and_cannot_reverse_a_release(self):
        history = self.check["entry_history"]
        for source in ("steps", "decisions"):
            first = history[source][0]
            later = dict(first, id="replacement", observed_at=stamp(first["observed_at"], seconds=2))
            foreign = dict(first, proposal_id="other", observed_at=stamp(first["observed_at"], seconds=3))
            history[source].extend([later, foreign])
        history["decisions"].reverse()
        self.case.unavailable("purchase_unverified")
        self.check["approval_id"] = "replacement"
        self.assertEqual(self.case.audit()["price"]["wins"], 1)
        history["steps"].append(dict(first, id="released", kind="release",
                                      observed_at=stamp(first["observed_at"], seconds=1)))
        self.case.unavailable("purchase_unverified")

    def test_recovered_purchase_volume_cannot_repair_a_missing_or_lower_replacement_approval(self):
        automatic(self.check, 50)
        latest = []
        for source in ("steps", "decisions"):
            rows = self.check["entry_history"][source]
            latest.append(rows[0])
            for offset, volume in ((-20, 100), (-86400, 150)):
                grant = rows[0]
                event = stamp(grant["observed_at"], seconds=offset)
                quote = {"event_at": event, "received_at": stamp(event, seconds=1), "session_volume": volume}
                rows.append(dict(grant, id=f"previous-{volume}", observed_at=stamp(event, seconds=2),
                                 approval_quote=quote))
        self.case.unavailable("purchase_volume")
        for grant in latest:
            grant["approval_quote"]["session_volume"] = None
        self.case.unavailable("purchase_volume")
        for grant in latest:
            grant["approval_quote"]["session_volume"] = 100
        self.assertEqual(self.case.audit()["economic"]["wins"], 1)
        for amount in (None, 0, 1, 50, 99):
            with self.subTest(amount=amount):
                self.check["session_volume"] = amount
                self.case.unavailable("purchase_volume")
        for grant in latest:
            del grant["approval_quote"]
        self.check["session_volume"] = 99
        self.case.unavailable("purchase_volume")
        self.check["session_volume"] = 100
        self.assertEqual(self.case.audit()["price"]["wins"], 1)

    def test_manual_purchase_still_needs_enough_shares_for_earlier_same_day_fills(self):
        earlier = deepcopy(self.case.lot)
        earlier.update(id="previous", exit=None)
        early = stamp(self.case.entry["filled_at"], minutes=-1)
        earlier["entry"].update(id="prior-buy", quantity=3, filled_at=early, received_at=stamp(early, seconds=1))
        self.case.book["lots"].append(earlier)
        self.case.book["purchase_checks"].append(purchase(earlier, 3, tag="B"))
        self.check["session_volume"] = 4
        report = self.case.audit()
        self.assertEqual(report["states"], {"open": 1, "unavailable": 1})
        self.assertEqual(report["details"][-1]["purchase_volume"]["required"], 5)
        self.assertEqual(report["reasons"]["purchase_volume"], 1)
        self.assertEqual(report["price"]["completed"], 0)
        self.check["session_volume"] = 5
        report = self.case.audit()
        self.assertEqual(report["economic"]["wins"], 1)
        self.case.book["lots"].reverse()
        self.case.book["purchase_checks"].reverse()
        self.assertEqual(self.case.audit(), report)

    def earlier_sale(self):
        lot = deepcopy(self.case.lot)
        lot["id"] = "prior"
        event = stamp(self.case.days[0]["open"], minutes=1)
        sale = stamp(self.case.entry["filled_at"], minutes=-1)
        lot["entry"].update(id="prior-entry", quantity=3, filled_at=event, received_at=stamp(event, seconds=1))
        lot["exit"].update(id="prior-sale", quantity=3, filled_at=sale, received_at=stamp(sale, seconds=1))
        hold, fill = chain.records(lot, self.case.days[0]["close"], "105", "3", "1")
        hold["id"] = fill["position_id"] = "prior-hold"
        fill["id"] = lot["exit"]["execution_id"] = "prior-fill"
        check = purchase(lot, 3, tag="B")
        book = self.case.book
        book["lots"].append(lot)
        book["positions"].append(hold)
        book["executions"].append(fill)
        book["purchase_checks"].append(check)
        return check

    def test_previous_sale_counts_toward_session_volume_but_yesterdays_purchase_does_not(self):
        self.earlier_sale()
        self.check["session_volume"] = 4
        report = self.case.audit()
        self.assertEqual(report["states"], {"completed": 1, "unavailable": 1})
        self.assertEqual(report["details"][-1]["reason"], "purchase_volume")
        self.assertEqual(report["price"]["wins"], 1)
        self.check["session_volume"] = 5
        self.assertEqual(self.case.audit()["economic"]["wins"], 2)

    def test_one_grant_cannot_support_two_different_purchases(self):
        prior = self.earlier_sale()
        self.check.update(approval_id=prior["approval_id"], entry_history=deepcopy(prior["entry_history"]))
        report = self.case.audit()
        self.assertEqual(report["reasons"], {"purchase_ambiguous": 2})
        self.assertEqual(report["price"]["without_result"], 2)
        self.assertEqual(report["economic"]["completed"], 0)
