"""Join dated, ungraded feedback projections to the original picker without adding a vote."""

import json
from types import MappingProxyType
from typing import Literal, get_args

from .evidence import _day, _require
from .horizons import HORIZONS
from .validation import _digest, _encode

FeedbackFilter = Literal["any", "reviewed", "original_positive", "confirmed", "vetoed", "added", "removed", "adjusted"]
FEEDBACK_FILTERS = get_args(FeedbackFilter)


def _matches(item, condition):
    if condition == "reviewed":
        return True
    if condition == "original_positive":
        return item["annual_positive"]
    if condition == "adjusted":
        return item["status"] == "adjusted"
    if condition == "confirmed":
        return item["confirmation"] in ("added", "retained")
    if condition == "vetoed":
        return item["confirmation"] in ("removed", "both_vetoed")
    return item["confirmation"] == condition


def _book_key(market, history):
    from .forecasts import _reservation_set_id

    history.check_horizon_calendar(market)
    rows = [(market.sessions[i].isoformat(), receipt) for i, (receipt, _) in history._records.items()]
    return _digest([market.context(), history.study_id, history.horizon_models_id,
                    _reservation_set_id(history.study_id, rows)])


class FeedbackIndex:
    """Keep only the projections made at signal time. No realized outcomes or user-supplied files."""

    def __init__(self):
        self._rows = {name: {} for name in HORIZONS}
        self._key = None
        self.evidence_id = None
        self.retry_after_receipt = False

    def record(self, name, day, items):
        rows = self._rows[name]
        _require(self._key is None and day not in rows, "Duplicate or sealed feedback date")
        rows[day] = {}
        for rank, item in enumerate(items, 1):
            _require(item["signal_date"] == day and item["ticker"] not in rows[day] and item["rank"] == rank
                     and all(item[k] is None or _day(item[k]) < _day(day)
                             for k in ("training_through", "score_training_through")),
                     "Unexpected feedback rank, date or training cutoff")
            rows[day][item["ticker"]] = _encode(item)

    def bind(self, report):
        _require(self._key is None and "feedback_review" in report, "Expected a fresh feedback replay")
        self._check_report(report)
        self._rows = MappingProxyType({
            name: MappingProxyType({day: MappingProxyType(dict(rows)) for day, rows in dates.items()})
            for name, dates in self._rows.items()
        })
        self._key = _digest([report[k] for k in ("context", "study_id", "horizon_models_id", "reservation_set_id")])
        self.evidence_id = report["evidence_id"]
        self.retry_after_receipt = report.get("retry_after_receipt", False)

    def _check_report(self, report):
        for name in HORIZONS:
            data = report[name]["positive_feedback"]
            ids = [_digest(json.loads(value)) for day in self._rows[name].values() for value in day.values()]
            _require(data["projection_digest"] == _digest(ids) and data["projected"] == len(ids),
                     "Feedback projection inventory changed")

    def verify(self, market, history, report=None):
        _require(history is not None and self._key == _book_key(market, history),
                 "Feedback belongs to a different market or forecast book")
        if report is not None:
            _require(self.evidence_id == report["evidence_id"]
                     and self.retry_after_receipt is report.get("retry_after_receipt", False), "Different feedback replay")
            self._check_report(report)

    def _at(self, name, ticker, view):
        if not view or not (view["forecast"] or {}).get("horizons"):
            return None
        content = self._rows[name].get(view["date"], {}).get(ticker)
        if content is None:
            return None
        row = json.loads(content)
        issued = view["forecast"]
        original = issued["horizons"][name]
        expected = None if original["judgment"] == "abstained" else {
            "judgment": original["judgment"], "gross": original["expected_gross"],
            "profit": original["profit_probability"], "sale_rise": original["sale_rise_probability"],
        }
        _require(row["issuer"] == issued["issuer"] and row["rank"] == issued["model_rank"]
                 and (row["models"] or {}).get("original") == expected,
                 "Feedback does not match the original forecast")
        return row

    def compare(self, name, condition, ticker, now, before):
        current = self._at(name, ticker, now)
        if current is None or not _matches(current, condition):
            return None
        prior = self._at(name, ticker, before)
        if prior and prior["issuer"] != current["issuer"]:
            prior = None
        result = {"current": current, "previous": prior, "horizon": name}
        for target in ("profit", "sale_rise"):
            delta = None
            if prior and prior["models"] and current["models"]:
                delta = 100 * (current["models"]["feedback"][target] - prior["models"]["feedback"][target])
            result[target + "_change_pp"] = delta
        return result


def prepare_feedback(market, history, retry_after_receipt=False):
    from .horizon_replay import replay_horizons

    index = FeedbackIndex()
    replay = replay_horizons(market, history, positive_feedback=True, detail_limit=0, _feedback_index=index,
                             retry_after_receipt=retry_after_receipt)
    index.bind(replay)
    return index
