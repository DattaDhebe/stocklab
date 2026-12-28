"""Compare original and profit-ranked shortlists with identical historical order evidence."""

from collections import Counter, deque
from fractions import Fraction

from .choice_metrics import ChoiceMetrics
from .choice_screen import freeze_choices
from .choice_spacing import DisjointWindows, Spacing
from .economics import _mature_sessions, _outcome_view
from .evidence import Evidence, _require
from .horizon_account_metrics import _value
from .horizon_coverage import coverage
from .horizon_metrics import _net_pnl
from .horizon_sale import _simulate
from .replay import _wilson
from .screen_forecasts import screen_forecasts
from .validation import _digest

_METHOD = "full-screen-profit-rank-v1"
_LISTS = ("original", "profit", "direction_first", "profit_first", "after_cut")
_ORDERS = ("direction_first", "profit_first")
_SPACING = ("first", "repeat")
_MEMBERSHIP = ("limited", "same", "different")
_COUNTS = ("offers", "completed", "rises", "wins", "unknown", "no_fill")


def _outcome(view, row, signal, period, terms, plan, gap, retry):
    """One hypothetical reservation. A zero ticket never consumes an opening price."""
    if terms.bps is None:
        return None, "costs_unknown"
    if not plan["quantity"]:
        return (0, None), plan["reason"]
    if gap:
        return None, gap
    sale = _simulate(view, row, signal, period, terms, plan["reserved"], row["levels"],
                     retry_after_receipt=retry, reservation=plan)
    if sale["status"] == "completed":
        return (_net_pnl(sale), sale["sale_rise"]), sale["reason"]
    if sale["status"] in ("unfilled", "skipped"):
        return (0, None), sale["reason"]
    return None, sale["reason"]


class _Sales:
    def __init__(self):
        self.counts = Counter()
        self.gains = self.losses = Fraction()
        self.reasons = Counter()

    def add(self, tickers, outcomes, reasons):
        self.counts["offers"] += len(tickers)
        self.counts["empty_slots"] += 3 - len(tickers)
        self.counts["active_dates"] += bool(tickers)
        for key in tickers:
            self.reasons[reasons[key]] += 1
            if outcomes[key] is None:
                self.counts["unknown"] += 1
                continue
            pnl, rose = outcomes[key]
            if rose is None:
                self.counts["no_fill"] += 1
                continue
            self.counts["completed"] += 1
            self.counts["rises"] += rose
            self.counts["wins"] += pnl > 0
            self.gains += max(0, Fraction(str(pnl)))
            self.losses -= min(0, Fraction(str(pnl)))

    def group(self):
        n, unresolved = self.counts["completed"], self.counts["unknown"]
        net = self.gains - self.losses

        def bounds(successes):
            possible = n + unresolved
            if not possible:
                return None
            return [100 * successes / possible, 100 * (successes + unresolved) / possible]

        return {
            **{key: self.counts[key] for key in _COUNTS},
            "net_cash_completed": _value(net), "mean_net_per_sale": _value(net / n) if n else None,
            "win_bounds_pct": bounds(self.counts["wins"]), "rise_bounds_pct": bounds(self.counts["rises"]),
        }

    def report(self):
        n, wins = self.counts["completed"], self.counts["wins"]
        slots = self.counts["offers"] + self.counts["empty_slots"]
        return {
            **self.group(), "empty_slots": self.counts["empty_slots"], "active_dates": self.counts["active_dates"],
            "reasons": dict(self.reasons),
            "net_win_rate_pct": 100 * wins / n if n else None, "wilson_95_pct": _wilson(wins, n),
            "profit_factor": _value(self.gains / self.losses) if self.losses else None,
            "mean_cash_per_slot": (_value((self.gains - self.losses) / slots)
                                   if slots and not self.counts["unknown"] else None),
        }


class _Overlap:
    """Group the original offers twice without modifying quantities or replacing repeats."""
    def __init__(self):
        self.windows = DisjointWindows()
        self.dates = 0
        self.groups = {name: {key: _Sales() for key in _SPACING + _MEMBERSHIP} for name in _ORDERS}

    def add(self, purchase, orders, first, i, end, outcomes, reasons):
        if purchase["pool"]:
            self.dates += 1
            self.windows.add(i, end)
        membership = ("limited" if len(purchase["pool"]) <= 3 else
                      "same" if set(purchase["chosen"]) == set(purchase["reference"]) else "different")
        for name, groups in self.groups.items():
            tickers = orders[name]
            initial = first[name]
            _require(initial == tuple(t for t in tickers if t in initial), "Unexpected first offer or order")
            groups["first"].add(initial, outcomes, reasons)
            groups["repeat"].add(tuple(t for t in tickers if t not in initial), outcomes, reasons)
            groups[membership].add(tickers, outcomes, reasons)

    def report(self, sales):
        report = {"qualifying_dates": self.dates, "disjoint_windows": self.windows.count}
        for name, groups in self.groups.items():
            total = sales[name]
            for partition in (_SPACING, _MEMBERSHIP):
                parts = [groups[k] for k in partition]
                _require(all(sum(g.counts[k] for g in parts) == total.counts[k] for k in _COUNTS)
                         and sum(g.gains for g in parts) == total.gains
                         and sum(g.losses for g in parts) == total.losses, "Inconsistent offer partition")
            report[name] = {key: group.group() for key, group in groups.items()}
        return report


class _Case:
    def __init__(self):
        self.comparisons = {key: ChoiceMetrics() for key in ("ranking", "purchase")}
        self.sales = {name: _Sales() for name in _LISTS}
        self.benchmark = []
        self.overlap = _Overlap()

    def add(self, choice, outcomes, reasons, benchmark, i, end, first):
        for key, stats in self.comparisons.items():
            arm = choice[key]
            stats.add({ticker: outcomes[ticker] for ticker in arm["pool"]}, arm["chosen"], arm["reference"],
                      benchmark=benchmark)
        orders = _lists(choice)
        self.overlap.add(choice["purchase"], orders, first, i, end, outcomes, reasons)
        for name, tickers in orders.items():
            self.sales[name].add(tickers, outcomes, reasons)
        if benchmark is not None:
            self.benchmark.append(Fraction(str(benchmark)))

    def report(self, slot_budget):
        comparisons = {k: stats.report() for k, stats in self.comparisons.items()}
        sales = {k: stats.report() for k, stats in self.sales.items()}
        selected = self.sales["profit_first"]
        tests = self.comparisons["purchase"].beats_controls()
        tests.update(positive_expectancy=(selected.gains > selected.losses
                                          if selected.counts["completed"] else None),
                     profit_factor_above_1_5=(2 * selected.gains > 3 * selected.losses if selected.losses else None))
        return {
            **comparisons, "sales": sales, "checks": tests, "overlap": self.overlap.report(self.sales),
            "paired_benchmark": {k: stats.paired(slot_budget) for k, stats in self.comparisons.items()},
            "benchmark_dates": len(self.benchmark),
            "mean_benchmark_return": _value(sum(self.benchmark) / len(self.benchmark)) if self.benchmark else None,
        }


def _lists(choice):
    return {"original": choice["ranking"]["reference"], "profit": choice["ranking"]["chosen"],
            "direction_first": choice["purchase"]["reference"], "profit_first": choice["purchase"]["chosen"],
            "after_cut": choice["after_cut"]}


def _freeze(market, history, i, terms, names):
    # Always restore the standard decision, even if the supplied last session
    # has a custom cutoff. The screen verifier checks every original receipt.
    source = Evidence(market.evidence._source, market.sessions[i], None)
    view = source.market(market.min_turnover, selector=market.selector)
    rows = screen_forecasts(view, history, i)
    lists = {name: freeze_choices(view, rows, name, terms, history.study_capital) for name in names}
    identities = []
    for name, choice in lists.items():
        sizing = {cost: [[ticker, plan["quantity"], str(plan.get("reserved")), plan["reason"]]
                         for ticker, plan in plans.items()] for cost, plans in choice["plans"].items()}
        identities.append([name, choice["ranking"], choice["purchase"], choice["after_cut"], sizing])
    fingerprint = _digest([str(view.as_of), source.input_id, history._records[i][0], identities,
                           [[r["ticker"], r["issuer"], r["horizons"]] for r in rows]])
    return {r["ticker"]: r for r in rows}, lists, fingerprint


class _Period:
    def __init__(self, terms):
        self.cases = {cost: _Case() for cost in terms}
        self.dates = Counter()
        self.excluded = Counter()

    def report(self, slot_budget):
        return {
            **{key: self.dates[key] for key in ("mature_dates", "pending_dates", "outside_calendar_dates",
                                                "recorded_dates", "missing_dates", "open_dates", "watch_rows")},
            "purchase_exclusions": dict(self.excluded),
            **{cost: case.report(slot_budget) for cost, case in self.cases.items()},
        }


def _listings(rows, name, choice):
    selection = {}
    for ticker in sorted({t for side in _lists(choice).values() for t in side}):
        row = rows[ticker]
        forecast = row["horizons"][name]
        selection[ticker] = {
            "direction_rank": row["screen_rank"], "issuer": row["issuer"],
            "direction_probability": row["direction_probability"], "reconstructed": row["screen_rank"] > 3,
            "profit_probability": forecast["profit_probability"], "profit_prior": forecast["profit_prior"],
            "sale_rise_probability": forecast["sale_rise_probability"], "judgment": forecast["judgment"],
            **{cost: {"planned_quantity": plans[ticker]["quantity"], "reason": None,
                      "net_cash": None, "sale_rise": None} for cost, plans in choice["plans"].items()},
        }
    return selection


def _grade(market, rows, choice, terms, i, period, target, listings, retry, first):
    evidence = Evidence(market.evidence._source, period[-1], None)
    terminal = evidence.market(market.min_turnover, selector=market.selector)
    view = _outcome_view(terminal, period[-1])
    day = market.sessions[i]
    pool = choice["ranking"]["pool"]
    gaps = {key: coverage(terminal, rows[key], day, period)["reason"] for key in pool}
    labels = {}
    for cost, model in terms.items():
        outcomes, reasons = {}, {}
        for key in pool:
            plan = choice["plans"][cost][key]
            outcomes[key], reasons[key] = _outcome(view, rows[key], day, period, model, plan, gaps[key], retry)
            if key in listings:
                amount, rise = outcomes[key] if outcomes[key] is not None else (None, None)
                listings[key][cost].update(reason=reasons[key], sale_rise=rise,
                                            net_cash=_value(amount) if amount is not None else None)
        benchmark = model.benchmark_return(terminal, period) if terminal.benchmark else None
        target.cases[cost].add(choice, outcomes, reasons, benchmark, i, i + len(period), first)
        amounts = {k: [str(v[0]), v[1]] if v else None for k, v in outcomes.items()}
        labels[cost] = [amounts, reasons, benchmark]
    return _digest(labels)


def _assessment(periods):
    results = []
    incomplete = False
    for section in periods.values():
        incomplete |= any(section[key] for key in ("missing_dates", "open_dates", "pending_dates",
                                                   "outside_calendar_dates"))
        for cost in ("normal", "doubled"):
            case = section[cost]
            results.extend(case["checks"].values())
            incomplete |= bool(case["purchase"]["incomplete_dates"] or case["sales"]["profit_first"]["unknown"])
    if False in results:
        return "failed"
    if incomplete or None in results:
        return "insufficient_evidence"
    return "met_in_sample"


def review_choices(market, history, terms, before, calendar, lengths, limit, *, retry_after_receipt):
    """Pin every signal first, then reconstitute and check one screen at a time."""
    pins, offers = {}, {}
    spacing = {name: Spacing(length) for name, length in lengths.items()}
    for i in history._schedule:
        if i in history._records:
            rows, choices, pins[i] = _freeze(market, history, i, terms, lengths)
            issuers = {ticker: row["issuer"] for ticker, row in rows.items()}
            # A crossing window still occupies an issuer. No outcome or period
            # boundary is consulted when reserving the original signal.
            for name, tracker in spacing.items():
                orders = _lists(choices[name])
                parts = tracker.add(i, {k: orders[k] for k in _ORDERS}, issuers)
                offers[i, name] = {k: parts[k]["first"] for k in _ORDERS}
    selection = _digest([_METHOD, history.study_id, history.horizon_models_id, sorted(pins.items())])
    mature = len(_mature_sessions(market))
    windows = {name: {key: _Period(terms) for key in ("released", "later")} for name in lengths}
    withheld, details = Counter(), {name: deque(maxlen=limit) for name in lengths}
    receipts = []
    for i in history._schedule:
        signal = calendar[i]
        if i in pins:
            rows, choices, check = _freeze(market, history, i, terms, lengths)
            _require(check == pins[i], "Changed ranking, signal or quantity after freezing the screen")
        for name, length in lengths.items():
            end = i + length
            terminal = calendar[end] if end < len(calendar) else None
            key = ("later" if signal >= before else
                   "released" if terminal and terminal < before else "withheld")
            if i not in pins:
                field = "open_dates" if str(signal) in history.open_dates else "missing_dates"
                if key != "withheld":
                    windows[name][key].dates[field] += 1
                receipts.append([name, str(signal), key, field])
                continue
            choice = choices[name]
            first = offers[i, name]
            listings = _listings(rows, name, choice)
            result = None
            state = "outside_calendar" if terminal is None else "mature" if end < mature else "pending"
            if key == "withheld":
                withheld[name] += 1
            else:
                target = windows[name][key]
                target.dates["recorded_dates"] += 1
                target.dates[state + "_dates"] += 1
                if state == "mature":
                    target.dates["watch_rows"] += len(rows)
                    target.excluded.update(choice["excluded"])
                    result = _grade(market, rows, choice, terms, i, calendar[i + 1:end + 1], target, listings,
                                    retry_after_receipt, first)
            detail = {"signal_date": str(signal), "end_date": str(terminal) if terminal else None,
                      "first_offers": {k: list(v) for k, v in first.items()},
                      "period": key, "status": state, "watch_rows": len(rows), "listings": listings,
                      "direction_scored": len(choice["ranking"]["pool"]),
                      "purchase_eligible": len(choice["purchase"]["pool"]),
                      **{k: list(v) for k, v in _lists(choice).items()}}
            details[name].append(detail)
            receipts.append([name, _digest(detail), result])
    report = {
        "method": _METHOD, "before": str(before), "currency": market.evidence.currency,
        "selection_id": selection, "review_id": _digest([selection, str(before), retry_after_receipt, receipts]),
        "automatic_promotion": False, "trading_authority": False, "verified_forward": False,
        "verified_accuracy": False, "limitations": [
            "Profit scores below third are reconstructed with frozen models. Original grades stay unchanged.",
            "Fresh standalone orders cannot establish portfolio drawdown or gains from shared capital.",
            "A date needs more than three candidates and complete evidence for the whole pool to compare cash.",
            "Bounds vary missing winner labels together. Wilson intervals ignore overlapping windows.",
            "Issuer spacing covers recorded offers through the due session. Disjoint windows can share market risks.",
            "Completeness is assessed separately at each cost. The two means can use different dates.",
            "Historical periods cannot prove independent accuracy or authorize trading.",
        ],
    }
    budget = Fraction(str(history.study_capital)) / 10
    for name, groups in windows.items():
        periods = {key: group.report(budget) for key, group in groups.items()}
        report[name] = {**periods, "horizon_sessions": lengths[name], "recorded_dates": len(pins),
                        "withheld_dates": withheld[name], "status": _assessment(periods),
                        "details": list(details[name]), "details_omitted": len(pins) - len(details[name])}
    return report
