"""Preserve the full precision of an external calendar document receipt."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

# Only separate the extra fractional digits. The regular evidence clock
# validates the date, time and complete offset, then converts them to UTC.
_EXTENDED = re.compile(r"([^.]+\.\d{6})(\d+)(Z|[+-]\d\d:\d\d)", re.ASCII)


@dataclass(frozen=True, slots=True)
class PreciseReceipt:
    """A UTC microsecond plus a strictly positive fraction of that microsecond."""

    floor: datetime
    remainder: str

    def __post_init__(self):
        if (not isinstance(self.floor, datetime) or self.floor.tzinfo is not UTC
                or not isinstance(self.remainder, str) or not self.remainder.isascii()
                or not self.remainder.isdecimal() or self.remainder.endswith("0")):
            raise ValueError("Invalid precise calendar receipt")

    def __str__(self):
        base = self.floor.isoformat(timespec="microseconds").removesuffix("+00:00")
        return base + self.remainder + "+00:00"


Receipt = datetime | PreciseReceipt


def parse_receipt(text: str) -> Receipt:
    """Preserve ordinary datetime values and store significant extra digits as text."""
    from .evidence import _clock

    match = _EXTENDED.fullmatch(text) if isinstance(text, str) else None
    if not match:
        return _clock(text)
    floor = _clock(match[1] + match[3])
    remainder = match[2].rstrip("0")
    return PreciseReceipt(floor, remainder) if remainder else floor


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Expected an offset-aware calendar clock")
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise ValueError("Calendar clock outside the UTC date range") from None


def available_by(receipt: Receipt, cutoff: datetime) -> bool:
    """Include an exact tie. A positive remainder is later than its floor."""
    instant = _utc(cutoff)
    if isinstance(receipt, PreciseReceipt):
        return receipt.floor < instant
    return _utc(receipt) <= instant


def canonical(receipt: Receipt) -> str:
    """Use the existing UTC ISO spelling with any significant extra digits."""
    if isinstance(receipt, PreciseReceipt):
        return str(receipt)
    return _utc(receipt).isoformat()


@dataclass(frozen=True, slots=True)
class Inventory:
    """Immutable summary of supplied claims, without access to the source documents."""

    review_id: str
    verified_at: datetime
    digest: str
    documents: tuple[tuple[str, str, int], ...]


def parse_inventory(value: dict) -> Inventory:
    """Check a named calendar review and all receipts without fetching or opening documents."""
    from .evidence import _clock, _require, _source_id

    def identifier(name):
        _require(type(name) is str, "Expected an opaque calendar identifier")
        return _source_id(name)

    keys = {"version", "review_id", "verified_at", "sources", "documents"}
    _require(type(value) is dict and keys <= value.keys() <= keys | {"reviewer_id"},
             "Invalid calendar review fields")
    version = value["version"]
    _require(type(version) is int and version in (1, 2), "Unsupported calendar review version")
    name = identifier(value["review_id"])
    reviewer = identifier(value.get("reviewer_id")) if version == 2 or "reviewer_id" in value else None
    verified = _clock(value["verified_at"])
    sources, docs = value["sources"], value["documents"]
    _require(type(sources) is list and type(docs) is list and 1 <= len(sources) <= (40 if version == 1 else 96)
             and len(sources) == len(docs), "Incomplete or oversized calendar inventory")
    remaining = {identifier(k) for k in sources}
    _require(len(remaining) == len(sources), "Repeated calendar source")
    sizes, receipts = {}, []
    total = 0
    for item in docs:
        _require(type(item) is dict and item.keys() == {"source_id", "sha256", "bytes", "received_at"},
                 "Invalid calendar document fields")
        key, digest, size = identifier(item["source_id"]), item["sha256"], item["bytes"]
        _require(key in remaining, "Repeated or undeclared calendar receipt")
        remaining.remove(key)
        _require(type(digest) is str and re.fullmatch("[0-9a-f]{64}", digest)
                 and type(size) is int and 1 <= size <= 10_000_000 and sizes.setdefault(digest, size) == size,
                 "Invalid or conflicting calendar document")
        total += size
        receipt = parse_receipt(item["received_at"])
        _require(available_by(receipt, verified), "Document receipt after calendar verification")
        receipts.append((key, digest, size, canonical(receipt)))
    _require(total <= 64_000_000, "Oversized calendar document inventory")
    # The matched source IDs are already present in the receipt tuples.
    receipts.sort()
    normalized = (version, name, reviewer, verified.isoformat(), receipts)
    encoded = json.dumps(normalized, separators=(",", ":")).encode()
    documents = tuple((key, digest, size) for key, digest, size, _ in receipts)
    return Inventory(name, verified, hashlib.sha256(encoded).hexdigest(), documents)
