"""Compare explainable research views at two original decision times."""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal
from fractions import Fraction
from math import inf, isfinite, nextafter
from sys import float_info
from typing import Literal, get_args

from .arithmetic import research_arithmetic
from .coverage import _DECISION_GAPS, decision_gap
from .economics import _terms
from .entry_review import filter_entries, review_entries
from .evidence import EvidenceMarket, _clock, _require, _series
from .feedback_picks import FEEDBACK_FILTERS, FeedbackFilter, FeedbackIndex
from .forecast_calendar import forecast_calendar, window_digest
from .history import ForecastHistory
from .levels import _levels
from .pick_affordability import requested_slots, select_affordable
from .provenance import implementation_pin
from .quantity_picks import QuantityIndex, prepare_indexes
from .research import (
    Market,
    _range_bounds,
    _scaled_ticks,
    stop_distance,
    trend_relation,
)
from .rsi_momentum import feature as rsi_feature
from .snapshot import _snapshot_view
from .updates import disclosure_updates

BASES = ("combined", "technical", "reports", "forecast")
DIRECTIONS = ("any", "rise", "fall", "non_rise", "mixed", "unavailable")
CHANGES = ("any", "new", "improved", "weakened", "unchanged", "lost", "unavailable")
UPDATES = ("any", "filing", "news", "either")
RESULTS = ("any", "win", "loss", "breakeven", "unfilled", "unresolved", "skipped", "non_call", "unavailable")
ACCURACIES = ("any", "correct", "incorrect", "unknown")
CallFilter = Literal["any", "called", "added", "retained", "removed"]
CALL_FILTERS = get_args(CallFilter)
RsiTrend = Literal["any", "rising", "fading", "unchanged", "flat", "unavailable"]
RSI_TRENDS = get_args(RsiTrend)
ProfitFilter = Literal["any", "above_prior", "at_or_below_prior", "abstained", "kept", "removed",
                       "joint_kept", "joint_removed"]
PROFIT_FILTERS = get_args(ProfitFilter)
PriorResult = Literal["any", "win", "loss", "breakeven", "unfilled", "unresolved", "skipped", "non_call", "unavailable"]
PriorAccuracy = Literal["any", "correct", "incorrect", "unknown"]
Horizon = Literal["any", "swing", "positional"]
HorizonFilter = Literal["any", "kept", "removed", "abstained", "profit_above_sale_rise",
                        "below_prior", "at_prior", "below_half", "disagree"]
HORIZON_CHOICES = get_args(Horizon)
HORIZON_FILTERS = get_args(HorizonFilter)
SectorReview = Literal["any", "current", "pending", "expired", "conflict", "unreviewed"]
SECTOR_REVIEWS = get_args(SectorReview)
PriorSale = Literal["any", "rise_win", "rise_no_win", "no_rise_win", "no_rise_no_win",
                    "unfilled", "unresolved", "skipped", "unavailable"]
PRIOR_SALES = get_args(PriorSale)
Updated = Literal["any", "filing", "news", "either"]
Basis = Literal["combined", "technical", "reports", "forecast"]
Direction = Literal["any", "rise", "fall", "non_rise", "mixed", "unavailable"]
Change = Literal["any", "new", "improved", "weakened", "unchanged", "lost", "unavailable"]
_BLOCKED = _DECISION_GAPS | {"inactive_session", "listing_ineligible", "short_history", "cutoff_missing"}
_FIELDS = ("sma_50", "sma_200", "momentum_63_pct", "atr_14", "relative_strength_63_pct", "relative_volume")


def _trend(close, features):
    if not features or close is None:
        return None
    sign = trend_relation(close, features)
    return sign if sign * features["momentum_63_pct"] > 0 else 0


def _opinion(votes):
    known = [v for v in votes.values() if v is not None]
    if not known:
        return "unavailable"
    net = sum(known)
    if net > 0:
        return "rise"
    if net < 0:
        # A probability below half does not distinguish flat prices from a fall.
        if sum(v or 0 for k, v in votes.items() if k != "forecast") < 0:
            return "fall"
        return "non_rise"
    return "mixed"


def _extension(window):
    """Compare in decimal ticks, including the decision day only in ATR14."""
    quotes = [bar.close for bar in window]
    quotes.extend(price for bounds in _range_bounds(window) for price in bounds)
    ticks, scale = _scaled_ticks(quotes)
    prior = Fraction(sum(ticks[:20]), 20 * scale)
    atr = Fraction(sum(ticks[21::2]) - sum(ticks[22::2]), 14 * scale)
    limit = prior + 3 * atr
    # A rounded-up display could invite a price the exact check would reject.
    display = float(limit)
    if Fraction(str(display)) > limit:
        display = nextafter(display, -inf)
    return {"prior_mean_20": float(prior), "atr_14": float(atr), "maximum_close": display,
            "within_limit": Fraction(ticks[20], scale) <= limit}


def _check_extension(window, record):
    """Check the displayed bound and admission independently of the tick-based screen."""
    error = "Inconsistent daily extension evidence"
    _require(type(record) is dict and record.keys() == {"prior_mean_20", "atr_14", "maximum_close", "within_limit"}
             and all(type(record[k]) is float and isfinite(record[k])
                     for k in ("prior_mean_20", "atr_14", "maximum_close")), error)
    # The fixed research context holds exact sums of the bounded adjusted quotes.
    # Use all three true-range terms, including the overnight gap at either end.
    closes = [Decimal(str(bar.close)) for bar in window]
    total = Decimal(0)
    for bar, previous in zip(window[-14:], closes[-15:-1], strict=True):
        high, low = Decimal(str(bar.high)), Decimal(str(bar.low))
        total += max(high - low, abs(high - previous), abs(low - previous))
    mean = sum(closes[:-1]) / 20
    bound = 14 * mean + 3 * total
    shown = record["maximum_close"]
    # A valid displayed ceiling is the greatest representable decimal quote
    # at or below the exact limit. Comparing rounded mean and ATR loses ties.
    _require(record["prior_mean_20"] == float(mean) and record["atr_14"] == float(Fraction(total) / 14)
             and record["within_limit"] is (14 * closes[-1] <= bound)
             and 14 * Decimal(str(shown)) <= bound < 14 * Decimal(str(nextafter(shown, inf))), error)


def _check_extensions(market, index, rows, fresh):
    """Reconstruct the adjusted window at each decision, even for an excluded candidate."""
    prices = _series(market.at(index).bars) if isinstance(market, EvidenceMarket) else market.series
    days = market.sessions[max(0, index - 20):index + 1]
    _require(rows.keys() == fresh.keys(), "Selection changed during pick review")
    for key, (row, signal) in fresh.items():
        record = rows[key][1].get("extension")
        if len(days) == 21 and row["features"] and not _BLOCKED.intersection(row["reasons"]):
            _check_extension([prices[key][day] for day in days], record)
        else:
            _require(record is None, "Unexpected extension evidence for an unavailable window")
        signal["extension"] = record


def _filter_extension(matches):
    kept, reasons, examples = [], Counter(), []
    for item in matches:
        current = item["current"]
        check = current["extension"]
        _require(check is None or type(check) is dict, "Invalid extension evidence")
        if check and check.get("within_limit") and current["screen_status"] == "WATCH":
            kept.append(item)
            continue
        reason = ("unavailable" if not check else "screen_rejected"
                  if current["screen_status"] != "WATCH" else "above_limit")
        reasons[reason] += 1
        if len(examples) < 5:
            examples.append({"ticker": item["ticker"], "reason": reason, "close": current["close"],
                             **(check or {})})
    return kept, {"examined": len(matches), "excluded": len(matches) - len(kept),
                  "reasons": dict(reasons), "examples": examples, "trading_authority": False}


def _check_extension_filter(examined, kept, audit, current, past):
    """Reconcile pre-slot membership, counts and the bounded exclusion disclosure."""
    expected, excluded, reasons = [], [], Counter()
    for ticker in examined:
        row, signal = current[ticker]
        check = signal["extension"]
        if check is None:
            reason = "unavailable"
        elif row["status"] != "WATCH":
            reason = "screen_rejected"
        elif check["within_limit"] is False:
            reason = "above_limit"
        else:
            expected.append(ticker)
            continue
        reasons[reason] += 1
        if len(excluded) < 5:
            excluded.append({"ticker": ticker, "reason": reason, "close": row["close"], **(check or {})})
    _require([m["ticker"] for m in kept] == expected and audit == {
        "examined": len(examined), "excluded": sum(reasons.values()), "reasons": dict(reasons),
        "examples": excluded, "trading_authority": False,
    } and audit["trading_authority"] is False and all(
        type(example.get("within_limit", False)) is bool for example in audit["examples"]
    ), "Inconsistent extension exclusions")
    for item in kept:
        key = item["ticker"]
        for name, table in (("current", current), ("previous", past)):
            if name == "previous" and not examined[key]:
                _require(item.get(name) is None, "Unexpected previous extension disclosure")
                continue
            view, record = item.get(name), table[key][1]["extension"]
            _require(view is not None and "extension" in view and view["extension"] == record
                     and (record is None or view["extension"]["within_limit"] is record["within_limit"]),
                     "Changed extension disclosure")


def _view(market, index, basis, history, report_days, news_days, limit_extension=False):
    current = index == len(market.sessions) - 1
    rows = market._current() if current else market.candidates(index)
    reports = disclosure_updates(market, index, report_days=report_days, news_days=news_days)
    forecasts = history.at(market, index) if history else {}
    entries = (review_entries(market.evidence if current else market.at(index))
               if isinstance(market, EvidenceMarket) else {})
    # Use each decision's own adjusted closes. A later split or correction
    # must not change the historical observation.
    series = market.signal_series(index) if isinstance(market, EvidenceMarket) else market.series
    days = market.sessions[max(0, index - 19):index + 1]
    included = {"combined": ("technical", "filing", "news", "forecast"),
                "technical": ("technical",), "reports": ("filing", "news"), "forecast": ("forecast",)}
    result = {}
    for r in rows:
        key = r["ticker"]
        facts = reports[key]
        prediction = forecasts.get(key)
        if prediction is not None:
            _require(prediction["issuer"] == r.get("issuer"), "Forecast belongs to a different issuer")
            recorded, calls = history._receipts[index]
            prediction.update(recorded_utc=recorded, call_rank=calls.index(key) + 1 if key in calls else None)
        p = prediction["probability"] if prediction else None
        features = r["features"]
        votes = {"technical": _trend(r["close"], features),
                 "filing": facts["filing_signal"], "news": facts["news_signal"],
                 "forecast": None if p is None else (1 if p >= .5 else -1)}
        selected = {k: votes[k] for k in included[basis]}
        blocked = _BLOCKED.intersection(r["reasons"])
        closes = [series[key][day].close for day in days] if features and not blocked else []
        direction = "unavailable" if blocked else _opinion(selected)
        result[key] = r, {
            "date": market.sessions[index].isoformat(), "close": r["close"],
            "direction": direction, "signals": selected, "screen_status": r["status"],
            "screen_score": r["score"], "reasons": r["reasons"],
            "sector": r.get("sector"), "sector_index": r.get("sector_index"),
            "sector_review": r.get("sector_review", "unreviewed"),
            "entry_review": entries.get(key),
            "stop_distance": stop_distance(r) if not blocked else None,
            "rsi_momentum": rsi_feature(closes),
            "features": {**{k: features.get(k) for k in _FIELDS},
                         "sma_relations": features.get("sma_relations", {})},
            "reports": facts, "forecast": prediction,
            "evidence_count": sum(v is not None for v in selected.values()),
            "balance": sum(v or 0 for v in selected.values()) if direction != "unavailable" else None,
        }
        if limit_extension:
            result[key][1]["extension"] = (
                _extension([series[key][d] for d in market.sessions[index-20:index+1]])
                if closes and index >= 20 else None)
    count = sum(r["status"] == "WATCH" for r in rows)
    return result, decision_gap(market, index, rows, count)


def _probability(view):
    return view["forecast"]["probability"] if view and view["forecast"] else None


def _call_change(now, before):
    """A missing reservation or incomparable issuer cannot establish a change."""
    if not before or not before["forecast"] or not now["forecast"]:
        return None
    old, new = before["forecast"]["call_rank"], now["forecast"]["call_rank"]
    if old is not None:
        return "retained" if new is not None else "removed"
    return "added" if new is not None else "neither"


def _profit_match(view, selection, minimum):
    if selection == "any" and minimum is None:
        return True
    item = view["forecast"]
    if not item or item["status"] == "excluded" or "profit_probability" not in item:
        return False
    probability = item["profit_probability"]
    if minimum is not None and (probability is None or probability < minimum):
        return False
    return {"any": True, "above_prior": item["above_profit_prior"] is True,
            "at_or_below_prior": item["above_profit_prior"] is False,
            "abstained": probability is None, "kept": item["kept_for_funding"],
            "joint_kept": item.get("kept_for_joint") is True, "joint_removed": item.get("kept_for_joint") is False,
            "removed": item["original_rank"] is not None and not item["kept_for_funding"]}[selection]


def _probability_change(now, before, field):
    current = (now["forecast"] or {}).get(field)
    previous = (before["forecast"] or {}).get(field) if before else None
    return round(100 * (current - previous), 10) if current is not None and previous is not None else None


def _horizon_match(view, horizon, selected):
    if horizon == "any":
        return True
    entries = (view["forecast"] or {}).get("horizons")
    if not entries:
        return False
    reason = entries[horizon]["judgment"]
    if selected == "removed":
        return reason not in ("kept", "abstained")
    if selected == "disagree":
        return {row["judgment"] == "kept" for row in entries.values()} == {True, False} and all(
            row["judgment"] != "abstained" for row in entries.values())
    return selected in ("any", reason)


def _horizon_changes(now, before):
    latest = (now["forecast"] or {}).get("horizons")
    earlier = (before["forecast"] or {}).get("horizons") if before else None
    if not latest or not earlier:
        return None
    changes = {}
    for name, row in latest.items():
        prior = earlier[name]
        change = {"previous_judgment": prior["judgment"], "judgment": row["judgment"]}
        for field, key in (("profit_probability", "profit_change_pp"), ("sale_rise_probability", "sale_rise_change_pp"),
                           ("expected_gross", "gross_change_pp")):
            current, old = row[field], prior[field]
            delta = 100 * (current - old) if current is not None and old is not None else None
            if delta is not None and not isfinite(delta):
                change["gross_change_reason"] = "outside_numeric_range"
                delta = None
            change[key] = round(delta, 10) if delta is not None else None
        changes[name] = change
    return changes


def _arrived(item, cutoff):
    if not item or cutoff is None:
        return False
    return any(_clock(item[k]) > cutoff for k in ("known_at", "comparison_known_at") if item.get(k))


def _change(now, before, delta):
    earlier = before["balance"] if before else None
    latest = now["balance"]
    if earlier is None:
        return "new" if latest is not None else "unavailable"
    if latest is None:
        return "lost"
    move = latest - earlier
    if not move and "forecast" in now["signals"] and delta is not None:
        move = delta
    return "improved" if move > 0 else "weakened" if move < 0 else "unchanged"


def _order(item, direction):
    row = item["current"]
    downside = direction in ("fall", "non_rise")
    sign = 1 if downside else -1
    score = row["screen_score"]
    probability = _probability(row) if "forecast" in row["signals"] else None
    return (row["balance"] is None, row["screen_status"] != "WATCH" and not downside,
            sign * (row["balance"] or 0), -row["evidence_count"],
            sign * probability if probability is not None else 2,
            -score if score is not None else 1, item["ticker"])


def _sale_outcome(sale):
    if sale.get("status") != "completed":
        return sale.get("status", "unavailable")
    return ("rise" if sale["sale_above_entry"] else "no_rise") + ("_win" if sale["net_win"] else "_no_win")


def _matches_prior(outcome, accuracy, result, prior_sale, sale_accuracy, profit_accuracy):
    normal = outcome["normal"] or {}
    sale = outcome.get("sale_forecast", {}).get("normal", {})
    grade = {True: "correct", False: "incorrect", None: "unknown"}
    return (accuracy in ("any", grade[normal.get("correct")])
            and prior_sale in ("any", _sale_outcome(sale))
            and sale_accuracy in ("any", grade[sale.get("sale_rise_correct")])
            and profit_accuracy in ("any", grade[sale.get("profit_correct")])
            and result in ("any", normal.get("result", "unavailable")))


def _check_publication(source, context, calendar, screens, settings, terms, cost_bps, capital, limit_extension):
    """Recheck the two cross sections after sizing and grading, without reopening a file."""
    fresh = _snapshot_view(source)
    _require(fresh.context() == context, "Market inputs changed during pick review")
    terms.check(fresh, cost_bps, capital)
    if calendar is not None:
        # The visible evidence ID excludes the prospective opening schedule.
        _require(forecast_calendar(fresh)["calendar_digest"] == calendar["calendar_digest"],
                 "Forecast calendar changed during pick review")
    for index, cutoff, rows, gap in screens:
        # A temporary change can affect one decision even if the manifest
        # later returns to its initial state. Ranks depend on every listing.
        if index is not None:
            if cutoff is not None:
                _require(fresh.at(index).cutoff == cutoff, "Decision time changed during pick review")
            rebuilt, rebuilt_gap = _view(fresh, index, *settings)
            if limit_extension:
                _check_extensions(fresh, index, rows, rebuilt)
            _require((rebuilt, rebuilt_gap) == (rows, gap), "Selection changed during pick review")


@research_arithmetic()
def pick_stocks(market: Market, *, history: ForecastHistory | None = None, ticker: str | None = None,
                limit: int = 5, basis: Basis = "combined", direction: Direction = "any",
                change: Change = "any", updated: Updated = "any", previous_direction: Direction = "any",
                prior_accuracy: PriorAccuracy = "any", prior_result: PriorResult = "any",
                prior_sale: PriorSale = "any", prior_sale_accuracy: PriorAccuracy = "any",
                prior_profit_accuracy: PriorAccuracy = "any",
                horizon: Horizon = "any", horizon_filter: HorizonFilter = "any",
                feedback_filter: FeedbackFilter = "any", _feedback_index: FeedbackIndex | None = None,
                order_size: int | None = None, _quantity_index: QuantityIndex | None = None,
                retry_after_receipt: bool = False,
                sector_review: SectorReview = "any", call_filter: CallFilter = "any",
                rsi_trend: RsiTrend = "any",
                profit_filter: ProfitFilter = "any", min_profit_probability: float | None = None,
                max_stop_sigma: float | None = None,
                compare_sessions: int | None = None, report_days: int = 120,
                news_days: int = 7, min_rise_probability: float | None = None, reward_risk: float = 2.0,
                capital: float = 100000.0, cost_bps: float | None = None,
                gross_move_pct: float | None = None, affordable_first: bool = False,
                keep_slots: list[str] | None = None, require_entry_review: bool = False,
                limit_extension: bool = False) -> dict:
    """Research only. Compare the same issuer without retroactively changing either screen."""
    _require(type(limit) is int and 1 <= limit <= 50, "Choose a limit from 1 to 50")
    _require(type(affordable_first) is bool, "Use a boolean affordable_first flag")
    _require(type(require_entry_review) is bool, "Use a boolean require_entry_review flag")
    _require(type(limit_extension) is bool, "Use a boolean limit_extension flag")
    _require(not require_entry_review or isinstance(market, EvidenceMarket),
             "Use dated evidence to require an entry review")
    requested = requested_slots(keep_slots, limit, affordable_first)
    _require(basis in BASES and direction in DIRECTIONS and change in CHANGES, "Unknown comparison filter")
    _require(updated in UPDATES, "Unknown report filter")
    _require(previous_direction in DIRECTIONS, "Unknown previous direction filter")
    _require(prior_accuracy in ACCURACIES and prior_result in RESULTS, "Unknown forecast outcome filter")
    _require(prior_sale in PRIOR_SALES and prior_sale_accuracy in ACCURACIES and prior_profit_accuracy in ACCURACIES,
             "Unknown prior sale filter")
    sale_filter = any(value != "any" for value in (prior_sale, prior_sale_accuracy, prior_profit_accuracy))
    _require(profit_filter in PROFIT_FILTERS, "Unknown profit filter")
    _require(horizon in HORIZON_CHOICES and horizon_filter in HORIZON_FILTERS, "Unknown horizon or condition")
    _require(sector_review in SECTOR_REVIEWS, "Unknown sector review state")
    _require(call_filter in CALL_FILTERS, "Unknown call filter")
    _require(rsi_trend in RSI_TRENDS, "Unknown RSI trend")
    _require(call_filter == "any" or history is not None, "Call filters require a forecast book and study ID")
    _require(feedback_filter in FEEDBACK_FILTERS, "Unknown positive feedback filter")
    _require(order_size is None or type(order_size) is int and 1 <= order_size < 2**31,
             "Use a positive whole-share order size below 2^31")
    _require(order_size is None or cost_bps is None, "Use the original venue costs for an order size comparison")
    _require(type(retry_after_receipt) is bool
             and (not retry_after_receipt or feedback_filter != "any" or order_size is not None),
             "Use --retry-after-receipt with a feedback filter or order size")
    if horizon_filter != "any" or horizon != "any" or feedback_filter != "any" or order_size is not None:
        _require(horizon != "any" and history is not None and history.horizon_models_id,
                 "Select swing or positional and use a book prepared with horizon models")
    _require(max_stop_sigma is None or type(max_stop_sigma) in (float, int)
             and 0 < max_stop_sigma <= float_info.max,
             "Use a finite positive maximum stop distance in daily volatility units")
    _require(min_profit_probability is None or type(min_profit_probability) in (float, int)
             and 0 <= min_profit_probability <= 1, "Use a profit probability from 0 to 1")
    if sale_filter or profit_filter != "any" or min_profit_probability is not None:
        _require(history is not None and history.profit_reference is not None,
                 "Profit filters need a forecast book prepared with a profit reference")
        if profit_filter in ("joint_kept", "joint_removed"):
            _require(history.joint_policy, "Use a forecast book registered with the joint comparison")
    historical_filter = sale_filter or prior_accuracy != "any" or prior_result != "any"
    _require(not historical_filter or history is not None, "Prior outcomes require a forecast book and study ID")
    _require(compare_sessions is None or type(compare_sessions) is int and 1 <= compare_sessions <= 10000,
             "Compare 1 to 10000 sessions back")
    _require(min_rise_probability is None or type(min_rise_probability) in (float, int)
             and 0 <= min_rise_probability <= 1, "Use a probability from 0 to 1")
    _require(type(reward_risk) in (int, float) and .1 <= reward_risk <= 10,
             "Use an illustrative reward to risk ratio from 0.1 to 10")
    _require(gross_move_pct is None or type(gross_move_pct) in (int, float) and -100 < gross_move_pct <= 1000,
             "gross_move_pct must be greater than -100 and at most 1000")
    _require(ticker is None or isinstance(ticker, str) and ticker.strip(), "Use EXCHANGE:SYMBOL")
    key = ticker.strip().upper() if ticker else None
    source, market = market, _snapshot_view(market)
    context = market.context()
    calendar = None
    if (isinstance(market, EvidenceMarket) and market.as_of == market.sessions[-1]
            and market.evidence.cutoff == market.evidence.standard_decision):
        calendar = forecast_calendar(market)
        if history:
            at_load = history.forecast_calendar
            _require(at_load["calendar_digest"] == calendar["calendar_digest"],
                     "Forecast calendar differs from the loaded book")
            calendar = at_load
    terms = _terms(market, cost_bps, capital)
    latest = len(market.sessions) - 1
    prior = (history.previous_index(market, latest) if history and compare_sessions is None
             else latest - (compare_sessions or 1))
    if prior is not None and prior < 0:
        prior = None
    args = basis, history, report_days, news_days
    past, past_gap = _view(market, prior, *args, limit_extension) if prior is not None else ({}, None)
    previous_cutoff = market.at(prior).cutoff if isinstance(market, EvidenceMarket) and prior is not None else None
    current, gap = _view(market, latest, *args, limit_extension)
    _require(key is None or key in current, "Unknown stock for this snapshot. Use EXCHANGE:SYMBOL.")
    feedback = _feedback_index if feedback_filter != "any" else None
    orders = _quantity_index if order_size is not None else None
    if (feedback_filter != "any" and feedback is None) or (order_size is not None and orders is None):
        feedback, orders = prepare_indexes(market, history, feedback_filter != "any", order_size is not None,
                                           retry_after_receipt)
    if feedback:
        feedback.verify(market, history)
    if orders:
        orders.verify(market, history)
        order_terms = _terms(market, None, history.study_capital)
        _require(not feedback or feedback.evidence_id == orders.evidence_id, "Different comparison replays")
    matches, groups = [], Counter()
    for symbol, (row, now) in current.items():
        groups[now["direction"]] += 1
        if key and symbol != key:
            continue
        if direction != "any" and direction != now["direction"]:
            continue
        if rsi_trend not in ("any", now["rsi_momentum"]["status"]):
            continue
        old, before = past.get(symbol, (None, None))
        if before and (old.get("issuer") != row.get("issuer")
                       or any("ambiguous_listing" in r["reasons"] for r in (old, row))):
            before = None
        if previous_direction != "any" and (not before or previous_direction != before["direction"]):
            continue
        call_change = _call_change(now, before)
        if call_filter == "called" and (not now["forecast"] or now["forecast"]["call_rank"] is None):
            continue
        if call_filter not in ("any", "called") and call_filter != call_change:
            continue
        if not _profit_match(now, profit_filter, min_profit_probability):
            continue
        if not _horizon_match(now, horizon, horizon_filter):
            continue
        if feedback:
            pair = feedback.compare(horizon, feedback_filter, symbol, now, before)
            if pair is None:
                continue
        if orders:
            size_pair = orders.compare(market, horizon, order_size, order_terms, capital, row, now, old, before)
            if size_pair["current"] is None:
                continue
        if sector_review != "any" and sector_review != now["sector_review"]:
            continue
        distance = now["stop_distance"]
        if max_stop_sigma is not None and (distance is None or distance["sigma"] > max_stop_sigma):
            continue
        prior_distance = before["stop_distance"] if before else None
        p = _probability(now)
        if min_rise_probability is not None and (p is None or p < min_rise_probability):
            continue
        delta = _probability_change(now, before, "probability")
        movement = _change(now, before, delta)
        if change != "any" and change != movement:
            continue
        filing = before is not None and _arrived(now["reports"]["filing"], previous_cutoff)
        news = before is not None and _arrived(now["reports"]["news"], previous_cutoff)
        if not {"any": True, "either": filing or news, "filing": filing, "news": news}[updated]:
            continue
        # Only the default list is confined to the watchlist. Explicit sector
        # reviews can also explain exclusions without suggesting an entry.
        if (key is None and horizon == sector_review == call_filter == rsi_trend == "any" and not historical_filter
                and min_profit_probability is None and profit_filter == "any"
                and direction == previous_direction == change == updated == "any"
                and (row["status"] != "WATCH" or now["direction"] == "unavailable")):
            continue
        last = history._last_mature(market, symbol) if historical_filter else None
        if historical_filter and not _matches_prior(last, prior_accuracy, prior_result, prior_sale,
                                                    prior_sale_accuracy, prior_profit_accuracy):
            continue
        changed = [k for k, v in now["signals"].items() if before and
                   (v != before["signals"][k] or k == "forecast" and delta)]
        matches.append({
            "ticker": symbol, "issuer": row.get("issuer"), "current": now.copy(),
            "previous": before.copy() if before else None,
            "last_mature": last, "call_change": call_change,
            "horizon_changes": _horizon_changes(now, before),
            **({"feedback": pair} if feedback else {}),
            **({"order_analysis": size_pair} if orders else {}),
            "change": movement, "changed_signals": changed, "forecast_change_pp": delta,
            "stop_distance_change_sigma": (distance["sigma"] - prior_distance["sigma"]
                                           if distance and prior_distance else None),
            "profit_change_pp": _probability_change(now, before, "profit_probability"),
            "sale_rise_change_pp": _probability_change(now, before, "sale_rise_probability"),
            "added_signals": [k for k in changed if before["signals"][k] is None],
            "lost_signals": [k for k in changed if now["signals"][k] is None],
            "filing_updated": filing, "news_updated": news,
        })
    if call_filter != "any" and horizon == "any":
        date_key = "previous" if call_filter == "removed" else "current"
        matches.sort(key=lambda item: item[date_key]["forecast"]["call_rank"])
    elif horizon == "any":
        matches.sort(key=lambda item: _order(item, direction))
    else:
        matches.sort(key=lambda item: item["current"]["forecast"]["model_rank"])

    if limit_extension:
        examined = {m["ticker"]: m["previous"] is not None for m in matches}
        matches, extension_checks = _filter_extension(matches)
        kept = matches
    matches, entry_checks = filter_entries(matches, require_entry_review)

    def levels_for(symbol, index=latest, table=current):
        return _levels(market, table[symbol][0], index, reward_risk=reward_risk,
                       capital=capital, cost_bps=cost_bps, gross_move_pct=gross_move_pct)

    if affordable_first:
        # Keep only same-decision research scenarios. Peer additions can
        # change the full snapshot ID and the filtered rank of an unchanged name.
        scope = None
        if calendar is not None:
            venue = {k: v for k, v in context.items() if k not in ("input_id", "listings_seen")}
            schedule = [calendar["calendar_id"], calendar["signal_review"], window_digest(market, latest, through=date.max)]
            scope = [implementation_pin(), venue, schedule, basis, report_days, news_days,
                     history.study_id if history else None, horizon, order_size, retry_after_receipt]
        _require(not requested or scope is not None, "Revisit slots with evidence at the scheduled decision")
        shown, affordability = select_affordable(matches, limit, terms, order_size, levels_for, requested, scope,
                                                market, current)
    else:
        shown = matches[:limit]
    for item in shown:
        symbol = item["ticker"]
        for index, table, view in ((latest, current, item["current"]), (prior, past, item["previous"])):
            if view and not (affordable_first and index == latest):
                view["levels"] = (levels_for(symbol, index, table)
                                  if view["direction"] == "rise" and view["screen_status"] == "WATCH" else None)
        # Scenario overrides must never rewrite the original historical comparison.
        if history and not historical_filter:
            item["last_mature"] = history._last_mature(market, symbol)
        item["prior_sale"] = (_sale_outcome(item["last_mature"].get("sale_forecast", {}).get("normal", {}))
                              if history and history.profit_reference else None)
        item["track_record"] = history._track_record(market, symbol) if history else None
    terms.check(market, cost_bps, capital)
    report = {
        "context": context, "method": "direction-comparison-v1", "basis": basis,
        "filters": {"ticker": key, "limit": limit, "direction": direction, "change": change, "updated": updated,
                    "prior_accuracy": prior_accuracy, "prior_result": prior_result,
                    "prior_sale": prior_sale, "prior_sale_accuracy": prior_sale_accuracy,
                    "prior_profit_accuracy": prior_profit_accuracy,
                    "horizon": horizon, "horizon_filter": horizon_filter,
                    **({"feedback_filter": feedback_filter} if feedback else {}),
                    **({"order_size": order_size} if orders else {}),
                    "sector_review": sector_review, "call_filter": call_filter, "rsi_trend": rsi_trend,
                    "previous_direction": previous_direction, "min_rise_probability": min_rise_probability,
                    "profit_filter": profit_filter, "min_profit_probability": min_profit_probability,
                    "max_stop_sigma": max_stop_sigma,
                    "compare_sessions": compare_sessions,
                    "report_days": report_days, "news_days": news_days},
        "previous_date": market.sessions[prior].isoformat() if prior is not None else None,
        "signal_date": market.sessions[latest].isoformat(), "study_id": history.study_id if history else None,
        "model_id": history.model_id if history else None,
        "horizon_models_id": history.horizon_models_id if history else None,
        **({"feedback_replay_id": feedback.evidence_id,
            "feedback_retry_after_receipt": feedback.retry_after_receipt} if feedback else {}),
        **({"quantity_replay_id": orders.evidence_id,
            "quantity_retry_after_receipt": orders.retry_after_receipt} if orders else {}),
        "forecast_implementation": implementation_pin() if history else None,
        "forecast_window_at_load": dict(history.current_signal) if history and history.current_signal else None,
        "forecast_calendar": calendar,
        "profit_reference": dict(history.profit_reference) if history and history.profit_reference else None,
        **({"joint_policy": history.joint_policy} if history and history.joint_policy else {}),
        "scenario_inputs": {"capital": capital, "reward_risk": reward_risk, "cost_bps": terms.bps,
                            "gross_move_pct": gross_move_pct},
        "entry_checks": entry_checks, "current_gap": gap, "previous_gap": past_gap, "direction_counts": dict(groups),
        "universe": len(current), "matched": len(matches), "matches": shown, "verified_accuracy": False,
        "warnings": [
            "Direction is a research signal. Only a recorded external model supplies a probability.",
            "Entry reviews check supplied action coverage only. Missing announcements cannot establish safety.",
            "An 80% profitable-fill rate after costs is an unverified hypothesis, separate from price direction.",
            "A non-rise includes flat prices. A downside signal never opens a short position.",
            "Targets illustrate risk multiples. The five-session economic simulation has no profit target.",
            "Compare original signals and known-at dates. A changed signal cannot establish improved accuracy.",
            "Check added and lost signals. An expired or missing input can change the balance.",
            *([("Order-size estimates are historical scenarios at the requested quantity. Independent sizing "
                "omits existing holdings and shared cash. Check both limits and support before interpreting them.")]
              if orders else []),
            *(["Feedback estimates are historical diagnostics. They cannot replace issued forecasts or add votes."]
              if feedback else []),
            *(["Longer sale forecasts are ungraded and independent of the direction vote and five-session outcomes."]
              if history and history.horizon_models_id else []),
        ],
    }
    if limit_extension:
        report["filters"]["limit_extension"] = True
        report["extension_checks"] = extension_checks
    if require_entry_review:
        report["filters"]["require_entry_review"] = True
    if affordable_first:
        report["filters"]["affordable_first"] = True
        report["affordability"] = affordability
        report["warnings"].append(
            "Each affordability check uses the same unreserved capital and a hypothetical sale at the "
            "illustrative target. A display slot confers no execution authority.")
    screens = ((prior, previous_cutoff, past, past_gap), (latest, None, current, gap))
    _check_publication(source, context, calendar, screens, args, terms, cost_bps, capital, limit_extension)
    if limit_extension:
        _check_extension_filter(examined, kept, extension_checks, current, past)
    return report
