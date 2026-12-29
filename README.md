# StockLab

**Free, open-source stock research for people and AI agents.** Screen a market, explain each pick and compare hypothetical trades with the full eligible group after costs. StockLab runs locally with Python 3.11+ and needs no broker connection.

[Get started](#open-your-first-dashboard) · [Connect an agent](docs/agents.md) · [Compare four markets](#compare-four-fictional-markets) · [Import prices](docs/data.md) · [Development features](#try-the-development-checkout) · [MIT license](LICENSE)

## ▶ Watch the picks move

Open [**the interactive market replay**](docs/replay.html) in your browser. From a development checkout, double-click **docs/replay.html**. On GitHub, use **Download raw file** and open the saved HTML. The replay runs offline without Python or a sign-in.

Follow 50 five-session windows. Pause at a close, drag back to an earlier date or switch markets without losing your place. Select **0.40%** to double the round-trip cost. Watch how the gap between the top three and the full pool changes.

In the fictional US replay the top three finished at **+13.97%** with 0.20% costs and **+6.93%** with 0.40% costs.

The same **96 simulated fills** produced 57 profitable trades at normal costs and 52 at doubled costs. The two lines use identical picks and dates. These fictional prices demonstrate the software. **Real-world stock-picking accuracy remains unverified.**

### Open your first dashboard

**[Get StockLab v0.2.0](https://github.com/DattaDhebe/stocklab/releases/tag/v0.2.0)** · [What's new and how to upgrade](docs/releases.md). To try it without Python, extract the offline ZIP and open `index.html`.

In a Python 3.11+ virtual environment, install StockLab and generate a dashboard with fictional US prices.

```sh
python -m pip install "https://github.com/DattaDhebe/stocklab/releases/download/v0.2.0/stock_pick_lab-0.2.0-py3-none-any.whl"
stocklab dashboard --demo us
```

Open **stocklab.html** in your browser. Switch to **Doubled costs** and check whether the picks still beat the eligible pool. Try `uk`, `india` or `japan` with a new output file. The [dashboard guide](docs/dashboard.md) shows how to use your own data and export charts. All example prices, results and forecasts are fictional.

[**Try the challenge in English →**](https://dattadhebe.github.io/stocklab/) · [**Probar el reto en español →**](https://dattadhebe.github.io/stocklab/es/)

Answer three questions about the same fictional market and download a result card. The challenge runs in your browser without an account.

## Compare four fictional markets

The US top three beat the eligible pool at both costs. The UK, Japanese and Indian top three trailed it, even though all four groups of picks beat their respective demo indexes. The eligible pool shows how much the ranking added beyond buying every qualifying stock.

In the [replay](docs/replay.html), select a country in **Top three minus the pool**. The bars update together as the timeline advances. A bar to the left of zero means the pool was ahead at that close.

<details>
<summary>See all eight results, profitable fills and drawdowns</summary>

Each simulation covers **50 five-session windows** from 15 January to 31 December 2025. Returns include the indicated round-trip cost. One basis point (bp) is 0.01%. Fills and maximum drawdown refer to the top three. The index follows the same simulated windows. The chart calculates differences before rounding.

<!-- demo-results:start -->

| Demo | Cost | Top three | Pool | Index | Profitable fills | Max drawdown |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| United States | 20 bp | +13.97% | +11.69% | −2.01% | 57 / 96 | 5.17% |
| United States | 40 bp | +6.93% | +4.79% | −11.35% | 52 / 96 | 6.36% |
| United Kingdom | 20 bp | +9.71% | +10.68% | −0.80% | 54 / 101 | 5.77% |
| United Kingdom | 40 bp | +2.59% | +3.49% | −10.25% | 49 / 101 | 7.08% |
| Japan | 20 bp | +10.29% | +11.42% | −1.17% | 59 / 98 | 4.97% |
| Japan | 40 bp | +3.33% | +4.39% | −10.58% | 55 / 98 | 6.29% |
| India | 20 bp | +6.74% | +10.38% | −1.63% | 55 / 93 | 5.08% |
| India | 40 bp | +0.33% | +3.76% | −11.01% | 48 / 93 | 6.28% |

<!-- demo-results:end -->

In the US example, the 95% Wilson interval for profitable fills is 49.37%–68.65% at normal costs and 44.23%–63.78% at doubled costs. Trades can share dates and issuers. Treat these intervals as descriptive. See the [calculation details](docs/dashboard.md).

</details>

### How it works

StockLab uses only information available at each decision. It locks the picks before grading them. Missing outcomes stay ungraded.

```mermaid
flowchart LR
    A("Check dates<br/>and prices") a@--> B("Rank eligible<br/>stocks")
    B b@--> C("Freeze<br/>the picks")
    C c@--> D("Replay entries<br/>and exits")
    D d@--> E("Compare after<br/>costs")
    a@{ animation: slow }
    b@{ animation: slow }
    c@{ animation: slow }
    d@{ animation: slow }
    classDef inputs fill:#13364a,color:#e7f7ff,stroke:#63b8eb
    classDef locked fill:#094f45,color:#e5fff5,stroke:#55dab2
    classDef outcome fill:#493425,color:#fff2dd,stroke:#ffbc70
    class A,B inputs
    class C locked
    class D,E outcome
```

[Connect an agent](docs/agents.md) · [Compare stock picks](docs/picks.md) · [Import prices](docs/data.md) · [Dated evidence](docs/evidence.md) · [Screening rules](docs/method.md) · [Compare strategies](docs/economics.md) · [MIT license](LICENSE)

### Try the development checkout

These features require the **0.3.0.dev0 source checkout**. The [v0.2.0 wheel](docs/releases.md) and the default branch may expose different commands. Keep earlier studies with their original installation.

| Question | What to inspect |
| --- | --- |
| [What changes when the last swing signals have time to finish?](docs/hold_review.md#compare-exit-windows) | Keep the joint history, then include the remaining signals with 15 sessions of follow-up. Check the two halves of the rolling evidence separately. |
| [Would selling after five closes have helped?](docs/hold_review.md) | Compare 15- and 90-session positions. Check which exit requests filled at a later opening and how much cash remained for subsequent offers. |
| [Does a repeat appearance change the pick?](docs/qualification_history.md) | Compare four rules using the issuer’s previous 90 sessions, including earlier opportunities the strategy passed over. |
| [Which pick gets the cash?](docs/cash_reservations.md) | Compare ten ways to fund competing signals. Carry holdings, pause new offers or restart at the cutoff. |
| [Can a restored portfolio fund another purchase?](docs/portfolio_risk.md) | Reconcile purchase receipts with remaining holdings and closed sales. Check both the saved exposure ceiling and the current limit. |
| [Will the next forecast fit?](docs/forecast_capacity.md) | Include retained metadata and temporary workspace. Check when a later outcome could run out of storage. |

#### Follow a fifth-close decision

```mermaid
flowchart TD
    A["Position still open at close 5"] start@--> B{"Usable price and no pending exit?"}
    B -->|No| C["Keep the existing protection"]
    B -->|Yes| D{"Does the rule request a sale?"}
    D -->|No| C
    D request@-->|Yes| E["Check the next opening and protective levels"]
    E -->|Blocked| F["Keep protection and retry if still open"]
    E filled@-->|Filled| G["Book proceeds after costs"]
    E -->|Missing evidence| H["Leave the outcome unknown"]
    start@{ animation: slow }
    request@{ animation: slow }
    filled@{ animation: slow }
```

Use a fresh output directory and a separate Python 3.11+ virtual environment. Run this in PowerShell from the development checkout.

```powershell
python -m pip install ".[mcp]"
$d = stocklab demo --market us --format slot-replay --output practice-orders | ConvertFrom-Json
$options = @(
  "--evidence", $d.evidence, "--selector", "full", "--as-of", $d.as_of,
  "--book", $d.book, "--study-id", $d.study_id,
  "--two-stage-cash", "--cash-from", $d.first_signal, "--release-before", "2025-12-25",
  "--cash-reservations", "--qualification-history", "--hold-review"
)
$review = stocklab replay-horizons @options --funded-horizons --order-dashboard practice-orders/orders.html --hold-summary | ConvertFrom-Json
$review.control_count
$review.periods.released.swing.normal | Format-List proposals, before_review, reviews, unsupported, unknown
$review.funded.restart.swing.costs.normal.accounts.ordinary
```

Open **practice-orders/orders.html** and find **Released → Swing → Normal costs**. Of 33 proposed orders, nine received no allocation and one went unfilled. The other **23 reached the fifth close**. One lacked a complete pair of outcomes. All 23 lacked enough training history for a model decision.

The replay also checks 16 original account ledgers. All six fictional signal dates precede the cutoff, so the restarted account has no new signals. Its unavailable return stays unknown. Use the same inputs with `stocklab serve --horizon-replay @options` through your [MCP client](docs/agents.md#review-cash-forecasts).

<details>
<summary>Explore the other benchmark questions and examples</summary>

**Could a forecast get seven of eight answers right and miss the only winner?** [Run the fictional benchmark](docs/benchmarks.md) to see how that happens. Compare direction and profit calls with a simple rule, then check the funded account against its index. Use `stocklab replay-horizons` with `--benchmark-summary` or ask a connected agent for `review_benchmarks()`.

**Did the model put winners near the top?** In that example, the profit score ranked the winner above six of seven losing or flat sales. Only one date had both outcomes to compare. [Read the ranking charts](docs/benchmarks.md#did-higher-scores-find-winners) to see why the cutoff, the ranking and the money earned tell different stories.

**What changed when the study included five more dates?** In the fictional US replay, ten extra offers produced just one more sale. It cost the account $3.40 at normal fees. [Reproduce the comparison](docs/benchmarks.md#what-did-the-extra-dates-add) and open **Account by calendar year** to see how closed sales and open positions affected the balance.

**What if a stock drops through its stop during the day?** [Replay two fictional accounts](docs/benchmarks.md#what-if-stops-fill-at-the-session-low). Both use the opening price for gaps. See how worse intraday fills change the cash available for later purchases and the size of the drawdown.

**Did the model pick better stocks or just skip bad dates?** Run `stocklab demo --format date-controls --market us --output timing-demo` and open **timing-demo/dates.html**. In this [scripted example](docs/benchmarks.md#did-the-filter-pick-better-stocks), skipping two dates reduced losses. Filtering stocks on the remaining dates cost another $331.31. Compare schedules with the same number of dates per quarter.

**Was the news already priced in at the open?** [Compare the stock and its benchmark](docs/reactions.md#compare-the-first-open-with-the-previous-close) from the same opening. This offline dashboard shows how the result changes when the clock starts at publication or when the report became available.

```sh
stocklab demo --market uk --format evidence --output news.json
stocklab review-reactions --evidence news.json --as-of 2025-12-31 --reaction-dashboard openings.html
```

Open **openings.html**. In this fictional UK example the median first-session excess return from the open changes from +0.44 percentage points on the publication clock to −0.86 on the availability clock. Each clock covers 16 events across eight issuers and just two opening dates. Neither figure measures trading profits.

**Could missing sales change the conclusion?** [Check the range of possible results](docs/benchmarks.md#could-missing-sales-change-the-conclusion). Compare the observed win rate with the range if unresolved sales went either way. See how many positive calls could be correct and whether the model could slip behind its prior forecast.

**Can a more accurate cash forecast lead to worse picks?** The order dashboard puts forecast error beside the cash earned by the stocks each method kept. Compare 15 and 90 sessions, earlier and later dates, and normal and doubled costs. The [two-stage walkthrough](docs/two_stage_cash.md) separates the chance of buying from the cash earned after buying. The [participation study](docs/participation_cash.md) tests whether a broad market advance changes the result.

**Would a better ranking change the first pick?** [Compare three fictional stocks](docs/two_stage_cash.md#when-a-better-ranking-keeps-the-same-leader). The dashboard shows how often each model had several candidates with positive forecasts at both costs, which winners it missed and how missing results could change the comparison.

**Was the top pick too optimistic?** Imagine forecasts of $6 and $2 for two orders that actually earned $0 and $8. The average forecast was exactly right, yet the model overstated its first choice by $6. [Check the first choice against the pool](docs/two_stage_cash.md#did-the-first-choice-beat-the-pool) under both fee schedules. The dashboard keeps refused orders and unresolved sales visible.

**Which pick gets the cash?** A swing position can leave too little cash for a longer holding. [Compare ten ways to choose between them](docs/cash_reservations.md). Carry positions across a cutoff, pause new offers or start again. See how often picks change, how many orders fill and how returns compare over the same dates.

To inspect the eight cash forecast cases, reuse the PowerShell options above.

```powershell
$brief = stocklab replay-horizons @options --cash-summary | ConvertFrom-Json
$brief.cases | Format-Table horizon, period, cost, scored, missing_forecast, passed
$brief.swing.ordering.released | Format-List mature_dates, unscored_dates, mixed_dates
$brief.swing.ordering.released.common_errors.normal
```

Under **Cash forecast errors**, check whether a model [estimated the daily average better or distinguished stocks better](docs/two_stage_cash.md#where-did-the-forecast-improve).

Other development guides cover [forecasts frozen at the start of the year](docs/release_review.md), [recovering damaged observations](docs/recovery.md), [how price ties affect trends and stops](docs/horizons.md#when-displayed-prices-tie) and [quote windows during clock changes](docs/quotes.md).

</details>

### Ask an agent

Try this with the [fictional forecast example](docs/picks.md).

> Which stocks changed direction since the previous forecast? Show me what changed in the latest filings and news. For each eligible rise signal, explain the entry range, stop and target. What if the stock opens too high, gaps through the stop or cannot be sold? How did earlier calls perform after costs?

To see which names made the original shortlist, ask for `pick_stocks(call_filter="added")` or `pick_stocks(call_filter="removed")`. Then [trace simulated purchases back to those forecasts](docs/sales.md#trace-a-purchase-to-the-original-forecast) and check which results have enough evidence to count.

To investigate a sharp price rise, compare the usual list with `pick_stocks(limit_extension=True)`. The [daily price ceiling](docs/picks.md#check-how-far-the-price-has-risen) shows which stocks moved more than three average true ranges above their recent mean.

One worked example shows a stock that **rose as predicted and still lost money**. Ask the agent for `pick_stocks(prior_accuracy="correct", prior_result="loss")` on the [December 29 practice snapshot](docs/picks.md#learn-from-previous-calls) to inspect the simulated exit and costs.

Another [fictional example](docs/profit.md#try-a-disagreement) shows a profit forecast rising while a price forecast falls. Use `pick_stocks(profit_filter="kept")` to see which original picks survived a fixed rule. Compare both accounts through the last shared close to see whether the filter helped.

StockLab reads local files. Use one exchange at a time to keep dates, quote units and costs consistent. The Python CLI works offline after installation. The [Model Context Protocol server](docs/agents.md) offers ten read-only tools by default. You can also enable [five-session forecast reviews](docs/forecasts.md#trace-a-frozen-pick), disclosure and simulated sale reviews, minute replay and historical forecast replay separately.

Try asking the agent to look for **contradictory signals** before summarizing a pick.

> Among stocks with a rise signal, which ones have fading RSI? Did a company report or a change in the earlier forecast explain the disagreement? Show what happens to the stop and target if costs double. Include rejected stocks and explain when the evidence is too weak to make a call.

## Research guides

<details>
<summary>Screening, reports and issuer history</summary>

| Research question | Start here |
| --- | --- |
| Did broad market participation help? | [Compare forecast error with actual selection changes](docs/participation_cash.md#compare-the-decisions). Check both costs in the offline dashboard or ask an agent for the eight historical comparisons. |
| Did a corrected headline change the pick? | [Replay a local RSS or Atom feed](docs/news_feeds.md). Compare the original score with the next decision after a correction. |
| Is the market broad or concentrated? | Check [market breadth](docs/agents.md), benchmark strength and [issuer exposure](docs/exposure.md) across currencies. |
| Why did a pick change? | Compare [two decision dates](docs/picks.md), including rejected stocks, conflicting evidence and missing forecasts. |
| Is a corporate action coming up? | [Review the next session](docs/picks.md#check-the-next-session) for announced dividends, splits, missing records and expired reviews. |
| Did a ticker change hide a stock? | [Replay both histories](docs/renames.md) and see which names entered or left the top three across four fictional markets. |
| Can I keep a stock in view while narrowing a list? | [Open the pick dashboard](docs/picks.md#keep-a-stock-in-view). Check the original rank, what changed, the budget and the distance from entry to the stop and target. |
| Did a move happen before the news reached us? | [Review filings and headlines](docs/reactions.md) by publication and availability. Check for [later news inside the same window](docs/reactions.md#look-for-another-report-before-the-last-close) and see how much one issuer influenced the result. |
| Would yesterday's market have changed the picks? | [Replay two indexes and market breadth](docs/market_filter.md). See which proposals were blocked and how that changed cash after costs. |
| Are more stocks clearing short-term averages than long-term averages? | [Chart participation at the previous close](docs/breadth_gap.md) and test whether it helped forecasts of price rises and profits. |
| Why did a price almost halve overnight? | [Replay a bonus issue](docs/slot_study.md#when-the-share-count-changes). Compare the quoted price with the value of the changed share count and see why the sale remains unresolved. |
| Do related stocks improve a forecast? | [Test market and peer momentum](docs/horizons.md#test-market-and-peer-momentum) using previous closes. Compare later errors and changes in portfolio results against the original selections. |
| Did momentum improve the forecast? | Filter [picks by RSI change](docs/picks.md#compare-rsi-at-two-decisions) and [test the extra input](docs/rsi.md) on the same historical sales and cash accounts. |

</details>

<details>
<summary>Portfolio exposure, position size and cash</summary>

| Research question | Start here |
| --- | --- |
| Does order size change the best pick? | [Compare two rankings on the same stocks](docs/paired_orders.md) in the development version. Open the dashboard to see changes in membership, costs and sale coverage. |
| Can the portfolio add another stock in this sector? | Check the [dated sector classification](docs/evidence.md#update-a-sector-classification) and the [shared portfolio limits](docs/economics.md). |
| Why did a rebound leave new entries suspended? | [Replay the account at three prices](docs/portfolio_risk.md). Compare two sources, the first loss limit reached and the remaining cash for a proposed entry. |
| Can I measure a decline without an opening balance? | [Trace a drawdown from a recorded peak](docs/portfolio_risk.md#when-the-opening-balance-is-unknown). See why daily loss and new position sizing stay unavailable. |
| How many shares fit after protecting existing holdings? | [Compare two price reports](docs/portfolio_risk.md#size-a-new-position). See which risk limit rules out the next whole lot in four fictional markets. |
| How long does a proposed size stay valid? | [Find the first expiring quote or review](docs/portfolio_risk.md#when-a-proposal-expires). See why an older price for an existing holding can rule out a new position. |
| Does a new stock move with one I already hold? | [Check each holding](docs/portfolio_risk.md#compare-a-proposal-with-each-holding) over 20 prior returns and see how an absolute correlation limit affects a paper position. |
| Should an expensive stock take a shortlist slot? | [Compare three shortlists](docs/slot_study.md) against the same cash and risk limits. See which lower ranks actually reached a simulated sale. |
| Why did higher costs change the winning shortlist? | [Compare six paper accounts at one close](docs/slot_study.md#why-higher-costs-can-change-the-winner). Separate fees and slippage from changes in purchases, share counts and exits. |
| Would the same picks still cover higher costs? | [Test a stricter entry rule](docs/slot_study.md#would-these-picks-cover-higher-costs). See what happens when you keep the original names, screen again or change their order. |
| Did two strategies count the same holding twice? | [Check historical outcomes across strategies](docs/outcome_links.md). See overlap, unresolved identities and when each outcome entered training. |
| Why did the account stay in cash? | [Open the order dashboard](docs/order_review.md). Follow signals through sizing, fees and fills. Compare original returns with a correction learned from earlier sales. |
| What did the whole shortlist earn? | [Compare cash per pick](docs/confirmation.md#what-did-each-pick-earn) at normal and doubled costs, including skipped picks and unfilled orders. |
| Which picks fit my budget? | [Compare whole lots before filling the shortlist](docs/picks.md#check-which-picks-fit-a-budget). See why the second stock can take the first slot. |
| Would fees erase a gain on a smaller order? | [Test a proposed share count](docs/order_size.md) at two decisions. Separate the effect of higher costs from changes in order size or selection. |
| Would a second opinion have helped the portfolio? | [Compare two accounts with shared cash](docs/confirmation.md). Follow skipped purchases, later opportunities and closing drawdown across 15 and 90 sessions. |

</details>

<details>
<summary>Entry, exits, missing prices and intraday evidence</summary>

| Research question | Start here |
| --- | --- |
| Could missing sales change the conclusion? | [Check the range of possible net wins](docs/paired_orders.md#could-missing-sales-change-the-answer) and the cash needed to turn a loss into a gain. |
| Did a higher sale price cover costs? | [Review simulated sales](docs/sales.md) after fees. Compare the result with settled income and reconcile previous receipts. |
| Was that winning paper trade ever approved? | [Trace a release across receipts](docs/sale_chain.md#trace-a-release-across-receipts) and see how it changes the sample behind the win rate. |
| Can I trust a reported sale? | [Match positions, executions and signed returns](docs/sale_chain.md). Keep disputed and missing receipts visible. |
| Would an earlier exit have helped? | [Compare three swing exits](docs/profit_review.md) at normal and doubled costs. See losses avoided, gains missed and openings that could not be filled. |
| Could a gap change which stock was selected? | [Follow the reservation timeline](docs/signal_budget.md). Check when cash becomes available and why an opening gap can prevent a fill. |
| What if I refuse to pay more than the previous close? | [Compare opening prices](docs/opening_cap.md) after slippage. Trace each skipped purchase, later replacement and change in profit at normal and doubled costs. |
| Would the targets have held up? | [Replay the original ranked stocks](docs/horizons.md#replay-the-original-ranked-stocks) through gaps, blocked sales and price corrections. Compare net wins and benchmark returns under normal and doubled costs. |
| Did a later gap hide losing trades? | [Check sales before missing prices](docs/recovery.md). Separate the effect of counting previously excluded sales from learning from them. |
| Would a stop still trigger after a trend signal expired? | [Check two fresh quotes and the prior trading session](docs/quotes.md#audit-protection-on-an-existing-paper-holding). See which evidence still supports a simulated exit. |
| Could the position have been filled? | Check [lot sizes, limits and costs](docs/economics.md), [issuer notices](docs/notices.md) and unresolved exits. |
| Does the stop look unusually wide? | [Compare the stop with recent volatility](docs/stops.md) and test whether this measurement helped on later sales. |
| Did the stock sell higher and still lose money? | [Inspect a past sale](docs/picks.md#check-the-last-sale) and grade the sale-price and profit forecasts separately. |
| Did the recorded intraday setup exist at the time? | [Rebuild the signal](docs/intraday.md) from one-minute evidence and check its pattern, stop and target. |
| Why was a stock skipped intraday? | [Replay the full shortlist](docs/minute_replay.md) through a delay, thin volume, failed liquidation and cost checks. Compare technical and turnover rankings. |

</details>

<details>
<summary>Forecast records, calibration and performance</summary>

| Research question | Start here |
| --- | --- |
| Can a list contain a winner every day and still lose money? | [Compare two top-three rankings with a uniform draw](docs/rank_review.md). See the cost of each slot and how missing prices affect the result. |
| Did a new model beat the old model's actual picks? | [Open an archived ranking comparison](docs/ranking.md) in the development version. Compare the first pick, top three and eligible pool after fees. |
| How often did forecasts that looked profitable actually earn money? | [Open the probability trial dashboard](docs/validation.md#try-a-fictional-trial) in the development version. Check break-even probabilities, actual wins and returns on the same fills at doubled fees. |
| Will a forecast study fit? | [Estimate peak storage](docs/forecast_capacity.md), including retained metadata and temporary capture space. [Compress complete forecasts](docs/forecasts.md#store-complete-forecasts-in-less-space) and measure actual disk savings. |
| Did the model learn from the same price move twice? | [Space the training observations](docs/training_spacing.md) while scoring every original pick. Compare forecast errors, delayed learning and after-cost results. |
| Should recent sales matter more? | [Test equal and declining date weights](docs/recency.md) on the same forecasts. Compare probability errors, after-cost returns and drawdowns. |
| Were the winning picks saved before the market opened? | [Check capture times](docs/archive.md#when-were-the-picks-saved) and compare net wins for early, late and unknown records at both costs. |
| Did one stock or quarter drive the result? | [Replay the account without it](docs/account_dependence.md). See how many picks repeat across settings and how the remaining positions change. |
| Did a better forecast earn more after costs? | [Compare three return estimates](docs/stop_correction.md) on the same sales, then check the effect on cash and drawdown. |
| Did earlier positive calls help? | [Compare forecasts](docs/feedback_review.md), [see which winners passed or were missed](docs/positive_feedback.md#which-profitable-offers-passed) and trace purchases through [shared accounts](docs/funded_matches.md). |
| What could I have known at year-end? | [Separate forecast windows](docs/release_review.md) that ended in time, compare the errors and replay the earlier account. Set a [daily history availability time](docs/evidence.md) for each session if needed. |
| Did a higher accuracy hide missed rises? | [Read both sides of the forecast](docs/shortlist.md#check-both-classes). [Test a probability correction](docs/forecast_deviation.md) on the same sales, then check the effect of changing purchases. |
| Does the outlook change with the holding period? | Compare recorded [15- and 90-session forecasts](docs/horizons.md) for the same ranked stocks. Check what changed since the last forecast. |
| Do repeat picks inflate accuracy? | [Compare first forecasts with all offers](docs/horizons.md#check-whether-repeat-picks-matter) and test each model against always predicting no gain on the same sales. |
| Did a model improve on the stocks it picked? | [Check prediction errors and selected sales](docs/horizons.md#check-the-stocks-each-model-kept). Compare the probability of a gain with the share of profitable sales, then check fees and drawdown. |
| Why did the model keep fewer stocks? | [Compare the same offers with the correction frozen on January 1](docs/horizons.md#why-did-the-selection-rate-change). See what changed as new results arrived. |
| Can the agent learn from past misses? | [Compare forecasts on later sales](docs/horizons.md#learn-from-earlier-forecast-errors). Check whether two adjustments reduced errors, which stocks they added or removed and how those stocks performed after costs. |
| Does the calendar cover this pick? | Check the [next local opening](docs/forecasts.md#check-calendar-coverage) and how many dates the 5-, 15- and 90-session forecasts still need. |
| Is today's forecast still due? | Check the [recording deadline](docs/forecasts.md#check-the-next-deadline), next usable decision and dates when past calls can be evaluated. |
| Did the model add value? | Audit [original predictions](docs/forecasts.md) against simple controls. Compare [profitable fills](docs/shortlist.md) separately from correct price calls. |
| Did one stock drive the win rate? | [Trace repeat picks](docs/forecasts.md#count-repeat-picks) and see how results change when you leave out each issuer. |
| Did a late correction change the score? | Compare [prices available on the due date](docs/study.md#compare-prices-at-two-cutoffs) with the final historical review. |
| How did a saved screen perform? | [Check one decision](docs/snapshots.md#compare-one-economic-screen) against its original pool and benchmark, including missing data and doubled costs. Try [agent prompts in four languages](docs/agents.md#ask-in-your-language). |
| Would a profit filter help? | [Compare the original picks and two filters](docs/profit.md#test-profit-and-sale-price-together) at normal and doubled costs. Separate changes in the mix of winners from improvements in prediction. |
| Did a revised model help the portfolio? | [Replay a previous forecast book](docs/stops.md#compare-against-recorded-forecasts) and trace the gain or shortfall to changed holdings, sizes and costs. |

</details>

## Try a fictional market

Use Python 3.11 or newer in a virtual environment. The short command `stocklab` and the original `stock-pick-lab` command run the same toolkit. Existing MCP settings and Python imports continue to work.

```sh
git clone --branch v0.2.0 --depth 1 https://github.com/DattaDhebe/stocklab.git
cd stocklab
python -m pip install ".[mcp]"
stocklab demo --market us --output demo.csv
stocklab overview --data demo.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US
stocklab screen --data demo.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US --limit 3
stocklab pick-stocks --data demo.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US --basis technical --direction rise --compare-sessions 5 --limit 2
stocklab analyze --ticker XNAS:ALPHA --data demo.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US
stocklab backtest --data demo.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US --limit 3 --horizon 5 --cost-bps 20
```

For the CLI alone, install with `python -m pip install .`. Windows installations include time zone data. Analysis commands return JSON. The demo generates eight fictional stocks, one benchmark and 450 weekdays. The example screen above has four eligible and four excluded listings. The replay has 50 complete five-session windows. These numbers help you verify the installation. All prices in the demo are synthetic.

## Replay a decision with dated evidence

Try a second example with issuer identities, local session times, a shortened session, reviewed action coverage, financial statements and scored news. The `full` selector checks 253 sessions before ranking. No provider key is needed.

```sh
stock-pick-lab demo --market uk --format evidence --output uk.evidence.json
stock-pick-lab data-health --evidence uk.evidence.json --as-of 2025-12-31 --selector full
stock-pick-lab screen --evidence uk.evidence.json --as-of 2025-12-31 --selector full --limit 3
stock-pick-lab pick-stocks --evidence uk.evidence.json --as-of 2025-12-31 --selector full --direction fall
stock-pick-lab analyze --evidence uk.evidence.json --as-of 2025-12-31 --selector full --ticker XLON:ALPHA
stock-pick-lab compare-strategies --evidence uk.evidence.json --as-of 2025-12-31 --selector full
```

Start with the decision time and missing sessions. Read `normal.top_3` alongside the eligible pool, cash, trend, fixed random and benchmark comparisons. Inspect `doubled` for sensitivity to costs. Only `shared_cash` enforces one account budget. The [five-session method](docs/economics.md) explains why a trade can stay unresolved.

When new prices arrive, [extend the local history](docs/collection.md) with a complete or incremental export. Inspect missing sessions, issuer conflicts and newly received corrections before using the next screen. An identical retry adds zero rows.

To see how an announcement could change a decision, [compare two issuer notice timings](docs/notices.md). The example follows the same stock through a skipped entry and an early exit. Check `decision_coverage` for missing inputs that could have changed earlier watchlists.

Use [itemized transaction charges](docs/charges.md) for per-fill minimums, same-session stop sales, currency rounding and taxes on commissions. To check how much of a hypothetical portfolio belongs to the same issuer across exchanges, run the [exposure example](docs/exposure.md) with dated issuer links and foreign exchange rates. It values the supplied positions at a common cutoff and withholds totals when required evidence is missing.

## Choose a market

| Example | Demo option | Listing | Benchmark |
| --- | --- | --- | --- |
| United States | `--market us` | `XNAS:ALPHA` | `INDEX:DEMO_US` |
| United Kingdom | `--market uk` | `XLON:ALPHA` | `INDEX:DEMO_UK` |
| Japan | `--market japan` | `XTKS:ALPHA` | `INDEX:DEMO_JP` |
| India | `--market india` | `NSE:ALPHA` | `INDEX:NIFTY50` |

Bring your own exchange code and authorized data using the [CSV guide](docs/data.md). It covers single-symbol exports, multi-exchange files and Indian UDiFF bhavcopies. The default screen needs 200 sessions. If multiple exchanges are present, choose one with `--exchange`. Use a consistent currency and price basis within that venue. For actual local calendars, quote conversions, limits, actions or receipt times, provide a [dated evidence file](docs/evidence.md).

## Connect Codex, Claude Code or another MCP client

Follow the [connection instructions](docs/agents.md) to register the local server. The client launches the command below using absolute executable and file paths.

```sh
stock-pick-lab serve --data demo.csv --exchange XNAS --as-of 2025-12-31 --benchmark INDEX:DEMO_US
```

| Agent tool | What it returns |
| --- | --- |
| `market_overview` | Data cutoff, exchange, coverage and breadth above the 50- and 200-session averages |
| `screen_stocks` | Ranked watchlist, component scores and reasons for exclusion |
| `pick_stocks` | Current and previous direction, report updates, forecast history, conditional entry, stop, target and six scenarios |
| `analyze_stock` | Trend, momentum, volatility, volume, benchmark strength and hypothetical risk levels |
| `backtest_picks` | After-cost hit rate, sample size, drawdown, uncertainty and comparisons with the eligible pool and benchmark |
| `data_health` | Coverage, missing sessions, provenance and unresolved observations |
| `explain_rejection` | Listing-level requirements, measured features and reasons |
| `paper_plan` | Conditional size, stop, loss budget and exit assumptions |
| `compare_strategies` | Top one and three, controls, separate shared-capital simulation and doubled costs |
| `evaluate_forward` | Timing, daily receipts and results of a saved screen configured with `serve --snapshot` |
| `review_holding_exits` | Requested and completed sales, annual training support and matched account returns with `--hold-review` |
| `review_qualification_history` | Changed first choices, prior eligibility and interrupted comparisons with `--qualification-history` |
| `review_cash_reservations` | Competing offers, shared capital and exposure over time with `--cash-reservations` |
| `audit_forward` | [Check missing or damaged daily reports](docs/snapshots.md#find-gaps-before-scoring) in a separate read-only session with `audit-forward --serve` |

The agent can query only the snapshot chosen at startup. Its tools cannot submit orders or change the source files. Tool output may be sent to the client's model provider. Check your data permissions first.

For reusable instructions, install the [agent skill](skills/stock-pick-lab/SKILL.md) or preview a project rule with `stock-pick-lab setup --agent codex`. Add `--apply` to write the rule. See [setup and undo](docs/agents.md#optional-project-instructions) for other clients.

## Check whether the ranking helped

1. Review the [screening rules](docs/method.md). A relative rank is meaningful only within the eligible group. An empty watchlist is a valid result.
2. Compare the picks with all eligible stocks at the same dates, then repeat with higher costs. Look at unresolved outcomes and spare cash alongside hit rate. See [how to read a replay](docs/replay.md).
3. [Save a dated screen](docs/snapshots.md) before the next session. Evaluate it later with additional observations. [Audit multiple captures](docs/archive.md) without dropping missing or unfilled selections.
4. For a prospective comparison, [freeze the schedule](docs/study.md) before the first signal. The optional witness verifier checks signed registration and capture receipts. It also compares funded exposure, drawdown and controls over exactly the scheduled dates.
5. [Record an external model's forecasts](docs/forecasts.md) before the next open. The offline example shows how to compare [fifth-close direction and net profit](docs/shortlist.md). A correct prediction of a loss can raise classification accuracy while contributing no profitable picks.
6. Review [probability calibration](docs/validation.md), [price direction](docs/direction.md) and [within-date rankings](docs/ranking.md) separately. A win means a completed fill earned a strictly positive return after costs. An 80% win rate is a research question. No hit rate is promised or verified.

This is a research tool. It has no bundled live feeds, certified exchange calendars, automatic FX, approved forecasting model or broker connection. The evidence reader handles documented splits and cash dividends. Check local rules, fees and data rights before interpreting any result.

**Keep inputs stable while saving.** StockLab rechecks the [evidence and forecast files](docs/evidence.md#keep-inputs-available-while-saving) when it saves a study, snapshot or forecast. If a write stops, preserve the files and any pending marker. [Check the forecast book](docs/forecasts.md) before retrying. For a later session, load the updated history from a new file.

**Keep the original build with your study.** Economic records now identify the calculation code used to create them. Use [verify-release](docs/snapshots.md#keep-a-replayable-build) to check a retained wheel before replay. Older unpinned studies require their original software.

## Develop

[Help a first-time user troubleshoot overlapping CSV files](https://github.com/DattaDhebe/stocklab/issues/2) · [Project roadmap](https://github.com/DattaDhebe/DattaDhebe/blob/main/ROADMAP.md)

```sh
python -m pip install ".[mcp,witness]"
python -B -m tools.run_tests --jobs 4 --strict
python -m tools.readme_charts --check
```

The chart check rebuilds the animated replay data and results table from the four fictional CSV demos in memory. Run `python -m tools.readme_charts --write` to refresh them and review any changes to the accompanying text.

Run from the repository root with Node.js available for browser checks.
The runner keeps each module's fixtures together and checks every test
identifier against discovery. Strict mode also fails on skips. For a
serial run with individual test names, use
`python -m unittest discover -s tests -t . -v`.

Keep local prices and account information out of contributions. Include a small fictional example and a regression test for each change to a calculation. Document any change to the screening or replay rules.

Created by [Datta Dhebe](https://github.com/DattaDhebe). Released under the [MIT license](LICENSE).

**Sponsor StockLab** · [Monthly](https://github.com/sponsors/DattaDhebe) · [One-time](https://github.com/sponsors/DattaDhebe?frequency=one-time) · [Brave Rewards (BAT)](https://github.com/DattaDhebe#brave-rewards)
