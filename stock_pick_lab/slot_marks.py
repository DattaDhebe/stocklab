"""Compare shortlist portfolios at their last jointly booked closing prices."""

from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

from .arithmetic import research_arithmetic
from .economics import _bar_at, _cash_arithmetic, _decimal, _sensitivity_bill
from .evidence import _require
from .horizon_account_metrics import _read
from .horizon_sale import _money
from .sale_labels import _plain
from .validation import _digest

_ZERO = Decimal(0)


@dataclass(frozen=True)
class CostRecord:
    """One booked purchase as of a specific close, with any actual sale through that day."""

    net: Decimal
    charges: Decimal
    quantity: int
    entry_day: str
    exit_day: str | None
    exit_reason: str | None
    rise: bool | None
    repriced: tuple[Fraction, Fraction, Fraction, bool] | None
    stressed_buy: Fraction | None
    stressed_sale: Fraction | None
    income: Fraction | None
    mark: Fraction | None


@dataclass(frozen=True)
class _Holding:
    debit: Decimal
    value: Decimal
    income: Decimal
    history: str
    receipt: CostRecord


@research_arithmetic()
def _entry_cost(trade, quantity):
    """Rebill only the actual entry, before any subsequent ex-date changes to shares."""
    terms = trade.terms
    _require(isinstance(trade.entry_open, Fraction) and trade.entry_open > 0
             and type(quantity) is int and quantity == trade.fixed_quantity > 0, "Invalid purchase receipt")
    raw = trade.entry_open * quantity * Fraction(terms.scale)
    _require(raw * (1 + Fraction(terms.slip)) == trade.buy
             and _sensitivity_bill(terms, "buy", trade.buy).total == trade.buy_fee,
             "Changed purchase turnover or fee")
    doubled = replace(terms, multiple=2)
    turnover = raw * (1 + Fraction(doubled.slip))
    buy = _money(turnover)
    return turnover, Fraction(trade.buy) - Fraction(buy), Fraction(_sensitivity_bill(doubled, "buy", buy).total)


def _holding(view, book, lot, previous):
    position = lot.position
    trade = position._lot
    day = view.as_of
    key = str(lot.signal), lot.row["ticker"], lot.row["issuer"]
    _require(lot.entered and key == (str(position._signal), trade.ticker, position._issuer)
             and book.trail[key] == ("entry", "entry", lot.row["rank"])
             and not position._done and trade.shares > 0 and trade.terms == book.terms
             and trade.result["day"] == str(day), "Invalid booked holding")
    bar = _bar_at(view.series.get(trade.ticker, {}), trade.ticker, day)
    _require(bar is not None, "Missing booked closing price")
    price = _decimal(bar.close)
    _require(price * trade.shares * book.terms.scale + trade.paid == position.value
             and trade.buy + trade.buy_fee == position.cost > 0, "Inconsistent opening debit or closing mark")
    prior = previous.get(key)
    quantity, entry = trade.result["quantity"], trade.result["entry_day"]
    _require((prior is None) == (entry == str(day))
             and (prior is None or (prior.debit, prior.receipt.charges, prior.receipt.quantity,
                                     prior.receipt.entry_day) == (position.cost, trade.buy_fee, quantity, entry)),
             "Changed purchase history")
    net = position.value - position.cost
    repriced = stressed_buy = income = mark = None
    if book.slot_repricing and book.terms.multiple == 1:
        # A split or settled dividend changes the mark, never the original
        # purchase invoice. No hypothetical sale or exit charge is added.
        if prior is None:
            stressed_buy, slip, fees = _entry_cost(trade, quantity)
        else:
            stressed_buy = prior.receipt.stressed_buy
            slip, fees = prior.receipt.repriced[:2]
        income = Fraction(trade.paid)
        mark = Fraction(position.value) - income
        repriced = slip, fees, Fraction(net) + Fraction(trade.buy_fee) + slip - fees, False
    receipt = CostRecord(net, trade.buy_fee, quantity, entry, None, None, None, repriced,
                         stressed_buy, None, income, mark)
    # Exclude the displayed slot. The same purchase can occupy different
    # ranks, but a changed protection level or a different prior mark matters.
    history = _digest([prior.history if prior else None, key, str(day), str(price),
                       trade.result["entry_day"], trade.result["quantity"], trade.lot, trade.shares,
                       str(trade.buy), str(trade.buy_fee), str(trade.paid), str(position.value),
                       str(trade.stop), str(trade.target), str(position._period[-1]), position._adverse,
                       trade.result["target_trigger_day"], trade.result["attempts"], trade.result["adjustments"]])
    return key, _Holding(position.cost, position.value, trade.paid, history, receipt)


@dataclass(frozen=True)
class _Close:
    day: str
    sessions: int
    completed: int
    cash: Decimal
    equity: Decimal
    drawdown_pct: float
    held: MappingProxyType


class _Journal:
    """Keep one immutable sale record per purchase, never a daily copy of all past sales."""

    def __init__(self):
        self.sales = []
        self.pnl = _ZERO
        self.held = {}

    def capture(self, view, book, sessions):
        day = str(view.as_of)
        _require(book.days + 1 == sessions and len(book.sales) >= len(self.sales),
                 "Nonconsecutive shortlist valuations")
        additions = book.sales[len(self.sales):]
        if additions and book.slot_repricing:
            # Reuse the settled-account validation, including the exact
            # repricing identity, once when a new sale enters the journal.
            _read(additions, set(), {})
            _require(all(("repriced" in sale) == (book.terms.multiple == 1) for sale in additions),
                     "Missing or unexpected shortlist repricing")
        for sale in additions:
            key = sale["signal_date"], sale["ticker"], sale["issuer"]
            _require(sale["day"] == day and sale["gross_pnl"] == sale["net_pnl"] + sale["charges"]
                     and book.trail[key][0] == "completed", "Inconsistent booked sale")
            basis = (None, None, None)
            if book._slot_sales is not None:
                _require(key in book._slot_sales, "Missing shortlist sale basis")
                basis = book._slot_sales[key]
            receipt = CostRecord(sale["net_pnl"], sale["charges"], sale["quantity"], sale["entry_day"],
                                 sale["day"], sale["reason"], sale["sale_rise"], sale.get("repriced"), *basis, None)
            self.sales.append((key, receipt))
            self.pnl += sale["net_pnl"]
        self.held = dict(_holding(view, book, lot, self.held) for lot in book.lots)
        _require(len(self.held) == len(book.lots)
                 and book.initial + self.pnl == book.cash + sum(x.debit for x in self.held.values())
                 and book.equity == book.cash + sum(x.value for x in self.held.values()),
                 "Unreconciled booked cash or closing equity")
        return _Close(day, sessions, len(self.sales), book.cash, book.equity, float(100 * book.drawdown),
                      MappingProxyType(self.held))

    def cost_records(self, close):
        """Return only purchases booked at this cutoff, even after a later sale or halt."""
        records = dict(self.sales[:close.completed])
        records.update((key, x.receipt) for key, x in close.held.items())
        _require(len(records) == close.completed + len(close.held)
                 and all((r.exit_day or r.entry_day) <= close.day for r in records.values()),
                 "Inconsistent purchases at shared close")
        return MappingProxyType(records)

    def read(self, close):
        sales = self.sales[:close.completed]
        contributions = {key: receipt.net for key, receipt in sales}
        closed = sum(contributions.values(), _ZERO)
        contributions.update((key, x.value - x.debit) for key, x in close.held.items())
        _require(len(contributions) == close.completed + len(close.held), "Repeated purchase at shared close")
        movement = sum(contributions.values(), _ZERO) - closed
        fees = sum((x.receipt.charges for x in close.held.values()), _ZERO)
        income = sum((x.income for x in close.held.values()), _ZERO)
        return contributions, {
            "cash": _plain(close.cash), "equity": _plain(close.equity), "max_drawdown_pct": close.drawdown_pct,
            "completed": close.completed, "closed_net": _plain(closed),
            "closed_fees": _plain(sum((r.charges for _, r in sales), _ZERO)),
            "open": len(close.held), "open_change": _plain(movement), "open_fees": _plain(fees),
            "income": _plain(income), "price_change": _plain(movement + fees - income),
        }


def _same_outstanding(book, close):
    # A failed session may have advanced a position without booking it.
    # Use only the last successful snapshot and the recorded interruption.
    return (book.halt and book.halt["date"] > close.day and book.halt["reason"] != "disputed_sale_action"
            and book.last.isoformat() == close.day and close.held
            and book.cash == close.cash and len(book.lots) == len(close.held)
            and all(lot.entered for lot in book.lots)
            and {(str(lot.signal), lot.row["ticker"], lot.row["issuer"]) for lot in book.lots} == close.held.keys())


class MarkHistory:
    """Freeze a separate cutoff for every pair before making new reservations."""

    def __init__(self, pairs):
        self.common = dict.fromkeys(pairs)
        self.journals = {name: _Journal() for pair in self.common for name in pair}
        self.latest = None
        self.through = None
        self.sessions = 0

    @_cash_arithmetic()
    def observe(self, view, books):
        _require(self.through is None or view.sessions[-2] == self.through, "Expected successive closing sessions")
        self.through = view.as_of
        self.sessions += 1
        snapshots = {k: journal.capture(view, books[k], self.sessions)
                     for k, journal in self.journals.items() if books[k].last == self.through}
        self.latest = MappingProxyType(snapshots) if snapshots and len(snapshots) == len(self.journals) else None
        for pair in self.common:
            if all(name in snapshots for name in pair):
                self.common[pair] = tuple(snapshots[k] for k in pair)

    @_cash_arithmetic()
    def report(self, books, *, due, last_signal):
        result = {}
        for (old, new), pair in self.common.items():
            key = f"{new}_vs_{old}"
            if pair is None:
                result[key] = None
                continue
            left, right = pair
            a, b = books[old], books[new]
            _require(a.initial == b.initial and a.terms == b.terms and left.day == right.day,
                     "Mismatched portfolio comparison")
            x, before = self.journals[old].read(left)
            y, after = self.journals[new].read(right)
            settled = due is not None and all(
                book.last == due and not book.lots and not book.halt for book in (a, b))
            matched = None
            if (due is not None and self.through == due and str(last_signal) <= left.day
                    and a.halt == b.halt and left.held == right.held
                    and _same_outstanding(a, left) and _same_outstanding(b, right)):
                matched = _plain(right.cash - left.cash)
            groups = {}
            total = _ZERO
            for group, keys in (("shared", x.keys() & y.keys()), ("added", y.keys() - x.keys()),
                                ("omitted", x.keys() - y.keys())):
                change = sum((y.get(k, _ZERO) - x.get(k, _ZERO) for k in keys), _ZERO)
                held_before, held_after = keys & left.held.keys(), keys & right.held.keys()
                open_change = sum((y[k] for k in held_after), _ZERO) - sum((x[k] for k in held_before), _ZERO)
                total += change
                groups[group] = {"purchases": len(keys), "change": _plain(change),
                                 "closed_change": _plain(change - open_change), "open_change": _plain(open_change),
                                 "open_before": len(held_before), "open_after": len(held_after)}
            _require(total == right.equity - left.equity, "Unreconciled change at shared close")
            result[key] = {
                "date": left.day, "sessions": left.sessions, "excluded_sessions": self.sessions - left.sessions,
                "settled": settled, "before": before, "after": after, **groups,
                "equity_change": _plain(total), "matched_cash_change": matched,
            }
        return result


def summarize_marks(scenarios):
    """Count comparisons without summing money or treating repeated scenarios as independent trials."""
    groups = defaultdict(list)
    for case in scenarios:
        for pair, row in case["slot_marks"].items():
            groups[case["cohort"], case["horizon"], case["costs"], pair].append(row)
    totals = []
    for (cohort, horizon, costs, pair), rows in sorted(groups.items()):
        counts = {k: dict.fromkeys(("lead", "deficit", "tie"), 0) for k in ("settled", "partial", "matched_cash")}
        for row in rows:
            if row is None:
                continue
            for sample, value in (("settled" if row["settled"] else "partial", row["equity_change"]),
                                  ("matched_cash", row["matched_cash_change"])):
                if value is not None:
                    change = Decimal(value)
                    counts[sample]["lead" if change > 0 else "deficit" if change < 0 else "tie"] += 1
        totals.append({"cohort": cohort, "horizon": horizon, "costs": costs, "pair": pair,
                       "settings": len(rows), "unavailable": rows.count(None), **counts})
    policy = "shortlist-shared-close-v1"
    return {"policy": policy, "digest": _digest([policy, [s["slot_marks"] for s in scenarios], totals]),
            "groups": totals, "training_allowed": False}
