"""Synthetic listing evidence for the version 3 historical outcome review."""

import itertools
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.outcome_links import review_outcomes
from tests.test_outcome_links import at, link, paired_book, paired_sale


def declaration(**changes):
    return {"strategy": "slow", "alias": "XTSE:ABC.A", "canonical": "XTSE:ABC", "issuer": "FIRM",
            "valid_from": at(8), "valid_until": at(10), "known_at": at(8), **changes}


def receipt(trade_id="local", **changes):
    return link(trade_id, **{"strategy": "slow", "ticker": "XTSE:ABC.A", "ranking_zone": None, **changes})


def bundle(*sales, links=(), aliases=None):
    return {**paired_book(*sales, receipts=links), "format": 3,
            "ticker_aliases": [declaration()] if aliases is None else aliases}


class OutcomeAliasTests(unittest.TestCase):
    def review(self, data):
        with TemporaryDirectory() as workspace:
            path = Path(workspace) / "review.json"
            path.write_text(json.dumps(data), encoding="utf8")
            return review_outcomes(path)

    def test_documented_example_accepts_only_evidence_available_by_the_signal_via_cli(self):
        doc = (Path(__file__).parents[1] / "docs" / "outcome_links.md").read_text(encoding="utf8")
        data = json.loads(doc.split("```json\n")[3].split("```", 1)[0])
        with TemporaryDirectory() as workspace:
            path = Path(workspace) / "aliases.json"
            command = [sys.executable, "-m", "stock_pick_lab", "review-outcomes", "--input", str(path)]
            path.write_text(json.dumps(data), encoding="utf8")
            report = json.loads(subprocess.check_output(command, timeout=30))
            self.assertEqual(report, self.review(data))
            self.assertEqual(report["aliases"], {"declared": 1, "outcomes": 0, "receipts": 1})
            self.assertEqual(report["timing"]["ranking_uses"], 1)
            self.assertEqual(report["overall"]["net_minor"], 2500)
            mapping = data["ticker_aliases"][0]
            mapping["known_at"] = data["outcomes"][0]["opened_at"]
            path.write_text(json.dumps(data), encoding="utf8")
            rejected = subprocess.run(command, check=False, capture_output=True, timeout=30)
            self.assertEqual(rejected.returncode, 2)
            self.assertFalse(rejected.stdout)
            self.assertIn("unavailable", json.loads(rejected.stderr)["error"])
            self.assertNotIn(mapping["alias"], rejected.stderr.decode())

    def test_declared_international_spellings_join_once_and_keep_the_paired_delay(self):
        for venue, alias, name in (("XTKS", "0007.T", "0007"), ("XNSE", "A&B-EQ", "A&B"),
                                   ("XLON", "A.B", "A-B"), ("XASX", "ABC_A", "ABC.A")):
            with self.subTest(venue=venue):
                mapping = declaration(alias=f"{venue}:{alias}", canonical=f"{venue}:{name}",
                                      known_at="2025-01-07T13:45:00+05:45")
                sold = paired_sale(ticker=mapping["canonical"], issuer="FIRM")
                restored = receipt(ticker=mapping["alias"], trained_at=at(18))
                exact = receipt("exact", ticker=mapping["canonical"], trained_at=at(18))
                with self.assertRaises(ValueError):
                    self.review(paired_book(sold, receipts=[restored]))
                data = bundle(sold, links=[restored, exact], aliases=[mapping])
                report = self.review(data)
                self.assertEqual(report["training_uses"], 1)
                self.assertEqual(report["timing"]["delayed_by_costs"], 1)
                self.assertEqual(report["aliases"], {"declared": 1, "outcomes": 0, "receipts": 1})
                self.assertNotIn(mapping["alias"], json.dumps(report))
                self.assertNotIn(mapping["canonical"], json.dumps(report))
                self.assertNotIn("FIRM", json.dumps(report))
                restored["trained_at"] = at(17)
                with self.assertRaisesRegex(ValueError, "Training reuse"):
                    self.review(data)

    def test_two_spellings_do_not_disguise_duplicate_sales_or_receipts(self):
        original, copy = paired_sale(), paired_sale(trade_id="copy", ticker="XTSE:ABC.A")
        for sales in itertools.permutations([original, copy]):
            with self.assertRaisesRegex(ValueError, "Duplicate outcome"):
                self.review(bundle(*sales))
        with self.assertRaisesRegex(ValueError, "Duplicate receipt"):
            self.review(bundle(original, links=[receipt(), receipt(ticker="XTSE:ABC")]))

    def test_multiple_spellings_for_one_listing_keep_ranking_checks_and_evidence_digest(self):
        sold = paired_sale(ticker="XTSE:ABC.A", issuer="FIRM")
        restored = receipt(ticker="XTSE:ABC_A", ranking_zone="UTC", trained_at="2025-01-08T01:00:00Z")
        first, second = declaration(), declaration(alias=restored["ticker"])
        data = bundle(sold, links=[restored], aliases=[first, second])
        result = self.review(data)
        self.assertEqual(result["aliases"], {"declared": 2, "outcomes": 1, "receipts": 1})
        self.assertEqual(result["timing"]["ranking_uses"], 1)
        first["known_at"] = at(7)
        self.assertNotEqual(self.review(data)["input_id"], result["input_id"])
        restored["trained_at"] = at(20)
        with self.assertRaisesRegex(ValueError, "Ranking requires"):
            self.review(data)

    def test_preserve_existing_cross_strategy_partial_clock_links_when_renaming_a_sale(self):
        sold = paired_sale(ticker="XTSE:ABC.A")
        bridge = receipt("T1", strategy="other")
        opening = receipt(strategy="other", signal_at=None, opened_at=at(9), trained_at=at(18))
        for order in itertools.permutations([bridge, opening]):
            result = self.review(bundle(sold, links=order))
            self.assertEqual(result["training_uses"], 1)
            self.assertEqual(result["aliases"], {"declared": 1, "outcomes": 1, "receipts": 0})
            self.assertEqual(result["overall"]["unresolved_issuer"], 1)
            with self.assertRaisesRegex(ValueError, "Duplicate outcome"):
                self.review(bundle(sold, paired_sale(trade_id="local", strategy="other"), links=order))

    def test_receiving_strategy_can_reconcile_two_partial_clocks_without_inventing_issuer(self):
        mapping = declaration(strategy="other")
        bridge = receipt("T1", strategy="other", signal_at=None, opened_at=at(9))
        local = receipt(strategy="other", ticker="XTSE:ABC", trained_at=at(18))
        for order in itertools.permutations([bridge, local]):
            data = bundle(paired_sale(), links=order, aliases=[mapping])
            self.assertEqual(self.review(data)["overall"]["unresolved_issuer"], 1)
            local["issuer"] = "FIRM"
            self.assertEqual(self.review(data)["overall"]["non_overlapping"], 1)
            local["issuer"] = None

    def test_check_declared_identity_against_direct_and_indirect_issuer_evidence(self):
        for sold, evidence in ((paired_sale(issuer="OTHER"), receipt()),
                               (paired_sale(), receipt(issuer="OTHER")),
                               (paired_sale(ticker="XTSE:ABC.A"), receipt("T1", strategy="other", issuer="OTHER")),
                               (paired_sale(ticker="XTSE:ABC.A"),
                                receipt(ticker="XTSE:ABC", issuer="OTHER", signal_at=at(7)))):
            with self.subTest(evidence=evidence), self.assertRaisesRegex(ValueError, "issuer"):
                self.review(bundle(sold, links=[evidence]))

    def test_linked_declarations_must_agree_even_when_every_observed_issuer_is_unknown(self):
        original = paired_sale(ticker="XTSE:ABC.A")
        restored = receipt("T1", strategy="other")
        for order in itertools.permutations([declaration(), declaration(strategy="other", issuer="OTHER")]):
            with self.assertRaisesRegex(ValueError, "issuer"):
                self.review(bundle(original, links=[restored], aliases=list(order)))

    def test_visibility_includes_linked_clocks_even_on_partial_receipts(self):
        later = "2025-01-07T08:00:00.0000000001Z"
        for changes in ({"known_at": later}, {"valid_from": later}, {"valid_until": at(9)},
                        {"valid_from": at(10)}, {"valid_until": None}, {"known_at": "2025-01-10T08:00:00Z"}):
            for evidence in (receipt(signal_at=None, opened_at=at(9)), receipt()):
                with self.subTest(changes=changes, evidence=evidence), self.assertRaises(ValueError):
                    self.review(bundle(paired_sale(), links=[evidence], aliases=[declaration(**changes)]))
        valid = declaration(valid_until="2025-01-07T09:00:00.0000000001Z")
        self.assertEqual(self.review(bundle(paired_sale(), links=[receipt()], aliases=[valid]))["receipts"], 1)

    def test_every_use_requires_visible_evidence_even_without_a_matched_sale(self):
        visible = receipt()
        late = receipt("late", signal_at=at(10))
        for order in itertools.permutations([visible, late]):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                self.review(bundle(paired_sale(), links=order))
        with self.assertRaisesRegex(ValueError, "50000"):
            self.review(bundle(paired_sale(), aliases=[None] * 50_000))

    def test_declared_spelling_does_not_merge_other_series_venues_or_strategies(self):
        sales = [paired_sale(trade_id=str(i), ticker=ticker, issuer="FIRM") for i, ticker in enumerate(
            ["XTSE:ABC.A", "XTSE:ABC-A", "XTSE:ABC.B", "XTSE:ABC-EQ", "XLON:ABC.A"])]
        sales.append(paired_sale(trade_id="other", strategy="other", ticker="XTSE:ABC.A", issuer="FIRM"))
        result = self.review(bundle(*sales))
        self.assertEqual(result["overall"]["completed"], len(sales))
        self.assertEqual(result["aliases"]["outcomes"], 1)
        with self.assertRaisesRegex(ValueError, "Training reuse"):
            self.review(bundle(*sales, links=[receipt(strategy="other", ticker="XTSE:ABC", trained_at=at(18))]))

    def test_reject_ambiguous_chained_unused_or_unqualified_declarations(self):
        sold = paired_sale(ticker="XTSE:ABC.A")
        entry = declaration()
        for bad in ([], None, entry, [None], [entry, entry], [entry, declaration(canonical="XTSE:OTHER")],
                    [entry, declaration(alias="XTSE:ABC", canonical="XTSE:ABC.A")],
                    [entry, declaration(alias="XTSE:ABC", canonical="XTSE:ABC.B")],
                    [entry, declaration(alias="XTSE:ABC.B", issuer="OTHER")],
                    [{k: v for k, v in entry.items() if k != "issuer"}],
                    *([declaration(**change)] for change in (
                        {"strategy": "other"}, {"alias": "XTSE:UNUSED"}, {"alias": "XTSE:ABC"},
                        {"canonical": "XNAS:ABC"}, {"canonical": "ABC"}, {"canonical": "xtse:ABC"},
                        {"alias": None}, {"issuer": None}, {"issuer": 1}, {"extra": True}))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                data = bundle(sold, links=[receipt(ticker="XTSE:ABC"), receipt("another", ticker="XTSE:ABC.B")])
                self.review({**data, "ticker_aliases": bad})
        for version in (1, 2):
            with self.assertRaises(ValueError):
                self.review({**bundle(sold), "format": version})
        with self.assertRaises(ValueError):
            self.review({**paired_book(sold), "format": 3})
