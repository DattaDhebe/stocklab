"""Attribute shortlist cost sensitivity through a single close for all six accounts."""

from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from itertools import combinations

from .arithmetic import research_arithmetic
from .economics import _cash_arithmetic, _sensitivity_bill
from .evidence import _require
from .horizon_account_metrics import _value
from .horizon_sale import _money
from .sale_labels import _plain
from .slot_screen import LISTS
from .validation import _digest

_POLICY = "shortlist-costs-v1"
_COSTS = ("normal", "doubled")
_PAIRS = tuple(combinations(LISTS, 2))
_CHANGES = ("normal_change", "fee_effect", "slippage_effect", "fixed_change", "decision_effect", "doubled_change")
_GROUPS = ("shared", "added", "omitted")


def _amount(value):
    return _plain(_money(value))


@research_arithmetic()
def _resize(record, quantity, terms):
    """Apply the new size to the old path, then issue fresh invoices at stressed rates."""
    ratio = Fraction(quantity, record.quantity)
    buy = _money(record.stressed_buy * ratio)
    debit = _sensitivity_bill(terms, "buy", buy).total
    if record.exit_day is None:
        proceeds = record.mark * ratio
    else:
        sale = _money(record.stressed_sale * ratio)
        same = record.entry_day == record.exit_day
        bill = (terms.charges.sale_after_buy(buy, sale, 2) if same and terms.charges
                else _sensitivity_bill(terms, "sell", sale))
        proceeds = Fraction(sale) - Fraction(bill.total)
    # Preserve all billed digits when combining recurring trigger prices
    # with fees. Proportional income can recur after a change of quantity.
    net = proceeds + record.income * ratio - Fraction(buy) - Fraction(debit)
    with _cash_arithmetic():
        return Fraction(_money(net).quantize(Decimal("1e-512")))


def _read_account(pair, name, close):
    journal = pair.marks.journals[name]
    _, summary = journal.read(close)
    records = journal.cost_records(close)
    sales = [r for r in records.values() if r.exit_day is not None]
    gains = sum((Fraction(r.net) for r in sales if r.net > 0), Fraction())
    losses = -sum((Fraction(r.net) for r in sales if r.net < 0), Fraction())
    summary.update(rises=sum(r.rise for r in sales), net_wins=sum(r.net > 0 for r in sales),
                   expectancy=_value((gains - losses) / len(sales)) if sales else None,
                   profit_factor=_value(gains / losses) if losses else None)
    change = Fraction(close.equity) - Fraction(pair.books[name].initial)
    _require(change == sum(Fraction(r.net) for r in records.values()), "Unreconciled shortlist account")
    return summary, records, change


def _account(normal, doubled, name, closes):
    base, original, start = _read_account(normal, name, closes[0][name])
    stress, actual, end = _read_account(doubled, name, closes[1][name])
    fee = slip = fixed = Fraction()
    excess = resized = different = 0
    for record in original.values():
        movement, charges, change, high = record.repriced
        fee += Fraction(record.charges) - charges
        slip += movement
        fixed += change
        excess += high
    _require(start + fee + slip == fixed, "Inconsistent fixed-purchase repricing")

    shared = original.keys() & actual.keys()
    added = actual.keys() - original.keys()
    omitted = original.keys() - actual.keys()
    size = shared_change = Fraction()
    for key in shared:
        old, new = original[key], actual[key]
        _require(old.entry_day == new.entry_day, "Inconsistent purchase dates")
        shared_change += Fraction(new.net) - old.repriced[2]
        different += (old.exit_day, old.exit_reason) != (new.exit_day, new.exit_reason)
        if old.quantity != new.quantity:
            resized += 1
            net = _resize(old, new.quantity, doubled.books[name].terms)
            size += net - old.repriced[2]
    addition = sum((Fraction(actual[k].net) for k in added), Fraction())
    removal = -sum((original[k].repriced[2] for k in omitted), Fraction())
    _require(shared_change + addition + removal == end - fixed, "Unreconciled shortlist purchase changes")
    return {
        "normal": base, "doubled": stress, "normal_change": _amount(start), "fee_effect": _amount(fee),
        "slippage_effect": _amount(slip), "fixed_change": _amount(fixed),
        "decision_effect": _amount(end - fixed), "doubled_change": _amount(end),
        "shared": {"purchases": len(shared), "change": _amount(shared_change),
                   "size_effect": _amount(size), "exit_effect": _amount(shared_change - size)},
        "added": {"purchases": len(added), "change": _amount(addition)},
        "omitted": {"purchases": len(omitted), "change": _amount(removal)},
        "resized": resized, "different_exit": different, "excess_charges": excess,
    }


def _compare(accounts):
    comparisons, effects = {}, {}
    for before, after in _PAIRS:
        label = f"{after}_vs_{before}"
        a, b = accounts[before], accounts[after]
        changes = {k: _amount(Fraction(b[k]) - Fraction(a[k])) for k in _CHANGES}
        changes.update({k: _amount(Fraction(b[k]["change"]) - Fraction(a[k]["change"])) for k in _GROUPS})
        comparisons[label] = changes
        effects[label] = {k: _amount(Fraction(b["shared"][k]) - Fraction(a["shared"][k]))
                          for k in ("size_effect", "exit_effect")}
    return comparisons, effects


def _extensions(pair, common):
    """Reconcile each separate two-list endpoint without changing the six-account figures."""
    result = {}
    for before, after in _PAIRS:
        label = f"{after}_vs_{before}"
        left, right = pair.marks.common[before, after]
        value = Fraction(right.equity) - Fraction(left.equity)
        baseline = common["comparisons"][label][pair.settings["costs"] + "_change"]
        extra = left.sessions - common["sessions"]
        _require(extra >= 0 and (extra or value == Fraction(baseline)), "Unmatched shortlist close")
        result[label] = {"date": left.day, "extra_sessions": extra, "equity_change": _amount(value),
                         "later_change": _amount(value - Fraction(baseline))}
    return result


class _Group:
    def __init__(self, normal, doubled):
        self.pairs = normal, doubled
        self.sessions = 0
        self.latest = None
        self.settings = {k: v for k, v in normal.settings.items() if k != "costs"}
        self._check()

    def _check(self):
        normal, doubled = self.pairs
        _require(all(pair.settings == dict(self.settings, costs=cost) and pair.marks is not None
                     for pair, cost in zip(self.pairs, _COSTS, strict=True))
                 and all(getattr(normal, k) == getattr(doubled, k)
                         for k in ("indexes", "first", "end", "length", "due", "last_signal")),
                 "Mismatched shortlist schedules")
        base = normal.books["original"]
        _require(base.terms.multiple == 1 and all(
            book.initial == base.initial and book.terms == replace(base.terms, multiple=multiple)
            and book.slot_repricing
            for multiple, pair in enumerate(self.pairs, 1) for book in (pair.books[k] for k in LISTS)
        ), "Mismatched shortlist costs or capital")

    def observe(self, index, day):
        normal, doubled = self.pairs
        if normal.first <= index <= normal.end:
            _require(index == normal.first + self.sessions and all(
                p.through == p.marks.through == day and p.marks.sessions == self.sessions + 1
                for p in self.pairs), "Expected consecutive matched shortlist observations")
            self.sessions += 1
            if normal.marks.latest is not None and doubled.marks.latest is not None:
                # The snapshots only refer to held positions and immutable sale-prefix lengths.
                self.latest = normal.marks.latest, doubled.marks.latest

    def report(self):
        self._check()
        normal, doubled = self.pairs
        _require(all(p.marks.sessions == self.sessions for p in self.pairs), "Missing matched observation")
        due = str(normal.due) if normal.due is not None else None
        result = dict(self.settings, due=due, common=None, extensions=None)
        if self.latest is None:
            return result
        close = self.latest[0]["original"]
        settled = close.day == due and all(
            book.last == normal.due and not book.lots and not book.halt
            for pair in self.pairs for book in (pair.books[k] for k in LISTS))
        accounts = {k: _account(normal, doubled, k, self.latest) for k in LISTS}
        comparisons, effects = _compare(accounts)
        common = {"date": close.day, "sessions": close.sessions, "excluded_sessions": self.sessions - close.sessions,
                  "settled": settled, "accounts": accounts, "comparisons": comparisons, "shared_effects": effects}
        result["common"] = common
        result["extensions"] = {p.settings["costs"]: _extensions(p, common) for p in self.pairs}
        return result


class CostHistory:
    """Track the last joint valuation separately for each cohort, horizon and policy."""

    def __init__(self, pairs):
        groups = {}
        for pair in pairs:
            key = tuple(pair.settings[k] for k in ("cohort", "horizon", "allocation", "stop", "review"))
            group = groups.setdefault(key, {})
            cost = pair.settings["costs"]
            _require(cost in _COSTS and cost not in group, "Unexpected or repeated shortlist cost setting")
            group[cost] = pair
        _require(groups and all(len(g) == 2 for g in groups.values()), "Missing shortlist cost setting")
        self.groups = [_Group(**groups[k]) for k in sorted(groups)]

    def observe(self, index, day):
        for group in self.groups:
            group.observe(index, day)

    @_cash_arithmetic()
    def report(self):
        settings = [g.report() for g in self.groups]
        return {"policy": _POLICY, "digest": _digest([_POLICY, settings]), "settings": settings,
                "training_allowed": False}
