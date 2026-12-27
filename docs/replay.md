# How to read a replay

This guide covers the CSV target experiment. For a manifest, shared cash or the fixed five-session stop and time exit use [compare-strategies](economics.md). Selection and exit policies are separate. Both selectors work with the CSV replay.

Ask the agent to run `backtest_picks(limit=3, horizon=5, cost_bps=20)`. Start with `windows`, `picks.resolved_trades`, `picks.skips` and `picks.unresolved`. These counts show how much of the ranking you could actually test. The five most recent selections appear in `recent_picks`, including skipped and unresolved outcomes.

Check `decision_coverage.gaps` for missing listings or benchmark history visible in
the supplied data. An incomplete watchlist can leave money in cash or change the
top picks even when every selected trade has a known outcome. CSV cannot detect a
listing or session missing from the entire file.

## What one window measures

Snapshot capture and evaluation reject future CSV session dates using
the current UTC date. A CSV has no venue clock to verify whether today's
close is available. For [dated evidence](evidence.md), the configured
decision instant must have arrived before capture. Evaluation also
requires the valuation cutoff to have passed.

1. At the close of the last warm-up session, run the screen using information through that date. Freeze the top `limit` WATCH listings and their stop and target levels. Each pick gets one equal slot. Empty slots hold cash at zero interest.
2. Enter at the next observed session's open only if the price is strictly between the two levels. An opening price outside that range leaves the slot in cash. Never promote another stock based on tomorrow's prices.
3. Start testing the price range on the entry day. On subsequent days, a gap through either level exits at the open. Otherwise use the touched level. If a daily bar spans both levels and the open is between them, count the stop first. Without a hit, exit at the last close in the window.
4. Subtract `cost_bps / 10000` once from each filled trade's fractional return. For example, an entry at 100 and exit at 103 earns 2.8% after 20 basis points of round-trip costs. If this was the only pick in two slots, the portfolio earns 1.4% for the window.
5. Hold proceeds as cash until the window ends. Re-screen at that close and enter the next window at the following open. Ignore any trailing partial window. Session dates come from the input, so a date missing across the entire file is invisible to the replay.

The supported ranges are 1–50 slots, 1–252 sessions per window and 0–1,000 basis points in round-trip costs. Check what your cost assumption covers. This simulation has no order book, queue, circuit limits, partial fills, dividend cash flows or separate tax model.

## Comparisons

| Result | How to interpret it |
| --- | --- |
| `picks` | Top-ranked WATCH listings. When fewer than `limit` qualify, the remaining slots hold cash. |
| `watch_pool` | All WATCH listings with the same entry, exit and cost rules. The denominator is the greater of the WATCH count and `limit` so both portfolios carry the same spare cash in a thin screen. |
| `benchmark` | Optional index or reference series. Invest the full balance from each window's opening price to its last close, charging the same round-trip cost. It stays invested even when the screen finds nothing. |
| `vs_watch_pool`, `vs_benchmark` | Arithmetic averages over windows complete on both sides. `mean_excess_pp` is the picks' mean return less the comparison mean in percentage points per window. Check how many windows were excluded. |

The pool includes the selected stocks. Comparing against it tests whether sorting the eligible names helped. A benchmark comparison also captures differences in how much cash the screen held. Exchange listings are separate, so one company can occupy multiple slots.

## Reading an accuracy claim

The CSV replay and saved CSV snapshots subtract the round-trip cost
in price units before dividing by the entry price. An exact tie earns
zero. Tiny gains and losses retain their sign for grading. If the
rounded `net_pct` looks flat, check the fractional `net_return` in
`recent_picks` or `selected_outcomes`. A missing return stays null.

- `hit_rate_pct` counts resolved trades with a strictly positive return after costs, divided by all resolved trades. A flat exit counts as a non-win. Check `mean_trade_net_pct` alongside it. Many small wins can coexist with a larger loss.
- `wilson_95_pct` gives a [Wilson interval](https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm) for the observed win rate under an independent binomial model. Shared market moves and repeated picks weaken that assumption. It cannot give the probability of the next pick winning.
- `profit_factor` divides the sum of positive trade returns by the absolute sum of negative ones. It is null when there are no losses.
- `total_return_pct` compounds slot-weighted window returns with a floor of zero wealth. `max_drawdown_pct` is a positive peak-to-trough loss measured at window ends. It can miss larger declines within a window.

A missing or zero-volume stock bar before exit leaves the outcome unresolved. A missing benchmark endpoint invalidates that benchmark window. Affected portfolio totals and drawdowns are null. Resolved trade metrics and matched comparisons remain visible and may be biased. Check exclusions before drawing conclusions.

For a meaningful evaluation, freeze the rule and settings before checking a fresh period. Preserve listings that subsequently disappeared, review price adjustments and keep a dated record of each screen. Rerunning the best settings on the same history does not establish future accuracy.
