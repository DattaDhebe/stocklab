"""Local evidence from fictional issuer publications and observed replacement files."""

import hashlib
import json
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.collection import extend_evidence
from stock_pick_lab.reactions import _claims
from tests import test_updates


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _utc(text):
    return datetime.fromisoformat(text).astimezone(UTC).isoformat()


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.case = test_updates.DisclosureUpdatesTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def prepare(self, *venue):
        case = self.case
        case.prepare(*venue)
        case.data.update(filing_documents=[], filing_notices=[])
        self.documents = case.data["filing_documents"]
        self.notices = case.data["filing_notices"]
        self.stamps = [s["decision"] for s in case.days]
        for row, slot in ((case.filing, "current"), (case.prior, "prior"), (case.item, "story")):
            row.update(publication_id="release-" + slot, document_id=slot, sha256=_sha(slot),
                       verification_received_at=case.days[0]["close"])
            self.documents.append({k: row[k] for k in ("received_at", "document_id", "sha256")})
            self.notices.append({k: row[k] for k in ("received_at", "ticker", "issuer", "document_id",
                                                     "publication_id", "published_at")})
        return case

    def test_later_prior_amendment_dates_growth_without_refreshing_the_current_period(self):
        case = self.case
        before = case.market().at(0).facts[case.ticker]["filing"]
        later = case.days[2]["decision"]
        case.data["filings"].append(dict(case.prior, revision=1, reviewed_at=later, revenue=175))
        after = case.market().at(2).facts[case.ticker]["filing"]
        self.assertEqual(after["known_at"], before["known_at"])
        self.assertEqual(after["comparison_known_at"], _utc(later))
        self.assertEqual(after, case.updates(2)["filing"])
        self.assertIsNone(case.updates(2, report_days=1)["filing"])

    def test_changed_current_and_prior_bytes_never_backdate_a_decision(self):
        for venue in (("XNAS", "America/New_York", "USD"), ("XLON", "Europe/London", "GBP"),
                      ("XTKS", "Asia/Tokyo", "JPY"), ("NSE", "Asia/Kolkata", "INR")):
            case = self.prepare(*venue)
            original = case.market().at(0)
            self.assertEqual(case.updates(0)["filing_signal"], 1)
            self.documents.extend([dict(self.documents[1], received_at=self.stamps[1], sha256=_sha("prior-edited")),
                                   dict(self.documents[0], received_at=self.stamps[2], sha256=_sha("edited")),
                                   dict(self.documents[0], received_at=self.stamps[3])])
            with self.subTest(venue=venue):
                view = case.market()
                self.assertEqual(view.at(0).input_id, original.input_id)
                self.assertEqual(view.at(0).facts, original.facts)
                prior = case.updates(1)
                self.assertIsNone(prior["filing_signal"])
                self.assertIsNone(prior["filing"]["revenue_growth_yoy"])
                self.assertIsNone(prior["filing"]["net_profit_change_yoy"])
                self.assertAlmostEqual(prior["filing"]["net_profit_margin"], .12)
                self.assertIn("filing_prior_document_changed", prior["reasons"])
                self.assertEqual(prior["filing_issue_known_at"], _utc(self.stamps[1]))
                for i in (2, 3):
                    current = case.updates(i)
                    self.assertIsNone(view.at(i).facts[case.ticker]["filing"])
                    self.assertIn("filing_document_changed", current["reasons"])
                    self.assertEqual(current["filing_issue_known_at"], _utc(self.stamps[2]))
                    self.assertEqual(current["news_signal"], 1)
                self.assertEqual(_claims(view.at(0))[2]["conflicts"], 0)
                self.assertEqual(_claims(view.at(3))[2]["conflicts"], 2)

    def test_identical_refresh_preserves_the_review_and_new_revision_restores_only_after_review(self):
        case = self.prepare()
        self.documents.append(dict(self.documents[0], received_at=self.stamps[1]))
        self.notices.append(dict(self.notices[0], received_at=self.stamps[1]))
        self.assertEqual(case.updates(1)["filing"], case.updates(0)["filing"])
        first = case.market().at(1).input_id
        receipt = dict(self.documents[0], received_at=self.stamps[2], sha256=_sha("amended"))
        self.documents.append(receipt)
        case.data["filings"].append(dict(case.filing, revision=1, reviewed_at=self.stamps[3], revenue=85,
                                          net_profit=-20, **receipt))
        self.assertEqual(case.market().at(1).input_id, first)
        self.assertIsNone(case.updates(2)["filing_signal"])
        self.assertEqual(case.updates(3)["filing_signal"], -1)
        self.assertNotIn("amended", json.dumps(case.updates(3)))
        for key in ("publication_id", "document_id", "sha256"):
            case.data["filings"][-1].pop(key)
        self.assertIn("filing_conflict", case.updates(3)["reasons"])

    def test_replacement_at_the_original_instant_and_ambiguous_publication_aliases(self):
        for mode in ("body", "issuer", "alias", "shared", "versions"):
            case = self.prepare()
            if mode == "body":
                self.documents.append(dict(self.documents[0], sha256=_sha("other")))
            elif mode == "versions":
                self.notices.append(dict(self.notices[0], document_id="other"))
            elif mode == "shared":
                self.notices.append(dict(self.notices[0], publication_id="other", issuer="OTHER"))
            else:
                claim = dict(self.notices[0], received_at=self.stamps[1], document_id="alias")
                if mode == "issuer":
                    claim.update(issuer="OTHER")
                else:
                    claim.update(ticker="XNAS:OTHER")
                self.notices.append(claim)
                self.assertEqual(case.updates(0)["filing_signal"], 1)
            for _ in range(2):
                with self.subTest(mode=mode):
                    row = case.updates(1)
                    self.assertIsNone(row["filing_signal"])
                    self.assertIn("filing_document_changed" if mode == "body" else "filing_publication_conflict",
                                  row["reasons"])
                    self.assertEqual(row["news_signal"], 1)
                    self.documents.reverse()
                    self.notices.reverse()

    def test_story_follows_the_same_evidence_clocks_and_publication_window(self):
        case = self.prepare()
        self.notices.append(dict(self.notices[2], issuer="OTHER", received_at=self.stamps[1]))
        self.assertEqual(case.updates(0)["news_signal"], 1)
        self.assertIn("news_conflict", case.updates(1)["reasons"])
        self.assertIsNone(case.market().at(1).facts[case.ticker]["sentiment_7d"])
        self.assertIn("news_absent", case.updates(3, news_days=1)["reasons"])
        self.assertEqual(case.updates(3)["filing_signal"], 1)

    def test_dispute_follows_a_visible_alias_only_when_both_links_exist(self):
        case = self.prepare()
        alias = dict(self.notices[0], publication_id="alias", received_at=self.stamps[2])
        conflict = dict(alias, issuer="OTHER", received_at=self.stamps[1], document_id="alternate")
        self.notices.extend([conflict, alias])
        self.assertEqual(case.updates(1)["filing_signal"], 1)
        self.assertIn("filing_publication_conflict", case.updates(2)["reasons"])
        self.assertEqual(case.updates(2)["filing_issue_known_at"], _utc(self.stamps[2]))
        self.notices.reverse()
        self.assertIsNone(case.updates(2)["filing_signal"])

    def test_exact_receipt_required_even_when_the_other_source_has_already_arrived(self):
        for field in ("received_at", "verification_received_at"):
            case = self.prepare()
            observed = self.documents if field == "received_at" else self.notices
            observed[0]["received_at"] = self.stamps[1]
            with self.assertRaises(ValueError):
                case.market()
            case.filing[field] = self.stamps[1]
            with self.assertRaises(ValueError):
                case.market()
            case.filing["reviewed_at"] = self.stamps[1]
            self.assertIsNone(case.updates(0)["filing"])
            self.assertEqual(case.updates(1)["filing_signal"], 1)
            observed[0]["received_at"] = _utc(self.stamps[1])[:-6] + ".000000001Z"
            with self.assertRaises(ValueError):
                case.market()

    def test_reject_partial_binding_unmatched_declaration_or_untrusted_path(self):
        for mutate in (
            lambda c: c.filing.pop("sha256"),
            lambda c: c.filing.pop("verification_received_at"),
            lambda c: c.item.pop("publication_id"),
            lambda c: c.filing.update(document_id="../sensitive"),
            lambda c: self.notices[0].update(issuer="another"),
            lambda c: self.notices[0].update(published_at=c.days[0]["open"]),
            lambda c: self.documents[0].update(sha256=_sha("different")),
            lambda c: self.documents[0].update(sha256="F"*64),
            lambda c: self.documents[0].update(path="/tmp/file"),
            lambda c: self.notices[0].update(ticker="XLON:WRONG"),
            lambda c: self.notices[0].update(received_at="2025-01-05T17:00:00+00:60"),
        ):
            case = self.prepare()
            mutate(case)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                case.market()

    def test_collection_retry_and_late_replacement_preserve_a_legacy_prefix(self):
        case = self.prepare()
        stamp = (datetime.fromisoformat(self.stamps[0]) + timedelta(microseconds=1)).isoformat()
        base_data = dict(case.data, sessions=case.days[:1], bars=case.data["bars"][:2])
        self.documents.append(dict(self.documents[0], received_at=stamp, sha256=_sha("overwritten")))
        base_data["filing_documents"] = self.documents[:-1]
        old_id = case.market().at(0).input_id
        with TemporaryDirectory() as folder:
            base, batch, dest = (Path(folder) / name for name in ("base", "delta", "next"))
            base.write_text(json.dumps(base_data))
            batch.write_text(json.dumps(case.data))
            result = extend_evidence(base, batch, dest)
            self.assertEqual(result["previous_input_id"], old_id)
            self.assertEqual(result["groups"]["filing_documents"]["new"], 1)
            self.assertEqual(extend_evidence(base, batch, dest)["added"], 0)
        self.assertEqual(case.updates(0)["filing_signal"], 1)
        self.assertIsNone(case.updates(1)["filing_signal"])
