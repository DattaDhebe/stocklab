"""Identify the installed Python sources used for a reproducible economic replay."""

from __future__ import annotations

import hashlib
from pathlib import Path

from . import __version__

# The list is local and fixed. No file names or executable content come from a record.
_MODULES = (
    "__init__", "account_calendar", "account_dependence", "archive", "arithmetic", "calendar_receipts", "charges",
    "coverage", "date_controls",
    "calendar_worksheet", "correlation", "data", "demo", "direction", "disclosure_sources", "updates",
    "breadth_input", "breadth_fit", "breadth_study", "spaced_alternative", "market_coverage",
    "cash_fit", "cash_leaders", "cash_metrics", "cash_ordering", "cash_replay", "cash_reservations", "participation",
    "reservation_paths", "qualification_history", "qualification_accounts",
    "holding_receipts", "hold_review", "hold_accounts", "rolling_exit", "exit_windows", "window_accounts",
    "outcome_links", "exit_history", "trade_bars", "proposal_volume", "purchase_checks", "lot_sensitivity",
    "exit_hindsight", "exit_learning", "exit_metrics", "profit_review",
    "screen_forecasts", "slot_screen", "slot_metrics", "slot_review", "slot_marks", "slot_costs", "slot_stress",
    "entry_history", "entry_review", "quote_disputes", "issuer_outcomes", "listing_continuity",
    "action_audit", "action_scenario",
    "article_feed", "collection", "news_import", "stable_input",
    "choice_bounds", "choice_metrics", "choice_screen", "choice_replay", "choice_spacing",
    "economics", "evidence", "forward_audit", "forecast_calendar", "forecast_codec", "forecast_sales", "forecast_windows",
    "deviation_fit", "deviation_metrics", "forecast_deviation", "forecasts", "funding", "history", "quotes",
    "feedback_picks", "feedback_review", "funded_matches", "gross_correction", "gross_metrics",
    "horizon_account", "horizon_account_metrics", "proposal_cash",
    "horizon_allocation", "horizon_benchmark", "horizon_comparison", "horizon_coverage", "horizon_funding",
    "horizon_position",
    "horizon_interruptions", "horizon_learning", "horizon_metrics", "horizon_model",
    "horizon_recovery", "horizon_recovery_metrics", "horizon_replay", "horizon_sale",
    "horizon_updates", "horizon_walk", "horizons", "intraday", "minute_account", "minute_panel", "minute_replay",
    "release_review", "release_scores",
    "market_attribution", "market_conditions", "market_filter", "market_review",
    "notices", "paper_sales", "peer_context", "peer_learning", "peer_metrics", "profit_metrics", "profit_reference",
    "omission_metrics", "opening_audit", "opening_review", "order_review", "portfolio_risk", "sale_integrity",
    "paired_orders", "paired_replay", "policy_payoffs", "positive_feedback", "positive_metrics", "provenance", "ranking",
    "reaction_concentration",
    "reaction_prices", "reactions", "rename_history", "rename_metrics", "renames", "replay",
    "quantity_accounts", "quantity_fits", "quantity_metrics", "quantity_overlap", "quantity_picks", "quantity_review",
    "recency", "recency_fit", "research", "rsi_metrics", "rsi_momentum", "sale_labels", "sectors", "shortlist", "snapshot",
    "sale_chain", "scenario_overlap", "score_ordering", "stop_attribution", "stop_budget", "stop_metrics",
    "stop_model", "stop_reference", "stop_fill_review",
    "spacing_metrics", "stop_return_metrics", "stop_study", "study", "training_spacing", "validation", "window_extension",
)
_SCHEME = "stock-pick-lab-source-lf-v1"
_GUIDANCE = "Use the original release with matching installed sources. Keep the archived files unchanged."


class ReplayVersionError(ValueError):
    """A record cannot safely be graded by the currently installed implementation."""


def _read_source(name: str) -> bytes:
    path = Path(__file__).with_name(name + ".py")
    if path.is_symlink() or not path.is_file():
        raise OSError("Missing installed replay module")
    return path.read_bytes()


def _source_hash(read) -> str:
    """Hash named modules in a fixed order with LF text, independent of the install path."""
    digest = hashlib.sha256()
    for name in _MODULES:
        source = read(name).replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        digest.update(name.encode("ascii") + b"\0" + hashlib.sha256(source).digest())
    return digest.hexdigest()


# Startup only. A source-less installation may still use the original CSV target policy.
try:
    _SOURCE_ID = _source_hash(_read_source)
except OSError:
    _SOURCE_ID = None


def implementation_pin() -> dict[str, str]:
    """Return a fresh public identifier without local paths or package contents."""
    if _SOURCE_ID is None:
        raise ReplayVersionError("Installed replay sources unavailable. " + _GUIDANCE)
    return {"scheme": _SCHEME, "release": __version__, "sha256": _SOURCE_ID}


def require_implementation(record: dict) -> None:
    """Reject missing or changed pins before using any economic outcomes."""
    if not isinstance(record, dict) or record.get("implementation") != implementation_pin():
        raise ReplayVersionError("Missing or incompatible replay implementation. " + _GUIDANCE)
