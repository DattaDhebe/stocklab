# StockLab v0.2.0

StockLab now lets you follow a stock from its first forecast through a simulated sale. You can see when repeated calls make a result look better, how much of a projected gain fees consume and which stocks a model kept or rejected.

## Try it in three steps

1. **Explore the benchmark.** Download [StockLab-0.2.0-offline.zip](https://github.com/DattaDhebe/stocklab/releases/download/v0.2.0/StockLab-0.2.0-offline.zip), extract the entire folder and open `index.html`. Switch between English and Spanish. Predict whether the top three still beat the watchlist when costs double. No Python installation is needed for the browser challenge.
2. **Reproduce the example.** Activate a fresh Python 3.11+ virtual environment and run the commands below. Open `stocklab.html` and compare return, drawdown, the benchmark and completed trades. Use `uk`, `india` or `japan` for another fictional market in a fresh directory.
3. **Check a prediction.** Follow the [forecast walkthrough](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/picks.md) or [connect an agent](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/agents.md). Ask which stocks changed direction after a new report, what would invalidate the entry and how often earlier calls made money after costs.

```sh
python -m pip install "https://github.com/DattaDhebe/stocklab/releases/download/v0.2.0/stock_pick_lab-0.2.0-py3-none-any.whl"
stocklab dashboard --demo us
```

For agent support, download the wheel, then run `python -m pip install "./stock_pick_lab-0.2.0-py3-none-any.whl[mcp]"` in its folder. The browser challenge works offline. Windows CLI installations require time zone data. Optional Python dependencies are separate downloads.

## What changed since v0.1.0

- [Compare original and revised calls](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/horizons.md#check-the-stocks-each-model-kept). Inspect first calls per issuer alongside repeated signals, separate price direction from profit and compare probability errors on the same completed sales. Check equally weighted dates and unresolved cases before drawing conclusions.
- [Inspect the shortlist](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/order_review.md). Trace changes in rank, lot size, projected costs and available cash across simulated portfolios. Compare the accounts at a shared close.
- [Check the evidence](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/sales.md). Follow a purchase back to the forecast, review corporate actions and inspect incomplete price or exit records. An unresolved sale remains visible.
- [Review risk](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/portfolio_risk.md). See how a proposed holding moved with existing positions and whether enough prior returns were available to compare them.

## Development checkout after v0.2.0

The following guides describe the unreleased `0.3.0.dev0` checkout.
Use a separate environment and follow the [source installation
example](../README.md#try-the-development-checkout). For v0.2.0, use
the release links above.

The [fifth-close review](hold_review.md) compares later opening sales
with the original exit plan. Add `--hold-review` to a cash reservation
replay. Inspect the original, always-request and below-entry controls,
annual training support, unavailable outcomes and funded drawdowns.
These comparisons leave the default exit plan unchanged.

Add `--exit-windows` to [compare the latest mature swing signals](hold_review.md#compare-exit-windows)
and inspect the rolling decision history. A restored book with conflicting
[cash evidence](portfolio_risk.md#could-a-restore-count-the-same-cash-twice)
now withholds sizing. The development checkout also includes a
[moving four-market replay](replay.html) that runs offline in a browser.

The [paper portfolio review](portfolio_risk.md) can reconcile an optional
purchase history against surviving positions and sales. It checks earlier
exposure limits again when sizing a replacement proposal. A still-pending
approval cannot count as a confirmed cost refusal. The [storage estimate](forecast_capacity.md)
now includes optional source metadata and peak capture workspace.

The [issuer history comparison](qualification_history.md) tests whether
counting previous qualifications changes the first 90-session pick.
Add `--qualification-history` to either cash replay. Use
`--qualification-summary` or `review_qualification_history()` to compare
changed choices, unknown outcomes and four simulated accounts. The
order dashboard shows how sensitive each comparison is to its best date.

The [shared cash comparison](cash_reservations.md) adds ten rules
for deciding between swing and positional offers. Use
`--cash-reservations`, `--reservation-summary` and the read-only
`review_cash_reservations()` tool. The order dashboard shows how
capital limits affect each rule under both fee assumptions.
The `prior-equity-v2` replay pauses reference purchases alongside
funded orders and distinguishes changes in selection from changes
in available cash. For earlier comparisons, keep the original build.
Version 3 [sale reviews](sales.md#check-a-restored-holding) can now
check retained holds and refused exits. A disputed or stopped price
cannot clear an earlier shortage. Agent setup checks the saved rule
or skill again before reporting success.
[Paper sale checks](sale_chain.md) accept dated holding shortages.
[Intraday replay](intraday.md) checks the sizing print and completed
bars through the wait for a delayed purchase.

The [cash dashboard](two_stage_cash.md#did-the-first-choice-beat-the-pool)
now compares each model's first choice with its same-day pool at two
cost levels. The [historical audit](outcome_links.md) accepts dated
ticker aliases in format 3. [Sizing](portfolio_risk.md#check-session-volume-after-an-approval)
and [paper purchases](sale_chain.md) retain volume requirements from
earlier refusals in the same session. These diagnostics leave the
selection policy and evidence requirements unchanged.

The [news and filings dashboard](reactions.md#compare-the-first-open-with-the-previous-close)
compares a stock with its benchmark from the prior close and first
full opening. The [cash review](two_stage_cash.md#where-did-the-forecast-improve)
separates daily average error from differences between stocks under
each cost schedule. New [calendar worksheets](forecasts.md#check-special-hours)
can check a cited special session against several closing times.
When restoring a [simulated sale history](sale_chain.md), surviving
executions can flag an apparently open lot even after its ID changes.
Keep earlier forecast books with their original installation.

Use [date controls](benchmarks.md#did-the-filter-pick-better-stocks)
to see how much of a change in net cash came from skipped dates
and how much came from filtering stocks on retained dates. The
scripted demo includes quarterly timing comparisons and a separate
account that requires two confirmations.

The funded replay waits for the full closing decision before completing
a window. [Annual quantity estimates](quantity_accounts.md) verify the
simulated exit against the original price path before admitting a training
observation. [Purchase checks](sale_chain.md) retain earlier issuer
history when a ticker changes hands.

The [stop execution example](benchmarks.md#what-if-stops-fill-at-the-session-low)
uses `stocklab demo --format stop-fills` and `--stop-fill-review` to
compare two funded accounts. The dashboard separates the effect of
worse intraday stop prices from changes to later purchases. Stop
sales are checked against the recorded opening price and low.

The [funded benchmark](benchmarks.md#what-did-the-extra-dates-add)
compares swing results on dates shared with the longer study and on
all eligible dates. The [order dashboard](order_review.md) now shows
the selected account by calendar year, including open positions,
sales carried from earlier years and drawdown from the running peak.
The same diagnostics are available through `review_benchmarks()`.

The [cash ranking comparison](two_stage_cash.md#when-a-better-ranking-keeps-the-same-leader)
shows when a better ordering could change the leading candidate. Both
cash studies report missing results, missed winners and dates with a
choice of positive estimates. Historical summaries reject purchases
and completed sales dated on or before the signal. Funded comparisons
check the schedule and original ranks before applying selection rules.
Keep each archived study with the installation that created it.

On Windows, the same file can report different change times through its
path and its open handle. StockLab now compares creation times across
those views and checks each view for changes during reads. Retrying a
collection also checks the existing output bytes again after validating
the source files.

The [benchmark charts](benchmarks.md#did-higher-scores-find-winners) now compare
scores across all sales and within individual signal dates. The CLI and
agent report how many positive outcomes the model missed or left unscored.
Changing the displayed account keeps the original benchmark cards visible.
Archive and stop-study reviews now check simulated fills against the expected
cost schedule before using their labels.

When you save a study, snapshot or forecast, keep its [input files](evidence.md#keep-inputs-available-while-saving)
available and unchanged until the command finishes. StockLab checks file contents
as well as metadata. If a change surfaces after a record becomes visible,
preserve the original files and investigate before counting the forecast.
These checks cannot establish when a forecast was made.

- [Compare forecasts with simple rules](benchmarks.md) across both
  horizons and costs. Separate missing opening evidence from unfilled
  orders and unsettled exits. Check [purchase-day actions](sales.md)
  and exact stop and target comparisons through later adjustments.
- [Check the effect of missing outcomes](benchmarks.md#could-missing-sales-change-the-conclusion)
  on sale rates and forecast accuracy. Compare paired probability errors
  by sale and by date. Opening features now use exact adjusted price
  ratios. This can change historical cash forecasts near an opening
  limit. Retain the original installation for existing studies.
- [Flag disputed daily prices](evidence.md) even when two reports contain
  identical numbers. The forward audit shows the conflict. Portfolio risk
  reviews recheck market and entry evidence after the final book read.
- [Replay forecast changes](release_review.md) against the estimates
  available at the start of the year. Inspect dates held out at the split.
- [Compare order rankings](paired_orders.md) and check what happened to
  the stocks that moved in or out of the top three.
- [Separate opening probability from net proceeds](two_stage_cash.md)
  or [test market participation](participation_cash.md). The CLI,
  [read-only agent tools](agents.md#review-cash-forecasts) and order
  dashboard report the same historical comparisons.
- Check [trend and stop boundaries](horizons.md#when-displayed-prices-tie),
  [quote hours](quotes.md) and [minute sessions](minute_data.md) when
  adjusted prices tie or a clock change crosses a local date.

## Upgrading

Keep each existing study with its original wheel, dependencies, inputs and receipts. Start a separate book for the new version. Use [verify-release](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/snapshots.md) to match a saved record to the implementation used to produce it. Both `stocklab` and `stock-pick-lab` remain available.

All bundled prices and fills are fictional. The examples test software behavior. **Real-world stock-picking accuracy remains unverified.** StockLab places no orders and makes no return guarantees. Free under the MIT license.
