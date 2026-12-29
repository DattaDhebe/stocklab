"""A bounded display of original five-session offers and their paired grades."""

from collections import Counter, deque
from datetime import UTC, date
from hashlib import sha256
from typing import NamedTuple

from .economics import HORIZON, _check_fill
from .evidence import _record_clock, _require
from .forecast_calendar import BUFFER
from .horizon_coverage import session_coverage
from .shortlist import _ARMS, _CASES, _SLOTS, _check_direction, _direction
from .validation import _digest, _encode


def _utc(instant):
    return instant.astimezone(UTC).isoformat()


class WindowReceipt(NamedTuple):
    identifier: str
    recorded: str
    calls: tuple[str, ...]
    scored: int


def _ranks(arms):
    # Stable first appearance across all four lists. Each selection is graded once.
    ranks = {}
    for arm in _ARMS:
        for rank, ticker in enumerate(arms[arm], 1):
            ranks.setdefault(ticker, {})[arm] = rank
    return ranks


def _counts(row, **expected):
    _require(all(type(row[k]) is int and row[k] == n for k, n in expected.items()),
             "Forecast counts differ from the registered windows")


def _check_schedule(report, counts):
    """A recorded date may have no picks. A pending date cannot contribute a sale."""
    states = ("mature", "pending", "recorded", "open", "missed", "missed_mature", "missed_pending")
    _counts(report["coverage"], **{k + "_sessions": counts[k] for k in states},
            sessions=counts["mature"] + counts["pending"], scored=counts["mature_scored"] + counts["pending_scored"])
    for case in _CASES:
        _counts(report["direction"][case]["scored"], scored=counts["mature_scored"])
    _counts(report["offers"]["calls"], mature=counts["mature_calls"], pending=counts["pending_calls"])
    for arm in ("rank", "trend"):
        _counts(report["offers"][arm], mature=counts["mature_ranked"], pending=counts["pending_ranked"])
    for arm in _ARMS:
        offered = report["offers"][arm]["mature"]
        for state in ("mature", "pending"):
            n = report["offers"][arm][state]
            _require(type(n) is int and 0 <= n <= counts[state + "_ranked"],
                     "More forecast offers than recorded slots")
        for case in _CASES:
            ledger = report["execution_counts"][case][arm]
            totals = [ledger[k] for k in ("completed", "unfilled", "skipped", "unresolved")]
            _require(all(type(n) is int and n >= 0 for n in totals) and sum(totals) == offered,
                     "Unreconciled mature forecast outcomes")
            _counts(ledger, offered=offered, idle=_SLOTS * counts["recorded_mature"] - offered)
            _counts(report["direction"][case][arm], scored=offered)
            _counts(report["price_outcomes"][case][arm], offered=offered, completed=ledger["completed"])
            if report["economics"] is not None:
                _counts(report["economics"][case][arm], **ledger)


def _check_window(window, calendar, period, cutoff, receipt, registration, mature, disjoint):
    day, entry, end = period[0], period[1], period[-1]
    opening, maturity = calendar[entry].opening, calendar[end].decision
    expected = {"decision_utc": _utc(calendar[day].decision), "complete_before_utc": _utc(opening - BUFFER),
                "entry_date": str(entry), "entry_utc": _utc(opening), "matures_on": str(end),
                "matures_at_utc": _utc(maturity), "registration": registration,
                "reservation_id": receipt.identifier if receipt else None,
                "recorded_utc": receipt.recorded if receipt else None}
    _require(all(window[k] == v for k, v in expected.items())
             and window["mature"] is mature and window["disjoint"] is disjoint,
             "Forecast window differs from its calendar or receipt")
    if receipt is None:
        _require(window["shortlists"] is None and window["selections"] == [], "Unrecorded forecast selections")
        return
    _counts(window, scored=receipt.scored)
    _require(tuple(window["shortlists"]["calls"]) == receipt.calls, "Changed forecast calls")
    ranks = _ranks(window["shortlists"])
    _require(list(ranks) == [row["ticker"] for row in window["selections"]], "Missing or reordered forecast grades")
    for selection in window["selections"]:
        _require(selection["ranks"] == ranks[selection["ticker"]], "Changed forecast ranks")
        for key, limit in (("outcomes", cutoff), ("due_date_outcomes", maturity)):
            pair = selection[key]
            if not mature:
                _require(pair is None, "Pending window cannot have an outcome")
                continue
            _require(set(pair) == set(_CASES), "Incomplete forecast outcomes")
            for outcome in pair.values():
                label = outcome["label_available_at"]
                if outcome["status"] == "completed":
                    _require(maturity <= _record_clock(label) <= limit
                             and outcome["date"] in {str(d) for d in period[1:]},
                             "Sale lies outside its forecast window or observation cutoff")
                else:
                    _require(label is None, "Unsettled forecast has a sale timestamp")


def check_review_calendar(market, report, indexes, receipts, opened):
    """Reconcile both CLI and agent summaries against the entire elapsed schedule."""
    calendar = market.evidence._source.calendar
    days, cutoff = tuple(calendar), market.evidence.cutoff
    try:
        audit = report["window_audit"]
        shown = {row["signal_date"]: row for row in audit["windows"]}
        _require(list(shown) == sorted(shown) and len(shown) == len(audit["windows"]) <= 100,
                 "Duplicate or unordered forecast windows")
        counts = {"all": Counter(), "disjoint": Counter()}
        missed, next_disjoint = [], 0
        for index in indexes:
            day = days[index]
            if calendar[day].decision > cutoff:
                break
            signal = str(day)
            mature = calendar[days[index + HORIZON]].decision <= cutoff
            state = "mature" if mature else "pending"
            receipt = receipts.get(index)
            registration = "recorded" if receipt else "open" if signal in opened else "missed"
            if registration == "missed":
                missed.append(signal)
            disjoint = index >= next_disjoint
            if disjoint:
                next_disjoint = index + HORIZON
            for book in counts.values() if disjoint else (counts["all"],):
                book[state] += 1
                book[registration] += 1
                book[registration + "_" + state] += 1
                if receipt:
                    book[state + "_calls"] += len(receipt.calls)
                    book[state + "_scored"] += receipt.scored
                    book[state + "_ranked"] += min(receipt.scored, _SLOTS)
            if signal in shown:
                _check_window(shown.pop(signal), calendar, days[index:index + HORIZON + 1], cutoff,
                              receipt, registration, mature, disjoint)
        all_dates = counts["all"]
        elapsed = all_dates["mature"] + all_dates["pending"]
        _counts(report, planned_dates=len(indexes), elapsed_dates=elapsed, mature_dates=all_dates["mature"],
                pending_dates=all_dates["pending"], recorded_dates=len(receipts), horizon_sessions=HORIZON)
        _counts(audit, total=elapsed, omitted=elapsed - len(audit["windows"]))
        _require(not shown and all_dates["recorded"] == len(receipts) and not all_dates["open_mature"]
                 and all_dates["open"] == len(opened) and list(opened) == report["open_dates"]
                 and missed == report["missed_dates"], "Unreconciled forecast registrations")
        _require(report["reservation_coverage"] == report["all"]["coverage"], "Inconsistent forecast coverage")
        for group, book in counts.items():
            _check_schedule(report[group], book)
            _check_schedule(report["due_date_comparison"][group], book)
        if not audit["omitted"]:
            _require(_digest(audit["windows"]) == audit["sha256"], "Changed forecast windows")
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError):
        raise ValueError("Invalid forecast chronology or coverage") from None


def _outcome(probability, row, grade, maturity, cutoff, *, view, day, period, terms):
    direction, fill = grade
    _check_fill(fill, day, period=period, ticker=row["ticker"], terms=terms, allow_notice=False)
    _check_direction(direction, fill)
    _require(fill._receipt is not None and _direction(view, row, day, period, terms) == direction,
             "Missing simulation receipt or changed fifth-close label")
    known = direction in ("rise", "flat", "fall")
    sold = fill.status == "completed"
    _require(not sold or fill.label_available_at is not None and maturity <= fill.label_available_at <= cutoff,
             "Unavailable sale grade")
    # An unresolved holding can have an actual entry. An attempted exit
    # price or proposed quantity alone is never a completed transaction.
    return {
        "direction": direction,
        "correct": (probability >= .5) == (direction == "rise") if known else None,
        "status": fill.status, "reason": fill.reason, "date": str(fill.day),
        "entry": float(fill.entry) if fill.entry is not None else None,
        "quantity": fill.quantity if fill.entry is not None else 0,
        "exit": float(fill.exit) if sold else None,
        "exit_quantity": fill.exit_capacity["required_shares"] if sold else None,
        "net_pnl": float(fill.profit) if sold else None,
        "net_win": fill.profit > 0 if sold else None,
        "label_available_at": _utc(fill.label_available_at) if sold else None,
    }


def _selections(watch, reservation, grades, mature, maturity, cutoff, *, market, day, period, cases):
    if reservation is None:
        _require(grades is None, "Unexpected grade without a reservation")
        return []
    arms, probabilities = reservation["shortlists"], reservation["probabilities"]
    ranks = _ranks(arms)
    if mature:
        _require(isinstance(grades, dict) and grades.keys() == ranks.keys()
                 and all(isinstance(pair, dict) and pair.keys() == set(_CASES) for pair in grades.values()),
                 "Mature forecast does not match the paired shortlist grades")
    else:
        _require(grades is None, "Pending window cannot have an outcome")
    selected = {row["ticker"]: row for row in watch if row["ticker"] in ranks}
    view = market._outcome_market(period[-1]) if mature and ranks else None
    rows = []
    for key, places in ranks.items():
        row, p = selected[key], probabilities[key]
        rows.append({
            "ticker": key, "issuer": row["issuer"], "close": row["close"], "stop": row["stop"],
            "probability": p, "ranks": places,
            "session_gaps": session_coverage(view, row, day, tuple(period))[1] if mature else None,
            "outcomes": {case: _outcome(p, row, grades[key][case], maturity, cutoff,
                                        view=view, day=day, period=period, terms=cases[case])
                         for case in _CASES} if mature else None,
        })
    return rows


class WindowAudit:
    """Hash the canonical array of all elapsed windows, retaining only the requested slice."""

    def __init__(self, market, days, markers, *, window_limit, signal_date):
        _require(type(window_limit) is int and 0 <= window_limit <= 100, "Choose a window limit from 0 to 100")
        _require(signal_date is None or type(signal_date) is date, "Expected a scheduled signal date")
        self.days, self.markers = days, markers
        self.calendar = market.evidence._source.calendar
        self.cutoff = market.evidence.cutoff
        self.focus = signal_date
        self.found = False
        self.display = deque(maxlen=window_limit)
        self.digest = sha256(b"[")
        self.counts = Counter()
        self.next_disjoint = 0
        self.last = -1
        self.revisions = {
            group: {case: {"compared": 0, "changed": 0, "direction_changed": 0, "newly_completed": 0,
                           "no_longer_completed": 0, "net_win_flipped": 0} for case in _CASES}
            for group in ("all", "disjoint")
        }

    def _compare(self, current, scheduled, disjoint):
        # One comparison per selected listing per signal, even across multiple arms.
        for selection, original in zip(current, scheduled, strict=True):
            _require(selection["ticker"] == original["ticker"], "Mismatched scheduled selection")
            selection["due_date_outcomes"] = original["outcomes"]
            selection["due_date_session_gaps"] = original["session_gaps"]
            if original["outcomes"] is None:
                continue
            self.counts["selection_sessions"] += HORIZON
            self.counts["gap_sessions"] += len(selection["session_gaps"])
            self.counts["due_date_gap_sessions"] += len(original["session_gaps"])
            for case in _CASES:
                before, after = original["outcomes"][case], selection["outcomes"][case]
                old, new = before["net_win"], after["net_win"]
                for group in ("all", "disjoint") if disjoint else ("all",):
                    counts = self.revisions[group][case]
                    counts["compared"] += 1
                    counts["changed"] += before != after
                    counts["direction_changed"] += before["direction"] != after["direction"]
                    counts["newly_completed"] += old is None and new is not None
                    counts["no_longer_completed"] += old is not None and new is None
                    counts["net_win_flipped"] += old is not None and new is not None and old != new

    def add(self, index, watch, reservation, grades, *, market, cases, mature, disjoint, still_open, continuity,
            due_market, due_grades, starts, assignment_change):
        day, entry, end = (self.days[index + offset] for offset in (0, 1, HORIZON))
        decision = self.calendar[day].decision
        opening, maturity = self.calendar[entry].opening, self.calendar[end].decision
        deadline = opening - BUFFER
        _require(index > self.last and disjoint == (index >= self.next_disjoint)
                 and decision <= self.cutoff and mature == (maturity <= self.cutoff),
                 "Window order, overlap or decision clock differs from the registered calendar")
        marker = self.markers.get(str(day))
        _require((reservation is not None) == (marker is not None) and not (still_open and (marker or mature)),
                 "Reservation state differs from the calendar or receipt")
        recorded = score_count = identifier = None
        if marker is not None:
            receipt, scheduled_open = marker
            recorded = receipt["completed_utc"]
            _require(receipt["date"] == str(day) and scheduled_open == opening
                     and decision <= _record_clock(recorded) < deadline, "Mismatched forecast receipt clock")
            identifier = _digest(receipt)
            score_count = sum(p is not None for p in reservation["probabilities"].values())
        state = "recorded" if marker is not None else "open" if still_open else "missed"
        period = self.days[index + 1:index + HORIZON + 1]
        selections = _selections(watch, reservation, grades, mature, maturity, self.cutoff,
                                 market=market, day=day, period=period, cases=cases)
        if mature and reservation is not None:
            _require(due_market.as_of == end and due_market.evidence.cutoff == maturity,
                     "Expected the scheduled fifth decision")
        scheduled = (selections if due_market is market and due_grades is grades else
                     _selections(watch, reservation, due_grades, mature, maturity, maturity,
                                 market=due_market, day=day, period=period, cases=cases))
        self._compare(selections, scheduled, disjoint)
        for selection in selections:
            start = starts.get((selection["ticker"], selection["issuer"]))
            selection["assignment_from"] = str(start) if start else None
        window = {
            "signal_date": str(day), "decision_utc": _utc(decision), "complete_before_utc": _utc(deadline),
            "entry_date": str(entry), "entry_utc": _utc(opening),
            "matures_on": str(end), "matures_at_utc": _utc(maturity),
            "registration": state, "recorded_utc": recorded, "reservation_id": identifier,
            "mature": mature, "disjoint": disjoint, "watch": len(watch), "scored": score_count,
            "abstentions": len(watch) - score_count if score_count is not None else None,
            "shortlists": reservation["shortlists"] if reservation else None,
            "continuity": continuity,
            "assignment_continuity": assignment_change,
            "selections": selections,
        }
        encoded = _encode(window)
        if disjoint:
            self.next_disjoint = index + HORIZON
        self.last = index
        if self.counts["sessions"]:
            self.digest.update(b",")
        self.digest.update(encoded)
        self.counts["sessions"] += 1
        self.counts[state + "_sessions"] += 1
        self.counts["mature_sessions"] += mature
        self.counts["rows"] += len(watch)
        self.counts["scored"] += score_count or 0
        self.counts["disjoint"] += disjoint
        if self.focus is None or self.focus == day:
            self.found = True
            self.display.append(window)

    def report(self, results):
        _require(self.focus is None or self.found, "Choose an elapsed signal date from the registered study")
        coverage = results["reservation_coverage"]
        _require(all(self.counts[k] == coverage[k] for k in (
            "sessions", "recorded_sessions", "missed_sessions", "open_sessions", "mature_sessions", "rows", "scored"
        )) and self.counts["disjoint"] == results["disjoint"]["coverage"]["sessions"]
                 and self.counts["recorded_sessions"] == len(self.markers), "Window counts differ from the study")
        digest = self.digest.copy()
        digest.update(b"]")
        total = self.counts["sessions"]
        return {"windows": list(self.display), "total": total, "omitted": total - len(self.display),
                "coverage": {key: self.counts[key] for key in
                             ("selection_sessions", "gap_sessions", "due_date_gap_sessions")},
                "sha256": digest.hexdigest()}
