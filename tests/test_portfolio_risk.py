"""Fictional intraday paper accounts with independently timed marks."""

import json
import unittest
from copy import deepcopy
from decimal import ROUND_DOWN, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.portfolio_risk import review_risk
from tests.test_evidence import fixture
from tests.test_quotes import SESSION, reports, stamp


def snapshot(seconds, price, other=None):
    pair = reports()
    pair["compared_at"] = stamp(seconds + 5)
    for key, raw in (("primary", price), ("secondary", other if other is not None else price)):
        report = pair[key]
        report["reported_at"] = stamp(seconds + 2)
        report["quotes"][0].update(price=raw, received_at=stamp(seconds + 1), event_at=stamp(seconds))
    return pair


def account(*pairs):
    item = reports()["listings"][0]
    return {
        "format": 1, "synthetic": True, "session": str(SESSION), "currency": "USD",
        "cash": 940, "unpaid_income": 60, "opening_equity": 2000, "prior_peak": 2000,
        "daily_loss_bps": 500, "drawdown_bps": 1000, "max_gap_pct": 2,
        "positions": [{**item, "quantity": 10}],
        "proposal": {**item, "quantity": 5, "stop": 85, "entry_cost": 2, "exit_cost": 3},
        "snapshots": list(pairs),
    }


class RiskTests(unittest.TestCase):
    def setUp(self):
        self.source = fixture(count=1)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "paper.json"

    def review(self, data, pin=None):
        market = Evidence(_Manifest(self.source), SESSION, None).market()
        self.path.write_text(json.dumps(data) if isinstance(data, dict) else data, encoding="utf-8")
        original = self.path.read_bytes()
        result = review_risk(market, self.path, prior_risk_id=pin)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertNotIn(str(self.path), json.dumps(result, allow_nan=False))
        self.assertFalse(result["trading_authority"])
        return result

    def test_missing_opening_keeps_first_measured_drawdown_across_recovery_and_replay(self):
        data = account(snapshot(-180, 120), snapshot(-120, 98))
        data["opening_equity"] = None
        before = self.review(data)
        self.assertEqual(before["first_breaches"], {"drawdown": stamp(-115)})
        self.assertEqual(before["first_incomplete_at"], stamp(-10800))
        detail = before["first_breach_details"]["drawdown"]
        self.assertEqual((detail["at"], detail["basis"], detail["limit_bps"]), (stamp(-115), "paired_quotes", 1000))
        for side in ("primary", "secondary"):
            self.assertEqual(detail["measurements"][side], {
                "source_id": before["sources"][side], "equity": "1980", "reference": "2200",
                "loss": "220", "margin": "0",
            })
        data["snapshots"].extend([snapshot(-60, 80), snapshot(0, 130)])
        report = self.review(data, before["risk_id"])
        self.assertEqual(report["first_breach_details"], before["first_breach_details"])
        self.assertEqual(report["reviews"][:2], before["reviews"])
        self.assertEqual(report["reviews"][0]["status"], "withheld")
        self.assertEqual(report["status"], "suspended")
        for row in report["reviews"]:
            self.assertIn("opening_equity_missing", row["reasons"])
            self.assertEqual(row["entry_check"], row["status"])
            for side in ("primary", "secondary"):
                self.assertIsNone(row[side]["loss_from_open"])
                self.assertIsNone(row[side]["daily_margin"])
                self.assertNotIn("daily_loss", row[side]["breaches"])
                self.assertNotIn("proposal", row[side])
        for path in report["drawdown_history"].values():
            self.assertEqual((path["observations"], path["worst_at"]), (4, stamp(-55)))
            self.assertEqual((path["reference"], path["equity"], path["loss"]), ("2200", "1800", "400"))
            self.assertAlmostEqual(path["max_drawdown_pct"], 100 * 400 / 2200)
        for change in ({"opening_equity": 2000}, {"drawdown_bps": 2000}):
            with self.assertRaisesRegex(ValueError, "prior risk ID"):
                self.review({**data, **change}, before["risk_id"])

    def test_unknown_opening_requires_two_valid_marks_and_keeps_the_peaks_separate(self):
        missing = snapshot(-180, 150)
        missing["secondary"]["quotes"].clear()
        data = account(missing, snapshot(-120, 120, 119), snapshot(-60, 98), snapshot(0, 120))
        data["opening_equity"] = None
        del data["proposal"]
        report = self.review(data)
        self.assertEqual(report["status"], "withheld")
        self.assertIsNone(report["reviews"][0]["primary"])
        self.assertEqual(report["first_breach_details"], {})
        self.assertIn("loss_disagreement", report["reviews"][2]["reasons"])
        paths = report["drawdown_history"]
        self.assertEqual(paths["primary"]["observations"], 3)
        self.assertEqual(paths["primary"]["reference"], "2200")
        self.assertEqual(paths["secondary"]["reference"], "2190")
        self.assertEqual(paths["primary"]["max_drawdown_pct"], 10)
        data["snapshots"] = [missing]
        empty = self.review(data)
        self.assertIsNone(empty["drawdown_history"]["primary"]["max_drawdown_pct"])
        self.assertFalse(empty["first_breaches"])

    def test_unknown_opening_is_explicit_and_never_accepts_an_unusable_peak(self):
        data = account(snapshot(0, 100))
        for field, invalid in (("opening_equity", (0, False, -1, "missing")),
                               ("prior_peak", (0, None, True, -1, "2000"))):
            for value in invalid:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    self.review({**data, "opening_equity": None, field: value})
        del data["opening_equity"]
        with self.assertRaises(ValueError):
            self.review(data)

    def test_known_open_and_daily_breaches_retain_the_original_reference(self):
        data = account(snapshot(-60, 90), snapshot(0, 80))
        data["prior_peak"] = 2300
        result = self.review(data)
        details = result["first_breach_details"]
        self.assertEqual({k: v["at"] for k, v in details.items()}, result["first_breaches"])
        self.assertEqual(details["drawdown"]["basis"], "opening")
        self.assertEqual(details["drawdown"]["measurements"]["opening"], {
            "source_id": None, "reference": "2300", "equity": "2000", "loss": "300", "margin": "-70",
        })
        self.assertEqual(details["daily_loss"]["limit_bps"], 500)
        self.assertEqual(details["daily_loss"]["measurements"]["primary"]["reference"], "2000")
        self.assertEqual(details["daily_loss"]["measurements"]["primary"]["loss"], "100")

    def test_reprice_every_share_once_and_preserve_both_triggers_through_recovery_and_restart(self):
        data = account(snapshot(-180, 100), snapshot(-120, 90), snapshot(-60, 80), snapshot(0, 110))
        first = self.review(dict(data, snapshots=data["snapshots"][:1]))
        result = self.review(data, first["risk_id"])
        rows = result["reviews"]
        self.assertEqual(rows[0], first["reviews"][0])
        self.assertEqual([r["status"] for r in rows], ["clear", "suspended", "suspended", "suspended"])
        self.assertEqual([r["primary"]["equity"] for r in rows], ["2000", "1900", "1800", "2100"])
        self.assertEqual(rows[0]["primary"]["proposal"]["cash_required"], "502")
        self.assertEqual(rows[0]["primary"]["proposal"]["loss_at_stop"], "80")
        self.assertEqual(rows[0]["entry_check"], "within_limits")
        self.assertEqual(rows[-1]["entry_check"], "suspended")
        self.assertEqual(result["first_breaches"], {"daily_loss": stamp(-115), "drawdown": stamp(-55)})
        self.assertEqual(result["risk_id"], self.review(data, result["risk_id"])["risk_id"])

    def test_two_sources_have_independent_high_water_marks_and_disagreement_cannot_clear(self):
        data = account(snapshot(-120, 120, 119), snapshot(-60, 98), snapshot(0, 120))
        row = self.review(data)["reviews"][1]
        self.assertEqual(row["primary"]["peak"], "2200")
        self.assertEqual(row["secondary"]["peak"], "2190")
        self.assertEqual(row["primary"]["breaches"], ["drawdown"])
        self.assertEqual(row["secondary"]["breaches"], [])
        self.assertIn("loss_disagreement", row["reasons"])
        self.assertEqual(self.review(data)["status"], "withheld")

    def test_peak_only_both_limits_and_existing_opening_breach(self):
        data = account(snapshot(0, 100))
        data["prior_peak"] = 2300
        result = self.review(data)
        self.assertEqual(result["first_breaches"], {"drawdown": stamp(-10800)})
        data = account(snapshot(0, 80))
        self.assertEqual(set(self.review(data)["first_breaches"]), {"drawdown", "daily_loss"})

    def test_no_rounding_at_cash_stop_and_daily_boundaries(self):
        data = account(snapshot(0, 100))
        proposal = data["proposal"]
        proposal.update(quantity=9, entry_cost=40, stop=94)
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["entry_check"], "within_limits")
        raw = json.dumps(data).replace('"entry_cost": 40', '"entry_cost": 40.' + "0" * 95 + '1')
        self.assertEqual(self.review(raw)["reviews"][0]["entry_check"], "insufficient_cash")
        proposal["stop"] = 93
        self.assertEqual(self.review(data)["reviews"][0]["entry_check"], "loss_budget")
        data = account(snapshot(0, 90))
        raw = json.dumps(data).replace('"price": 90', '"price": 90.' + "0" * 95 + '1')
        with localcontext() as context:
            context.prec, context.rounding = 4, ROUND_DOWN
            self.assertEqual(self.review(raw)["status"], "clear")
            self.assertEqual(self.review(data)["status"], "suspended")

    def test_incomplete_pairs_never_reset_or_hide_earlier_trigger(self):
        for defect in ("missing", "event", "gap", "duplicate", "stale"):
            pair = snapshot(-60, 100)
            quotes = pair["secondary"]["quotes"]
            if defect == "missing":
                quotes.clear()
            if defect == "duplicate":
                quotes.append(quotes[0])
            if defect == "event":
                del quotes[0]["event_at"]
            if defect == "gap":
                quotes[0]["price"] = 103
            if defect == "stale":
                quotes[0]["event_at"] = stamp(-160)
            with self.subTest(defect=defect):
                result = self.review(account(pair, snapshot(0, 105)))
                self.assertIsNone(result["reviews"][0]["primary"])
                self.assertEqual(result["status"], "withheld")
                self.assertEqual(self.review(account(snapshot(-180, 90), pair, snapshot(0, 100)))["status"],
                                 "suspended")

    def test_many_holdings_and_proposal_omitted(self):
        data = account(snapshot(0, 100))
        del data["proposal"]
        extra = {"ticker": "XNAS:TWO", "issuer": "OTHER"}
        self.source["listings"].append({**self.source["listings"][0], **extra})
        data["positions"].append({**extra, "quantity": 3})
        pair = data["snapshots"][0]
        pair["listings"].append(extra)
        for key in ("primary", "secondary"):
            pair[key]["quotes"].append({**pair[key]["quotes"][0], **extra, "price": 10})
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["primary"]["equity"], "2030")
        self.assertEqual(row["entry_check"], "not_requested")
        pair["primary"]["quotes"].pop()
        self.assertEqual(self.review(data)["status"], "withheld")

    def test_new_listing_with_no_quote_cannot_mask_a_breach_on_existing_holdings(self):
        extra = {"ticker": "XNAS:TWO", "issuer": "OTHER"}
        self.source["listings"].append({**self.source["listings"][0], **extra})
        data = account(snapshot(-60, 100), snapshot(0, 90))
        data["proposal"].update(extra)
        for pair in data["snapshots"]:
            pair["listings"].append(extra)
        a, b = self.review(data)["reviews"]
        self.assertEqual(a["entry_check"], "proposal_unavailable")
        self.assertEqual(a["primary"]["equity"], "2000")
        self.assertIn("XNAS:TWO/secondary_missing", b["proposal_reasons"])
        self.assertEqual(b["entry_check"], "suspended")
        self.assertEqual(b["secondary"]["equity"], "1900")

    def test_retained_exit_is_visible_during_suspension_and_disallows_a_new_proposal(self):
        data = account(snapshot(-60, 100), snapshot(0, 90))
        for pair in data["snapshots"]:
            pair["listings"][0]["protection"] = {
                "signal_date": "2025-01-03", "observed_at": "2025-01-03T23:00:00Z", "input_id": "0" * 64,
                "stop": 95, "target": 105, "pending": "stop",
            }
        a, b = self.review(data)["reviews"]
        self.assertEqual(a["entry_check"], "protection_unresolved")
        self.assertEqual(b["entry_check"], "suspended")
        self.assertEqual(b["protection"]["XNAS:007.A"]["trigger"], "stop")
        del data["snapshots"][1]["listings"][0]["protection"]
        with self.assertRaisesRegex(ValueError, "protection"):
            self.review(data)

    def test_entry_disagreement_and_rechecking_a_previously_affordable_proposal(self):
        data = account(snapshot(-120, 100), snapshot(-60, 104, 105), snapshot(0, 106))
        data["proposal"].update(quantity=9, entry_cost=3, stop=95)
        a, b, c = self.review(data)["reviews"]
        self.assertEqual([a["entry_check"], b["entry_check"], c["entry_check"]],
                         ["within_limits", "proposal_disagreement", "insufficient_cash"])
        self.assertEqual(c["primary"]["proposal"]["cash_required"], "957")
        self.assertEqual(c["status"], "clear")

    def test_no_inventory_or_action_ambiguity_and_no_double_split(self):
        data = account(snapshot(0, 100))
        session = self.source["sessions"][0]
        review = session.pop("actions_reviewed_at")
        self.assertEqual(self.review(data)["status"], "withheld")
        session["actions_reviewed_at"] = review
        self.source["actions"] = [{**reports()["listings"][0], "kind": "split", "ex_date": str(SESSION),
                                   "numerator": 2, "denominator": 1, "known_at": stamp(-20000)}]
        self.assertEqual(self.review(data)["reviews"][0]["primary"]["equity"], "2000")
        self.source["actions"][0]["known_at"] = stamp(-60)
        self.assertEqual(self.review(data)["status"], "withheld")

    def test_checkpoints_detect_changed_early_evidence_thresholds_and_missing_history(self):
        data = account(snapshot(-120, 90), snapshot(0, 100))
        pin = self.review(data)["reviews"][0]["risk_id"]
        for changed in (dict(data, daily_loss_bps=501), dict(data, snapshots=data["snapshots"][1:]),
                        dict(data, cash=941), dict(data, proposal=dict(data["proposal"], quantity=3)),
                        account(snapshot(-120, 91), snapshot(0, 100))):
            with self.assertRaisesRegex(ValueError, "prior"):
                self.review(changed, pin)
        self.source["cost_bps"] += 1
        with self.assertRaisesRegex(ValueError, "prior"):
            self.review(data, pin)

    def test_source_swaps_clock_reuse_invalid_contracts_and_non_lots(self):
        data = account(snapshot(-120, 90), snapshot(0, 100))
        altered = deepcopy(data)
        pair = altered["snapshots"][1]
        pair["primary"], pair["secondary"] = pair["secondary"], pair["primary"]
        repeated = account(snapshot(-60, 90), snapshot(0, 100))
        repeated["snapshots"][1]["secondary"]["quotes"][0]["event_at"] = stamp(-60)
        for bad in (altered, repeated, dict(data, snapshots=data["snapshots"][::-1]), dict(data, cash=-1),
                    dict(data, positions=data["positions"] * 2), dict(data, prior_peak=1900),
                    dict(data, currency="GBP"), dict(data, daily_loss_bps=True), dict(data, max_gap_pct=101),
                    dict(data, positions=[]), dict(data, snapshots=[]), dict(data, previous_ok=True),
                    json.dumps(data).replace('"cash":', '"cash": 0, "cash":'), dict(data, unpaid_income="60")):
            with self.assertRaises(ValueError):
                self.review(bad)
        self.source["listings"][0]["lot_size"] = 10
        with self.assertRaisesRegex(ValueError, "lot"):
            self.review(data)
