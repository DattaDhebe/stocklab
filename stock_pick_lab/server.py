"""Small, fixed-snapshot MCP surface. No file or network tools."""

from . import economics, picks
from .history import ForecastHistory
from .quotes import attach_quotes
from .replay import backtest
from .research import Market


def serve_forward_audit(report):
    """Expose a fixed receipt audit without supplying any partial data to the research server."""
    try:
        from mcp.server.fastmcp import FastMCP
        from mcp.types import ToolAnnotations

        from .tool_results import ForwardReceiptAudit
    except ImportError as error:
        raise ValueError('Install the server extra with python -m pip install ".[mcp]"') from error

    saved = ForwardReceiptAudit.model_validate(report)
    server = FastMCP("StockLab receipt audit", log_level="WARNING")

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                            idempotentHint=True, openWorldHint=False))
    def audit_forward() -> ForwardReceiptAudit:
        """Inspect five daily receipts per original pick and the separate benchmark. No scoring or file access."""
        return saved

    server.run(transport="stdio")


def serve(market: Market, forward: dict | None = None, *, history: ForecastHistory | None = None,
          quotes: dict | None = None, horizon_replay: dict | None = None, reactions: dict | None = None,
          sales: dict | None = None, minute_replay: dict | None = None, feedback_index=None,
          quantity_index=None, forecast_review: dict | None = None, capacity_enabled: bool = False,
          risk: dict | None = None, renames: dict | None = None, market_context: bool = False,
          breadth_context: bool = False, outcomes: dict | None = None, ranking: dict | None = None,
          trial: dict | None = None) -> None:
    try:
        from mcp.server.fastmcp import FastMCP
        from mcp.types import ToolAnnotations
        from pydantic import StrictBool, StrictFloat, StrictInt, create_model

        from . import tool_results as schema
    except ImportError as error:
        raise ValueError('Install the server extra with python -m pip install ".[mcp]"') from error

    extra = {}
    fields = {}
    pick_schema, overview_schema = schema.Picks, schema.Overview
    if market_context:
        from .market_filter import current_conditions

        extra["market_conditions"] = current_conditions(market)
        fields["market_conditions"] = (schema.MarketContext, ...)
    if breadth_context:
        from .breadth_input import breadth_input

        extra["prior_breadth"] = breadth_input(market)
        fields["prior_breadth"] = (schema.BreadthInput, ...)
    if fields:
        pick_schema = create_model("MarketPicks", __base__=schema.Picks, **fields)
        overview_schema = create_model("MarketOverview", __base__=schema.Overview, **fields)

    server = FastMCP("Stock Pick Lab", log_level="WARNING", instructions=(
        "Use data_health and market_overview first. Quote the data date, scope and limitations. "
        "Use pick_stocks for direction changes, filings, news and conditional risk scenarios. "
        "Separate recorded forecasts from research signals. Label all simulated results. "
        "Never place orders or treat synthetic data as market history."
    ))
    readonly = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                               idempotentHint=True, openWorldHint=False)

    @server.tool(annotations=readonly)
    def data_health() -> schema.Health:
        """Report provenance, missing sessions and optional quote checks at the recorded comparison time."""
        return schema.Health.model_validate(attach_quotes(market.health(), quotes))

    if outcomes is not None:
        outcome_schema = {1: schema.OutcomeReview, 2: schema.PairedOutcomeReview,
                          3: schema.AliasedOutcomeReview}[outcomes["format"]]
        saved_outcomes = outcome_schema.model_validate(outcomes).model_copy(deep=True)

        @server.tool(annotations=readonly)
        def review_outcomes() -> outcome_schema:
            """Inspect a separate historical bundle by its own cutoff, scope and currency.

            Report completed and unknown outcomes separately. A non-overlapping count cannot
            establish independence. Never use this bundle to score the configured shortlist.
            For versions 2 and 3, report delays and unfilled stress cases from timing separately.
            In version 3, use aliases to report declarations and affected rows. The source remains unverified.
            """
            return saved_outcomes

    if trial is not None:
        saved_trial = schema.TrialReview.model_validate(trial).model_copy(deep=True)

        @server.tool(annotations=readonly)
        def review_trial() -> schema.TrialReview:
            """Review a separate five-session trial from startup using its own venue and cutoff.

            Check blockers before reading outer scores. Distinguish policy_payoffs.positive
            (estimated) from realized.positive.wins (observed). Compare double_cost on
            those same fills. These diagnostics cannot approve a model or score active picks.
            """
            return saved_trial

    if ranking is not None:
        saved_ranking = schema.ArchivedRanking.model_validate(ranking)

        @server.tool(annotations=readonly)
        def review_ranking() -> schema.ArchivedRanking:
            """Compare two archived rankings using this separate manifest's venue and cutoff.

            Check top_1 and top_3 coverage at both costs. Differences are model minus control.
            Distinguish paired_sales from all dates. Pairwise ordering is not a win rate.
            Use observed.win_bounds_pct for missing sales and sensitivity.win_gap_bounds for counts.
            Gross cash includes any distributions. Price rises are unavailable for this archive.
            The archive cannot verify timing or score this server's active shortlist.
            """
            return saved_ranking

    if renames is not None:
        if renames.get("context") != market.context():
            raise ValueError("Rename review and startup market differ")
        saved_renames = schema.RenameReview.model_validate(renames)

        @server.tool(annotations=readonly)
        def review_renames() -> schema.RenameReview:
            """Compare reset and linked historical screens around reported ticker changes.

            Give identity checks, displaced names and top-three coverage at both slippages.
            Separate coverage gains from model accuracy and any claims of profitability.
            An absent annual model means no probability comparison is available.
            """
            return saved_renames

    if risk is not None:
        if risk.get("context") != market.context():
            raise ValueError("Risk review and startup evidence differ")
        saved_risk = schema.PortfolioRisk.model_validate(risk)

        @server.tool(annotations=readonly)
        def review_risk() -> schema.PortfolioRisk:
            """Review paired marks, sticky loss limits and paper entry checks from the startup book.

            Use only for an explicitly requested paper account review. Report the first breach,
            missing evidence and carried triggers. For version 2, report missing_holding_fields
            when present, joint_quantity and each available next_lot_limits. Null means unknown.
            Use first_breach_details for the original trigger and drawdown_history for the worst
            observed loss on each path. With opening_equity_missing, withhold daily loss and sizing.
            Report purchase_reconciliation when supplied. An unmatched purchase can leave exposure unknown.
            Later quote changes require a fresh startup review. This tool returns the saved snapshot.
            When proposal_window is present, use only its quantity at checked_at. Report the exclusive
            expires_at deadline, limiting inputs and changed listings. A saved joint_quantity describes
            the original comparison and cannot renew an expired proposal.
            If trade_audit is present, distinguish pending trades from conflicts with closed bars.
            Explain which price or size was disputed and keep the first loss breach visible.
            For proposal_volume, compare each feed to the approval floor and its own earlier counts.
            Report missing or lower readings separately from a shortfall against requested shares.
            For correlation, show each signed coefficient, the absolute limit and unknown pairs.
            For damaged entry refusals, report malformed_clocks and the last_consumed_at cutoff.
            An unavailable proposal does not cancel a stop or loss breach on an existing holding.
            Never treat a clear check as an order or fill.
            """
            return saved_risk

    @server.tool(annotations=readonly)
    def explain_rejection(ticker: str) -> schema.Explanation:
        """Explain why a qualified listing was excluded or remains eligible."""
        return schema.Explanation.model_validate(market.explain(ticker))

    @server.tool(annotations=readonly)
    def paper_plan(ticker: str, cost_bps: StrictFloat | None = None,
                   capital: StrictFloat = 100000.0, gross_move_pct: StrictFloat | None = None) -> schema.Plan:
        """Size a hypothetical plan. Optionally test a stated percentage move against both cost scenarios."""
        return schema.Plan.model_validate(
            economics.paper_plan(market, ticker, cost_bps, capital, gross_move_pct=gross_move_pct)
        )

    @server.tool(annotations=readonly)
    def compare_strategies(cost_bps: StrictFloat | None = None,
                           capital: StrictFloat = 100000.0) -> schema.Comparison:
        """Replay top picks, controls, shared cash and doubled costs over five sessions."""
        return schema.Comparison.model_validate(economics.compare_strategies(market, cost_bps, capital))

    @server.tool(annotations=readonly)
    def evaluate_forward() -> schema.Forward:
        """Inspect one saved screen configured at startup. No client file access.

        Check session_audit for daily receipt gaps and capture_timing before quoting wins. Unknown timing
        cannot establish a forward call. Check diagnostic_status and diagnostic_blockers. Economic snapshots
        include original decision coverage. After maturity compare normal and doubled costs,
        completed net wins, uncertainty, eligible pool and benchmark coverage. Never infer verified
        performance from a local replay.
        """
        return schema.Forward.model_validate(forward if forward is not None else {
            "context": market.context(), "status": "unavailable", "capture_timing": None,
            "reason": "No saved screen configured at startup.", "verified_forward": False,
            "diagnostic_status": "unavailable", "diagnostic_blockers": ["no_snapshot"],
            "verified_accuracy": False,
        })

    if capacity_enabled:
        from .evidence import EvidenceMarket
        from .forecast_capacity import forecast_capacity as project
        if not isinstance(market, EvidenceMarket):
            raise ValueError("Supply dated evidence to project forecast capacity")
        if history is not None:
            project(market, history=history)

        @server.tool(annotations=readonly)
        def forecast_capacity(windows: StrictInt | None = None, cadence: StrictInt | None = None,
                              candidate_rows: StrictInt | None = None, reservation_bytes: StrictInt | None = None,
                              stored_bytes: StrictInt | None = None, free_bytes: StrictInt | None = None,
                              source_bytes: StrictInt | None = None,
                              source_free_bytes: StrictInt | None = None,
                              source_metadata_bytes: StrictInt | None = None,
                              source_scratch_bytes: StrictInt | None = None) -> schema.ForecastCapacity:
            """Estimate how many full forecast records and later price dates might fit.

            For a new study supply windows (1 to 2000) and optionally cadence (1 or 5 sessions).
            Compare with_followup_time against with_followup. Five more dates may leave no time to record.
            For an existing book omit both. Candidate rows include exclusions. Use reservation_bytes for
            the original record. For a new or compressed book, stored_bytes estimates the gzip file on
            disk. Both exclude the receipt. Free bytes are additional space. Source bytes accrue per venue session
            on the same budget unless a separate source budget is given. With source_bytes, include
            source_metadata_bytes for extra retained files per update and source_scratch_bytes for
            temporary space released before each reservation. Never infer trades or accuracy.
            """
            return schema.ForecastCapacity.model_validate(project(
                market, history=history, windows=windows, cadence=cadence, candidate_rows=candidate_rows,
                reservation_bytes=reservation_bytes, stored_bytes=stored_bytes, free_bytes=free_bytes,
                source_bytes=source_bytes,
                source_metadata_bytes=source_metadata_bytes, source_scratch_bytes=source_scratch_bytes,
                source_free_bytes=source_free_bytes))

    if forecast_review is not None:
        from .forecast_windows import WindowReceipt, check_review_calendar
        from .forecasts import _reservation_set_id
        if history is None:
            raise ValueError("Forecast review requires a configured book")
        history._check(market, len(market.sessions) - 1)
        records = [(market.sessions[i].isoformat(), digest) for i, (digest, _) in history._records.items()]
        if (forecast_review.get("context") != market.context()
                or forecast_review.get("study_id") != history.study_id
                or forecast_review.get("open_dates") != list(history.open_dates)
                or forecast_review.get("reservation_set_id") != _reservation_set_id(history.study_id, records)):
            raise ValueError("Forecast review and history disagree at startup")
        window_receipts = {
            i: WindowReceipt(digest, *history._receipts[i], sum(row.status == "scored" for row in rows.values()))
            for i, (digest, rows) in history._records.items()
        }
        check_review_calendar(market, forecast_review, history.planned_indexes, window_receipts, history.open_dates)
        saved_review = schema.ForecastReview.model_validate(forecast_review).model_copy(deep=True)

        @server.tool(annotations=readonly)
        def review_forecasts() -> schema.ForecastReview:
            """Trace frozen five-session shortlists and simulated outcomes from the startup book.

            Count open, missed and pending signals before quoting disjoint.calls. Separate direction
            from net wins. Use listing_continuity to compare the first pick and top three.
            Check assignment_continuity separately when dated instrument mappings are available.
            Compare due_date_comparison at each fifth decision with the latest outcomes.
            Compare due_date_session_gaps with session_gaps and inspect outcome_revisions for net win reversals.
            Check issuer_outcomes for concentration and the range after excluding one issuer.
            Compare normal and doubled costs, coverage and limitations. Display filters
            leave study totals unchanged. This review cannot verify accuracy or place trades.
            """
            return saved_review

    if sales is not None:
        if sales.get("context") != market.context():
            raise ValueError("Paper sales do not belong to the configured market")
        saved_sales = schema.PaperSales.model_validate(sales)
        if saved_sales.version == 2 or saved_sales.decisions is not None:
            from .forecast_sales import call_inventory
            inventory = call_inventory(market, history)
            if saved_sales.decisions is None or saved_sales.decisions.model_dump(include=set(inventory)) != inventory:
                raise ValueError("Paper sales require the original forecast receipts")

        @server.tool(annotations=readonly)
        def review_sales() -> schema.PaperSales:
            """Reconcile the configured simulated lots. Separate price rises from after-fee and income results.

            When decisions are supplied, report missing calls and disputed lots separately.
            For version 3 inspect chain for unmatched positions, executions and return conflicts.
            Report purchase disputes as unresolved for both outcomes. For purchase_volume,
            distinguish the earlier floor, required shares and reported cumulative reading.
            Check chain.purchase_conflicts even with no details. A closure in another
            receipt affects the named proposal. Distinguish it from a decision mismatch.
            Compare the original forecast with the sale after fees. These selected
            sales cannot establish forecast accuracy or authorize a trade.
            """
            return saved_sales

    if minute_replay is not None:
        from .evidence import EvidenceMarket, _clock
        from .provenance import require_implementation
        from .validation import _digest

        require_implementation(minute_replay)
        if (not isinstance(market, EvidenceMarket)
                or any(minute_replay.get(k) != market.context()[k] for k in ("exchange", "timezone", "currency"))
                or minute_replay.get("synthetic") != market.synthetic
                or _clock(minute_replay.get("latest_receipt")) > market.evidence.cutoff
                or minute_replay.get("replay_id") != _digest({k: v for k, v in minute_replay.items()
                                                              if k != "replay_id"})):
            raise ValueError("Use matching dated evidence, venue, cutoff and an unchanged minute replay")
        saved_minutes = schema.MinuteReplay.model_validate(minute_replay)

        @server.tool(annotations=readonly)
        def replay_intraday() -> schema.MinuteReplay:
            """Compare historical minute rankings and costs on a separate, preloaded pool.

            Check refused orders, execution assumptions, training coverage and unresolved holdings.
            Distinguish standing retries from those requiring a receipt before a later opening.
            Give the last reconciled close with observed_drawdown. Keep final results unknown after a halt.
            Report price rises separately from net wins. Do not combine overlapping scenarios.
            """
            return saved_minutes

    if reactions is not None:
        if reactions.get("context") != market.context():
            raise ValueError("Disclosure review does not belong to the configured market")
        saved_reactions = schema.Reactions.model_validate(reactions)

        @server.tool(annotations=readonly)
        def review_reactions() -> schema.Reactions:
            """Compare publication and first availability of local filings and news.

            Compare paired previous-close and first-open excess in opening_comparison
            under each spacing horizon. Check missing prices and pending sessions. Use follow_ups for later news,
            single-report groups and issuer concentration. Never attribute a move to a headline.
            """
            return saved_reactions

    for index in (feedback_index, quantity_index):
        if index is not None:
            if horizon_replay is None:
                raise ValueError("Diagnostics require the configured horizon replay")
            index.verify(market, history, horizon_replay)

    if horizon_replay is not None:
        if (history is None or horizon_replay.get("study_id") != history.study_id
                or horizon_replay.get("context") != market.context()):
            raise ValueError("Horizon replay does not belong to the configured market and book")
        replay_schema = schema.FundedHorizonReplay if "funded" in horizon_replay else schema.HorizonReplay
        if "account_dependence" in horizon_replay.get("funded", {}):
            replay_schema = schema.DependenceReplay
        if "stop_review" in horizon_replay:
            replay_schema = {
                schema.HorizonReplay: schema.StopReturnReplay,
                schema.FundedHorizonReplay: schema.StopFundedReplay,
                schema.DependenceReplay: schema.StopDependenceReplay,
            }[replay_schema]
        if "recency_review" in horizon_replay:
            replay_schema = create_model("Recency" + replay_schema.__name__, __base__=replay_schema,
                                         recency_review=(schema.HistoricalReview, ...))
        if "profit_review" in horizon_replay:
            replay_schema = create_model("Profit" + replay_schema.__name__, __base__=replay_schema,
                                         profit_review=(schema.ProfitReview, ...))
        if "release_review" in horizon_replay:
            replay_schema = create_model("Release" + replay_schema.__name__, __base__=replay_schema,
                                         release_review=(schema.ReleaseReview, ...))
        if "rank_review" in horizon_replay:
            replay_schema = create_model("Rank" + replay_schema.__name__, __base__=replay_schema,
                                         rank_review=(schema.RankReview, ...))
        if "paired_orders" in horizon_replay:
            replay_schema = create_model("Paired" + replay_schema.__name__, __base__=replay_schema,
                                         paired_orders=(schema.PairedReview, ...))
        if "participation_cash" in horizon_replay:
            replay_schema = create_model("Cash" + replay_schema.__name__, __base__=replay_schema,
                                         participation_cash=(schema.ParticipationCash, ...))
        if "two_stage_cash" in horizon_replay:
            replay_schema = create_model("TwoStage" + replay_schema.__name__, __base__=replay_schema,
                                         two_stage_cash=(schema.TwoStageCash, ...))
        if "market_review" in horizon_replay:
            replay_schema = create_model("Market" + replay_schema.__name__, __base__=replay_schema,
                                         market_review=(schema.MarketReview, ...))
        if "breadth_review" in horizon_replay:
            replay_schema = create_model("Breadth" + replay_schema.__name__, __base__=replay_schema,
                                         breadth_review=(schema.HistoricalReview, ...),
                                         breadth_history=(schema.BreadthHistory, ...))
        if "slot_review" in horizon_replay:
            funded = create_model("SlotFunding", __base__=replay_schema.model_fields["funded"].annotation,
                                  scenarios=(list[schema.ReviewedSlotPair | schema.SlotPair], ...),
                                  stress_examples=(dict[str, schema.StressExamples], ...),
                                  slot_screen=(schema.SlotScreen, ...))
            replay_schema = create_model("Slots" + replay_schema.__name__, __base__=replay_schema,
                                         funded=(funded, ...), slot_review=(schema.SlotReview, ...))
        if "cash_reservations" in horizon_replay:
            from .cash_reservations import checked_reservations
            replay_schema = create_model("Reserved" + replay_schema.__name__, __base__=replay_schema,
                                         cash_reservations=(schema.CashReservations, ...))
            saved_reservations = schema.CashReservations.model_validate(checked_reservations(horizon_replay))

            @server.tool(annotations=readonly)
            def review_cash_reservations() -> schema.CashReservations:
                """Compare one shared budget across historical swing and positional offers.

                Inspect continuous, paused and restarted paths under both charges and adverse stops.
                Read boundary for feedback changes and later for the change from carried equity.
                Check warmup, missing dates, completed sales and drawdown before comparing results.
                Compare decision_id and cash_review_id, then read paired_daily_pp for uncertainty.
                The frozen comparison cannot change a pick, promote a model or place an order.
                """
                return saved_reservations

        if "hold_review" in horizon_replay:
            from .hold_review import checked_hold
            replay_schema = create_model("Holding" + replay_schema.__name__, __base__=replay_schema,
                                         hold_review=(schema.HoldReview, ...))
            saved_hold = schema.HoldReview.model_validate(checked_hold(horizon_replay))

            @server.tool(annotations=readonly)
            def review_holding_exits() -> schema.HoldReview:
                """Compare holding with requests to sell after the fifth close in the saved historical replay.

                Report training coverage, unresolved pairs and executed sales separately from requests.
                Use common closes when accounts end early. Keep costs, stop cases and restarts separate.
                These results cannot validate future accuracy or authorize a trade.
                """
                return saved_hold

        if "exit_windows" in horizon_replay:
            from .exit_windows import checked_windows
            replay_schema = create_model("Windowed" + replay_schema.__name__, __base__=replay_schema,
                                         exit_windows=(schema.ExitWindows, ...))
            saved_windows = schema.ExitWindows.model_validate(checked_windows(horizon_replay))

            @server.tool(annotations=readonly)
            def review_exit_windows() -> schema.ExitWindows:
                """Compare historical fifth-close decisions across training and signal windows.

                Match holding_id to review_holding_exits().review_id. Check coverage before comparing
                rolling forecasts. Separate swing-only dates from dates shared with the longer horizon.
                Compare accounts after costs. This replay cannot verify accuracy or authorize a trade.
                """
                return saved_windows

        if "qualification_history" in horizon_replay:
            from .qualification_history import checked_history
            replay_schema = create_model("Qualification" + replay_schema.__name__, __base__=replay_schema,
                                         qualification_history=(schema.QualificationHistory, ...))
            saved_qualification = schema.QualificationHistory.model_validate(checked_history(horizon_replay))

            @server.tool(annotations=readonly)
            def review_qualification_history() -> schema.QualificationHistory:
                """Compare positional selections using prior issuer qualifications over 90 sessions.

                Compare history with largest, fresh and relative in released, withheld and later periods.
                Count changed dates and unknown outcomes at both costs before reading paired intervals.
                Use funded continuous and restart accounts for returns and drawdown. Check the common
                close for realized sales and open positions. This replay cannot verify future accuracy,
                change a forecast, promote a model or place an order.
                """
                return saved_qualification

        saved_replay = replay_schema.model_validate(horizon_replay)

        if "participation_cash" in horizon_replay or "two_stage_cash" in horizon_replay:
            from .cash_replay import cash_summary
            cash_schema = schema.TwoStageSummary if "two_stage_cash" in horizon_replay else schema.CashSummary
            saved_cash = cash_schema.model_validate(cash_summary(horizon_replay))

            @server.tool(annotations=readonly)
            def review_cash_forecasts() -> cash_schema:
                """Compare historical cash forecast error and results of positive selections.

                Inspect both periods at each cost. Read checks.missing before interpreting a pass.
                Use ordering.common_errors at each cost for daily average and within-date error.
                Check multi_order_dates before comparing stocks. Check mixed dates, unknowns and how often
                each model had multiple positive candidates before interpreting a ranking advantage.
                Compare shared, added and removed orders with the paired cash difference. Observed sales
                omit missing exits. No funded returns, verified accuracy or current recommendations.
                """
                return saved_cash

        from .horizon_benchmark import benchmark_summary
        benchmarks = schema.BenchmarkSummary.model_validate(benchmark_summary(horizon_replay))

        @server.tool(annotations=readonly)
        def review_benchmarks() -> schema.BenchmarkSummary:
            """Compare the frozen direction and profit calls with simple controls at both costs.

            Separate forecast accuracy from after-cost wins. Compare advantage_over_prior_pp with
            its paired bounds. Show sales and wider coverage_stress ranges apart from Wilson intervals.
            Check precision_bounds and recall_bounds. Show missed positives, abstentions,
            unresolved entries and exits, excluded paths, sample sizes and uncertainty. Check
            original and corrected results separately. Report funded drawdown only if available.
            In ranking compare roc_auc with within_date_auc and mixed_dates, average_precision with
            prevalence, and recall with all_positive_recall. Quote positive_abstentions separately.
            Use profit_by_direction to test whether higher rise scores also rank net winners higher.
            In accounts.cases compare realized net by sale year with the equity change including open
            positions. Use stop_fill_review to separate matched intraday stop losses from subsequent
            account changes. Check whether omitting the best sale quarter leaves a gain. Use window_extension
            for extra swing dates at the same cutoff. Do not pool the two schedules or count shared sales twice.
            In date_controls separate the cash effect of skipped dates from filtering stocks on retained
            dates. Quarterly rotations are retrospective comparisons and cannot establish timing skill.
            Ranking cannot establish calibration or profitability.
            Historical simulations cannot establish forward accuracy or change the picks.
            """
            return benchmarks

        @server.tool(annotations=readonly)
        def replay_horizons() -> replay_schema:
            """Inspect historical 15- and 90-session simulations, never verified forward grades.

            Compare original terminal evidence with later corrections. Report pending observations,
            full-path exclusions, profitable fills and benchmark matches under both cost assumptions.
            Use session_gaps for every affected date. gap_reasons counts only the first problem per path.
            Compare first_per_issuer with all offers and paired_advantage_pp with zero on each target.
            Show unresolved bounds, scored counts and overlap before interpreting a difference.
            In funded.proposal_cash compare per_rank at both costs. Show skipped, unfilled and completed
            counts. A null side has no settled comparison. A refused order cannot earn a win.
            Inspect walk_forward for prior error corrections, training dates and matched sales.
            Use annual_updates to separate changes in ranked inputs from changes in the correction.
            Show added and removed offers even if the kept rate stays flat. These are proposed trades.
            Check profit_brier_change and profit_brier_bounds both per sale and by_date.
            Report calibration_gap_pp on each model's kept sales separately, including the first-offer subset.
            If peer_momentum is present, compare adjusted subsets with their original forecasts.
            If rsi_momentum is present, compare matched profit and direction errors with the score correction.
            Read feedback_review for earlier positive calls, unknown tests and matched account outcomes.
            Use positive_feedback.comparison at both costs. In winner_capture report eligible_wins,
            captured, missed and unresolved. Check by_decision for added and removed winners.
            Capture uses separate simulated budgets. It cannot show funded returns or forecast accuracy.
            In exit_windows, check coverage and compare rolling forecasts on shared dates.
            In profit_review, compare holding with an exit at the next executable opening after the first
            profitable swing close. An opening gap can erase the gain. Show unresolved pairs separately.
            Compare original annual positives with the full pool under both costs. Check training before
            interpreting the learned rule. It keeps the original plan when the fit is unavailable.
            In release_review only released windows end strictly before the configured boundary.
            Compare original and rolling errors on matched sales. Report withheld and pending offers.
            Use release_review.funded for the earlier account. Ordinary accounts can cross the boundary.
            In rank_review compare purchase mean_cash per slot with direction, uniform selection and cash.
            In paired_orders compare price and order rankings of net gains. Show missing and unscored dates,
            both costs, and the full difference separately from the complete pairs in paired_sales.
            Compare observed.rise_bounds_pct and win_bounds_pct for scored orders. The interval in
            difference.sensitivity.win_gap_bounds counts winners. Cash must strictly exceed its floor.
            A shared unresolved order can cancel in a difference while both cash amounts remain unknown.
            Show complete and incomplete choice dates. A date with a winner can still lose money.
            Report actual wins and completed sales separately. Reconstructed picks are historical only.
            Use overlap to separate first offers from repeated issuers. Give qualifying dates,
            disjoint windows and the bounds on net wins. Distinguish rises from profitable sales.
            In participation_cash compare direct and participation cash estimates at both costs.
            In two_stage_cash compare direct cash with purchase probability times conditional net cash.
            Keep signal_only out of the checks because those signals can cross the release boundary.
            Report training and withheld dates. Keep released and later results separate.
            Each proposal has an independent budget. These estimates cannot change current picks.
            With forecast deviation enabled, compare deviation_review and both funded accounts.
            For training_spacing, inspect the first activation dates and spacing_review. Use spacing_matches
            on identical purchases and spacing_attribution for the separate effects on account cash.
            For recency_review, compare recent against spaced. Report effective dates, adjusted sales,
            probability errors and recency_matches on each account's own purchases. Check recent_vs_spaced.
            In market_review, use prior_market as the primary test and same_market as a sensitivity check.
            Keep refused proposals separate from missing market evidence in market_checks.
            For breadth_review, inspect breadth_history for missing listings, then compare breadth with spaced
            on the same sales in breadth_matches. This estimate never changes the live shortlist.
            For slot_review compare original, qualified and affordable. Use funded.slot_screen for refusals
            and slot_sales for lower-ranked purchases. Later ranks use reconstructed historical estimates.
            Check choices for dates with alternatives and membership changes. The gain_rank preview uses
            ordinary costs before funding. Never count it as a simulated order or a realized return.
            Use slot_marks to attribute the difference at the last shared close. Report excluded sessions and
            open holdings. Keep partial comparisons in mark_comparisons separate from completed returns.
            Use slot_review.cost_comparisons for cost sensitivity at one close across all six accounts.
            Use slot_review.stress_screen for the full pool and slot_stress for the three independent accounts
            that require a positive projected gain after doubled costs. Compare guarded with affordable,
            rescreened with guarded and ranked with rescreened. Report the scenario rates separately.
            Check control_hurdle for the original Affordable purchases at their reserved quantities.
            Use funded.stress_examples for individual estimates. Only the full counts describe coverage.
            No purchase probability is used. An idle account has no measured win rate.
            Separate fees and slippage from changed purchases, sizes and exits. Exclude later movement
            in extensions and never use hypothetical repricing as training data or accuracy evidence.
            Use slot_review.action_audit to count distinct bonus events. Hypothetical proceeds never
            settle a halted account, verify a sale or supply a training label.
            For gross_correction, check gross_review and compare gross_fit against spaced. Inspect
            order_review for proposed shares, costs and refusals before explaining an idle account.
            In lot_comparison, distinguish removing earlier sales from replaying cash and later orders.
            A null effect means at least one account is incomplete. Never infer a fill from a projection.
            For stop_review compare stop_fit with both spaced and gross_fit. Report adjusted sales,
            paired errors and after-cost changes separately. The stop and target rules stay fixed.
            For stop_fill_review use the standard and intraday accounts for each policy. The intraday
            comparison keeps opening gaps and stresses later stop hits at the session low. Report
            direct and downstream effects separately. Withhold changes when either account stopped.
            For date_controls compare original, matched and confirmed. Matched keeps original offers
            on days with at least one confirmation. Multiple needs at least two confirmations.
            Compare completed shifted schedules with matched. Never train or trade on rotations.
            Check account_dependence for repeated issuer dates and the effect of omitting an issuer or a
            signal quarter. Compare subtraction with full replay. Avoid pooling repeated settings as new evidence.
            Inspect false negatives, calibration and sale outcomes before interpreting accuracy.
            Inspect quantity_model for earlier sales and quantity_review for unsupported comparisons.
            Use quantity_audit on identical purchases and fixed_fill_stress to separate fees from changed trades.
            For opening_review, explain order refusals using opening_audit. Compare capped_vs_refit with
            refit_cost_stress separately. Only complete shared accounts support a full comparison.
            Check retry_after_receipt before comparing different retry clocks.
            For recovery, keep full paths separate from sales before a gap. Report unresolved
            holdings and separate the effect of adding sales from changing the forecast.
            When funded is present, check the accounts and their last common close before reporting
            the effect of a veto. Use calendar.years for one continuous account per cohort. Compare
            release_review.funded.window_extension on the same terminal close when available.
            """
            return saved_replay

    @server.tool(annotations=readonly)
    def market_overview() -> overview_schema:
        """Describe the configured exchange, data quality and market breadth at the last close."""
        return overview_schema.model_validate({**market.overview(), **extra})

    @server.tool(annotations=readonly)
    def screen_stocks(limit: StrictInt = 5) -> schema.Screen:
        """Rank eligible listings, show up to 1–50 WATCH rows and summarize exclusions."""
        return schema.Screen.model_validate(market.screen(limit))

    @server.tool(annotations=readonly)
    def pick_stocks(ticker: str | None = None, limit: StrictInt = 5, basis: picks.Basis = "combined",
                    direction: picks.Direction = "any", change: picks.Change = "any", updated: picks.Updated = "any",
                    previous_direction: picks.Direction = "any",
                    prior_accuracy: picks.PriorAccuracy = "any", prior_result: picks.PriorResult = "any",
                    prior_sale: picks.PriorSale = "any", prior_sale_accuracy: picks.PriorAccuracy = "any",
                    prior_profit_accuracy: picks.PriorAccuracy = "any",
                    horizon: picks.Horizon = "any", horizon_filter: picks.HorizonFilter = "any",
                    feedback_filter: picks.FeedbackFilter = "any",
                    order_size: StrictInt | None = None,
                    sector_review: picks.SectorReview = "any", call_filter: picks.CallFilter = "any",
                    rsi_trend: picks.RsiTrend = "any", affordable_first: StrictBool = False,
                    require_entry_review: StrictBool = False,
                    limit_extension: StrictBool = False,
                    keep_slots: list[str] | None = None,
                    profit_filter: picks.ProfitFilter = "any", min_profit_probability: StrictFloat | None = None,
                    max_stop_sigma: StrictFloat | None = None,
                    compare_sessions: StrictInt | None = None, report_days: StrictInt = 120, news_days: StrictInt = 7,
                    min_rise_probability: StrictFloat | None = None, reward_risk: StrictFloat = 2.0,
                    capital: StrictFloat = 100000.0, cost_bps: StrictFloat | None = None,
                    gross_move_pct: StrictFloat | None = None) -> pick_schema:
        """Compare latest and prior signals, filings and news. Inspect one ticker or filter the full market.

        Use updated for events since the comparison date. Only recorded forecasts have probabilities.
        Use call_filter for original rise calls or stocks added, retained or removed between recorded dates.
        Use rsi_trend for five-session changes in 14-change RSI. The filter adds no vote or probability.
        Use require_entry_review to check next-session actions and a usable time window before assigning slots.
        Use limit_extension to keep WATCH closes up to the prior 20-close mean plus three ATR14.
        The interval starts at opens_at and ends just before expires_at. A current review may expire before open.
        Check entry_checks for exclusions. Covered names still require separate risk and price checks.
        Use affordable_first to check individual lot, cost and net target constraints before assigning
        contested slots. Report original ranks and reasons. The reference close cannot establish a fill.
        Pass selected slot_refs values as keep_slots to revisit unchanged scenarios at the same decision.
        Inspect slot_checks before describing a name as retained. This grants no authority to trade.
        Prior accuracy and result filter the most recent fully elapsed study window, including missing dates.
        Correct direction and profitable fills are different outcomes.
        Use prior_sale, prior_sale_accuracy and prior_profit_accuracy to inspect the last mature
        independent sale, even for direction non-calls. These require a profit forecast book.
        Profit filters need a separate model. Kept and removed refer to the original three before sizing.
        Use joint_kept or joint_removed for books registered to test both profit and sale price. Check joint_reason.
        Use max_stop_sigma for a ceiling on the original stop distance in daily volatility units.
        Choose horizon swing or positional for recorded 15- or 90-session estimates in direction model rank order.
        Check forecast_calendar for the next open, review gaps and original schedule limits.
        For a separate signal at maturity, check missing_with_followup and followup.time_available.
        A missed deadline requires a new signal and snapshot. Never move an older forecast to a later opening.
        Use horizon_filter disagree for different pass decisions. Neither longer forecast has an outcome grade.
        With positive feedback enabled, use feedback_filter reviewed for both dated projections.
        Added or removed compares confirmation against the prior-error refit on the same day.
        With the quantity model enabled, supply order_size in whole shares and one horizon. Use original costs.
        Check order_analysis on both dates for valid lots, independent limits and missing annual support.
        These historical estimates never change a vote, rank or target.
        Filter sector_review using current, pending, expired, conflict or unreviewed.
        Long setups include illustrative targets, stop-loss and alternative price and cost scenarios.
        Use gross_move_pct to test one assumed percentage move at fixed and resized quantities.
        """
        if feedback_filter != "any" and feedback_index is None:
            raise ValueError("Start the server with --horizon-replay --positive-feedback")
        if order_size is not None and quantity_index is None:
            raise ValueError("Start the server with --horizon-replay --quantity-model")
        result = picks.pick_stocks(
            market, history=history, ticker=ticker, limit=limit, basis=basis, direction=direction, change=change,
            updated=updated, previous_direction=previous_direction, compare_sessions=compare_sessions,
            prior_accuracy=prior_accuracy, prior_result=prior_result,
            prior_sale=prior_sale, prior_sale_accuracy=prior_sale_accuracy, prior_profit_accuracy=prior_profit_accuracy,
            horizon=horizon, horizon_filter=horizon_filter,
            feedback_filter=feedback_filter, _feedback_index=feedback_index,
            order_size=order_size, _quantity_index=quantity_index,
            sector_review=sector_review, call_filter=call_filter, rsi_trend=rsi_trend,
            affordable_first=affordable_first, keep_slots=keep_slots,
            require_entry_review=require_entry_review,
            limit_extension=limit_extension,
            min_profit_probability=min_profit_probability, profit_filter=profit_filter,
            max_stop_sigma=max_stop_sigma,
            report_days=report_days, news_days=news_days,
            min_rise_probability=min_rise_probability, reward_risk=reward_risk, capital=capital, cost_bps=cost_bps,
            gross_move_pct=gross_move_pct,
        )
        if affordable_first:
            schema.Affordability.model_validate(result["affordability"])
        return pick_schema.model_validate({**attach_quotes(result, quotes), **extra})

    @server.tool(annotations=readonly)
    def analyze_stock(ticker: str) -> schema.Analysis:
        """Explain an EXCHANGE:SYMBOL, including rejection reasons or hypothetical stop and target."""
        return schema.Analysis.model_validate(attach_quotes(market.analyze(ticker), quotes))

    @server.tool(annotations=readonly)
    def backtest_picks(limit: StrictInt = 3, horizon: StrictInt = 5,
                       cost_bps: StrictFloat = 20.0) -> schema.Backtest:
        """Replay 1–50 picks over 1–252 sessions with round-trip costs in basis points."""
        return schema.Backtest.model_validate({
            "context": market.context(), **backtest(market, limit, horizon, cost_bps)
        })

    server.run(transport="stdio")
