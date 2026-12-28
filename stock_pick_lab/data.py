"""Validate daily bars and combine local CSV exports. No market-data connection."""

import csv
import datetime as dt
import re
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from .arithmetic import checked_float

_COLUMNS = ("date", "exchange", "symbol", "open", "high", "low", "close", "volume")
_SINGLE = ("date", "open", "high", "low", "close", "volume")
_IDENTIFIERS = {"exchange", "venue", "symbol", "ticker", "isin", "src", "tckrsymb", "mic"}
_VENUE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,19}")
_UDIFF = ("traddt", "src", "tckrsymb", "opnpric", "hghpric", "lwpric", "clspric", "ttltradgvol")
_SERIES = {"NSE": {"EQ"}, "BSE": {"A", "B"}}
_TICKER = re.compile(r"[A-Za-z0-9][A-Za-z0-9&._-]{0,31}")


@dataclass(frozen=True, slots=True)
class Bar:
    date: dt.date
    exchange: str
    symbol: str
    open: float
    high: float
    low: float
    close: float
    volume: int

    @property
    def key(self) -> str:
        return f"{self.exchange}:{self.symbol}"


def _valid_volume(value: object) -> bool:
    """Raw share counts follow the CSV contract. Split-adjusted series can be fractional."""
    return type(value) is int and 0 <= value < 10**18


def _valid_price(value: object) -> bool:
    """Apply the raw daily quote bounds before performing price arithmetic."""
    return type(value) in (int, float) and 1e-8 <= value <= 1e12


def _valid_ohlc(bar: Bar) -> bool:
    """A locked daily range is observable even when a fill is impossible."""
    return (_valid_price(bar.open) and _valid_price(bar.high)
            and _valid_price(bar.low) and _valid_price(bar.close)
            and bar.low <= bar.open <= bar.high and bar.low <= bar.close <= bar.high)


def _identity(venue: str, symbol: str) -> tuple[str, str]:
    if not _VENUE.fullmatch(venue):
        raise ValueError("invalid exchange code")
    if not _TICKER.fullmatch(symbol):
        raise ValueError("invalid symbol")
    return venue.upper(), symbol.upper()


def _bar(day: str, venue: str, symbol: str, numbers: list[str]) -> Bar:
    try:
        date = dt.date.fromisoformat(day)
    except ValueError:
        raise ValueError("expected a valid date in YYYY-MM-DD format") from None
    if day != date.isoformat():
        raise ValueError("expected date in YYYY-MM-DD format")
    venue, symbol = _identity(venue, symbol)
    *raw_prices, volume = numbers
    if any(not p.isascii() or "_" in p for p in raw_prices):
        raise ValueError("invalid OHLC number")
    try:
        prices = tuple(map(checked_float, raw_prices))
    except ValueError:
        raise ValueError("invalid OHLC number or loss of precision") from None
    if not all(map(_valid_price, prices)):
        raise ValueError("OHLC prices must be finite and between 1e-8 and 1e12")
    opening, high, low, close = prices
    if not (low <= opening <= high and low <= close <= high):
        raise ValueError("open and close must fall between low and high")
    if not re.fullmatch(r"[0-9]{1,18}(?:\.0+)?", volume):
        raise ValueError("expected non-negative integer volume")
    return Bar(date, venue, symbol, *prices, int(volume.split(".")[0]))


def _load(
    paths: list[Path], *, allow_udiff: bool, ticker: str | None = None
) -> tuple[list[Bar], int]:
    assigned = None
    if ticker is not None:
        if ticker.count(":") != 1:
            raise ValueError("expected ticker EXCHANGE:SYMBOL")
        venue, symbol = ticker.split(":")
        assigned = _identity(venue, symbol)
    bars: list[Bar] = []
    identities: dict[str, str] = {}
    skipped = 0
    for path in paths:
        start = len(bars)
        with path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.reader(source, strict=True)
            try:
                header = [s.strip().lower() for s in next(reader, [])]
                fields = set(header)
                if "" in fields or len(fields) != len(header):
                    raise ValueError("empty or duplicate column name")
                udiff = fields.issuperset((*_UDIFF, "sgmt", "fininstrmtp", "sctysrs"))
                if assigned is not None:
                    if not fields.issuperset(_SINGLE) or fields.intersection(_IDENTIFIERS):
                        raise ValueError("use --ticker only with a single-instrument Date,Open,"
                                         "High,Low,Close,Volume CSV without identifier columns")
                    columns = _SINGLE
                elif fields == set(_COLUMNS):
                    columns = _COLUMNS
                elif allow_udiff and udiff:
                    columns = _UDIFF
                else:
                    raise ValueError(f"expected columns {','.join(_COLUMNS)}")
                for values in reader:
                    if not values:
                        continue
                    if len(values) != len(header):
                        raise ValueError("row length differs from header")
                    row = dict(zip(header, (s.strip() for s in values)))
                    if udiff:
                        venue = row["src"].upper()
                        if venue not in _SERIES:
                            raise ValueError("unsupported UDiFF source")
                        if (
                            row["sgmt"].upper() != "CM"
                            or row["fininstrmtp"].upper() != "STK"
                            or row["sctysrs"].upper() not in _SERIES[venue]
                            or row["tckrsymb"].endswith("#")
                        ):
                            skipped += 1
                            continue
                    if assigned is not None:
                        day, *numbers = [row[col] for col in columns]
                        venue, symbol = assigned
                    else:
                        day, venue, symbol, *numbers = [row[col] for col in columns]
                    bar = _bar(day, venue, symbol, numbers)
                    if (udiff and (isin := row.get("isin", "").upper())
                            and identities.setdefault(bar.key, isin) != isin):
                        raise ValueError(f"ISIN changed for {bar.key}, review history first")
                    bars.append(bar)
                if len(bars) == start:
                    raise ValueError("no matching daily bars")
            except (ValueError, csv.Error) as exc:
                raise ValueError(f"{path.name} line {reader.line_num}: {exc}") from exc

    bars.sort(key=lambda b: (b.date, b.exchange, b.symbol))
    for previous, current in pairwise(bars):
        if previous.date == current.date and previous.key == current.key:
            raise ValueError(f"duplicate bar for {current.key} on {current.date}")
    return bars, skipped


def read_bars(path: str | Path) -> list[Bar]:
    """Load one canonical CSV in ascending session, exchange and symbol order."""
    return _load([Path(path)], allow_udiff=False)[0]


def collect(inputs: list[Path], output: Path, ticker: str | None = None, *,
            reuse: bool = False) -> dict:
    """Merge canonical and UDiFF files or assign a ticker to single-listing exports."""
    from .study import _outside_forecast_book

    if not inputs:
        raise ValueError("supply at least one input CSV")
    _outside_forecast_book(output)
    bars, skipped = _load([Path(p) for p in inputs], allow_udiff=True, ticker=ticker)
    output = Path(output)
    existing = reuse and output.exists()
    if existing:
        if read_bars(output) != bars:
            raise ValueError("Existing output differs. Keep both versions and review corrections.")
    else:
        with output.open("x", encoding="utf-8", newline="") as dest:
            writer = csv.writer(dest, lineterminator="\n")
            writer.writerow(_COLUMNS)
            writer.writerows(
                (b.date, b.exchange, b.symbol, b.open, b.high, b.low, b.close, b.volume)
                for b in bars
            )
    return {
        "input_files": len(inputs),
        "source_rows": len(bars) + skipped,
        "added": 0 if existing else len(bars),
        "duplicates": len(bars) if existing else 0,
        "unresolved": 0,
        "limitations": ["Daily CSV omits receipt times, identity evidence, calendars, actions and costs."],
        "rows": len(bars),
        "skipped_rows": skipped,
        "listings": len({b.key for b in bars if b.exchange != "INDEX"}),
        "first_date": bars[0].date.isoformat(),
        "last_date": bars[-1].date.isoformat(),
        "venues": sorted({b.exchange for b in bars}),
        "output": str(output),
    }
