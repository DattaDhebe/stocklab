"""Order positive positional forecasts using only previously available issuer histories."""

from collections import Counter, deque
from decimal import Decimal
from fractions import Fraction

from .arithmetic import research_arithmetic
from .cash_fit import Ridge
from .cash_metrics import check_cash_fields
from .cash_reservations import Offer
from .evidence import _require
from .horizon_account_metrics import _value
from .replay import _wilson
from .validation import _digest, paired_uncertainty

_RULES = ("largest", "fresh", "relative", "history")
_FEES = ("normal", "doubled")
_HORIZON = 90


class _Corrections:
    """Fit differences between candidates, not the return of the market on their common date."""

    def __init__(self, width):
        self.models = {"relative": Ridge(width, intercept=False), "history": Ridge(width + 1, intercept=False)}
        self.pending = deque()
        self.missing = 0
        self.last_due = None
        self.signs = set()

    def begin(self, day):
        cutoff = day.replace(month=1, day=1)
        while self.pending and self.pending[0][0] < cutoff:
            due, signal, observations = self.pending.popleft()
            if observations is None:
                self.missing += 1
                continue
            self.last_due = due
            means = [sum(column) / len(column) for column in zip(*observations, strict=True)]
            rows = []
            for original in observations:
                *x, error = [v - m for v, m in zip(original, means, strict=True)]
                if error:
                    self.signs.add(error > 0)
                rows.append((tuple(x), error))
            self.models["relative"].add(signal, [(x[:-1], y) for x, y in rows])
            self.models["history"].add(signal, rows)
        support = self.models["history"].support()
        ready = support["sufficient"] and len(self.signs) == 2
        slopes = {k: list(map(str, fit.solve()[1:])) for k, fit in self.models.items()} if ready else None
        return {**support, "ready": ready, "cutoff": str(cutoff), "unresolved_dates": self.missing,
                "last_due": str(self.last_due) if self.last_due else None,
                "fit_id": _digest([str(cutoff), support, slopes]) if ready else None}

    def stage(self, signal, due, candidates, labels):
        observations = []
        for ticker, (offer, features) in candidates.items():
            amounts = [labels[k][ticker][1] for k in _FEES]
            if None in amounts:
                observations = None
                break
            observations.append((*features, min(amounts) - min(offer.forecasts)))
        self.pending.append((due, signal, observations))

    def choose(self, candidates, prior, ready):
        if not candidates:
            return dict.fromkeys(_RULES)
        floors = {t: pair[0].floor for t, pair in candidates.items()}
        largest = min(floors, key=lambda t: (-floors[t], t))
        if len(candidates) == 1:
            return dict.fromkeys(_RULES, largest)
        if not ready:
            return {}
        selected = {"largest": largest, "fresh": min(floors, key=lambda t: (prior[t], -floors[t], t))}
        for name, fit in self.models.items():
            # Subtracting the same date mean shifts all scores equally. Keep
            # the original conservative cash estimates for order sizing.
            scores = {t: floors[t] + Fraction(fit.predict(x if name == "history" else x[:-1]))
                      for t, (_, x) in candidates.items()}
            selected[name] = min(scores, key=lambda t: (-scores[t], -floors[t], t))
        return selected


def _labels(orders):
    result = {}
    for cost in _FEES:
        rows = result[cost] = {}
        for order in orders[cost]:
            check_cash_fields(order, compact=True)
            ticker, status, net = (order[k] for k in ("ticker", "status", "net"))
            _require(ticker not in rows and (status == "completed" and isinstance(net, Decimal) and net.is_finite()
                     or status in {"unallocated", "pending", "unresolved", "unfilled"} and net is None),
                     "Inconsistent positional outcome")
            rows[ticker] = (status, Decimal(0) if status == "unfilled" else net)
    return result


def _sales(events):
    counts = Counter()
    amount = Fraction()
    for state, value, repeated in events:
        counts["repeats"] += repeated
        counts[state if value is not None else "unknown"] += 1
        if value is not None:
            counts["wins"] += value > 0
            amount += Fraction(value)
    n, wins = counts["completed"], counts["wins"]
    return {"selected": len(events), **{k: counts[k] for k in ("completed", "unfilled", "unknown", "wins", "repeats")},
            "win_rate_pct": 100 * wins / n if n else None, "wilson_95_pct": _wilson(wins, n),
            "net_on_known": _value(amount) if n + counts["unfilled"] else None}


def _pairs(differences):
    known = [x for x in differences if x is not None]
    unknown = len(differences) - len(known)
    amount = sum(known)
    net = _value(amount) if known else None
    better = sum(x > 0 for x in known)
    worse = sum(x < 0 for x in known)
    series = [_value(x) if x is not None else None for x in differences]
    return {"different": len(differences), "better": better, "worse": worse,
            "tied": len(known) - better - worse, "unknown": unknown,
            "net_difference": net, "complete_difference": None if unknown else net,
            "without_best_date": _value(amount - max(known)) if known else None,
            "more_wins_if_unknown_loses": better > worse + unknown if differences else None,
            "paired": paired_uncertainty(series, [0.] * len(series)) if len(series) <= 10000 else None}


class _Period:
    def __init__(self):
        self.counts = Counter()
        self.sales = {k: {name: [] for name in _RULES} for k in _FEES}
        self.pairs = {k: {name: [] for name in _RULES[:-1]} for k in _FEES}

    def observe(self, detail, labels):
        self.counts["scheduled"] += 1
        self.counts[detail["status"]] += 1
        if detail["status"] != "comparison":
            return
        self.counts["competing"] += detail["qualifiers"] > 1
        self.counts["qualifiers"] += detail["qualifiers"]
        self.counts["repeats"] += detail["repeats"]
        chosen = detail["chosen"]
        for cost in _FEES:
            for name, ticker in chosen.items():
                if ticker:
                    self.sales[cost][name].append((*labels[cost][ticker], detail["prior_counts"][ticker] > 0))
            for name, pairs in self.pairs[cost].items():
                if chosen[name] != chosen["history"]:
                    after = labels[cost][chosen["history"]][1]
                    before = labels[cost][chosen[name]][1]
                    pairs.append(None if after is None or before is None else Fraction(after) - Fraction(before))

    def report(self):
        keys = ("scheduled", "comparison", "competing", "missing", "warmup", "unscored", "outside_calendar")
        return {**{k + "_dates": self.counts[k] for k in keys},
                "qualifiers": self.counts["qualifiers"], "repeats": self.counts["repeats"],
                "costs": {k: {"rules": {n: _sales(v) for n, v in self.sales[k].items()},
                              "comparisons": {n: _pairs(v) for n, v in self.pairs[k].items()}} for k in _FEES}}


class QualificationStudy:
    """One draw per venue session. Count the full eligible population before observing outcomes."""

    def __init__(self, challenger, days, start, split, limit):
        self.days, self.start, self.split, self.limit = days, start, split, limit
        self.challenger = challenger
        self.fit = _Corrections(13 if challenger == "participation" else 12)
        self.first = self.last = self.active = self.gap = None
        self.history, self.counts = deque(), Counter()
        self.sections = {k: _Period() for k in ("released", "withheld", "later")}
        self.schedule, self.receipts = {}, []

    def _advance(self, i):
        _require(self.active is None and (self.last is None or self.last < i) and 0 <= i < len(self.days),
                 "Unfinished or out-of-order positional date")
        self.last = i
        if self.first is None:
            self.first = i
        while self.history and self.history[0][0] < i - _HORIZON:
            _, expired = self.history.popleft()
            self.counts.subtract(expired)
            for issuer in expired:
                if not self.counts[issuer]:
                    del self.counts[issuer]
        return i >= self.first + _HORIZON and (self.gap is None or i - self.gap > _HORIZON)

    def missing(self, i):
        self._advance(i)
        self.gap = i
        self._record(i, {"status": "missing", "date": str(self.days[i])}, {}, {})

    @research_arithmetic()
    def freeze(self, i, proposals, decision):
        complete = self._advance(i)
        support = self.fit.begin(self.days[i])
        prior, candidates = {}, {}
        available = decision["status"] != "unscored"
        if available:
            for row, _, sizes, inputs, _, estimates, _ in proposals:
                ticker, issuer = row["ticker"], row["issuer"]
                quantities = tuple(sizes[k]["quantity"] for k in _FEES)
                if not all(quantities):
                    continue
                amounts = tuple(estimates[k][self.challenger] for k in _FEES)
                if min(amounts) <= 0:
                    continue
                prior[ticker] = self.counts[issuer]
                x = inputs["doubled"]
                values = x.augmented if self.challenger == "participation" else x.direct
                offer = Offer("positional", dict(row, rank=1, cash="kept"), quantities, amounts)
                candidates[ticker] = offer, (*values, Decimal(1 + prior[ticker]).ln())
            issuers = {p.row["issuer"] for p, _ in candidates.values()}
            _require(len(issuers) == len(candidates), "Duplicate qualifying issuer")
            self.history.append((i, issuers))
            self.counts.update(issuers)
        else:
            self.gap = i
        chosen = self.fit.choose(candidates, prior, support["ready"]) if complete and available else {}
        status = ("outside_calendar" if i + _HORIZON >= len(self.days) else "unscored" if not available
                  else "warmup" if not complete else "comparison" if chosen else "unscored")
        if status != "comparison":
            chosen = {}
        if chosen and candidates:
            _require(chosen["largest"] == decision["leaders"][self.challenger]["ticker"],
                     "Changed positional leader")
        detail = {"date": str(self.days[i]), "status": status, "support": support, "chosen": chosen,
                  "qualifiers": len(candidates), "repeats": sum(n > 0 for n in prior.values()),
                  "prior_counts": prior if complete and available else {}, "selection_id": decision["selection_id"]}
        self.active = (i, candidates, detail, complete and available)
        return detail

    @research_arithmetic()
    def settle(self, i, orders):
        _require(self.active is not None and self.active[0] == i, "Missing frozen positional offers")
        _, candidates, detail, complete = self.active
        labels = _labels(orders)
        _require(all(t in rows and rows[t][0] != "unallocated" for t in candidates for rows in labels.values()),
                 "Missing positional label")
        if complete and len(candidates) > 1 and i + _HORIZON < len(self.days):
            self.fit.stage(self.days[i], self.days[i + _HORIZON], candidates, labels)
        picks = {k: candidates[t][0] if t else None for k, t in detail["chosen"].items()}
        self._record(i, detail, picks, labels)
        self.active = None

    def _record(self, i, detail, picks, labels):
        self.receipts.append(_digest(detail))
        if self.days[i] < self.start:
            return
        period = ("later" if self.days[i] >= self.split else
                  "released" if i + _HORIZON < len(self.days) and self.days[i + _HORIZON] < self.split else "withheld")
        self.sections[period].observe(detail, labels)
        # Do not retain the entire population in the response. The receipt binds it.
        brief = dict(detail, prior_counts={p.row["ticker"]: detail["prior_counts"][p.row["ticker"]]
                                           for p in picks.values() if p})
        self.schedule[i] = detail["status"], picks, brief

    def periods(self):
        return {name: v.report() for name, v in self.sections.items()}

    def finish(self, market, terms, capital, review_id, study_id, funding, panel_synthetic):
        from .qualification_accounts import accounts
        _require(self.active is None, "Unsettled positional offers")
        funded, notices = accounts(self, market, terms, capital, funding)
        context = market.context()
        result = {"kind": "qualification_history", "method": "issuer-frequency-v1",
                  "challenger": self.challenger, "cash_review_id": review_id, "study_id": study_id,
                  "context": context, "currency": market.evidence.currency, "initial_capital": float(capital),
                  "cash_from": str(self.start), "release_before": str(self.split), "lookback": _HORIZON,
                  "synthetic": context["data_kind"] == "synthetic_or_mixed" or panel_synthetic,
                  "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
                  "selection_id": _digest(self.receipts), "periods": self.periods(), "funded": funded, **notices,
                  "limitations": [
                      "Earlier issuer qualifications include stocks never selected. They are not trade counts.",
                      "Only comparison dates have four decisions. Unpriced differences remain unknown.",
                      "Paired intervals use changed dates. Standalone orders can overlap and reuse capital.",
                      "Only funded accounts measure returns. An interrupted common close is not a sale.",
                      "Historical corrections do not change the recorded policy or verify future accuracy.",
                  ]}
        result["review_id"], result["details_id"] = _identifiers(result)
        return result


def _identifiers(data):
    windows = {n: {k: v for k, v in row.items() if k != "last_decisions"} for n, row in data["funded"].items()}
    fields = {k: v for k, v in data.items() if k not in ("funded", "review_id", "details_id")}
    return _digest([fields, windows]), _digest({n: w["last_decisions"] for n, w in data["funded"].items()})


def checked_history(report):
    data = report.get("qualification_history")
    _require(isinstance(data, dict) and data.get("kind") == "qualification_history"
             and data.get("method") == "issuer-frequency-v1"
             and isinstance(data.get("context"), dict) and data["context"] == report.get("context")
             and all(isinstance(data.get(k), str) and data[k] for k in
                     ("study_id", "cash_review_id", "selection_id", "review_id", "details_id"))
             and data.get("study_id") == report.get("study_id")
             and data.get("challenger") in ("two_stage", "participation")
             and isinstance(report.get(data["challenger"] + "_cash"), dict)
             and data["cash_review_id"] == report[data["challenger"] + "_cash"].get("review_id")
             and type(data.get("synthetic")) is bool and data.get("lookback") == _HORIZON
             and isinstance(data.get("funded"), dict) and set(data["funded"]) == {"continuous", "restart"}
             and all(isinstance(w, dict) and isinstance(w.get("last_decisions"), list)
                     for w in data["funded"].values())
             and all(data.get(k) is False for k in ("verified_accuracy", "automatic_promotion", "trading_authority"))
             and (data.get("review_id"), data.get("details_id")) == _identifiers(data),
             "Changed qualification history")
    return data
