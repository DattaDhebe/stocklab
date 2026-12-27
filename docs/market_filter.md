# Would yesterday's market have changed a purchase?

A stock can pass its own screen while the wider market is falling. Run the same
forecasts through three simulated accounts. Compare their cash, drawdown and
completed sales after costs. The experiment leaves the original picks intact.

```mermaid
flowchart LR
    A[Original proposals] --> B[Original account]
    A --> C{Previous session}
    A --> D{Same close}
    C -->|Allowed| E[Primary account]
    D -->|Allowed| F[Sensitivity account]
    C -->|Refused or missing| G[Explain skipped proposals]
    D -->|Refused or missing| G
    B --> H[Compare settled cash]
    E --> H
    F --> H
```

## Try the six fictional dates

Run these commands in a fresh folder after [installing StockLab](../README.md).
The demo writes a new folder and prints a `study_id`. Substitute that value
for `STUDY_ID` in the replay command.

```sh
stocklab demo --format market-replay --market us --output market
stocklab pick-stocks --evidence market/demo.evidence.json --selector full --as-of 2025-08-26 --market-context
stocklab replay-horizons --evidence market/demo.evidence.json --selector full --as-of 2025-12-31 --book market/demo.forecast-book --study-id STUDY_ID --funded-horizons --market-filter --split-on 2025-08-27 --order-dashboard market.html
```

Open **market.html** locally. Select the earlier swing scenario with normal
costs and switch between **Original**, **Previous session** and **Same close**.
Each market check sees ten original proposals. Four pass, four are refused and
two lack evidence. Passing only allows an attempt to fund the purchase.

| Signal in August 2025 | Previous session | Same close |
| --- | --- | --- |
| Wed 20 | Allowed | Allowed |
| Thu 21 | Allowed | Refused |
| Fri 22 | Refused | Refused |
| Mon 25 | Refused | Unavailable |
| Tue 26 | Unavailable | Allowed |
| Wed 27 | Allowed | Allowed |

The two checks have identical totals and disagree on three dates. On Tuesday
the previous session is Monday. Monday's second index close arrived late.
The historical Monday check cannot use it, even though Tuesday's check can.
The second period starts on Wednesday with fresh cash.

## Read the rule

Use [dated evidence](evidence.md) with a benchmark and a separate
`market_index` for the same venue. Supply 253 consecutive scheduled sessions
of closes for both indexes, calendar coverage and corporate action reviews.
The test uses records available at the observation's decision time.

- Both indexes must close strictly above their 50- and 200-session simple
  moving averages. For each, the population standard deviation of 20 daily
  log returns must be at most 1.5%. The report flags values above 2% as high.
- At least half the measured stocks must be above their 50-session average
  and at least half above their 200-session average. The groups can differ.
  Check the population, measured count and exclusions in `breadth`. Only
  eligible histories with full coverage contribute. The shortlist is never
  the denominator.
- Missing inputs or an empty breadth sample make the observation unavailable.
  The report retains all applicable reasons. Older observations cannot fill
  a gap. A market refusal only blocks a new purchase. Existing positions
  keep their exits and earlier reservations keep their opening checks.

## Read the evidence

`funded.market_filter` counts **dates** and keeps a digest of all observations
even with `--detail-limit 0`. Each scenario's `market_checks` counts **proposals**
after original forecast and notice exclusions, before sizing. Review differences
from the original account, including benchmark return and maximum drawdown.
The cash comparison separates the effect of skipping refused purchases, skips
for missing evidence, and changes in other purchases or quantities. A skipped
loss contributes positively. Pending or halted comparisons withhold attribution.

Under `attribution.concentration`, inspect the largest contribution to the
change by signal year, signal date and issuer. A negative remainder means
the other groups together lost ground against the original account. This
retrospective calculation keeps quantities fixed. It cannot tell you which
purchases would have replaced the omitted ones.

`market_review` scores each horizon separately. It checks the earlier rank
allocation with standard protection for higher positive net earnings,
no deeper drawdown, positive mean net earnings per sale and profit factor
above 1.5. It also checks positive earlier net earnings under doubled costs
and positive later earnings under ordinary costs. With notices, only the
first close schedule enters this review. Use `--scenario-grid` to inspect
other assumptions. Missing splits, missing observations and idle or incomplete
accounts can leave checks unknown. These checks describe the supplied dates
and notice history. Even a pass is exploratory. The demo cannot establish accuracy.

## Explain an unavailable check

In the demo, Monday's missing index affects **one date** for each timing.
Look under `funded.market_filter.coverage.prior_market` for the date count.
In the earlier swing scenario, `market_checks.prior_market.coverage` shows
**two Tuesday proposals** tied to that Monday close. Four of eight stocks
beat their 50-session average and five beat their 200-session average.
Both breadth tests pass. The missing index leaves the outcome uncertain.
The original account completed **zero sales** from those two proposals.

For each timing, `by_outcome` counts each unavailable item once. Read
`details` on the scenario for the observation date, breadth counts, reasons
and original sale result. Several reasons can apply to one proposal.

| Outcome | What the observation established |
| --- | --- |
| `breadth_failed` | Fewer than half the measured stocks passed at least one breadth test. This alone rules out approval, even if a visible index also failed. |
| `observed_index_failed` | Breadth passed, but a complete index failed a trend or volatility test while the other index was missing. |
| `index_unknown` | The measured tests passed. Missing index evidence could change the result. |
| `insufficient_evidence` | An incomplete history, calendar or action review, or an empty sample prevented a reliable breadth check. |

All four groups remain **unavailable**. The diagnostic never fills a missing
price or authorizes a purchase. Once both accounts settle, `original_sales`
reports completed sales, wins and exact net amounts after costs for each
group. Their net amounts sum to the opposite of
`attribution.cash.unavailable_effect`. An omitted losing sale has a negative
original result and a positive effect on filtered cash. Before settlement,
`original_sales` is null. A detail limit of zero retains the totals and digest.

## Ask an agent

Start [MCP](agents.md) with `--market-context` for `market_overview` and
`pick_stocks`. For the funded comparison add `--horizon-replay`,
`--funded-horizons`, `--market-filter` and the same dated inputs, book, study
and split as above. Ask the agent to use `replay_horizons`.

> Show when the previous session and the same close disagreed. Which dates
> lacked evidence? Compare both accounts with the original after costs.
> Separate skipped purchases from changes in later position sizes. Include
> the benchmark, sample sizes and what the simulation cannot establish.
