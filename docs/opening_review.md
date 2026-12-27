# Review the opening price cap

Use `--opening-cap --funded-horizons` with the [historical account
replay](opening_cap.md). The top-level `opening_review` reports a fixed
comparison of the original recovered confirmation account (`refit`) with
an independently funded account that also limits the slipped opening
price to the signal close (`capped`).

The primary comparison uses the **swing** horizon, original rank order,
standard stops and first-close issuer review. Supply a dated notice file
with `--notices`. A scenario without that input cannot stand in for the
specified review. `opening_review.positional` presents the same checks on
the longer horizon separately. It has no effect on the primary verdict.

## Set the two signal periods

Use a registered signal plan covering four consecutive calendar years.
The earlier account includes the first three years, including warmup.
The follow-up account starts with fresh cash and may cover only part of
the fourth year. Set `--split-on` to January 1 of that fourth year. Another
boundary in the same gap between scheduled signals works only if it
assigns every signal to exactly the same period.

For example, for a plan starting in 2018 with signals through March 2021,
use `--split-on 2021-01-01`. An order from December 2020 that settles in
January 2021 still belongs to the earlier account. Each account must
reach its own final valuation, including any remaining holding period.

The review checks the ordered, unique signal dates against the registered
plan. All four signal years must appear. Each required scenario must have
the correct first date, last date and number of planned signals. The
review cannot infer missing exchange sessions outside the supplied plan.
A partial fourth year still needs complete results through the last
planned holding window. A pending account or an unresolved holding does
not supply final performance.

## Read the eight checks

| Check | Requirement for the capped account |
| --- | --- |
| `normal_higher_positive_net` | Earlier ordinary net profit is positive and strictly higher than refit. |
| `doubled_higher_positive_net` | The same two conditions hold under doubled costs. |
| `normal_no_higher_drawdown` | Earlier maximum closing drawdown is no higher than refit at ordinary costs. |
| `doubled_no_higher_drawdown` | The same drawdown comparison holds under doubled costs. |
| `normal_profit_factor_above_1_5` | Earlier ordinary gains divided by absolute losses exceed 1.5. The ratio is undefined without losses. |
| `normal_positive_expectancy` | Earlier ordinary mean net profit per completed sale is strictly positive. |
| `normal_no_lower_rise_rate` | At ordinary costs, the earlier fraction of sales with a price rise is at least as high as refit. |
| `follow_up_positive_net` | Fourth-year ordinary net profit is strictly positive. |

Cash, drawdown and profit factor checks use the comparisons made before
display rounding. A display tie preserves that result. If displayed
amounts strictly contradict the result, or supplied account counts fail
to reconcile, the review withholds the affected comparison.
The review independently compares the price-rise
counts by cross multiplication using each account's own number of
settled sales. Equality passes the rise-rate and drawdown comparisons.
Prices can rise while fees still leave a loss.

A completed account with no sales earns zero and fails positive net
profit. It has no hit rate, expectancy or profit factor. Inspect
`accounts` for the relevant sales counts and reasons for withheld
comparisons. The scenario-level `complete` flag describes a separate
control pair. Here both `refit` and `capped` must finish.

## Interpret the result

Each check is true, false or null. Any measured failure gives
`status=failed`. Otherwise a missing check gives
`status=insufficient_evidence`. Passing all eight gives
`status=met_in_sample`. A missing or duplicate required scenario cannot
supply a verdict. `rank_cases` counts distinct settings and duplicates
across the 32 possible rank scenarios. These span two periods, horizons,
cost levels, stop assumptions and issuer review times. Alternative
settings cannot rescue a failed primary comparison.

The accounts can buy different stocks as cash becomes available. The
original purchases above the cap are a descriptive subset. Removing
their profits from the control cannot reconstruct the other account.
Historical prices cannot establish actual auction liquidity or timely
execution. The review cannot verify prospective accuracy, promote a
model or authorize trading.
