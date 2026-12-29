"""Freeze two descriptive priors from already settled, per-date training counts."""

import json
import re
from datetime import date
from fractions import Fraction
from math import copysign
from pathlib import Path

from .stable_input import read_snapshot
from .validation import _LIMIT, _date, _digest

_HEADER = {"format", "model_id", "trained_through"}
_ROW = {"date", "known_on", "completed", "wins", "sale_rises"}
_SUMMARY = _HEADER | {"training_dates", "completed", "profit_prior", "sale_rise_prior", "training_sha256"}
_MAX_DATES = 10_000
_MAX_DAILY = 1_200_000


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate profit reference field")
    return result


def _uint(text):
    # JSON decoding otherwise accepts -0 as an indistinguishable integer zero.
    if not text.isdecimal() or len(text) > len(str(_MAX_DAILY)):
        raise ValueError("Expected a bounded unsigned integer in the profit reference")
    return int(text)


def _sha256(value):
    if type(value) is not str or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("Expected a lowercase SHA-256 digest in the profit reference")


def _header(data, keys, through):
    if (type(data) is not dict or set(data) != keys or type(data["format"]) is not int
            or data["format"] != 1):
        raise ValueError("Invalid version 1 profit reference fields")
    _sha256(data["model_id"])
    if type(through) is not date or _date(data["trained_through"]) > through.isoformat():
        raise ValueError("Profit reference training must finish by the base session")


def _count(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("Invalid profit reference count")


def check_profit_reference(summary: dict, through: date) -> dict:
    """Check a frozen summary's schema and cutoff. The study pin binds its values."""
    _header(summary, _SUMMARY, through)
    _sha256(summary["training_sha256"])
    dates = summary["training_dates"]
    _count(dates, 1, _MAX_DATES)
    _count(summary["completed"], dates, dates * _MAX_DAILY)
    for name in ("profit_prior", "sale_rise_prior"):
        p = summary[name]
        if type(p) is not float or not 0 <= p <= 1 or copysign(1, p) < 0:
            raise ValueError("Invalid profit reference probability")
    return dict(summary)


def load_profit_reference(path: Path, through: date) -> dict:
    """Give each signal date equal weight and round each exact mean only once.

    A win requires positive net profit. A sale rise requires exit above entry.
    Both counts refer to the same completed sales. The caller supplies those
    classifications and their availability dates. The training digest covers
    the entire input encoded as compact, sorted-key UTF-8 JSON.
    """
    return _read_profit_reference(path, through)[0]


def _read_profit_reference(path, through):
    raw, receipt = read_snapshot(path, _LIMIT)
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_int=_uint,
                          parse_float=_uint, parse_constant=_uint)
    except RecursionError:
        raise ValueError("Too many nested profit reference fields") from None
    _header(data, _HEADER | {"dates"}, through)
    rows = data["dates"]
    if type(rows) is not list or not 1 <= len(rows) <= _MAX_DATES:
        raise ValueError("Supply 1 to 10000 profit reference dates")
    completed = 0
    profit = rises = Fraction(0)
    previous = None
    for row in rows:
        if type(row) is not dict or set(row) != _ROW:
            raise ValueError("Invalid profit reference date fields")
        signal = _date(row["date"])
        if previous is not None and signal <= previous:
            raise ValueError("Profit reference dates must be unique and chronological")
        if not signal < _date(row["known_on"]) <= data["trained_through"]:
            raise ValueError("Outcomes must be known after the signal and by the training cutoff")
        previous = signal
        n = row["completed"]
        _count(n, 1, _MAX_DAILY)
        _count(row["wins"], 0, n)
        _count(row["sale_rises"], 0, n)
        completed += n
        profit += Fraction(row["wins"], n)
        rises += Fraction(row["sale_rises"], n)
    return {
        "format": 1, "model_id": data["model_id"], "trained_through": data["trained_through"],
        "training_dates": len(rows), "completed": completed, "training_sha256": _digest(data),
        "profit_prior": float(profit / len(rows)), "sale_rise_prior": float(rises / len(rows)),
    }, receipt
