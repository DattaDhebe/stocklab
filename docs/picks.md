# Compare stock picks across two decisions

Use `pick_stocks` to answer three questions together. What does the evidence suggest today? What changed since the previous decision? How did earlier predictions for this issuer perform?

The tool runs locally against one snapshot. It reads supplied prices, reviewed filings, scored news and optional [recorded forecasts](forecasts.md). It cannot download fresh reports, infer a probability from a rank, train a model or place an order.

Before returning picks, StockLab checks both selections again using the
loaded snapshot. If the visible inputs, decision times, applicable
forecast calendar or rankings changed during the calculation, it stops.
To use a newer report, load an updated snapshot and rerun the comparison.
Each decision still uses only information available by its own cutoff.

## Check how far the price has risen

Use the optional daily ceiling to inspect a rally before assigning paper
research slots. Run these commands in a fresh directory.

```sh
stocklab demo --market us --output prices.csv
stocklab pick-stocks --data prices.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US
stocklab pick-stocks --data prices.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US --limit-extension --affordable-first --pick-dashboard limits.stocklab.html
```

The second screen keeps only WATCH listings whose decision close is at
or below the **mean of the previous 20 closes plus three times ATR14**.
The mean excludes the decision day. ATR14 averages 14 true ranges through
that day, including overnight gaps. Each comparison uses prices adjusted
with information available at its own cutoff.

With a prior mean of 100 and an average true range of 1, a close of 103
passes. A higher close fails at the same inputs. StockLab compares exact
decimal ticks before rounding. Use `current.extension.within_limit` and
`previous.extension` for the decisions. The displayed `maximum_close`
rounds down when necessary.

In MCP or Python, pass `limit_extension=True`. The `extension_checks`
summary counts matching names before entry coverage, affordability and
the display limit. It includes up to five exclusions with explanations.
An explicitly requested ticker can also be unavailable or fail the WATCH
screen. Full-universe direction counts and earlier forecast records stay
unchanged. This optional rule has no established performance benefit.

## Check the next session

An upcoming dividend can change the terms of a simulated entry even
when the price trend is unchanged. Try this example in an empty folder.
It uses fictional prices and exchange sessions.

```sh
stocklab demo --format entry-review --market india --output actions.json
stocklab pick-stocks --evidence actions.json --as-of 2025-12-30 --affordable-first --pick-dashboard actions.stocklab.html
stocklab pick-stocks --evidence actions.json --as-of 2025-12-30 --affordable-first --require-entry-review
```

Open `actions.stocklab.html` to compare the previous and current reviews.
The first screen has four matches. Adding the filter leaves one.

| Fictional listing | What changed or was missing on December 30 | Filter result |
| --- | --- | --- |
| `NSE:ALPHA` | The reviewed inventory covers December 31 | Covered |
| `NSE:SPL_WAVE` | A dividend with a December 31 ex-date was known at the cutoff | Blocked |
| `NSE:SPL_FLAT` | The review expired at the decision time | Unavailable |
| `NSE:SPL_THIN` | No review was supplied | Unavailable |

For `NSE:ALPHA`, the dashboard shows a quote window from 03:55 UTC
to just before 09:45 UTC. The evidence lasts until 10:00 UTC.
Those extra 15 minutes cannot support a new paper entry. If the
evidence instead expires at 03:55 UTC, the opening instant is already
too late. The check returns `no_quote_window` and the strict shortlist
is empty. See [dated quote hours](evidence.md#set-the-quote-hours-for-an-individual-session).

Try `--market us`, `uk` or `japan` in a fresh file to compare local clocks
and lot sizes. The watchlist can differ across venues.

The default screen shows the check alongside each signal. With
`--require-entry-review` or MCP `require_entry_review=true`, only covered
matches proceed to the affordability check and display limit. A new
review can invalidate a saved shortlist slot. `entry_checks` counts all
matches after the other filters, gives the reasons for missing coverage
and shows up to five examples. The original direction counts still cover
the full universe. CSV inputs have no dated review and cannot use this filter.

Read `previous.entry_review` and `current.entry_review` at their own
decision times. A covered status checks the [supplied inventory](evidence.md#review-upcoming-corporate-actions)
only. It says nothing about gains, liquidity or execution. An announcement
can still arrive later. Recheck at each [paper proposal](portfolio_risk.md#check-action-coverage-before-sizing).

## Check which picks fit a budget

Try a one-slot shortlist using the fictional US forecast book. Run
this after [installation](../README.md) in an empty directory.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = lab("demo", "--format", "horizon-replay", "--market", "us",
           "--compress", "--output", "budget-demo")
args = ["--evidence", demo["evidence"], "--as-of", demo["last_signal"],
        "--book", demo["book"], "--study-id", demo["study_id"],
        "--selector", "full", "--basis", "technical", "--direction", "rise",
        "--limit", "1", "--affordable-first"]
for cash in (1200, 1700, 10000):
    result = lab("pick-stocks", *args, "--capital", str(cash))
    review = result["affordability"]
    print(cash, "slots assigned", review["selected"])
    for row in review["reviews"]:
        print(row["original_rank"], row["ticker"], row["quantity"],
              row["net_at_target"], row["slot"], row["reason"])
```

The example limits each position to 10% of the starting budget. Stop
risk, liquidity, local lot sizes and fees can reduce the quantity further.

| Budget in USD | First candidate at 250.29 | Second candidate at 143.39 | Slot awarded to |
| ---: | ---: | ---: | --- |
| 1,200 | 0 shares | 0 shares | Neither |
| 1,700 | 0 shares | 1 share | Second candidate |
| 10,000 | 3 shares | 6 shares | First candidate |

The optional `--affordable-first` flag reviews every filtered match in
the original order. Only rising `WATCH` entries qualify for this long
scenario. A candidate needs at least one whole lot and a strictly positive
result at the illustrative target after normal costs. Where charges
differ by sale timing, both timings must pass. A supplied `--order-size`
must fit the lot and size limits. The budget uses local currency. Prices
use the venue's quote units.

If eligible candidates outnumber slots, feasible ones take priority.
With no contest or no feasible alternatives, the original display remains
available for diagnosis. **Check `slot` before counting a selection.**
`original_rank` is the position after the user's filters. The recorded
forecast and model rank stay intact. The review shows the first 50 rows
and counts every reason. Each displayed match carries its own review.

The reference close and a hypothetical sale at the target cannot
establish an opening fill or its probability. Every candidate uses the
same available budget independently. For shared cash and actual
simulated positions, inspect the [funded account](order_review.md).

## Keep a stock in view

Suppose you are reviewing the second stock and want a one-name report.
Continue the US example above. The first call selects two affordable
stocks. The next call keeps the second one in view while checking the
same evidence again.

```python
pair_args = args.copy()
pair_args[pair_args.index("--limit") + 1] = "2"
pair = lab("pick-stocks", *pair_args, "--capital", "10000")
name = pair["matches"][1]["ticker"]
ref = pair["affordability"]["slot_refs"][name]
one = lab("pick-stocks", *args, "--capital", "10000",
          "--keep-slot", ref, "--pick-dashboard", "picks.html")
print(one["affordability"]["slot_checks"])
```

Open **picks.html** locally. Follow rank 2 to slot 1, compare the two
decisions and inspect the stop, entry band, target and estimated net
gain at that target. Use a new filename each time. The CLI still emits
the full JSON report. The dashboard leaves out the reusable references.

An MCP agent can pass `keep_slots=[ref]` with `affordable_first=True`.
Repeat `--keep-slot` on the CLI for more names, up to the limit. Omit a
reference to release its priority. StockLab stores no shortlist state.
Only selected names with an issuer and dated evidence at the scheduled
decision get references. They are public checksums, with no authority
to reserve money, approve a trade or prove who made a selection.

| Check | What happens |
| --- | --- |
| `retained` | The same scenario passes again. It gets priority even if its filtered rank fell. |
| `changed` | The decision, issuer, signals, comparison or scenario changed, or the reference differs. The new scenario competes on rank. |
| `ineligible` | The name still matches the filters but fails the long or affordability check. |
| `not_matched` | The current filters or universe exclude it. The earlier reference cannot restore it. |

Remaining slots go to qualifying names in rank order. The displayed
selection follows the original ordering, so a retained stock may change
slot number. `slot_checks` shows a slot only for a retained reference.
Check the new match separately if a changed stock qualified again.
The reference binds the displayed signals and scenario for that issuer.
Other listings can change. Use the full input ID to compare snapshots.

## Compare RSI at two decisions

Ask for `pick_stocks(direction="rise", rsi_trend="fading", limit=5)`. To focus on new disclosures, add `updated="either"`. With a forecast book, add `call_filter="retained"` to look for weakening momentum in names that remained on both shortlists. The CLI uses `--rsi-trend fading`.

Compare `current.rsi_momentum` and `previous.rsi_momentum`. Each uses its own original price history and the adjustments known at that decision. Within each view, `current` and `earlier` measure simple 14-change RSI five trading sessions apart. The normalized `change` equals their difference divided by 50. Changing `compare_sessions` moves the earlier **decision** while preserving this five-session interval.

Choose `rising`, `fading`, `unchanged`, `flat` or `unavailable`. A flat price window has undefined RSI, distinct from two equal readings. Missing or blocked histories remain unavailable. An explicit filter can include excluded stocks. Respect `screen_status`, `reasons` and absent levels. RSI adds no direction vote and leaves recorded probabilities and rank intact. Use the [historical comparison](rsi.md) to check whether it helped on later sales.

## Try a reversal in a fictional market

Run this Python example after [installation](../README.md) in a directory without an existing `practice` folder. The generated forecasts alternate between two invented probabilities.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--format", "forecasts", "--market", "us", "--output", "practice")
inputs = ["--evidence", demo["evidence"], "--selector", "full", "--as-of", "2025-12-24",
          "--book", demo["book"], "--study-id", demo["study_id"]]
reversals = lab("pick-stocks", *inputs, "--basis", "forecast",
                "--previous-direction", "rise", "--direction", "non_rise")
for row in reversals["matches"]:
    print(row["ticker"], row["forecast_change_pp"], row["change"])

report = lab("pick-stocks", *inputs, "--ticker", "XNAS:SPL_THIN", "--gross-move-pct", "0.4")
stock = report["matches"][0]
print(stock["previous"]["signals"], stock["current"]["signals"])
print(stock["track_record"]["coverage"])
levels = stock["current"]["levels"]
if levels:
    print(levels["entry_low"], levels["entry_high"], levels["stop_loss"], levels["target"])
    print(levels["scenarios"]["custom"])
print(["stock-pick-lab", "serve", *inputs])
```

For `XNAS:SPL_THIN`, the recorded probability of a rise drops from 0.60 on December 23 to 0.40 on December 24. That is **−20 percentage points**. With the forecast alone the signal changes from `rise` to `non_rise`. The forecast cannot distinguish a flat price from a decline. The combined view still leans toward a rise. Inspect its other votes before explaining the disagreement.

The last line prints the arguments for the [MCP server](agents.md). Use absolute paths when configuring a client. On startup the server verifies the study and elapsed records against the chosen snapshot, then keeps them in memory. Restart with new inputs to refresh. Local checks cannot prove when a record was created. A missing scheduled forecast stays missing even when the preceding one was favorable.

Check `forecast_window_at_load` before interpreting an absent score. An `open` window was still accepting records when the book loaded. A `missed` window closed without a reservation. A `recorded` day can still have individual abstentions. The field is null without a book or on an unscheduled date. Use [forecast-status](forecasts.md#check-the-next-deadline) to check the current clock and pending dates.

Ask “When does this stock next open locally, and can I track it for 15 or 90 sessions?” Read [forecast_calendar](forecasts.md#check-calendar-coverage) for the next opening, review gaps and missing dates at each horizon. Compare `registered` with the available dates when a book is connected. These are planning details at the selected decision. CSV files and cutoffs outside a scheduled decision return null.

### Follow the original rise calls

Ask “Which stocks entered or left the model's shortlist? Did a new filing arrive, or did another stock move ahead?” Use `call_filter` in `pick_stocks` or `--call-filter` in the CLI. Supply the forecast book and study ID. The filter uses the original top three scored WATCH stocks with a rise probability of at least 0.50. The combined direction can disagree.

| Filter | What it returns |
| --- | --- |
| `called` | Current calls in their recorded order. |
| `added` | Current calls absent from the earlier list. |
| `retained` | Stocks called on both dates. |
| `removed` | Earlier calls missing from the current list, in their earlier order. |

In the example above, `pick_stocks(call_filter="removed", basis="forecast")` includes `XNAS:SPL_THIN`. Inspect `previous.forecast.call_rank`, `current.forecast` and `call_change`. Compare `recorded_utc` and `reservation_id` with the [simulated purchase receipt](sales.md#trace-a-purchase-to-the-original-forecast).

An explicit abstention or rejection can explain a change. A missing record or changed issuer leaves the comparison unknown. Both dates must contain the same issuer to establish a change. A stock absent from both lists has `call_change` of `neither` when both records exist. Selecting a longer horizon keeps its original forecast ranking.

### Use the evidence alone

You can also use the generated evidence file alone. These two commands need no forecast book.

```sh
stock-pick-lab pick-stocks --evidence practice/demo.evidence.json --selector full --as-of 2025-12-24 --direction fall
stock-pick-lab pick-stocks --evidence practice/demo.evidence.json --selector full --as-of 2025-12-24 --updated news --compare-sessions 5
```

## Ask an agent

| Question | Arguments for `pick_stocks` |
| --- | --- |
| Which rise signals were mixed five sessions ago? | `previous_direction="mixed", direction="rise", compare_sessions=5` |
| Did a newly reviewed financial statement change the outlook? | `basis="reports", updated="filing", compare_sessions=10` |
| Which stocks weakened after fresh news? | `change="weakened", updated="news", news_days=3` |
| Which stocks have both an upward trend and a recorded rise probability of at least 0.6? | `basis="technical", direction="rise", min_rise_probability=0.6` |
| Which forecast disappeared? | `basis="forecast", change="lost"` |
| Which earlier forecasts got the direction right but lost money? | `prior_accuracy="correct", prior_result="loss"` |
| Which sales went up without a net gain? | `prior_sale="rise_no_win"` with a profit forecast book |
| Which stocks show fresh upward signals after an incorrect prediction? | `direction="rise", prior_accuracy="incorrect", updated="either"` |
| Which stocks show downside evidence, including screen exclusions? | `direction="fall"` |
| What would a 100-share position cost at each decision? | `horizon="swing", order_size=100` on a book with the [quantity model](order_size.md) enabled |
| Would a 0.4% move still cover costs? | `ticker="XNAS:SPL_THIN", gross_move_pct=0.4, capital=100000, reward_risk=2` |

Use the CLI command `pick-stocks` with hyphens in place of underscores, for example `--previous-direction rise`. The file and study arguments belong to the CLI or server startup only.

## Interpret the comparison

Use the decision dates, exchange, price units and data gaps first. The original [screen](method.md) still controls eligibility. The default watchlist contains only `WATCH` stocks with an available opinion. Explicit sector review, direction, change, update and ticker filters can surface `NO_TRADE` listings for diagnosis. Check the rejection reasons. Those rows have no entry levels. A CSV supports the technical view. Use [dated evidence](evidence.md) for issuer identity and disclosures.

Each known input contributes +1, 0 or −1. Missing inputs contribute no vote.

| Input | Positive or negative signal |
| --- | --- |
| Technical | Close above the 50-session average, above the 200-session average, with positive 63-session momentum. Reverse all three conditions for a decline. |
| Filing | Year-over-year revenue growth and the change in net profit agree in sign on comparable reports. A disagreement is neutral. |
| News | Sign of the mean supplied score for the latest visible versions of recent stories. |
| Forecast | A recorded probability of a rise of at least 0.5 counts as positive. A lower value means flat or down. |

A positive balance gives `rise`. A negative balance gives `fall` only when the votes excluding the forecast are negative in total. Otherwise the negative result is `non_rise`. A tie is `mixed`. Missing inputs or blocked history can produce `unavailable`. These are descriptive rules with equal weights. They have no verified predictive accuracy.

For [two-source reports](evidence.md#reports-with-two-sources), inspect the filing's two receipt times and the news count `with_secondary_receipt` when available. A second receipt can make an earlier story newly available. A backward receipt can result in `filing_conflict` or `news_conflict`. Keep that uncertainty separate from negative news.

Check `direction_counts` for the full population and `matched` before the result limit. Available signals come first. The usual sort favors eligible names and higher balances. Downside queries prioritize lower balances across eligibility groups. Ties use evidence count, the selected forecast probability when available, screen score and ticker. Read `screen_status` and `reasons` on every row.

| Parameter | Meaning and default |
| --- | --- |
| `ticker`, `limit` | Optional exchange-qualified symbol. Show 5 matches by default, from 1 to 50. |
| `sector_review` | Filter the current [sector classification](evidence.md#update-a-sector-classification) by `current`, `pending`, `expired`, `conflict`, `unreviewed` or `any`. Compare `sector`, `sector_index` and `sector_review` on both dates. |
| `basis` | `combined` uses all available inputs. Choose `technical`, `reports` for filing and news, or `forecast` for the recorded model alone. |
| `direction`, `previous_direction` | `any`, `rise`, `fall`, `non_rise`, `mixed` or `unavailable`. A previous-direction filter requires a comparable previous row. |
| `prior_accuracy` | `any`, `correct`, `incorrect` or `unknown` for the last fully elapsed forecast window at normal costs. Requires a book when filtering. |
| `prior_result` | `any`, `win`, `loss`, `breakeven`, `unfilled`, `unresolved`, `skipped`, `non_call` or `unavailable` for the same window. Requires a book when filtering. |
| `prior_sale` | Last independent [sale outcome](#check-the-last-sale) at normal costs. Requires a profit forecast book. |
| `prior_sale_accuracy`, `prior_profit_accuracy` | `any`, `correct`, `incorrect` or `unknown` for the separate sale-price and profit estimates. Requires a profit forecast book. |
| `change` | `any`, `new`, `improved`, `weakened`, `unchanged`, `lost` or `unavailable`. Compares balances, then the probability change if the forecast is part of the basis. |
| `compare_sessions` | Optional lookback of 1–10,000 supplied sessions. Defaults to the preceding scheduled forecast date with a book, otherwise one session. |
| `updated` | `any`, `filing`, `news` or `either`. A currently visible review, relevant restatement or story must have become known after the earlier cutoff for an update to count. |
| `report_days`, `news_days` | Filing review age up to 120 exchange-local days (1–730), subject to the evidence age limit. News published within the trailing 7 days (1–90 days of 24 hours each). |
| `min_rise_probability` | Optional inclusive floor from 0 to 1 on the current recorded probability. Missing forecasts never pass this filter. |
| `min_profit_probability` | Inclusive floor from 0 to 1 on the separate recorded probability of a net win. Requires a [profit reference](profit.md). |
| `max_stop_sigma` | Inclusive positive ceiling for the [stop gap divided by daily volatility](stops.md). Rows without a usable distance are excluded when this filter is set. |
| `horizon` | `swing` or `positional` to inspect the original direction ranking with [longer sale estimates](horizons.md). Default `any` preserves the usual watchlist. |
| `horizon_filter` | Select a horizon first. Use `disagree` when one passes and one fails, `kept`, `removed`, `abstained`, or a specific reason. |
| `feedback_filter` | [Compare earlier positive calls](feedback_review.md) for one horizon. Use `reviewed`, `original_positive`, `confirmed`, `vetoed`, `added`, `removed` or `adjusted`. Default `any` skips the diagnostic. |
| `order_size` | Set a positive whole-share quantity and one horizon. Compare [ordinary and doubled cost estimates](order_size.md) and check the listing lot and size limits at each date. |
| `profit_filter` | `any` by default. Use `above_prior`, `at_or_below_prior` or `abstained` across eligible names. Use `kept` or `removed` for the original three before sizing. Books registered with `--joint` also support `joint_kept` and `joint_removed`. |
| `capital`, `cost_bps` | Scenario budget of 100,000 in local currency. Defaults to the venue fee settings or 20 round-trip basis points for CSV. Leave the override unset for itemized fees. |
| `reward_risk`, `gross_move_pct` | Illustrative target multiple of 2 (0.1–10). Optional assumed raw price move in percent, greater than −100 and at most 1,000. |

Inspect `changed_signals`, `added_signals`, `lost_signals`, `filing_updated` and `news_updated` together. A negative story expiring can improve the balance with no new information. A revised filing can leave the sign unchanged. Check the review and comparison dates inside `reports`. A change of issuer invalidates the prior comparison.

## Read the price scenarios

Compare `current.stop_distance` and `previous.stop_distance` for the same issuer.
Each contains `gap_pct`, `daily_log_volatility_pct` and their ratio `sigma`.
`stop_distance_change_sigma` subtracts the earlier ratio from the latest one.
It stays null when either observation is missing. A rising ratio can reflect
a wider stop, falling volatility or both. Use `--max-stop-sigma 4` to screen
on the raw ratio. The filter leaves the direction vote, original ranks and
stop levels unchanged.

With a [funded forecast book](profit.md), read `profit_change_pp` and
`sale_rise_change_pp` separately from `forecast_change_pp`. Each change
requires both original observations for the same issuer. A recorded profit
score never changes the direction vote or the chart levels. The profit
filters select rows for inspection. They leave the original rankings,
registered threshold and outcome history unchanged. The per-stock
`track_record` still describes fifth-close calls. Use `review-forecasts`
for the separately funded accounts.

For the [joint comparison](profit.md#test-profit-and-sale-price-together),
compare the current and previous `joint_reason` and `kept_for_joint`.
Null means the stock was outside the original offers. A passing
forecast can still be skipped or unfilled. To check past calls for
the same issuer, inspect `track_record.price_outcomes.normal.calls`.
It pairs the fifth close with the corresponding sale and counts
correct calls that lost money or recovered after a stop.

Only a `WATCH` listing with a `rise` signal receives long levels. The reference is the decision close. The next open and slipped entry must fit a ±0.5% band. The chart target adds the risk multiple times the distance from the close to the stop. A conditional size observes the lot, budget, volume and planned loss limits in the [economic policy](economics.md). Missing costs withhold funded amounts.

Read the six cases under both `normal` and `doubled`. Assume an opening at the reference for the sale cases. Each row is a separate illustration.

| Case | Assumption |
| --- | --- |
| `bull` | Sale at the illustrative target |
| `flat` | Sale at the raw opening price, with costs still charged |
| `bear` | Sale at the stop |
| `adverse_gap` | Sale 5% below the stop, potentially exceeding planned risk |
| `above_band` | Opening 1% above the reference, entry refused |
| `illiquid_exit` | Sale blocked after entry, net result unknown |

For a custom move, compare `custom.normal` with `custom.doubled_same_quantity` to isolate costs. That quantity may violate the stressed budget. Check `custom.doubled_resized` for the new size or a refusal. Breaking even covers costs but earns no profit. The five-session simulation uses its stop or fifth close and ignores the chart target. Daily bars cannot establish a sequence of intraday trades.

With a [version 2 charge schedule](charges.md#combine-charges-for-an-entry-and-sale-on-the-same-day), the main scenario assumes a later sale. Compare `scenarios.same_session` for an entry-day exit and `scenarios.custom.same_session` for the same custom move. The trading date can affect the invoice even when prices and quantities are identical.

## Learn from previous calls

When the next forecast arrives before the last outcome is known, distinguish **three dates**. The current signal uses the selected cutoff. The previous signal uses the comparison date. The latest result in `last_mature` belongs to the most recent scheduled signal with five full sessions elapsed. It never skips a missed, excluded or abstained prediction to find an older result. A forecast below 0.5 can receive a direction grade, but has no positive call to fund.

In the Python example, change the as-of date in `inputs` to `2025-12-29` and run this query.

```python
review = lab("pick-stocks", *inputs, "--prior-accuracy", "correct", "--prior-result", "loss")
for stock in review["matches"]:
    last = stock["last_mature"]
    print(stock["ticker"], last["signal_date"], last["end_date"], last["normal"]["net_pnl"])
```

The fictional `XNAS:SPL_FLAT` forecast on December 22 got the fifth-close direction right but produced a negative simulated net result. December 24 is the previous scheduled forecast on this snapshot and is still pending. The latest elapsed result can overlap other windows. Do not add it to the disjoint totals or use a filtered list as a validation sample.

Read `track_record` when a book is attached. It uses the study's original budget and charges even if you change the chart assumptions. It keeps disjoint five-session windows for the current issuer, including missed, pending, excluded and abstained observations. A missed window occupies its full slot.

Compare `direction.normal.scored` with the frozen prior and the always-non-rise baseline. Check the Brier score, precision and recall. Then inspect `economics.normal.calls` and `economics.doubled.calls` for completed profitable fills, unresolved exits and net results. The calls include all recorded probabilities of at least 0.5 for this issuer. A partial completed subtotal cannot replace a missing full result.

## Check the last sale

Ask the agent to separate three predictions for the last fully elapsed
window. Did the fifth close rise? Was the simulated sale above the entry?
Did the sale earn money after costs? An early stop can yield a different
answer from a later closing price.

Try the following example with the [joint forecast demo](profit.md#test-profit-and-sale-price-together).

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--format", "joint", "--market", "us", "--output", "sale-practice")
report = lab("pick-stocks", "--selector", "full", "--evidence", demo["evidence"],
             "--book", demo["book"], "--study-id", demo["study_id"], "--as-of", "2025-12-29",
             "--prior-sale", "rise_no_win", "--prior-sale-accuracy", "correct")
for row in report["matches"]:
    last = row["last_mature"]
    sale = last["sale_forecast"]
    print(row["ticker"], last["signal_date"], sale["normal"], sale["doubled"])
```

The fictional example includes `XNAS:SPL_FLAT`. The sale price rose and
the net result was nonpositive. Read `net_pnl` to distinguish break-even
from a loss. Change the filters to investigate a different outcome.

| `prior_sale` | Last elapsed window at the original study budget and normal costs |
| --- | --- |
| `rise_win`, `rise_no_win` | Higher sale with or without a positive net result |
| `no_rise_win`, `no_rise_no_win` | Flat or lower sale with or without a positive net result. Distributions can affect this outcome. |
| `skipped`, `unfilled`, `unresolved` | The simulation could not establish a completed sale. Check its status before interpreting coverage. |
| `unavailable` | No applicable mature record for this issuer |
| `any` | Leave this filter off |

Both accuracy filters classify the separate recorded estimates at 0.5.
Missing estimates and incomplete outcomes get an unknown grade. These
independent simulations cover eligible names even if the direction model
abstained or a funding filter excluded the name. Use `original_rank` and
`joint_reason` to check eligibility before sizing. Only the
[funded audit](profit.md) can tell you how a shared account performed.
Changing a scenario budget or target leaves these historical grades alone.

Use `review.reasons` to find missing evidence, weak baseline comparisons and cost sensitivity. Run [the full shortlist review](shortlist.md) for paired controls and [the funded study](study.md) for portfolio drawdown. Freeze any proposed change before evaluating it on new data. This comparison never rewrites earlier predictions or automatically promotes a model.
