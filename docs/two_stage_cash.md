# Does separating the purchase from the sale improve a cash forecast?

A stock can look profitable at the close and open outside the allowed
entry range. The two-stage estimate asks how often the order would fill
and how much net cash a completed purchase would make or lose. The direct
estimate learns the order's cash result in one step.

Suppose the estimated purchase probability is 60% and the estimated net
gain if purchased is 10 currency units. The two-stage forecast is 6.
If the estimated conditional result is a loss of 10, the forecast is
−6. The purchase probability says nothing by itself about the chance
of making a profit.

This is an optional **historical** comparison in the development checkout.
It leaves the screen, funded accounts and forward grades unchanged.

## Run the six-date example

Install from this checkout with `python -m pip install ".[mcp]"` in a
separate Python 3.11+ virtual environment. Use PowerShell in a directory
where `cash-example` does not exist. All prices and outcomes are fictional.

```powershell
$d = stocklab demo --market us --format slot-replay --output cash-example | ConvertFrom-Json
$options = @(
  "--evidence", $d.evidence, "--selector", "full", "--as-of", $d.as_of,
  "--book", $d.book, "--study-id", $d.study_id,
  "--two-stage-cash", "--cash-from", $d.first_signal, "--release-before", "2025-12-25"
)
$brief = stocklab replay-horizons @options --cash-summary | ConvertFrom-Json
$brief.cases | Format-Table horizon, period, cost, scored, missing_forecast, passed
$brief.cases[0].checks.missing
$r = stocklab replay-horizons @options --funded-horizons --order-dashboard cash-example/orders.html | ConvertFrom-Json
$cash = $r.two_stage_cash
$cash.positional.released.scheduled_dates
$cash.positional.withheld_dates
$cash.positional.signal_only.scheduled_dates
$cash.swing.details[0].support.normal
```

Open **cash-example/orders.html** and find **Does a two-stage model
improve cash estimates?** The grey bars represent the direct estimate
and the blue bars represent the two-stage estimate. When scores exist,
shorter bars mean smaller errors within that row. Read the paired cash
column separately. A smaller error can still change which orders clear
zero and reduce the cash earned.

| Maximum hold | Ended before December 25 | Withheld at the cutoff | All earlier signals | Signals on or after December 25 |
| --- | ---: | ---: | ---: | ---: |
| 15 sessions | 6 | 0 | 6 | 0 |
| 90 sessions | 1 | 5 | 6 | 0 |

The demo has **zero scored forecasts** and both horizons report
`insufficient_evidence`. Six dates cannot supply the required training
history. A blank `passed` means a check could not be made. Look at
`checks.missing` before interpreting any error or result. Use a new
filename for another dashboard.

## When a better ranking keeps the same leader

Suppose three stocks could each be bought in whole lots at both cost
levels. For each stock, take the lower of the normal and doubled-cost
net cash forecasts. These numbers are fictional, in a single currency.

| Stock | Direct estimate | Two-stage estimate | Actual net at normal costs | Actual net at doubled costs |
| --- | ---: | ---: | ---: | ---: |
| A | 4 | 3 | 7 | 5 |
| B | −2 | −1 | 4 | 1 |
| C | −1 | −2 | 1 | −2 |

A and B earned money at both costs. Direct ranks A above C but B below
C, so it gets one of the two winner comparisons right. Two-stage gets
both right. **Only A has a positive forecast at both costs in either
model.** Both models miss B and neither has a second positive choice.
The better ranking leaves the leader unchanged.

Open **Full WATCH pool** on the dashboard or inspect the same sample
with either cash study in PowerShell.

```powershell
$ranks = $brief.swing.ordering.released
$ranks | Format-List mature_dates, empty_dates, unscored_dates, scored_dates, mixed_dates, possible_mixed_dates
$ranks.direct
$ranks.two_stage
$ranks.difference
```

In the six-date demo all six earlier swing dates lack forecasts. A
missing AUC means there was no observed comparison. With your own
history, check `later` separately and repeat for `positional`. Use
`participation` in place of `two_stage` for the other study. In a full
replay the corresponding path is `two_stage_cash.swing.released.ordering`.

1. Start with mature dates in that period. Include every WATCH stock with
   a positive quantity under both schedules, even outside the original
   three. Count an empty pool separately. If any included stock lacks
   either forecast, withhold that whole date from both rankings.
2. Compare the unrounded lower forecasts. `idle_dates`, `single_dates`
   and `choice_dates` count dates with zero, one and several positive
   scores. For `changed_leader_dates`, break a tie for first by qualified
   ticker. Count a change if only one model has a positive score.
3. A winner needs positive realized net cash at both costs. A confirmed
   refusal, loss or break-even result at either cost rules out a win.
   If a missing result can still change the label, count it as
   `unknown`. A winner with a nonpositive score is a missed winner.
4. `within_date_auc` measures how often a winner scored higher than a
   nonwinner. Ties earn half credit. Average the fractions equally over
   dates with both known outcomes. A value of 0.5 indicates no ordering
   advantage. The paired difference subtracts direct from the other model.
5. `bounds` gives the lowest and highest averages possible when unknown
   labels are resolved, including dates that could become mixed. Both
   models use the same labels in every comparison. The range requires at
   least one mixed date and excludes dates without forecasts. It measures
   sensitivity to missing outcomes. It carries no confidence level.

The ranking panel leaves the original top-three lists and all eight
cash checks unchanged. It cannot establish returns for a funded account.

## Did the first choice beat the pool?

Expand **Direct first choice** or **Two-stage first choice** under
**Full WATCH pool**. Each model picks its highest score before the
outcome is known. `all` keeps one choice per ranked date, even if every
score is negative. `positive` keeps only choices with a strictly positive
forecast at **both** costs. Each choice stays fixed across costs. A tie
goes to the first qualified ticker in alphabetical order. Check `ties`
and `outside_top_three` for how often this rule mattered and how often
the choice fell outside the shortlist.

```powershell
$first = $ranks.first_choices
$first.agreement_dates
$first.by_model.two_stage.normal.all
$first.by_model.two_stage.doubled.positive
$first.by_model.direct.doubled.positive
$first.difference.normal
$first.difference.doubled.uncertainty
```

Agreement counts dates when both models ranked the same stock first,
including dates when neither would take it. A model's positive subset
can cover different dates from its peer's. For a fair error comparison,
read both models' `bias` and `rmse` **within one selection**. For
example, `two_stage.normal.all.bias.direct` under `by_model` measures the
direct forecast on the choices made by the two-stage model.

Suppose one model forecasts 8 and 3 for two stocks at both costs.
At normal costs they earn −2 and 6. The model picks the first stock.

| Measure | Calculation for this fictional date |
| --- | --- |
| Bias on the choice | Forecast minus outcome gives 8 − (−2) = +10. |
| `pool.cash_lift` | The pool earns 2 on average. The first choice earns −2 − 2 = −4 relative to the pool. |
| `pool.extra_bias` | The two forecast errors are +10 and −3. The first exceeds their mean by 10 − 3.5 = +6.5. |

The pool includes the chosen stock. Each comparison averages over
equally weighted dates with at least two stocks and known cash for
every stock at that cost. Check `pool.dates` separately. A positive
lift can still mean a loss if the pool lost more. These differences
are cash amounts in the local currency.

Check `dates`, `scored` and `completed` before interpreting the result.
A confirmed refusal counts as zero cash when scoring errors. An
unresolved choice stays in the date count and has no measured error.
Neither triggers a replacement. Win rate, the 95% Wilson interval,
expectancy and profit factor describe completed sales at that cost.
A win requires strictly positive net cash. Profit factor is unavailable
without a losing sale. Overlapping orders can make intervals too narrow.

### Compare positive choices on the same dates

Read `first_choices.difference.normal.cash_per_date` for the two-stage
model's cash minus direct cash, averaged over **all ranked dates**.
Each model gets zero cash on dates without a positive choice. An
unresolved order shared by both cancels in the difference and counts
in `shared_unresolved`. Any remaining missing pair leaves the average
unavailable. Repeat for `doubled` and check the later window separately.

With at least 80 ranked dates and no missing pairs, `uncertainty.blocks`
shows 95% intervals from 300 circular bootstrap samples per block
length. Compare blocks of 5, 10 and 20 consecutive ranked dates.
Check whether each interval includes zero and how much the limits
change with block length. Dependence can extend beyond these blocks.
The historical comparison cannot establish future accuracy.

## Where did the forecast improve?

Under **Cash forecast errors**, compare the same orders at normal and
doubled costs. For example, inspect `swing.ordering.released.common_errors`.
The pool contains every proposed order with positive size at both costs,
before checking whether a forecast or outcome exists. Read missing counts
for each cost separately. Errors use the known pairs at that cost. A
known refusal has zero cash. An unresolved order has no cash label.
A ranking still requires forecasts for the entire date.

Each date with scored orders has equal weight. First subtract actual
net cash from each forecast. Split the error into two parts.

* `level_rmse` measures error in the predicted daily average.
* `within_date_rmse` measures how far individual errors stray from that
  average error. Check `multi_order_dates` because a date with one
  scored order contributes zero to this part.

The sum of their squares equals `date_rmse` squared before rounding.
All three root mean squared errors are in the account currency. They
are unavailable without a scored date. In the brief report `cases`
summarizes the original top three. The full report also covers each
cost schedule's `full_pool`, which can include different orders.

Consider one date with two errors of +2 each and a second date with
one error of +4. The date-weighted mean squared error is 10. Replacing
the first two errors with +1 and −1 lowers the total to 8.5. The daily
average component falls from 10 to 8, while the within-date component
rises from 0 to 0.5. Check ordering and realized net cash separately
before concluding that the model picked better stocks.

## Follow an order

```mermaid
flowchart TD
    S["Freeze the original WATCH proposals, ranks and sizes"] --> D["Direct model learns net cash including refusals"]
    S --> P["Monthly model estimates purchase probability"]
    S --> N["Annual model estimates net cash on completed sales"]
    P --> T["Multiply probability by estimated net cash"]
    N --> T
    D --> L["Keep positive estimates from the original three for each list"]
    T --> L
    L --> O["Replay the same lists at normal and doubled costs"]
    O --> E["Compare forecast errors on the same orders"]
    O --> C["Compare cash from the orders each list kept"]
```

- Size each proposal using the information at its signal close. Each
  proposal has its own budget. A zero share count gets no forecast.
- Freeze both lists using strictly positive normal-cost estimates.
  A skipped stock leaves a vacant slot. Recalculate quantities and
  costs for the stress test while keeping both lists fixed.
- A confirmed opening refusal contributes zero cash. A completed sale
  at break-even also contributes zero and remains a sale. Missing
  outcomes stay unknown. A later correction to the opening can change
  the historical sale record while leaving the first-close label intact.
- Inspect `details[].orders[].normal.components` for `purchase_probability`
  and `net_if_purchased`. Their product gives `forecasts.two_stage`
  before display rounding. `doubled` uses the stressed costs. Components
  stay null when the order has no forecast.

## What information can the models use?

The opening estimate uses the previous 20 opening transitions, volatility,
price and turnover. It clips the fitted probability to the interval from
zero to one. Both horizons share this fit for each cost schedule. A first
session must fall strictly before the first day of the signal month to
supply an opening label.

The two-stage and participation studies use the original adjusted
price ratios for each opening gap, including the check after slippage.
A split or cash distribution can put the opening exactly on the permitted
boundary even when the displayed price appears just outside it. Original
volumes still come from unadjusted sessions.

The annual regressions use only orders whose scheduled holding period
ended before January 1 of the signal year, even if a sale occurred early.
Each holding period and cost schedule has its own cash fit. The direct
and conditional net models use the same 12 inputs, including sized order
value, scaled price features, opening history, price and turnover. The
conditional fit uses completed sales only. Each training date has total
weight one. Ridge regression penalizes each slope by 25 and leaves the
intercept free.

Each required fit needs at least 300 observations on at least 120 dates
spanning 1,095 days or more. The history must include both opening
outcomes, refused orders, net gains and net losses. Check `support` for
sample sizes, `monthly_latest_release`, `annual_latest_release` and
`ready`. The probability estimate has no independent calibration claim.

## Read the report

Dates before `--cash-from` supply training history. A signal in the
earlier evaluation period enters `released` only if its scheduled end
is strictly before `--release-before`. An end on the cutoff is already
too late. `later` starts with signals on the cutoff. The two periods
exclude crossing orders. Later fits may learn from a withheld order
once its own release clock permits it.

`signal_only` shows what happens if all earlier signals count, including
those that cross the cutoff. Compare its scored counts and errors with
`released` to see how much the boundary matters. This diagnostic can
use outcomes unavailable at the cutoff. It never contributes to a pass.

| Question | Where to look |
| --- | --- |
| Did the forecast improve? | In each case compare `date_rmse.two_stage` with zero, the training mean, the purchase-weighted gross-return model (`conditional`) and `direct`. The full report separates `top_3` and `full_pool`. |
| Did refusals or sales drive the difference? | `mse_change.completed` and `mse_change.unfilled` divide the change in mean squared error into two contributions. Negative values favor the two-stage forecast. The units are squared currency. |
| Did picks change? | Compare `changes.shared`, `changes.added` and `changes.removed`. Check both `lists` and `difference.cash_per_date`. A shared unknown can cancel in the difference while both totals stay unknown. |
| What did sales earn? | `observed_sales` gives completed counts, win rate with a Wilson interval, expectancy and profit factor. Overlapping trades can make intervals too narrow. Check unresolved orders and missing forecasts separately. |
| What about the index and drawdown? | `benchmark.mean_return_pct` is a percentage for the scheduled window. The cash comparison uses standalone orders in local currency. Use the [funded account](order_review.md) to assess capital limits and drawdown. |

The historical checks require strictly lower date-weighted error than
all four controls, positive net cash, a positive paired difference,
positive observed expectancy and measurable profit factor above 1.5.
The horizon must meet the checks in both periods at both costs to show
`met_in_sample`. A failed case gives `failed`. Otherwise any missing
decision gives `insufficient_evidence`. These checks establish neither
out-of-sample accuracy nor readiness to trade.

## Reproduce the comparison with an agent

Use `stocklab serve --horizon-replay @options` from the same PowerShell
session for a local stdio server. For an [MCP client](agents.md#review-cash-forecasts),
expand the options into separate arguments with absolute file paths.
Call `review_cash_forecasts()` for the eight cases and
`replay_horizons().two_stage_cash` for support, orders and the cutoff
diagnostic. Both tools are read-only. The Python entry point is
`replay_horizons(market, history, two_stage_cash=True, cash_from=start, release_before=split)`
with exchange-local `date` values and a [dated forecast book](horizons.md).

Match `review_id` when joining a summary to its full report. The
`control_id` identifies common order inputs, outcomes and control estimates
independently of the chosen split and challenger. It can help check a
separate [participation run](participation_cash.md) on the same book.
Neither identifier authenticates a data provider. Use one comparison
per replay. Only participation runs take `--participation-panel` or
`--participation-pin`.
