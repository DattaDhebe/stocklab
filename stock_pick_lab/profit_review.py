"""One optional swing decision using only the information at each scheduled close."""

from collections import Counter, deque
from datetime import date
from fractions import Fraction
from functools import lru_cache
from math import log
from statistics import fmean

from .arithmetic import research_arithmetic
from .economics import _bar_at, _limited, _raw_quote, _sensitivity_bill
from .evidence import Evidence, _require
from .exit_hindsight import opening_history
from .exit_learning import ExitLearning
from .exit_metrics import ExitMetrics
from .horizon_coverage import coverage
from .horizon_metrics import _net_pnl
from .horizon_sale import _money, _Position, _signed, replay_sale
from .market_conditions import _above
from .peer_context import _panel
from .validation import _digest

_COSTS = ("normal", "doubled")
_FEATURES = ("net_to_risk", "close_change", "pullback", "range_location",
             "log_relative_volume", "elapsed_fraction", "majority_above_200")
_METHOD = "first-profitable-swing-close-v1"


def _breadth(evidence):
    histories, _ = _panel(evidence, lookback=200)
    above = sum(_above(values, 200, fmean(values)) for values in histories.values())
    return {"measured": len(histories), "above": above}


def _proceeds(lot, quote):
    """Bill a separate-session liquidation, including actual shares and local quote units."""
    terms = lot.terms
    price = quote * (1 - Fraction(terms.slip))
    value = price * lot.shares * Fraction(terms.scale)
    # Compare the same billed turnover as the original sale label, including
    # at a target whose exact quote has a recurring decimal expansion.
    billed = _money(value)
    fee = Fraction(_sensitivity_bill(terms, "sell", billed).total)
    net = Fraction(billed) - fee + Fraction(lot.paid) - Fraction(lot.buy) - Fraction(lot.buy_fee)
    return price, fee, net


def _mark(lot, bar, step, previous, peak, distance, volume, risk, breadth):
    close, low, high = (Fraction(str(x)) for x in (bar.close, bar.low, bar.high))
    if high == low or not bar.volume:
        return None
    _, fee, net = _proceeds(lot, close)
    if net <= 0:
        return None
    counts = breadth(lot.view.evidence)
    values = None
    if counts["measured"] and risk > 0:
        terms = (net / risk, (close - previous) / distance, (close - peak) / distance,
                 (2 * close - high - low) / (high - low), log(bar.volume / volume),
                 step / 15, int(2 * counts["above"] >= counts["measured"]))
        values = tuple(float(min(3, max(-3, v))) for v in terms)
    return {
        "date": str(bar.date), "decision_utc": lot.view.evidence.cutoff.isoformat(),
        "close": bar.close, "shares": lot.shares, "net_pnl": _signed(net), "sell_fee": _signed(fee),
        "below_prior_peak": close < peak, "breadth": counts, "features": list(values) if values is not None else None,
    }


def _summary(day, reason, net=None, *, quantity=None, price=None):
    return {"date": str(day), "reason": reason, "net_pnl": _signed(net) if net is not None else None,
            "quantity": quantity, "price": price}


def _auction(lot, bar, last, attempts):
    """Once submitted, the full sale stays at the next opening with its original protection."""
    opening = Fraction(str(bar.open))
    price, fee, net = _proceeds(lot, min(opening, lot.target))
    reason = ("locked" if not bar.volume or bar.low == bar.high else
              "volume" if lot.shares > bar.volume // 100 else
              "price_limit" if _limited(lot.view, lot.ticker, bar.date, opening, price) else None)
    attempts.append({"date": str(bar.date), "opening": bar.open, "quantity": lot.shares,
                     "target_cap": float(lot.target), "blocked_by": reason})
    if reason:
        if last or Fraction(str(bar.low)) <= lot.stop:
            return _summary(bar.date, "exit_capacity_or_limit"), None
        return None
    if fee > price * lot.shares * Fraction(lot.terms.scale):
        return _summary(bar.date, "charges_exceed_proceeds"), None
    return _summary(bar.date, "profit_open", net, quantity=lot.shares, price=float(price)), net


def _trial(original, row, signal, period, terms, capital, levels, retry, read, breadth):
    """Replay from dated prefixes. A terminal correction cannot choose a different review."""
    lot = _Position(original, row, signal, period, terms, capital, levels, retry_after_receipt=retry)
    lot.known = original.evidence._source.calendar[signal].decision
    attempt = {"review": None, "attempts": [], "changed": False, "buy": None}
    if terms.bps is None or lot.stop < lot.price * Fraction(9, 10):
        return attempt
    previous, peak = lot.price, None
    distance, volume = lot.price - lot.stop, Fraction(row["volume"])
    last = signal
    for step, day in enumerate(period, 1):
        view = lot.view = read(day)
        ticker = lot.ticker
        bar = _bar_at(view.series.get(ticker, {}), ticker, day)
        if bar is None or view.evidence.issuers.get(ticker) != row["issuer"]:
            attempt.update(gap="unavailable_at_decision", gap_date=str(day))
            break
        if (bar != original.series.get(ticker, {}).get(day)
                or view.price_limits.get(ticker, {}).get(day) != original.price_limits.get(ticker, {}).get(day)):
            attempt["changed"] = True
        if attempt["review"] is not None:
            # After an exit instruction, auctions no longer pass through
            # lot.session. Verify each auction and retry on its own evidence.
            bar, issue = _raw_quote(view, ticker, day)
            if issue:
                attempt.update(gap=issue, gap_date=str(day))
                break
            if problem := lot.adjust(last, day):
                attempt.update(gap=problem["reason"], gap_date=str(day))
                break
            if result := _auction(lot, bar, day == period[-1], attempt["attempts"]):
                attempt["book"], attempt["book_net"] = result
                break
        else:
            # The original stop, cap, retries and time exit always run first.
            result = lot.session(last, day, step == 1, day == period[-1])
            if lot.buy:
                attempt["buy"] = Fraction(lot.buy)
            if result:
                if result["status"] == "unresolved":
                    attempt.update(gap=result["reason"], gap_date=str(day))
                break
            if lot.result["target_trigger_day"] is not None:
                break
            if step == 1:
                risk = -_proceeds(lot, lot.stop)[2]
            # Transform the price history and signal volume to today's share basis.
            adjustments = lot.result["adjustments"]
            if adjustments and adjustments[-1]["date"] == str(day):
                event = adjustments[-1]
                if event["kind"] == "split":
                    ratio = Fraction(event["numerator"], event["denominator"])
                    previous /= ratio
                    distance /= ratio
                    volume *= ratio
                    if peak is not None:
                        peak /= ratio
                else:
                    previous -= Fraction(str(event["amount"]))
                    if peak is not None:
                        peak -= Fraction(str(event["amount"]))
            close = Fraction(str(bar.close))
            peak = close if peak is None else max(peak, close)
            attempt["review"] = _mark(lot, bar, step, previous, peak, distance, volume, risk, breadth)
            previous = close
        last = day
    return attempt


def _compare(trial, control, complete, fit, accepted):
    mark, attempts = trial["review"], trial["attempts"]
    hold_net = book_net = prediction = prior = None
    early = False
    reason = ("changed_observation" if trial["changed"] else
              "incomplete_path" if not complete else trial.get("gap"))
    if control["status"] == "completed" and not reason:
        hold_net = Fraction(_net_pnl(control))
    hold = _summary(control["day"], reason or control["reason"], hold_net,
                    quantity=control["exit_quantity"], price=control["exit"])
    training = None
    if mark:
        status = "reviewed"
        features = tuple(mark["features"]) if mark["features"] is not None else None
        if features is not None:
            prediction = fit.predict(features)
            prior = fit.prior
        book = trial.get("book") or _summary(trial["gap_date"], trial["gap"])
        book_net = trial.get("book_net")
        early = book_net is not None and book["date"] < hold["date"]
        delta = None
        if features is not None and book_net is not None and hold_net is not None:
            delta = _signed((book_net - hold_net) / trial["buy"])
        training = features, delta
    else:
        book, book_net = hold.copy(), hold_net
        status = ("unresolved" if reason else "no_review" if hold_net is not None else control["status"])
    record = {"annual_positive": accepted, "status": status, "hold_net": hold_net, "book_net": book_net,
              "buy": trial["buy"], "prediction": prediction, "prior": prior, "early": early,
              "below_prior_peak": bool(mark and mark["below_prior_peak"]),
              "missing_features": bool(mark and mark["features"] is None)}
    detail = {"status": status, "review": mark, "hold": hold, "book": book, "attempts": attempts,
              "buy": float(trial["buy"]) if trial["buy"] else None, "prediction": prediction, "prior": prior,
              "early": early, "learned_action": "book" if prediction is not None and prediction > 0 else "hold"}
    return record, detail, training


def _covered(comparison, period, years):
    annual = comparison["by_signal_year"]
    return not comparison[period]["annual_positive"]["incomplete_dates"] and all(
        annual.get(str(year), {}).get("annual_positive", {}).get("paired") for year in years)


def _verdict(reports, first):
    normal, doubled = (reports[k]["comparison"] for k in _COSTS)
    results = {}
    for key, years in (("main", range(first + 1, first + 4)), ("follow_up", (first + 4,))):
        checks = dict(normal[key]["annual_positive"]["checks"])
        stress_complete = _covered(doubled, key, years)
        advantage = doubled[key]["annual_positive"]["checks"]["higher_than_hold"]
        # A partial sample can expose a failure but cannot establish an advantage.
        checks["higher_than_hold_doubled"] = None if advantage is True and not stress_complete else advantage
        checks["year_coverage"] = True if stress_complete and _covered(normal, key, years) else None
        results[key] = checks
    scores = [item for group in results.values() for item in group.values()]
    failed, unknown = scores.count(False), scores.count(None)
    return {"status": "failed" if failed else "insufficient_evidence" if unknown else "met_in_sample",
            "checks": results, "failed": failed, "unknown": unknown, "passed": scores.count(True)}


class ProfitReview:
    """Separate diagnostics for a fixed offer list. Never supply labels to the original model."""

    def __init__(self, first_year, limit, *, retry=False, release_before=None):
        self.first = first_year
        self.retry = retry
        self.fits = {name: ExitLearning() for name in _COSTS}
        self.metrics = {name: ExitMetrics(first_year) for name in _COSTS}
        self._before = release_before
        if release_before is not None:
            self._separate = {group: {k: ExitMetrics(first_year) for k in _COSTS} for group in ("released", "later")}
        self.details = deque(maxlen=limit)
        self.digests = []
        self.reasons = {name: Counter() for name in _COSTS}
        self._source = None
        self._day = self._terminal = None
        # Bind caches to one study. Overlapping windows reuse a venue decision.
        self._read = lru_cache(maxsize=15)(self._prefix)
        self._breadth = lru_cache(maxsize=15)(_breadth)

    def _prefix(self, day):
        return Evidence(self._source, day, None).market()

    def begin(self, day):
        _require(self._day is None and type(day) is date, "Finish each profit review signal date")
        self._day = day
        self._terminal = None
        self.rows = {name: [] for name in _COSTS}
        self.pairs = {name: [] for name in _COSTS}
        for model in self.fits.values():
            model.begin(day)

    @research_arithmetic()
    def include(self, view, row, period, terms, capital, levels, rank, accepted, original):
        signal = self._day
        _require(signal is not None and len(period) == 15 and view.as_of == period[-1]
                 and view.evidence.cutoff == view.evidence.standard_decision
                 and (self._terminal is None or self._terminal == period[-1])
                 and type(rank) is int and rank == len(self.rows["normal"]) + 1 <= 3
                 and type(accepted) is bool, "Expected the same original swing signal, rank and terminal")
        self._terminal = period[-1]
        if self._source is None:
            self._source = view.evidence._source
        _require(view.evidence._source is self._source, "Changed profit review source")
        complete = coverage(view, row, signal, period)["complete"]
        detail = {"signal_date": str(signal), "end_date": str(period[-1]), "ticker": row["ticker"],
                  "issuer": row["issuer"], "rank": rank, "annual_positive": accepted, "complete_path": complete}
        for multiplier, name in enumerate(_COSTS, 1):
            model = terms[name]
            control = replay_sale(view, row, signal, period, model, capital, levels,
                                  retry_after_receipt=self.retry)
            _require(model.multiple == multiplier and _digest(control) == _digest(original[name]),
                     "Profit review requires the original sale under the same costs")
            trial = _trial(view, row, signal, period, model, capital, levels, self.retry, self._read, self._breadth)
            values, report, pair = _compare(trial, control, complete, self.fits[name], accepted)
            # Only count past opening opportunities after freezing the actual decision.
            if values["hold_net"] is not None and values["hold_net"] <= 0:
                past = opening_history(view, row, signal, period, model, capital, levels, control)
                report["hindsight"] = values["hindsight"] = {**past, "stopped": control["reason"] == "stop"}
            detail[name] = report
            self.rows[name].append(values)
            if pair is not None:
                self.pairs[name].append(pair)
            self.reasons[name][report["hold"]["reason"]] += 1
        self.digests.append(_digest(detail))
        self.details.append(detail)

    def finish(self, terminal):
        _require(self._day is not None and (self._terminal is None or terminal == self._terminal),
                 "Missing original profit review terminal")
        for name in _COSTS:
            self.metrics[name].add(self._day, self.rows[name])
            if self._before is not None and (terminal < self._before or self._day >= self._before):
                group = "released" if terminal < self._before else "later"
                self._separate[group][name].add(self._day, self.rows[name])
            self.fits[name].observe(terminal, self.pairs[name])
        self._day = None

    def release_scores(self):
        """Reuse frozen decisions and outcomes without restarting annual training at the split."""
        _require(self._before is not None and self._day is None, "Complete the scheduled release study")
        return {group: {k: sample.report()["all"] for k, sample in costs.items()}
                for group, costs in self._separate.items()}

    def report(self):
        _require(self._day is None, "Complete all exit comparisons first")
        self._read.cache_clear()
        self._breadth.cache_clear()
        costs = {name: {"training": self.fits[name].report(), "comparison": self.metrics[name].report(),
                        "control_reasons": dict(self.reasons[name])} for name in _COSTS}
        return {
            "method": _METHOD, "horizon_sessions": 15, "first_signal_year": self.first,
            "main_years": list(range(self.first + 1, self.first + 4)), "follow_up_year": self.first + 4,
            "feature_order": list(_FEATURES), "costs": costs, "verdict": _verdict(costs, self.first),
            "details": list(self.details), "details_omitted": len(self.digests) - len(self.details),
            "detail_digest": _digest(self.digests), "verified_accuracy": False, "verified_forward": False,
            "automatic_promotion": False, "trading_authority": False,
            "limitations": [
                "Separate 15-session simulations on the original ranks, with a fresh budget per offer.",
                "A profitable mark schedules a later opening. A gap, capacity or price limit can erase the gain.",
                "Only complete pairs contribute. An unavailable fit keeps the original protection.",
                "Opening opportunities in hindsight never choose the exit or supply training features.",
                "Daily bars cannot verify auction liquidity. Overlapping windows can share price movements.",
                "Even a passing historical comparison needs a separate funded study and independent evidence.",
            ],
        }
