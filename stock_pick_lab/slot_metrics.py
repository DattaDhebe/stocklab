"""Match a funded shortlist to its original screen ranks and frozen sale forecasts."""

import re
from collections import Counter, defaultdict
from decimal import Decimal, localcontext

from .arithmetic import research_arithmetic
from .data import _identity
from .deviation_metrics import _Classification
from .evidence import _day, _label, _require
from .horizon_account import Account
from .horizon_account_metrics import _book_sales
from .horizon_learning import judgment
from .horizon_metrics import _estimate, _number, _probability, _ratio
from .omission_metrics import _closed
from .replay import _wilson
from .sale_labels import _plain

_TARGETS = ("sale_rise", "profit")
_PROFILE = ("model_id", "trained_through", "released_on", "horizon_sessions",
            "profit_prior", "sale_rise_prior", "gross_prior")
_BASE = {*_PROFILE, "feature_id", "expected_gross", "judgment", "profit_probability", "sale_rise_probability"}
_EXACT = {"profit_probability_exact", "sale_rise_probability_exact"}


def _identifier(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value)


def _forecast(row, signal):
    """Validate rejected projections too, including abstentions with no measurements."""
    _require(isinstance(row, dict) and row.keys() in (_BASE, _BASE | _EXACT), "Expected a frozen sale forecast")
    _require(_identifier(row["model_id"]) and type(row["horizon_sessions"]) is int
             and row["horizon_sessions"] in (15, 90) and _number(row["gross_prior"]) >= -1
             and type(row["trained_through"]) is str and type(row["released_on"]) is str
             and _day(row["trained_through"]) <= _day(row["released_on"]) < signal,
             "Invalid or premature forecast profile")
    priors = {target: _probability(row[target + "_prior"]) for target in _TARGETS}
    if row["judgment"] == "abstained":
        _require(row.keys() == _BASE and all(row[k] is None for k in
                 ("feature_id", "expected_gross", "profit_probability", "sale_rise_probability")),
                 "Conflicting values for a forecast abstention")
        return None
    _require(_identifier(row["feature_id"]) and _number(row["expected_gross"]) >= -1
             and all(type(row.get(k)) is str for k in _EXACT), "Incomplete frozen forecast")
    values = {target: _estimate(row, target) for target in _TARGETS}
    _require(row["judgment"] == judgment(values["sale_rise"], values["profit"], priors["profit"]),
             "Forecast judgment differs from its exact probabilities")
    return {k: (values[k], priors[k]) for k in _TARGETS}


def _match(book, forecasts):
    """Bind each slot to exactly one original rank, including vetoed and unfilled offers."""
    _require(isinstance(forecasts, dict) and forecasts.keys() == book.trail.keys()
             and len(forecasts) == book.considered, "Missing or extra funded shortlist offers")
    orders, profiles, models, paired = defaultdict(list), {}, {}, {}
    venue = horizon = None
    for key, item in forecasts.items():
        _require(type(key) is tuple and len(key) == 3 and all(type(k) is str for k in key)
                 and key[1].count(":") == 1, "Invalid shortlist identity")
        day, ticker, issuer = _day(key[0]), key[1], _label(key[2])
        exchange, symbol = _identity(*ticker.split(":"))
        _require(book.last is not None and day <= book.last and exchange != "INDEX"
                 and ticker == f"{exchange}:{symbol}" and venue in (None, exchange),
                 "Expected a dated stock offer on one venue")
        venue = exchange
        status, reason, slot = book.trail[key]
        _require(isinstance(item, dict) and item.keys() == {"rank", "screen_rank", "forecast"}
                 and type(item["rank"]) is type(item["screen_rank"]) is int
                 and 1 <= slot == item["rank"] <= 3 and slot <= item["screen_rank"],
                 "Invalid shortlist slot or screen rank")
        orders[day].append((slot, item["screen_rank"], ticker))
        row = item["forecast"]
        paired[key] = _forecast(row, day)
        profile = tuple(row[k] for k in _PROFILE)
        _require(horizon in (None, row["horizon_sessions"]) and profiles.setdefault(day, profile) == profile
                 and models.setdefault(row["model_id"], profile) == profile,
                 "Changed shortlist horizon or frozen model profile")
        horizon = row["horizon_sessions"]
        veto = book.veto({"ticker": ticker, "issuer": issuer, "original": row["judgment"]}, day)
        if veto:
            _require((status, reason) == ("skipped", veto), "Shortlist differs from the original veto")
        else:
            _require(reason not in ("original_rejection", "issuer_notice"), "Unexpected shortlist veto")
    for group in orders.values():
        ordered = sorted(group)
        _require(all(slot == i and (i == 1 or ordered[i-2][1] < screen)
                     for i, (slot, screen, _) in enumerate(ordered, 1))
                 and len({ticker for _, _, ticker in ordered}) == len(ordered),
                 "Duplicate or reordered shortlist offers")
    return paired


def _scores(models, n):
    forecast, prior = models
    a, b = forecast.report(), prior.report()
    _require(a["scored"] == b["scored"] == n, "Unmatched forecast and prior samples")
    for row in (a, b):
        row["accuracy_wilson_95_pct"] = _wilson(row["correct"], n)
    return {"forecast": a, "prior": b,
            "brier_change": _ratio(forecast.squared - prior.squared, n),
            "accuracy_change_pp": _ratio(100 * (a["correct"] - b["correct"]), n)}


def _sample(keys, trail, sales, paired):
    counts = Counter(trail[k][0] for k in keys)
    models = {target: (_Classification(), _Classification()) for target in _TARGETS}
    net = Decimal(0)
    wins = rises = 0
    for key in keys:
        if key not in sales:
            continue
        sale = sales[key]
        pnl, rose = sale["net_pnl"], sale["sale_rise"]
        net += pnl
        wins += pnl > 0
        rises += rose
        for target, actual in (("sale_rise", rose), ("profit", pnl > 0)):
            for score, probability in zip(models[target], paired[key][target], strict=True):
                score.add(probability, actual, pnl)
    n = counts["completed"]
    return {"offers": len(keys), "skipped": counts["skipped"], "unfilled": counts["unfilled"],
            "reserved": len(keys) - counts["skipped"], "purchases": n + counts["entry"],
            "pending_orders": counts["reservation"], "open_positions": counts["entry"],
            "completed": n, "wins": wins, "sale_rises": rises, "net_pnl": _plain(net),
            **{target: _scores(scores, n) for target, scores in models.items()}}


def _omit(sales, settled, *, by_issuer=False):
    """Subtract a profitable listing or all symbols of a profitable issuer, keeping other fills fixed."""
    result = {"fixed_quantities": True, "removed": None, "remaining_completed": None,
              "remaining_net_pnl": None, "positive_net": None}
    if not settled:
        return result
    totals, counts = defaultdict(Decimal), Counter()
    for (_, ticker, issuer), sale in sales.items():
        key = issuer if by_issuer else (ticker, issuer)
        totals[key] += sale["net_pnl"]
        counts[key] += 1
    best = min(totals, key=lambda k: (-totals[k], k), default=None)
    if best is None or totals[best] <= 0:
        return result
    remaining = len(sales) - counts[best]
    net = sum(totals.values()) - totals[best]
    identity = {"issuer": best} if by_issuer else {"ticker": best[0], "issuer": best[1]}
    return {**result, "removed": {**identity, "completed": counts[best], "net_pnl": _plain(totals[best])},
            "remaining_completed": remaining, "remaining_net_pnl": _plain(net),
            "positive_net": net > 0 if remaining else None}


@research_arithmetic()
def slot_sales(book, forecasts, *, settled=None):
    """Score only completed purchases. Pass the cohort settlement flag when a due date applies."""
    _require(isinstance(book, Account) and isinstance(book.trail, dict) and book.selection == "original"
             and book.confirmation is None and book.omission is None, "Expected a tracked original account")
    if settled is None:
        settled = book.last is not None and book.halt is None and not book.lots
    _require(type(settled) is bool, "Expected an explicit settlement flag")
    sales = _closed(book)[0] if settled else _book_sales(book)
    _require(all("exit_quantity" in row for row in sales.values()), "Missing final share count")
    paired = _match(book, forecasts)
    lower = [key for key, row in forecasts.items() if row["screen_rank"] > 3]
    # Retain the entry debit at the last booked close. An unresolved mark
    # must never become a zero sale, even during the final runoff sessions.
    outstanding = {}
    for lot in book.lots:
        key = str(lot.signal), lot.row["ticker"], lot.row["issuer"]
        expected = "entry" if lot.entered else "reservation"
        _require(key in forecasts and key not in outstanding and book.trail[key][0] == expected
                 and lot.row["rank"] == forecasts[key]["rank"], "Inconsistent outstanding shortlist position")
        outstanding[key] = lot.position.cost if lot.entered else Decimal(0)
    # Preserve the squared error of forecasts with up to 1300 decimal places.
    with localcontext(prec=3300):
        all_sales = _sample(forecasts, book.trail, sales, paired)
        _require(all_sales["unfilled"] == book.unfilled and all_sales["reserved"] == book.reserved
                 and all_sales["pending_orders"] + all_sales["open_positions"] == len(book.lots),
                 "Unreconciled shortlist reservations")
        subset = _sample(lower, book.trail, sales, paired)
        all_sales["open_entry_cost"] = _plain(sum(outstanding.values(), Decimal(0)))
        subset["open_entry_cost"] = _plain(sum((outstanding[k] for k in lower if k in outstanding), Decimal(0)))
        subset["completed_share_pct"] = _ratio(100 * subset["completed"], len(sales))
        return {**all_sales, "settled": settled, "below_top_three": subset,
                "without_best_listing": _omit(sales, settled),
                "without_best_issuer": _omit(sales, settled, by_issuer=True)}
