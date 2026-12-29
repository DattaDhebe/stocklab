# Does an issuer’s recent history change the first pick?

Suppose two stocks qualify for a 90-session position. One issuer also
qualified on three earlier dates. The other appears for the first time.
Would counting those earlier appearances change the ranking? If it did,
would the new choice earn more after costs?

StockLab compares four rules on the same historical offers. Start with
**History vs Relative**. That pair isolates the effect of adding one
predictor. The experiment leaves the recorded picks and forward grades
unchanged.

## Run a short example

Use the [development checkout](../README.md#try-the-development-checkout)
in a separate Python 3.11+ environment. In PowerShell, choose a fresh
directory for the fictional evidence.

```powershell
python -m pip install ".[mcp]"
$d = stocklab demo --market us --format slot-replay --output practice-history | ConvertFrom-Json
$inputs = @(
  "--evidence", $d.evidence, "--selector", "full", "--as-of", $d.as_of,
  "--book", $d.book, "--study-id", $d.study_id,
  "--two-stage-cash", "--cash-from", $d.first_signal,
  "--release-before", "2025-12-25", "--qualification-history"
)
$q = stocklab replay-horizons @inputs --qualification-summary --funded-horizons --order-dashboard practice-history/orders.html | ConvertFrom-Json
$q.periods.later | Format-List scheduled_dates, comparison_dates, competing_dates, missing_dates, unscored_dates
$q.periods.later.costs.normal.comparisons.relative
$q.funded.restart.adverse_costs.doubled.accounts.history
```

Open **practice-history/orders.html** and find **Does issuer history
change the pick?** The six fictional dates are too few to compare
competing stocks. Expect unavailable returns. The [chart guide](benchmarks.md#does-issuer-history-change-the-pick)
explains what to inspect on a longer history.

For a [participation study](participation_cash.md), add
`--qualification-history` to that example’s options, using
`--participation-panel PATH` in place of [`--two-stage-cash`](two_stage_cash.md).
Keep the original panel digest for repeat runs. Both methods require
`--cash-from` and `--release-before`. Omit `--qualification-summary`
to keep the full replay with the comparison under `qualification_history`.
The HTML dashboard also requires `--funded-horizons`.

For [agent access](agents.md#review-cash-forecasts), use
`stocklab serve --horizon-replay @inputs` at startup. Call the read-only
`review_qualification_history()` tool with no arguments. Match its
`cash_review_id` to the underlying cash review’s `review_id`. Check
the study, currency, dates and `synthetic` flag before comparing results.

## How the rules choose

A stock qualifies if both normal and doubled costs leave a positive
order quantity and a positive forecast of net cash. Its starting score
is the smaller of the two forecasts. Count qualifying sessions for the
same issuer over the preceding 90 venue sessions, excluding today.
This includes earlier candidates that were never selected, even across
a ticker change. A qualification says nothing about an earlier sale.

| Rule | First choice |
| --- | --- |
| `largest` | Highest starting score |
| `fresh` | Fewest earlier qualifying sessions |
| `relative` | Highest score after correcting for errors relative to other stocks on the same date |
| `history` | Same correction with one additional predictor, the natural logarithm of one plus the issuer’s count |

Ties go to the higher starting score, then the first ticker in ascending
order. With a complete lookback, a single qualifier gets every rule’s
vote and an empty pool leaves every rule idle. A missing scheduled
observation or unavailable required forecast leaves a gap in the
lookback. A known empty pool keeps that history intact.

## What the models can learn

Both corrections use the same earlier dates with multiple qualifiers.
Only holding windows due **before January 1 of the decision year** can
enter the annual fit. A confirmed refusal to fill contributes zero.
If either cost outcome is unknown for any qualifier, the entire date
stays out of training.

For each stock the error is the lower realized net cash minus the lower
forecast. StockLab subtracts each date’s average from the errors and
predictors, then fits ridge regressions without an intercept. Each date
gets equal weight. Both fits use the doubled-cost order inputs, including
market participation when supplied. They need at least 300 observations
across 120 dates spanning 1,095 calendar days and centered errors of both
signs. Until then, dates with competing stocks remain unscored.

## Read the evidence in three steps

1. **Check coverage.** In `periods`, `released` contains earlier signals
   whose windows ended before the cutoff. `withheld` keeps earlier
   signals that did not clear it. `later` starts at the cutoff.
   Compare scheduled dates with `comparison_dates`, including idle
   decisions. Only `competing_dates` had multiple choices. Check missing,
   warmup, unscored and outside-calendar counts.
2. **Inspect changed picks.** Under each cost schedule,
   `comparisons.relative` compares History with Relative only where
   they chose different stocks. Check better, worse, tied and unknown
   counts. Pending outcomes remain unknown. `net_difference` sums
   known pairs in account currency. `complete_difference` is unavailable
   with any unknown pair. `without_best_date` removes the largest known
   difference. Rule win rates use completed sales. Overlapping orders
   can make their Wilson intervals too narrow.
3. **Check the accounts.** Separate orders can reuse capital. Compare
   funded returns, drawdown and benchmark within `continuous` or
   `restart`. Continuous carries positions across the cutoff. Restart
   begins with fresh capital at the first later decision and keeps
   earlier qualification history. Repeat at normal and doubled fees
   under both standard stops (`costs`) and stressed fills (`adverse_costs`).
   A changed affordable quantity can prevent an order from filling.

When a window is incomplete, check `common.all.through` if available.
It marks the last shared valuation across the four rules and cost and
stop scenarios. `common.without_fresh` checks the other three rules
separately and can end on a different date. At a shared close,
`history.vs_relative.total` compares equity changes, including unrealized
gains and losses on open positions. A valuation does not close a position.
These historical results cannot establish future accuracy or authorize
trades.
