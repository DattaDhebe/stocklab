"""Value competing positional orders on a common clock without forcing exits."""

from fractions import Fraction

from .arithmetic import research_arithmetic
from .cash_reservations import _Path
from .economics import _decimal, _mature_sessions
from .evidence import _require
from .horizon_account_metrics import _value
from .horizon_funding import _check_signals, _notices
from .qualification_history import _HORIZON, _RULES
from .validation import _digest


def _mark(book):
    held = {(str(lot.signal), lot.row["ticker"], lot.row["issuer"]):
            Fraction(lot.position.value) - Fraction(lot.position.cost) for lot in book.lots if lot.entered}
    return len(book.sales), held, Fraction(book.equity), book.drawdown


def _snapshot(path, day, rules):
    if any(books[k].last != day for books in path.cases.values() for k in rules):
        return None
    return str(day), {case: {k: _mark(books[k]) for k in rules} for case, books in path.cases.items()}


def _difference(before, after):
    shared = before.keys() & after.keys()
    same = sum(after[k] - before[k] for k in shared)
    added = sum(after[k] for k in after.keys() - shared)
    removed = sum(before[k] for k in before.keys() - shared)
    return {"common": len(shared), "added": len(after) - len(shared), "removed": len(before) - len(shared),
            "common_net": _value(same), "changed_net": _value(added - removed), "total": _value(same + added - removed)}


def _common(path, snapshot):
    if snapshot is None:
        return None
    through, cases = snapshot
    result = {"through": through, "costs": {}, "adverse_costs": {}}
    for case, accounts in cases.items():
        grouped = result[case[0]][case[1]] = {}
        effects = {}
        for name, (completed, held, equity, loss) in accounts.items():
            sales = path.cases[case][name].sales[:completed]
            sold = {(s["signal_date"], s["ticker"], s["issuer"]): Fraction(s["net_pnl"]) for s in sales}
            realized, marked = sum(sold.values()), sum(held.values())
            _require(len(sold) == completed and not sold.keys() & held.keys()
                     and realized + marked == equity - Fraction(path.initial), "Invalid common account mark")
            effects[name] = sold | held
            grouped[name] = {"equity": _value(equity), "completed": completed, "open_positions": len(held),
                             "wins": sum(v > 0 for v in sold.values()), "rises": sum(s["sale_rise"] for s in sales),
                             "realized": _value(realized), "held": _value(marked), "max_drawdown_pct": _value(100 * loss)}
        for name, positions in effects.items():
            grouped[name]["vs_largest"] = _difference(effects["largest"], positions)
        grouped["history"]["vs_relative"] = _difference(effects["relative"], effects["history"])
    return result


@research_arithmetic()
def accounts(study, market, terms, capital, funding):
    days = study.days
    source = funding.notices if funding else None
    mode = funding.review if source else "none"
    notice_rows, active = _notices(market, source)
    schedule = study.schedule
    indexes = frozenset(schedule)
    later = frozenset(i for i in indexes if days[i] >= study.split)
    end = max(indexes, default=len(days)) + _HORIZON
    due = days[end] if end < len(days) else None
    paths = {tag: _Path(min(group, default=None), due if group else None, group, (), _decimal(capital),
                        terms, active[mode], study.limit, policies=_RULES)
             for tag, group in (("continuous", indexes), ("restart", later))}
    boundary = min(later, default=None)
    common = {tag: {} for tag in paths}
    interrupted = set()
    groups = {"all": _RULES, "without_fresh": tuple(k for k in _RULES if k != "fresh")}
    for i in range(min(indexes, default=len(days)), min(end + 1, len(_mature_sessions(market)), len(days))):
        view = market.at(i).market(market.min_turnover, selector=market.selector)
        _require(view.as_of == days[i], "Changed positional calendar")
        decision = schedule.get(i)
        if decision:
            for choice in decision[1].values():
                if choice is not None:
                    _check_signals(view, [choice.row])
        period = {"positional": days[i + 1:i + 1 + _HORIZON]}
        cache = {}
        for tag, path in paths.items():
            if path.first is None or i < path.first:
                continue
            if decision and decision[0] != "comparison":
                interrupted.add(tag)
            path.step(i, view, period, decision, cache, boundary)
            if tag not in interrupted:
                for name, rules in groups.items():
                    snapshot = _snapshot(path, view.as_of, rules)
                    if snapshot:
                        common[tag][name] = snapshot

    if source:
        _require(_notices(market, source) == (notice_rows, active), "Changed qualification notices")
    for model in terms.values():
        model.check(market, None, capital)
    result = {}
    for tag, path in paths.items():
        if tag in interrupted:
            path.due = None
        output = result[tag] = path.report(days)
        output["common"] = {k: _common(path, common[tag].get(k)) for k in groups}
    return result, {"notice_mode": mode, "notice_count": len(notice_rows), "notice_id": _digest(notice_rows)}
