# Does a change in RSI improve the forecast?

Use `--rsi-momentum` with [historical horizon replay](horizons.md) to
compare two forecasts of a profitable sale. Both use the original
shortlist and the same [recovered sales](recovery.md). One adds a
single input measuring how much the stock's relative strength index
(RSI) changed over five exchange sessions. The book stays read-only.
The test cannot validate a live model or authorize a trade.

## Try the comparison

Run this example in a new directory after [installation](../README.md).
The fictional book has too few dates for a correction. This is useful
for checking the fallback, interrupted sales and idle accounts.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--format", "interrupted", "--market", "us", "--output", "example")
inputs = ["--evidence", demo["evidence"], "--as-of", demo["as_of"],
          "--selector", demo["selector"], "--book", demo["book"], "--study-id", demo["study_id"]]
receipt = lab("review-forecasts", *inputs)
report = lab("replay-horizons", *inputs, "--rsi-momentum", "--funded-horizons",
             "--reservation-set-id", receipt["reservation_set_id"])
for period in ("swing", "positional"):
    audit = report[period]["rsi_momentum"]
    print(period, audit["feature_counts"], audit["states"])
    for cost in ("normal", "doubled"):
        sample = audit["comparison"][cost]
        print(cost, sample["completed"], sample["unresolved"], sample["adjusted"])
        print(sample["rsi_minus_refit"]["profit"])
for case in report["funded"]["scenarios"]:
    change = case["rsi_vs_refit"]
    print(case["horizon"], case["costs"], change["net_change"] if change else "incomplete")
```

For [MCP](agents.md), start `serve` with the same inputs and
`--horizon-replay --rsi-momentum`. Add `--funded-horizons` for account
comparisons. The read-only `replay_horizons()` tool returns the report
prepared at startup. For a current screen, `pick-stocks --rsi-trend rising`
filters the observed indicator. It never applies a historical correction
to the current probabilities.

## What enters each forecast

Compare classification accuracy with `no_rise_accuracy_pct` and
`no_profit_accuracy_pct` on the same scored sales. These show how often
always predicting a non-rise or no profit would have been correct.
Check positive calls and Brier error too. An account can classify
many losses correctly without identifying a single profitable stock.

For completed accounts, inspect `concentration`. Removing the largest
contributor can remove a loss if every stock lost money. Removing only
the largest profit leaves such an account unchanged. An idle account
has no largest contributor and zero profit. An unsettled account
withholds the comparison. Neither calculation reallocates freed cash.

1. Reconstruct each original ranked WATCH offer at its own decision
   clock. Keep the ticker, issuer, ranking, forecast and price history
   checks. Use the screening series with the adjustments known then.
   A missing required session cannot be replaced with an older price.
2. For each of two 14-change windows, divide total upward movement
   by total absolute movement and multiply by 100. End the windows at
   the signal close and five sessions earlier. This uses 20 consecutive
   closes. The feature is `(current - earlier) / 50` and ranges from
   −2 to 2. Equal RSI readings give `unchanged`. A constant window
   has no RSI and gives `flat` with zero change. A screen with too
   little history shows `unavailable` with no change estimate.
3. Fit the errors of the original gross return, sale rise and net profit
   forecasts separately. Each date with scored, completed normal-cost
   sales has total weight one. Both fits include an intercept and the
   original centered direction score. The second adds only RSI change.
   Ridge penalties are 120 on the intercept and 25 on each slope.
   Probabilities are clipped to the unit interval. A profit probability
   above the probability of a higher sale fails confirmation.
4. Wait until the full 15- or 90-session window ended **strictly before**
   the next signal. Even an early, settled exit before a data interruption
   waits for this date. Refused entries, unresolved outcomes, abstentions,
   doubled costs and later revisions never enter training. The first
   signal year is warm-up. Until at least 300 sales across 120 dates
   have been released and warm-up is over, both corrections retain
   the frozen forecast.

`feature_counts`, `states`, `confirmation_changes` and `last_projections`
can include pending offers. `comparison` and `details` require elapsed
windows. Check `pending`, `outside_calendar` and `missed_dates` alongside
them. `--detail-limit 0` hides examples without changing counts or IDs.

## Read the evidence

The primary question is whether **swing profit Brier error falls** on
independently sized sales at normal costs. Fix the periods before
inspecting results. If the first signal year is Y, `comparison.main`
combines Y+1 and Y+2. `comparison.follow_up` uses Y+3, possibly partial.
`comparison.by_signal_year` includes later years separately. The overall
summary includes warm-up. Missing years stay missing. Check both main
years individually and confirm the follow-up has observations.

Within each period and cost case, `models` compares the prior, original
forecast, recovered score correction (`refit`) and augmented forecast
(`rsi`) on the same completed sales. `adjusted` counts completed sales
where the fits were active. Read `raw_statuses` for all outcomes, including
abstentions. The two cost cases may have different completed sales.

| Field | Interpretation |
| --- | --- |
| `profit` | A win requires positive net profit after costs and any supported settled distributions. |
| `sale_rise` | Sale proceeds before charges and distributions exceed the split-adjusted purchase value. |
| `gross_mse_pp2` | Mean squared price return error in squared percentage points. |
| `rsi_minus_refit` | Error differences on matched sales. Negative is better. The observed Brier difference is accompanied by lower and upper bounds allowing each unresolved outcome to be absent, negative or positive. |
| `confirmation_changes` | Independent outcomes for added, removed, retained, jointly vetoed and originally rejected offers. |

Look for lower profit Brier error without higher sale-rise Brier error
in **both** main and follow-up periods. The two checks are null when
there are no adjusted sales. Compare the uncertainty bounds and repeat
under doubled costs and on the positional horizon. Overlapping windows
and repeated issuers limit inference. A lower probability error on
reused dates cannot establish an improvement in future returns.

## Follow the money

The funded `rsi` account can veto an originally accepted offer, just
like `refit`. Both keep original gross estimates for sizing and costs.
Each uses its own available cash, existing holdings, risk limits and
closing marks. Inspect `rsi_vs_refit` for differences in sales, charges,
net profit, return and drawdown. A halt or pending path withholds this
comparison. `rsi_last_common_close` describes their last shared valuation.
Idle accounts have no measured win rate or expectancy.

When confirmations change, test the whole grid with `--scenario-grid`,
a matching `--notices` file and `--split-on` set to the first day of Y+3
within the planned schedule. This gives 96 scenarios across two cohorts,
two horizons, two cost levels, three allocations, two stops and two review
delays. Without notices the grid omits the review-delay dimension.
Both cohorts start with the frozen study capital in local currency.

Inspect swing with rank allocation, standard stops and first-close issuer
review before any sensitivity cases. Read the earlier cohort's
`rsi_vs_refit.checks` for positive and higher net profit, positive mean
profit per sale, profit factor above 1.5 and no higher closing drawdown.
No losses leave profit factor undefined. Also check for positive net
profit under doubled costs and in the follow-up cohort. A different
split, missing notices or an incomplete cohort limits that comparison.
These checks describe the specified scenarios and never select a new
model, threshold or trading policy.
