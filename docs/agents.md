# Connect an agent to StockLab

The local MCP server gives an agent ten read-only research tools by default. An optional project rule or skill tells it when to call them. You can use the tools without changing any project instructions.

## 1. Prepare a synthetic snapshot

From a trusted clone of [StockLab](https://github.com/DattaDhebe/stocklab), activate a Python 3.11+ virtual environment and run the following commands. The CLI accepts both `stocklab` and `stock-pick-lab`. Keep the existing server and skill names when upgrading.

```sh
python -m pip install ".[mcp]"
stock-pick-lab demo --market us --output demo.csv
```

The US demo uses invented prices and a fictional benchmark through **2025-12-31**. The dates follow a weekday schedule that ignores exchange holidays.

To try another region, generate a separate file and change the server arguments and example ticker together.

| Demo | Generator option | Server arguments | Example ticker |
| --- | --- | --- | --- |
| United States | `--market us` | `--exchange XNAS --benchmark INDEX:DEMO_US` | `XNAS:ALPHA` |
| United Kingdom | `--market uk` | `--exchange XLON --benchmark INDEX:DEMO_UK` | `XLON:ALPHA` |
| Japan | `--market japan` | `--exchange XTKS --benchmark INDEX:DEMO_JP` | `XTKS:ALPHA` |
| India | `--market india` (default) | `--exchange NSE --benchmark INDEX:NIFTY50` | `NSE:ALPHA` |

For real research, keep each exchange with its own calendar, quote units and benchmark. Use the last completed local session as the cutoff. A shared date can cover different trading hours. Set realistic costs for each market. The example 20 basis points is a test input.

Use `YYYY-MM-DD` for session dates. If an economic record requires a different
release, compare the record with the [retained wheel](snapshots.md#keep-a-replayable-build)
from the CLI. Do not let an agent modify the record or choose an executable.
With a version 2 fee profile, ask for both an entry-day stop and a later sale
at the same price. The fee can change even if the quantity stays fixed.

Check `context.charges` before discussing costs. A zero percentage can coexist
with fixed commissions or per-side taxes. Leave the optional fee override
unset when using an itemized schedule. For multi-venue issuer concentration,
the [local exposure command](exposure.md) needs the separate venue files,
dated issuer links, quantities and currency rates. It runs outside the
single-venue MCP server.

## 2. Register the local server

Choose **one** client. Replace both example paths with absolute paths on your machine. Find the executable with `command -v stock-pick-lab` in a Unix shell or `(Get-Command stock-pick-lab).Source` in PowerShell. On Windows the virtual environment typically contains `Scripts\stock-pick-lab.exe`. Quote paths containing spaces.

### [Codex CLI](https://developers.openai.com/codex/mcp/)

```sh
codex mcp add stock-pick-lab -- "/absolute/path/.venv/bin/stock-pick-lab" serve --data "/absolute/path/demo.csv" --as-of 2025-12-31 --exchange XNAS --benchmark INDEX:DEMO_US
codex mcp list
```

### [Claude Code](https://code.claude.com/docs/en/mcp)

Run this in the project where you want to use the tools.

```sh
claude mcp add --transport stdio --scope local stock-pick-lab -- "/absolute/path/.venv/bin/stock-pick-lab" serve --data "/absolute/path/demo.csv" --as-of 2025-12-31 --exchange XNAS --benchmark INDEX:DEMO_US
claude mcp list
```

### Other clients that support stdio

Set the command to the absolute path of the executable. For clients accepting an `mcpServers` map, merge this entry into the existing configuration.

```json
{
  "mcpServers": {
    "stock-pick-lab": {
      "command": "/absolute/path/.venv/bin/stock-pick-lab",
      "args": ["serve", "--data", "/absolute/path/demo.csv", "--as-of", "2025-12-31", "--exchange", "XNAS", "--benchmark", "INDEX:DEMO_US"]
    }
  }
}
```

The client starts the process. No public endpoint or broker login is required. Your agent may send tool outputs to its model provider. Check your data permissions before replacing the demo with [your own CSV](data.md). Set the exchange, cutoff and benchmark to match the new snapshot, then restart the connection.

## 3. Check the connection

Start a fresh session and use `/mcp` in Codex or Claude Code to check the server. Try this request.

> Use StockLab on the synthetic demo. Show the date and breadth of the sample. Screen up to five stocks, explain XNAS:ALPHA and test the top three over five sessions at 20 basis points. Compare net results with the baseline and identify any missing evidence.

| Tool | Evidence to check |
| --- | --- |
| `market_overview()` | Snapshot date and market coverage |
| `screen_stocks(limit=5)` | Ranked candidates and exclusions |
| `pick_stocks(basis="technical", direction="rise", compare_sessions=5, limit=2)` | Changes from five sessions ago, conditional entry, stop, target and cost scenarios |
| `pick_stocks(sector_review="expired")` | Stocks with an expired sector review. Explain why a shared portfolio would skip a new position even if the technical signal still looks favorable. |
| `pick_stocks(direction="rise", max_stop_sigma=4, compare_sessions=5)` | Stocks whose planned stop lies within four units of recent daily volatility, plus the change since the earlier screen |
| `analyze_stock(ticker="XNAS:ALPHA")` | Reasons and any hypothetical risk levels |
| `backtest_picks(limit=3, horizon=5, cost_bps=20.0)` | Historical sample, costs and comparisons |
| `data_health()` | Input ID, venue, number of listings with complete history, coverage and limitations |
| `explain_rejection(ticker="XNAS:SPL_FALL")` | Rejected criteria, latest break in the history and available measurements |
| `paper_plan(ticker="XNAS:ALPHA", gross_move_pct=0.4)` | Conditional entry limits, stop, size and optional cost comparison for a hypothetical 0.4% move |
| `compare_strategies()` | Five-session controls, shared cash and doubled-cost scenarios |
| `evaluate_forward()` | [One saved screen](snapshots.md#compare-one-economic-screen), its capture timing, diagnostic status and any blockers. Economic screens include the original decision gaps and both cost scenarios after maturity. |

For a dated study, replace `--data /path/demo.csv` with `--evidence /path/demo.evidence.json`, supply the correct local date and use `--selector full`. Add `--snapshot /path/signal.snapshot.json` to evaluate a prior capture. Restart for each change. The CSV target experiment uses `backtest_picks`. Use `compare_strategies` with manifests. Try asking the agent the following.

> Check whether the latest close is usable. Explain the first rejection and why a WATCH candidate still might not fill. Show the units, cost assumptions and any evidence that arrived too late.

> Compare the top three to their eligible pool and benchmark. Count missed entries, unresolved sales and profitable fills. What changed when costs doubled? Keep the funded account separate.

The demo should report a 2025-12-31 cutoff. If the agent cannot call the tools, check its MCP status, executable path, CSV path and installed MCP extra. If the shortlist is empty, ask why the candidates failed the checks. A ranking score does not measure future success.

## Investigate missing receipts

With a dated economic screen, read `evaluate_forward().session_audit`.
If a malformed daily price prevents normal loading, use the
[receipt example](snapshots.md#find-gaps-before-scoring) and configure this
separate server in a new client session.

```sh
stocklab audit-forward --evidence prices.json --as-of 2025-12-31 --selector full --snapshot original.snapshot.json --serve
```

The only tool is `audit_forward()`. It accepts no arguments. Ask the agent
to list every affected date for each original pick, distinguish missing
reports from upcoming sessions, and check the benchmark separately.
Restart with corrected inputs to refresh the report. This mode cannot
rank stocks or grade an outcome.

## Ask in your language

Use the [fictional Japan screen](snapshots.md#compare-one-economic-screen)
and connect your agent with the following arguments. Use absolute paths
to the two example files in your client configuration.

```sh
stock-pick-lab serve --evidence jp.evidence.json --selector full --as-of 2025-12-31 --snapshot jp.snapshot.json
```

Try one of these equivalent requests. The connected agent interprets
the language. Tool names and JSON keys stay the same.

**English**

> Check the saved screen. For normal and doubled costs, how many completed
> trades made a net profit? Show missing data and unresolved trades separately.
> Skip the benchmark comparison if the results cannot be matched.

**हिन्दी**

> सहेजे गए शेयरों की सूची जाँचें। सामान्य और दोगुनी लागत पर पूरे हुए कितने
> सौदों में शुद्ध लाभ हुआ? लापता डेटा और अनिर्णीत सौदे अलग-अलग दिखाएँ।
> अगर नतीजों का मिलान नहीं हो सके, तो बेंचमार्क से तुलना न करें।

**日本語**

> 保存した銘柄の選定結果を確認してください。通常のコストとその2倍のコストで、
> 決済済みの取引のうち何件が純利益を出しましたか。欠損データと結果が未確定の
> 取引は分けて示し、比較条件がそろわない場合はベンチマークとの比較を省いてください。

**Español**

> Revisa la selección guardada. ¿Cuántas operaciones cerradas dieron un
> beneficio neto con los costes habituales y cuántas al duplicarlos?
> Separa los datos faltantes de las operaciones sin resultado confirmado.
> Omite la comparación con el índice si los resultados no son comparables.

Check that the answer keeps both denominators, labels the example as
fictional and omits any unsupported excess return. Restart with
`--as-of 2025-12-30` to try the same question while results are pending.

## Compare forecasts and recent reports

To explain the market around a pick, start the server with dated evidence and
`--market-context`. Compare the two observations in `market_overview()` and
`pick_stocks()`. Give their dates, index trends, volatility and breadth coverage.
Neither observation changes the shortlist. To measure the hypothetical effect
on new purchases, follow the [funded market replay](market_filter.md).
Use the previous session as the primary test even when the same close looks better.

For a [funded shortlist study](slot_study.md), start the server with
`--horizon-replay --funded-horizons --slot-study` and a dated horizon book.
Try asking the agent the following question.

> Compare the first three stocks with the first three that passed the probability
> and budget tests. How many came from lower ranks, how many were bought and
> how many closed after costs? Show both cost assumptions and explain how
> much cash remained exposed. Which results still lack an exit price?

To inspect a [frozen probability trial](validation.md#try-a-fictional-trial),
add `--trial-manifest trial.json` to the server startup arguments. The
read-only `review_trial()` tool returns the startup review. It accepts no
file paths or other arguments. Restart the server to use a different trial.
Report its own exchange, cutoff, evidence kind and blockers separately
from the stock screen. A trial cannot supply probabilities for current picks.

> On the frozen trial, how many fills had a positive estimated return,
> how many actually earned money, and what was their mean return? Keep
> the original group fixed and double the fees. Show the lost wins and
> explain whether the group still earned money on average.

For an [archived comparison](ranking.md), add `--ranking-manifest saved-ranks.json`
to the server startup arguments. Restart to load a new revision. The
read-only `review_ranking()` tool takes no arguments. Its archive can have
a different exchange or cutoff from the current screen. Try asking

> On the archive's own dates, did the new first pick beat the old first
> pick and the eligible pool? Did the answer change for three picks or
> doubled costs? Include the number of dates with all sales confirmed.
> Keep any comparison limited to those dates separate.

For either `review_ranking()` or `replay_horizons().paired_orders`,
ask the agent to [check the effect of missing outcomes](paired_orders.md#could-missing-sales-change-the-answer).

> Count every confirmed sale, including those on incomplete dates. How
> many net winners are there, and could the unknown orders bring that
> fraction to 80%? How many unknown orders do both lists share? Show
> the range of possible differences in winner counts and the missing
> cash needed to break even. Give the sample size and limitations.

For a [ranking preview](slot_study.md#preview-a-different-ranking), ask
how often sorting by projected cash gain changed only the order or
replaced a name. In `funded.slot_screen[horizon].choices`, compare
`membership_changed` with `membership_dates` for each group. If the latter
is zero, no replacement was possible. Keep this preview separate from sales.

Ask the agent to [compare the last shared close](slot_study.md#compare-portfolios-before-a-price-goes-missing).
Use `slot_marks` for the cutoff, excluded sessions, open positions and the
contributions of shared, added and omitted purchases. Report unfinished
comparisons separately from final returns, even when the cash difference
can be estimated.

To [explain a change under doubled costs](slot_study.md#why-higher-costs-can-change-the-winner),
ask for `slot_review.cost_comparisons`. Require the shared date for all six
accounts. Separate fees and slippage from changes in purchase selection,
size and exit. Report later movement in `extensions` separately. Keep these
hypothetical comparisons out of accuracy estimates and training.

For a [stricter entry rule](slot_study.md#would-these-picks-cover-higher-costs),
ask the agent to compare Guarded with Affordable, Rescreened with Guarded,
and Ranked with Rescreened. Check `slot_review.stress_screen` first and
then each scenario's `slot_stress`. Request the charged costs, the number
of purchases and completed sales, and each pair's shared valuation date.
Keep the result exploratory even when the account settles.

For the [bonus issue example](slot_study.md#when-the-share-count-changes), ask
the agent to count distinct events in `slot_review.action_audit`, show both
price changes and explain what the account actually booked. Require a
separate explanation of any hypothetical proceeds and missing delivery evidence.

For a view based on stocks alone, add `--breadth-context`. Report the previous
session, how many listings had complete histories and the difference between
the two percentages. Test that input with the [breadth comparison](breadth_gap.md).
Use `--outcomes FILE` to make a separate [historical audit](outcome_links.md)
available to the read-only `review_outcomes()` tool. Report its own cutoff,
issuer scope and currency separately from the configured market.
For a version 2 audit, ask how many positions had to wait for cost
receipts before training. An unfilled doubled-cost scenario cannot
count as a second sale.

For version 3, include the number of declared ticker aliases and how many
outcomes and receipts used them. Require the supplied exchange, dates and
issuer checks. Never guess a symbol change from similar names.

Add `--forecast-capacity` to `serve` on dated evidence to estimate the
[space and later dates a study needs](forecast_capacity.md). With no book,
call `forecast_capacity(windows=40, cadence=1, reservation_bytes=30000,
source_bytes=200, free_bytes=250000)` for a fictional scenario. With a
verified startup book, omit `windows` and `cadence`. The tool uses the
frozen schedule, never reads client paths and cannot reserve space.

For a proposed gzip book, add `stored_bytes=8000` to model an 8,000-byte
file per 30,000-byte original. For a loaded compressed book, examine
`inventory.storage` for measured savings and use `assumptions.stored_basis`
to explain the projection. Keep the full original size for research limits.

> Can we save the full population on each date and still keep enough
> prices to assess the 90-session forecasts? Show the first limit,
> the missing dates and the count of non-overlapping windows.

For a five-session book add `--forecast-review` to `serve` with `--book` and
`--study-id`. This enables `review_forecasts()` on the verified startup
snapshot. Set `--window-limit` or `--signal-date` at startup to focus the
[window details](forecasts.md#trace-a-frozen-pick). Reload the server after
new evidence arrives. The client cannot change the book or recording dates.

> Compare each pick at the original fifth-session decision with today's
> review. Under each fee assumption, count newly resolved sales and wins
> that became losses or broke even. Include reversals in the other direction.
> Show missing evidence before giving either rate.

Read [how to compare decision dates](forecasts.md#did-a-later-price-change-the-result)
to distinguish a correction from a new prediction.

> Show the original rank and entry deadline for the last three recorded
> signals. Did any correct price calls lose money? Show the stop, simulated
> sale, costs and missing outcomes. Compare the two fee assumptions.

> Did the first pick keep changing while the top three stayed the same?
> Compare the number of offers with the number of distinct issuers.
> How much does the win rate depend on one company? Show the smallest
> remaining sample when you leave out one issuer at a time.

See [repeat picks](forecasts.md#count-repeat-picks) for the fields
and a worked example.

The [offline dashboard](dashboard.md) compares the historical screen with
its controls. Use the CLI to write the report. The server has no file-writing tool.

For a book with [longer forecasts](horizons.md), try the following request.

> Show stocks where the 15-session and 90-session estimates disagree.
> Keep the original ranking and compare the previous estimates for the
> same issuer. Show me the profit hurdle, expected gross move, current
> filings and any missing observations. Which forecasts remain ungraded?

For [position and execution checks](sale_chain.md) use a version 3 paper-sales file.
Ask which closed lots have conflicting prices, quantities or signed returns.
Report unmatched receipts separately.

For a [simulated sale review](sales.md), supply dated evidence, an as-of
date and `--paper-sales lots.json` at startup. Call `review_sales()` with
no arguments. Use `--sales-limit 0` for totals or request up to 100 lots
(default 20). Check the counts of open lots, missing evidence and pending
distributions before comparing price and economic results. Selected
receipts alone cannot measure how well the agent picked stocks.

For [purchase disputes](sale_chain.md#trace-a-release-across-receipts), try this prompt.

> Check all visible purchase receipts. Was a proposal closed before
> the reported purchase? Separate those cases from conflicting
> approvals. Give the counts of graded sales, unavailable lots,
> open holdings and net wins. Keep private approval IDs out of the reply.

For [sales linked to original forecasts](sales.md#trace-a-purchase-to-the-original-forecast),
also supply `--book`, `--study-id` and the original selector. Ask the agent
to show the calls with no matching lot, disputed receipts and after-fee
results. A version 1 sales file stays independent even when the server also
loads a forecast book. Its `decisions` field is null.

When a headline changes, use a [reviewed news import](news_feeds.md)
before starting the read-only server. Compare
`pick_stocks(basis="reports", compare_sessions=1)` with the combined
screen. Include `lost_signals` and the dates of the underlying reports.
A withdrawn score can disappear without a new scored item arriving.

For a [disclosure review](reactions.md), start the server with dated
evidence and `--reactions --reaction-limit 10`. This enables
`review_reactions()`. The limit applies separately to each source and
clock. The aggregate results include every group.

> For each clock and source show how often the stock beat the benchmark
> from the previous close and from the first opening. Use the same
> one-, three- or five-session spacing as the horizon. In
> `opening_comparison`, count lost and gained leads. Include the
> number of paired groups, issuers and opening dates. Keep unavailable
> prices and pending sessions visible.

> Which news items and filings were available before the move? Compare
> publication with receipt and review time. Show first-session excess
> returns, the price gap and relative volume. Recheck the five-session
> result with five-session spacing. Count missing prices and pending
> starts. Was there another report before the fifth close? Show how
> many issuers still have a benchmark comparison if we require one
> starting report and no observed follow-up. How does removing one
> issuer at a time change the result?

Use `pick_stocks(direction="rise", rsi_trend="fading")` to find a positive
signal with weakening recent momentum. Compare the original reports and
forecast before interpreting a disagreement. Add `--rsi-momentum` to the
horizon replay settings below to [test the extra input](rsi.md).

To enable [intraday comparisons](minute_replay.md), add
`--minute-panel sample.intraday.json --minute-policy delayed` to a
`serve --evidence` command. The exchange, currency, timezone and
synthetic status must match and every minute receipt must be available
at the daily cutoff. The minute panel has its own listing pool and dates.
The read-only `replay_intraday()` tool accepts no file paths or overrides.
Use `--retry-after-receipt` to compare sales that must wait until a
refusal is known. This startup option applies to both configured
replays. Keep the original reports for the standing instruction case.

> Where did the two rankings disagree? Explain why the first stock
> failed sizing or why an order was rejected. Did the price rise enough
> to cover costs? Which accounts still have an unconfirmed sale?

For a [historical replay](horizons.md#replay-the-original-ranked-stocks),
start `serve` with the same evidence, selector, date, book and study ID.
Add `--horizon-replay --detail-limit 2` and, if available,
`--reservation-set-id` with the value saved from `review-forecasts`.
This adds the read-only tool `replay_horizons()`. The server
computes the report once at startup. Restart after updating the evidence.

> Compare the original 15-session and 90-session picks with the stocks
> that passed the filter. How many sales made money after costs? Which
> attempted exits were blocked? Did any later corrections change the
> sample? Show the doubled-cost result and explain what remains unknown.

To [check for repeated picks](horizons.md#check-whether-repeat-picks-matter),
use the same report.

> Compare all offers with the first forecast per issuer for each holding
> period. How many repeats did you remove? Show the net profit model's
> accuracy and the accuracy of always predicting no gain on the same
> sales. Could unresolved exits reverse the difference? Keep price rises,
> profitable sales and forecast accuracy separate.

To [compare estimates learned from earlier errors](horizons.md#learn-from-earlier-forecast-errors),
ask the following with the same tool enabled.

> On the most recent planned signal, how many earlier sales were available
> to each model? Compare the original forecast with both adjustments. If
> there is enough history, identify the additional and removed stocks and
> compare matched errors and after-cost results. Explain any warmup,
> missing sessions or unresolved outcomes. Keep the original call visible.

To [explain a change in the shortlist](horizons.md#why-did-the-selection-rate-change),
ask the agent to compare the same offers under both corrections.

> Did the model start keeping fewer stocks because different stocks
> reached the shortlist or because the correction changed? Show the
> first date, later dates and the number of offers in each group.
> Compare added and removed calls, then repeat for first offers only.
> Explain when there is too little history to compare them.

For a [selection check](horizons.md#check-the-stocks-each-model-kept),
use the same tool and compare only dates eligible for an adjustment.

> Did the adjusted model reduce net-profit error on the same sales?
> Does the conclusion change when each date gets one vote or when you
> keep only the first offer per issuer? Show the number of scored sales,
> missing outcomes, and the predicted and measured win rate for each
> model's own selections. Explain what happened after doubling costs.

Add `--peer-momentum` to compare [market and peer adjustments](horizons.md#test-market-and-peer-momentum).
Add `--recover-sales` for [exits before a price interruption](recovery.md).
For [separate evaluation periods](release_review.md), start the server
with `--horizon-replay --release-before YYYY-MM-DD`. Add
`--funded-horizons` to inspect the earlier account. Add
`--rank-review` to [compare stock rankings](rank_review.md) before selecting
three stocks. Ask the agent to distinguish these outcomes.

> How many dates had at least one winner? How many completed sales
> made money after costs? Compare net cash per slot with the original
> direction order and a uniform draw on the same dates. Which names
> entered from below third place? Show me the unresolved cases.
> How many offers repeated an issuer? Compare first offers with
> repeats, and show how many windows share no sessions.

With `--horizon-replay --paired-orders --release-before YYYY-MM-DD`, use
the [paired ranking report](paired_orders.md) to ask

> Which names moved into the first three when the ranking considered order
> size and fees? Report how many dates were scored. Show any shared
> unresolved orders and explain which differences can still be calculated.
> Compare the original and doubled costs on the same names.

### Compare forecasts with benchmarks

Start `serve` with `--horizon-replay --funded-horizons --date-controls`
to [separate skipped dates from stock filtering](benchmarks.md#did-the-filter-pick-better-stocks).
Read `accounts.cases[].date_controls` from `review_benchmarks()` or
`funded.scenarios[].date_controls` from `replay_horizons()`.

> At both costs, did the filter help by skipping dates or by changing
> the stocks on dates it kept? Give the three net balances, sales counts,
> uncertainty and drawdowns. Did the final account make money? Compare
> the shifted schedules only if the comparison settled.

Use `effects` only when `complete` is true. Check `multiple.complete`
and `rotations.status` separately. The shifted and strongest forecast
schedules use a completed quarter's count. Neither can direct a future
trade. The offline `date-controls` demo uses scripted votes.

In the development checkout, `serve --horizon-replay` exposes
`review_benchmarks()` alongside `replay_horizons()`. Both use the same
startup book and evidence. The [fictional benchmark](benchmarks.md)
shows how to build the inputs. Add `--funded-horizons` at startup to
include the original funded account for every scenario.

For a [stop execution comparison](benchmarks.md#what-if-stops-fill-at-the-session-low),
start the server with `--horizon-replay --funded-horizons --stop-fill-review`.
In `review_benchmarks()`, read `accounts.cases[].stop_fill_review` for
the original account. In `replay_horizons()`, read `funded.scenarios[]`
and check `stop_fill_review.original` and `stop_fill_review.confirmed`
separately for standard stops.

> Keep opening gaps at the opening price. How much cash changed on
> matched intraday stops? Did later purchases change size or disappear?
> Show the drawdown change in percentage points at each cost level.
> If either account is incomplete, explain where the comparison stopped.

> Compare the direction and after-cost profit forecasts with the prior
> and the always-negative rule. How many winners did each model miss?
> Show the win rate for completed sales, the interval, missing opening
> evidence, unknown exits and excluded paths. Did the funded account
> beat its index? Did it make money?

Check `scored`, `abstained` and `positive_calls` before using a percentage.
If the model made no positive calls, its precision is undefined. Keep
the original and corrected views separate.

> Which year earned the money? Show the dates actually covered, the
> change in open positions and the net result of sales. How much would
> remain without the strongest profitable quarter?

Read `accounts.cases[].calendar` in `review_benchmarks()`. A position
can span two years. Include `carried_sales` and keep the account's
running drawdown across January. With `--release-before` set at startup,
use `accounts.window_extension` to [compare the extra swing dates](benchmarks.md#what-did-the-extra-dates-add).
Check the observation end and each account's completion. Parse
`net_change` as a decimal string when available. Keep missing changes
unknown and count shared sales only once within each scenario.

> For each horizon and cost, did higher scores identify more profitable
> sales? Show pooled and within-date ROC AUC, the number of dates that
> had both outcomes, and average precision against the positive share.
> Separate winners with a low score from winners without a score.

Use `profit.ranking` for this question. Inspect `profit_by_direction`
separately when the user asks whether a price forecast can also rank
net winners. If no date contains both outcomes, say that a same-day
comparison is unavailable. See the [worked example](benchmarks.md#did-higher-scores-find-winners).

> Could unresolved forecasts reverse the accuracy difference against
> the prior? Give the range in percentage points and count the shared
> outcomes where the two calls disagreed. Report precision and recall
> ranges separately. Compare observed wins with `coverage_stress` and
> explain how this differs from the Wilson interval.

### Review cash forecasts

The development checkout offers two historical comparisons. Pick one at
server startup. Both require `--horizon-replay`, a dated forecast book,
`--cash-from` and `--release-before`. The client sends no paths or dates
to either tool. The [two-stage example](two_stage_cash.md#run-the-six-date-example)
creates a complete set of startup arguments in PowerShell.

| Question | Add at startup | Inspect in `replay_horizons()` |
| --- | --- | --- |
| Did separating fills from sales improve the forecast? | `--two-stage-cash` | `two_stage_cash` |
| Did a broad advance help? | `--participation-panel PATH` | `participation_cash` |

Ask for `review_cash_forecasts()` first. It returns the same eight cases
as `--cash-summary`. Match `review_id` before opening the full report.
Each horizon also includes a [ranking comparison](two_stage_cash.md#when-a-better-ranking-keeps-the-same-leader)
across both costs. Try these prompts in the two-stage example.

> Use `swing.ordering.later.first_choices`. Which model had the larger
> forecast bias on its own first pick? Compare both models on the same
> picks, then show lift against the complete daily pool. Separate all
> first choices from positive ones. How often did they fall outside the
> original three? Include refused orders and unresolved sales.

> Under each period's `common_errors`, did the model improve its estimate
> of the daily average or its estimates of differences between stocks?
> Show the count of dates with multiple scores under each cost schedule.

> Compare `swing.ordering.released` with `swing.ordering.later`. How
> many dates had both a known winner and a known nonwinner? How often
> did each model have more than one positive choice? Could resolving
> missing outcomes reverse the ranking advantage? If forecasts are
> missing, show how many dates we could actually compare.

> How many 90-session signals had finished by the cutoff? Explain why
> the signal-only count differs. For each cost schedule, separate missing
> forecasts from missing exits. If scores exist, show which changes came
> from completed sales and which came from unfilled orders. Did the
> positive list earn more cash? Treat a missing result as unknown.

For the [fifth-close review](hold_review.md), start a cash replay with
`--cash-reservations --hold-review`. The read-only
`review_holding_exits()` tool takes no arguments. Match `reservation_id`
to the original cash comparison's `comparison_id`. The CLI equivalent is
`--hold-summary`.

> Would requesting a sale after five closes have reduced drawdown?
> Separate swing and positional holdings. For each cost and stop case,
> show how many requests actually sold, how often a price was missing
> and how many forecasts lacked training support. Compare each strategy
> with the unchanged account through the last common valuation.

Add `--exit-windows` to that server command for
[`review_exit_windows()`](hold_review.md#compare-exit-windows).
It takes no inputs. Use `--exit-summary` for the same CLI response.

> Compare the original joint schedule with all mature swing signals.
> Did the extra signals change profit after costs? Match dates, fee,
> stop and starting balance. Show prior unknown requests and explain
> why a rolling fit could be ready while Reviewed kept the position.

For the [issuer history comparison](qualification_history.md), add
`--qualification-history` to either cash study at server startup.
`review_qualification_history()` takes no arguments and returns the
same comparison as `--qualification-summary` on the CLI. Match
`cash_review_id` with the cash forecast review’s `review_id`.

> How often did History choose a different 90-session stock from Relative?
> Count competing dates, then show when History did better, worse or
> tied and how many pairs remain unknown on either side of the cutoff.
> Keep withheld signals separate. What happens to
> the cash difference without the best date? Compare continuous and
> restarted accounts under both fee and stop scenarios. Flag incomplete
> returns and distinguish open gains from realized sales.

For [competing 15-session and 90-session offers](cash_reservations.md),
add `--cash-reservations` at startup. Check that `cash_review_id`
matches the underlying forecast review. Ask the following.

> Use `review_cash_reservations()`. How many dates had two competing
> offers? Compare the largest net estimate with the best estimate per
> session and both single-horizon accounts. Did using only the prior
> 90 sessions change the choice? Check costs, drawdown, unresolved
> exits and idle dates. Use `boundary` to count how many choices and
> refusal reasons changed after a pause or restart. Use `later` for
> returns over the same dates and check for carried positions.
> Repeat at doubled fees and under adverse stops.
> If coverage is insufficient, explain what was missing.

For a [cash comparison using market participation](participation_cash.md),
start the server with `--horizon-replay`, `--participation-panel`,
`--cash-from` and `--release-before`. Use `review_cash_forecasts()`
for a brief comparison, then `replay_horizons().participation_cash`
for individual proposals and dated inputs. Ask the agent

> In `review_cash_forecasts()`, did including market
> participation reduce the typical forecast error per date? Compare
> the four controls on the same original offers. Show the cash difference
> for the two lists under both fee schedules, the completed sales,
> missing observations and any dates held back. Did adding or removing a
> stock explain the change? Explain any abstention.

For the earlier account, ask

> At the chosen cutoff, how many forecasts were already due and how many
> crossed the boundary? Did rolling estimates beat the estimates frozen
> in January on the same sales? Show unresolved outcomes and check whether
> the account gained after costs. Compare the two holding periods separately.

Add `--profit-review` with `--horizon-replay` for [swing exits](profit_review.md).
Ask the agent to show returns alongside win rates, count unresolved
sales and explain when the learned rule had enough data to act.
Add `--positive-feedback` to enable [earlier positive call comparisons](feedback_review.md)
in both the replay and stock picker. This includes sale recovery.
Ask which winners disappeared after confirmation. Compare
[`winner_capture`](positive_feedback.md#which-profitable-offers-passed) at
normal and doubled costs, then check how many purchases the account could fund.
Add `--forecast-deviation` with `--horizon-replay` to [test an additional
probability correction](forecast_deviation.md) on historical sales. Ask
the agent to compare missed rises and Brier scores on the same sales,
then show what changed in each funded account. It cannot change a pick.
For [repeated forecasts on one company](training_spacing.md), add
`--training-spacing` to `--horizon-replay`. With `--funded-horizons`,
ask how much of the difference in cash arose from activating the
correction later. Check each account's completion before quoting an
amount. A missing comparison stays unknown.

For [order costs and refusals](order_review.md), add
`--funded-horizons --order-review --gross-correction` to that startup.
Ask the agent to explain the largest reason for lost proposals and
compare `spaced` and `gross_fit` at both costs. Have it state how many
sales received an active correction. The server reads the result at
startup. Only the CLI can write the optional dashboard.

For the same replay, ask “Which orders would lose their projected
gain with one lot less? What happened when the account skipped them?”
Use `order_review` to distinguish a single lot from a nonpositive gain
at the smaller size. In `lot_comparison`, compare the original and
filtered accounts at the same costs. Report the cash change from
removing the sales alone, the remaining change after replay and the
difference in closing drawdown. If `effect` is null, explain which
account is unfinished and withhold the comparison.

For the [three return estimates](stop_correction.md), add
`--stop-correction` to a horizon replay. Ask the agent to compare
active sales, forecast errors and account outcomes. It should explain
why a missing or inactive estimate limits the comparison.

To review a [sharp price rise](picks.md#check-how-far-the-price-has-risen),
ask for `pick_stocks(limit_extension=True)` alongside the unfiltered list.
Compare each decision's close with its own `extension.maximum_close`.
Report exclusions from `extension_checks` before checking entry coverage.
An earlier forecast keeps its original rank and outcome.

For [next-session checks](picks.md#check-the-next-session), ask the agent
to compare `pick_stocks()` with `pick_stocks(require_entry_review=True)`
on the same dated inputs. Report the local session date, known actions,
expiry and exclusion counts. Keep the price direction and original
forecasts separate. Check the paper book's proposal flag independently.
For covered entries show the UTC interval from `opens_at` to just before
`expires_at`. The inventory deadline `coverage_expires_at` can be later.
An empty interval rules out a new proposal even if the review is current.

For a [budget review](picks.md#check-which-picks-fit-a-budget), ask
for `pick_stocks(affordable_first=True, capital=1700, limit=1, basis="technical", direction="rise")`.
Have the agent give the original rank, affordable quantity, target
after fees and each rejection reason. Each candidate uses the full
test budget independently.

To check [dependence on an issuer or quarter](account_dependence.md),
start `serve` with `--horizon-replay --funded-horizons --account-dependence`
and the same evidence and forecast book. Ask the agent to use
`replay_horizons()` and read `funded.account_dependence`.

> How many distinct issuer and signal date pairs produced the completed
> sales? Give the counts separately by horizon and period. If all checks
> finished, compare net profit and drawdown after removing one issuer or
> one quarter at a time. Show how the remaining positions changed at both
> cost levels. Otherwise explain which results are missing and why.

Add `--quantity-model` to test a [hypothetical order size](order_size.md).
Use `pick_stocks(horizon="swing", order_size=100)` to compare both dates.
[Check the result in four languages](order_size.md#check-the-agents-answer)
against the fictional amounts and missing forecasts.
The optional `--funded-horizons` flag also shows [shared cash effects](quantity_accounts.md).
These options work together and alongside `--reactions` and `--paper-sales`.

Add `--funded-horizons --opening-cap` to test a
[maximum entry price](opening_cap.md) against the same signal dates. Ask your agent to use
`replay_horizons()` with this request.

> Which hypothetical orders did the cap refuse after slippage? For each
> missing purchase, show the exact reason, whether it was a winner after
> costs and which later purchase became possible. Separate the effect of
> doubling costs on the original trades from changes in the trades themselves.
> Report the number of closed sales, drawdown and any unresolved holdings.

> Use pick_stocks with horizon swing and feedback_filter reviewed. Which stocks
> have new reports and a change in estimated profit? Show both forecasts,
> dates, stops and targets. Which estimates fell back to the old model?
> Check feedback_review and funded_matches before discussing performance.

> Did a gap later in the window exclude any earlier losses? Separate
> resolved exits, known refusals and positions still open. Compare the
> old and revised estimates on the same sales. Did the change affect
> any funded positions after costs?

> Did yesterday's market and peer moves help predict whether a stock
> would rise or make money? Show which peers qualified, which forecasts
> fell back to earlier estimates and how many sales actually tested
> each change. Compare the same sales across years and costs. Leave
> any forecast with insufficient history unchanged.

For a [shared account comparison](confirmation.md), add
`--funded-horizons` alongside `--horizon-replay` when starting the server.
The `replay_horizons` tool then advertises a `funded` field. The account
settings and any issuer notice file are fixed at startup.

> What did we earn per pick after costs, including every skipped pick?
> Use [funded.proposal_cash](confirmation.md#what-did-each-pick-earn).
> Compare cash per pick with cash per reserved order and per closed sale.
> Show how many orders went unfilled. If doubling costs changed which
> purchases filled, explain the effect on later picks. Flag any missing results.

> Would requiring a second positive forecast have reduced our drawdown?
> Compare the original and confirmed accounts for both holding periods.
> Show what the second opinion vetoed, which later purchases became
> affordable and the costs of each change. Separate a change in quantity
> from a change in the stocks we bought. Withhold the final comparison
> if either account lacks a price. Show the last common close instead.

To add [a price check](quotes.md), supply `--quotes` at server startup.
Ask the agent to use `data_health` for coverage and `analyze_stock` for the
comparison time and any discrepancy on a particular listing.
If you supplied [paper holding levels](quotes.md#audit-protection-on-an-existing-paper-holding),
check `quote_observation.protection` for pending triggers, effective levels
and stale daily signals. A price observation cannot prove execution.

For a [paper portfolio review](portfolio_risk.md), add `--risk-book` to
`serve` with dated evidence. Supply `--prior-risk-id` on restart to verify
the previous observations. This enables the read-only `review_risk()`
tool. Its output includes holding sizes and balances. Connect only a
client authorized to see them. Use the tool only when the user asks
to review that paper account. A general stock screen needs no balances.

> Review my paper account. Which holding details are missing? Show any
> loss limit reached on both feeds, even if you cannot calculate a size.

> The opening balance is missing. Show the first confirmed drawdown
> breach and the worst decline observed on each feed. Which values
> are still unknown after the rebound?

Use [the missing opening example](portfolio_risk.md#when-the-opening-balance-is-unknown)
to check why a reliable peak can coexist with an unknown daily loss.

> Check my paper account against completed intraday bars. Which trades
> are still pending verification? Show when any price or volume conflict
> first blocked sizing and which stops were independently observed.

> Revisa mi cartera simulada. ¿Falta algún precio de entrada, comisión o
> nivel de salida? Indica si ambas fuentes confirman un límite de pérdidas.

> मेरे सिम्युलेटेड पोर्टफोलियो की जाँच करें। क्या दोनों स्रोत दिखाते हैं कि
> नुकसान की सीमा पार हुई? अगर शुल्क अज्ञात है तो शेयरों की संख्या न सुझाएँ।

> 私の模擬口座を確認してください。両方の価格情報で損失上限に達しましたか。
> 手数料が不明な場合は、購入株数を推定しないでください。

> When did the account first reach a loss limit? Show the two valuations,
> the amount available for a proposed purchase and any prior exit trigger.
> Explain what changed after prices recovered. Flag gaps in either source
> and tell me whether the earlier observations were checked on restart.

For a [proposal with holding reviews](portfolio_risk.md#when-a-proposal-expires),
pass `--risk-at` at server startup to check a saved size at a later time.
The server keeps that result until the next startup.

> Review my paper account. Which quote or corporate-action review expires
> first? Show the requested size and how many shares were available at
> the time checked. If the window closed, keep the original size in the
> historical comparison only. List the holdings that need a new review.

For a [version 2 book](portfolio_risk.md#size-a-new-position), try this prompt.

> How much could the existing holdings lose from today's marks at their
> stops? Compare that with the risk since entry. Show which limit prevents
> the next whole lot under each price report. Give the number of shares
> that would fit both calculations, and flag any unresolved exits first.

For a book with a [correlation limit](portfolio_risk.md#compare-a-proposal-with-each-holding), try this prompt.

> Compare the proposed stock with each holding. Show the dates, signed
> correlations and absolute limit. Which pairs lack an estimate and
> which reach the limit? Explain any unavailable size
> and report existing stops and the first loss breach separately.

For a book with [session volume](portfolio_risk.md#check-session-volume-after-an-approval), try this prompt.

> Did an earlier attempt fail for lack of reported volume? Compare each
> feed with `shortage_floor` and the latest refusal and recovery times.
> Which readings were still too old or too low to size the new proposal?

> Review my paper account. Show the highest volume recorded at a matched
> approval today and both current readings. Why was sizing unavailable
> even though the account stayed clear? Did later quotes resolve it?

> Revisa mi cartera simulada. Compara el volumen acumulado de ambas fuentes
> con el máximo registrado al aprobar la propuesta hoy. ¿Qué dato faltaba
> o había disminuido? ¿Cuándo se pudo calcular el tamaño de la posición?

When connected to a [profit forecast book](profit.md), an agent can now
inspect the most recent fully elapsed [sale simulation](picks.md#check-the-last-sale).

> Find stocks with `prior_sale="rise_no_win"`. Which sale prices rose as predicted?
> Did the profit estimate also anticipate the result? Show the two grades,
> the cost stress and the latest company reports. Separate names that had a
> positive direction call from other eligible names.

To investigate changes in the risk of a pick, try this prompt with [dated inputs](picks.md).

> For each rise signal, compare the stop gap and daily volatility with five sessions ago. Which gaps widened even as volatility fell? Show the underlying numbers, the latest report and the gap-down loss scenario. Explain any missing stops.

Use the [offline study](stops.md) to check whether stop distance added predictive information on past sales. A narrower stop alone says nothing about the probability of a net gain.

For [the forecast example](picks.md), start the server with the dated evidence file, `--selector full`, `--as-of 2025-12-24`, `--book` and `--study-id`. Only the person starting the server chooses the files. Restart the server to include new evidence or predictions. The CSV demo provides technical signals only.

> Use pick_stocks with basis forecast, previous direction rise and current direction non_rise. Explain how the recorded probability changed. Then compare the same ticker using combined signals. Separate changes in the filings, recent news and price trend. Show the number of completed earlier calls and any missing outcomes.

> Find fall signals, including excluded stocks. Then check which stocks received new reports over five sessions. Explain a mixed result and show why a long position would be withheld.

For a [funded model comparison](profit.md), use the same startup
arguments with the book generated by `demo --format funded`.

> Use pick_stocks with profit_filter kept. Show the original rank, profit reference and changes in the three probabilities. Flag disagreements. Which names were removed before sizing? Keep the profit test separate from the price trend and show what evidence is still missing.

With the [joint example](profit.md#test-profit-and-sale-price-together), try this follow-up.

> Use pick_stocks with profit_filter joint_removed. Which picks cleared the profit hurdle but failed the sale-price test? Compare their latest and previous forecasts, recent reports, and joint_reason. For each issuer, how often did a correct price call lose money after costs? Show the number of matched sales and any unknown outcomes.

## Inspect a ticker change

Use a separate historical review to see whether a documented name
change explains a short price history. This optional tool operates on
the two files selected at startup. Clients cannot supply a path.

```sh
stocklab demo --market japan --format renames --output change.renames.json
stocklab serve --selector full --evidence change.evidence.json --renames change.renames.json --as-of 2025-12-31
```

> Use review_renames(). Which stocks entered or left the top three?
> Compare both entry costs. Separate measured outcomes, missed openings
> and pending prices. Did we gain history or improve forecast quality?

The demo has no annual model. Report the [coverage difference](renames.md)
and leave forecast accuracy unavailable. The separate review never
changes `pick_stocks` or the archived forecast book.

## Optional project instructions

Preview from the project where you want the rule. Add `--project PATH` to target another existing directory. Only `--apply` changes files.

```sh
stock-pick-lab setup --agent codex
stock-pick-lab setup --agent codex --apply
```

| Agent | Project file |
| --- | --- |
| `codex` or `cursor` | `AGENTS.md` |
| `claude` | `CLAUDE.md` |
| `gemini` | `GEMINI.md` |
| `copilot` | `.github/copilot-instructions.md` |

Setup appends a single marked paragraph to a UTF-8 file. Codex and Cursor share one paragraph. Setup can update the previous intact paragraph on explicit application. Repeating setup leaves the current version in place. Review the change and start a new session with project instructions enabled.

To use the packaged [skill](../skills/stock-pick-lab/) alone, preview and then install it. Choose `codex` for [`.agents/skills/`](https://developers.openai.com/codex/skills) or `claude` for [`.claude/skills/`](https://code.claude.com/docs/en/skills). Both commands work with the installed wheel. Neither registers the MCP connection.

```sh
stock-pick-lab setup --agent codex --skill
stock-pick-lab setup --agent codex --skill --apply
stock-pick-lab setup --agent codex --skill
```

After application, expect `verified: true` and an `unchanged` action on the last preview. Verification checks the project file. Use the [connection check](#3-check-the-connection) to confirm that your agent can call the tools.

Setup checks both rules and skills again before returning. If it detects a change during a preview or the saved file differs from the requested result, the command exits with code 2. Review the file and preview again before retrying. The installer refuses to overwrite a modified skill. For removal, use the same commands with `--undo`. Only apply the removal after reviewing its preview.

## Remove the integration

Preview removal, then apply it with the same agent and project. Undo preserves unrelated text and refuses to remove an edited or duplicated block. If it refuses, inspect the marked paragraph manually.

```sh
stock-pick-lab setup --agent codex --undo
stock-pick-lab setup --agent codex --undo --apply
```

If you copied the skill, remove that copy separately. To disconnect the tools, run `codex mcp remove stock-pick-lab` or `claude mcp remove stock-pick-lab --scope local` in the corresponding client project, or remove the server entry you added manually.
