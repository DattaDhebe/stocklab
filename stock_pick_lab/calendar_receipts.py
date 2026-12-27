"""Preserve the full precision of an external calendar document receipt."""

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
