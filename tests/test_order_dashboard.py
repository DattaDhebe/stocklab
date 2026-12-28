"""Offline order summaries from a fictional account, with no embedded evidence."""

import unittest
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.economics import _terms
from stock_pick_lab.horizon_funding import FundingOptions, compare_accounts
from stock_pick_lab.order_dashboard import write_order_dashboard
from tests.test_dashboard import _Page
from tests.test_evidence import fixture
from tests.test_horizon_funding import market, offer
from tests.test_order_review import account, bar, history


def _report(*, mode="closed", **params):
    data = history()
    if mode == "closed":
        bar(data, 1, low=95)
    elif mode == "halted":
        del data["bars"][400]
    book, day = account(data, **params)
    if mode != "pending":
        book.close(day)
    benchmark = 1.1 if mode == "closed" else None
    account_data = book.report(day.as_of, benchmark)
    case = {"cohort": "all", "horizon": "swing", "costs": "normal", "allocation": "rank", "stop": "standard",
            "review": "none", "first_signal": "2025-10-09", "last_signal": "2025-10-09", "planned_dates": 1,
            "original": account_data, "benchmark_return_pct": benchmark,
            "order_review": {"original": book.order_report()}}
    return {"context": day.context(), "funded": {"currency": "USD", "initial_cash": 100000,
                                                "order_review": True, "scenarios": [case]}}


def _proposal_report(mode="closed"):
    data = fixture(count=270)
    data["cost_bps"] = 80
    # Only the smaller doubled-cost order fits on the first opening.
    data["bars"][253 * 2]["volume"] = 7800
    if mode == "halted":
        data["bars"][269 * 2]["volume"] = 80
    view = market(data)
    batches = {i: [offer(view, i, score="below_prior")] for i in (252, 254)}
    if mode == "empty":
        batches = {252: [], 254: []}
    if mode == "missing":
        del batches[254]
    terms = {k: _terms(view, None, 100000, i) for i, k in enumerate(("normal", "doubled"), 1)}
    funded = compare_accounts(view, (252, 254), {"swing": batches}, {"swing": 15}, terms,
                              100000, FundingOptions(), 0, set(), order_review=True)
    return {"context": view.context(), "funded": funded}


def _lot_report(mode="closed"):
    report = _report(mode=mode, detail=0)
    case = report["funded"]["scenarios"][0]
    order = case["order_review"]["original"]
    effect = {"net_change": "0", "removed_only": "0", "subsequent_change": "0", "drawdown_change_pp": 0.0}
    case["lot_comparison"] = {"original": {
        "filtered": deepcopy(case["original"]), "filtered_review": deepcopy(order),
        "effect": effect if mode == "closed" else None, "digest": "b" * 64}}
    return report


def _slot_report():
    report = _report()
    funded = report["funded"]
    funded["scenarios"][0]["planned_dates"] = 4
    choices = {"dates": 4, "eligible": 15, "priority_dates": 3, "membership_dates": 2,
               "list_changed": 2, "order_only": 1, "membership_changed": 1, "replacements": 2}
    funded["slot_screen"] = {"preliminary_costs": "normal", "reserves_cash": False, "swing": {
        "choices": {"all": choices}, "details": [{"ticker": "PRIVATE_CHOICE", "issuer": "PRIVATE_COMPANY"}]}}
    return report


def _mark_report():
    report = _report()
    mark = {
        "date": "2025-10-10", "sessions": 2, "excluded_sessions": 3, "settled": False,
        "equity_change": "1.25", "matched_cash_change": None,
        "shared": {"purchases": 1, "change": "-0.25"}, "added": {"purchases": 2, "change": "4.50"},
        "omitted": {"purchases": 1, "change": "-3"},
        "before": {"completed": 1, "open": 1}, "after": {"completed": 2, "open": 1},
    }
    report["funded"]["scenarios"][0]["slot_marks"] = {"affordable_vs_original": mark}
    return report


def _cost_report():
    report = _report()
    case, = report["funded"]["scenarios"]
    case["due"] = "2025-10-30"
    setting = {k: case[k] for k in ("cohort", "horizon", "allocation", "review", "stop", "first_signal",
                                    "last_signal", "planned_dates", "due")}
    change = {"normal_change": "12.25", "fee_effect": "-2", "slippage_effect": "0.5",
              "fixed_change": "10.75", "decision_effect": "-12.25", "doubled_change": "-1.5",
              "shared": "-3.25", "added": "1", "omitted": "-10"}
    same = dict.fromkeys(change, "0")
    accounts = {name: {"normal": {"completed": 1, "open": 1}, "doubled": {"completed": 1, "open": 1},
                       "details": [{"ticker": "PRIVATE_ORDER"}]} for name in ("original", "qualified", "affordable")}
    setting["common"] = {
        "date": "2025-10-13", "sessions": 3, "excluded_sessions": 2, "settled": False, "accounts": accounts,
        "comparisons": {"affordable_vs_original": change, "affordable_vs_qualified": dict(change),
                        "qualified_vs_original": same},
    }
    report["slot_review"] = {"cost_comparisons": {"policy": "shortlist-costs-v1", "training_allowed": False,
                                                 "digest": "PRIVATE_DIGEST", "settings": [setting]}}
    return report


class OrderDashboardTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "orders.html"

    def render(self, report):
        original = deepcopy(report)
        self.assertIsNone(write_order_dashboard(report, self.path))
        self.assertEqual(report, original)
        return self.path.read_text(encoding="utf-8")

    def test_cash_per_rank_pairs_same_account_in_both_cost_tabs(self):
        report = _proposal_report()
        report["funded"]["scenarios"].reverse()
        html = self.render(report)
        self.assertNotIn("XNAS:007.A", html)
        self.assertNotIn("CITY", html)
        doubled, idle, normal, other = html.split("<article")[1:]
        for panel in (normal, doubled):
            section = panel.split("Net cash per ranked proposal")[1].split("</section>")[0]
            for piece in ("2 ranked proposals", "Normal costs", "Doubled costs", "+10.43", "-33.87",
                          "-44.30", "USD", "Reserved", "Skipped", "Unfilled", "Completed"):
                self.assertIn(piece, section)
            self.assertEqual(section.count('class="mark-axis"'), 2)
            first, second = section.split("Doubled costs")
            self.assertIn("Reserved orders</dt><dd>2", first)
            self.assertIn("Unfilled orders</dt><dd>1", first)
            self.assertIn("Reserved orders</dt><dd>1", second)
            self.assertIn("Skipped proposals</dt><dd>1", second)
        for panel in (idle, other):
            section = panel.split("Net cash per ranked proposal")[1].split("</section>")[0]
            self.assertIn("0.00", section)
            self.assertIn("No completed sales", section)
            self.assertNotIn("-33.87", section)

    def test_cash_per_rank_separates_unfinished_missing_empty_and_legacy(self):
        for mode, message in (("halted", "Both accounts must settle"), ("missing", "Unknown proposal count"),
                              ("empty", "No ranked proposals")):
            self.path = self.path.with_name(mode + ".html")
            article = self.render(_proposal_report(mode)).split("<article")[1]
            section = article.split("Net cash per ranked proposal")[1].split("</section>")[0]
            self.assertIn(message, section)
            self.assertNotIn("mark-axis", section)
            self.assertNotIn("0.00", section)
        self.path = self.path.with_name("legacy.html")
        self.assertNotIn("Net cash per ranked proposal", self.render(_report()))

    def test_cash_per_rank_rejects_inconsistent_windows_counts_or_money(self):
        report = _proposal_report()
        for field, value in (("duplicate", None), ("due", None), ("ranks", 1), ("reserved", True),
                             ("skipped", 1), ("unfilled", 0), ("completed", 0), ("net", 0.0),
                             ("per_rank", float("nan")), ("per_rank", 0.0), ("change_per_rank", 0.0)):
            broken = deepcopy(report)
            settings = broken["funded"]["proposal_cash"]
            row, = settings
            account = row["accounts"]["original"]
            if field == "duplicate":
                settings.append(row)
            elif field in ("due", "ranks"):
                row[field] = value
            elif field == "change_per_rank":
                account[field] = value
            else:
                account["normal"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                write_order_dashboard(broken, self.path)
            self.assertFalse(self.path.exists())

    def test_shortlist_costs_use_one_common_close_and_all_three_comparisons(self):
        report = _cost_report()
        html = self.render(report)
        self.assertNotIn("PRIVATE_", html)
        page = _Page(html)
        text = " ".join(" ".join(page.text).split())
        for item in ("Shortlist cost comparison", "Partial", "2025-10-13", "3 sessions",
                     "2 later sessions excluded", "Affordable vs Original", "Affordable vs Qualified",
                     "Qualified vs Original", "Normal costs +12.25", "Fees -2.00", "Slippage +0.50",
                     "Same orders +10.75", "Decisions -12.25", "Doubled costs -1.50 USD",
                     "Shared -3.25", "Added +1.00", "Omitted -10.00", "Tie", "Hypothetical",
                     "all six accounts", "purchase side", "full return"):
            self.assertIn(item, text)
        self.assertEqual(sum(tag == "summary" for tag, _ in page.tags), 3)

    def test_shortlist_costs_separate_empty_settled_unavailable_and_legacy(self):
        report = _cost_report()
        setting, = report["slot_review"]["cost_comparisons"]["settings"]
        common = setting["common"]
        common.update(settled=True, date=setting["due"], excluded_sessions=0, sessions=16)
        for row in common["accounts"].values():
            for key in ("normal", "doubled"):
                row[key].update(completed=2, open=0)
        text = self.render(report)
        self.assertIn("All six accounts settled", text)
        self.assertIn("Tie", text)
        self.path = self.path.with_name("empty.html")
        for row in common["accounts"].values():
            for key in ("normal", "doubled"):
                row[key]["completed"] = 0
        for comparison in common["comparisons"].values():
            comparison.update(dict.fromkeys(comparison, "0"))
        html = self.render(report)
        self.assertIn("No purchases", html)
        self.assertNotIn("Tie", html)
        self.path = self.path.with_name("unavailable.html")
        setting["common"] = None
        self.assertIn("No close shared by all six accounts", self.render(report))
        self.path = self.path.with_name("legacy.html")
        del report["slot_review"]["cost_comparisons"]
        self.assertNotIn("Shortlist cost comparison", self.render(report))

    def test_shortlist_costs_match_only_the_active_setting_under_either_cost_schedule(self):
        report = _cost_report()
        cases = report["funded"]["scenarios"]
        cases.extend((dict(cases[0], costs="doubled"), dict(cases[0], cohort="later")))
        settings = report["slot_review"]["cost_comparisons"]["settings"]
        settings.insert(0, dict(settings[0], cohort="later", common=None))
        html = self.render(report)
        visible, stressed, later = html.split("<article")[1:]
        for panel in (visible, stressed):
            self.assertIn("Shortlist cost comparison", panel)
            self.assertIn("+10.75", panel)
        self.assertNotIn("+10.75", later)
        self.assertIn("No close shared by all six accounts", later)

    def test_shortlist_costs_idle_doubled_account_cannot_imply_a_tested_tie(self):
        report = _cost_report()
        common = report["slot_review"]["cost_comparisons"]["settings"][0]["common"]
        common["accounts"]["qualified"]["doubled"].update(completed=0, open=0)
        html = self.render(report)
        self.assertIn("Qualified had no doubled-cost purchases", html)
        self.assertNotIn("Tie at this close", html)

    def test_shortlist_costs_reject_duplicate_settings_and_inconsistent_pairs(self):
        for issue in ("duplicate", "setting", "pairs"):
            report = _cost_report()
            settings = report["slot_review"]["cost_comparisons"]["settings"]
            if issue == "duplicate":
                settings.append(deepcopy(settings[0]))
            elif issue == "setting":
                settings[0]["stop"] = "adverse"
            else:
                settings[0]["common"]["comparisons"]["qualified_vs_original"].update(
                    normal_change="1", fixed_change="1", doubled_change="1")
            with self.subTest(issue=issue), self.assertRaises(ValueError):
                write_order_dashboard(report, self.path)
            self.assertFalse(self.path.exists())

    def test_shortlist_costs_fail_closed_on_unreconciled_money_and_clocks(self):
        for key, value in (("fixed_change", "10.7500000000000000000000000000000001"), ("omitted", "-9.99"),
                           ("doubled_change", "-1.49"), ("fee_effect", True), ("sessions", 0),
                           ("settled", True), ("date", "2025-11-30"), ("training_allowed", True)):
            report = _cost_report()
            costs = report["slot_review"]["cost_comparisons"]
            common = costs["settings"][0]["common"]
            row = costs if key in costs else common if key in common else common["comparisons"]["affordable_vs_original"]
            row[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                write_order_dashboard(report, self.path)
            self.assertFalse(self.path.exists())

    def test_partial_slot_comparison_uses_only_the_shared_close_and_aggregates(self):
        report = _mark_report()
        marks = report["funded"]["scenarios"][0]["slot_marks"]
        marks["affordable_vs_original"]["shared"]["details"] = [{"ticker": "PRIVATE_MARK"}]
        marks["qualified_vs_original"] = {"issuer": "PRIVATE_ISSUER"}
        html = self.render(report)
        for raw in ("PRIVATE_MARK", "PRIVATE_ISSUER", "XNAS:007.A", "CITY"):
            self.assertNotIn(raw, html)
        page = _Page(html)
        bars = [attrs for tag, attrs in page.tags if tag == "i" and "left:" in attrs.get("style", "")]
        self.assertEqual([b["class"] for b in bars], ["refused", "allowed", "refused"])
        self.assertEqual(bars[1]["style"], "left:50.00000%;width:50.00000%")
        text = " ".join(page.text)
        for label in ("Affordable vs Original", "Last shared close", "2025-10-10", "2 sessions",
                      "3 later sessions excluded", "Marked equity", "+1.25 USD", "1 sold", "2 sold",
                      "1 still held", "Shared", "-0.25", "Added", "+4.50", "Omitted", "-3.00",
                      "Partial comparison", "full return"):
            self.assertIn(label, text)

    def test_slot_marks_distinguish_settled_zero_missing_close_and_legacy(self):
        report = _mark_report()
        marks = report["funded"]["scenarios"][0]["slot_marks"]
        row = marks["affordable_vs_original"]
        row.update(settled=True, excluded_sessions=0, equity_change="0")
        row["shared"]["change"] = "-1.5"
        row["before"].update(completed=2, open=0)
        row["after"].update(completed=3, open=0)
        text = " ".join(_Page(self.render(report)).text)
        self.assertIn("0.00 USD", text)
        self.assertNotIn("Partial comparison", text)
        self.assertNotIn("Conditional cash difference", text)
        self.path = self.path.with_name("no-close.html")
        marks["affordable_vs_original"] = None
        self.assertIn("No shared close", self.render(report))
        self.path = self.path.with_name("legacy.html")
        del marks["affordable_vs_original"]
        self.assertNotIn("Affordable vs Original", self.render(report))

    def test_slot_marks_cash_difference_stays_conditional_for_identical_open_holdings(self):
        report = _mark_report()
        report["funded"]["scenarios"][0]["slot_marks"]["affordable_vs_original"]["matched_cash_change"] = "1.25"
        text = " ".join(_Page(self.render(report)).text)
        for label in ("Partial comparison", "Conditional cash difference", "identical future receipts"):
            self.assertIn(label, text)

    def test_later_target_sale_cannot_change_the_display_at_a_shared_close(self):
        from stock_pick_lab.order_dashboard import _slot_marks
        from tests.test_slot_marks import replay

        html = _slot_marks(replay(), "USD")
        self.assertEqual(html, _slot_marks(replay(target=True), "USD"))
        for label in ("4 sessions", "12 later sessions excluded", "0 sold", "1 still held", "0.00 USD"):
            self.assertIn(label, html)
        self.assertNotIn("Conditional cash difference", html)

    def test_slot_marks_reject_unreconciled_amounts_and_invalid_clocks_or_counts(self):
        for key, value in (("date", "2025-02-29"), ("sessions", 0), ("excluded_sessions", -1),
                           ("equity_change", "1.2500000000000000000001"), ("settled", True),
                           ("matched_cash_change", "1.50"),
                           ("before", {"completed": 1, "open": 0}),
                           ("shared", {"purchases": True, "change": "-0.25"})):
            report = _mark_report()
            report["funded"]["scenarios"][0]["slot_marks"]["affordable_vs_original"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                write_order_dashboard(report, self.path)
            self.assertFalse(self.path.exists())

    def test_slot_preview_shows_changes_before_funding_at_the_same_ordinary_costs(self):
        report = _slot_report()
        cases = report["funded"]["scenarios"]
        cases.append(dict(cases[0], costs="doubled"))
        html = self.render(report)
        text = " ".join(_Page(html).text)
        for label in ("Three slots by projected gain", "Preview only", "alone at ordinary costs",
                      "15 eligible", "Order only", "Different members", "2 replacements"):
            self.assertEqual(text.count(label), 2, label)
        for raw in ("PRIVATE_CHOICE", "PRIVATE_COMPANY", "XNAS:007.A"):
            self.assertNotIn(raw, html)

    def test_slot_preview_matches_the_cohort_and_distinguishes_empty_from_missing(self):
        report = _slot_report()
        choices = report["funded"]["slot_screen"]["swing"]["choices"]
        choices["earlier"] = dict(dict.fromkeys(choices["all"], 0), dates=2)
        case = report["funded"]["scenarios"][0]
        case.update(cohort="earlier", planned_dates=2)
        for cohort, label in (("earlier", "No eligible stocks"), ("later", "Preview unavailable")):
            self.path = self.path.with_name(cohort + ".html")
            case["cohort"] = cohort
            text = " ".join(_Page(self.render(report)).text)
            self.assertIn(label, text)
            self.assertNotIn("15 eligible", text)
        del report["funded"]["slot_screen"]["swing"]["choices"]
        self.path = self.path.with_name("legacy.html")
        self.assertNotIn("Three slots by projected gain", self.render(report))

    def test_slot_preview_needs_two_stocks_to_measure_an_unchanged_list(self):
        report = _slot_report()
        row = report["funded"]["slot_screen"]["swing"]["choices"]["all"]
        row.update(eligible=3, priority_dates=0, membership_dates=0, list_changed=0, order_only=0,
                   membership_changed=0, replacements=0)
        text = " ".join(_Page(self.render(report)).text)
        self.assertIn("No date had two eligible stocks", text)
        self.assertNotIn("0 of 0", text)
        row["priority_dates"] = 1
        self.path = self.path.with_name("unchanged.html")
        text = " ".join(_Page(self.render(report)).text)
        self.assertIn("0 of 1", text)
        self.assertIn("0 replacements", text)

    def test_slot_preview_rejects_inconsistent_totals(self):
        for field, value in (("eligible", True), ("priority_dates", 5), ("membership_dates", 4),
                             ("membership_changed", 3), ("list_changed", 1), ("replacements", 4)):
            report = _slot_report()
            report["funded"]["slot_screen"]["swing"]["choices"]["all"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                write_order_dashboard(report, self.path)
            self.assertFalse(self.path.exists())

    def test_lot_test_uses_only_aggregate_history_and_distinguishes_zero(self):
        report = _lot_report()
        comparison = report["funded"]["scenarios"][0]["lot_comparison"]["original"]
        comparison["filtered_review"]["details"].append({"ticker": "PRIVATE_ORDER"})
        comparison["filtered"]["last_events"].append({"issuer": "PRIVATE_EVENT"})
        html = self.render(report)
        for raw in ("PRIVATE_ORDER", "PRIVATE_EVENT", "XNAS:007.A", "CITY", comparison["digest"]):
            self.assertNotIn(raw, html)
        text = " ".join(_Page(html).text)
        for label in ("One lot less", "One lot only", "No positive gain", "Positive gain",
                      "Filtered account", "Net change", "No change", "No completed sales"):
            self.assertIn(label, text)

    def test_lot_comparison_withholds_effect_for_unsettled_accounts(self):
        for mode in ("pending", "halted"):
            self.path = self.path.with_name(mode + ".html")
            text = " ".join(_Page(self.render(_lot_report(mode))).text)
            self.assertIn("Comparison incomplete", text)
            self.assertNotIn("Net change", text)
            self.assertNotIn("No change", text)

    def test_filtered_replay_compares_settled_cash_without_exposing_trade_details(self):
        from tests.test_lot_comparison import compare

        report, data = _report(), history()
        bar(data, 0, volume=100)
        bar(data, 1, low=95)
        pages = []
        for limit in (0, 5):
            self.path = self.path.with_name(f"order-{limit}.html")
            report["funded"]["scenarios"] = [compare(data, [{"volume": 100}], detail=limit)]
            pages.append(self.render(report))
        self.assertEqual(*pages)
        page = _Page(pages[0])
        text = " ".join(page.text)
        self.assertEqual(text.count("One lot less"), 2)
        self.assertEqual(text.count("Filtered account"), 2)
        self.assertIn("Orders vetoed · 1", text)
        self.assertIn("Removing those sales alone", text)
        self.assertIn("Other account changes", text)
        self.assertIn("Maximum drawdown change", text)
        self.assertTrue(any(tag == "i" and a.get("class") == "single_lot" and "100." in a["style"]
                            for tag, a in page.tags))
        self.assertNotIn("XNAS:007.A", pages[0])

    def test_skipping_a_loss_can_leave_less_cash_after_other_purchases(self):
        from tests.test_lot_comparison import replacement

        report = _report()
        report["funded"]["scenarios"] = [replacement()]
        text = " ".join(_Page(self.render(report)).text)
        for item in ("+9.09", "-13.19", "-4.10", "+0.0041 pp", "No change"):
            self.assertIn(item, text)

    def test_lot_review_is_optional_for_legacy_reports(self):
        report = _lot_report()
        case = report["funded"]["scenarios"][0]
        del case["lot_comparison"]
        del case["order_review"]["original"]["lot_test"]
        html = self.render(report)
        self.assertIn("Cost test", html)
        self.assertNotIn("One lot less", html)

    def test_rejects_arithmetic_errors_and_unsettled_effects(self):
        for mode, key in (("closed", "removed_only"), ("closed", "net_change"),
                          ("closed", "subsequent_change"), ("pending", "net_change")):
            report = _lot_report(mode)
            replay = report["funded"]["scenarios"][0]["lot_comparison"]["original"]
            replay["effect"] = {**(replay["effect"] or {}), key: "0.0000000000001"}
            with self.subTest(mode=mode, key=key), self.assertRaises(ValueError):
                write_order_dashboard(report, self.path)
            self.assertFalse(self.path.exists())

    def test_lot_counts_must_reconcile_before_writing(self):
        report = _lot_report()
        for field, value in (("reserved", 2), ("completed", 2), ("wins", 2), ("wins", 1), ("rises", True),
                             ("open", 1), ("pending", 1), ("unfilled", -1), ("unresolved", 1), ("net_pnl", None)):
            broken = deepcopy(report)
            broken["funded"]["scenarios"][0]["order_review"]["original"]["lot_test"]["positive"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                write_order_dashboard(broken, self.path)
            self.assertFalse(self.path.exists())

    def test_scenario_account_choices_and_signed_snapshot(self):
        report = _report()
        case = report["funded"]["scenarios"][0]
        case["confirmed"] = deepcopy(case["original"])
        case["order_review"]["confirmed"] = deepcopy(case["order_review"]["original"])
        report["funded"]["scenarios"].append(dict(case, costs="doubled"))
        page = _Page(self.render(report))
        selectors = {a["id"] for tag, a in page.tags if tag == "select"}
        self.assertEqual(selectors, {"account", "scenario"})
        self.assertEqual(selectors, {a["for"] for tag, a in page.tags if tag == "label"})
        self.assertEqual(sum(tag == "article" for tag, _ in page.tags), 4)
        text = " ".join(page.text)
        for item in ("Synthetic", "Original", "Confirmed", "Normal", "Doubled", "USD", "XNAS",
                     "INDEX:LOCAL", "-0.43%", "+1.10%", "-1.53 pp", "-425.11", "19.40"):
            self.assertIn(item, text)

    def test_pending_and_halted_do_not_display_unknown_returns_as_zero(self):
        for mode, expected in (("pending", "Pending"), ("halted", "Halted")):
            self.path = self.path.with_name(mode + ".html")
            text = " ".join(_Page(self.render(_report(mode=mode))).text)
            self.assertIn(expected, text)
            self.assertIn("Unavailable", text)
            self.assertNotIn("+0.00%", text)
            self.assertIn("No completed sales", text)
            self.assertIn("Unresolved", text)

    def test_user_panel_without_an_index_withholds_only_the_comparison(self):
        report = _report()
        report["context"].update(data_kind="local", benchmark=None)
        case = report["funded"]["scenarios"][0]
        case["benchmark_return_pct"] = None
        case["original"]["excess_vs_benchmark_pp"] = None
        text = " ".join(_Page(self.render(report)).text)
        self.assertIn("Unverified local inputs", text)
        self.assertNotIn("Synthetic", text)
        self.assertIn("Not supplied", text)
        self.assertIn("Unavailable vs benchmark", text)
        self.assertIn("-0.43%", text)

    def test_zero_and_unsized_remain_separate_with_no_details(self):
        report = _report(detail=0, volume=1)
        other = _report(detail=0, original="rejected")["funded"]["scenarios"][0]
        case = report["funded"]["scenarios"][0]
        case["confirmed"] = other["original"]
        case["order_review"]["confirmed"] = other["order_review"]["original"]
        text = " ".join(_Page(self.render(report)).text)
        self.assertIn("Zero quantity", text)
        self.assertIn("Not sized", text)
        self.assertIn("Size below lot", text)
        self.assertIn("No completed sales", text)
        self.assertIn("Fixed charges decisive", text)
        self.assertIn("Charges inseparable", text)

    def test_escaped_aggregate_only_and_pinned_offline_script(self):
        report = _report()
        injection = '</script><img src="file:///bad" onerror="alert(1)">'
        report["context"]["benchmark"] = injection
        case = report["funded"]["scenarios"][0]
        case["order_review"]["original"]["details"].append({"secret": "PRIVATE_RECORD"})
        case["original"]["last_events"].append({"secret": "PRIVATE_EVENT"})
        text = self.render(report)
        for item in ("PRIVATE_RECORD", "PRIVATE_EVENT", "XNAS:007.A", "CITY", injection):
            self.assertNotIn(item, text)
        page = _Page(text)
        self.assertIn(injection, " ".join(page.text))
        for tag, attrs in page.tags:
            self.assertNotIn(tag, ("img", "iframe", "object", "form", "link", "a"))
            self.assertFalse(any(name.startswith("on") or name in ("src", "href") for name in attrs))
        script = text.split("<script>")[1].split("</script>")[0]
        token = b64encode(sha256(script.encode()).digest()).decode()
        self.assertIn("script-src 'sha256-" + token + "'", text)
        self.assertIn("default-src 'none'", text)
        self.assertNotIn("innerHTML", script)

    def test_exclusive_creation_and_missing_or_unreconciled_review(self):
        report = _report()
        case = report["funded"]["scenarios"][0]
        with self.assertRaises(ValueError):
            write_order_dashboard(report, self.path.with_suffix(".svg"))
        for invalid in ({}, {"funded": {"scenarios": []}}):
            with self.assertRaises(ValueError):
                write_order_dashboard(invalid, self.path)
        case["order_review"]["original"]["reconciled"] = False
        with self.assertRaises(ValueError):
            write_order_dashboard(report, self.path)
        self.assertFalse(self.path.exists())
        case["order_review"]["original"]["reconciled"] = True
        self.path.write_text("existing")
        with self.assertRaises(FileExistsError):
            write_order_dashboard(report, self.path)
        self.assertEqual(self.path.read_text(), "existing")
