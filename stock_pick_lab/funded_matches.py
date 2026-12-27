"""Join two funded histories to the frozen forecasts only after replay has finished."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from .evidence import _require
from .horizon_account_metrics import _book_sales, _value
from .peer_metrics import _disposition
from .positive_metrics import PairedSales, _paired
from .sale_labels import _reported

_BOOKS = ("refit", "feedback")
_HALF = Decimal(".5")
_STAGES = ("agreed", "issuer_clear", "reserved", "bought", "completed")
_CHANGES = ("entry_day", "entry", "quantity", "day", "exit", "exit_quantity", "reason", "sale_rise")


def check_offer(row, period):
    """Reject misplaced outcomes or mismatched votes even on a withheld offer."""
    _require("feedback_models" in row and "isolated" in row, "Missing forecast or isolated evidence")
    models = row["feedback_models"]
    _paired(models)
    for name in ("original", *_BOOKS):
        _require(row[name] == ("abstained" if models is None else models[name]["judgment"]),
                 "Forecast and account judgments differ")
    check_isolated(row, period)


def check_isolated(row, period):
    """Reject premature sale receipts, mismatched protection or unsupported proceeds."""
    _require("isolated" in row, "Missing isolated outcome field")
    isolated = row["isolated"]
    if period is None:
        _require(isolated is None, "Premature isolated outcome")
        return
    _require(isinstance(isolated, dict) and isolated.keys() == {"normal", "doubled"},
             "Expected both isolated cost cases")
    for result in isolated.values():
        status, _ = _disposition(result)
        if status != "completed":
            continue
        labels = result.get("sale_labels")
        _require(isinstance(labels, dict) and isinstance(labels.get("economic"), dict)
                 and labels.get("price_rise") is result["sale_rise"]
                 and labels["economic"].get("result") == ("win" if result["win"] else
                                                          "loss" if result["net_pnl"] < 0 else "breakeven")
                 and result.get("entry_day") == str(period[0]) and result.get("day") in map(str, period)
                 and (result["reason"] != "time" or result["day"] == str(period[-1]))
                 and (result.get("initial_stop"), result.get("initial_target")) == tuple(map(float, row["levels"]))
                 and all(type(result.get(k)) is int and result[k] > 0 for k in ("quantity", "exit_quantity")),
                 "Missing or inconsistent isolated sale")
        gross, income, fees = (Fraction(_reported(labels.get(k))) for k in
                               ("gross_price_pnl", "settled_income", "charges"))
        net = Fraction(_reported(labels["economic"].get("net_pnl")))
        _require(gross + income - fees == net and min(fees, income) >= 0
                 and (net > 0) == result["win"] and (gross > 0) == result["sale_rise"]
                 and (net < 0) == (result["net_pnl"] < 0), "Isolated proceeds do not reconcile")


@dataclass(slots=True)
class _Votes:
    direction: int = 0
    calls: int = 0
    hits: int = 0
    profit: int = 0

    def add(self, model, result):
        call = model["sale_rise"] >= _HALF
        self.direction += call == result["sale_rise"]
        self.calls += call
        self.hits += call and result["sale_rise"]
        self.profit += (model["profit"] >= _HALF) == result["win"]

    def report(self, n):
        return {
            "sale_rise": {"correct": self.direction, "accuracy_pct": 100*self.direction/n if n else None,
                          "positive_calls": self.calls, "correct_positive_calls": self.hits,
                          "precision": self.hits/self.calls if self.calls else None},
            "profit": {"correct": self.profit, "accuracy_pct": 100*self.profit/n if n else None},
        }


class _Stage:
    """Count isolated outcomes for one nested set of offers, including unavailable labels."""

    def __init__(self):
        self.counts = dict.fromkeys(("pending", "unfilled", "skipped", "unresolved", "completed"), 0)
        self.rises = self.wins = 0
        self.scored = self.no_rise = 0
        self.votes = {k: _Votes() for k in ("original", *_BOOKS)}

    def add(self, result, models):
        key = result["status"] if result else "pending"
        self.counts[key] += 1
        if key == "completed":
            self.rises += result["sale_rise"]
            self.wins += result["win"]
            if models is not None:
                self.scored += 1
                self.no_rise += not result["sale_rise"]
                for name, votes in self.votes.items():
                    votes.add(models[name], result)

    def report(self):
        n = self.counts["completed"]
        offers = sum(self.counts.values())
        return {"offers": offers, **self.counts, "sale_rises": self.rises, "wins": self.wins,
                "rise_rate_pct": 100*self.rises/n if n else None, "net_win_rate_pct": 100*self.wins/n if n else None,
                "scored": self.scored, "unscored": offers - self.scored, "completed_without_model": n - self.scored,
                "always_no_rise_accuracy_pct": 100*self.no_rise/self.scored if self.scored else None,
                "models": {name: votes.report(self.scored) for name, votes in self.votes.items()}}


class _Matches:
    """Funded minus isolated on the intersection of completed sales, in local currency."""

    def __init__(self):
        self.count = 0
        self.changed = dict.fromkeys((*_CHANGES, "win", "charges"), 0)
        self.isolated = self.funded = self.charges = self.size = Fraction()

    def add(self, sale, isolated):
        if not isolated or isolated["status"] != "completed":
            return
        self.count += 1
        for key in _CHANGES:
            self.changed[key] += sale[key] != isolated[key]
        labels = isolated["sale_labels"]
        old = Fraction(Decimal(labels["economic"]["net_pnl"]))
        fees = Fraction(Decimal(labels["charges"]))
        new = Fraction(sale["net_pnl"])
        charges = Fraction(sale["charges"])
        self.changed["win"] += (new > 0) != (old > 0)
        self.changed["charges"] += fees != charges
        self.isolated += old
        self.funded += new
        self.charges += charges - fees
        # Reprice the share-count change at the isolated gross per initial
        # share. The remainder includes changes in exit timing and income.
        self.size += (old + fees) * (sale["quantity"] - isolated["quantity"]) / isolated["quantity"]

    def report(self):
        net = self.funded - self.isolated
        values = {"isolated_net": self.isolated, "funded_net": self.funded, "net_change": net,
                  "charges_change": self.charges, "gross_size_effect": self.size,
                  "gross_price_and_income_effect": net + self.charges - self.size}
        return {"completed": self.count, "changed": self.changed,
                **{k: _value(v) if self.count else None for k, v in values.items()}}


class _Arm:
    def __init__(self):
        self.stages = {k: _Stage() for k in _STAGES}
        self.statuses, self.refusals = Counter(), Counter()
        self.funded = PairedSales()
        self.matched = _Matches()

    def include(self, row, key, outcome, name, book, sales):
        event = book.trail.get(key)
        models = row["feedback_models"]
        agreed = row["original"] == row[name] == "kept"
        if agreed:
            self.stages["agreed"].add(outcome, models)
        if not event:
            _require(book.halt is not None, "Missing funded decision")
            self.statuses["unreached"] += 1
            return
        status, reason, rank = event
        _require(rank == row["rank"], "Funded rank changed")
        if agreed and reason != "issuer_notice":
            self.stages["issuer_clear"].add(outcome, models)
        if status != "skipped":
            _require(agreed, "Unconfirmed reservation")
            self.stages["reserved"].add(outcome, models)
        if status in ("entry", "completed"):
            self.stages["bought"].add(outcome, models)
        if status in ("skipped", "unfilled"):
            self.refusals[reason] += 1
        elif status in ("reservation", "entry"):
            status = "unresolved" if book.halt else "pending_order" if status == "reservation" else "open"
        else:
            _require(status == "completed" and key in sales, "Missing settled sale")
            self.stages["completed"].add(outcome, models)
            sale = sales[key]
            net = sale["net_pnl"]
            moved = any(models["refit"][k] != models["feedback"][k] for k in ("profit", "sale_rise"))
            self.funded.add(models, "completed", sale["sale_rise"], net > 0, net_pnl=net, adjusted=moved)
            self.matched.add(sale, outcome)
        self.statuses[status] += 1

    def report(self):
        result = {k: stage.report() for k, stage in self.stages.items()}
        funded, matched = self.funded.report(), self.matched.report()
        _require(result["completed"]["offers"] == funded["completed"]
                 and result["completed"]["completed"] == matched["completed"], "Unreconciled matched sales")
        return {**result, "statuses": dict(self.statuses), "refusals": dict(self.refusals),
                "funded": funded, "matched": matched}


class _Sample:
    def __init__(self):
        self.dates = self.abstained = 0
        self.gaps = Counter()
        self.full, self.positive = _Stage(), _Stage()
        self.arms = {k: _Arm() for k in _BOOKS}

    def observe(self, day, rows, gap, cost, books, sales):
        self.dates += 1
        if gap:
            self.gaps[gap] += 1
        for row in rows:
            key = str(day), row["ticker"], row["issuer"]
            outcome = row["isolated"][cost] if row["isolated"] else None
            self.full.add(outcome, row["feedback_models"])
            self.abstained += row["feedback_models"] is None
            if row["original"] == "kept":
                self.positive.add(outcome, row["feedback_models"])
            for name, arm in self.arms.items():
                arm.include(row, key, outcome, name, books[name], sales[name])

    def report(self):
        return {"signal_dates": self.dates, "missing_dates": dict(self.gaps), "abstained": self.abstained,
                "full_pool": self.full.report(), "positive": self.positive.report(),
                **{k: arm.report() for k, arm in self.arms.items()}}


def match_accounts(samples, cost, books, accounts):
    """Report signal-year slices without restarting either account at a year boundary."""
    sales = {k: _book_sales(books[k]) for k in _BOOKS}
    pooled, years = _Sample(), defaultdict(_Sample)
    for day, rows, gap in samples:
        for target in (pooled, years[str(day.year)]):
            target.observe(day, rows, gap, cost, books, sales)
    result = pooled.report()
    for name in _BOOKS:
        matched, actual = result[name], accounts[name]
        _require(matched["reserved"]["offers"] == actual["reserved"]
                 and matched["refusals"] == actual["reasons"]
                 and matched["completed"]["offers"] == len(sales[name]) == actual["sales"]["completed"]
                 and sum(matched["statuses"].values()) == result["full_pool"]["offers"]
                 and result["full_pool"]["offers"] - matched["statuses"].get("unreached", 0) == actual["considered"],
                 "Funded offer counts do not reconcile")
    return {"all": result, "by_signal_year": {year: sample.report() for year, sample in years.items()}}
