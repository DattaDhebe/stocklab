# How the screen works

The screen answers two questions. Which listings meet the same daily criteria on a given exchange? Among those listings, how does each compare with its peers? The policy identifier is `trend-momentum-relative-volume-v1`.

## Decide which prices count

Choose a completed session in the exchange's local calendar. Stock Pick Lab builds a timeline from the dates present on the chosen stock exchange through that cutoff. Index rows cannot create extra trading days. A mixed-venue file requires `--exchange`.

A stock first appears on its first recorded date. If its later history is incomplete, it remains in the population with an exclusion reason. For breadth, the denominator includes every listing with 200 consecutive observations on the venue timeline, even if the stock fails a trend or liquidity check. The overview shows how many listings are missing or too short. Breadth describes the supplied sample.

If no stock traded on the requested date, the current watchlist stays empty. The overview identifies the last observed date. A date absent from **all** stocks is invisible to this method. Check the actual exchange calendar and time the data became available. Later adjustments, corrected histories and missing delisted stocks can bias results.

## Decide whether a listing qualifies

| Check | Requirement |
| --- | --- |
| History | All 200 most recent observed sessions are present. |
| Trend | Close above the 50-session simple average, which is above the 200-session simple average. |
| Momentum | Close higher than 63 sessions ago. |
| Volatility | Population standard deviation of 20 log returns above 1e-12. |
| Liquidity proxy | Positive volume in all 21 most recent sessions. Optionally set `--min-turnover` to the minimum mean close times share volume over 20 sessions. The default is zero. |
| Stop distance | Twice the arithmetic mean of 14 true ranges must be positive and at most 10% of the signal close. |
| Benchmark | If supplied, the index must have all 64 closing dates used for relative strength. |

A failed check produces `NO_TRADE`. Several reasons can apply to one listing. A passing stock receives `WATCH`. No buy instruction is issued.

## Rank the eligible group

Compute a percentile for each of three measures. Higher 63-session returns, lower 20-session volatility and higher relative volume rank better. Relative volume is the last session's volume divided by the mean of the previous 20. A percentile equals 100 times the count of strictly worse peers plus half the tied count, all divided by group size. The score averages the three percentiles. A single eligible listing scores 50. Equal scores sort by ticker.

For example, a stock with component percentiles of 87.5, 62.5 and 37.5 scores 62.5. That number tells you how the stock ranks in this group. It has no associated win probability.

The detail view also reports the drawdown from the highest close over 63 sessions, momentum divided by daily log volatility times the square root of 63, and optional benchmark-relative strength. The latter divides the stock's 63-session price growth factor by the benchmark's growth factor and subtracts one. These diagnostics have no extra weight in the rank.

## Test a hypothetical exit

True range is the greater of today's high and the prior close minus the lesser of today's low and the prior close. A hypothetical stop sits two average true ranges below the signal close, and a target four above. With a close of 100 and an average true range of 2, the levels are 96 and 108. They remain fixed at the next open. An opening price of 110 cancels the simulated entry. A gap after entry may lead to a loss larger than the planned distance.

See the [replay rules](replay.md) for costs, entry timing and how to interpret the comparison.
