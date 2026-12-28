"""Compare two estimates of a net gain on the same original standalone orders."""

from collections import Counter, deque
from datetime import date
from fractions import Fraction
from math import isfinite

from .choice_screen import _projection
from .economics import _decimal, _mature_sessions, _outcome_view, _size
from .evidence import Evidence, _require
from .horizon_allocation import _verify
from .horizon_coverage import coverage
from .horizon_funding import _check_signals
from .horizon_interruptions import _boundary, _isolate
from .horizon_metrics import _check_exit, _estimate, _net_pnl
from .horizon_sale import _simulate
from .paired_orders import PairedOrders
from .sale_integrity import check_incomplete
from .screen_forecasts import _screen_at
from .validation import _digest

_METHOD = "paired-order-profit-v1"
_DEPTHS = {"top_1": 1, "top_3": 3}


def _rank(scores):
    # A rounded display probability can hide a difference at the cutoff.
    return sorted(sorted(scores), key=scores.get, reverse=True)[:3]


def _plans(view, rows, terms, capital):
    _check_signals(view, rows)
    budget, risk = _decimal(capital) / 10, _decimal(capital) / 200
    plans = {}
    for key, model in terms.items():
        model.check(view, None, capital)
        by_ticker = plans[key] = {}
        for row in rows:
            plan = _size(view, row, view.as_of, model, budget, risk)
            if plan["quantity"]:
                _verify(plan, row, model, budget, risk)
            by_ticker[row["ticker"]] = plan
    return plans


def _select(day, rows, name, plans, terms, pools):
    """Any missing score on a positive ordinary reservation can change the cutoff."""
    price, order, reasons, identities = {}, {}, Counter(), []
    excluded = Counter()
    for ticker, row in rows.items():
        plan = plans["normal"][ticker]
        if not plan["quantity"]:
            excluded[plan["reason"]] += 1
            if plan["reason"] == "costs_unknown":
                reasons["costs_unknown"] += 1
            continue
        forecast = row["horizons"][name]
        profit = _projection(forecast, name, day)
        rise = _estimate(forecast, "sale_rise")
        estimate = pools.estimate(name, day, row["close"], plan["quantity"], terms["normal"], rise)
        probability = estimate.probability
        if profit is None or probability is None:
            reasons.update(estimate.report()["reasons"] or ["missing_score"])
        else:
            _require(0 <= probability <= rise, "Order probability inconsistent with the frozen price projection")
            price[ticker], order[ticker] = Fraction(profit), probability
        identities.append([ticker, row["issuer"], str(profit), str(probability)])
    selected = {"price": [], "order": []} if reasons else {"price": _rank(price), "order": _rank(order)}
    listings = {}
    for ticker in sorted(set(selected["price"] + selected["order"])):
        row = rows[ticker]
        listings[ticker] = {
            "issuer": row["issuer"], "screen_rank": row["screen_rank"],
            "price_probability": float(price[ticker]), "price_exact": str(price[ticker]),
            "order_probability": float(order[ticker]), "order_exact": str(order[ticker]),
            "original_offer": row["screen_rank"] <= 3 and row["direction_probability"] is not None,
            "quantity": {key: case[ticker]["quantity"] for key, case in plans.items()},
        }
    return {**selected, "listings": listings, "eligible": len(identities), "excluded": dict(excluded),
            "unavailable": dict(reasons), "scores_id": _digest(identities)}


def _freeze(market, history, i, terms, pools, lengths):
    # Recheck the study, calendar, original screen and recorded horizon model outputs.
    view, offers = _screen_at(market, history, i)
    rows = {r["ticker"]: r for r in offers}
    _require(len(rows) == len({r["issuer"] for r in offers}) == len(offers), "Repeated WATCH identity")
    plans = _plans(view, offers, terms, history.study_capital)
    choices = {name: _select(view.as_of, rows, name, plans, terms, pools) for name in lengths}
    sizes = {cost: [[k, p["quantity"], p["reason"], str(p.get("reserved"))] for k, p in case.items()]
             for cost, case in plans.items()}
    pin = _digest([str(view.as_of), view.evidence.input_id, history._records[i][0], sizes, choices])
    return rows, plans, choices, pin


def _sale(view, row, day, period, model, plan, retry):
    """Keep completed exits before a gap, never invent an exit at the gap itself."""
    _require(type(plan["quantity"]) is int and plan["quantity"] >= 0, "Invalid reservation size")
    if not plan["quantity"]:
        reason = plan["reason"]
        _require(reason in ("size_below_lot", "invalid_stop", "costs_unknown"), "Invalid zero-size reservation")
        status = "unresolved" if reason == "costs_unknown" else "unfilled"
        return {"status": status, "net": None, "principal": None}, reason
    audit = coverage(view, row, day, period)
    boundary = None
    if not audit["complete"]:
        view, audit = _isolate(view, row, day, period, audit)
        boundary = _boundary(view.evidence, row["ticker"], period, date.fromisoformat(audit["first_gap"]))
    result = _simulate(view, row, day, period, model, plan["reserved"], row["levels"],
                       reservation=plan, interrupt_at=boundary, retry_after_receipt=retry)
    net = principal = None
    extra = {}
    status = result["status"]
    if status == "completed":
        _check_exit(result)
        _require(result["entry_day"] == str(period[0]) and date.fromisoformat(result["day"]) in period
                 and (not boundary or result["day"] < str(boundary[0])), "Sale outside observable window")
        net = Fraction(_net_pnl(result))
        labels = result["sale_labels"]
        extra = {"charges": Fraction(labels["charges"]), "settled_income": Fraction(labels["settled_income"])}
        opening = view.series[row["ticker"]][period[0]].open
        principal = Fraction(str(opening)) * (1 + Fraction(model.slip)) * result["quantity"] * Fraction(model.scale)
    else:
        check_incomplete(result)
        if status == "skipped":
            status = "unfilled"
    return {"status": status, "net": net, "principal": principal, **extra}, result["reason"]


class _Window:
    def __init__(self, terms):
        self.counts = Counter()
        self.unsupported = Counter()
        self.books = {key: {depth: PairedOrders(basis="execution") for depth in _DEPTHS} for key in terms}
        self.benchmarks = {key: [] for key in terms}

    def grade(self, market, day, period, choice, rows, plans, terms, retry):
        if choice["unavailable"]:
            self.unsupported.update(choice["unavailable"])
            self.counts["unscored_dates"] += 1
            return
        terminal = Evidence(market.evidence._source, period[-1], None)
        view = terminal.market(market.min_turnover, selector=market.selector)
        outcome = _outcome_view(view, period[-1])
        for cost, model in terms.items():
            benchmark = model.benchmark_return(view, period) if view.benchmark else None
            self.benchmarks[cost].append(benchmark)
            sales = {}
            # A shared order is simulated once, with identical terms at both depths.
            for ticker, detail in choice["listings"].items():
                sale, reason = _sale(outcome, rows[ticker], day, period, model, plans[cost][ticker], retry)
                sales[ticker] = sale
                detail[cost] = {"status": sale["status"], "reason": reason,
                                "net_cash": float(sale["net"]) if sale["net"] is not None else None,
                                "purchase_principal": float(sale["principal"]) if sale["principal"] else None}
                if sale["status"] == "completed":
                    detail[cost].update(charges=float(sale["charges"]), settled_income=float(sale["settled_income"]),
                                        price_rise=sale["net"] + sale["charges"] > sale["settled_income"],
                                        win=sale["net"] > 0)
            for depth, count in _DEPTHS.items():
                left, right = choice["price"][:count], choice["order"][:count]
                self.books[cost][depth].add(day, left, right, {k: sales[k] for k in set(left + right)})

    def report(self):
        keys = ("mature", "unscored", "pending", "outside_calendar", "missing", "open")
        result = {k + "_dates": self.counts[k + "_dates"] for k in keys}
        result["unavailable_scores"] = dict(self.unsupported)
        result["scored_mature_dates"] = result["mature_dates"] - result["unscored_dates"]
        gaps = any(result[key + "_dates"] for key in keys if key != "mature")
        result["complete_schedule"] = not gaps and bool(result["mature_dates"])
        for cost, books in self.books.items():
            section = result[cost] = {depth: book.report(incomplete_window=gaps) for depth, book in books.items()}
            index = self.benchmarks[cost]
            known = [Fraction(str(v)) for v in index if v is not None]
            section["benchmark_dates"] = len(known)
            section["mean_benchmark_return_pct"] = (float(100 * sum(known) / len(index))
                                                    if known and len(known) == len(index) else None)
        return result


def _assessment(windows):
    for section in windows.values():
        if not section["complete_schedule"]:
            return "insufficient_evidence"
    checks = [window[key]["top_3"] for window in windows.values() for key in ("normal", "doubled")]
    amounts = (book["overall"][side]["mean_net_cash"] for book in checks for side in ("order", "price", "difference"))
    if any(type(value) not in (int, float) or type(value) is float and not isfinite(value) for value in amounts):
        return "insufficient_evidence"
    return "met_in_sample" if all(book["all_years_positive"] is True for book in checks) else "failed"


def compare_orders(market, history, terms, pools, before, calendar, lengths, limit, retry):
    """Freeze every decision before replaying any selected opening or exit."""
    pins = {i: _freeze(market, history, i, terms, pools, lengths)[-1]
            for i in history._schedule if i in history._records}
    selection = _digest([_METHOD, history.study_id, history.horizon_models_id, pools.pool_id, sorted(pins.items())])
    windows = {name: {key: _Window(terms) for key in ("released", "later")} for name in lengths}
    details = {name: deque(maxlen=limit) for name in lengths}
    withheld, receipts = Counter(), []
    mature = len(_mature_sessions(market))
    for i in history._schedule:
        day = calendar[i]
        if i in pins:
            rows, plans, choices, check = _freeze(market, history, i, terms, pools, lengths)
            _require(pins[i] == check, "Order inputs or ranking changed before settlement")
        for name, length in lengths.items():
            end = i + length
            due = calendar[end] if end < len(calendar) else None
            key = "later" if day >= before else "released" if due and due < before else "withheld"
            window = windows[name].get(key)
            if i not in pins:
                state = "open" if str(day) in history.open_dates else "missing"
                if window:
                    window.counts[state + "_dates"] += 1
                receipts.append([name, str(day), key, state])
                continue
            state = "outside_calendar" if due is None else "pending" if end >= mature else "mature"
            choice = choices[name]
            if window:
                window.counts[state + "_dates"] += 1
                if state == "mature":
                    window.grade(market, day, calendar[i + 1:end + 1], choice, rows, plans, terms, retry)
            else:
                withheld[name] += 1
            detail = {"signal_date": str(day), "end_date": str(due) if due else None,
                      "period": key, "status": state, "watch_rows": len(rows), **choice}
            details[name].append(detail)
            receipts.append([name, _digest(detail)])
    report = {
        "method": _METHOD, "before": str(before), "selection_id": selection, "currency": market.evidence.currency,
        "pools": pools.report(), "verified_accuracy": False, "verified_forward": False,
        "automatic_promotion": False, "trading_authority": False,
        "limitations": [
            "Both lists rank projected net profit. Order scores use the original rise forecast and earlier costs.",
            "Full screens use reconstructed horizon forecasts outside the original offers. Unsupported dates are counted.",
            "Means cover scored mature dates. Missing, unscored and pending dates block the full schedule check.",
            "Observed sale totals and unknown ranges cover only the scored orders. They cannot fill excluded dates.",
            "A sale-price rise excludes income and fees. A win includes settled income and subtracts fees.",
            "Win gaps count orders. Missing net cash must strictly exceed the indicated floor to change the sign.",
            "Quantities are sized independently at each cost. Neither ranking changes after the ordinary reservation.",
            "Only scheduled terminal evidence counts. Isolated net cash cannot establish funded performance or drawdown.",
            "Return percentages use purchase principal before fees. The benchmark holds through the entire window.",
            "Dates can overlap. The swing top three cash check is historical only and cannot authorize a trade.",
        ],
    }
    for name, pair in windows.items():
        periods = {key: window.report() for key, window in pair.items()}
        report[name] = {**periods, "status": _assessment(periods), "withheld_dates": withheld[name],
                        "horizon_sessions": lengths[name], "recorded_dates": len(pins),
                        "details_omitted": len(pins) - len(details[name]), "details": list(details[name])}
        receipts.append([name, _digest(periods)])
    report["review_id"] = _digest([selection, str(before), retry, receipts])
    return report
