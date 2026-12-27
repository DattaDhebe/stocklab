"""Point-in-time sector classifications from separately dated review receipts."""

from collections import defaultdict
from datetime import datetime
from typing import NamedTuple

from .data import _identity
from .evidence import _clock, _index, _label, _require

_FIELDS = {"ticker", "issuer", "sector", "received_at", "reviewed_at", "expires_at"}


class _Review(NamedTuple):
    ticker: str
    issuer: str
    sector: str
    sector_index: str | None
    received_at: datetime
    reviewed_at: datetime
    expires_at: datetime


def _parse(row, exchange):
    _require(isinstance(row, dict) and _FIELDS <= row.keys() <= _FIELDS | {"sector_index"}
             and all(isinstance(value, str) for value in row.values()), "Invalid sector review fields")
    _require(row["ticker"].count(":") == 1 and
             ("sector_index" not in row or row["sector_index"].count(":") == 1),
             "Expected exchange-qualified listing and index codes")
    venue, symbol = _identity(*row["ticker"].split(":"))
    _require(venue == exchange, "Sector review outside the configured exchange")
    received, reviewed, expires = (_clock(row[k]) for k in ("received_at", "reviewed_at", "expires_at"))
    _require(received <= reviewed < expires, "Sector review must follow receipt and precede expiry")
    return _Review(f"{venue}:{symbol}", _label(row["issuer"]), _label(row["sector"]),
                   _index(row.get("sector_index")), received, reviewed, expires)


def parse_reviews(rows, exchange) -> tuple[_Review, ...]:
    """Validate every claim, including future ones, and collapse identical observations."""
    _require(isinstance(rows, list) and isinstance(exchange, str), "Expected a list of sector reviews")
    venue, _ = _identity(exchange, "X")
    _require(venue != "INDEX", "A sector review requires a stock exchange")
    return tuple(dict.fromkeys(_parse(row, venue) for row in rows))


def _state(rows, cutoff):
    latest = max((r.reviewed_at for r in rows if r.reviewed_at <= cutoff), default=None)
    if latest is None:
        return "pending", None, None
    # Resolve ties before expiry. Waiting for one side of a conflict to expire
    # cannot validate the other side or revive an older assignment.
    terms = {(r.sector, r.sector_index, r.expires_at) for r in rows if r.reviewed_at == latest}
    if len(terms) != 1:
        return "conflict", None, None
    sector, index, expires = terms.pop()
    if cutoff >= expires:
        return "expired", None, None
    return "current", sector, index


def visible_reviews(records, cutoff, issuers):
    """Return applicable states and the full visible receipt history for the input digest."""
    _require(isinstance(cutoff, datetime) and cutoff.utcoffset() is not None,
             "Expected an offset-aware sector review cutoff")
    matched = defaultdict(list)
    visible = set()
    for row in records:
        if row.received_at > cutoff:
            continue
        claim = (row.ticker, row.issuer, row.received_at)
        if row.reviewed_at <= cutoff:
            # The empty string is outside the valid index namespace and sorts
            # consistently alongside a competing claim that supplies an index.
            claim += (row.reviewed_at, row.expires_at, row.sector, row.sector_index or "")
        visible.add(claim)
        if issuers.get(row.ticker) == row.issuer:
            matched[row.ticker].append(row)
    states = {key: _state(rows, cutoff) for key, rows in sorted(matched.items())}
    return states, tuple(sorted(visible))
