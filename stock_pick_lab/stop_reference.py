"""Rebuild a recorded joint forecast policy on the exact stop-study decisions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import forecasts
from .economics import HORIZON
from .evidence import _require
from .funding import audit_funding
from .snapshot import _encode
from .stop_metrics import stop_scores
from .validation import _digest


@dataclass
class Recorded:
    schedule: dict
    audit: dict
    report: dict

    def compare(self, cost, results):
        """Verify the two shared accounts against the independent book replay."""
        joint = self.audit["joint"][cost]
        _require(_encode(results["original"]["account"]) == _encode(self.audit[cost]["original"])
                 and _encode(results["benchmark"]) == _encode(self.audit[cost]["benchmark"])
                 and _encode(results["recorded"]["account"]) == _encode(joint["account"]),
                 "Recorded funding path differs from the forecast audit")
        for name in ("profit", "sale_rise"):
            _require(joint["sales"][name]["missing"] == 0, "Missing recorded forecast")
        expected = dict(joint["sales"])
        for name in ("profit", "sale_rise"):
            expected[name] = {k: v for k, v in expected[name].items() if k != "missing"}
        _require(_encode(results["recorded"]["sales"]) == _encode(expected),
                 "Recorded sales differ from the forecast audit")


def reference_control(market, plan, book: Path | None, *, inspect_scores=False) -> Recorded | None:
    """Check the plan before fitting. Read reservations only on a mature review."""
    ref = plan.get("reference_id")
    _require((book is None) == (ref is None), "Supply the joint book and its original study ID together")
    if ref is None:
        return None
    book, now = Path(book), forecasts._now()
    try:
        source, original, days, dates, present, capacity = forecasts._open_study(market, book, ref, now)
        keys = ("through", "first_signal", "last_exit", "calendar_sha256", "base_input_id", "settings",
                "selection", "execution")
        _require(original.get("joint_policy") == plan["gate"] and
                 all(_encode(original[k]) == _encode(plan[k]) for k in keys),
                 "Expected the joint forecast plan on the same dates, capital, settings and inputs")
        if not inspect_scores:
            return None
        schedule, markers, missing = {}, [], []
        count = 0
        for day, index in dates.items():
            paths = forecasts._paths(book, day, original)
            if paths[0] not in present:
                missing.append(day.isoformat())
                continue
            record, marker = forecasts._checked(source, original, ref, days, index, paths, now)
            count += len(record["snapshot"]["candidates"])
            markers.append((day.isoformat(), _digest(marker)))
            schedule[day] = record["profit_scores"]
        forecasts._unchanged(book, present)
        _require(count == capacity["used_rows"], "Recorded candidate counts disagree")
        reference = original["profit_reference"]
        archive_id = forecasts._reservation_set_id(ref, markers)
        report = {
            "study_id": ref, "reservation_set_id": archive_id, "dates": len(schedule),
            "reservation_set_pinned": "reference_set_id" in plan,
            "missing_dates": missing, "reference": reference, "cadence": original["cadence"],
            "model_id": reference["model_id"], "direction_model_id": original["model_id"],
            "reproduced": False, "comparison": None,
            "scope": "Checks local records against their plan. Timestamps, data and external models are unverified.",
        }
        if missing:
            return Recorded({}, {}, report)
        _require(plan.get("reference_set_id", archive_id) == archive_id,
                 "The reservation set differs from the frozen control")
        audit = audit_funding(source, schedule, capital=plan["settings"]["capital"],
                              reference=reference, joint=True)
        coverage = audit["coverage"]
        _require(coverage["disjoint"] == coverage["mature"] == plan["windows"]
                 and audit["horizon_sessions"] == HORIZON, "Different recorded comparison windows")
        report.update(coverage=audit["joint"]["coverage"], disjoint_dates=coverage["disjoint_dates"])
        return Recorded(schedule, audit, report)
    except forecasts._BAD_INPUT:
        raise ValueError("Malformed recorded forecast or plan") from None


def matched_scores(rows, primary_count):
    """Keep the main sample intact even if the earlier model abstained."""
    return {**stop_scores(rows, recorded=True), "without_recorded_pair": primary_count - len(rows)}
