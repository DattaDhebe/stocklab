"""Stable fields for discovery by MCP clients. Preserve adapter-specific diagnostics."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator


class _Fields(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True, allow_inf_nan=False)


class Context(_Fields):
    schema_version: Literal[1]
    policy: str
    input_id: str
    as_of: str
    exchange: str
    benchmark: str | None
    data_kind: str
    warnings: list[str]
    probability_available: Literal[False]


class _Report(_Fields):
    context: Context


class MarketContext(_Fields):
    policy: Literal["two-index-market-replay-v1"]
    signal_date: str
    changes_picks: Literal[False]
    prior_market: dict | None
    same_market: dict


class BreadthInput(_Fields):
    kind: Literal["prior-breadth-gap-v1"]
    signal_date: str
    as_of: str
    cutoff: str
    measured: int
    population: int
    above_sma50: int
    above_sma200: int
    gap_pp: float
    feature: float
    excluded: dict[str, int]
    digest: str


class BreadthHistory(_Fields):
    signal_dates: int
    digest: str
    omitted: int
    details: list[BreadthInput]


class PayoffBand(_Fields):
    lower: float
    upper: float
    completed: int
    dates: int
    supported: bool
    mean_win: float | None
    mean_nonwin: float | None
    break_even_probability: float | None
    positive: int
    negative: int
    zero: int


class RealizedFills(_Fields):
    completed: int
    dates: int
    wins: int
    flat: int
    losses: int
    hit_rate_pct: float | None
    mean_return: float | None
    positive_mean: bool | None


class RepricedFills(RealizedFills):
    wins_lost: int


class NormalFills(RealizedFills):
    double_cost: RepricedFills


class PolicyPayoffs(_Fields):
    cutoff: float
    completed: int
    unfilled: int
    below_cutoff: int
    unsupported: int
    supported: int
    positive: int
    negative: int
    zero: int
    bands: list[PayoffBand]
    realized: dict[str, NormalFills | RealizedFills]


class TrialScores(_Fields):
    completed: int
    wins: int
    hit_rate_pct: float
    brier: float
    log_loss: float
    hypothesis_pct: int
    wilson_95_pct: list[float]
    classification: dict
    policy_supported: int
    positive_expectancy: int
    policy_payoffs: PolicyPayoffs


class TrialComparison(_Fields):
    net: TrialScores
    double_net: TrialScores
    fit_rate: float
    fit_predicts_win: bool


class TrialReview(_Fields):
    scoring_version: str
    evidence_id: str
    status: Literal["diagnostic_only", "insufficient_evidence"]
    kind: Literal["synthetic", "historical", "forward", "paper"]
    trial: str
    exchange: str
    as_of: str
    horizon_sessions: Literal[5]
    model: str
    policy: str
    support: dict
    blockers: list[str]
    outer: TrialComparison | None
    limitations: list[str]
    probability_available: Literal[False]
    automatic_promotion: Literal[False]
    calibration_verified: Literal[False]
    source_verified: Literal[False]


class OutcomeReview(_Fields):
    kind: Literal["outcome_review"]
    historical_only: Literal[True]
    input_id: str
    currency: str
    issuer_scope: str
    as_of: str
    synthetic: bool
    training_uses: int
    receipts: int
    overall: dict
    by_strategy: dict[str, dict]
    source_verified: Literal[False]
    verified_accuracy: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]
    limitations: list[str]


class OutcomeTiming(_Fields):
    paired_outcomes: int
    doubled_unfilled: int
    delayed_by_costs: int
    ranking_uses: int


class PairedOutcomeReview(OutcomeReview):
    format: Literal[2]
    timing: OutcomeTiming


class OutcomeAliases(_Fields):
    model_config = ConfigDict(extra="forbid")
    declared: int
    outcomes: int
    receipts: int


class AliasedOutcomeReview(OutcomeReview):
    format: Literal[3]
    timing: OutcomeTiming
    aliases: OutcomeAliases


class SlotChecks(_Fields):
    checks: dict[str, bool | None]
    accounts: dict
    passed: int
    failed: int
    unknown: int
    status: Literal["failed", "insufficient_evidence", "met_in_sample"]


class SlotChoices(_Fields):
    dates: int
    eligible: int
    priority_dates: int
    membership_dates: int
    list_changed: int
    order_only: int
    membership_changed: int
    replacements: int


class SlotHorizon(_Fields):
    dates: int
    feasible: int
    choices: dict[Literal["all", "earlier", "later"], SlotChoices]
    details: list[dict]


class SlotScreen(_Fields):
    digest: str
    preliminary_costs: Literal["normal"]
    reserves_cash: Literal[False]
    gain_preview: dict
    swing: SlotHorizon
    positional: SlotHorizon


class ActionAudit(_Fields):
    policy: Literal["bonus-high-v1"]
    digest: str
    halts: int
    distinct_events: int
    conditional: int
    compared: int
    below_control: int
    at_least_control: int
    execution_verified: Literal[False]
    credited: Literal[False]
    training_allowed: Literal[False]


class MarkComparisons(_Fields):
    policy: Literal["shortlist-shared-close-v1"]
    digest: str
    groups: list[dict]
    training_allowed: Literal[False]


class CostClose(_Fields):
    date: str
    sessions: int
    excluded_sessions: int
    settled: bool
    accounts: dict[str, dict]
    comparisons: dict[str, dict[str, str]]
    shared_effects: dict[str, dict[str, str]]


class CostSetting(_Fields):
    cohort: str
    horizon: str
    allocation: str
    stop: str
    review: str
    first_signal: str
    last_signal: str
    planned_dates: int
    due: str | None
    common: CostClose | None
    extensions: dict[str, dict] | None


class CostComparisons(_Fields):
    policy: Literal["shortlist-costs-v1"]
    digest: str
    settings: list[CostSetting]
    training_allowed: Literal[False]


class StressHorizon(_Fields):
    cohorts: dict[Literal["all", "earlier", "later"], dict[str, int]]


class StressExamples(_Fields):
    details: list[dict]
    omitted: int


class StressScreen(_Fields):
    policy: Literal["shortlist-stress-v1"]
    digest: str
    training_allowed: Literal[False]
    purchase_probability_used: Literal[False]
    sort: Literal["smaller_net_gain_desc"]
    tie_break: Literal["screen_rank"]
    swing: StressHorizon
    positional: StressHorizon


class SlotReview(_Fields):
    action_audit: ActionAudit
    mark_comparisons: MarkComparisons
    cost_comparisons: CostComparisons
    stress_screen: StressScreen
    primary: Literal["swing"]
    review: Literal["first_close", "none"]
    split_on: str | None
    exploratory: Literal[True]
    swing: SlotChecks
    positional: SlotChecks
    verified_accuracy: Literal[False]
    trading_authority: Literal[False]
    automatic_promotion: Literal[False]
    limitations: list[str]


class MarketReview(_Fields):
    exploratory: Literal[True]
    primary: Literal["prior_market"]
    sensitivity: Literal["same_market"]
    review: str
    split_on: str | None
    prior_market: dict
    same_market: dict
    verified_accuracy: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]
    limitations: list[str]


class RenameReview(_Report):
    format: Literal[1]
    kind: Literal["historical-rename-direction-v1"]
    historical_only: Literal[True]
    automatic_promotion: Literal[False]
    review_id: str
    decision_id: str
    start: str
    model_years: list[str]
    changes: list[dict]
    overall: dict
    years: dict[str, dict]
    recent_differences: list[dict]
    comparison: dict
    limitations: list[str]


class EntryReview(_Fields):
    status: Literal["covered", "blocked", "unavailable"]
    reason: str
    session: str | None
    opens_at: str | None
    coverage_expires_at: str | None
    expires_at: str | None
    actions: list[dict]
    review_id: str


class EntryChecks(_Fields):
    required: bool
    examined: int
    covered: int
    excluded: int
    reasons: dict[str, int]
    examples: list[dict[str, str]]
    trading_authority: Literal[False]


class RiskObservation(_Fields):
    risk_id: str
    compared_at: str
    status: Literal["clear", "suspended", "withheld"]
    entry_check: str
    primary: dict | None
    secondary: dict | None
    reasons: list[str]
    proposal_reasons: list[str]
    protection: dict


class SizedRiskObservation(RiskObservation):
    joint_quantity: int | None
    unresolved_holdings: list[str]


class PurchaseReconciliation(_Fields):
    status: Literal["consistent", "withheld"]
    receipts: int
    purchases: int
    holdings: int
    sales: int
    reasons: list[str]


class ReconciledRiskObservation(SizedRiskObservation):
    purchase_reconciliation: PurchaseReconciliation


class IncompleteHoldingObservation(SizedRiskObservation):
    missing_holding_fields: dict[str, list[Literal["entry", "entry_cost", "stop"]]]


class TradeAudit(_Fields):
    retained: int
    checked: int
    pending: int
    forming: int
    conflicts: int


class TradeRiskObservation(SizedRiskObservation):
    trade_audit: TradeAudit


class ProposalVolume(_Fields):
    floor: int | None
    approvals: int
    primary: int | None
    secondary: int | None


class VolumeRiskObservation(SizedRiskObservation):
    proposal_volume: ProposalVolume


class CorrelationPair(_Fields):
    ticker: str
    issuer: str
    observations: Literal[0, 20]
    coefficient: float | None
    status: Literal["clear", "limit", "unknown"]
    reason: str | None


class ProposalCorrelation(_Fields):
    policy: Literal["paper-absolute-correlation-v1"]
    max_abs_correlation_bps: int
    first_session: str | None
    last_session: str | None
    reference_id: str | None
    status: Literal["clear", "limit", "unknown"]
    pairs: list[CorrelationPair]


class CorrelationRiskObservation(SizedRiskObservation):
    correlation: ProposalCorrelation


class EntryRiskObservation(RiskObservation):
    entry_review: EntryReview


class SizedEntryRiskObservation(SizedRiskObservation):
    entry_review: EntryReview


class ProposalLimit(_Fields):
    ticker: str | None
    source: Literal["primary", "secondary"] | None
    reason: Literal["entry_review", "event_age", "receipt_age", "report_age"]


class ProposalWindow(_Fields):
    status: Literal["available", "withheld", "expired", "review_changed"]
    checked_at: str
    expires_at: str | None
    quantity: int | None
    limits: list[ProposalLimit]
    changed: list[str]
    review_id: str


class SharedEntryRiskObservation(EntryRiskObservation):
    holding_reviews: dict[str, EntryReview]
    proposal_window: ProposalWindow


class SharedSizedRiskObservation(SizedEntryRiskObservation):
    holding_reviews: dict[str, EntryReview]
    proposal_window: ProposalWindow


class BreachMeasurement(_Fields):
    source_id: str | None
    reference: str
    equity: str
    loss: str
    margin: str


class FirstBreach(_Fields):
    at: str
    basis: Literal["opening", "paired_quotes"]
    limit_bps: int
    measurements: dict[str, BreachMeasurement]


class DrawdownHistory(_Fields):
    observations: int
    worst_at: str | None
    max_drawdown_pct: float | None
    reference: str | None
    equity: str | None
    loss: str | None


class PortfolioRisk(_Report):
    kind: Literal["portfolio_risk"]
    format: Literal[1, 2]
    risk_id: str
    prior_verified: bool
    synthetic: bool
    trading_authority: Literal[False]
    status: Literal["clear", "suspended", "withheld"]
    first_breaches: dict[str, str]
    first_breach_details: dict[str, FirstBreach]
    drawdown_history: dict[str, DrawdownHistory]
    first_incomplete_at: str | None
    reviews: list[SharedSizedRiskObservation | SharedEntryRiskObservation | SizedEntryRiskObservation | EntryRiskObservation
                  | CorrelationRiskObservation | VolumeRiskObservation | TradeRiskObservation | IncompleteHoldingObservation
                  | ReconciledRiskObservation | SizedRiskObservation | RiskObservation]
    limitations: list[str]


class Health(_Report):
    feed_verified: Literal[False]
    latest_session_matches_cutoff: bool
    history_sufficient: bool
    complete_histories: int


class Overview(_Report):
    watch: int
    breadth_at_last_session: dict
    missing_or_short: int
    regime: dict


class Listing(_Fields):
    ticker: str
    status: Literal["WATCH", "NO_TRADE"]
    reasons: list[str]
    score: float | None
    features: dict
    components: dict
    close: float | None
    stop: float | None
    target: float | None


class Screen(_Report):
    watch_count: int
    excluded_count: int
    rejection_counts: dict[str, int]
    watchlist: list[Listing]
    excluded_examples: list[dict]


class RsiMomentum(_Fields):
    earlier: float | None
    current: float | None
    change: float | None
    status: Literal["rising", "fading", "unchanged", "flat", "unavailable"]


class Signal(_Fields):
    date: str
    entry_review: EntryReview | None
    sector: str | None
    sector_index: str | None
    sector_review: Literal["current", "pending", "expired", "conflict", "unreviewed"]
    close: float | None
    direction: Literal["rise", "fall", "mixed", "non_rise", "unavailable"]
    screen_status: Literal["WATCH", "NO_TRADE"]
    signals: dict
    reports: dict
    forecast: dict | None
    levels: dict | None
    stop_distance: dict | None
    rsi_momentum: RsiMomentum


class Pick(_Fields):
    ticker: str
    issuer: str | None
    current: Signal
    previous: Signal | None
    change: str
    call_change: Literal["added", "retained", "removed", "neither"] | None
    stop_distance_change_sigma: float | None
    changed_signals: list[str]
    added_signals: list[str]
    lost_signals: list[str]
    forecast_change_pp: float | None
    profit_change_pp: float | None
    sale_rise_change_pp: float | None
    news_updated: bool
    filing_updated: bool
    last_mature: dict | None
    prior_sale: str | None
    horizon_changes: dict | None
    track_record: dict | None


class ForecastCalendar(_Fields):
    kind: Literal["forecast_calendar"]
    planning_only: Literal[True]
    calendar_digest: str
    entry: dict | None
    horizons: dict
    supplied_sessions: int
    reviewed_sessions: int
    registered_sessions: int | None
    verified_calendar: Literal[False]
    trading_authority: Literal[False]


class Affordability(_Fields):
    method: Literal["reference-close-v1"]
    contested: bool
    reviewed: int
    eligible: int
    feasible: int
    selected: int
    reasons: dict[str, int]
    reviews: list[dict]
    reviews_omitted: int
    slot_refs: dict[str, str]
    slot_checks: list[dict]
    shared_capital: Literal[False]
    trading_authority: Literal[False]


class ExtensionChecks(_Fields):
    examined: int
    excluded: int
    reasons: dict[str, int]
    examples: list[dict]
    trading_authority: Literal[False]


def _pick_schema(schema):
    # Advertise the optional extension without adding a null field to
    # existing responses on clients that serialize every model default.
    schema["properties"]["affordability"] = Affordability.model_json_schema()
    schema["properties"]["extension_checks"] = ExtensionChecks.model_json_schema()


class Picks(_Report):
    model_config = ConfigDict(json_schema_extra=_pick_schema)
    entry_checks: EntryChecks
    signal_date: str
    previous_date: str | None
    matched: int
    matches: list[Pick]
    profit_reference: dict | None
    horizon_models_id: str | None
    forecast_calendar: ForecastCalendar | None
    verified_accuracy: Literal[False]


class Analysis(_Report, Listing):
    hypothetical_entry: str | None


class Explanation(_Report):
    ticker: str
    rejected: bool
    status: Literal["WATCH", "NO_TRADE"]
    reasons: list[str]
    features: dict
    history: dict


class Plan(_Report):
    policy: str
    status: Literal["WATCH", "NO_TRADE"]
    ticker: str
    quantity: int
    reason: str
    horizon_sessions: Literal[5]


class Comparison(_Report):
    policy: str
    windows: int
    decision_coverage: dict
    normal: dict
    doubled: dict
    verified_accuracy: Literal[False]


class Backtest(_Report):
    horizon_sessions: int
    windows: int
    decision_coverage: dict
    picks: dict
    watch_pool: dict
    benchmark: dict | None


class CaptureTiming(_Fields):
    status: Literal["unknown", "before_open", "at_or_after_open"]
    captured_utc: str
    next_open_utc: str | None
    horizon_decision_utc: str | None
    at_or_after_horizon: bool | None


class SessionReceipt(_Fields):
    session: int
    date: str | None
    status: Literal["observed", "invalid", "conflict", "withdrawn", "missing", "future", "unscheduled"]
    received_at: str | None
    reasons: list[str]


class ReceiptWindow(_Fields):
    ticker: str
    issuer: str | None
    sessions: list[SessionReceipt]
    counts: dict[str, int]
    complete: bool


class ForwardReceiptAudit(_Fields):
    kind: Literal["forward_receipt_audit"]
    data_kind: str
    exchange: str
    as_of: str
    signal_date: str
    cutoff_utc: str
    capture_timing: CaptureTiming
    selected: list[str]
    picks: list[ReceiptWindow]
    benchmark: ReceiptWindow | None
    counts: dict[str, int]
    complete: bool
    verified_accuracy: Literal[False]
    verified_forward: Literal[False]
    trading_authority: Literal[False]
    warnings: list[str]


class Forward(_Report):
    status: Literal["unavailable", "pending", "evaluated"]
    capture_timing: CaptureTiming | None
    diagnostic_status: Literal["unavailable", "pending", "incomplete", "diagnostic_only"]
    diagnostic_blockers: list[str]
    verified_forward: Literal[False]
    verified_accuracy: Literal[False]


class ForecastCapacity(_Report):
    kind: Literal["forecast_capacity"]
    study_id: str | None
    reservation_set_id: str | None
    projection_id: str
    cadence: Literal[1, 5]
    schedule: dict
    assumptions: dict
    inventory: dict
    projection: dict
    horizons: dict[str, dict | None]
    limitations: list[str]
    planning_only: Literal[True]
    trading_authority: Literal[False]
    verified_accuracy: Literal[False]


class ListingChange(_Fields):
    retained: int
    added: int
    departed: int
    new_fraction: float | None


class ListingTotals(ListingChange):
    recorded_dates: int
    selected_places: int
    compared_dates: int
    compared_places: int
    changed_dates: int
    gap_comparisons: int
    distinct_listings: int
    distinct_issuers: int


class ForecastChange(_Fields):
    previous_signal_date: str
    missed_between: int
    changes: dict[str, dict[str, ListingChange]]


class AssignmentChange(_Fields):
    previous_signal_date: str
    missed_between: int
    changes: dict[str, dict[str, ListingChange | None]]


class AssignmentTotals(ListingChange):
    recorded_dates: int
    selected_places: int
    known_places: int
    unknown_places: int
    distinct_assignments: int
    compared_dates: int
    compared_places: int
    changed_dates: int
    gap_comparisons: int


class IssuerCounts(_Fields):
    offered: int
    completed: int
    unfilled: int
    skipped: int
    unresolved: int
    wins: int
    offered_issuers: int
    completed_issuers: int
    largest_completed_count: int
    largest_completed_share_pct: float | None
    equal_issuer_win_rate_pct: float | None
    omit_one_win_rate_range_pct: list[float] | None
    omit_one_remaining_min: int


class ForecastSchedule(_Fields):
    listing_continuity: dict[str, dict[str, ListingTotals]] | None
    assignment_continuity: dict[str, dict[str, AssignmentTotals]] | None
    issuer_outcomes: dict[str, dict[str, dict[str, IssuerCounts]]]
    economics_blocked_by: list[str]
    economics: dict | None


class ForecastSelection(_Fields):
    ticker: str
    issuer: str
    assignment_from: str | None
    probability: float
    ranks: dict[str, int]
    outcomes: dict | None
    due_date_outcomes: dict | None
    session_gaps: list[dict] | None
    due_date_session_gaps: list[dict] | None


class ForecastWindow(_Fields):
    signal_date: str
    decision_utc: str
    complete_before_utc: str
    recorded_utc: str | None
    entry_date: str
    entry_utc: str
    matures_on: str
    matures_at_utc: str
    mature: bool
    disjoint: bool
    registration: Literal["open", "missed", "recorded"]
    reservation_id: str | None
    shortlists: dict[str, list[str]] | None
    continuity: ForecastChange | None
    assignment_continuity: AssignmentChange | None
    selections: list[ForecastSelection]


class WindowAudit(_Fields):
    coverage: dict[str, int]
    windows: list[ForecastWindow]
    total: int
    omitted: int
    sha256: str


class ForecastCutoffs(_Fields):
    all: ForecastSchedule
    disjoint: ForecastSchedule


class OutcomeRevisions(_Fields):
    compared: int
    changed: int
    direction_changed: int
    newly_completed: int
    no_longer_completed: int
    net_win_flipped: int


class ForecastReview(_Report):
    kind: Literal["reserved_forecast_audit"]
    study_id: str
    evidence_id: str
    reservation_set_id: str
    horizon_sessions: int
    planned_dates: int
    elapsed_dates: int
    mature_dates: int
    pending_dates: int
    recorded_dates: int
    open_dates: list[str]
    missed_dates: list[str]
    reservation_coverage: dict[str, int | float | bool | None]
    window_audit: WindowAudit
    due_date_comparison: ForecastCutoffs
    outcome_revisions: dict[str, dict[str, OutcomeRevisions]]
    all: ForecastSchedule
    disjoint: ForecastSchedule
    limitations: list[str]
    verified_accuracy: Literal[False]
    verified_forward: Literal[False]
    automatic_promotion: Literal[False]
    probability_available: Literal[False]


class SaleSummary(_Fields):
    completed: int
    without_result: int
    wins: int
    losses: int
    breakeven: int
    win_rate_pct: float | None
    net_pnl: str | None


class PaperDecisions(_Fields):
    study_id: str
    model_id: str
    policy: Literal["calls"]
    elapsed_signals: int
    missing_signals: int
    recorded_calls: int
    calls_without_lot: int
    linked_lots: int
    disputed_lots: int
    visible_receipts: int
    unmatched_receipts: int
    forecast_digest: str


class DisputedPurchase(_Fields):
    id: str
    ticker: str
    status: Literal["unavailable"]
    sale_labels: None
    purchase_conflict: Literal["proposal_closed", "decision_mismatch"]


class PaperSales(_Report):
    kind: Literal["paper_sales_review"]
    version: Literal[1, 2, 3]
    decisions: PaperDecisions | None
    synthetic: bool
    review_id: str
    visible_lots: int
    states: dict
    price: SaleSummary
    economic: SaleSummary
    details: list[DisputedPurchase | dict]
    details_omitted: int
    verified_accuracy: Literal[False]
    verified_forward: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]


class OpeningPair(_Fields):
    stock_gap_pct: float
    benchmark_gap_pct: float
    gap_excess_pp: float
    stock_from_open_pct: float
    benchmark_from_open_pct: float
    open_excess_pp: float


class ReactionGroup(_Fields):
    start: str
    ticker: str
    issuer: str
    opening_pairs: dict[str, OpeningPair | None]


class OpeningComparison(_Fields):
    issuers: int
    start_dates: int
    median_gap_excess_pp: float | None
    median_open_excess_pp: float | None
    beat_on_gap: int
    beat_from_open: int
    gained_lead: int
    lost_lead: int


class ReactionHorizon(_Fields):
    priced: int
    pending: int
    unavailable: int
    paired: int
    beat_benchmark: int
    median_excess_pp: float | None
    opening_comparison: OpeningComparison

    @model_validator(mode="after")
    def reconcile(self):
        pair = self.opening_comparison
        n, prior = self.paired, self.beat_benchmark
        if not (0 <= prior <= n <= self.priced and 0 <= pair.beat_on_gap <= n
                and 0 <= pair.lost_lead <= prior and 0 <= pair.gained_lead <= n - prior
                and prior + pair.gained_lead - pair.lost_lead == pair.beat_from_open
                and all(int(n > 0) <= count <= n for count in (pair.issuers, pair.start_dates))
                and all((v is None) == (n == 0) for v in
                        (self.median_excess_pp, pair.median_gap_excess_pp, pair.median_open_excess_pp))):
            raise ValueError("Inconsistent counts or medians in opening comparison")
        return self


class ReactionSubset(_Fields):
    groups: int
    horizons: dict[str, ReactionHorizon]


class ReactionSpacing(_Fields):
    kept: ReactionSubset
    excluded: ReactionSubset


class ReactionSample(_Fields):
    reports: int
    groups: int
    before_calendar: int
    awaiting_start: int
    spacing: dict[str, ReactionSpacing]
    follow_ups: dict
    details: list[ReactionGroup]
    details_omitted: int
    detail_digest: str


class ReactionClock(_Fields):
    filings: ReactionSample
    sentiment: ReactionSample


class Reactions(_Report):
    kind: Literal["disclosure_reactions"]
    review_id: str
    claims: dict
    publication: ReactionClock
    available: ReactionClock
    verified_accuracy: Literal[False]
    trading_authority: Literal[False]
    automatic_promotion: Literal[False]


class HorizonReplay(_Report):
    kind: Literal["historical_horizon_replay"]
    study_id: str
    reservation_set_id: str
    evidence_id: str
    decision_coverage: dict
    swing: dict
    positional: dict
    verified_accuracy: Literal[False]
    verified_forward: Literal[False]
    trading_authority: Literal[False]
    automatic_promotion: Literal[False]
    grading_enabled: Literal[False]


class ScoreOrdering(_Fields):
    scored: int
    positives: int
    positive_abstentions: int
    positive_calls: int
    correct_positive_calls: int
    missed_positives: int
    pairs: int
    higher_pairs: int
    tied_pairs: int
    roc_auc: float | None
    scored_dates: int
    mixed_dates: int
    comparable_years: int
    years_above_baselines: int
    undated: int
    within_date_auc: float | None
    average_precision: float | None
    prevalence: float | None
    ap_minus_prevalence: float | None
    specificity: float | None
    precision: float | None
    recall: float | None
    all_positive_recall: float | None
    balanced_accuracy_pct: float | None


class BenchmarkForecast(_Fields):
    ranking: ScoreOrdering
    scored: int
    abstained: int
    unresolved_predictions: int
    unresolved_positive_calls: int
    unresolved_abstentions: int
    unresolved_prior_disagreements: int
    correct: int
    positive_calls: int
    missed_positives: int
    false_positives: int
    correct_negatives: int
    accuracy_pct: float | None
    prior_accuracy_pct: float | None
    always_negative_accuracy_pct: float | None
    always_positive_accuracy_pct: float | None
    balanced_accuracy_pct: float | None
    paired_advantage_pp: float | None
    advantage_over_prior_pp: float | None
    advantage_over_prior_bounds_pp: list[float] | None
    precision: float | None
    precision_bounds: list[float] | None
    recall: float | None
    recall_bounds: list[float] | None
    brier: float | None
    prior_brier: float | None


class BenchmarkSales(_Fields):
    completed: int
    wins: int
    sale_rises: int
    net_win_rate_pct: float | None
    sale_rise_rate_pct: float | None
    conditional_coverage_pct: float | None
    net_win_rate_bounds_pct: list[float] | None
    sale_rise_rate_bounds_pct: list[float] | None
    wilson_95_pct: list[float] | None


class BenchmarkStress(_Fields):
    ungraded: int
    net_win_rate_bounds_pct: list[float] | None
    sale_rise_rate_bounds_pct: list[float] | None


class BenchmarkOutcomes(_Fields):
    completed: int
    skipped: int
    unfilled: int
    unresolved: int
    unresolved_before_entry: int
    missing_opening_session: int
    unresolved_after_entry: int
    unresolved_stage_unknown: int
    before_entry_reasons: dict[str, int]
    after_entry_reasons: dict[str, int]


class BenchmarkVintage(_Fields):
    profit_by_direction: ScoreOrdering
    complete_paths: int
    excluded_paths: int
    included: BenchmarkOutcomes
    excluded: BenchmarkOutcomes
    sales: BenchmarkSales
    coverage_stress: BenchmarkStress
    benchmark: dict
    direction: BenchmarkForecast
    profit: BenchmarkForecast


class BenchmarkCase(_Fields):
    horizon: Literal["swing", "positional"]
    cost: Literal["normal", "doubled"]
    reservations: int
    pending: int
    mature: int
    outside_calendar: int
    original: BenchmarkVintage
    latest: BenchmarkVintage
    first_per_issuer: dict


class AccountYear(_Fields):
    year: int
    first_close: str
    last_close: str
    closes: int
    opening_equity: float
    closing_equity: float
    equity_change: float
    return_pct: float
    max_drawdown_pct: float
    open_positions: int
    open_pnl_change: float
    completed: int
    sale_rises: int
    wins: int
    carried_sales: int
    net_pnl: float
    charges: float
    mean_net_pnl: float | None
    profit_factor: float | None
    wilson_95_pct: list[float] | None


class SaleQuarter(_Fields):
    quarter: str
    completed: int
    net_pnl: float


class AccountCalendar(_Fields):
    complete: bool
    years: list[AccountYear]
    selling_years: int
    profitable_years: int
    best_quarter: SaleQuarter | None
    net_without_best_quarter: float | None
    digest: str


class _ComparisonAccount(_Fields):
    @model_validator(mode="after")
    def _check_optional_reviews(self):
        # A union may fall back to a more general account after a comparison
        # fails validation. Check known extras there too, including when a
        # single case carries both reviews. Keep absent fields out of legacy JSON.
        extra = self.model_extra or {}
        if "date_controls" in extra:
            DateControls.model_validate(extra["date_controls"])
        if "stop_fill_review" in extra:
            schema = StopFillComparison if isinstance(self, BenchmarkAccount) else StopFillReview
            schema.model_validate(extra["stop_fill_review"])
        if ("stop_fill_review" in extra or isinstance(self, (StopFillBenchmark, StopFillPair))) and (
                getattr(self, "stop", None) != "standard"):
            raise ValueError("A stop fill comparison requires the standard stop")
        return self


class BenchmarkAccount(_ComparisonAccount):
    cohort: str
    horizon: str
    costs: str
    complete: bool
    calendar: AccountCalendar


class StopFillCounts(_Fields):
    gap: int
    at_open: int
    intraday: int


class StopFillAccount(_Fields):
    ledger_id: str
    complete: bool
    halt_reason: str | None
    last_valued: str | None
    reserved: int
    completed: int
    wins: int
    wilson_95_pct: list[float] | None
    net: str | None
    return_pct: float | None
    max_drawdown_pct: float | None
    stop_counts: StopFillCounts
    affected: int
    zero_spread: int


class StopFillEffect(_Fields):
    count: int
    gross_change: str
    charges_change: str
    net_change: str


class StopFillBridge(_Fields):
    direct: StopFillEffect
    other_shared: StopFillEffect
    removed: StopFillEffect
    added: StopFillEffect
    downstream: StopFillEffect
    total: StopFillEffect
    resized: int
    reconciled: Literal[True]


class StopFillComparison(_Fields):
    complete: bool
    standard: StopFillAccount
    intraday: StopFillAccount
    net_change: str | None
    return_change_pp: float | None
    max_drawdown_change_pp: float | None
    bridge: StopFillBridge | None


class StopFillBenchmark(BenchmarkAccount):
    stop_fill_review: StopFillComparison


class DateAccount(_Fields):
    complete: bool
    ledger_id: str
    halt_reason: str | None
    last_valued: str | None
    net: str | None
    reserved: int
    unfilled: int
    completed: int
    wins: int
    net_win_rate_pct: float | None
    wilson_95_pct: list[float] | None
    max_drawdown_pct: float | None
    profit_factor: float | None
    mean_net_pnl: float | None
    excess_vs_benchmark_pp: float | None


class DateEffects(_Fields):
    dates: str
    within_dates: str
    total: str


class QuarterRotations(_Fields):
    status: Literal["unavailable", "no_alternatives", "unsettled", "complete"]
    alternatives: int
    settled: int
    better: int | None
    tied: int | None
    worse: int | None
    low_net: str | None
    median_net: str | None
    high_net: str | None
    min_sales: int | None
    max_sales: int | None
    min_drawdown_pct: float | None
    max_drawdown_pct: float | None
    schedules_id: str


class DateControls(_Fields):
    complete: bool
    policy: Literal["confirmed-date-controls-v1"]
    planned_dates: int
    observed_dates: int
    eligible_dates: int
    kept_dates: int
    skipped_dates: int
    mixed_dates: int
    multiple_dates: int
    decisions_id: str
    original: DateAccount
    confirmed: DateAccount
    matched: DateAccount
    multiple: DateAccount
    strongest: DateAccount | None
    strongest_dates_id: str | None
    effects: DateEffects | None
    rotations: QuarterRotations
    digest: str
    verified_accuracy: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]


class DateBenchmark(BenchmarkAccount):
    date_controls: DateControls


class SwingChange(_Fields):
    complete: bool
    extra_offers: int | None
    extra_reserved: int | None
    extra_sales: int | None
    net_change: str | None
    max_drawdown_change_pp: float | None


class SwingComparison(_Fields):
    costs: str
    allocation: str
    stop: str
    review: str
    matched_closes: int
    complete: bool
    distinct_extra_sales: int | None
    shared_extra_sales: int | None
    original: SwingChange
    confirmed: SwingChange


class SwingWindows(_Fields):
    status: Literal["compared", "no_swing_windows", "no_common_dates", "no_extension"]
    common_dates: int
    swing_dates: int
    extra_dates: int
    scenarios: list[SwingComparison]


class BenchmarkAccounts(_Fields):
    comparison_id: str
    policy: Literal["original"]
    cases: list[DateBenchmark | StopFillBenchmark | BenchmarkAccount]
    window_extension: SwingWindows | None


class BenchmarkSummary(_Report):
    kind: Literal["historical_benchmarks"]
    study_id: str
    evidence_id: str
    reservation_set_id: str
    synthetic: bool
    currency: str
    cases: list[BenchmarkCase]
    accounts: BenchmarkAccounts | None
    cash: dict | None
    verified_accuracy: Literal[False]
    verified_forward: Literal[False]
    trading_authority: Literal[False]
    automatic_promotion: Literal[False]
    grading_enabled: Literal[False]
    limitations: list[str]


class ReleaseCount(_Fields):
    reservations: int
    mature: int
    pending: int
    outside_calendar: int


class ReleaseGroup(_Fields):
    planned_dates: int
    recorded_dates: int
    all: ReleaseCount
    first_per_issuer: ReleaseCount


class ReleaseHorizon(_Fields):
    horizon_sessions: Literal[15, 90]
    selection_digest: str
    signal_only: dict
    released: ReleaseGroup
    withheld: ReleaseGroup
    later: ReleaseGroup


class ReleaseReview(_Fields):
    method: Literal["scheduled-release-before-v1"]
    before: str
    through: str
    swing: ReleaseHorizon
    positional: ReleaseHorizon
    verified_accuracy: Literal[False]
    verified_forward: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]


class RankArms(_Fields):
    chosen: float | None
    reference: float | None
    uniform: float | None
    cash: float | None


class RankComparison(_Fields):
    dates: int
    listings: int
    changed_dates: int
    choice_dates: int
    complete_dates: int
    incomplete_dates: int
    mean_cash: RankArms
    winner_frequency: RankArms
    winner_bounds: dict[str, list[float]] | None


class RankGroup(_Fields):
    offers: int
    completed: int
    no_fill: int
    unknown: int
    wins: int
    rises: int
    net_cash_completed: float
    mean_net_per_sale: float | None
    win_bounds_pct: list[float] | None
    rise_bounds_pct: list[float] | None


class RankPartitions(_Fields):
    first: RankGroup
    repeat: RankGroup
    limited: RankGroup
    same: RankGroup
    different: RankGroup


class RankOverlap(_Fields):
    qualifying_dates: int
    disjoint_windows: int
    direction_first: RankPartitions
    profit_first: RankPartitions


class RankSales(RankGroup):
    empty_slots: int
    net_win_rate_pct: float | None
    wilson_95_pct: list[float] | None
    profit_factor: float | None
    mean_cash_per_slot: float | None


class RankBenchmark(_Fields):
    dates: int
    missing_index: int
    budget_per_slot: float
    mean_index_return_pct: float | None
    mean_excess_pp: RankArms


class RankCase(_Fields):
    ranking: RankComparison
    purchase: RankComparison
    sales: dict[str, RankSales]
    overlap: RankOverlap
    paired_benchmark: dict[str, RankBenchmark]
    checks: dict[str, bool | None]


class RankPeriod(_Fields):
    recorded_dates: int
    mature_dates: int
    pending_dates: int
    outside_calendar_dates: int
    normal: RankCase
    doubled: RankCase


class RankHorizon(_Fields):
    horizon_sessions: Literal[15, 90]
    status: Literal["failed", "insufficient_evidence", "met_in_sample"]
    recorded_dates: int
    withheld_dates: int
    released: RankPeriod
    later: RankPeriod


class RankReview(_Fields):
    method: Literal["full-screen-profit-rank-v1"]
    before: str
    currency: str
    selection_id: str
    review_id: str
    swing: RankHorizon
    positional: RankHorizon
    verified_accuracy: Literal[False]
    verified_forward: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]


class CashThreshold(_Fields):
    unknown_cash_floor: int | float | None
    unknown_cash_floor_exact: str | None


_BoundPosition = Literal["upper_below_80", "depends_on_missing", "lower_at_least_80"]


class ObservedSales(CashThreshold):
    sales: int
    unknown: int
    possible_sales: int
    wins: int
    losses: int
    break_even: int
    win_pct: float | None
    win_bounds_pct: list[float] | None
    win_bound_vs_80: _BoundPosition | None
    rises: int | None
    rise_pct: float | None
    rise_bounds_pct: list[float] | None
    rise_bound_vs_80: _BoundPosition | None
    net_cash: int | float
    mean_net_cash: float | None
    charges: int | float | None
    pre_fee_cash: int | float | None
    settled_income: int | float | None
    gains: int | float
    loss_amount: int | float
    profit_factor: float | None


class PairedSensitivity(CashThreshold):
    shared_unknown: int
    first_only_unknown: int
    second_only_unknown: int
    known_win_gap: int
    win_gap_bounds: list[int]
    known_cash_gap: int | float


class PairedList(_Fields):
    selected_places: int
    completed: int
    unfilled: int
    unresolved: int
    cash_dates: int
    return_dates: int
    mean_net_cash: float | None
    mean_return_pct: float | None
    mean_win_pct: float | None
    observed: ObservedSales


class PairedDifference(_Fields):
    cash_dates: int
    mean_net_cash: float | None
    mean_return_pp: float | None
    mean_win_pp: float | None
    sensitivity: PairedSensitivity


class ArchivedList(PairedList):
    pending: int
    mean_principal_weighted_return_pct: float | None


class ArchivedSales(_Fields):
    dates: int
    control: ArchivedList
    model: ArchivedList
    difference: PairedDifference


class ArchivedPicks(ArchivedSales):
    common_places: int
    membership_changed_dates: int
    reorder_only_dates: int
    both_complete: int
    control_only_complete: int
    model_only_complete: int
    neither_complete: int
    paired_sales: ArchivedSales
    return_uncertainty: dict


class ArchivedPool(_Fields):
    dates: int
    complete_dates: int
    mean_return_pct: float | None
    mean_win_pct: float | None


class ArchivedCosts(_Fields):
    pool: ArchivedPool
    top_1: ArchivedPicks | None
    top_3: ArchivedPicks | None
    ordering: float | None
    control_ordering: float | None
    direction: float | None
    control_direction: float | None
    comparable_pairs: int
    missing_pairs: int
    scored_dates: int
    difference_bounds: list[float] | None
    uncertainty: dict


class ArchivedPeriod(_Fields):
    dates: int
    completed: int
    unfilled: int
    unresolved: int
    pending: int
    top: dict
    base: ArchivedCosts
    double: ArchivedCosts


class ArchivedRanking(_Fields):
    format: Literal[1]
    exchange: str
    as_of: str
    policy: str
    model: str
    control: str
    horizon_sessions: int
    kind: Literal["historical", "paper", "forward", "synthetic"]
    selection_id: str
    input_id: str
    status: Literal["diagnostic_only"]
    overall: ArchivedPeriod
    years: dict[str, ArchivedPeriod]
    limitations: list[str]
    verified_forward: Literal[False]
    verified_accuracy: Literal[False]
    source_verified: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]


class PairedResults(_Fields):
    dates: int
    price: PairedList
    order: PairedList
    difference: PairedDifference


class PairedCoverage(PairedResults):
    membership_changed_dates: int
    common_places: int
    both_complete: int
    paired_sales: PairedResults


class PairedDepth(_Fields):
    overall: PairedCoverage
    by_signal_year: dict[str, PairedCoverage]
    all_years_positive: bool


class PairedCost(_Fields):
    top_1: PairedDepth
    top_3: PairedDepth
    benchmark_dates: int
    mean_benchmark_return_pct: float | None


class PairedPeriod(_Fields):
    mature_dates: int
    scored_mature_dates: int
    complete_schedule: bool
    pending_dates: int
    missing_dates: int
    open_dates: int
    outside_calendar_dates: int
    unscored_dates: int
    normal: PairedCost
    doubled: PairedCost


class PairedHorizon(_Fields):
    status: Literal["failed", "insufficient_evidence", "met_in_sample"]
    horizon_sessions: Literal[15, 90]
    recorded_dates: int
    withheld_dates: int
    released: PairedPeriod
    later: PairedPeriod
    details: list[dict]


class PairedReview(RankReview):
    method: Literal["paired-order-profit-v1"]
    pools: dict
    swing: PairedHorizon
    positional: PairedHorizon


class CashWindow(_Fields):
    status: Literal["failed", "insufficient_evidence", "met_in_sample"]
    horizon_sessions: Literal[15, 90]
    recorded_dates: int
    training_dates: int
    withheld_dates: int


class CashHorizon(CashWindow):
    released: dict
    later: dict
    details: list[dict]
    details_omitted: int


class CashReview(_Fields):
    currency: str
    cash_from: str
    release_before: str
    control_id: str
    review_id: str
    verified_accuracy: Literal[False]
    verified_forward: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]
    shared_capital: Literal[False]
    limitations: list[str]


class ParticipationCash(CashReview):
    method: Literal["participation-cash-v1"]
    participation: dict
    swing: CashHorizon
    positional: CashHorizon


class TwoStageHorizon(CashHorizon):
    signal_only: dict


class TwoStageCash(CashReview):
    method: Literal["two-stage-cash-v1"]
    swing: TwoStageHorizon
    positional: TwoStageHorizon


class CashChecks(_Fields):
    missing: list[str]
    lower_date_rmse: dict[str, bool | None]
    positive_difference: bool | None
    positive_net_cash: bool | None
    observed_positive_expectancy: bool | None
    observed_profit_factor_above_1_5: bool | None


class ObservedCashSales(_Fields):
    completed: int
    wins: int
    net_cash: float | None
    expectancy: float | None
    profit_factor: float | None
    win_rate_pct: float | None
    wilson_95_pct: list[float] | None


class CashErrors(_Fields):
    positive_quantity: int
    scored: int
    scored_dates: int
    multi_order_dates: int
    missing_forecast: int
    missing_outcome: int
    date_rmse: dict[str, float | None]
    level_rmse: dict[str, float | None]
    within_date_rmse: dict[str, float | None]


class CashCase(CashErrors):
    horizon: Literal["swing", "positional"]
    period: Literal["released", "later"]
    cost: Literal["normal", "doubled"]
    scheduled_dates: int
    states: dict[str, int]
    mature_dates: int
    incomplete: bool
    mse_change: dict
    changes: dict
    observed_sales: dict[str, ObservedCashSales]
    lists: dict
    difference: dict
    benchmark: dict
    checks: CashChecks
    passed: bool | None


class CashRankScore(_Fields):
    within_date_auc: float | None
    bounds: list[float] | None


class CashRankModel(CashRankScore):
    idle_dates: int
    single_dates: int
    choice_dates: int
    missed_winners: int


class CommonCashErrors(_Fields):
    normal: CashErrors
    doubled: CashErrors


class FirstChoicePool(_Fields):
    dates: int
    cash_lift: float | None
    extra_bias: float | None


class FirstChoiceSample(_Fields):
    dates: int
    outside_top_three: int
    ties: int
    scored: int
    completed: int
    unfilled: int
    unresolved: int
    wins: int
    win_rate_pct: float | None
    wilson_95_pct: list[float] | None
    expectancy: float | None
    profit_factor: float | None
    bias: dict[str, float | None]
    rmse: dict[str, float | None]
    pool: FirstChoicePool


class FirstChoiceGroups(_Fields):
    all: FirstChoiceSample
    positive: FirstChoiceSample


class FirstChoiceCosts(_Fields):
    normal: FirstChoiceGroups
    doubled: FirstChoiceGroups


class CashBlock(_Fields):
    length: int
    replicates: int
    lower: float
    upper: float


class CashUncertainty(_Fields):
    dates: int
    missing: int
    reason: Literal["missing_pair", "insufficient_dates"] | None
    mean_excess: float | None
    confidence: float
    blocks: list[CashBlock] | None


class ReservationSales(_Fields):
    completed: int
    wins: int
    net_win_rate_pct: float | None
    wilson_95_pct: list[float] | None
    net_pnl: float
    charges: float
    mean_net_pnl: float | None
    profit_factor: float | None


class LaterAccount(_Fields):
    starting_equity: float
    positions: int
    pending: int
    reservations: int
    unfilled: int
    purchases: int
    sales: int
    net_change: float | None
    return_pct: float | None


class ReservationAccount(_Fields):
    complete: bool
    halt: dict | None
    last_valued: str | None
    considered: int
    reserved: int
    reasons: dict[str, int]
    unfilled: int
    open_positions: int
    pending_orders: int
    unresolved: int
    drawdown_suspension: bool
    ending_cash: float | None
    return_pct: float | None
    excess_vs_benchmark_pp: float | None
    max_drawdown_pct: float | None
    observed_drawdown: dict
    mean_exposure_pct: float | None
    turnover_pct: float | None
    ledger_id: str
    sales: ReservationSales
    later: LaterAccount | None
    session_sharpe: float | None
    net_without_best_issuer: float | None
    chosen: dict[str, int]
    edge_vs_largest_pp: float | None
    paired_daily_pp: CashUncertainty | None


class ReservationScenario(_Fields):
    benchmark_return_pct: float | None
    cash_return_pct: float | None
    accounts: dict[str, ReservationAccount]


class ReservationWindow(_Fields):
    start: str | None
    due: str | None
    scheduled_dates: int
    missing_dates: int
    warmup_dates: int
    comparison_dates: int
    withheld_dates: int
    unscored_dates: int
    outside_calendar_dates: int
    pending_dates: int
    competing_dates: int
    decision_id: str
    last_decisions: list[dict]
    costs: dict[str, ReservationScenario]
    adverse_costs: dict[str, ReservationScenario]


class SelectionChanges(_Fields):
    choice_changes: int
    reason_changes: int


class FeedbackChanges(_Fields):
    score_changes: dict[str, int]
    rules: dict[str, SelectionChanges]


class ReservationBoundary(_Fields):
    start: str | None
    scheduled_dates: int
    observed_dates: int
    comparison_dates: int
    matched_prefix_sessions: int
    pause: FeedbackChanges
    reset: FeedbackChanges


class CashReservations(_Fields):
    kind: Literal["cash_reservations"]
    context: Context
    synthetic: bool
    study_id: str
    notice_mode: str
    notice_count: int
    notice_id: str
    method: Literal["prior-equity-v2"]
    boundary: ReservationBoundary
    challenger: Literal["two_stage", "participation"]
    cash_review_id: str
    initial_capital: float
    currency: str
    split: str
    lookback: int
    verified_accuracy: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]
    shared_capital: Literal[True]
    windows: dict[str, ReservationWindow]
    comparison_id: str
    details_id: str
    limitations: list[str]


class HoldSupport(_Fields):
    dates: int
    observations: int
    span_days: int
    sufficient: bool
    ready: bool
    cutoff: str
    last_due: str | None
    fit_id: str | None


class HoldEffect(_Fields):
    requests: int
    better: int
    worse: int
    tied: int
    unknown: int
    different: int
    changed_better: int
    changed_worse: int
    changed_tied: int
    changed_unknown: int
    net_change_bps: float | None
    paired: CashUncertainty | None


class HoldScores(_Fields):
    dates: int
    proposals: int
    before_review: dict[str, int]
    reviews: int
    unsupported: int
    unknown: int
    at_cap: int
    scored_dates: int
    mean_absolute_error_bps: dict[str, float | None]
    policies: dict[str, HoldEffect]


class HoldMark(_Fields):
    equity: float
    realized: float
    held: float
    open_positions: int
    completed: int
    max_drawdown_pct: float
    wins: int
    rises: int


class HoldClose(_Fields):
    through: str
    accounts: dict[str, HoldMark]


class HoldAccount(_Fields):
    complete: bool
    halt: dict | None
    last_valued: str | None
    considered: int
    reserved: int
    unfilled: int
    open_positions: int
    pending_orders: int
    unresolved: int
    ending_cash: float | None
    return_pct: float | None
    excess_vs_benchmark_pp: float | None
    max_drawdown_pct: float | None
    mean_exposure_pct: float | None
    turnover_pct: float | None
    ledger_id: str
    sales: ReservationSales
    session_sharpe: float | None
    open_at_fifth: int
    ineligible: int
    reviews: int
    requests: int
    unsupported: int
    blocked_openings: int
    review_sales: int
    edge_vs_original_pp: float | None


class HoldCase(_Fields):
    benchmark_return_pct: float | None
    common: HoldClose | None
    accounts: dict[str, HoldAccount]


class HoldDecision(_Fields):
    signal_date: str
    review_date: str
    ticker: str
    earliest_open: str
    requested: bool
    fit_id: str | None
    rule: str
    prediction_bps: float | None
    stop_distance_pct: float
    below_entry: bool
    window: str
    horizon: str
    costs: str
    stop_mode: str


class HoldReview(_Report):
    kind: Literal["hold_review"]
    method: Literal["fifth-close-v1"]
    study_id: str
    reservation_id: str
    review_id: str
    details_id: str
    pairs_id: str
    history_id: str
    initial_capital: float
    currency: str
    cash_from: str
    release_before: str
    control_count: Literal[16]
    synthetic: bool
    verified_accuracy: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]
    support: dict[str, dict[str, dict[str, HoldSupport]]]
    periods: dict[str, dict[str, dict[str, HoldScores]]]
    funded: dict[str, dict[str, dict[str, dict[str, HoldCase]]]]
    limitations: list[str]
    last_reviews: list[HoldDecision]


class ExitCoverage(_Fields):
    scheduled: int
    joint: int
    extra_swing: int
    immature: int
    missing: int
    unscored: int
    through: str | None


class RollingSupport(_Fields):
    signals: int
    ready: int
    no_fit: int
    approved: int
    short_history: int
    unknown_recent: int
    nonpositive: int


class ExitScores(_Fields):
    reviews: int
    unsupported: int
    requests: int
    better: int
    worse: int
    tied: int
    unknown: int
    unknown_requests: int
    scored_dates: int
    change_bps: float | None
    paired: CashUncertainty | None


class PriorExitHalf(_Fields):
    dates: int
    pairs: int
    unknown_requests: int
    gain_bps: float | None
    supported: bool
    positive: bool


class ExitFit(_Fields):
    signal_date: str
    horizon: str
    costs: str
    status: str
    support: dict
    halves: list[PriorExitHalf]


class ExtraSales(_Fields):
    completed: int
    sales_id: str
    sales: list[dict]


class ExitAccount(HoldAccount):
    offers: int
    refusals: int
    reasons: dict[str, int]
    extra: ExtraSales


class ExitCase(HoldCase):
    accounts: dict[str, ExitAccount]
    decision_id: str
    scheduled_dates: int
    comparison_dates: int
    warmup_dates: int
    missing_dates: int
    unscored_dates: int


class ExitWindows(_Report):
    kind: Literal["exit_windows"]
    method: Literal["rolling-fifth-close-v1"]
    study_id: str
    holding_id: str
    review_id: str
    history_id: str
    fits_id: str
    details_id: str
    currency: str
    initial_capital: float
    cash_from: str
    release_before: str
    synthetic: bool
    verified_accuracy: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]
    coverage: ExitCoverage
    rolling: dict[str, dict[str, RollingSupport]]
    periods: dict[str, dict[str, dict[str, dict[str, ExitScores]]]]
    accounts: dict[str, dict[str, dict[str, dict[str, ExitCase]]]]
    checked_path_days: int
    last_fits: list[ExitFit]
    last_reviews: list[HoldDecision]
    limitations: list[str]


class QualificationOrder(_Fields):
    selected: int
    completed: int
    unfilled: int
    unknown: int
    wins: int
    repeats: int
    win_rate_pct: float | None
    wilson_95_pct: list[float] | None
    net_on_known: float | None


class QualificationPair(_Fields):
    different: int
    better: int
    worse: int
    tied: int
    unknown: int
    net_difference: float | None
    complete_difference: float | None
    without_best_date: float | None
    more_wins_if_unknown_loses: bool | None
    paired: CashUncertainty | None


class QualificationRules(_Fields):
    largest: QualificationOrder
    fresh: QualificationOrder
    relative: QualificationOrder
    history: QualificationOrder


class QualificationComparisons(_Fields):
    largest: QualificationPair
    fresh: QualificationPair
    relative: QualificationPair


class QualificationCost(_Fields):
    rules: QualificationRules
    comparisons: QualificationComparisons


class QualificationPeriod(_Fields):
    scheduled_dates: int
    comparison_dates: int
    competing_dates: int
    missing_dates: int
    warmup_dates: int
    unscored_dates: int
    outside_calendar_dates: int
    qualifiers: int
    repeats: int
    costs: dict[str, QualificationCost]


class QualificationSupport(_Fields):
    observations: int
    dates: int
    span_days: int
    sufficient: bool
    ready: bool
    cutoff: str
    unresolved_dates: int
    last_due: str | None
    fit_id: str | None


class QualificationDecision(_Fields):
    date: str
    status: Literal["comparison", "warmup", "unscored", "outside_calendar"]
    support: QualificationSupport
    chosen: dict[str, str | None]
    qualifiers: int
    repeats: int
    prior_counts: dict[str, int]
    selection_id: str


class QualificationGap(_Fields):
    date: str
    status: Literal["missing"]
    prior_counts: dict[str, int]


class QualificationDifference(_Fields):
    common: int
    added: int
    removed: int
    common_net: float
    changed_net: float
    total: float


class QualificationMark(_Fields):
    equity: float
    completed: int
    open_positions: int
    wins: int
    rises: int
    realized: float
    held: float
    max_drawdown_pct: float
    vs_largest: QualificationDifference


class QualificationHistoryMark(QualificationMark):
    vs_relative: QualificationDifference


class QualificationCommon(_Fields):
    through: str
    costs: dict[str, dict[str, QualificationHistoryMark | QualificationMark]]
    adverse_costs: dict[str, dict[str, QualificationHistoryMark | QualificationMark]]


class QualificationWindow(ReservationWindow):
    last_decisions: list[QualificationDecision | QualificationGap]
    common: dict[str, QualificationCommon | None]


class QualificationHistory(_Report):
    kind: Literal["qualification_history"]
    method: Literal["issuer-frequency-v1"]
    challenger: Literal["two_stage", "participation"]
    study_id: str
    cash_review_id: str
    selection_id: str
    review_id: str
    details_id: str
    notice_mode: str
    notice_count: int
    notice_id: str
    initial_capital: float
    currency: str
    cash_from: str
    release_before: str
    lookback: Literal[90]
    synthetic: bool
    verified_accuracy: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]
    periods: dict[str, QualificationPeriod]
    funded: dict[str, QualificationWindow]
    limitations: list[str]


class FirstChoiceDifference(_Fields):
    matched_dates: int
    shared_unresolved: int
    cash_per_date: float | None
    uncertainty: CashUncertainty


class FirstChoices(_Fields):
    selection_id: str
    report_id: str
    agreement_dates: int
    verified_accuracy: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]
    by_model: dict[str, FirstChoiceCosts]
    difference: dict[str, FirstChoiceDifference]


class CashRanking(_Fields):
    first_choices: FirstChoices
    common_errors: CommonCashErrors
    mature_dates: int
    empty_dates: int
    unscored_dates: int
    scored_dates: int
    mixed_dates: int
    possible_mixed_dates: int
    orders: int
    winners: int
    nonwinners: int
    unknown: int
    changed_leader_dates: int
    direct: CashRankModel
    difference: CashRankScore


class ParticipationRanking(CashRanking):
    participation: CashRankModel


class TwoStageRanking(CashRanking):
    two_stage: CashRankModel


class ParticipationWindow(CashWindow):
    ordering: dict[str, ParticipationRanking]


class TwoStageWindow(CashWindow):
    ordering: dict[str, TwoStageRanking]


class CashBrief(_Report):
    kind: Literal["historical_cash_summary"]
    study_id: str
    evidence_id: str
    implementation: dict
    reservation_set_id: str
    costs: dict
    capital_per_listing: float
    synthetic: bool
    control_id: str
    retry_after_receipt: bool
    currency: str
    cash_from: str
    release_before: str
    review_id: str
    swing: CashWindow
    positional: CashWindow
    cases: list[CashCase]
    verified_accuracy: Literal[False]
    verified_forward: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]
    shared_capital: Literal[False]
    limitations: list[str]


class CashSummary(CashBrief):
    method: Literal["participation-cash-v1"]
    swing: ParticipationWindow
    positional: ParticipationWindow
    panel_digest: str
    panel_dates: int


class TwoStageSummary(CashBrief):
    method: Literal["two-stage-cash-v1"]
    swing: TwoStageWindow
    positional: TwoStageWindow


class ProfitPeriods(_Fields):
    all: dict
    main: dict
    follow_up: dict
    by_signal_year: dict[str, dict]


class ProfitCase(_Fields):
    comparison: ProfitPeriods
    training: dict


class ProfitCosts(_Fields):
    normal: ProfitCase
    doubled: ProfitCase


class ProfitReview(_Fields):
    method: str
    horizon_sessions: Literal[15]
    costs: ProfitCosts
    verdict: dict
    details: list[dict]
    detail_digest: str
    verified_accuracy: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]


class FundedPair(_ComparisonAccount):
    horizon: Literal["swing", "positional"]
    costs: Literal["normal", "doubled"]
    allocation: Literal["rank", "skip", "optimize"]
    stop: Literal["standard", "adverse"]
    review: Literal["none", "first_close", "second_close"]
    cohort: Literal["all", "earlier", "later"]
    complete: bool
    original: dict
    confirmed: dict
    difference: dict | None
    last_common_close: dict | None


class LotEffect(_Fields):
    net_change: str
    removed_only: str
    subsequent_change: str
    drawdown_change_pp: float


class LotComparison(_Fields):
    filtered: dict
    filtered_review: dict
    effect: LotEffect | None
    digest: str


class ReviewedFundedPair(FundedPair):
    order_review: dict
    lot_comparison: dict[str, LotComparison]


class StopFillReview(_Fields):
    complete: bool
    benchmark_return_pct: float | None
    original: StopFillComparison
    confirmed: StopFillComparison
    digest: str
    verified_accuracy: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]


class StopFillPair(FundedPair):
    stop: Literal["standard"]
    stop_fill_review: StopFillReview


class DatePair(FundedPair):
    date_controls: DateControls


class StressAccounts(_Fields):
    policy: Literal["shortlist-stress-v1"]
    digest: str
    training_allowed: Literal[False]
    charged_costs: Literal["normal", "doubled"]
    hurdle_costs: Literal["doubled"]
    control_hurdle: dict[str, dict[str, int]]
    accounts: dict[Literal["guarded", "rescreened", "ranked"], dict]
    orders: dict[Literal["guarded", "rescreened", "ranked"], dict]
    marks: dict[str, dict | None]


class SlotPair(FundedPair):
    slot_stress: StressAccounts


class ReviewedSlotPair(ReviewedFundedPair):
    slot_stress: StressAccounts


class FundedStudy(_Fields):
    comparison_id: str
    initial_cash: float
    currency: str
    scenarios: list[DatePair | StopFillPair | ReviewedFundedPair | FundedPair]
    verified_accuracy: Literal[False]
    trading_authority: Literal[False]
    automatic_promotion: Literal[False]


class FundedHorizonReplay(HorizonReplay):
    funded: FundedStudy


class AccountDependence(_Fields):
    policy: Literal["spaced-account-dependence-v1"]
    account: Literal["spaced"]
    status: Literal["incomplete", "complete"]
    digest: str
    groups: list[dict]
    controls_verified: int
    omission_accounts: int
    blocked_by: list[str]
    verified_accuracy: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]


class DependenceStudy(FundedStudy):
    account_dependence: AccountDependence


class DependenceReplay(FundedHorizonReplay):
    funded: DependenceStudy


class HistoricalReview(_Fields):
    status: Literal["failed", "insufficient_evidence", "met_in_sample"]
    horizon: Literal["swing"]
    checks: dict[str, bool | None]
    passed: int
    failed: int
    unknown: int
    blocked_by: list[str]
    verified_accuracy: Literal[False]
    automatic_promotion: Literal[False]
    trading_authority: Literal[False]


class StopReturnReview(HistoricalReview):
    """Fixed stop-distance comparison."""


class StopReturnReplay(HorizonReplay):
    stop_review: StopReturnReview


class StopFundedReplay(StopReturnReplay):
    funded: FundedStudy


class StopDependenceReplay(StopReturnReplay):
    funded: DependenceStudy


class ObservedDrawdown(_Fields):
    closes: int
    through: str | None
    worst_date: str | None
    max_drawdown_pct: float | None


class MinuteAccount(_Fields):
    rule: Literal["fixed", "learned"]
    ranking: Literal["technical", "turnover"]
    stress: Literal[1, 2]
    complete: bool
    unresolved: dict | None
    counts: dict[str, int]
    completed: int
    wins: int
    net_win_rate_pct: float | None
    closing_drawdown_pct: float | None
    observed_drawdown: ObservedDrawdown
    decision_digest: str
    last_events: list[dict]


class MinuteReplay(_Fields):
    kind: Literal["historical_intraday_replay"]
    replay_id: str
    input_id: str
    policy: Literal["immediate", "delayed", "reserve", "coverage", "cost"]
    retry_after_receipt: bool
    precommitted_exit_retries: bool
    synthetic: bool
    exchange: str
    currency: str
    timezone: str
    test_start: str
    last_date: str
    latest_receipt: str
    coverage: dict
    opportunities: dict
    accounts: list[MinuteAccount]
    listing_controls: list[dict] | None
    verified_accuracy: Literal[False]
    verified_execution: Literal[False]
    trading_authority: Literal[False]
    automatic_promotion: Literal[False]
