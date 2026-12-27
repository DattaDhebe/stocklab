"""Freeze two independent sale projections on the original direction ranking."""

from collections import Counter
from datetime import date

from .evidence import _require
from .horizon_model import check_models, estimate
from .validation import _digest

HORIZONS = ("swing", "positional")
_REASONS = ("kept", "below_prior", "at_prior", "below_half", "profit_above_sale_rise", "abstained")


def configure(models, through, capital, currency):
    """Keep the actual frozen profiles private. The receipt binds their exact values."""
    bundle = check_models(models, through)
    policy = {
        "method": "ranked-sale-projections-v1", "models_id": _digest(bundle),
        "population": "unrestricted_direction_rank_top_three", "capital_per_listing": capital,
        "currency": currency, "entry": "next_session_open_if_eligible", "entry_session_number": 1,
        "exit": "initial_stop_capped_target_retry_blocked_target",
        "costs": "standard_evidence_terms", "gross": "sale_price_over_entry_minus_one",
        "grading_enabled": False, "automatic_promotion": False,
        "profiles": {key: {field: model[field] for field in (
            "horizon_sessions", "model_id", "trained_through", "released_on",
            "completed", "distinct_dates", "cohort_span_days", "profit_prior", "sale_rise_prior", "gross_prior")}
            for key, model in bundle["models"].items()},
    }
    return {"horizon_models": bundle, "horizon_policy": policy}


def freeze_horizons(bundle, pool, rank):
    """A refusal or unusable input keeps its place. Never search beyond the supplied list."""
    source = {row["ticker"]: row for row in pool}
    _require(len(pool) == len(source) and len(set(rank)) == len(rank) <= 3
             and all(t in source and source[t]["status"] == "WATCH" for t in rank),
             "Expected unique names from the original model ranking")
    items = []
    for order, ticker in enumerate(rank, 1):
        row = source[ticker]
        item = {"rank": order, "ticker": ticker, "issuer": row["issuer"]}
        for name in HORIZONS:
            profile = bundle["models"][name]
            item[name] = {**estimate(profile, row), "model_id": profile["model_id"],
                          "trained_through": profile["trained_through"], "released_on": profile["released_on"],
                          "profit_prior": profile["profit_prior"], "sale_rise_prior": profile["sale_rise_prior"],
                          "gross_prior": profile["gross_prior"], "horizon_sessions": profile["horizon_sessions"]}
        items.append(item)
    return items


class HorizonAudit:
    """Count verified reservations only. A five-session outcome cannot settle a longer sale."""

    def __init__(self, policy):
        self.policy = policy
        self.dates = self.empty = self.listings = 0
        self.counts = {name: Counter() for name in HORIZONS}
        self.without_kept = Counter()
        self.elapsed = Counter()
        self.scope_known = True
        self.outside = Counter()
        self.outside_elapsed = Counter()

    def include(self, rows, sessions_since, *, registered_sessions=None):
        """Both session counts exclude the signal and include their respective last session."""
        _require(type(sessions_since) is int and sessions_since >= 0
                 and (registered_sessions is None or type(registered_sessions) is int and registered_sessions >= 0),
                 "Expected nonnegative session counts")
        if rows and registered_sessions is None:
            self.scope_known = False
        self.dates += 1
        self.empty += not rows
        self.listings += len(rows)
        for name in HORIZONS:
            reasons = [row[name]["judgment"] for row in rows]
            self.counts[name].update(reasons)
            self.without_kept[name] += "kept" not in reasons
            length = self.policy["profiles"][name]["horizon_sessions"]
            if sessions_since >= length:
                self.elapsed[name] += len(rows)
            if registered_sessions is not None and registered_sessions < length:
                self.outside[name] += len(rows)
                if sessions_since >= length:
                    self.outside_elapsed[name] += len(rows)

    def report(self, missed, opened):
        result = {
            "policy": self.policy, "recorded_dates": self.dates, "empty_dates": self.empty,
            "missing_dates": list(missed), "open_dates": [d.isoformat() for d in opened],
            "grading_enabled": False, "automatic_promotion": False, "verified_accuracy": False,
            "scope": "Unverified external models. Window counts are per recorded listing, including refusals. "
                     "Elapsed and pending use supplied sessions. Registered counts use the original calendar. "
                     "Outside-calendar listings stay excluded from replay even after their horizons elapse. "
                     "Elapsed sessions alone cannot establish a filled order, exit or net result.",
        }
        for name in HORIZONS:
            eligible = self.elapsed[name] - self.outside_elapsed[name]
            pending = self.listings - self.outside[name] - eligible
            result[name] = {
                "horizon_sessions": self.policy["profiles"][name]["horizon_sessions"],
                "reservations": self.listings, "dates_without_kept": self.without_kept[name],
                "judgments": {key: self.counts[name][key] for key in _REASONS},
                "elapsed_windows": self.elapsed[name], "pending_windows": self.listings - self.elapsed[name],
                "registered_elapsed_windows": eligible if self.scope_known else None,
                "registered_pending_windows": pending if self.scope_known else None,
                "outside_calendar": self.outside[name] if self.scope_known else None,
                "outside_calendar_elapsed": self.outside_elapsed[name] if self.scope_known else None,
                "graded_sales": 0, "accuracy": None, "net_pnl": None,
            }
        return result


def fictional_models(through: date):
    """Invented illustrative coefficients and support counts. Never fitted on observations."""
    def profile(sessions, p, q, move):
        return {
            "model_id": _digest(["fictional-projections-v1", sessions, through.isoformat()]),
            "horizon_sessions": sessions, "trained_through": through.isoformat(), "released_on": through.isoformat(),
            "completed": 480, "distinct_dates": 160, "cohort_span_days": 1300,
            "profit_prior": .32, "sale_rise_prior": .48, "gross_prior": 0.,
            "profit_weight": .75, "sale_rise_weight": .8, "gross_weight": .6,
            "profit": [p, .004, 0., 0., 0., 0., 0.],
            "sale_rise": [q, 0., 0., .005, 0., 0., 0.],
            "gross": [move, 0., 0., 0., -.001, 0., .0005],
        }

    return {"format": 1, "models": {"swing": profile(15, .51, .67, .02),
                                    "positional": profile(90, .38, .44, -.01)}}
