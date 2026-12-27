"""Check optional, local notice and attachment receipts for issuer evidence."""

import re
from collections import defaultdict

from .evidence import _clock, _require, _source_id

_LINK = {"publication_id", "document_id", "sha256"}


def _id(value):
    _require(type(value) is str, "Expected an opaque publication or document identifier")
    return _source_id(value)


def _checksum(value):
    _require(type(value) is str and re.fullmatch("[0-9a-f]{64}", value), "Invalid disclosure document checksum")
    return value


class DisclosureSources:
    """Store receipt claims, never a file path or a request to a provider."""

    def __init__(self, data, identity):
        self.documents = []
        self.notices = []
        for row in data.get("filing_documents", ()):
            self.documents.append((_clock(row["received_at"]), _id(row["document_id"]), _checksum(row["sha256"])))
        for row in data.get("filing_notices", ()):
            published, received = _clock(row["published_at"]), _clock(row["received_at"])
            _require(published <= received, "Notice receipt predates publication")
            self.notices.append((received, _id(row["publication_id"]), _id(row["document_id"]),
                                 *identity(row), published))
        self._bodies = set(self.documents)
        self._claims = set(self.notices)

    def bind(self, row, identity, terms):
        if _LINK.isdisjoint(row):
            return
        _require(_LINK <= row.keys() and "verification_received_at" in terms,
                 "Supply both receipts and all disclosure identifiers")
        publication, slot, digest = _id(row["publication_id"]), _id(row["document_id"]), _checksum(row["sha256"])
        notice = (terms["verification_received_at"], publication, slot, *identity, terms["published_at"])
        _require(notice in self._claims and (terms["received_at"], slot, digest) in self._bodies,
                 "Missing exact notice or document receipt for this disclosure")
        terms.update(publication_id=publication, document_id=slot, sha256=digest)


class VisibleSources:
    """Resolve slot changes and identity disputes only as of the requested clock."""

    def __init__(self, sources, cutoff):
        self.documents = [r for r in sources.documents if r[0] <= cutoff]
        self.notices = [r for r in sources.notices if r[0] <= cutoff]
        self._versions = defaultdict(list)
        for when, slot, digest in self.documents:
            self._versions[slot].append((when, digest))

        owners, arrivals = {}, set()
        aliases = defaultdict(set)
        self._disputes = {}
        for when, publication, slot, ticker, issuer, published in sorted(self.notices):
            # Check both aliases. A new code for the very same publication
            # cannot silence a competing ticker or issuer.
            attachment = slot, published
            owner = ticker, issuer
            conflict = publication in self._disputes or attachment in self._disputes
            for key in (publication, attachment):
                if owners.setdefault(key, owner) != owner:
                    conflict = True
            # Count the first observation of an edition, never a later refresh.
            if attachment not in aliases[publication]:
                if (publication, when) in arrivals:
                    conflict = True
                aliases[publication].add(attachment)
                aliases[attachment].add(publication)
                arrivals.add((publication, when))
            # A dispute reaches earlier aliases when the linking receipt
            # arrives. Each key is visited once, including across cycles.
            pending = [publication, attachment] if conflict else []
            while pending:
                key = pending.pop()
                if key not in self._disputes:
                    self._disputes[key] = when
                    pending.extend(aliases[key])

    def issue(self, terms):
        if "document_id" not in terms:
            return None
        slot = terms["document_id"]
        events = [(self._disputes[k], "publication_conflict")
                  for k in (terms["publication_id"], (slot, terms["published_at"])) if k in self._disputes]
        # An intervening changed body matters even if a later download restores
        # the original digest. Only a newly reviewed receipt can clear it.
        events.extend((when, "document_changed") for when, digest in self._versions[slot]
                      if when >= terms["received_at"] and digest != terms["sha256"])
        return min(events, default=None)
