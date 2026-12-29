"""Compare historical exit rules on identical frozen offers and independent balances."""

from collections import Counter, defaultdict, deque
from fractions import Fraction

from .cash_reservations import _LENGTH, _LOOKBACK, _decision, _Path
from .economics import _decimal, _mature_sessions
from .evidence import _require
from .hold_review import _MODELS, _RULES, observe
from .horizon_account_metrics import _value
from .horizon_funding import _check_signals, _notices
from .qualification_accounts import _mark
from .validation import _digest


def _review(book, rule, fit, day, stats, rolling=None):
    if book.halt:
        return
    for lot in book.lots:
        p = lot.position
        if not lot.entered or p._index != 5:
            continue
        stats["open_at_fifth"] += 1
        x = observe(p)
        if x is None or book._flag(lot.row, day):
            stats["ineligible"] += 1
            continue
        frozen = fit.snapshots.get(lot.signal.year)
        _require(frozen is not None, "Missing original signal-year fit")
        if rule in ("rolling", "reviewed"):
            frozen = rolling[lot.signal]
            forecast = frozen.predict(x) if rule == "rolling" or frozen.approved else None
        else:
            forecast = frozen.predict(rule, x) if rule in _MODELS else None
        request = (rule == "all" or rule == "weak" and x[0] < 0 or forecast is not None and forecast < 0)
        if request:
            p.request_review()
        stats["reviews"] += 1
        stats["requests"] += request
        stats["unsupported"] += rule in (*_MODELS, "rolling", "reviewed") and forecast is None
        yield {"signal_date": str(lot.signal), "review_date": str(day), "ticker": lot.row["ticker"],
               "earliest_open": str(p._period[5]), "requested": request, "fit_id": frozen.support["fit_id"],
               "rule": rule, "prediction_bps": float(forecast) if forecast is not None else None,
               "stop_distance_pct": float(x[5]), "below_entry": x[0] < 0}


def _shared(snapshot, books, initial):
    if snapshot is None:
        return None
    day, marks = snapshot
    rows = {}
    for name, book in books.items():
        n, holdings, equity, loss = marks[name]
        sales = book.sales[:n]
        realized = sum(Fraction(r["net_pnl"]) for r in sales)
        marked = sum(holdings.values())
        _require(realized + marked == equity - Fraction(initial), "Unreconciled common valuation")
        rows[name] = {"equity": _value(equity), "realized": _value(realized), "held": _value(marked),
                      "open_positions": len(holdings), "completed": n, "max_drawdown_pct": _value(loss * 100),
                      "wins": sum(s["net_pnl"] > 0 for s in sales), "rises": sum(s["sale_rise"] for s in sales)}
    return {"through": str(day), "accounts": rows}


def _case(path, key, case, baseline, common, stats):
    books = path.cases[key]
    original = case["accounts"]["original"]
    if baseline is not None:
        _require(all(original[k] == baseline[k] for k in
                     ("ledger_id", "reserved", "return_pct", "max_drawdown_pct", "sales", "halt", "complete")),
                 "Changed original holding account")
    fields = ("complete", "halt", "last_valued", "considered", "reserved", "unfilled", "open_positions",
              "pending_orders", "unresolved", "ending_cash", "return_pct", "max_drawdown_pct",
              "excess_vs_benchmark_pp", "mean_exposure_pct", "turnover_pct", "sales", "session_sharpe", "ledger_id")
    rows = {}
    for name, account in case["accounts"].items():
        book = books[name]
        row = rows[name] = {k: account[k] for k in fields}
        row.update({k: stats[book][k] for k in
                    ("open_at_fifth", "ineligible", "reviews", "requests", "unsupported", "blocked_openings")})
        row["review_sales"] = sum(s["reason"] == "review_exit" for s in book.sales)
        row["edge_vs_original_pp"] = (account["return_pct"] - original["return_pct"]
                                      if account["complete"] and original["complete"] else None)
        _require(row["review_sales"] <= row["requests"] <= row["reviews"]
                 and row["reviews"] + row["ineligible"] == row["open_at_fifth"], "Invalid review counts")
    return {"benchmark_return_pct": case["benchmark_return_pct"], "common": _shared(common, books, path.initial),
            "accounts": rows}


def _step(path, i, view, period, decision, cache, boundary, stats):
    pending = {lot.position: (b, len(lot.position._lot.review_blocks))
               for books in path.cases.values() for b in books.values() if not b.halt
               for lot in b.lots if lot.position._lot.review_day is not None}
    path.step(i, view, period, decision, cache, boundary)
    for p, (book, previous) in pending.items():
        stats[book]["blocked_openings"] += len(p._lot.review_blocks) - previous


def compare(study, schedule, control, funding):
    days, terms, market = study.days, study.terms, study.market
    source = funding.notices if funding else None
    notice_rows, active = _notices(market, source)
    _require(control["notice_id"] == _digest(notice_rows), "Changed holding notices")
    notices = active[control["notice_mode"]]
    initial = _decimal(study.capital)
    _require(float(initial) == control["initial_capital"], "Changed holding capital")
    indexes = frozenset(schedule)
    later = frozenset(i for i in indexes if days[i] >= study.split)
    start = min(indexes, default=len(days))
    end = max(indexes, default=len(days)) + _LOOKBACK
    due = days[end] if end < len(days) else None
    boundary = min(later, default=None)
    paths = {(name, h): _Path(min(group, default=None), due if group else None, group, (), initial,
                              terms, notices, study.limit, policies=_RULES)
             for name, group in (("continuous", indexes), ("restart", later)) for h in _LENGTH}
    stats, snapshots, receipts, details = defaultdict(Counter), {}, [], deque(maxlen=study.limit)
    quality = dict.fromkeys(_LENGTH, (None, None))
    extra = None
    if study.windows is not None:
        from .window_accounts import WindowAccounts
        extra = WindowAccounts(study.windows, schedule, initial, notices)
    for i in range(start, min(end + 1, len(days), len(_mature_sessions(market)))):
        view = market.at(i).market(market.min_turnover, selector=market.selector)
        day = days[i]
        _require(view.as_of == day, "Changed holding calendar")
        period = {h: days[i + 1:i + n + 1] for h, n in _LENGTH.items()}
        cache = {}
        original_reviews = {}
        if i in indexes:
            state, picks, detail = _decision(i, start, days, schedule[i], quality)
            for h in _LENGTH:
                if picks.get(h):
                    _check_signals(view, [picks[h].row])
        for (window, h), path in paths.items():
            if path.first is None or i < path.first:
                continue
            decision = None
            if i in indexes:
                offer = picks.get(h)
                decision = state, dict.fromkeys(_RULES, offer), dict(detail, qualifiers=int(offer is not None))
            _step(path, i, view, period, decision, cache, boundary, stats)
            for key, books in path.cases.items():
                group, cost = key
                for rule, book in books.items():
                    for row in _review(book, rule, study.fits[h][cost], day, stats[book]):
                        row.update(window=window, horizon=h, costs=cost, stop_mode=group)
                        details.append(row)
                        receipts.append(_digest(row))
                        if extra is not None:
                            original_reviews.setdefault(book, []).append(row)
                if all(book.last == day for book in books.values()):
                    snapshots[window, h, key] = (day, {k: _mark(b) for k, b in books.items()})
        if extra is not None:
            extra.step(i, view, period, cache, boundary, paths, original_reviews)
    if extra is not None:
        study.windows.funded = extra.report()
    funded, count = {}, 0
    for (window, h), path in paths.items():
        table = funded.setdefault(window, {})[h] = {}
        report = path.report(days, baseline="original")
        reference = control["windows"][window]
        for key in path.cases:
            group, cost = key
            baseline = reference[group][cost]["accounts"][h]
            table.setdefault(group, {})[cost] = _case(path, key, report[group][cost], baseline,
                                                       snapshots.get((window, h, key)), stats)
            count += 1
    if source:
        _require(_notices(market, source) == (notice_rows, active), "Changed holding notices")
    for model in terms.values():
        model.check(market, None, study.capital)
    return funded, count, _digest(receipts), list(details)
