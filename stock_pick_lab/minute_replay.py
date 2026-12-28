"""Historical, source-bound intraday comparisons on independent simulated cash accounts."""

from collections import Counter, defaultdict, deque
from datetime import timedelta
from fractions import Fraction
from hashlib import sha256

from .evidence import _require
from .intraday import _MINUTE, _SCALE, _zone
from .minute_account import _SIZING_WAIT, fee, simulate_day
from .minute_panel import _closing_delay, parse_panel
from .provenance import implementation_pin, require_implementation
from .replay import _wilson
from .validation import _digest, _encode

# Execution delay, minutes kept for liquidation, prior-window requirement.
POLICIES = {
    "immediate": (0, 10, None),
    "delayed": (1, 10, None),
    "reserve": (1, 30, None),
    "coverage": (1, 30, "complete"),
    "cost": (1, 30, "profitable"),
}


def _prior_test(panel, index, stress, mode):
    """Use only prior sessions with the same local opening and window length."""
    if mode is None:
        return None
    zone = _zone(panel.timezone)
    session = panel.sessions[index]
    prior = panel.sessions[max(0, index - 20):index]

    def veto(ticker, execution, price, quantity):
        # Both window policies have a one-minute delay after the sizing print.
        sizing = execution - 1
        decision = session.start + sizing * _MINUTE + timedelta(seconds=10)
        factors = []
        for previous in prior:
            if (previous.start.astimezone(zone).time() != session.start.astimezone(zone).time()
                    or previous.end - previous.start != session.end - session.start):
                continue
            window = previous.rows[ticker][execution:]
            if not window or not window[0].bar.volume:
                continue
            if any(previous.start + j * _MINUTE + timedelta(microseconds=_closing_delay(m.close_us)) > decision
                   for j, m in enumerate(window, execution + 1)):
                continue
            high = max(m.bar.high for m in window if m.bar.volume)
            factors.append(Fraction(high, window[0].bar.open))
        if len(factors) != 20:
            return {"reason": "window_unknown", "sessions": len(factors)}
        mean = sum(factors) / 20
        # The prior highs remain observations. The proposed exit can earn
        # at most the target fixed at this stock's original signal.
        signal = sizing - _SIZING_WAIT
        targets = [row.target for row in session.signals.get(signal, ())
                   if row.ticker == ticker and row.signal == signal]
        _require(len(targets) == 1, "Expected a single matching intraday target")
        assumed = min(int(mean * price), targets[0])
        net = ((assumed - price) * quantity - fee(panel, price, quantity, stress=stress)
               - fee(panel, assumed, quantity, stress=stress, sale=True))
        return {"reason": "cost_veto" if mode == "profitable" and net <= 0 else None,
                "sessions": 20, "mean_high_factor": float(mean), "estimated_sale": assumed,
                "estimated_net": net / _SCALE}

    return veto


class _Training:
    """Read each published sale once from an append-only training account."""

    def __init__(self):
        self.seen = 0
        self.cutoff = None
        self.pending = []
        self.total = defaultdict(Fraction)
        self.counts = Counter()
        self.published = sha256()

    def freeze(self, sales, start):
        # Released labels are cumulative. Rewinding the cutoff would retain
        # later outcomes in the means available to an earlier shortlist.
        _require(self.cutoff is None or self.cutoff < start, "Training cutoffs must increase")
        _require(len(sales) >= self.seen, "Training sale inventory cannot shrink")
        self.cutoff = start
        waiting = self.pending
        waiting.extend(sales[self.seen:])
        self.seen = len(sales)
        self.pending = []
        for sale in waiting:
            if sale.available >= start:
                self.pending.append(sale)
                continue
            self.published.update(_encode(_sale(sale)))
            key = (sale.ticker, sale.pattern)
            self.total[key] += Fraction(sale.net, sale.cost)
            self.counts[key] += 1
        means, cells = {}, []
        for key, n in sorted(self.counts.items()):
            mean = self.total[key] / n
            if n >= 20 and mean > 0:
                means[key] = mean
            cells.append({"ticker": key[0], "pattern": key[1], "sales": n, "mean_net_pct": float(100 * mean),
                          "admitted": key in means})
        return means, {"start_utc": start.isoformat(), "published_sales": self.counts.total(),
                       "published_digest": self.published.hexdigest(), "cells": cells}


def _sale(sale):
    return [sale.ticker, sale.pattern, sale.gross, sale.net, sale.cost, sale.available.isoformat()]


class _Book:
    def __init__(self, capital, limit):
        self.initial = self.cash = self.peak = capital
        self.drawdown = Fraction(0)
        self.closes = 0
        self.last_close = self.worst_date = None
        self.sales = []
        self.events = deque(maxlen=limit)
        self.counts = Counter()
        self.reasons = Counter()
        self.digest = sha256()
        self.halt = None
        self.available = None
        self.active_dates = self.evaluated = self.deferred = 0

    def run(self, panel, index, settings, means=None):
        if self.halt:
            return
        session = panel.sessions[index]
        if self.available and self.available >= session.start:
            self.deferred += 1
            self.digest.update(_encode([session.date, "pending_settlement"]))
            return
        delay, reserve, window = POLICIES[settings["policy"]]
        stress = settings["stress"]
        day = simulate_day(panel, session, self.cash, ranking=settings["ranking"], stress=stress,
                           delay=delay, reserve=reserve, means=means,
                           retry_after_receipt=settings.get("retry_after_receipt", False),
                           veto=_prior_test(panel, index, stress, window))
        self.digest.update(_encode([session.date, self.cash, day.events, [_sale(s) for s in day.sales],
                                    day.cash, day.unresolved]))
        for event in day.events:
            self.counts[event["kind"] + "_" + event["status"]] += 1
            if event["reason"]:
                self.reasons[event["reason"]] += 1
            self.events.append({"date": session.date, **event})
        self.evaluated += 1
        self.active_dates += any(e["kind"] == "buy" and e["status"] == "filled" for e in day.events)
        self.sales.extend(day.sales)
        self.available = day.available
        if day.unresolved:
            self.halt = {"date": session.date, "reason": "open_position", "tickers": day.unresolved}
            return
        _require(self.cash + sum(s.net for s in day.sales) == day.cash, "Unreconciled intraday cash")
        self.cash = day.cash
        self.peak = max(self.peak, self.cash)
        self.closes += 1
        self.last_close = session.date
        loss = Fraction(self.peak - self.cash, self.peak)
        if loss > self.drawdown:
            self.drawdown, self.worst_date = loss, session.date

    def report(self):
        n = len(self.sales)
        wins = sum(s.net > 0 for s in self.sales)
        losses = sum(s.net < 0 for s in self.sales)
        profit = sum(max(s.net, 0) for s in self.sales)
        loss = -sum(min(s.net, 0) for s in self.sales)
        gross = sum(s.gross for s in self.sales)
        net = profit - loss
        return {
            "evaluated_dates": self.evaluated, "pending_cash_dates": self.deferred,
            "entry_dates": self.active_dates, "unresolved": self.halt, "complete": self.halt is None,
            "counts": dict(self.counts), "reasons": dict(self.reasons),
            "completed": n, "wins": wins, "losses": losses, "breakeven": n - wins - losses,
            "rises": sum(s.gross > 0 for s in self.sales),
            "rises_without_profit": sum(s.gross > 0 and s.net <= 0 for s in self.sales),
            "net_win_rate_pct": 100 * wins / n if n else None, "wilson_95_pct": _wilson(wins, n),
            "gross_on_sales": gross / _SCALE, "charges_on_sales": (gross - net) / _SCALE,
            "net_on_sales": net / _SCALE, "expectancy": net / (_SCALE * n) if n else None,
            "profit_factor": profit / loss if loss else None,
            "closing_cash": self.cash / _SCALE if not self.halt else None,
            "return_pct": 100 * net / self.initial if not self.halt else None,
            "closing_drawdown_pct": float(100 * self.drawdown) if not self.halt else None,
            "observed_drawdown": {
                "closes": self.closes, "through": self.last_close, "worst_date": self.worst_date,
                "max_drawdown_pct": float(100 * self.drawdown) if self.closes else None,
            },
            "decision_digest": self.digest.hexdigest(), "last_events": list(self.events),
        }


def _pair(panel, settings, limit):
    training = _Book(panel.capital, 0)
    labels = _Training()
    fixed, learned = (_Book(panel.capital, limit) for _ in range(2))
    folds = []
    means = {}
    first = panel.coverage["training_sessions"]
    for index, session in enumerate(panel.sessions):
        if index >= first:
            fixed.run(panel, index, settings)
            if (index - first) % 20 == 0:
                if training.halt and training.available < session.start:
                    learned.halt = learned.halt or {**training.halt, "reason": "training_halted"}
                else:
                    means, fold = labels.freeze(training.sales, session.start)
                    folds.append({"date": session.date, **fold})
            if not learned.halt:
                learned.run(panel, index, settings, means)
        # A separate continuous account supplies historical labels only after the test decision.
        training.run(panel, index, settings)
    return [
        {**settings, "rule": "fixed", **fixed.report()},
        {**settings, "rule": "learned", "training": training.report(), "folds": len(folds),
         "fold_digest": _digest(folds), "last_fold": folds[-1] if folds else None, **learned.report()},
    ]


def _accounts(panel, policy, limit, retry_after_receipt, *, single=False):
    accounts = []
    for ranking in (("technical",) if single else ("technical", "turnover")):
        for stress in (1, 2):
            settings = {"policy": policy, "ranking": ranking, "stress": stress,
                        "retry_after_receipt": retry_after_receipt}
            accounts.extend(_pair(panel, settings, limit))
    return accounts


def _controls(panel, policy, retry_after_receipt):
    controls = []
    for ticker, item in panel.coverage["listings"].items():
        for matched in (True, False):
            row = {"ticker": ticker, "calendar": "shared" if matched else "individual"}
            if (matched and not item["eligible"]) or item["training_sessions"] < 20 or not item["test_sessions"]:
                row.update(status="insufficient_history", accounts=[])
            else:
                view = panel.individual(ticker, matched=matched)
                row.update(status="replayed", training_sessions=view.coverage["training_sessions"],
                           test_sessions=view.coverage["test_sessions"],
                           accounts=_accounts(view, policy, 0, retry_after_receipt, single=True))
            controls.append(row)
    return controls


def _opportunities(panel):
    exclusions = Counter()
    slots = setups = contested = disagreements = 0
    for session in panel.sessions[panel.coverage["training_sessions"]:]:
        exclusions.update(session.excluded)
        for candidates in session.signals.values():
            slots += 1
            setups += len(candidates)
            if len(candidates) >= 2:
                contested += 1
                first = min(candidates, key=lambda c: (-c.score, c.ticker))
                liquid = min(candidates, key=lambda c: (-c.turnover, c.ticker))
                disagreements += first.ticker != liquid.ticker
    return {"slots": slots, "setups": setups, "excluded": dict(exclusions),
            "contested": contested, "first_choice_disagreements": disagreements}


def replay_intraday(data: dict, *, policy="delayed", controls=False, detail_limit=5, record=None,
                    retry_after_receipt=False):
    """Replay historical minutes and optionally compare every field with a previous report."""
    _require(isinstance(policy, str) and policy in POLICIES, "Unknown intraday policy")
    _require(type(detail_limit) is int and 0 <= detail_limit <= 100, "Choose 0 to 100 minute events")
    _require(type(controls) is bool, "Expected an explicit listing control flag")
    _require(type(retry_after_receipt) is bool, "Expected an explicit exit retry setting")
    if record is not None:
        require_implementation(record)
    panel = parse_panel(data)
    report = {
        "format": 1, "kind": "historical_intraday_replay", "implementation": implementation_pin(),
        "input_id": _digest(data), "policy": policy, "synthetic": panel.synthetic,
        "exchange": panel.exchange, "currency": panel.currency, "timezone": panel.timezone,
        "latest_receipt": panel.latest_receipt.isoformat(), "test_start": panel.test_start,
        "last_date": panel.sessions[-1].date, "coverage": panel.coverage,
        "opportunities": _opportunities(panel), "initial_cash": panel.capital / _SCALE,
        "cost_bps": panel.cost_bps, "fixed_fee": panel.fixed_fee / _SCALE, "cash_return_pct": 0,
        "event_ticks_per_currency_unit": _SCALE, "precommitted_exit_retries": not retry_after_receipt,
        "retry_after_receipt": retry_after_receipt, "target_cap_version": 1,
        "detail_limit": detail_limit, "accounts": _accounts(panel, policy, detail_limit, retry_after_receipt),
        "listing_controls": _controls(panel, policy, retry_after_receipt) if controls else None,
        "trading_authority": False, "verified_execution": False, "verified_accuracy": False,
        "automatic_promotion": False, "benchmark_return_pct": None,
        "limitations": [
            "Historical scenarios on supplied minutes. Neither feed authenticity nor actual fills are established.",
            "The cash comparator earns zero. No aligned market benchmark is supplied.",
            "Opportunity counts precede cash, entry deadlines and ranking. Accounts overlap and cannot be pooled.",
            "Only closed sales enter win rates. Dependence can narrow Wilson intervals. Check halted accounts.",
            "The same-print immediate case and volume cap are hypothetical. Intraminute ordering is unknown.",
            ("Retry openings must strictly follow all receipts through the first rejection, including the purchase."
             if retry_after_receipt else
             "Protective exits and retries are assumed to be standing instructions before any rejection report."),
        ],
    }
    report["replay_id"] = _digest(report)
    if record is not None:
        _require(_encode(record) == _encode(report), "Saved intraday report differs from reconstruction")
    return report
