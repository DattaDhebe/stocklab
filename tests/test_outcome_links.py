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
