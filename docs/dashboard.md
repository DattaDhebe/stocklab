# Compare a stock screen with its benchmark

Use the [installation instructions](../README.md#open-your-first-dashboard) and a new output path.
The report opens in your browser without a server, scripts, external fonts or tracking.
On a phone the chart uses a compact legend and places results below the graph.
Scroll the comparison table horizontally for matched dates and return differences.
The example rebuilds every series from generated daily prices.

```sh
stocklab dashboard --demo us --output example.stocklab.html
```

## Play the market replay

For the moving comparison, open [replay.html](replay.html) from the development
checkout. The single file runs offline with browser JavaScript. It reads
only the fictional data embedded in the page. The command above produces
a separate script-free report for your own analysis.

Pause playback or select a point on the chart. The timeline accepts arrow
keys for single windows and Home and End for the first and last close.
Switch markets, change the cost or adjust the speed from 0.5× to 4×.
The labels report completed windows. Only the line between observations
is interpolated. If your device prefers reduced motion, the replay starts
paused at the final close.

## Reproduce the README figures

The [four-market comparison](../README.md#compare-four-fictional-markets) uses the
same fictional CSV runs as `stocklab dashboard --demo us` and its `uk`, `japan` and
`india` variants. The moving lines compound the top three, eligible pool and
index at 20 or 40 basis points per round trip. The bars subtract each
eligible pool's cumulative return from
the corresponding top-three return before rounding. A positive difference can
coexist with a lower fraction of profitable fills.

From the development checkout, run `python -m tools.readme_charts --check` to
compare the replay series and table with the committed files. To update those
files after changing the demo, run `python -m tools.readme_charts --write`.
Check the surrounding summaries against the new sample too. This workflow
reads only generated prices.

## Follow the selected orders

In the development checkout, open **What happened to the selected orders?**
under each cost schedule. Compare completed sales and confirmed refusals
with skipped orders. A missing opening price leaves the purchase unknown.
A missing exit after purchase leaves the final return unknown. The table
separates both cases from dates when the screen selected nothing.

The CLI and agent reports split `unresolved` into
`unresolved_before_entry` and `unresolved_after_entry`. Both remain
outside completed-sale win rates. The SVG description includes the
counts for readers using assistive technology.

For 15- and 90-session forecasts, open the [historical benchmark
walkthrough](benchmarks.md) to compare the model with simple rules and
the funded account with its index.

## Read the comparison

Start with the price dates and whether the data is synthetic. Switch between **Normal costs**
and **Doubled costs** with the controls above the chart. Expand **Inspect each five-session window**
to compare net changes on the same dates. The table stays available without relying on color.

| Question | Where to look |
| --- | --- |
| Did ranking add value? | Compare the top three with the entire eligible pool. Use the last column for average differences on matched dates. |
| Did the market move too? | Compare the same dates with the configured index. Without an index the report shows the pool alone as the CSV control. |
| What was the worst decline? | Maximum drawdown uses peaks and troughs at window closes. A larger intraday loss can go unseen. |
| How often did completed trades make money? | Check wins, completed simulations and the Wilson interval together. Correlated picks can make this interval too narrow. |
| What if an exit price was missing? | The affected total and drawdown stay unavailable. The chart switches to individual window returns when a plotted series has gaps. |
| Is the sample complete? | Review unresolved trades, input gaps and dates excluded from matched comparisons. A simulated return on idle cash supplies no evidence of picking accuracy. |

In the **fictional US example**, 57 of 96 completed trades were profitable at the standard
20 basis points. With 40 basis points that falls to 52. The uncertainty interval in the first
run includes 50%. This example demonstrates the effect of costs. It supplies no evidence of
real-world accuracy or investment performance.

## Use your own inputs

For a single-exchange [CSV](data.md), the dashboard runs the [historical target experiment](replay.md)
with three slots and non-overlapping five-session windows. The CSV round-trip fee must be
between 0 and 500 basis points so that both runs fit the replay limits. One basis point is
0.01 percentage points.

```sh
stocklab demo --market uk --output uk.csv
stocklab dashboard --data uk.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_UK --cost-bps 25 --output uk.stocklab.html
```

For [dated evidence](evidence.md), the dashboard reads the independent top-three results from
[compare-strategies](economics.md). This policy uses a protective stop and a time exit.
The report includes trend, fixed random and cash controls. Capital affects sizing, lots,
fees and capacity. Only the separate shared-cash account in the CLI enforces a single budget.

```sh
stocklab demo --format evidence --market india --output india.evidence.json
stocklab dashboard --evidence india.evidence.json --selector full --as-of 2025-12-31 --capital 100000 --output india.stocklab.html
```

The CSV target experiment and economic replay use different execution assumptions.
Compare like policies, selectors, dates and inputs. Forecast books have their own
[reserved forecast audit](forecasts.md#trace-a-frozen-pick).

## Export and reproduce

```sh
stocklab dashboard --demo us --output chart.stocklab.svg
```

An SVG contains the normal-cost chart. The HTML file contains both scenarios and window tables.
Both commands also print JSON summaries for agents. Use a fresh file name on each run.
The default `stocklab.html` and files ending in `.stocklab.html` or `.stocklab.svg` are ignored by Git.
Reports can reveal market identifiers, settings and derived results. Check them before sharing.

For programmatic analysis, pass `include_series=True` to `backtest` or `compare_strategies`.
The additional `series` object contains `start`, `dates` and per-scenario arrays of **fractional**
returns aligned to the window ends. A value of 0.01 means 1%. A missing window stays null.
The CSV function returns the requested fee scenario under `normal`. Run it again with twice
the fee for the second scenario. The economic function returns both together.
