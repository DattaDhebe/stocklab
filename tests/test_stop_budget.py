"""Whole-lot limits with separate entry losses and declines from the current mark."""

import json
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import localcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.portfolio_risk import review_risk
from tests.test_evidence import fixture
from tests.test_portfolio_risk import account, snapshot
from tests.test_quotes import SESSION, stamp

_OTHER = {"ticker": "XNAS:NEW", "issuer": "GROVE"}


def _pair(seconds=0, held=100, price=40, other=None):
    pair = snapshot(seconds, held)
    pair["listings"].append(_OTHER.copy())
    for side, mark in (("primary", price), ("secondary", price if other is None else other)):
        rows = pair[side]["quotes"]
        rows.append({**rows[0], **_OTHER, "price": mark})
    return pair


def _book(*pairs):
    data = account(*(pairs or [_pair()]))
    data.update(format=2, max_trade_risk_bps=300, max_open_risk_bps=560,
                max_exposure_bps=8000, proposal={**_OTHER, "quantity": 10, "stop": 35})
    data["positions"][0].update(entry=101, entry_cost=2, stop=96)
    return data


class StopBudgetTests(unittest.TestCase):
    def setUp(self):
        self.source = fixture(count=1)
        self.source["listings"].append({**self.source["listings"][0], **_OTHER})
        self.source.pop("cost_bps")
        self.source["charges"] = {
            "version": 1, "buy": [{"name": "purchase", "fixed": .145, "increment": .001}],
            "sell": [{"name": "sale", "fixed": 4.5, "increment": .01}],
        }
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "review.json"

    def review(self, data, prior=None, *, cutoff=None):
        market = Evidence(_Manifest(self.source), SESSION, cutoff).market()
        self.path.write_text(json.dumps(data) if isinstance(data, dict) else data, encoding="utf-8")
        return review_risk(market, self.path, prior_risk_id=prior)

    def test_incomplete_pair_keeps_the_other_trade_clock_across_restart(self):
        for retained, damaged in (("primary", "secondary"), ("secondary", "primary")):
            for issue in ("missing", "duplicate", "wrong_issuer", "late_receipt"):
                with self.subTest(retained=retained, issue=issue):
                    first, last = _pair(-3), _pair(0)
                    quotes = first[damaged]["quotes"]
                    if issue == "missing":
                        quotes.pop()
                    elif issue == "duplicate":
                        quotes.append(quotes[-1].copy())
                    elif issue == "wrong_issuer":
                        quotes[-1]["issuer"] = "ANOTHER"
                    else:
                        quotes[-1]["received_at"] = stamp(0)
                    saved = self.review(_book(first))
                    earlier = saved["reviews"][0]
                    self.assertEqual(earlier["entry_check"], "proposal_unavailable")
                    self.assertNotIn("proposal", earlier[retained])
                    for event in (stamp(-4), stamp(-3), "2025-01-05T11:59:57-05:00"):
                        last[retained]["quotes"][-1]["event_at"] = event
                        with self.assertRaisesRegex(ValueError, "advance its event"):
                            self.review(_book(first, last), saved["risk_id"])
                    # A new trade can be compared. A later receipt alone cannot help.
                    last[retained]["quotes"][-1]["event_at"] = stamp(-3, 1)
                    result = self.review(_book(first, last), saved["risk_id"])
                    self.assertEqual(result["reviews"][0], earlier)
                    self.assertGreater(result["reviews"][1]["joint_quantity"], 0)

    def test_held_trade_clock_survives_multiple_missing_reports(self):
        for retained, missing in (("primary", "secondary"), ("secondary", "primary")):
            first, mid, final = _pair(-10), _pair(-5), _pair(0)
            first[missing]["quotes"].pop(0)
            mid[missing]["quotes"].pop(0)
            final[retained]["quotes"][0]["event_at"] = stamp(-5)
            with self.subTest(side=retained), self.assertRaisesRegex(ValueError, "advance its event"):
                self.review(_book(first, mid, final))
            final[retained]["quotes"][0]["event_at"] = stamp(-4)
            result = self.review(_book(first, mid, final))
            self.assertIsNone(result["reviews"][0][retained])
            self.assertEqual(result["status"], "withheld")

    def test_unrelated_or_invalid_marks_do_not_advance_the_requested_trade(self):
        for issue in ("wrong_issuer", "ambiguous", "future", "outside_report", "missing_event"):
            first, last = _pair(-3), _pair(0)
            quotes = first["secondary"]["quotes"]
            if issue == "wrong_issuer":
                quotes[-1]["issuer"] = "ELSE"
            elif issue == "ambiguous":
                quotes.append(dict(quotes[-1], price=41))
            elif issue == "future":
                quotes[-1]["event_at"] = stamp(2)
            elif issue == "outside_report":
                quotes[-1]["received_at"] = stamp(0)
            else:
                del quotes[-1]["event_at"]
            last["secondary"]["quotes"][-1]["event_at"] = stamp(-3)
            with self.subTest(issue=issue):
                result = self.review(_book(first, last))
                self.assertGreater(result["reviews"][-1]["joint_quantity"], 0)

    def test_later_cutoff_cannot_repair_a_missed_action_review(self):
        session = self.source["sessions"][0]
        decision = datetime.fromisoformat(session["decision"])
        cutoff = decision + timedelta(minutes=2)
        for version in (1, 2):
            data = _book() if version == 2 else account(snapshot(0, 100))
            with self.subTest(version=version):
                session["actions_reviewed_at"] = decision.isoformat()
                self.assertEqual(self.review(data, cutoff=cutoff)["status"], "clear")
                session["actions_reviewed_at"] = (decision + timedelta(microseconds=1)).isoformat()
                self.assertEqual(self.review(data)["status"], "withheld")
                row = self.review(data, cutoff=cutoff)["reviews"][0]
                self.assertEqual(row["status"], "withheld")
                self.assertIsNone(row.get("joint_quantity"))
                self.assertIn("calendar_or_actions_unknown", row["reasons"])

    def test_exact_limits_and_distinct_stop_reserves(self):
        result = self.review(_book())
        self.assertEqual(result["format"], 2)
        self.assertFalse(result["trading_authority"])
        row = result["reviews"][0]
        self.assertEqual(row["entry_check"], "within_limits")
        self.assertEqual(row["joint_quantity"], 10)
        for name in ("primary", "secondary"):
            side = row[name]
            # Entry debit 1012, mark 1000, future proceeds 960 * .9995 - 4.50.
            self.assertEqual(side["positions"][0]["stop_proceeds"], "955.02")
            self.assertEqual(side["open_risk"], "56.98")
            self.assertEqual(side["mark_to_stop"], "44.98")
            self.assertEqual(side["limits"]["daily_loss"], "55.02")
            self.assertEqual(side["limits"]["open_risk"], "55.02")
            self.assertEqual(side["proposal"]["cash_required"], "400.345")
            self.assertEqual(side["proposal"]["loss_at_stop"], "55.02")

    def test_missing_opening_keeps_stop_estimates_but_cannot_size_a_proposal(self):
        data = _book(_pair(-60), _pair(held=96))
        data["opening_equity"] = None
        first, stopped = self.review(data)["reviews"]
        for row, loss in ((first, "44.98"), (stopped, "4.98")):
            self.assertEqual(row["entry_check"], "withheld")
            self.assertIsNone(row["joint_quantity"])
            self.assertIn("opening_equity_missing", row["reasons"])
            for side in ("primary", "secondary"):
                mark = row[side]
                self.assertEqual(mark["open_risk"], "56.98")
                self.assertEqual(mark["mark_to_stop"], loss)
                self.assertEqual(mark["positions"][0]["stop_reached"], row is stopped)
                self.assertIsNone(mark["daily_margin"])
                self.assertIsNone(mark["limits"])
                self.assertNotIn("proposal", mark)
        self.assertEqual(stopped["unresolved_holdings"], ["XNAS:007.A"])

    def test_missing_opening_and_unknown_costs_keep_breaches_without_reserves(self):
        self.source.pop("charges")
        data = _book(_pair(held=80))
        data["opening_equity"] = None
        result = self.review(data)
        row, = result["reviews"]
        self.assertEqual(result["first_breaches"], {"drawdown": row["compared_at"]})
        self.assertEqual(row["entry_check"], "suspended")
        self.assertIsNone(row["joint_quantity"])
        for side in ("primary", "secondary"):
            mark = row[side]
            self.assertEqual(mark["drawdown"], "200")
            self.assertTrue(mark["positions"][0]["stop_reached"])
            for key in ("daily_margin", "loss_from_open", "open_risk", "mark_to_stop", "limits"):
                self.assertIsNone(mark[key])
            self.assertNotIn("proposal", mark)

    def test_incomplete_holding_preserves_measured_suspension_after_recovery(self):
        for field in ("entry", "entry_cost", "stop"):
            with self.subTest(field=field):
                data = _book(_pair(-120, held=90), _pair(-60, held=80), _pair())
                data["positions"][0][field] = None
                review = self.review(data)
                first, second, last = review["reviews"]
                self.assertEqual(review["first_breaches"], {
                    "daily_loss": first["compared_at"], "drawdown": second["compared_at"]})
                self.assertEqual([r["primary"]["equity"] for r in review["reviews"]], ["1900", "1800", "2000"])
                for row in review["reviews"]:
                    self.assertEqual(row["status"], "suspended")
                    self.assertEqual(row["entry_check"], "suspended")
                    self.assertIsNone(row["joint_quantity"])
                    self.assertEqual(row["missing_holding_fields"], {"XNAS:007.A": [field]})
                    self.assertEqual(row["reasons"], ["holding_basis_missing"])
                    self.assertEqual(row["unresolved_holdings"], [] if field == "stop" else ["XNAS:007.A"])
                    for side in ("primary", "secondary"):
                        self.assertIsNone(row[side]["open_risk"])
                        self.assertIsNone(row[side]["limits"])
                        self.assertNotIn("proposal", row[side])
                mark = last["secondary"]["positions"][0]
                self.assertIs(mark["stop_reached"], None if field == "stop" else False)
                self.assertEqual(mark["entry_debit"], "1012" if field == "stop" else None)
                self.assertEqual(last["secondary"]["mark_to_stop"], None if field == "stop" else "44.98")

    def test_explicit_unknowns_withhold_sizing_and_repair_requires_new_history(self):
        data = _book()
        data["positions"][0].update(entry=None, entry_cost=None, stop=None)
        review = self.review(data)
        row = review["reviews"][0]
        self.assertEqual(row["missing_holding_fields"], {"XNAS:007.A": ["entry", "entry_cost", "stop"]})
        self.assertEqual(row["entry_check"], "withheld")
        self.assertLess(review["first_incomplete_at"], row["compared_at"])
        self.assertTrue(self.review(data, review["risk_id"])["prior_verified"])
        with self.assertRaisesRegex(ValueError, "prior"):
            self.review(_book(), review["risk_id"])
        self.assertEqual(self.review(_book())["reviews"][0]["joint_quantity"], 10)
        data["snapshots"][0]["secondary"]["quotes"].pop(0)
        row = self.review(data)["reviews"][0]
        self.assertIsNone(row["primary"])
        self.assertIn("XNAS:007.A/secondary_missing", row["reasons"])
        self.assertIsNone(row["joint_quantity"])

    def test_missing_prior_balance_and_cost_preserve_known_stop_without_equity(self):
        data = _book(_pair(held=96))
        data["prior_balances"] = []
        data["positions"][0]["entry_cost"] = None
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["reasons"], ["holding_basis_missing", "prior_balance_missing"])
        self.assertEqual(row["unresolved_holdings"], ["XNAS:007.A"])
        self.assertIsNone(row["secondary"])
        self.assertIsNone(row["joint_quantity"])
        data.pop("prior_balances")
        self.source.pop("charges")
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["secondary"]["equity"], "1960")
        self.assertIsNone(row["secondary"]["mark_to_stop"])
        self.assertIsNone(row["joint_quantity"])

    def test_missing_second_holding_does_not_turn_partial_risk_into_account_total(self):
        data = _book()
        data["positions"].append({**data.pop("proposal"), "entry": 41, "entry_cost": 0})
        data["positions"][0]["stop"] = None
        data["snapshots"][0]["listings"][0]["protection"] = {
            "signal_date": "2025-01-03", "observed_at": "2025-01-03T23:00:00Z", "input_id": "0" * 64,
            "stop": 95, "target": 105, "pending": "stop"}
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["entry_check"], "not_requested")
        self.assertEqual(row["protection"]["XNAS:007.A"]["trigger"], "stop")
        self.assertIsNone(row["primary"]["open_risk"])
        self.assertIsNone(row["primary"]["mark_to_stop"])
        self.assertIsNotNone(row["primary"]["positions"][1]["open_risk"])

    def test_only_explicit_null_is_unknown_and_never_for_proposal(self):
        for field in ("entry", "entry_cost", "stop"):
            data = _book()
            data["positions"][0].pop(field)
            with self.assertRaises(ValueError):
                self.review(data)
            for invalid in (False, "unknown", -1):
                data["positions"][0][field] = invalid
                with self.assertRaises(ValueError):
                    self.review(data)
        data = _book()
        data["proposal"]["stop"] = None
        with self.assertRaises(ValueError):
            self.review(data)

    def test_single_decimal_step_on_either_loss_floor(self):
        for limit in ("daily_loss", "drawdown"):
            data = _book()
            data.update(daily_loss_bps=500 if limit == "daily_loss" else 1000,
                        drawdown_bps=500 if limit == "drawdown" else 1000, max_open_risk_bps=1000)
            raw = json.dumps(data)
            with self.subTest(limit=limit), localcontext() as ctx:
                ctx.prec = 4
                self.assertEqual(self.review(raw)["reviews"][0]["joint_quantity"], 10)
                over = raw.replace('"cash": 940', '"cash": 939.' + '9' * 105)
                row = self.review(over)["reviews"][0]
                self.assertEqual(row["joint_quantity"], 9)
                self.assertEqual(row["primary"]["proposal"]["failed_limits"], [limit])
                self.assertEqual(row["entry_check"], "size_reduced")

    def test_pending_stop_blocks_other_stock_even_after_recovery(self):
        data = _book(_pair(-60, held=96), _pair())
        result = self.review(data)
        self.assertEqual(result["status"], "clear")
        for row in result["reviews"]:
            self.assertEqual(row["entry_check"], "protection_unresolved")
            self.assertIsNone(row["joint_quantity"])
            self.assertEqual(row["unresolved_holdings"], ["XNAS:007.A"])

    def test_fixed_and_variable_session_bills_match_independent_whole_lot_search(self):
        from fractions import Fraction as F

        self.source["listings"][1]["lot_size"] = 3
        self.source["charges"].update(version=2, session=[
            {"name": "duty", "bps": 31, "increment": .05}])

        def duty(value):
            return (value * 31 / 500 + F(1, 2)) // 1 * F(1, 20)

        for price in (38, 39, 40, 41):
            for limit in (100, 270, 800, 2000):
                data = _book(_pair(price=price))
                data.update(max_trade_risk_bps=limit, max_open_risk_bps=1000,
                            daily_loss_bps=1500, drawdown_bps=1500)
                data["proposal"]["quantity"] = 33
                side = self.review(data)["reviews"][0]["primary"]
                permitted = [0]
                for qty in range(3, 34, 3):
                    paid = qty * price * F("1.0005")
                    sold = qty * 35 * F(".9995")
                    charge = max(duty(paid) + duty(sold), duty(paid + sold))
                    loss = paid - sold + F("4.645") + charge
                    if paid + duty(paid) + F(".145") <= 600 and loss <= min(
                        F(2000 * limit, 10000), 200 - F("56.98") - duty(F("959.52"))
                    ):
                        permitted.append(qty)
                self.assertEqual(side["proposal"]["capacity"], max(permitted))

    def test_cash_is_spendable_and_a_trade_can_fail_multiple_ceilings(self):
        data = _book()
        data.update(cash=39, unpaid_income=961, max_trade_risk_bps=15, max_exposure_bps=5100)
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["joint_quantity"], 0)
        self.assertEqual(row["entry_check"], "below_lot")
        for name in ("primary", "secondary"):
            proposed = row[name]["proposal"]
            self.assertIsNone(proposed["sized"])
            self.assertEqual(proposed["next_lot_limits"], ["cash", "exposure", "trade_risk"])

    def test_two_sources_keep_the_lower_quantity_and_show_disagreement(self):
        data = _book(_pair(other=40.1))
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["entry_check"], "proposal_disagreement")
        self.assertEqual(row["primary"]["proposal"]["capacity"], 10)
        self.assertEqual(row["secondary"]["proposal"]["capacity"], 9)
        self.assertEqual(row["joint_quantity"], 9)
        data["proposal"]["stop"] = 40
        row = self.review(data)["reviews"][0]
        self.assertEqual(row["primary"]["proposal"]["check"], "stop_reached")
        self.assertEqual(row["joint_quantity"], 0)

    def test_missing_prices_costs_and_previous_breach_cannot_supply_joint_quantity(self):
        data = _book()
        missing = deepcopy(data)
        missing["snapshots"][0]["secondary"]["quotes"].pop()
        row = self.review(missing)["reviews"][0]
        self.assertEqual(row["entry_check"], "proposal_unavailable")
        self.assertIsNone(row["joint_quantity"])
        self.assertEqual(row["secondary"]["open_risk"], "56.98")
        self.assertNotIn("proposal", row["primary"])
        row = self.review(_book(_pair(-60, held=88), _pair()))["reviews"][-1]
        self.assertEqual(row["entry_check"], "suspended")
        self.assertIsNone(row["joint_quantity"])
        self.source.pop("charges")
        row = self.review(data)["reviews"][0]
        self.assertIsNone(row["joint_quantity"])
        self.assertEqual(row["entry_check"], "costs_unknown")
        self.assertEqual(row["primary"]["equity"], "2000")
        self.assertIsNone(row["primary"]["limits"])
        self.assertIsNone(row["primary"]["open_risk"])

    def test_gains_are_at_risk_without_an_entry_loss_and_no_proposal_is_required(self):
        data = _book(_pair(held=110))
        data.pop("proposal")
        pair = data["snapshots"][0]
        pair["listings"].pop()
        for side in ("primary", "secondary"):
            pair[side]["quotes"].pop()
        data["positions"][0].update(stop=101.75, entry=99.5, entry_cost=.7)
        result = self.review(data)
        json.dumps(result, allow_nan=False)
        row = result["reviews"][0]
        self.assertEqual(row["entry_check"], "not_requested")
        self.assertIsNone(row["joint_quantity"])
        self.assertEqual(row["primary"]["mark_to_stop"], "87.50875")
        self.assertEqual(row["primary"]["open_risk"], "87.50875")
        self.assertEqual(row["primary"]["limits"]["open_risk"], "30.09125")

    def test_replay_id_binds_exact_terms_and_unknown_inputs_fail(self):
        data = _book()
        pin = self.review(data)["risk_id"]
        self.assertTrue(self.review(data, pin)["prior_verified"])
        for field, value in (("max_trade_risk_bps", 310), ("max_open_risk_bps", 561),
                             ("max_exposure_bps", 7999)):
            with self.assertRaisesRegex(ValueError, "prior"):
                self.review(dict(data, **{field: value}), pin)
            for bad in (False, 0, 1.25, 10001):
                with self.assertRaises(ValueError):
                    self.review(dict(data, **{field: bad}))
        for change in ({"entry_cost": -1}, {"exit_cost": 0}, {"entry": True}, {"stop": 0}):
            with self.assertRaises(ValueError):
                self.review(dict(data, positions=[{**data["positions"][0], **change}]))
        for change in ({"issuer": "CITY"}, {"entry_cost": 0}, {"stop": .000000001}):
            with self.assertRaises(ValueError):
                self.review(dict(data, proposal={**data["proposal"], **change}))
        self.source["charges"]["sell"][0]["fixed"] = 4.51
        with self.assertRaisesRegex(ValueError, "prior"):
            self.review(data, pin)
