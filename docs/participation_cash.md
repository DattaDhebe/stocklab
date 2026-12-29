# Does market participation improve cash estimates?

A market can rise on the strength of a handful of stocks. This historical
experiment asks whether a broader advance helps predict the money a
proposed order would earn after costs. It tests two separate questions.
Does the estimate get closer to the outcome? Does acting on its sign
improve the cash result on the same original shortlist?

To try a comparison using only the order book and its dated evidence,
use the [two-stage cash example](two_stage_cash.md). It estimates the
chance of buying separately from the cash result after purchase. Run
the two experiments separately and compare `control_id` to check that
the underlying proposals, outcomes and control estimates match.

## Try a fictional market

Use the development checkout. Run this PowerShell example in a directory
where `practice-cash` does not yet exist.

```powershell
$d = stocklab demo --market us --format participation --output practice-cash | ConvertFrom-Json
$options = @(
  "--evidence", $d.evidence, "--selector", "full", "--as-of", $d.as_of,
  "--book", $d.book, "--study-id", $d.study_id,
  "--participation-panel", $d.participation_panel,
  "--cash-from", $d.cash_from, "--release-before", $d.release_before
)
$r = stocklab replay-horizons @options | ConvertFrom-Json
$cash = $r.participation_cash
$cash.swing.status
$cash.swing.released.normal.top_3
$cash.positional.withheld_dates
```

The demo covers six signal dates and 30 earlier observation dates.
Five of the 90-session outcomes reach or cross the split. Expect
`insufficient_evidence` and no cash predictions. The short fixture checks
timing and accounting. It cannot validate a model.

Keep the first panel digest with your study. For a repeat on the same
dates, use `stocklab replay-horizons @options --participation-pin $cash.participation.digest`.
A changed input stops the pinned run. The digest covers the dates used
by the comparison. It does not certify the origin or completeness of
a vendor feed. With the MCP extra, use
`stocklab serve --horizon-replay @options` and read
`replay_horizons().participation_cash`. The server reads the files at
startup. The agent cannot pass a path or change the study.

## Compare the decisions

For a compact readout, keep the same PowerShell session and run

```powershell
$brief = stocklab replay-horizons @options --cash-summary | ConvertFrom-Json
$brief.cases | Format-Table horizon, period, cost, scored, missing_forecast, missing_outcome, passed
$brief.cases[0].checks
$brief.cases[0].changes
$brief.swing.ordering.released.participation
$brief.swing.ordering.released.difference
stocklab replay-horizons @options --funded-horizons --order-dashboard practice-cash/orders.html --cash-summary
```

Open `practice-cash/orders.html` locally. The participation panel
compares errors with cash differences. The funded account elsewhere
on the page still uses its own original orders. Each dashboard needs a
new filename.

In **Full WATCH pool**, check how often participation changed the
highest positive forecast. The [worked ranking example](two_stage_cash.md#when-a-better-ranking-keeps-the-same-leader)
explains how a higher score on winner comparisons can leave the leader
unchanged. The panel requires positive order sizes under both cost
schedules and keeps dates with missing forecasts visible.

Expand **Participation first choice** to see how both forecasts did on
the stock ranked first by the participation model. In PowerShell, read
the same selection for each cost schedule.

```powershell
$first = $brief.swing.ordering.released.first_choices
$first.agreement_dates
$picks = $first.by_model.participation
$picks.normal.all
$picks.normal.positive
$picks.doubled.positive
$first.difference.normal
$first.difference.doubled
```

`all` keeps the leader even when its score is zero or negative.
`positive` requires a gain forecast at both costs. Suppose the top
participation forecast is +3 at normal costs and zero at doubled costs.
That choice appears only in `all` at both costs. The original shortlist
uses the normal estimate alone and can still include the order.

Compare `bias.direct` and `bias.participation` on the same choices.
Positive bias means the model overestimated net cash. Check
`pool.extra_bias` alongside `pool.cash_lift` to see whether optimism
concentrated in the first choice and what it earned relative to the
whole pool, including that stock. Use complete multi-stock dates. The
[worked first-choice example](two_stage_cash.md#did-the-first-choice-beat-the-pool)
explains the denominators. Check unresolved choices and completed sales
separately. A small or overlapping sample cannot establish future accuracy.

For a [paired cash comparison](two_stage_cash.md#compare-positive-choices-on-the-same-dates),
use `$first.difference`. It subtracts direct cash from participation
cash on each ranked date, assigning zero to an idle model. A missing
pair prevents a per-date estimate. Check `matched_dates` and
`uncertainty.reason` before comparing normal and doubled costs.

The read-only MCP tool `review_cash_forecasts()` returns the same
eight cases as `--cash-summary`. One case covers a holding period,
evaluation window and charge schedule. The report includes the input
and study identifiers, costs and capital assumption. Match `review_id`
to the full report before combining results.

1. Start with `checks.missing`. A null `passed` means the comparison
   lacks required evidence. Check `missing_forecast` and `missing_outcome`
   separately. One order can lack both.
2. Inspect `checks.lower_date_rmse.direct`. A true value means lower
   error on paired observations. Comparisons use unrounded values.
3. Read `changes.shared`, `changes.added` and `changes.removed`. If including market
   participation adds a loss of 1 and drops a gain of 1, the cash
   difference is −2 even if the average forecast error improves.
   `better_dates`, `worse_dates` and `unchanged_cash_dates` compare
   dates with a selection change and known differences.
4. Check `observed_sales` for completed counts, strictly positive wins,
   the Wilson interval, expectancy and profit factor. Those statistics
   describe completed sales only. `lists` preserves missing exits and
   leaves affected totals blank. A shared unknown may cancel in
   `difference` without completing either list.

### Explain a change in error

Use [daily average and within-date errors](two_stage_cash.md#where-did-the-forecast-improve)
to check whether participation mainly captures a market-wide move.
Compare `direct` and `participation` under `common_errors` for each
period and charge schedule. Single-order dates can only inform the
daily average. A lower error alone cannot establish better selection.

The brief report gives `mse_change` for the original three. In the full
report check this field in both `top_3` and `full_pool`. It measures the
change in **mean squared error**, in squared currency units, relative to
`direct`. Negative values favor the participation model.

The `completed` and `unfilled` contributions sum to `total` before rounding.
Both divide by all paired orders on each date and then average over
the same scored dates. This lets you see whether forecasting a refusal
as close to zero accounted for the improvement. Read `scored` for the
two sample sizes. These contributions cannot be added to an RMSE.

## How the comparison works

```mermaid
flowchart LR
    P["25 prior venue sessions"] --> B["Participation change"]
    S["Original WATCH screen"] --> Q["Size each order at the close"]
    Q --> D["Direct cash estimate"]
    Q --> A["Estimate with participation"]
    B --> A
    D --> L["Freeze two positive lists from the original three"]
    A --> L
    L --> O["Check next opening"]
    O --> H["Wait 15 or 90 sessions"]
    H --> C["Compare cash and errors at both costs"]
```

Supply a [dated venue manifest](evidence.md) for the participation panel.
Its exchange, currency, time zone, calendar identifier and prior session
clocks must agree with the order book. For each of the preceding 25
sessions, the panel needs at least 100 eligible unique symbols with
positive raw volume. Use original decision-time observations. Duplicate
symbols are excluded, and a missing date cannot be carried forward.
Use a consistent universe and record any coverage changes.

For each day, calculate the fraction that closed above their own open.
Subtract the mean of the first 20 days from the mean of the last five.
A move from 45% to 55% gives a feature of 1. The feature is capped
at ±4. The signal session is excluded.

The direct model uses order value in units of 10,000 local currency
units, scaled price features and five opening, price and turnover inputs.
The second model adds one term, participation change times order value.
Each regression gives each date equal total weight, penalizes each slope
by 25 and leaves the intercept free. Fits are separate by holding period
and cost schedule. A forecast requires at least 300 observations across
120 dates spanning 1,095 days for each fit, with purchases, refusals,
profitable sales and losses represented.

- The opening control updates monthly using first-session information
  available before the month began.
- Cash and conditional return estimates update annually. Only orders due
  before January 1 enter that year's fit, including early exits.
- Dates before `--cash-from` supply training history. The `released`
  window requires the scheduled end strictly before `--release-before`.
  Earlier signals crossing that boundary are withheld from both scores.
  Signals from the split onward enter `later`. A label can enter a
  subsequent fit only after its own release.

## Read both the forecast and the decision

| Field | What to check |
| --- | --- |
| `top_3.models` | Compare `participation` against zero cash, the training mean, expected cash conditional on opening times the purchase probability, and `direct`. Lower `date_rmse` means smaller errors after giving every scored date equal weight. |
| `full_pool` | Compare all WATCH proposals, including names outside the original three. Look for missing predictions and outcomes. |
| `direct` and `participation` | Each list retains only positive ordinary forecasts among the original three. No replacement is allowed. Reuse each list at doubled charges, recalculating share counts. |
| `difference.cash_per_date` | Compare cash per scheduled date, including dates with no selections. A shared unknown can cancel in this difference while both totals remain unknown. |
| `benchmark.mean_return_pct` | The index is held for the full scheduled window. Its percentage return and standalone cash amounts have different units. |

A known refusal contributes zero cash. An order without shares supplies
no forecast. An unknown opening or missing exit supplies no cash label.
Only completed sales enter the win rate, expectancy and profit factor.
Read the counts and uncertainty alongside those figures.

For each horizon, the in-sample check requires smaller date-weighted
error than all four controls, positive cash, a positive cash difference
and positive expectancy, with measurable profit factor above 1.5.
Both periods and both costs must qualify. Ties, incomplete schedules
and inactive comparisons cannot pass. Overlapping orders each use
independent capital. For exposure and drawdown, use
[funded replay](horizons.md) separately. No result changes live rankings,
establishes forward accuracy or authorizes an order.
