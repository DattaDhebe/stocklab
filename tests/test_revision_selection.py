"""Receipt selection must stay local to one projection of the original claims."""

import unittest
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

from stock_pick_lab import evidence
from tests.test_evidence import fixture


def project(data, index=-1):
    day = date.fromisoformat(data["sessions"][index]["date"])
    return evidence.Evidence(evidence._Manifest(data), day, None)


class RevisionSelectionTests(unittest.TestCase):
    def test_singleton_claims_do_not_sort_and_unchanged_prices_need_one_index(self):
        data = fixture(count=255)
        data["bars"].append(dict(data["bars"][0]))
        with patch.object(evidence, "_revisions", wraps=evidence._revisions) as versions:
            view = project(data)
        self.assertEqual(view.counts["duplicates"], 1)
        self.assertLessEqual(versions.call_count, 1)
        market = view.market(selector="full")
        with patch.object(evidence, "_series", wraps=evidence._series) as index:
            rows = market.candidates(254)
        self.assertEqual(index.call_count, 1)
        self.assertEqual(rows[0]["volume"], 300000)

    def test_nonzero_singleton_is_never_an_original_even_for_index_or_withdrawal(self):
        data = fixture(count=3)
        data["bars"][0].update(revision=1, withdrawn=True)
        data["bars"][1].update(revision=2)
        view = project(data)
        self.assertEqual(view.counts, {"source": 6, "accepted": 4, "unresolved": 2,
                                       "duplicates": 0, "excluded": 0})
        self.assertEqual(view.blocked["XNAS:007.A"], ["price_conflict"])
        self.assertNotIn(view.sessions[0], view.received["INDEX:LOCAL"])
        self.assertNotIn(view.sessions[0], view.received["XNAS:007.A"])

    def test_latest_valid_correction_cannot_mask_inconsistent_earlier_claims(self):
        for fault, unexpected, reason in (
            ("tied corrections", {"revision": 1}, "price_conflict"),
            ("changed terms", {"limit_down": 50, "limit_up": 200}, "price_conflict"),
            ("changed issuer", {"issuer": "OTHER"}, "issuer_conflict"),
            ("changed withdrawal", {"withdrawn": True}, "price_conflict"),
        ):
            with self.subTest(fault=fault):
                data = fixture(count=3)
                first = data["bars"][0]
                second = dict(first, revision=1, received_at=data["sessions"][1]["open"])
                third = dict(first, revision=2, received_at=data["sessions"][2]["open"])
                # The last claim in the file is evidence about an earlier revision.
                disputed = dict(first, **unexpected)
                data["bars"].extend([third, second, disputed])
                view = project(data)
                self.assertEqual(view.counts["unresolved"], 4)
                self.assertEqual(view.blocked[first["ticker"]], [reason])
                self.assertNotIn(view.sessions[0], view.received[first["ticker"]])

    def test_late_duplicates_and_revisions_preserve_the_original_visible_digest(self):
        data = fixture(count=4)
        first = data["bars"][0]
        ticker = first["ticker"]
        original = project(data, 0)
        later = [row["open"] for row in data["sessions"][1:]]
        amended = dict(first, revision=2, received_at=later[1], volume=111, limit_down=50, limit_up=200)
        data["bars"].extend([dict(amended, received_at=later[2]), amended,
                             dict(first, revision=1, received_at=later[0], withdrawn=True)])
        self.assertEqual(original.input_id, project(data, 0).input_id)
        self.assertEqual(project(data, 1).blocked[ticker], ["price_withdrawn"])
        view = project(data)
        self.assertEqual(view.counts, {"source": 11, "accepted": 8, "duplicates": 1,
                                       "excluded": 2, "unresolved": 0})
        self.assertEqual(view.received[ticker][original.as_of], datetime.fromisoformat(later[1]).astimezone(UTC))
        self.assertEqual(view.price_limits[ticker][original.as_of], (50, 200))
        self.assertEqual(view.market().series[ticker][original.as_of].volume, 111)
        self.assertEqual(view.market().at(0).input_id, original.input_id)

    def test_reprojection_checks_every_receipt_even_if_list_identity_and_length_are_unchanged(self):
        data = fixture(count=4)
        view = project(data)
        market = view.market()
        source = view._source.observations
        first = source[0]
        day, key = view.sessions[0], first[2][0].key
        initial_id = view.input_id
        source.append(first)
        duplicate = market.reproject().evidence
        self.assertEqual(duplicate.counts["duplicates"], 1)
        self.assertNotEqual(duplicate.input_id, initial_id)
        market.series[key].clear()
        view.received.clear()
        view.raw_bars.clear()
        stamp, revision, (bar, issuer, limits, _) = first
        source[-1] = stamp, revision, (bar, issuer, limits, True)
        disputed = market.reproject().evidence
        self.assertNotEqual(disputed.input_id, duplicate.input_id)
        self.assertEqual(disputed.counts["unresolved"], 2)
        self.assertNotIn(day, disputed.received[key])
        source.pop()
        restored = market.reproject()
        self.assertEqual(restored.evidence.input_id, initial_id)
        self.assertEqual(restored.series[key][day], bar)

    def test_last_benchmark_receipt_can_disqualify_all_earlier_index_prices(self):
        data = fixture(count=4)
        before = project(data, 2)
        data["bars"][-1]["issuer"] = "DIFFERENT"
        self.assertEqual(before.input_id, project(data, 2).input_id)
        view = project(data)
        self.assertTrue(view._mixed_benchmark)
        self.assertEqual(view.counts["unresolved"], 4)
        self.assertNotIn("INDEX:LOCAL", view.received)

    def test_same_session_cutoff_includes_equal_stamp_but_never_the_next_microsecond(self):
        data = fixture(count=1)
        first = data["bars"][0]
        cutoff = data["sessions"][0]["decision"]
        revised = dict(first, revision=1, received_at=cutoff, volume=7000)
        data["bars"].append(revised)
        original = project(data)
        next_tick = original.cutoff + timedelta(microseconds=1)
        data["bars"].append(dict(revised, received_at=next_tick.isoformat(), volume=1))
        standard = project(data)
        self.assertEqual(standard.input_id, original.input_id)
        self.assertEqual(standard.market().series[first["ticker"]][original.as_of].volume, 7000)
        late = evidence.Evidence(standard._source, original.as_of, next_tick)
        self.assertEqual(late.counts["unresolved"], 3)
        self.assertNotIn(first["ticker"], late.received)
