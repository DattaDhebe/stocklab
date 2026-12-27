# How much of a rise survives the proposed order's costs?

Use `replay-horizons --quantity-model` with a verified horizon book and
dated evidence. The `quantity_model` section describes two independent
samples, `swing` for 15 sessions and `positional` for 90. Add
`--funded-horizons` for the [matched account comparison](quantity_accounts.md).
For a hypothetical number of shares at a recorded signal, use
`pick-stocks --horizon swing --order-size 100` with the same inputs.

The order calculation keeps the recorded ranking, the gross forecast
and the [recovered model's](recovery.md) probability of a higher sale.
It asks how often past increases would have covered today's proposed
costs. It cannot establish fill availability, authorize a trade or verify
future accuracy.

## Read the annual sample

For a signal in a given exchange-local calendar year, the sample closes
before 1 January of that year. A sale in December with a window ending in
January cannot contribute yet. All signals in the same year share the
same sample for a given horizon. The calculation stops at the start of
the latest elapsed signal year.

Each earlier session with sufficient screening history contributes **all
WATCH names**, including names outside the original top three and dates
before the forecast schedule. Each name receives the study budget in a
separate simulation. The screen uses the original signal decision, the
stop and target follow the original protection rules, and the outcome
uses the scheduled final decision's evidence. Later corrections cannot
replace that vintage. Only ordinary costs supply training observations.
The optional `--retry-after-receipt` policy also applies to these sales.

Check `quantity_model.swing.by_signal_year` or the corresponding
`positional` section. The year key is the forecast year.

| Field | Meaning |
| --- | --- |
| `through`, `training_years` | Last window end examined and signal years contributing completed sales. |
| `decision_dates`, `decision_gaps` | Eligible screening dates and dates with detected evidence gaps among the supplied listings. |
| `offers`, `states` | WATCH rows split into completed, unfilled, skipped and unresolved. Only completed sales contribute labels. |
| `gaps`, `gap_reasons`, `recovered_sales` | Interrupted windows, first observed failures and completed exits recovered strictly before a gap. These overlap the state counts. |
| `completed`, `distinct_dates`, `rises`, `non_rises` | Sample size, contributing signal dates and outcomes based on the share-adjusted sale value after ordinary slippage and before explicit charges or distributions. |
| `supported`, `reasons` | At least 300 completed sales, 120 distinct dates and observations of both rises and non-rises are required. Missing support leaves the estimate unavailable. |
| `pool_id` | Digest of the annual calculation for comparing reruns. It cannot authenticate the inputs. |

Years accumulate earlier observations. Avoid summing the annual counts.
The outer `ordinary_sales` and `gaps` totals sum the latest sample from
each horizon. The same stock and date can appear in both horizons.

## Reconstruct a probability

Each completed sale has weight `1 / completed sales on its signal date`.
Among rising sales, keep these weights. For example, one rise among two
sales on the first date weighs 1/2, and one among three on the next date
weighs 1/3. If only the first rise clears costs, the conditional fraction
is `(1/2) / (1/2 + 1/3) = 3/5`. In a sufficiently supported sample with
that fraction, a 77% rise estimate gives a 46.2% net-gain estimate.

Use the proposed whole-share quantity and 99.5% of the signal close,
converted with the manifest's unit scale. Call that local amount `A`.
For each historical rise, reconstruct the exact sale-to-purchase ratio
`r` before slippage, including split changes to held shares. Apply the
selected cost scenario once to each leg. With per-side slippage `s`, the
purchase turnover is `A × (1 + s)` and sale turnover is
`A × r × (1 − s)`. A rise counts only if proceeds after sell charges
**strictly exceed** the purchase turnover plus buy charges.

With proportional buy and sell rates `b` and `c`, respectively, the
threshold for `r` is `(1 + s)(1 + b) / ((1 − s)(1 − c))`. Quantity
cancels under these rates. With only a fixed total fee `F`, it is
`(1 + s + F/A) / (1 − s)`. Itemized schedules use the compiled fee
rules with their own increments, minimums, caps and dependent charges.
The calculation reserves the larger sale bill from separate and shared
sessions. Rounding can make a higher sale price less profitable.

`coverage_fraction` reports the retained share of rising weight.
`probability` multiplies it by `rise_probability`. The corresponding
`coverage_exact`, `probability_exact` and `rise_probability_exact`
fields preserve the rational values used for comparisons. A supported
estimate can be zero. Missing support or a missing input gives null
with reasons.

The estimate omits cash distributions from the historical price ratio.
The account comparison measures actual simulated net results including
settled distributions. Overlapping windows, repeated listings and reused
historical samples limit conclusions from this comparison.
