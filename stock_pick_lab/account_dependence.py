"""Sensitivity of the spaced account to a single issuer or a calendar quarter."""

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from itertools import islice

from .economics import _cash_arithmetic
from .evidence import _require
from .horizon_account import Account
from .omission_metrics import effect, quarter, summarize
from .sale_labels import _plain
from .scenario_overlap import overlap
from .validation import _digest

# Keep the account independent of later outcomes, alternative estimates and training state.
_FIELDS = ("ticker", "issuer", "rank", "status", "volume", "close", "lot_size", "stop", "target",
           "levels", "sector", "sector_review", "original", "spaced", "expected_gross")
_BATCH = 32


def _quarters(first, last):
    start = first.year * 4 + (first.month - 1) // 3
    end = last.year * 4 + (last.month - 1) // 3
    return [quarter(date(i // 4, i % 4 * 3 + 1, 1)) for i in range(start, end + 1)]


def _inputs(offers, scheduled):
    return {name: {i: tuple({k: row[k] for k in _FIELDS if k in row} for row in rows)
                   for i, rows in batch.items() if i in scheduled and rows is not None}
            for name, batch in offers.items()}


@dataclass(frozen=True)
class _Omit:
    kind: str
    key: str

    def __call__(self, day, row):
        key = row["issuer"] if self.kind == "issuer" else quarter(day)
        return "omitted_" + self.kind if key == self.key else None


def _book(pair, omission):
    base = pair.books["spaced"]
    return Account(base.initial, base.terms, "rank", base.adverse, base.notices, "spaced",
                   pair.detail if omission is None else 0, track=True, order_review=True, omission=omission)


def _match(pair, copy):
    control = pair.books["spaced"]
    _require(copy.report(pair.due, None) == control.report(pair.due, None)
             and copy.order_report() == control.order_report() and copy.sales == control.sales
             and copy.trail == control.trail and copy.price_returns == control.price_returns
             and copy.drawdown == control.drawdown and copy.cash == control.cash,
             "Account control did not reproduce the original valuations, proposals and sales")


def _range(results, limit):
    return {**summarize(results), "digest": _digest(results), "details": results[:limit],
            "details_omitted": max(0, len(results) - limit)}


class Dependence:
    """Replay the same signal inputs and daily decisions, changing only which offers are withheld."""

    def __init__(self, market, days, offers, schedule, notices, detail):
        self.market, self.days, self.limit = market, days, detail
        self.offers, self.schedule = offers, frozenset(schedule)
        self.rows = _inputs(offers, self.schedule)
        self.input_id = market.evidence.input_id
        # Prices in the manifest, precise protection levels and the unchanged
        # annual estimates all matter, even for a stock that was never bought.
        self.notices = notices
        self.fingerprint = self._fingerprint(self.rows)

    def _fingerprint(self, rows):
        data = [self.input_id, list(map(str, self.days)), sorted(self.schedule), self.notices, rows]
        return sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False,
                                 default=str).encode()).hexdigest()

    def _check(self):
        current = self.market.reproject()
        _require(current.evidence.input_id == self.input_id
                 and tuple(current.evidence._source.calendar)[:len(self.days)] == self.days
                 and self._fingerprint(_inputs(self.offers, self.schedule)) == self.fingerprint,
                 "Changed forecasts, calendar or market during account dependence review")
        return current

    def _replay(self, jobs):
        # Bound the number of active account histories. Share a fresh decision
        # projection and its returns only among books using that exact close.
        pending = iter(jobs)
        while batch := list(islice(pending, _BATCH)):
            market = self._check()
            active = [(p, _book(p, omit)) for p, omit in batch]
            for i in range(min(p.first for p, _ in active), max(p.end for p, _ in active) + 1):
                view = market.at(i).market(market.min_turnover, selector=market.selector)
                cache = {}
                for pair, book in active:
                    if not pair.first <= i <= pair.end:
                        continue
                    book.close(view)
                    if i in pair.indexes:
                        rows = self.rows[pair.settings["horizon"]][i]
                        period = self.days[i + 1:i + 1 + pair.length]
                        book.reserve(view, [row.copy() for row in rows], period, cache)
            for (_, omission), (pair, book) in zip(batch, active, strict=True):
                yield pair, omission, book

    def _jobs(self, pairs):
        for pair in pairs:
            if pair.settings["stop"] != "standard" or pair.settings["review"] == "second_close":
                continue
            account = pair.books["spaced"]
            batches = self.rows[pair.settings["horizon"]]
            issuers = {row["issuer"] for i in pair.indexes for row in batches[i]
                       if not account.veto(row, self.days[i])}
            for name in sorted(issuers):
                yield pair, _Omit("issuer", name)
            for key in _quarters(self.days[pair.first], self.days[max(pair.indexes)]):
                yield pair, _Omit("quarter", key)

    @_cash_arithmetic()
    def _summary(self, pair, cases):
        book = pair.books["spaced"]
        return {
            "review": pair.settings["review"], "control_net": _plain(book.cash - book.initial),
            "control_ledger_id": book._digest.hexdigest(), "control_drawdown_pct": float(book.drawdown * 100),
            "control_sales": book.report(pair.due, None)["sales"],
            "issuers": _range(cases["issuer"], self.limit), "quarters": _range(cases["quarter"], self.limit),
        }

    def review(self, pairs):
        """Preserve all repeated settings. Only compare omissions after every control has settled."""
        self._check()
        grouped = defaultdict(list)
        for pair in pairs:
            grouped[pair.settings["cohort"], pair.settings["horizon"]].append(pair)
        groups = {k: {"cohort": k[0], "horizon": k[1], "overlap": overlap(v), "normal": None, "doubled": None}
                  for k, v in grouped.items()}
        report = {
            "policy": "spaced-account-dependence-v1", "account": "spaced", "allocation": "rank",
            "status": "incomplete", "inputs": self.fingerprint, "controls_verified": 0, "omission_accounts": 0,
            "groups": list(groups.values()), "blocked_by": [], "verified_accuracy": False,
            "automatic_promotion": False, "trading_authority": False,
            "limitations": [
                "Historical sensitivity only. Overlapping scenarios and omission runs supply no new test sample.",
                "Omit confirmed offers before sizing. Keep exits, signal order and all training observations.",
                ("Each primary account uses standard stops, the original return estimate and the first review "
                 "when notices are supplied. Missing notices do not establish a clear news history."),
            ],
        }
        blocked = report["blocked_by"]
        if any(not g["overlap"]["complete"] for g in groups.values()):
            blocked.append("incomplete_control")
        if any(p.books["spaced"].terms.bps is None for p in pairs):
            blocked.append("costs_unknown")
        if not blocked:
            for pair, _, replica in self._replay((p, None) for p in pairs):
                _match(pair, replica)
                report["controls_verified"] += 1
            results = defaultdict(lambda: defaultdict(list))
            for pair, omission, trial in self._replay(self._jobs(pairs)):
                report["omission_accounts"] += 1
                outcome = trial.report(pair.due, None)
                settings = pair.settings
                if not outcome["complete"]:
                    blocked.append("incomplete_omission")
                    report["interrupted"] = {**settings, "kind": omission.kind,
                                             "omitted": omission.key, "halt": trial.halt}
                    break
                kwargs = {"issuer" if omission.kind == "issuer" else "quarter_id": omission.key}
                row = effect(pair.books["spaced"], trial, **kwargs)
                row["ledger_id"] = outcome["ledger_id"]
                row["order_digest"] = trial.order_report()["digest"]
                results[pair][omission.kind].append(row)
            if not blocked:
                for pair, cases in results.items():
                    s = pair.settings
                    groups[s["cohort"], s["horizon"]][s["costs"]] = self._summary(pair, cases)
                _require(all(g["normal"] and g["doubled"] for g in groups.values()),
                         "Expected matched costs for every account dependence comparison")
                report["status"] = "complete"
        self._check()
        # Include all trials in the digest independently of preview length.
        identity = [{**{k: g[k] for k in ("cohort", "horizon", "overlap")},
                     **{cost: [g[cost][k]["digest"] for k in ("issuers", "quarters")] if g[cost] else None
                        for cost in ("normal", "doubled")}} for g in groups.values()]
        report["digest"] = _digest({**report, "groups": identity})
        return report
