"""Historical sensitivity to intraday stop fills in independently funded accounts."""

from fractions import Fraction

from .arithmetic import research_arithmetic
from .economics import _cash_arithmetic, _sensitivity_bill
from .evidence import _require
from .horizon_account_metrics import _Cash, _read
from .horizon_sale import _money
from .sale_labels import _plain
from .validation import _digest

_METHODS = ("original", "confirmed")
_SETTINGS = ("cohort", "horizon", "costs", "allocation", "stop", "review", "first_signal",
             "last_signal", "planned_dates")
_FIELDS = ("complete", "last_valued", "considered", "reserved", "unfilled", "unresolved",
           "open_positions", "pending_orders", "return_pct", "max_drawdown_pct", "excess_vs_benchmark_pp",
           "ledger_id")
_SALES = ("completed", "wins", "net_win_rate_pct", "wilson_95_pct")


def _check_pair(base, stress, case):
    _require(base.settings == {k: case.get(k) for k in _SETTINGS} and base.settings["stop"] == "standard"
             and stress.settings == dict(base.settings, stop="intraday")
             and set(stress.books) == set(_METHODS) and set(_METHODS) <= base.books.keys()
             and all(isinstance(case.get(k), dict) for k in _METHODS)
             and all(getattr(base, key) == getattr(stress, key) for key in (
                 "first", "indexes", "end", "length", "last_signal", "through", "due",
                 "benchmark", "index_gap", "index_open", "index_close")),
             "Mismatched stop-fill settings, dates or index history")
    control = base.books["original"]
    books = [pair.books[k] for pair in (base, stress) for k in _METHODS]
    _require(len({id(book) for book in books}) == 4 and len({id(book.sales) for book in books}) == 4
             and len({id(book.stop_fills) for book in books}) == 4, "Use independent stop-fill accounts")
    for pair in (base, stress):
        for key in _METHODS:
            book = pair.books[key]
            _require(book.intraday_stop is (pair is stress) and book.adverse is False
                     and book.selection == "original" and book.confirmation == ("score" if key == "confirmed" else None)
                     and book.omission is None and not book._lot_filter and not book._stress_hurdle
                     and book.allocation == case["allocation"] and book.notices == control.notices
                     and book.initial == control.initial and book.terms == control.terms,
                     "Mismatched stop-fill account, policy or costs")


def _amount(value):
    with _cash_arithmetic():
        result = _money(value)
        _require(Fraction(result) == value, "Loss of precision in stop-fill cash totals")
        return _plain(result)


def _fill(book, sale, quote):
    """Reconstruct the billed sale value, including same-session charge adjustments."""
    _require(isinstance(quote, tuple) and len(quote) == 4
             and all(type(n) is Fraction and n > 0 for n in quote[1:]), "Invalid stop quote")
    kind, stop, opening, low = quote
    _require(low <= min(stop, opening)
             and kind == ("intraday" if opening > stop else "gap" if opening < stop else "at_open"),
             "Inconsistent stop classification")
    terms, row = book.terms, sale.row
    raw = low if book.intraday_stop and kind == "intraday" else min(opening, stop)
    price = raw * (1 - Fraction(terms.slip))
    _require(row["exit"] == float(price), "Stop execution differs from policy")
    gross = _money(price * row["exit_quantity"] * Fraction(terms.scale))
    if row["day"] == row["entry_day"] and terms.charges:
        # No intervening income or unit adjustment on the entry day.
        buy = _money(Fraction(gross) - sale.net - sale.charges)
        bill = terms.charges.sale_after_buy(buy, gross, terms.multiple)
        _require(Fraction(_sensitivity_bill(terms, "buy", buy).total) + Fraction(bill.total) == sale.charges,
                 "Inconsistent same-session stop charges")
    else:
        bill = _sensitivity_bill(terms, "sell", gross)
    return _Cash(Fraction(gross) - Fraction(bill.total), Fraction(bill.total))


def _summary(book, state, sales, due):
    fills = book.stop_fills
    _require(isinstance(fills, dict)
             and fills.keys() == {k for k, s in sales.items() if s.row["reason"] == "stop"},
             "Missing or unexpected stop execution")
    counts = {"gap": 0, "at_open": 0, "intraday": 0}
    billed = {k: _fill(book, sales[k], quote) for k, quote in fills.items()}
    zero = 0
    for kind, stop, _, low in fills.values():
        counts[kind] += 1
        zero += kind == "intraday" and stop == low
    reason = None
    if not state["complete"]:
        reason = state["halt"]["reason"] if state["halt"] else ("outside_calendar" if due is None else "pending")
    return {
        **{k: state[k] for k in _FIELDS},
        **{k: state["sales"][k] for k in _SALES},
        "halt_reason": reason, "stop_counts": counts, "affected": counts["intraday"] - zero,
        "zero_spread": zero, "net": _amount(Fraction(book.cash) - Fraction(book.initial)) if state["complete"] else None,
    }, billed


def _cash(sale):
    return _Cash(sale.net, sale.charges) if sale else _Cash()


def _bridge(before, after, left, right, old_bills, new_bills):
    direct = set()
    resized = zero = 0
    shared = left.keys() & right.keys()
    changes = {k: _cash(right.get(k)) - _cash(left.get(k)) for k in left.keys() | right.keys()}
    for key in shared:
        a, b = left[key].row, right[key].row
        _require(all(a[k] == b[k] for k in ("entry", "entry_day", "rank")), "Changed matched purchase")
        if a["quantity"] != b["quantity"] or a["exit_quantity"] != b["exit_quantity"]:
            resized += 1
            continue
        fill = before.stop_fills.get(key)
        _require(a["day"] == b["day"] and a["reason"] == b["reason"] and fill == after.stop_fills.get(key),
                 "Changed matched exit or stop quote")
        change = changes[key]
        if fill and fill[0] == "intraday":
            _require(change == new_bills[key] - old_bills[key], "Inconsistent stop proceeds or charges")
            direct.add(key)
            zero += fill[1] == fill[3]
        else:
            _require(change == _Cash() and a["exit"] == b["exit"], "Unexpected change in unaffected sale")

    def totals(keys):
        net = sum((changes[k].net for k in keys), Fraction())
        fees = sum((changes[k].charges for k in keys), Fraction())
        return {"count": len(keys), "net_change": _amount(net), "charges_change": _amount(fees),
                "gross_change": _amount(net + fees)}

    total = totals(changes)
    _require(Fraction(total["net_change"]) == Fraction(after.cash) - Fraction(before.cash),
             "Stop-fill sales do not reconcile to cash")
    return {"direct": totals(direct), "other_shared": totals(shared - direct),
            "removed": totals(left.keys() - right.keys()), "added": totals(right.keys() - left.keys()),
            "downstream": totals(changes.keys() - direct), "total": total, "resized": resized,
            "affected": len(direct) - zero, "zero_spread": zero, "reconciled": True}


def _method(before, after, standard, intraday, due):
    venues, issuers = set(), {}

    def indexed(book):
        return {(str(day), ticker, issuer): sale
                for (day, ticker, issuer), sale in _read(book.sales, venues, issuers).items()}

    left, right = indexed(before), indexed(after)
    first, old_bills = _summary(before, standard, left, due)
    second, new_bills = _summary(after, intraday, right, due)
    complete = first["complete"] and second["complete"]
    result = {"complete": complete, "standard": first, "intraday": second,
              "bridge": None, "net_change": None, "return_change_pp": None, "max_drawdown_change_pp": None}
    if complete:
        _require(first["considered"] == second["considered"], "Different stop-fill offer counts")
        bridge = _bridge(before, after, left, right, old_bills, new_bills)
        net = bridge["total"]["net_change"]
        result.update(bridge=bridge, net_change=net, return_change_pp=float(100 * Fraction(net) / Fraction(before.initial)),
                      max_drawdown_change_pp=float(100 * (after.drawdown - before.drawdown)))
    return result


def _binding(case, review):
    # Display limits and optional comparisons do not change the two underlying ledgers.
    metadata = {k: case[k] for k in (*_SETTINGS, "due", "benchmark_return_pct", "complete", "cash_return_pct")}
    states = [{k: case[name][k] for k in (*_FIELDS, "halt", "ending_cash", "sales")} for name in _METHODS]
    return _digest(["stop-fill-v1", metadata, states, {k: v for k, v in review.items() if k != "digest"}])


@research_arithmetic()
def stop_fill_review(base, stress, scenario):
    """Compare two funded histories, suppressing each interrupted method's changes."""
    _check_pair(base, stress, scenario)
    companion = stress.report()
    benchmark = scenario["benchmark_return_pct"]
    _require(companion["benchmark_return_pct"] == benchmark and companion["due"] == scenario["due"]
             and scenario["complete"] is all(scenario[k]["complete"] for k in _METHODS),
             "Mismatched stop-fill benchmark or completion")
    review = {"standard_stop": "standard", "stress_stop": "intraday", "benchmark_return_pct": benchmark,
              "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False}
    for key in _METHODS:
        book = base.books[key]
        state = book.report(base.due, benchmark)
        _require(state.items() <= scenario[key].items(), "Changed standard account")
        review[key] = _method(book, stress.books[key], state, companion[key], base.due)
    review["complete"] = all(review[k]["complete"] for k in _METHODS)
    review["digest"] = _binding(scenario, review)
    return review


def checked_stop_fill_review(scenario):
    """Check that a stored review still belongs to the displayed standard accounts."""
    try:
        review = scenario["stop_fill_review"]
        _require(scenario["stop"] == review["standard_stop"] == "standard" and review["stress_stop"] == "intraday"
                 and scenario["benchmark_return_pct"] == review["benchmark_return_pct"]
                 and all(review[k] is False for k in ("verified_accuracy", "automatic_promotion", "trading_authority"))
                 and review["digest"] == _binding(scenario, review), "Invalid stop-fill review digest or policy")
        for key in _METHODS:
            method = review[key]
            _require(all(method["standard"][k] == scenario[key][k] for k in _FIELDS)
                     and method["complete"] is (method["standard"]["complete"] and method["intraday"]["complete"]),
                     "Changed stop-fill account or completion")
        _require(review["complete"] is all(review[k]["complete"] for k in _METHODS)
                 and scenario["complete"] is all(scenario[k]["complete"] for k in _METHODS),
                 "Inconsistent stop-fill completion")
        return review
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Missing or malformed stop-fill review") from exc
