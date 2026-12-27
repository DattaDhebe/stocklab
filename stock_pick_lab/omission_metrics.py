"""Reconcile omission replays against one settled control without pooling sales."""

import re
from collections import Counter
from datetime import date
from decimal import Decimal
from fractions import Fraction
from math import isfinite

from .economics import _cash_arithmetic
from .evidence import _day, _label, _require
from .horizon_account_metrics import _book_sales
from .sale_labels import _plain

_COUNTS = ("removed", "additional", "lost", "resized", "unchanged", "control_completed",
           "control_wins", "completed", "wins", "losses", "breakeven", "sale_rises")
_AMOUNTS = ("control_net", "removed_net", "subtraction_net", "replay_net", "other_net_change",
            "net_change", "additional_net", "lost_net", "resized_net_change")


def quarter(day: date) -> str:
    """Calendar quarter of the original signal, regardless of entry or exit date."""
    _require(type(day) is date, "Expected a signal date")
    return f"{day.year:04d}-Q{1 + (day.month - 1) // 3}"


def _group(kind, key):
    _require(kind in ("issuer", "quarter") and type(key) is str, "Choose one issuer or quarter")
    if kind == "issuer":
        _label(key)
    else:
        _require(re.fullmatch(r"[0-9]{4}-Q[1-4]", key) and key[:4] != "0000", "Use YYYY-Q1 through YYYY-Q4")


def _closed(book):
    _require(book.halt is None and not book.lots and type(book.last) is date and isinstance(book.trail, dict),
             "Compare only settled accounts with complete offer histories")
    _require(all(type(n) is int and n >= 0 for n in (book.days, book.considered, book.reserved, book.unfilled))
             and all(type(n) is int and n > 0 for n in book.reasons.values()), "Invalid account counts")
    _require(all(type(x) is Decimal and x.is_finite() and x > 0
                 for x in (book.cash, book.initial, book.equity, book.peak))
             and book.cash == book.equity and book.peak >= max(book.initial, book.equity)
             and type(book.drawdown) is Fraction and 1 - Fraction(book.cash) / Fraction(book.peak) <= book.drawdown < 1,
             "Invalid settled balances or drawdown")
    sales = _book_sales(book)
    ranks, reasons = set(), Counter()
    unfilled = 0
    for key, (status, reason, rank) in book.trail.items():
        _require(type(key) is tuple and len(key) == 3 and all(type(k) is str and k for k in key)
                 and _day(key[0]) <= book.last and type(rank) is int and 1 <= rank <= 3
                 and (key[0], rank) not in ranks and status in ("completed", "skipped", "unfilled")
                 and type(reason) is str and reason, "Invalid or duplicate settled offer")
        ranks.add((key[0], rank))
        if status != "completed":
            reasons[reason] += 1
            unfilled += status == "unfilled"
    _require(book.considered == len(book.trail) and book.reserved == len(sales) + unfilled
             and book.unfilled == unfilled and reasons == book.reasons
             and len(book.price_returns) == len(sales), "Account activity does not reconcile")
    moves = dict(zip(sales, book.price_returns, strict=True))
    for key, row in sales.items():
        move = moves[key]
        _require(_day(row["day"]) <= book.last and type(move) is Decimal and move.is_finite()
                 and move >= -1 and (move > 0) == row["sale_rise"], "Invalid sale date or price return")
    _require(Fraction(book.cash) - Fraction(book.initial)
             == sum(Fraction(row["net_pnl"]) for row in sales.values()), "Sales do not reconcile with cash")
    return sales, moves


def _matches(control, trial, kind, omitted):
    _require(control.trail.keys() == trial.trail.keys(), "Omission changed the original offer set")
    prior_vetoes = {"issuer_notice", control.selection + "_rejection"}
    if control.confirmation:
        prior_vetoes.add("confirmation_veto" if control.confirmation == "score" else control.confirmation + "_veto")
    excluded = set()
    for key, (_, reason, rank) in control.trail.items():
        status, outcome, new_rank = trial.trail[key]
        _require(new_rank == rank and not reason.startswith("omitted_"), "Changed control history or rank")
        if reason in prior_vetoes or outcome in prior_vetoes:
            _require(control.trail[key] == trial.trail[key], "Omission changed an earlier filter or notice")
        elif (key[2] if kind == "issuer" else quarter(_day(key[0]))) == omitted:
            excluded.add(key)
            _require(status == "skipped" and outcome == "omitted_" + kind, "Missing explicit omission")
        else:
            _require(not outcome.startswith("omitted_"), "Wrong omission group")
    first = min((key[0] for key in excluded), default=None)
    for key in control.trail:
        if first is None or key[0] < first:
            _require(control.trail[key] == trial.trail[key], "A decision changed before the omission")
    return excluded, first


def _resize(old, new):
    if old["day"] == new["day"]:
        _require(old["reason"] == new["reason"] and old["exit"] == new["exit"]
                 and old["sale_rise"] == new["sale_rise"]
                 and old["exit_quantity"] * new["quantity"] == new["exit_quantity"] * old["quantity"],
                 "Unexplained exit change on a resized sale")
    else:
        # Only a target refusal can defer a successful sale. With the
        # same tape the smaller lot must be the one to exit earlier.
        earlier, later = sorted((old, new), key=lambda row: row["day"])
        _require(earlier["quantity"] < later["quantity"] and earlier["reason"] in ("target", "target_retry")
                 and later["reason"] in ("target_retry", "issuer_notice_exit"), "Unexplained sale delay")


def _validate(item):
    """Recheck exact identities before including a case in an omission range."""
    _group(item["kind"], item["omitted"])
    _require(item["reconciled"] is True and all(type(item[k]) is int and item[k] >= 0 for k in _COUNTS)
             and item["control_completed"] == item["removed"] + item["lost"] + item["resized"] + item["unchanged"]
             and item["control_wins"] <= item["control_completed"]
             and item["completed"] == item["additional"] + item["resized"] + item["unchanged"]
             and item["completed"] == item["wins"] + item["losses"] + item["breakeven"]
             and item["sale_rises"] <= item["completed"], "Omission counts do not reconcile")
    rate = 100 * item["wins"] / item["completed"] if item["completed"] else None
    delta = item["drawdown_change_pp"]
    _require(item["net_win_rate_pct"] == rate and type(item["deeper_drawdown"]) is bool
             and all(type(item[k]) in (int, float) and isfinite(item[k]) and 0 <= item[k] <= 100
                     for k in ("control_drawdown_pct", "replay_drawdown_pct"))
             and type(delta) in (int, float) and -100 <= delta <= 100
             and (delta == 0 or item["deeper_drawdown"] == (delta > 0)),
             "Inconsistent omission rates or drawdowns")
    _require(all(type(item[k]) is str and len(item[k]) <= 602
                 and re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", item[k]) for k in _AMOUNTS),
             "Expected exact omission amounts")
    n = {k: Fraction(item[k]) for k in _AMOUNTS}
    _require(n["subtraction_net"] == n["control_net"] - n["removed_net"]
             and n["other_net_change"] == n["additional_net"] - n["lost_net"] + n["resized_net_change"]
             and n["replay_net"] == n["subtraction_net"] + n["other_net_change"]
             and n["net_change"] == n["replay_net"] - n["control_net"]
             and item["positive_to_nonpositive"] is (n["control_net"] > 0 >= n["replay_net"]),
             "Omission amounts do not reconcile")
    return n


@_cash_arithmetic()
def effect(control, trial, *, issuer=None, quarter_id=None) -> dict:
    """Compare identical dated opportunities in two complete tracked accounts."""
    _require((issuer is None) != (quarter_id is None), "Choose exactly one issuer or signal quarter")
    kind, omitted = ("quarter", quarter_id) if issuer is None else ("issuer", issuer)
    _group(kind, omitted)
    _require(all(getattr(control, key) == getattr(trial, key) for key in
                 ("initial", "terms", "allocation", "adverse", "notices", "selection", "confirmation",
                  "capped", "_gross_fit", "last", "days")), "Omission changed account conditions or horizon")
    before, old_moves = _closed(control)
    after, new_moves = _closed(trial)
    excluded, first = _matches(control, trial, kind, omitted)
    removed = before.keys() & excluded
    lost = before.keys() - after.keys() - removed
    additional = after.keys() - before.keys()
    shared = before.keys() & after.keys()
    resized = set()
    for key in shared:
        old, new = before[key], after[key]
        _require((old["entry_day"], old["entry"]) == (new["entry_day"], new["entry"]),
                 "Omission changed an original opening")
        if old["quantity"] == new["quantity"]:
            _require(old == new and old_moves[key] == new_moves[key], "Unexplained change to a same-size sale")
        else:
            # A different volume requirement can change the date of a target retry.
            _require(first is not None and key[0] >= first, "A purchase changed size before the omission")
            _resize(old, new)
            resized.add(key)
    if not (removed or additional or lost or resized):
        _require((trial.drawdown, trial.peak) == (control.drawdown, control.peak),
                 "Closing valuations changed without a changed purchase")

    def net(sales, keys):
        return sum((sales[k]["net_pnl"] for k in keys), Decimal(0))

    base, replay = control.cash - control.initial, trial.cash - trial.initial
    omitted_net = net(before, removed)
    subtraction = base - omitted_net
    wins = sum(r["net_pnl"] > 0 for r in after.values())
    losses = sum(r["net_pnl"] < 0 for r in after.values())
    delta = trial.drawdown - control.drawdown
    result = {
        "kind": kind, "omitted": omitted, "control_ledger_id": control._digest.hexdigest(),
        "control_net": _plain(base), "removed_net": _plain(omitted_net),
        "subtraction_net": _plain(subtraction), "replay_net": _plain(replay),
        "other_net_change": _plain(replay - subtraction), "net_change": _plain(replay - base),
        "additional_net": _plain(net(after, additional)), "lost_net": _plain(net(before, lost)),
        "resized_net_change": _plain(net(after, resized) - net(before, resized)),
        "removed": len(removed), "additional": len(additional), "lost": len(lost),
        "resized": len(resized), "unchanged": len(shared) - len(resized),
        "control_completed": len(before), "control_wins": sum(r["net_pnl"] > 0 for r in before.values()),
        "completed": len(after), "wins": wins, "losses": losses, "breakeven": len(after) - wins - losses,
        "net_win_rate_pct": 100 * wins / len(after) if after else None,
        "sale_rises": sum(r["sale_rise"] for r in after.values()),
        "control_drawdown_pct": float(100 * control.drawdown), "replay_drawdown_pct": float(100 * trial.drawdown),
        "drawdown_change_pp": float(100 * delta), "deeper_drawdown": delta > 0,
        "positive_to_nonpositive": base > 0 >= replay, "reconciled": True,
    }
    _validate(result)
    return result


def summarize(effects) -> dict:
    """Range of whole-account replays for one control and one omission dimension."""
    rows = list(effects)
    first = rows[0] if rows else {}
    _require(len({row["omitted"] for row in rows}) == len(rows)
             and all(row[k] == first[k] for row in rows for k in
                     ("kind", "control_ledger_id", "control_net", "control_completed", "control_wins",
                      "control_drawdown_pct")), "Use distinct omissions on a single control")
    totals = [_validate(row) for row in rows]
    ordered = sorted(zip(totals, rows, strict=True), key=lambda x: (x[0]["replay_net"], x[1]["omitted"]))
    return {
        "kind": first.get("kind"), "cases": len(rows), "control_net": first.get("control_net"),
        "min_net": ordered[0][1]["replay_net"] if rows else None,
        "max_net": ordered[-1][1]["replay_net"] if rows else None,
        "weakest": ordered[0][1]["omitted"] if rows else None,
        "nonpositive": sum(n["replay_net"] <= 0 for n in totals),
        "positive_to_nonpositive": sum(r["positive_to_nonpositive"] for r in rows),
        "subtraction_nonpositive": sum(n["subtraction_net"] <= 0 for n in totals),
        "sign_changes": sum((n["subtraction_net"] > 0) != (n["replay_net"] > 0) for n in totals),
        "other_net_changed": sum(n["other_net_change"] != 0 for n in totals),
        "deeper_drawdown": sum(r["deeper_drawdown"] for r in rows),
        "max_drawdown_pct": max((r["replay_drawdown_pct"] for r in rows), default=None),
        "min_drawdown_change_pp": min((r["drawdown_change_pp"] for r in rows), default=None),
        "max_drawdown_change_pp": max((r["drawdown_change_pp"] for r in rows), default=None),
        "reconciled": True,
    }
