"""Command line interface for StockLab."""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import __version__
from .arithmetic import checked_float
from .data import collect, read_bars
from .demo import DEMO_MARKETS, write_demo
from .economics import compare_strategies, paper_plan
from .evidence import _day, load_evidence
from .feedback_picks import FEEDBACK_FILTERS, FeedbackIndex
from .picks import (
    ACCURACIES,
    BASES,
    CALL_FILTERS,
    CHANGES,
    DIRECTIONS,
    HORIZON_CHOICES,
    HORIZON_FILTERS,
    PRIOR_SALES,
    PROFIT_FILTERS,
    RESULTS,
    RSI_TRENDS,
    SECTOR_REVIEWS,
    UPDATES,
    pick_stocks,
)
from .quantity_picks import QuantityIndex
from .quotes import attach_quotes, review_quotes
from .replay import backtest
from .research import Market
from .server import serve
from .setup import AGENTS, setup, setup_skill
from .snapshot import capture, evaluate
from .study import _outside_forecast_book


def _session_date(value: str) -> date:
    try:
        return _day(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Use a valid exchange-local date in YYYY-MM-DD format") from None


def _minute_options(sub):
    from .minute_replay import POLICIES
    sub.add_argument("--minute-policy", choices=tuple(POLICIES), help="Intraday execution policy (default delayed)")
    sub.add_argument("--minute-controls", action="store_true", help="Add matched and individual listing accounts")
    sub.add_argument("--minute-limit", type=int, help="Last 0 to 100 events per pooled account (default 5)")
    sub.add_argument("--minute-record", type=Path, help="Require exact agreement with a saved intraday report")


def _minutes(args):
    from .minute_replay import replay_intraday
    from .validation import _read
    if args.minute_panel is None:
        if (args.minute_policy or args.minute_controls or args.minute_record or args.minute_limit is not None):
            raise ValueError("Supply --minute-panel with intraday settings")
        return None
    record = None
    if args.minute_record:
        record = _read(args.minute_record)
        if not isinstance(record, dict):
            raise ValueError("Expected a saved intraday report")
    return replay_intraday(_read(args.minute_panel, limit=64_000_000),
                           policy=args.minute_policy or "delayed", controls=args.minute_controls,
                           retry_after_receipt=args.retry_after_receipt,
                           detail_limit=5 if args.minute_limit is None else args.minute_limit, record=record)


def parser():
    root = argparse.ArgumentParser(prog="stock-pick-lab", description=__doc__)
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Generate fictional market data or a forecast study")
    demo.add_argument("--output", type=Path, required=True)
    demo.add_argument("--market", choices=DEMO_MARKETS, default="india")
    demo.add_argument("--compress", action="store_true", help="Store fictional forecast reservations as gzip")
    demo.add_argument("--format", choices=("csv", "evidence", "forecasts", "funded", "joint", "intraday",
                                          "stops", "stop-controls", "horizons", "horizon-replay", "interrupted",
                                          "quotes", "risk", "risk-sizing", "risk-trades", "risk-volume",
                                          "risk-correlation", "risk-window", "entry-review", "sales", "forecast-sales", "sale-chain",
                                          "sale-approvals", "minute-panel", "renames", "market-replay",
                                          "slot-replay", "bonus-replay", "paired-replay", "participation", "stop-fills",
                                          "date-controls", "ranking", "trial"),
                      default="csv")
    minutes = commands.add_parser("audit-intraday", help="Verify a recorded setup against local minute bars")
    minutes.add_argument("--input", type=Path, required=True)
    outcomes = commands.add_parser("review-outcomes", help="Check issuer overlap and prior use of historical outcomes")
    outcomes.add_argument("--input", type=Path, required=True)
    panel = commands.add_parser("replay-intraday", help="Compare candidates, rejections and sales on minute evidence")
    panel.add_argument("--input", dest="minute_panel", type=Path, required=True)
    panel.add_argument("--output", type=Path, help="Save a new replay report without replacing any file")
    panel.add_argument("--retry-after-receipt", action="store_true",
                       help="Require exit retry openings to follow the first refusal receipt")
    _minute_options(panel)
    importer = commands.add_parser("collect", help="Normalize local CSV exports")
    importer.add_argument("inputs", type=Path, nargs="+")
    importer.add_argument("--output", type=Path, required=True)
    importer.add_argument("--ticker", help="Assign EXCHANGE:SYMBOL to single-instrument files")
    importer.add_argument("--reuse", action="store_true", help="Accept an identical existing output")
    extend = commands.add_parser("extend-evidence", help="Combine overlapping or incremental local evidence")
    extend.add_argument("--base", type=Path, required=True)
    extend.add_argument("--batch", type=Path, required=True)
    extend.add_argument("--output", type=Path, required=True)
    news = commands.add_parser("import-news", help="Add reviewed local RSS or Atom stories to new evidence")
    news.add_argument("--base", type=Path, required=True)
    news.add_argument("--plan", type=Path, required=True)
    news.add_argument("--output", type=Path, required=True)
    news.add_argument("--fork-history", action="store_true",
                      help="Allow earlier claims in a separate retrospective study")
    release = commands.add_parser("verify-release", help="Compare an economic record with a retained wheel offline")
    release.add_argument("--record", required=True, type=Path, help="Economic snapshot, study or forecast plan")
    release.add_argument("--wheel", required=True, type=Path, help="Local Stock Pick Lab wheel")
    audit = commands.add_parser("audit-forward", help="Inspect every selected session without scoring the snapshot")
    audit.add_argument("--evidence", type=Path, required=True)
    audit.add_argument("--snapshot", type=Path, required=True)
    audit.add_argument("--as-of", required=True, type=_day)
    audit.add_argument("--selector", choices=("legacy", "full"), default="legacy")
    audit.add_argument("--min-turnover", type=float, default=0.0)
    audit.add_argument("--serve", action="store_true", help="Expose only the fixed audit via read-only MCP")
    exposure = commands.add_parser("exposure", help="Value issuer exposure across venues at one cutoff")
    exposure.add_argument("--manifest", required=True, type=Path)
    exposure.add_argument("--evidence", required=True, type=Path, nargs="+")
    exposure.add_argument("--as-of", required=True, help="Common valuation instant with UTC offset")
    direction = commands.add_parser("review-direction", help="Evaluate five-session price forecasts")
    direction.add_argument("--manifest", required=True, type=Path)
    direction.add_argument("--recent-errors", action="store_true",
                           help="Check delayed forecast corrections without changing rankings")
    trial = commands.add_parser("review-trial", help="Check frozen forecasts and label maturity")
    trial.add_argument("--manifest", required=True, type=Path)
    destination = trial.add_mutually_exclusive_group()
    destination.add_argument("--checkpoint", type=Path, help="Record the review and skip unchanged evidence")
    destination.add_argument("--trial-dashboard", type=Path, help="Write a new offline probability review")
    ordering = commands.add_parser("review-ranking", help="Audit same-date ordering and missing sales")
    ordering.add_argument("--manifest", required=True, type=Path)
    ordering.add_argument("--ranking-dashboard", type=Path, help="Create a new offline HTML comparison")
    install = commands.add_parser("setup", help="Preview or apply an agent project rule")
    install.add_argument("--agent", required=True, choices=AGENTS)
    install.add_argument("--project", type=Path, default=Path.cwd())
    install.add_argument("--apply", action="store_true")
    install.add_argument("--undo", action="store_true")
    install.add_argument("--skill", action="store_true", help="Install the Codex or Claude skill alone")
    for name, help_text in (
        ("overview", "Report coverage and market breadth"),
        ("data-health", "Audit the configured data and coverage"),
        ("explain-rejection", "Inspect a listing and its eligibility checks"),
        ("paper-plan", "Estimate a conditional five-session research position"),
        ("compare-strategies", "Compare controls, shared capital and cost stress"),
        ("dashboard", "Write an offline benchmark dashboard or a standalone SVG chart"),
        ("review-notices", "Compare two delayed issuer reviews with the original funded simulation"),
        ("review-reactions", "Measure price responses after dated filings and news"),
        ("review-sales", "Separate simulated price moves, charges and settled distributions"),
        ("review-quotes", "Compare fresh independent price observations for the same listings"),
        ("review-risk", "Review paired portfolio valuations, loss limits and a proposed paper entry"),
        ("screen", "Rank stocks and explain exclusions"),
        ("pick-stocks", "Compare recent reports, forecasts, direction changes and conditional risk levels"),
        ("analyze", "Explain one listing in detail"),
        ("backtest", "Evaluate historical decisions"),
        ("capture", "Record the complete candidate set for a later comparison"),
        ("evaluate", "Score a recorded screen against subsequent bars"),
        ("review-archive", "Compare multiple saved five-session screens"),
        ("prepare-study", "Freeze a prospective calendar and top-three study settings"),
        ("review-study", "Check a complete schedule against external witness receipts"),
        ("prepare-stops", "Freeze an annual stop-distance experiment before fitting"),
        ("review-stops", "Compare price-only and stop-aware models on matched historical sales"),
        ("prepare-forecasts", "Freeze a schedule and an external model identity before collecting scores"),
        ("reserve-forecast", "Record the entire scored population and refusals before entry"),
        ("forecast-calendar", "Inspect the next opening and available five, 15 and 90 session windows"),
        ("review-renames", "Compare historical five-session screens around documented ticker changes"),
        ("forecast-capacity", "Estimate full study storage and coverage of later price dates"),
        ("forecast-status", "Check deadlines, pending outcomes and space for a forecast"),
        ("review-forecasts", "Compare reserved shortlists after maturity and audit missed dates"),
        ("replay-horizons", "Replay independent 15- and 90-session sales on the original ranked stocks"),
        ("serve", "Expose the configured data to an MCP client over stdio"),
    ):
        sub = commands.add_parser(name, help=help_text)
        source = sub.add_mutually_exclusive_group(required=True)
        forecast = name in {"prepare-forecasts", "reserve-forecast", "review-forecasts", "forecast-status",
                            "replay-horizons"}
        if not forecast and name not in {"prepare-study", "review-study", "review-notices",
                                         "prepare-stops", "review-stops", "review-quotes", "review-reactions",
                                         "review-sales", "review-risk", "forecast-calendar", "forecast-capacity",
                                         "review-renames"}:
            source.add_argument("--data", type=Path, help="Local daily OHLCV CSV")
        source.add_argument("--evidence", type=Path, help="Versioned local evidence JSON")
        sub.add_argument("--selector", choices=("legacy", "full"), default="legacy")
        if name in {"overview", "pick-stocks", "serve"}:
            sub.add_argument("--market-context", action="store_true",
                             help="Explain previous and same-session market conditions without changing ranks")
            sub.add_argument("--breadth-context", action="store_true",
                             help="Show prior 50- and 200-session equity participation without changing ranks")
        if name == "forecast-calendar":
            sub.add_argument("--worksheet", type=Path, help="Check annual closure records and missing dates")
        if name == "review-renames":
            sub.set_defaults(selector="full")
        if name in {"review-renames", "serve"}:
            sub.add_argument("--renames", type=Path, required=name == "review-renames",
                             help="Dated security changes for a separate full-selector comparison")
        if name == "dashboard":
            source.add_argument("--demo", choices=DEMO_MARKETS, help="Use a fictional CSV market")
            sub.add_argument("--output", type=Path, default=Path("stocklab.html"), help="New .html or .svg file")
        sub.add_argument("--as-of", required=name != "dashboard", type=_session_date,
                         help="Completed session date YYYY-MM-DD in exchange time")
        sub.add_argument("--exchange", help="One venue, required for mixed files")
        sub.add_argument("--benchmark", help="Optional INDEX:SYMBOL in the same CSV")
        sub.add_argument("--min-turnover", type=float, default=0,
                         help="Minimum 20-day average close times volume in file units")
        if name == "capture":
            sub.add_argument("--output", required=True, type=Path)
            sub.add_argument("--policy", choices=("target", "economic"),
                             help="Defaults to target for CSV and economic for evidence")
        if name == "review-notices":
            sub.add_argument("--notices", required=True, type=Path)
        if name in {"review-risk", "serve"}:
            sub.add_argument("--risk-book", type=Path, required=name == "review-risk",
                             help="Frozen paper account and paired quote snapshots for this session")
            sub.add_argument("--prior-risk-id", help="Verify a previously retained risk review prefix")
            sub.add_argument("--risk-at", help="Check the last shared proposal window at an offset-aware timestamp")
        if name in {"review-quotes", "data-health", "analyze", "serve", "pick-stocks"}:
            sub.add_argument("--quotes", required=name == "review-quotes", type=Path,
                             help="Two local quote reports for this session")
            sub.add_argument("--max-gap-pct", help="Quote discrepancy threshold in percent (default 2)")
        if name in {"paper-plan", "pick-stocks"}:
            sub.add_argument("--gross-move-pct", type=float,
                             help="Hypothetical percentage move from raw open to sale for a cost comparison")
        if name in {"evaluate", "serve", "reserve-forecast"}:
            sub.add_argument("--snapshot", required=name != "serve", type=Path)
        if name == "serve":
            sub.add_argument("--forecast-capacity", action="store_true",
                             help="Allow read-only capacity estimates on the startup evidence or book")
            sub.add_argument("--forecast-review", action="store_true",
                             help="Enable a read-only review of reserved five-session forecasts")
            sub.add_argument("--minute-panel", type=Path, help="Preload a separate historical minute comparison")
            _minute_options(sub)
            sub.add_argument("--reactions", action="store_true",
                             help="Enable read-only historical filing and news response summaries")
            sub.add_argument("--horizon-replay", action="store_true",
                             help="Enable a read-only historical comparison on a configured horizon book")
            sub.add_argument("--outcomes", type=Path, help="Separate historical outcome and training receipts to audit")
            sub.add_argument("--ranking-manifest", type=Path, help="Preload a separate archived ranking comparison")
            sub.add_argument("--trial-manifest", type=Path, help="Preload a separate frozen probability trial")
        if name in {"review-reactions", "serve"}:
            sub.add_argument("--reaction-limit", type=int, help="Latest 0 to 100 groups per sample (default 20)")
        if name == "review-reactions":
            sub.add_argument("--reaction-dashboard", type=Path, metavar="FILE.html",
                             help="Write a new offline comparison of close and opening returns")
        if name in {"review-sales", "serve"}:
            sub.add_argument("--paper-sales", type=Path, required=name == "review-sales",
                             help="Local book of simulated fill receipts")
            sub.add_argument("--sales-limit", type=int, help="Latest 0 to 100 lots (default 20)")
        if name in {"replay-horizons", "serve"}:
            sub.add_argument("--retry-after-receipt", action="store_true",
                             help="Require retry openings to follow refusal receipts in all configured replays")
            sub.add_argument("--recover-sales", action="store_true",
                             help="Compare completed sales before a later price gap on a separate historical sample")
            sub.add_argument("--positive-feedback", action="store_true",
                             help="Test earlier positive calls against the unmodified score refit")
            sub.add_argument("--profit-review", action="store_true",
                             help="Compare holding with a next-opening exit after the first profitable swing close")
            sub.add_argument("--release-before", type=_session_date, metavar="YYYY-MM-DD",
                             help="Separate historical forecasts whose entire window ended before this local date")
            sub.add_argument("--rank-review", action="store_true",
                             help="Compare profit and direction ranks with uniform selection using --release-before")
            sub.add_argument("--paired-orders", action="store_true",
                             help="Compare price and order profit rankings on the same dates with --release-before")
            sub.add_argument("--participation-panel", type=Path, metavar="PATH",
                             help="Compare cash estimates using prior venue participation from local evidence JSON "
                                  "with --cash-from and --release-before")
            sub.add_argument("--two-stage-cash", action="store_true",
                             help="Compare direct cash with purchase probability times net cash on completed sales "
                                  "using --cash-from and --release-before")
            sub.add_argument("--hold-review", action="store_true",
                             help="Compare fifth-session exit requests with --cash-reservations")
            sub.add_argument("--exit-windows", action="store_true",
                             help="Compare rolling fifth-close forecasts and swing coverage with --hold-review")
            sub.add_argument("--qualification-history", action="store_true",
                             help="Compare positional picks using prior qualifications over 90 sessions")
            sub.add_argument("--cash-reservations", action="store_true",
                             help="Compare first choices competing for shared cash across both horizons")
            sub.add_argument("--cash-from", type=_session_date, metavar="YYYY-MM-DD",
                             help="Start comparing cash estimates on this local date before --release-before")
            sub.add_argument("--participation-pin", metavar="SHA256",
                             help="Require the same participation digest as a previous comparison")
            sub.add_argument("--forecast-deviation", action="store_true",
                             help="Compare delayed forecast corrections against each estimate's training prior")
            sub.add_argument("--training-spacing", action="store_true",
                             help="Test one training window per issuer and compare a delayed control")
            sub.add_argument("--gross-correction", action="store_true",
                             help="Enable training spacing and test revised gross returns at the same cost hurdle")
            sub.add_argument("--stop-correction", action="store_true",
                             help="Compare a stop-scaled return forecast with original and percentage estimates")
            sub.add_argument("--recency", action="store_true",
                             help="Compare equal date weights with a 365-day half-life on earlier released sales")
            sub.add_argument("--breadth-gap", action="store_true",
                             help="Test the previous session's difference in short and long equity participation")
            sub.add_argument("--order-review", action="store_true",
                             help="With --funded-horizons, trace proposed quantities, fees and refusals")
            sub.add_argument("--account-dependence", action="store_true",
                             help="With --funded-horizons, replay without each issuer and signal quarter")
            if name == "replay-horizons":
                sub.add_argument("--benchmark-summary", action="store_true",
                                 help="Compare direction and profit calls with baselines, sales and optional accounts")
                sub.add_argument("--hold-summary", action="store_true",
                                 help="Show only the fifth-close comparison from --hold-review")
                sub.add_argument("--exit-summary", action="store_true",
                                 help="Show only the exit window comparison from --exit-windows")
                sub.add_argument("--qualification-summary", action="store_true",
                                 help="Show only the ranking comparison from --qualification-history")
                sub.add_argument("--reservation-summary", action="store_true",
                                 help="Show only the funded comparison from --cash-reservations")
                sub.add_argument("--cash-summary", action="store_true",
                                 help="Show the eight historical cases for --participation-panel or --two-stage-cash")
                sub.add_argument("--order-dashboard", type=Path, metavar="FILE.html",
                                 help="Save a new offline funded comparison and include the order review")
            sub.add_argument("--quantity-model", action="store_true",
                             help="Price a proposed quantity using earlier years of protected sales")
            sub.add_argument("--opening-cap", action="store_true",
                             help="With --funded-horizons, test refusing entries above the adjusted signal close")
            sub.add_argument("--peer-momentum", action="store_true",
                             help="Compare frozen forecasts with prior market and peer momentum corrections")
            sub.add_argument("--rsi-momentum", action="store_true",
                             help="Test five-session RSI changes against the recovered sale comparison")
            sub.add_argument("--funded-horizons", action="store_true",
                             help="Compare original and confirmed accounts, including cash per pick at both costs")
            sub.add_argument("--slot-study", action="store_true",
                             help="Test probability and cost checks before taking three funded offers")
            sub.add_argument("--market-filter", action="store_true",
                             help="Compare two historical index and breadth rules on funded proposals")
            sub.add_argument("--notices", type=Path, help="Optional dated issuer notices for funded accounts")
            sub.add_argument("--allocation", choices=("rank", "skip", "optimize"))
            sub.add_argument("--stop-case", choices=("standard", "adverse"))
            sub.add_argument("--stop-fill-review", action="store_true",
                             help="Replay intraday stops at the session low while preserving opening gaps")
            sub.add_argument("--date-controls", action="store_true",
                             help="Separate skipped dates from stock filtering and compare quarterly timing")
            sub.add_argument("--review-delay", choices=("first_close", "second_close"))
            sub.add_argument("--split-on", type=_session_date, help="Start a second signal cohort with fresh cash")
            sub.add_argument("--scenario-grid", action="store_true",
                             help="Compare all supported allocations, stops and supplied issuer review schedules")
            sub.add_argument("--reservation-set-id", help="Check the exact reservation set from review-forecasts")
            sub.add_argument("--detail-limit", type=int, help="Last 0 to 100 mature rows per horizon (default 20)")
        if name in {"serve", "pick-stocks", "review-sales"}:
            sub.add_argument("--book", type=Path, help="Preload a private forecast directory with --study-id")
            sub.add_argument("--study-id", help="Pinned SHA-256 of the forecast plan")
        if name == "pick-stocks":
            sub.add_argument("--retry-after-receipt", action="store_true",
                             help="Use receipt-based retries in the horizon comparisons")
            sub.add_argument("--order-size", type=int,
                             help="Compare net profit estimates for this many shares at both decisions")
            sub.add_argument("--ticker", help="Inspect one EXCHANGE:SYMBOL, including excluded stocks")
            sub.add_argument("--limit", type=int, default=5)
            sub.add_argument("--basis", choices=BASES, default="combined")
            sub.add_argument("--call-filter", choices=CALL_FILTERS, default="any",
                             help="Compare membership of the original rise calls across two recorded dates")
            sub.add_argument("--rsi-trend", choices=RSI_TRENDS, default="any",
                             help="Filter on the five-session change in 14-change RSI without changing forecasts")
            sub.add_argument("--require-entry-review", action="store_true",
                             help="Require next-session action coverage and time for a quote before expiry")
            sub.add_argument("--limit-extension", action="store_true",
                             help="Keep WATCH closes at or below the previous 20-close mean plus three ATR14")
            sub.add_argument("--affordable-first", action="store_true",
                             help="Check individual lot size and net target before assigning contested shortlist slots")
            sub.add_argument("--keep-slot", dest="keep_slots", action="append", metavar="REF",
                             help="Recheck a same-decision slot reference with --affordable-first (repeat per name)")
            sub.add_argument("--pick-dashboard", type=Path, metavar="FILE.html",
                             help="Write a new offline shortlist report with --affordable-first")
            sub.add_argument("--horizon", choices=HORIZON_CHOICES, default="any",
                             help="View recorded 15- or 90-session estimates in direction model rank order")
            sub.add_argument("--sector-review", choices=SECTOR_REVIEWS, default="any",
                             help="Filter by the sector classification review at the signal cutoff")
            sub.add_argument("--horizon-filter", choices=HORIZON_FILTERS, default="any",
                             help="Filter judgments for the selected horizon without changing the rank")
            sub.add_argument("--feedback-filter", choices=FEEDBACK_FILTERS, default="any",
                             help="Compare prior and current feedback estimates for a selected horizon")
            sub.add_argument("--direction", choices=DIRECTIONS, default="any")
            sub.add_argument("--previous-direction", choices=DIRECTIONS, default="any")
            sub.add_argument("--prior-accuracy", choices=ACCURACIES, default="any",
                             help="Direction prediction on the last fully elapsed study window")
            sub.add_argument("--prior-result", choices=RESULTS, default="any",
                             help="After-cost positive call outcome on the last fully elapsed study window")
            sub.add_argument("--prior-sale", choices=PRIOR_SALES, default="any",
                             help="Last elapsed independent sale outcome, including non-calls")
            sub.add_argument("--prior-sale-accuracy", choices=ACCURACIES, default="any",
                             help="Was the latest mature sale-above-entry estimate correct?")
            sub.add_argument("--prior-profit-accuracy", choices=ACCURACIES, default="any",
                             help="Was the latest mature after-cost win estimate correct?")
            sub.add_argument("--change", choices=CHANGES, default="any")
            sub.add_argument("--updated", choices=UPDATES, default="any")
            sub.add_argument("--compare-sessions", type=int, help="Look back this many trading sessions")
            sub.add_argument("--report-days", type=int, default=120)
            sub.add_argument("--news-days", type=int, default=7)
            sub.add_argument("--min-rise-probability", type=float, help="Require a recorded score from 0 to 1")
            sub.add_argument("--profit-filter", choices=PROFIT_FILTERS, default="any",
                             help="Inspect separate net-profit forecasts and original funded offers")
            sub.add_argument("--min-profit-probability", type=float, help="Minimum recorded probability of a net win")
            sub.add_argument("--max-stop-sigma", type=checked_float,
                             help="Maximum planned stop distance in daily volatility units")
            sub.add_argument("--reward-risk", type=float, default=2.0)
        if forecast:
            sub.add_argument("--book", required=True, type=Path, help="Private forecast directory")
            if name == "prepare-forecasts":
                sub.add_argument("--compress", action="store_true", help="Store forecast reservations as gzip")
                sub.add_argument("--model-id", required=True, help="SHA-256 of the frozen model")
                sub.add_argument("--trained-through", type=_session_date, required=True)
                sub.add_argument("--rise-prior", type=float, required=True)
                sub.add_argument("--profit-reference", type=Path,
                                 help="Freeze a separate net-profit and sale-price study from training counts")
                sub.add_argument("--horizon-models", type=Path,
                                 help="Freeze separate 15- and 90-session estimates on the direction ranking")
                sub.add_argument("--joint", action="store_true",
                                 help="Also test the joint profit and sale-price filter (requires --profit-reference)")
                sub.add_argument("--cadence", type=int, choices=(1, 5), default=5)
            else:
                sub.add_argument("--study-id", required=True)
            if name == "reserve-forecast":
                sub.add_argument("--forecasts", required=True, type=Path)
            if name == "forecast-status":
                sub.add_argument("--snapshot", type=Path)
                sub.add_argument("--forecasts", type=Path)
        if name == "forecast-capacity":
            sub.add_argument("--book", type=Path, help="Verified book for retained-size projections")
            sub.add_argument("--study-id", help="Pinned SHA-256 of the original plan")
            sub.add_argument("--windows", type=int, help="Proposed signals for a new study")
            sub.add_argument("--cadence", type=int, choices=(1, 5), help="Sessions between new signals (default 5)")
            sub.add_argument("--candidate-rows", type=int, help="Full population per new reservation")
            sub.add_argument("--reservation-bytes", type=int, help="Bytes per original, excluding the receipt")
            sub.add_argument("--stored-bytes", type=int, help="Projected compressed bytes per reservation")
            sub.add_argument("--free-bytes", type=int, help="Usable additional space after existing files and reserve")
            sub.add_argument("--source-bytes", type=int, help="Price and evidence growth per future venue session")
            sub.add_argument("--source-metadata-bytes", type=int,
                             help="Extra bytes kept with each future price update, such as a manifest")
            sub.add_argument("--source-scratch-bytes", type=int,
                             help="Temporary bytes for one price update, released before recording a forecast")
            sub.add_argument("--source-free-bytes", type=int, help="Optional separate space for evidence growth")
        if name in {"review-forecasts", "serve"}:
            sub.add_argument("--receipts", type=Path)
            sub.add_argument("--witness-key", help="Independently pinned public key as lowercase hex")
            sub.add_argument("--window-limit", type=int, help="Latest 0 to 100 five-session windows (default 10)")
            sub.add_argument("--signal-date", type=_session_date, help="Show one elapsed signal without filtering totals")
        if name in {"prepare-study", "prepare-forecasts", "prepare-stops"}:
            sub.add_argument("--windows", required=True, type=int)
            sub.add_argument("--capital", type=float, default=100000.0)
        if name in {"prepare-study", "prepare-stops"}:
            sub.add_argument("--output", required=True, type=Path)
        if name in {"prepare-stops", "review-stops"}:
            sub.add_argument("--reference-book", type=Path, help="Recorded joint forecasts for the same calendar")
        if name == "prepare-stops":
            sub.add_argument("--reference-id", help="Study ID of the joint forecast book to freeze as a comparison")
            sub.add_argument("--reference-set-id", help="Also pin a previously audited set of forecast receipts")
            sub.add_argument("--holdout-start", required=True, type=_session_date,
                             help="First protected date, after all scheduled exits")
        if name in {"review-study", "review-stops"}:
            sub.add_argument("--study", required=True, type=Path)
            sub.add_argument("--study-id", required=True)
        if name == "review-study":
            sub.add_argument("--receipts", required=True, type=Path)
            sub.add_argument("--witness-key", required=True, help="Pinned public key as lowercase hex")
        if name in {"review-archive", "review-study"}:
            sub.add_argument("--snapshots", required=True, nargs="+", type=Path)
        if name in {"analyze", "explain-rejection", "paper-plan"}:
            sub.add_argument("--ticker", required=True, help="EXCHANGE:SYMBOL")
        if name in {"screen", "backtest", "capture"}:
            sub.add_argument("--limit", type=int, default=5 if name == "screen" else 3)
        if name in {"backtest", "capture"}:
            sub.add_argument("--horizon", type=int, default=5)
        if name in {"capture", "compare-strategies", "paper-plan", "review-notices", "pick-stocks", "dashboard"}:
            sub.add_argument("--capital", type=float, help="Research budget in local currency")
        if name in {"backtest", "capture", "compare-strategies", "paper-plan", "review-notices", "pick-stocks",
                    "dashboard"}:
            sub.add_argument("--cost-bps", type=float, default=20.0 if name == "backtest" else None,
                             help="Round-trip basis points, plus slippage for the economic policy")
    return root


def run(args):
    for name in ("output", "checkpoint", "pick_dashboard", "order_dashboard", "ranking_dashboard",
                 "trial_dashboard", "reaction_dashboard"):
        if (output := getattr(args, name, None)) is not None:
            _outside_forecast_book(output)
    if args.command == "prepare-forecasts":
        _outside_forecast_book(args.book)
    if args.command == "audit-forward":
        from .forward_audit import audit_forward
        report = audit_forward(args.evidence, args.snapshot, args.as_of,
                               selector=args.selector, min_turnover=args.min_turnover)
        if args.serve:
            from .server import serve_forward_audit
            return serve_forward_audit(report)
        return report
    if args.command == "demo":
        forecast_demo = args.format in ("forecasts", "funded", "joint", "stop-controls", "horizons",
                                        "horizon-replay", "interrupted", "market-replay", "slot-replay", "bonus-replay",
                                        "paired-replay", "participation", "stop-fills")
        if args.compress and not forecast_demo:
            raise ValueError("Use --compress with a forecast book demo")
        if args.format == "trial":
            from .validation import write_trial_demo
            return write_trial_demo(args.output, args.market)
        if args.format == "date-controls":
            from .demo import write_date_demo
            return write_date_demo(args.output, args.market)
        if args.format == "ranking":
            from .ranking import write_ranking_demo
            return write_ranking_demo(args.output, args.market)
        if args.format == "renames":
            from .renames import write_rename_demo
            return write_rename_demo(args.output, args.market)
        if args.format == "forecast-sales":
            from .forecast_sales import write_linked_demo
            return write_linked_demo(args.output, args.market)
        if args.format == "sales":
            from .paper_sales import write_sales_demo
            return write_sales_demo(args.output, args.market)
        if args.format in ("sale-chain", "sale-approvals"):
            from .sale_chain import write_chain_demo
            return write_chain_demo(args.output, args.market, approvals=args.format == "sale-approvals")
        if args.format == "stops":
            from .stop_demo import write_stop_demo
            return write_stop_demo(args.output, args.market)
        if args.format == "quotes":
            from .quotes import write_quote_demo
            return write_quote_demo(args.output, args.market)
        if args.format in {"risk", "risk-sizing", "risk-trades", "risk-volume", "risk-correlation", "risk-window"}:
            from .portfolio_risk import write_risk_demo
            return write_risk_demo(args.output, args.market, sizing=args.format != "risk",
                                   trades=args.format == "risk-trades", volume=args.format == "risk-volume",
                                   correlation=args.format == "risk-correlation", window=args.format == "risk-window")
        if forecast_demo:
            from .forecasts import write_forecast_demo
            return write_forecast_demo(args.output, args.market, funded=args.format == "funded",
                                       joint=args.format == "joint", stops=args.format == "stop-controls",
                                       horizons=args.format == "horizons", replay=args.format == "horizon-replay",
                                       market_filter=args.format == "market-replay",
                                       slot_study=args.format == "slot-replay",
                                       participation=args.format == "participation",
                                       paired=args.format == "paired-replay",
                                       stop_fills=args.format == "stop-fills",
                                       bonus_replay=args.format == "bonus-replay",
                                       interrupted=args.format == "interrupted", compress=args.compress)
        if args.format == "minute-panel":
            from .minute_panel import demo_panel
            data = demo_panel(args.market)
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(data, stream, separators=(",", ":"), allow_nan=False)
            return {"synthetic": True, "input": str(args.output), "exchange": data["exchange"],
                    "test_start": data["test_start"]}
        if args.format == "intraday":
            from .intraday import demo_intraday
            data = demo_intraday(args.market)
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(data, stream, indent=2, allow_nan=False)
            return {"synthetic": True, "input": str(args.output), "ticker": data["ticker"]}
        if args.format in {"evidence", "entry-review"}:
            from .demo import write_evidence_demo
            return write_evidence_demo(args.output, args.market, entry_review=args.format == "entry-review")
        return write_demo(args.output, args.market)
    if args.command == "audit-intraday":
        from .intraday import audit_intraday
        from .validation import _read
        return audit_intraday(_read(args.input))
    if args.command == "replay-intraday":
        report = _minutes(args)
        if args.output:
            from .validation import _encode
            payload = _encode(report)
            with args.output.open("xb") as stream:
                stream.write(payload)
        return report
    if args.command == "review-outcomes":
        from .outcome_links import review_outcomes
        return review_outcomes(args.input)
    if args.command == "collect":
        return collect(args.inputs, args.output, args.ticker, reuse=args.reuse)
    if args.command == "extend-evidence":
        from .collection import extend_evidence
        return extend_evidence(args.base, args.batch, args.output)
    if args.command == "import-news":
        from .news_import import import_news
        return import_news(args.base, args.plan, args.output, fork_history=args.fork_history)
    if args.command == "verify-release":
        from .release import verify_release
        return verify_release(args.record, args.wheel)
    if args.command == "exposure":
        from .exposure import portfolio_exposure
        return portfolio_exposure(args.manifest, args.evidence, args.as_of)
    if args.command == "review-direction":
        from .direction import review_direction
        return review_direction(args.manifest, recent_errors=args.recent_errors)
    if args.command == "review-trial":
        from .validation import review_file, review_manifest
        if args.checkpoint is not None:
            return review_file(args.manifest, args.checkpoint)
        report = review_manifest(args.manifest)
        if args.trial_dashboard is not None:
            from .trial_dashboard import write_trial_dashboard
            write_trial_dashboard(report, args.trial_dashboard)
        return report
    if args.command == "review-ranking":
        from .ranking import review_ranking
        report = review_ranking(args.manifest)
        if args.ranking_dashboard is not None:
            from .ranking_dashboard import write_ranking_dashboard
            write_ranking_dashboard(report, args.ranking_dashboard)
        return report
    if args.command == "setup":
        action = setup_skill if args.skill else setup
        if args.apply:
            preview = action(args.project, args.agent, undo=args.undo)
            _outside_forecast_book(Path(preview["path"]))
        return action(args.project, args.agent, args.apply, args.undo)
    if args.command == "dashboard" and args.demo:
        from tempfile import TemporaryDirectory
        if args.exchange or args.benchmark:
            raise ValueError("The demo supplies its own exchange and benchmark")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "demo.csv"
            demo = write_demo(path, args.demo)
            return run(argparse.Namespace(**{**vars(args), "data": path, "benchmark": demo["benchmark"],
                                             "demo": None, "as_of": args.as_of or _day(demo["last_date"])}))
    if args.command == "dashboard" and args.as_of is None:
        raise ValueError("Specify --as-of for local data")
    if args.command == "replay-horizons" and args.exit_summary and not args.exit_windows:
        raise ValueError("Use --exit-summary with --exit-windows")
    if args.command in {"replay-horizons", "serve"} and args.exit_windows and not args.hold_review:
        raise ValueError("Use --exit-windows with --hold-review")
    if args.command == "replay-horizons" and args.hold_summary and not args.hold_review:
        raise ValueError("Use --hold-summary with --hold-review")
    if args.command in {"replay-horizons", "serve"} and args.hold_review and not args.cash_reservations:
        raise ValueError("Use --hold-review with --cash-reservations")
    if args.command == "replay-horizons" and args.qualification_summary and not args.qualification_history:
        raise ValueError("Use --qualification-summary with --qualification-history")
    if args.command == "replay-horizons" and args.reservation_summary and not args.cash_reservations:
        raise ValueError("Use --reservation-summary with --cash-reservations")
    if args.command == "replay-horizons" and sum((args.benchmark_summary, args.cash_summary,
                                                 args.reservation_summary, args.qualification_summary,
                                                 args.hold_summary, args.exit_summary)) > 1:
        raise ValueError("Choose one summary per replay")
    if (args.command in {"replay-horizons", "serve"} and args.qualification_history
            and not args.two_stage_cash and args.participation_panel is None):
        raise ValueError("Use --qualification-history with --two-stage-cash or --participation-panel")
    if (args.command in {"replay-horizons", "serve"} and args.cash_reservations
            and not args.two_stage_cash and args.participation_panel is None):
        raise ValueError("Use --cash-reservations with --two-stage-cash or --participation-panel")
    if (args.command == "replay-horizons" and args.cash_summary
            and args.participation_panel is None and not args.two_stage_cash):
        raise ValueError("Use --cash-summary with --participation-panel or --two-stage-cash")
    if args.command in {"replay-horizons", "serve"} and (
            args.two_stage_cash or args.participation_panel is not None
            or args.cash_from is not None or args.participation_pin is not None):
        if args.command == "serve" and not args.horizon_replay:
            raise ValueError("Specify --horizon-replay with cash comparison settings")
        from .horizon_replay import _participation_options
        _participation_options(args.participation_panel is not None, args.cash_from, args.release_before,
                               args.participation_pin, args.two_stage_cash)
    if args.evidence:
        evidence = load_evidence(args.evidence, args.as_of)
        for flag, expected in (("exchange", evidence.exchange), ("benchmark", evidence.benchmark)):
            actual = getattr(args, flag)
            if actual is not None and actual.strip().upper() != expected:
                raise ValueError(f"--{flag} disagrees with evidence")
        market = evidence.market(args.min_turnover, selector=args.selector)
    else:
        market = Market(read_bars(args.data), args.as_of, args.benchmark, args.exchange,
                        args.min_turnover, selector=args.selector)
    market_fields = {}
    if getattr(args, "market_context", False) and args.command != "serve":
        from .market_filter import current_conditions
        market_fields["market_conditions"] = current_conditions(market)
    if getattr(args, "breadth_context", False) and args.command != "serve":
        from .breadth_input import breadth_input
        market_fields["prior_breadth"] = breadth_input(market)
    capital = 100000.0 if getattr(args, "capital", None) is None else args.capital
    quotes = None
    if getattr(args, "quotes", None) is not None:
        quotes = review_quotes(market, args.quotes, max_gap_pct=2 if args.max_gap_pct is None else args.max_gap_pct)
    elif getattr(args, "max_gap_pct", None) is not None:
        raise ValueError("Supply --quotes to set a quote threshold")
    risk = None
    if getattr(args, "risk_book", None) is not None:
        from .portfolio_risk import review_risk
        risk = review_risk(market, args.risk_book, prior_risk_id=args.prior_risk_id,
                           risk_at=getattr(args, "risk_at", None))
    elif getattr(args, "risk_at", None) is not None:
        raise ValueError("Supply --risk-book to use --risk-at")
    elif getattr(args, "prior_risk_id", None) is not None:
        raise ValueError("Supply --risk-book to verify a prior risk ID")
    if args.command == "review-risk":
        return risk
    if args.command == "forecast-calendar":
        from .forecast_calendar import forecast_calendar, load_worksheet
        return forecast_calendar(market, worksheet=load_worksheet(args.worksheet) if args.worksheet else None)
    renames = None
    if getattr(args, "renames", None) is not None:
        from .renames import review_renames
        from .validation import _read
        renames = review_renames(market, _read(args.renames))
        if args.command == "review-renames":
            return renames
    if args.command == "data-health":
        return attach_quotes(market.health(), quotes)
    if args.command == "explain-rejection":
        return market.explain(args.ticker)
    if args.command == "paper-plan":
        return paper_plan(market, args.ticker, args.cost_bps, capital, gross_move_pct=args.gross_move_pct)
    if args.command == "compare-strategies":
        return compare_strategies(market, args.cost_bps, capital)
    if args.command == "dashboard":
        from .dashboard import write_dashboard
        return write_dashboard(market, args.output, cost_bps=args.cost_bps, capital=args.capital)
    if args.command == "review-notices":
        from .notices import review_notices
        return review_notices(market, args.notices, args.cost_bps, capital)
    history = None
    if args.command in {"serve", "pick-stocks", "replay-horizons", "review-sales", "forecast-capacity"}:
        if (args.book is None) != (args.study_id is None):
            raise ValueError("Supply --book and --study-id together")
        if args.book:
            from .history import load_forecast_history
            history = load_forecast_history(market, args.book, args.study_id)
    if args.command == "forecast-capacity":
        from .forecast_capacity import forecast_capacity
        return forecast_capacity(market, history=history, windows=args.windows, cadence=args.cadence,
                                 candidate_rows=args.candidate_rows, reservation_bytes=args.reservation_bytes,
                                 stored_bytes=args.stored_bytes,
                                 free_bytes=args.free_bytes, source_bytes=args.source_bytes,
                                 source_metadata_bytes=args.source_metadata_bytes,
                                 source_scratch_bytes=args.source_scratch_bytes,
                                 source_free_bytes=args.source_free_bytes)
    sales = None
    if args.command in ("serve", "review-sales"):
        if args.paper_sales:
            from .paper_sales import review_sales
            sales = review_sales(market, args.paper_sales, history=history,
                                 allow_unlinked=args.command == "serve",
                                 detail_limit=20 if args.sales_limit is None else args.sales_limit)
            if args.command == "review-sales":
                return sales
        elif args.sales_limit is not None:
            raise ValueError("Use --paper-sales to specify a sales limit")
    reactions = None
    if args.command == "review-reactions" or args.command == "serve" and args.reactions:
        from .reactions import review_reactions
        reactions = review_reactions(market, detail_limit=20 if args.reaction_limit is None else args.reaction_limit)
        if args.command == "review-reactions":
            if args.reaction_dashboard is not None:
                from .reaction_dashboard import write_reaction_dashboard
                write_reaction_dashboard(reactions, args.reaction_dashboard)
            return reactions
    elif args.command == "serve" and args.reaction_limit is not None:
        raise ValueError("Enable --reactions to specify a reaction limit")
    if args.command == "review-quotes":
        return quotes
    if args.command == "capture":
        economic = args.policy == "economic" or (args.policy is None and bool(args.evidence))
        if not economic and args.capital is not None:
            raise ValueError("Use --policy economic to specify capital")
        return capture(market, args.output, args.limit, args.horizon, args.cost_bps,
                       economic=economic, capital=capital)
    if args.command == "evaluate":
        return evaluate(market, args.snapshot)
    if args.command == "review-archive":
        from .archive import review_archive
        return review_archive(market, args.snapshots)
    if args.command == "prepare-study":
        from .study import prepare_study
        return prepare_study(market, args.output, args.windows, args.capital)
    if args.command == "prepare-stops":
        from .stop_study import prepare_stops
        return prepare_stops(market, args.output, args.windows, args.holdout_start, capital,
                             reference_book=args.reference_book, reference_id=args.reference_id,
                             reference_set_id=args.reference_set_id)
    if args.command == "review-stops":
        from .stop_study import review_stops
        return review_stops(market, args.study, args.study_id, reference_book=args.reference_book)
    if args.command == "prepare-forecasts":
        from .forecasts import prepare_forecasts
        return prepare_forecasts(market, args.book, args.windows, args.model_id, args.trained_through,
                                 args.rise_prior, capital=capital, cadence=args.cadence,
                                 profit_reference=args.profit_reference, joint=args.joint,
                                 horizon_models=args.horizon_models, compress=args.compress)
    if args.command == "reserve-forecast":
        from .forecasts import reserve_forecast
        return reserve_forecast(market, args.book, args.study_id, args.snapshot, args.forecasts)
    if args.command == "forecast-status":
        from .forecasts import forecast_status
        return forecast_status(market, args.book, args.study_id, snapshot=args.snapshot, forecasts=args.forecasts)
    forecast_review = None
    if args.command in {"review-forecasts", "serve"}:
        if args.command == "review-forecasts" or args.forecast_review:
            from .forecasts import review_forecasts
            if args.book is None:
                raise ValueError("Supply --book and --study-id with --forecast-review")
            forecast_review = review_forecasts(market, args.book, args.study_id, receipts=args.receipts,
                                               witness_key=args.witness_key, signal_date=args.signal_date,
                                               window_limit=10 if args.window_limit is None else args.window_limit)
            if args.command == "review-forecasts":
                return forecast_review
        elif any(x is not None for x in (args.window_limit, args.signal_date, args.receipts, args.witness_key)):
            raise ValueError("Supply --forecast-review for five-session window or witness settings")
    if args.command == "review-study":
        from .study import review_study
        return review_study(market, args.study, args.receipts, args.snapshots,
                            args.study_id, args.witness_key)
    if args.command in {"serve", "pick-stocks", "replay-horizons"}:
        funding = None
        if args.command != "pick-stocks":
            dashboard = args.order_dashboard if args.command == "replay-horizons" else None
            if args.funded_horizons:
                if args.command == "serve" and not args.horizon_replay:
                    raise ValueError("Add --horizon-replay to enable funded scenarios")
                from .horizon_funding import FundingOptions
                funding = FundingOptions(allocation=args.allocation or "rank", stop=args.stop_case or "standard",
                                         review=args.review_delay or "first_close", notices=args.notices,
                                         split_on=args.split_on, grid=args.scenario_grid,
                                         stop_fill_review=args.stop_fill_review, date_controls=args.date_controls)
            elif any((args.opening_cap, args.market_filter, args.slot_study, args.scenario_grid, args.notices,
                      args.allocation, args.review_delay, args.stop_fill_review, args.date_controls,
                      args.stop_case, args.split_on, args.order_review, args.account_dependence, dashboard)):
                raise ValueError("Use --funded-horizons with shared account options")
        comparison = None
        feedback_index = None
        quantity_index = None
        if args.command == "replay-horizons" or args.command == "serve" and args.horizon_replay:
            from .horizon_replay import replay_horizons
            panel = None
            if args.participation_panel is not None:
                panel = load_evidence(args.participation_panel, args.as_of).market()
            if args.command == "serve" and args.positive_feedback:
                feedback_index = FeedbackIndex()
            if args.command == "serve" and args.quantity_model:
                quantity_index = QuantityIndex()
            comparison = replay_horizons(market, history, reservation_set_id=args.reservation_set_id,
                                         funding=funding, peer_momentum=args.peer_momentum,
                                         recover_sales=args.recover_sales, rsi_momentum=args.rsi_momentum,
                                         positive_feedback=args.positive_feedback, _feedback_index=feedback_index,
                                         profit_review=args.profit_review, release_before=args.release_before,
                                         rank_review=args.rank_review, paired_orders=args.paired_orders,
                                         participation_panel=panel, cash_from=args.cash_from,
                                         participation_pin=args.participation_pin, two_stage_cash=args.two_stage_cash,
                                         cash_reservations=args.cash_reservations,
                                         hold_review=args.hold_review, exit_windows=args.exit_windows,
                                         qualification_history=args.qualification_history,
                                         forecast_deviation=args.forecast_deviation,
                                         training_spacing=args.training_spacing,
                                         gross_correction=args.gross_correction,
                                         stop_correction=args.stop_correction, recency=args.recency,
                                         market_filter=args.market_filter, breadth_gap=args.breadth_gap,
                                         slot_study=args.slot_study,
                                         order_review=args.order_review or dashboard is not None,
                                         account_dependence=args.account_dependence,
                                         quantity_model=args.quantity_model, _quantity_index=quantity_index,
                                         opening_cap=args.opening_cap,
                                         retry_after_receipt=args.retry_after_receipt,
                                         detail_limit=args.detail_limit if args.detail_limit is not None else 20)
            if args.command == "replay-horizons":
                if dashboard is not None:
                    from .order_dashboard import write_order_dashboard
                    write_order_dashboard(comparison, dashboard)
                if args.exit_summary:
                    from .exit_windows import checked_windows
                    return checked_windows(comparison)
                if args.hold_summary:
                    from .hold_review import checked_hold
                    return checked_hold(comparison)
                if args.qualification_summary:
                    from .qualification_history import checked_history
                    return checked_history(comparison)
                if args.reservation_summary:
                    from .cash_reservations import checked_reservations
                    return checked_reservations(comparison)
                if args.cash_summary:
                    from .cash_replay import cash_summary
                    return cash_summary(comparison)
                if args.benchmark_summary:
                    from .horizon_benchmark import benchmark_summary
                    return benchmark_summary(comparison)
                return comparison
            if feedback_index is not None:
                feedback_index.bind(comparison)
        if args.command == "serve":
            if args.retry_after_receipt and comparison is None and not args.minute_panel:
                raise ValueError("Use --retry-after-receipt with --horizon-replay or --minute-panel")
            if comparison is None and (args.detail_limit is not None or args.reservation_set_id is not None
                                       or args.peer_momentum or args.recover_sales or args.rsi_momentum
                                       or args.positive_feedback or args.forecast_deviation or args.training_spacing
                                       or args.quantity_model or args.gross_correction or args.stop_correction
                                       or args.recency or args.breadth_gap or args.profit_review
                                       or args.rank_review or args.paired_orders or args.release_before is not None):
                raise ValueError("Specify --horizon-replay with historical replay settings")
            outcomes = None
            if args.outcomes:
                from .outcome_links import review_outcomes
                outcomes = review_outcomes(args.outcomes)
            ranking = None
            if args.ranking_manifest:
                from .ranking import review_ranking
                ranking = review_ranking(args.ranking_manifest)
            trial = None
            if args.trial_manifest:
                from .validation import review_manifest
                trial = review_manifest(args.trial_manifest)
            return serve(market, evaluate(market, args.snapshot) if args.snapshot else None,
                         trial=trial,
                         forecast_review=forecast_review, capacity_enabled=args.forecast_capacity,
                         history=history, quotes=quotes, horizon_replay=comparison, reactions=reactions, sales=sales,
                         risk=risk, renames=renames, market_context=args.market_context,
                         breadth_context=args.breadth_context, outcomes=outcomes, ranking=ranking,
                         minute_replay=_minutes(args), feedback_index=feedback_index, quantity_index=quantity_index)
        result = pick_stocks(market, history=history, ticker=args.ticker, limit=args.limit,
                             basis=args.basis, direction=args.direction, change=args.change, updated=args.updated,
                             previous_direction=args.previous_direction, compare_sessions=args.compare_sessions,
                             prior_accuracy=args.prior_accuracy, prior_result=args.prior_result,
                             prior_sale=args.prior_sale, prior_sale_accuracy=args.prior_sale_accuracy,
                             prior_profit_accuracy=args.prior_profit_accuracy,
                             horizon=args.horizon, horizon_filter=args.horizon_filter,
                             feedback_filter=args.feedback_filter, retry_after_receipt=args.retry_after_receipt,
                             order_size=args.order_size,
                             sector_review=args.sector_review, call_filter=args.call_filter, rsi_trend=args.rsi_trend,
                             affordable_first=args.affordable_first, keep_slots=args.keep_slots,
                             require_entry_review=args.require_entry_review,
                             limit_extension=args.limit_extension,
                             profit_filter=args.profit_filter, min_profit_probability=args.min_profit_probability,
                             max_stop_sigma=args.max_stop_sigma,
                             report_days=args.report_days,
                             news_days=args.news_days, min_rise_probability=args.min_rise_probability,
                             reward_risk=args.reward_risk, capital=capital, cost_bps=args.cost_bps,
                             gross_move_pct=args.gross_move_pct)
        result = attach_quotes(result, quotes)
        result.update(market_fields)
        if args.pick_dashboard is not None:
            from .pick_dashboard import write_pick_dashboard
            write_pick_dashboard(result, args.pick_dashboard)
        return result
    if args.command == "overview":
        return {**market.overview(), **market_fields}
    if args.command == "screen":
        return market.screen(args.limit)
    if args.command == "analyze":
        return attach_quotes(market.analyze(args.ticker), quotes)
    if args.command == "backtest":
        return {"context": market.context(),
                **backtest(market, args.limit, args.horizon, args.cost_bps)}
    raise ValueError("Unknown command")


def main() -> int:
    args = parser().parse_args()
    try:
        result = run(args)
        if result is not None:
            print(json.dumps(result, indent=2, allow_nan=False))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
