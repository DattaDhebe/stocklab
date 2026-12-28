"""Compare declared exchange trades with the bars available at each paper risk check."""

from bisect import bisect_right
from collections import defaultdict
from decimal import Decimal
from itertools import pairwise

from .calendar_receipts import PreciseReceipt, parse_receipt
from .evidence import _clock, _require

_OPEN = {"price", "quantity", "event_at", "received_at"}
_BAR = {"ticker", "issuer", "opened_at", "start", "end", "low", "high", "volume", "observed_at", "received_at"}


def _instant(text):
    _require(type(text) is str and len(text) <= 64 and not text.endswith("-00:00"),
             "Expected a trade timestamp with a known offset")
    value = parse_receipt(text)
    return (value.floor, value.remainder) if isinstance(value, PreciseReceipt) else (value, "")


def _price(value):
    _require(type(value) in (int, Decimal) and Decimal("1e-8") <= value <= 10**12,
             "Expected a positive raw trade price")
    return value


def _size(value):
    _require(type(value) is int and 0 < value <= 10**12, "Expected a positive trade size")
    return value


class TradeAudit:
    """Keep trade records separate from holding quantities, fill prices and protective levels."""

    def __init__(self, positions, session, first):
        self.session = session
        self.lots = {}
        self.prints = defaultdict(list)
        self.bars = defaultdict(list)
        self.forming = 0
        for item in positions:
            if "opened_at" not in item:
                _require("entry_print" not in item, "An entry trade needs a purchase time")
                continue
            ticker = item["ticker"]
            opened = _instant(item["opened_at"])
            _require((session.opening, "") <= opened <= (min(session.close, first), "")
                     and session.valid_at(opened[0]), "Purchase outside the observed session")
            self.lots[ticker] = item["issuer"], opened
            if "entry_print" in item:
                trade = item["entry_print"]
                _require(type(trade) is dict and trade.keys() == _OPEN, "Invalid entry trade")
                event = _instant(trade["event_at"])
                _require((session.opening, "") <= event <= _instant(trade["received_at"]) <= opened
                         and session.valid_at(event[0]), "Entry trade unavailable at purchase")
                self.prints[ticker].append((event, "entry", _price(trade["price"]), _size(trade["quantity"])))

    def split(self, snapshot):
        # Do not change the original snapshot used for prefix verification.
        plain = snapshot.copy()
        bars = plain.pop("trade_bars", [])
        if "trade_bars" in snapshot:
            _require(type(bars) is list and bars, "Expected a nonempty list of trade bars")
        sizes = {}
        for side in ("primary", "secondary"):
            quotes = snapshot[side]["quotes"]
            _require(type(quotes) is list, "Expected a list of quotes")
            clean = []
            for quote in quotes:
                _require(type(quote) is dict, "Expected a quote record")
                if "trade_size" in quote:
                    quote = quote.copy()
                    ticker = quote["ticker"]
                    _require(ticker in self.lots and quote["issuer"] == self.lots[ticker][0]
                             and (ticker, side) not in sizes, "Trade requires a unique held listing")
                    # Validate the original offsets before the quote comparison
                    # normalizes them to UTC and loses an unknown offset marker.
                    _instant(quote["event_at"])
                    _instant(quote["received_at"])
                    sizes[ticker, side] = _size(quote.pop("trade_size"))
                clean.append(quote)
            plain[side] = {**snapshot[side], "quotes": clean}
        return plain, sizes, bars

    def _add_bars(self, rows, compared):
        changed = set()
        for bar in rows:
            _require(type(bar) is dict and bar.keys() == _BAR, "Invalid trade bar fields")
            ticker = bar["ticker"]
            _require(ticker in self.lots and self.lots[ticker] == (bar["issuer"], _instant(bar["opened_at"])),
                     "Trade bar does not match the holding")
            start, end = _instant(bar["start"]), _instant(bar["end"])
            observed, received = _instant(bar["observed_at"]), _instant(bar["received_at"])
            _require((self.session.opening, "") <= start < end <= (self.session.close, "")
                     and start <= observed <= received <= (compared, "")
                     and self.session.valid_at(start[0]) and self.session.valid_at(observed[0]),
                     "Invalid bar interval or delivery")
            low, high, volume = _price(bar["low"]), _price(bar["high"]), bar["volume"]
            _require(low <= high and type(volume) is int and 0 <= volume <= 10**18, "Invalid range or volume")
            if observed < end:
                self.forming += 1
                continue
            self.bars[ticker].append((start, end, low, high, volume))
            changed.add(ticker)
        for ticker in changed:
            intervals = sorted(set(self.bars[ticker]))
            _require(all(a[1] <= b[0] for a, b in pairwise(intervals)), "Ambiguous closed trade bars")
            self.bars[ticker] = intervals

    def check(self, pair, sizes, bars):
        compared = _clock(pair["compared_at"])
        current = set()
        for row in pair["rows"]:
            ticker = row["ticker"]
            if ticker not in self.lots:
                continue
            for side in ("primary", "secondary"):
                quote = row[side]
                event = _instant(quote["event_at"]) if quote and quote["event_at"] else None
                if event:
                    _require(event > self.lots[ticker][1], "Holding quote must follow the purchase")
                if (ticker, side) in sizes:
                    _require(event and row["status"] == "within_tolerance", "Trade needs a valid timed quote")
                    self.prints[ticker].append((event, side, Decimal(quote["price"]), sizes[ticker, side]))
                    current.add((ticker, side, event))
        self._add_bars(bars, compared)
        reasons, invalid = set(), set()
        checked = conflicts = retained = 0
        for ticker, prints in self.prints.items():
            intervals = self.bars[ticker]
            retained += len(prints)
            groups = defaultdict(list)
            for event, side, price, quantity in prints:
                index = bisect_right(intervals, event, key=lambda item: item[0]) - 1
                if index < 0 or event >= intervals[index][1]:
                    continue
                groups[index, side].append((event, price, quantity))
            # Events must advance on each feed. Separate feeds can describe the
            # same trade, and the entry report has no declared feed.
            for (index, side), observations in groups.items():
                _, _, low, high, volume = intervals[index]
                checked += len(observations)
                excess = sum(size for _, _, size in observations) > volume
                if excess:
                    issue = "total_size_above_volume" if len(observations) > 1 else "size_above_volume"
                    reasons.add(f"{ticker}/{side}_{issue}")
                for event, price, _ in observations:
                    if not low <= price <= high:
                        reasons.add(f"{ticker}/{side}_price_outside_bar")
                    elif not excess:
                        continue
                    conflicts += 1
                    if (ticker, side, event) in current:
                        invalid.add((ticker, side))
        audit = {"retained": retained, "checked": checked, "forming": self.forming,
                 "pending": retained - checked, "conflicts": conflicts}
        return audit, sorted(reasons), invalid
