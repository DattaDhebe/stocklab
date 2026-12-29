"""Compare swing accounts on common signal dates and on all fully released dates."""

from copy import deepcopy

from .economics import _cash_arithmetic
from .evidence import _require
from .sale_labels import _plain

_METHODS = ("original", "confirmed")
_SETTINGS = ("costs", "allocation", "stop", "review")


def _prefix(book):
    """Match the rolling ledger and exact reserves and marks that events may round."""
    # An optional order review describes an existing plan without changing it.
    holdings = tuple(
        (lot.signal, lot.entered, lot.row["rank"], lot.row["levels"],
         {k: v for k, v in lot.plan.items() if k != "order_review"},
         lot.position.cost, lot.position.value, lot.position.distributions)
        for lot in book.lots
    )
    return (book._digest.digest(), book.cash, book.equity, book.peak, book.drawdown, book.worst_date,
            book.suspended, book.exposure, book.turnover, book.days, book.last, book.halt, book.reasons,
            book.considered, book.reserved, book.unfilled, len(book.sales), holdings)


def _account(book, state):
    result = {k: state[k] for k in ("complete", "last_valued", "considered", "reserved", "unfilled",
                                   "open_positions", "pending_orders", "unresolved", "return_pct",
                                   "max_drawdown_pct", "excess_vs_benchmark_pp", "ledger_id")}
    result.update({k: state["sales"][k] for k in ("completed", "wins", "net_win_rate_pct")})
    with _cash_arithmetic():
        return dict(result, halt=deepcopy(state["halt"]),
                    net=_plain(book.cash - book.initial) if state["complete"] else None)


def _change(control, full, name, baseline):
    before, after = control.books[name], full.books[name]
    common = _account(before, baseline[name])
    extended = _account(after, after.report(full.due, baseline["benchmark_return_pct"]))
    complete = common["complete"] and extended["complete"]
    result = {"common": common, "extended": extended, "complete": complete, "extra_offers": None,
              "extra_reserved": None, "extra_sales": None, "net_change": None, "max_drawdown_change_pp": None}
    if not complete:
        return result, set()

    # The last common signal may sell well into the new dates. Optional
    # fixed-fill repricing on a full account is separate from its own sales.
    cutoff = control.settings["last_signal"]
    original = [{k: v for k, v in sale.items() if k != "repriced"}
                for sale in after.sales if sale["signal_date"] <= cutoff]
    _require(original == before.sales, "Common swing sales changed in the extension")
    added = {(s["signal_date"], s["ticker"], s["issuer"]) for s in after.sales if s["signal_date"] > cutoff}
    offers = after.considered - before.considered
    reserved = after.reserved - before.reserved
    _require(len(after.sales) == len(before.sales) + len(added)
             and offers >= reserved >= len(added), "Unreconciled extra swing offers or sales")
    with _cash_arithmetic():
        result.update(extra_offers=offers, extra_reserved=reserved, extra_sales=len(added),
                      net_change=_plain(after.cash - before.cash),
                      max_drawdown_change_pp=float(100 * (after.drawdown - before.drawdown)))
    return result, added


def _scenario(control, full, matched):
    baseline = control.report()
    result = {key: full.settings[key] for key in _SETTINGS}
    added = []
    for name in _METHODS:
        result[name], keys = _change(control, full, name, baseline)
        added.append(keys)
    complete = all(result[name]["complete"] for name in _METHODS)
    return dict(result, matched_closes=matched, complete=complete,
                benchmark_return_pct=baseline["benchmark_return_pct"],
                distinct_extra_sales=len(added[0] | added[1]) if complete else None,
                shared_extra_sales=len(added[0] & added[1]) if complete else None)


class WindowExtension:
    """Audit two independently replayed books without changing either account."""

    def __init__(self, full, controls, common_dates):
        self.full = tuple(full)
        self.controls = tuple(controls)
        self.common = tuple(common_dates)
        self.dates = tuple(sorted(full[0].indexes)) if full else ()
        _require(self.dates[:len(self.common)] == self.common, "Expected a common swing schedule prefix")
        compare = 0 < len(self.common) < len(self.dates)
        _require(len(controls) == (len(full) if compare else 0), "Missing or unexpected swing controls")
        self.through = None
        self.matched = [0] * len(controls)
        if not full:
            return
        first = full[0]
        self.next_index = first.first
        seen = set()
        for i, pair in enumerate(full):
            key = tuple(pair.settings[k] for k in _SETTINGS)
            _require(key not in seen and pair.settings["horizon"] == "swing" and pair.length == 15
                     and pair.indexes == first.indexes and pair.first == self.dates[0]
                     and pair.end == first.end and pair.due == first.due and pair.due is not None,
                     "Expected distinct scenarios on the same swing calendar")
            seen.add(key)
            if not compare:
                continue
            control = controls[i]
            _require(control.indexes == frozenset(self.common) and control.first == pair.first
                     and control.end == pair.end and control.due == pair.due and control.length == pair.length
                     and control.benchmark == pair.benchmark and control.last_signal < pair.last_signal
                     and all(control.settings[k] == pair.settings[k] for k in (*_SETTINGS, "first_signal", "horizon")),
                     "Mismatched swing control schedule or settings")
            for name in _METHODS:
                a, b = control.books[name], pair.books[name]
                _require(a is not b and a.initial == b.initial and a.terms == b.terms and a.notices == b.notices,
                         "Expected independent swing accounts with matching inputs")

    def observe(self, i):
        """Check each paired close, including nonsignal days before the last common signal."""
        if not self.full or i < self.full[0].first or i > self.full[0].end:
            return
        day = self.full[0].through
        _require(i == self.next_index and day is not None and (self.through is None or self.through < day)
                 and all(pair.through == day for pair in self.full), "Missing swing extension close")
        self.through = day
        self.next_index += 1
        for n, control in enumerate(self.controls):
            full = self.full[n]
            _require(control.through == day and control.index_gap == full.index_gap
                     and control.index_open == full.index_open and control.index_close == full.index_close,
                     "Changed swing benchmark or closing date")
            if i <= self.common[-1]:
                _require(all(_prefix(control.books[k]) == _prefix(full.books[k]) for k in _METHODS),
                         "Swing ledger or economic state differs on the common prefix")
                if all(control.books[k].last == day and not control.books[k].halt for k in _METHODS):
                    self.matched[n] += 1

    def report(self):
        _require(all(pair.through == self.through for pair in (*self.full, *self.controls)),
                 "Missing final swing extension observation")
        first = self.full[0] if self.full else None
        if first is None:
            status = "no_swing_windows"
        elif not self.common:
            status = "no_common_dates"
        else:
            status = "compared" if self.controls else "no_extension"
        common = self.controls[0] if self.controls else first if self.common else None
        return {
            "status": status, "common_dates": len(self.common), "swing_dates": len(self.dates),
            "extra_dates": len(self.dates) - len(self.common),
            "first_signal": first.settings["first_signal"] if first else None,
            "last_common_signal": common.settings["last_signal"] if common else None,
            "last_swing_signal": first.settings["last_signal"] if first else None,
            "through": str(first.due) if first else None,
            "observed_through": str(self.through) if self.through else None,
            "scenarios": [_scenario(control, self.full[i], self.matched[i])
                          for i, control in enumerate(self.controls)],
            "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        }
