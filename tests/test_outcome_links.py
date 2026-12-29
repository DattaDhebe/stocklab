"""Synthetic evidence for a local, retrospective audit of reused positions."""

import itertools
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.outcome_links import review_outcomes


def at(hour):
    return f"2025-01-07T{hour:02d}:00:00Z"


def sale(trade_id="T1", **changes):
    return {"trade_id": trade_id, "strategy": "slow", "ticker": "XTSE:ABC", "issuer": None,
            "signal_at": at(8), "opened_at": at(9), "ended_at": at(15), "known_at": at(16),
            "net_minor": 110, **changes}


def link(trade_id="T1", **changes):
    return {"trade_id": trade_id, "strategy": "other", "ticker": "XNAS:ABC", "issuer": None,
            "signal_at": at(8), "opened_at": None, "trained_at": None, **changes}


def book(*rows, receipts=()):
    return {"format": 1, "synthetic": True, "currency": "CAD", "issuer_scope": "DEMO",
            "as_of": at(21), "outcomes": list(rows), "receipts": list(receipts)}


def paired_sale(**changes):
    evidence = {
        "normal": {"state": "completed", "ended_at": at(15), "received_at": at(16)},
        "doubled": {"state": "unfilled", "ended_at": at(9), "received_at": at(17)},
    }
    return sale(**{"cost_evidence": evidence, **changes})


def paired_book(*rows, receipts=()):
    return {**book(*rows, receipts=receipts), "format": 2, "as_of": "2025-01-09T05:00:00Z"}


class OutcomeReviewTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.path = Path(workspace.name) / "outcomes.json"

    def review(self, data):
        self.path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf8")
        return review_outcomes(self.path)

    def test_partial_receipts_do_not_multiply_one_training_use(self):
        receipts = [link(trained_at=at(17)), link(signal_at=None, opened_at=at(9), trained_at=at(17)),
                    link(strategy="another", trained_at=at(17)), link(trained_at=at(18))]
        result = self.review(book(sale(), receipts=receipts))
        self.assertEqual(result["training_uses"], 3)
        self.assertEqual(result["receipts"], 4)

    def test_shared_id_supplies_the_other_clock_for_issuer_overlap(self):
        original = sale()
        concurrent = sale("second", strategy="parallel", ticker="XLON:Q", issuer="FIRM",
                          signal_at=at(10), opened_at=at(11), net_minor=-70)
        for missing, present in (("signal_at", "opened_at"), ("opened_at", "signal_at")):
            bridge = link(ticker=original["ticker"], **{missing: None, present: original[present]})
            evidence = link("local", ticker=original["ticker"], issuer="FIRM",
                            **{missing: original[missing], present: None})
            for order in itertools.permutations([bridge, evidence]):
                for sales in ((original, concurrent), (concurrent, original)):
                    with self.subTest(missing=missing, first=order[0]["trade_id"], sale=sales[0]["trade_id"]):
                        report = self.review(book(*sales, receipts=order))
                        total = report["overall"]
                        self.assertEqual((total["completed"], total["net_minor"]), (2, 40))
                        self.assertEqual((total["non_overlapping"], total["overlap"], total["unresolved_issuer"]),
                                         (1, 1, 0))
                        self.assertEqual(report["by_strategy"]["slow"]["non_overlapping"], 1)
                        self.assertEqual(report["by_strategy"]["parallel"]["non_overlapping"], 1)

    def test_recovered_clock_stays_local_to_the_receiving_strategy_and_listing(self):
        original = sale()
        bridge = link(ticker=original["ticker"])
        evidence = link("local", ticker=original["ticker"], issuer="FIRM", signal_at=None, opened_at=at(9))
        # An explicit alias on the receiving copy does not declare the original
        # ticker there. A matching clock on that other listing is insufficient.
        for pair in ((link(), evidence), (bridge, {**evidence, "ticker": "XLON:Q"}),
                     (bridge, {**evidence, "strategy": "unrelated"}),
                     (bridge, {**evidence, "opened_at": at(9)[:-1] + ".0000000001Z"}),
                     (bridge, {**evidence, "opened_at": at(8)}),
                     ({**bridge, "trade_id": "unrelated"}, evidence)):
            for order in itertools.permutations(pair):
                with self.subTest(receipts=order):
                    result = self.review(book(original, receipts=order))["overall"]
                    self.assertEqual((result["unresolved_issuer"], result["non_overlapping"]), (1, 0))

    def test_opposite_partial_clocks_cannot_disguise_a_duplicate_outcome(self):
        original = sale()
        duplicate = sale("copy", strategy="parallel")
        bridge = link(ticker=original["ticker"])
        opening = link("copy", ticker=original["ticker"], signal_at=None, opened_at=at(9))
        for order in itertools.permutations([bridge, opening]):
            for sales in ((original, duplicate), (duplicate, original)):
                with self.subTest(first=order[0]["trade_id"], sale=sales[0]["trade_id"]), self.assertRaises(ValueError):
                    self.review(book(*sales, receipts=order))

    def test_recovered_clock_never_supplies_or_replaces_a_training_time(self):
        for original, bundle, threshold, fields in ((sale(), book, at(16), {}),
                                                     (paired_sale(), paired_book, at(17), {"ranking_zone": None})):
            bridge = link(ticker=original["ticker"], trained_at=at(18), **fields)
            other = link("local", ticker=original["ticker"], signal_at=None, opened_at=at(9), **fields)
            for use, count in ((None, 1), (at(18), 1), (at(19), 2), (threshold, None)):
                for order in itertools.permutations([bridge, {**other, "trained_at": use}]):
                    with self.subTest(boundary=threshold, use=use, first=order[0]["trade_id"]):
                        data = bundle(original, receipts=order)
                        if count is None:
                            with self.assertRaises(ValueError):
                                self.review(data)
                        else:
                            result = self.review(data)
                            self.assertEqual((result["training_uses"], result["receipts"]), (count, 2))

    def test_transitive_aliases_survive_reordering_and_preserve_actual_sales(self):
        # On the receiving strategy one receipt names the signal and another
        # names the open. The intermediate ID bridges a third strategy's clock.
        receipts = [link(), link("R1"), link("R1", strategy="joined", ticker="XLON:ZZ",
                                            signal_at=None, opened_at=at(9)),
                    link("R2", strategy="joined", ticker="XLON:ZZ", issuer="COMPANY",
                         signal_at=None, opened_at="2025-01-07T14:30:00.000000000+05:30")]
        for order in itertools.permutations(receipts):
            data = book(sale(), sale("T2", ticker="XLON:F", issuer="COMPANY", net_minor=-230),
                        receipts=order)
            report = self.review(data)
            self.assertEqual(report["kind"], "outcome_review")
            for q in (report["overall"], report["by_strategy"]["slow"]):
                self.assertEqual((q["completed"], q["wins"], q["losses"], q["net_minor"]), (2, 1, 1, -120))
                self.assertEqual((q["non_overlapping"], q["overlap"], q["unresolved_issuer"]), (1, 1, 0))
            self.assertFalse(report["automatic_promotion"] or report["trading_authority"] or report["verified_accuracy"])
            self.assertNotIn("XLON:F", json.dumps(report))

    def test_near_times_unrelated_strategies_or_ticker_alone_never_identify_a_position(self):
        for changes in ({"strategy": "elsewhere"}, {"ticker": "XTSE:ABC"},
                        {"signal_at": "2025-01-07T08:00:00.0000000001Z"},
                        {"signal_at": None, "opened_at": at(8)}):
            data = book(sale(), receipts=[link(), link("R1", issuer="Z", **changes)])
            result = self.review(data)["overall"]
            self.assertEqual((result["completed"], result["non_overlapping"], result["unresolved_issuer"]),
                             (1, 0, 1))

    def test_an_inferred_alias_needs_independent_issuer_evidence_at_the_exact_time(self):
        # A different observation maps the receiver's ticker through a bridge
        # on another strategy. Only a separately timed issuer claim can use it.
        bridge = [link(), link("R1", signal_at=at(7)),
                  link("R1", strategy="third", ticker="XLON:Q", issuer="A", signal_at=at(7))]
        anchor = link("R2", ticker="XTSE:Z", issuer="A")
        for receipt in (None, {**anchor, "strategy": "third"}, {**anchor, "signal_at": at(7)},
                        {**anchor, "signal_at": "2025-01-07T08:00:00.000001Z"}, anchor):
            links = bridge + ([receipt] if receipt else [])
            result = self.review(book(sale(), receipts=links))["overall"]
            self.assertEqual(result["non_overlapping"], int(receipt == anchor))
        with self.assertRaises(ValueError):
            self.review(book(sale(), receipts=[anchor, *bridge, link("R3", issuer="B", signal_at=at(6))]))

    def test_conflicting_clocks_issuer_or_symbol_reassignment_cannot_be_silently_selected(self):
        for receipts in ([link(issuer="Z"), link("R", issuer="Y")],
                         [link(issuer="Z"), link("R", issuer="Y", signal_at=at(7))],
                         [link(signal_at=at(7))],
                         [link(), link("R", opened_at=at(10), issuer="Y")],
                         [link(issuer="Z"), link(strategy="another", issuer="Y")]):
            with self.subTest(receipts=receipts), self.assertRaises(ValueError):
                self.review(book(sale(), receipts=receipts))

    def test_only_strictly_later_training_can_reuse_a_known_outcome(self):
        for prior in (at(7), at(15), at(16), at(22)):
            with self.assertRaises(ValueError):
                self.review(book(sale(), receipts=[link("R", trained_at=prior), link()]))
        later = link("R", trained_at="2025-01-07T16:00:00.0000001Z")
        result = self.review(book(sale(), receipts=[later, link()]))
        self.assertEqual(result["training_uses"], 1)
        with self.assertRaises(ValueError):
            self.review(book(sale(), receipts=[later]))
        with self.assertRaises(ValueError):
            self.review(book(sale(ended_at=None, known_at=None, net_minor=None), receipts=[later, link()]))

    def test_counts_use_earliest_exit_across_strategies_allowing_exact_reentry(self):
        data = book(sale(issuer="A"), sale("short", ticker="XNAS:D", issuer="A", strategy="short",
                                          opened_at=at(10), ended_at=at(11), net_minor=0),
                    sale("next", ticker="XNAS:E", issuer="A", strategy="short",
                         opened_at=at(11), ended_at=at(12), net_minor=-25),
                    sale("unknown", issuer="B", ticker="XNAS:U", ended_at=None, known_at=None, net_minor=None))
        report = self.review(data)
        q = report["overall"]
        self.assertEqual((q["completed"], q["unknown"], q["non_overlapping"], q["overlap"]), (3, 1, 2, 1))
        self.assertEqual((q["breakeven"], q["net_minor"]), (1, 85))
        self.assertEqual(report["by_strategy"]["short"]["non_overlapping"], 2)
        self.assertEqual(report["by_strategy"]["slow"]["non_overlapping"], 1)
        data["outcomes"][1]["ended_at"] = "2025-01-07T11:00:00.0000001Z"
        self.assertEqual(self.review(data)["overall"]["non_overlapping"], 1)

    def test_invalid_or_duplicated_rows_and_unknown_fields_fail_closed(self):
        for changes in ({"net_minor": True}, {"net_minor": 1.0}, {"net_minor": None}, {"known_at": at(14)},
                        {"known_at": at(22)}, {"ended_at": at(8)}, {"opened_at": at(8)}, {"issuer": []},
                        {"signal_at": "2025-01-07T08:00:00"}, {"ticker": "ABC"}, {"ticker": "xtse:ABC"},
                        {"trade_id": ""}, {"price": 99}, {"strategy": "bad\nname"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.review(book(sale(**changes)))
        for data in (book(), book(sale(), sale()), book(sale(), sale("alias")),
                     book(sale(), receipts=[link(), link()]), book(sale(), receipts=[link(signal_at=None)]),
                     {**book(sale()), "format": True}, {**book(sale()), "currency": "cad"},
                     {**book(sale()), "issuer_scope": None}, {**book(sale()), "path": "../example"},
                     {**book(sale()), "synthetic": 1}, {**book(sale()), "as_of": at(9)},
                     '{"format":1,"format":1}', "[]"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.review(data)

    def test_read_only_example_is_executable(self):
        doc = (Path(__file__).parents[1] / "docs" / "outcome_links.md").read_text(encoding="utf8")
        data = json.loads(doc.split("```json\n", 1)[1].split("```", 1)[0])
        self.assertIn("stocklab review-outcomes --input", doc)
        result = self.review(data)["overall"]
        self.assertEqual((result["completed"], result["non_overlapping"], result["overlap"]), (2, 1, 1))

    def test_prior_ranking_example_preserves_the_normal_trade(self):
        doc = (Path(__file__).parents[1] / "docs" / "outcome_links.md").read_text(encoding="utf8")
        example = json.loads(doc.split("```json\n")[2].split("```", 1)[0])
        report = self.review(example)
        self.assertEqual(report["overall"]["net_minor"], 115)
        self.assertEqual(report["timing"], {"paired_outcomes": 1, "doubled_unfilled": 1,
                                             "delayed_by_costs": 1, "ranking_uses": 1})
        example["outcomes"][0]["cost_evidence"]["doubled"]["received_at"] = "2025-06-03T23:00:00Z"
        with self.assertRaises(ValueError):
            self.review(example)

    def test_pair_delays_reuse_without_moving_the_sale_or_changing_net(self):
        original = self.review(book(sale(issuer="A")))
        self.assertNotIn("timing", original)
        row = paired_sale(issuer="A")
        for stamp in (at(16), at(17), "2025-01-07T17:00:00.0000000000Z"):
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                self.review(paired_book(row, receipts=[link(trained_at=stamp, ranking_zone=None)]))
        reuse = "2025-01-07T17:00:00.0000000001Z"
        after = self.review(paired_book(row, receipts=[link(trained_at=reuse, ranking_zone=None)]))
        self.assertEqual(after["overall"], original["overall"])
        self.assertEqual(after["by_strategy"], original["by_strategy"])
        self.assertEqual(after["timing"], {"paired_outcomes": 1, "doubled_unfilled": 1,
                                           "delayed_by_costs": 1, "ranking_uses": 0})
        self.assertEqual(after["training_uses"], 1)
        row["cost_evidence"]["doubled"]["received_at"] = reuse
        with self.assertRaises(ValueError):
            self.review(paired_book(row, receipts=[link(trained_at=reuse, ranking_zone=None)]))

    def test_ranking_checks_every_receipt_during_a_midnight_clock_rollback(self):
        # St John's moved from October 29 back to October 28 at 02:31 UTC.
        for field in ("execution", "normal", "doubled"):
            row = paired_sale(signal_at="2006-10-28T12:00:00Z", opened_at="2006-10-28T13:00:00Z",
                              ended_at="2006-10-28T19:00:00Z", known_at="2006-10-29T02:32:00Z")
            for record in row["cost_evidence"].values():
                record.update(ended_at=row["ended_at"], received_at=row["known_at"])
            receipt = link(signal_at=row["signal_at"], trained_at="2006-10-29T13:00:00Z",
                           ranking_zone="America/St_Johns")
            self.assertEqual(self.review(paired_book(row, receipts=[receipt]))["timing"]["ranking_uses"], 1)
            before = "2006-10-29T02:30:30Z"
            if field == "execution":
                row["known_at"] = before
            else:
                row["cost_evidence"][field]["received_at"] = before
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "local review date"):
                self.review(paired_book(row, receipts=[receipt]))

    def test_rankings_require_execution_and_both_costs_before_the_local_day(self):
        # Boundaries are in UTC. Each corresponding review occurs during the local eighth.
        for venue, zone, last, midnight in (
            ("XNAS", "America/New_York", "2025-01-08T04:59:59.999999Z", "2025-01-08T05:00:00Z"),
            ("XLON", "Europe/London", "2025-01-07T23:59:59.999999Z", "2025-01-08T00:00:00Z"),
            ("NSE", "Asia/Kolkata", "2025-01-07T18:29:59.999999Z", "2025-01-07T18:30:00Z"),
            ("XTKS", "Asia/Tokyo", "2025-01-07T14:59:59.999999Z", "2025-01-07T15:00:00Z"),
        ):
            for field in ("execution", "normal", "doubled"):
                with self.subTest(venue=venue, field=field):
                    row = paired_sale(ticker=venue + ":00Z", ended_at=at(12), known_at=at(13))
                    row["cost_evidence"]["normal"].update(ended_at=at(12), received_at=at(13))
                    row["cost_evidence"]["doubled"]["received_at"] = at(13)
                    source, name = ((row, "known_at") if field == "execution"
                                    else (row["cost_evidence"][field], "received_at"))
                    source[name] = last
                    receipt = link(ticker=row["ticker"], trained_at="2025-01-08T13:00:00Z", ranking_zone=zone)
                    data = paired_book(row, receipts=[receipt])
                    result = self.review(data)
                    self.assertEqual(result["timing"]["ranking_uses"], 1)
                    self.assertEqual(result["timing"]["delayed_by_costs"], int(field != "execution"))
                    self.assertFalse(result["verified_accuracy"] or result["trading_authority"])
                    source[name] = midnight
                    with self.assertRaises(ValueError):
                        self.review(data)

    def test_summer_clock_and_partial_ranking_links(self):
        first = link(ranking_zone="Europe/London", trained_at="2025-06-04T11:00:00+01:00")
        second = link("alias", ranking_zone="Europe/London", trained_at="2025-06-04T10:00:00Z")
        identity = link("alias", ranking_zone=None, signal_at=None, opened_at=at(9))
        row = paired_sale()
        row["cost_evidence"]["doubled"].update(state="completed", ended_at=at(14),
                                               received_at="2025-06-03T22:59:59.999999999Z")
        data = paired_book(row, receipts=[first, second, identity])
        data["as_of"] = "2025-06-04T10:00:00Z"
        report = self.review(data)
        self.assertEqual((report["training_uses"], report["timing"]["ranking_uses"]), (1, 1))
        self.assertEqual(report["timing"]["doubled_unfilled"], 0)
        for zone in (None, "UTC", "Invalid/Timezone", "", True, ["Europe/London"]):
            second["ranking_zone"] = zone
            with self.subTest(zone=zone), self.assertRaises(ValueError):
                self.review(data)
        del second["ranking_zone"]
        with self.assertRaises(ValueError):
            self.review(data)
        second["ranking_zone"] = "Europe/London"
        row["cost_evidence"]["doubled"]["received_at"] = "2025-06-04T00:00:00+01:00"
        with self.assertRaises(ValueError):
            self.review(data)

    def test_late_receipt_cannot_change_original_non_overlapping_intervals(self):
        a = paired_sale(issuer="A")
        b = paired_sale(trade_id="next", issuer="A", ticker="XTSE:Z", opened_at=at(15), ended_at=at(16),
                        known_at=at(18), net_minor=-35)
        b["cost_evidence"]["normal"].update(ended_at=at(16), received_at=at(18))
        b["cost_evidence"]["doubled"]["ended_at"] = at(15)
        unresolved = paired_sale(trade_id="open", ticker="XTSE:U", issuer="B", ended_at=None,
                                 known_at=None, net_minor=None, cost_evidence=None)
        report = self.review(paired_book(a, b, unresolved))
        self.assertEqual(report["timing"]["paired_outcomes"], 2)
        self.assertEqual(report["overall"]["unknown"], 1)
        self.assertEqual(report["overall"]["non_overlapping"], 2)
        self.assertEqual(report["overall"]["net_minor"], 75)
        with self.assertRaises(ValueError):
            self.review(paired_book(unresolved, receipts=[link("open", trained_at=at(19), ranking_zone=None)]))
        unresolved["cost_evidence"] = a["cost_evidence"]
        with self.assertRaises(ValueError):
            self.review(paired_book(unresolved))

    def test_ranking_cannot_use_weaker_clocks_for_other_positions_in_the_same_review(self):
        first, second = paired_sale(), paired_sale(trade_id="T2", ticker="XTSE:Q")
        use = link(trained_at="2025-01-08T15:00:00Z", ranking_zone="America/New_York")
        for stamp, zone in (("2025-01-08T10:00:00-05:00", None),
                            ("2025-01-08T16:00:00Z", "Europe/London")):
            other = link("T2", ticker="XTSE:Q", trained_at=stamp, ranking_zone=zone)
            for receipts in ([use, other], [other, use]):
                with self.subTest(stamp=stamp, zone=zone), self.assertRaises(ValueError):
                    self.review(paired_book(first, second, receipts=receipts))
        distinct = link("T2", ticker="XTSE:Q", strategy="another", trained_at=use["trained_at"],
                        ranking_zone="Europe/London")
        report = self.review(paired_book(first, second, receipts=[use, distinct]))
        self.assertEqual(report["timing"]["ranking_uses"], 2)

    def test_require_complete_and_ordered_cost_observations(self):
        for name, changes in (
            ("normal", {"state": "unfilled"}), ("normal", {"ended_at": at(14)}),
            ("normal", {"received_at": at(14)}), ("doubled", {"ended_at": at(8)}),
            ("doubled", {"state": "unknown"}), ("doubled", {"received_at": at(8)}),
            ("doubled", {"net_minor": 0}), ("normal", {"received_at": None}),
            ("normal", {"received_at": "2025-01-07T18:00:00"}), ("normal", {"received_at": at(18)[:-1]+"-00:00"}),
            ("doubled", {"received_at": "2025-01-09T05:00:00.0000001Z"}),
        ):
            row = paired_sale()
            row["cost_evidence"][name].update(changes)
            with self.subTest(side=name, changes=changes), self.assertRaises(ValueError):
                self.review(paired_book(row))
        one = paired_sale()["cost_evidence"]["normal"]
        for invalid in (sale(), paired_sale(cost_evidence=None), paired_sale(cost_evidence={"normal": one}),
                        paired_sale(cost_evidence={"doubled": one}), paired_sale(cost_evidence=[])):
            with self.assertRaises(ValueError):
                self.review(paired_book(invalid))
        for receipt in (link(), link(ranking_zone="UTC"), link(trained_at=at(19), ranking_zone="No/SuchZone")):
            with self.assertRaises(ValueError):
                self.review(paired_book(paired_sale(), receipts=[receipt]))
        with self.assertRaises(ValueError):
            self.review(book(paired_sale()))
