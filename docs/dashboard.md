# Compare a stock screen with its benchmark

## Play the sector replay

Open [sectors.html](sectors.html) in a browser. On GitHub, select **Download raw file** first,
then open the saved file. The replay includes all four fictional markets and runs offline
with JavaScript enabled. You can use it without installing StockLab.

1. Choose **US**, **UK**, **India** or **Japan**. Switching markets keeps the selected date.
2. Press **Pause** to inspect a signal. Select a date or focus the slider and use the arrow keys.
3. Press **Play** to continue or **Replay** to start over. With reduced motion enabled, the replay starts paused and the bars update without sliding.

Each bar shows the sector's 20-session return minus the benchmark's return in percentage
points (pp). Both returns use 21 consecutive closes ending on the **Data through** date,
before the signal. Bars extend right for a lead and left for a lag.

| US signal in August 2025 | What to watch |
| --- | --- |
| 20 | Materials led by 2.10 pp and Utilities by 1.20 pp. Technology lagged by 0.60 pp. Two of three sectors led. |
| 22 | The striped Materials bar means its close arrived late. The other two bars stay visible. |
| 26 | All three bars have values, but the second market index is missing. The date still shows **Gap**. |
| 27 | Technology shows **0.00 pp**. A tie counts toward neither side. |

Four of the six dates have complete data. Each sector gets one vote. A missing close
leaves the date unclassified even if some bars are visible. Later prices cannot change
what was available for that signal.

The order count shows how many simulated orders could be sized under both cost settings.
Switch to Japan to see zero orders alongside sector returns. That count says nothing
about profit. The replay uses a fixed example and never changes the picks.

## Generate a benchmark dashboard

The dashboard below uses a separate fictional example. To generate it, follow the
[installation instructions](../README.md#open-your-first-dashboard) and choose a new output path.
The report opens in your browser without a server, scripts, external fonts or tracking.
On a phone the chart uses a compact legend and places results below the graph.
Scroll the comparison table horizontally for matched dates and return differences.
The example rebuilds every series from generated daily prices.

```sh
stocklab dashboard --demo us --output example.stocklab.html
```

For a browser walkthrough of the 50 windows, try the [US benchmark challenge](https://dattadhebe.github.io/stocklab/).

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
