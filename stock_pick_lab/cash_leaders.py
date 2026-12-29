"""Freeze first choices before settlement and measure errors on the chosen orders."""

from collections import Counter
from fractions import Fraction

from .cash_metrics import _CONTROLS, _rmse
from .evidence import _require
from .horizon_account_metrics import _value
from .replay import _pct, _wilson
from .validation import _digest, paired_uncertainty

_COSTS = ("normal", "doubled")


def freeze(day, challenger, proposals):
    """Use only the original rank, quantities and exact pre-trade forecasts."""
    inputs, common = [], {}
    for ticker, rank, n, d, normal, doubled in sorted(proposals, key=lambda p: p[0]):
        forecasts = [None if scores is None else {k: str(Fraction(v)) for k, v in scores.items()}
                     for scores in (normal, doubled)]
        inputs.append([ticker, rank, n, d, *forecasts])
        if n and d:
            common[ticker] = rank, normal, doubled
    status = "empty" if not common else "ranked"
    if any(a is None or b is None for _, a, b in common.values()):
        status = "unscored"
    leaders = {}
    if status == "ranked":
        for name in ("direct", challenger):
            floors = {t: min(a[name], b[name]) for t, (_, a, b) in common.items()}
            best = max(floors.values())
            # The sorted insertion order resolves exact ties without rounding Decimal values.
            tied = [ticker for ticker, score in floors.items() if score == best]
            ticker = tied[0]
            leaders[name] = {"ticker": ticker, "rank": common[ticker][0], "floor": _value(best),
                             "positive": best > 0, "ties": len(tied)}
    result = {"status": status, "eligible": len(common), "leaders": leaders}
    return {**result, "selection_id": _digest([str(day), challenger, inputs, result])}


class _Sample:
    def __init__(self, challenger):
        self.models = (*_CONTROLS, challenger)
        self.counts = Counter()
        self.bias, self.squared = Counter(), Counter()
        self.gains = self.losses = Fraction()
        self.lift = self.extra = Fraction()

    def add(self, leader, row, name, pool):
        self.counts.update(["dates", row.status])
        self.counts["outside_top_three"] += row.rank is None
        self.counts["ties"] += leader["ties"] > 1
        if row.cash is None:
            return
        self.counts["wins"] += row.cash > 0
        self.gains += max(0, row.cash)
        self.losses -= min(0, row.cash)
        for model, forecast in row.forecasts.items():
            error = forecast - row.cash
            self.bias[model] += error
            self.squared[model] += error * error
        if pool is not None:
            cash, errors = pool
            self.counts["pool"] += 1
            self.lift += row.cash - cash
            self.extra += row.forecasts[name] - row.cash - errors[name]

    def report(self):
        c = self.counts
        n, wins, dates = c["completed"], c["wins"], c["pool"]
        scored = n + c["unfilled"]
        fields = ("dates", "outside_top_three", "ties", "completed", "unfilled", "unresolved", "wins")
        return {**{key: c[key] for key in fields}, "scored": scored,
                "win_rate_pct": _pct(wins / n) if n else None, "wilson_95_pct": _wilson(wins, n),
                "expectancy": _value((self.gains - self.losses) / n) if n else None,
                "profit_factor": _value(self.gains / self.losses) if self.losses else None,
                "bias": {k: _value(self.bias[k] / scored) if scored else None for k in self.models},
                "rmse": {k: _rmse(self.squared[k], scored) for k in self.models},
                "pool": {"dates": dates, "cash_lift": _value(self.lift / dates) if dates else None,
                         "extra_bias": _value(self.extra / dates) if dates else None}}


def _pool(rows, common, models):
    if len(common) < 2 or any(rows[t].cash is None for t in common):
        return None
    cash = sum(rows[t].cash for t in common) / len(common)
    return cash, {k: sum(rows[t].forecasts[k] for t in common) / len(common) - cash for k in models}


class FirstChoices:
    """Compare standalone positive leaders, with idle cash on nonpositive dates."""

    def __init__(self, challenger):
        self.models = ("direct", challenger)
        self.groups = {m: {cost: {k: _Sample(challenger) for k in ("all", "positive")}
                           for cost in _COSTS} for m in self.models}
        self.ids = []
        self.agreement = 0
        self.differences = {cost: [] for cost in _COSTS}
        self.shared = Counter()

    def add(self, decision, common, normal, doubled):
        self.ids.append(decision["selection_id"])
        leaders = decision["leaders"]
        if not leaders:
            return
        self.agreement += len({v["ticker"] for v in leaders.values()}) == 1
        for cost, rows in zip(_COSTS, (normal, doubled), strict=True):
            pool = _pool(rows, common, self.models)
            offered = []
            for name in self.models:
                group = self.groups[name][cost]
                leader = leaders[name]
                ticker = leader["ticker"]
                group["all"].add(leader, rows[ticker], name, pool)
                if leader["positive"]:
                    group["positive"].add(leader, rows[ticker], name, pool)
                    offered.append(ticker)
                else:
                    offered.append(None)
            a, b = [rows[t].cash if t is not None else Fraction() for t in offered]
            if offered[0] == offered[1]:
                self.shared[cost] += a is None
                delta = Fraction()
            else:
                delta = None if a is None or b is None else b - a
            self.differences[cost].append(delta)

    def _difference(self, cost):
        values = self.differences[cost]
        n = len(values)
        stats = paired_uncertainty([_value(x) if x is not None else None for x in values], [0.] * n)
        return {"matched_dates": n - stats["missing"], "shared_unresolved": self.shared[cost],
                "cash_per_date": _value(sum(values) / n) if n and not stats["missing"] else None,
                "uncertainty": stats}

    def report(self):
        data = {"selection_id": _digest([self.models, self.ids]), "agreement_dates": self.agreement,
                "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
                "by_model": {m: {cost: {k: v.report() for k, v in samples.items()}
                                 for cost, samples in groups.items()} for m, groups in self.groups.items()},
                "difference": {cost: self._difference(cost) for cost in _COSTS}}
        return {**data, "report_id": _digest(data)}


def check_first_choices(row, challenger):
    first = row["first_choices"]
    _require(isinstance(first, dict) and first.get("report_id") ==
             _digest({k: v for k, v in first.items() if k != "report_id"}), "Changed first-choice report")
    dates = row["scored_dates"]
    _require(0 <= first["agreement_dates"] <= dates and set(first["by_model"]) == {"direct", challenger}
             and all(first[k] is False for k in ("verified_accuracy", "automatic_promotion", "trading_authority")),
             "Invalid first-choice report")
    for cost in _COSTS:
        diff = first["difference"][cost]
        _require(diff["shared_unresolved"] <= min(first["agreement_dates"], diff["matched_dates"])
                 and diff["matched_dates"] + diff["uncertainty"]["missing"] == dates == diff["uncertainty"]["dates"],
                 "Inconsistent first-choice pairs")
        for name, groups in first["by_model"].items():
            for key, expected in (("all", dates), ("positive", dates - row[name]["idle_dates"])):
                item = groups[cost][key]
                n = item["scored"]
                _require(item["dates"] == expected == n + item["unresolved"]
                         and n == item["completed"] + item["unfilled"] and item["wins"] <= item["completed"]
                         and item["pool"]["dates"] <= n and item["ties"] <= expected
                         and item["outside_top_three"] <= expected, "Inconsistent first-choice support")
