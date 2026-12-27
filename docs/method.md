# How the screen works

The screen answers two questions. Which listings meet the same daily criteria on a given exchange? Among those listings, how does each compare with its peers? The default `--selector legacy` uses `trend-momentum-relative-volume-v1`. Its CSV rules follow below. See [the full selector](#full-pool-ranking) for the longer-history alternative.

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

Trend comparisons are strict. An exact tie between the close and its
50-session average, or between the two averages, cannot by itself signal
a rise or a decline. A different pair can still move below its reference.
Close comparisons near a floating-point boundary use the decimal values
of the parsed prices. Split and dividend factors are combined as ratios
before converting adjusted chart prices to numbers. Keep the original
price precision in your input.

## Rank the eligible group

Compute a percentile for each of three measures. Higher 63-session returns, lower 20-session volatility and higher relative volume rank better. Relative volume is the last session's volume divided by the mean of the previous 20. A percentile equals 100 times the count of strictly worse peers plus half the tied count, all divided by group size. The score averages the three percentiles. A single eligible listing scores 50. Equal scores sort by ticker.

For example, a stock with component percentiles of 87.5, 62.5 and 37.5 scores 62.5. That number tells you how the stock ranks in this group. It has no associated win probability.

The detail view also reports the drawdown from the highest close over 63 sessions, momentum divided by daily log volatility times the square root of 63, and optional benchmark-relative strength. The latter divides the stock's 63-session price growth factor by the benchmark's growth factor and subtracts one. These diagnostics have no extra weight in the rank.

## Test a hypothetical exit

True range is the greater of today's high and the prior close minus the lesser of today's low and the prior close. A hypothetical stop sits two average true ranges below the signal close, and a target four above. With a close of 100 and an average true range of 2, the levels are 96 and 108. They remain fixed at the next open. An opening price of 110 cancels the simulated entry. A gap after entry may lead to a loss larger than the planned distance.

See the [replay rules](replay.md) for costs, entry timing and how to interpret the comparison.

## Full pool ranking

Choose `--selector full` to use `full-pool-risk-trend-v1`. Require 253 consecutive sessions with positive volume, the same rising 50/200 trend, turnover and benchmark checks, positive price dispersion over 20 closes and current volume at least equal to the prior 20-session average. Three arithmetic ATRs must fit inside 10% of the close. This selector has no independent 63-session momentum gate.

The three equal factors are the sum of close/SMA50 minus one and SMA50/SMA200 minus one, that sum divided by the 20-close population standard deviation relative to SMA20, and relative volume. Round the first two factors to eight decimal places. For each factor place the lowest value at 0 and highest at 100, spreading ranks evenly with ties sharing the mean position. A sole qualifier gets 100. Sum exact rank positions before scaling. Sort equal composite ranks by qualified ticker. The limit only truncates the result after ranking.

The daily diagnostics include simple RSI over 7, 14 and 20 changes. A flat window has no RSI. The trend, breakout above the prior 20 highs, positive 126/252-session momentum and lower-band mean reversion conditions are separate observations. Their entries and exits are descriptive. They do not change the ranking. No intraday sequence is inferred from a daily candle.

The two-risk target belongs to the [target replay](replay.md). The [economic comparison](economics.md) uses a protective stop or time exit. Neither method changes a score into a probability.

## Breadth and regime

Compute breadth before selection, using the alphabetically first ticker per supplied issuer. Unlinked tickers count separately. Bounds include all unknown histories in the denominator and allow each unknown to fall on either side of SMA200. With incomplete breadth or fewer than 253 aligned index sessions, the regime diagnostic stays unavailable.

For a complete sample, the diagnostic indicates cash if the index closes at or below SMA200 or 20-session daily log volatility exceeds 2%. Otherwise it indicates half risk for breadth below 50% or volatility above 1.5%, and unchanged risk in other cases. This fixed hypothesis never adjusts allocations. The supplied listings may cover only part of the exchange.
