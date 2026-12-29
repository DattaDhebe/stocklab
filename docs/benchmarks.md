# Did the forecast beat a simple rule?

A model can identify most losing trades and miss every winner. StockLab
compares each forecast with a fixed prior and a rule that always predicts
a negative outcome. It reports the money earned by completed sales and
the drawdown of a funded account separately.

This walkthrough uses the development checkout and **fictional** US data.
It illustrates how to read a report. It provides no evidence of real
stock-picking accuracy.

## Run a benchmark

In a fresh Python 3.11+ virtual environment, run
`python -m pip install ".[mcp]"` from the checkout. In PowerShell, choose
a directory where `benchmark-demo` does not exist.

```powershell
$d = stocklab demo --market us --format horizon-replay --output benchmark-demo | ConvertFrom-Json
$inputs = @(
  "--evidence", $d.evidence, "--as-of", $d.as_of, "--selector", "full",
  "--book", $d.book, "--study-id", $d.study_id, "--funded-horizons"
)
$b = stocklab replay-horizons @inputs --benchmark-summary --order-dashboard benchmark-demo/orders.html | ConvertFrom-Json
$b.cases | Format-Table horizon, cost, reservations, mature, pending, outside_calendar
$sample = $b.cases[0].original
$sample.included
$sample.profit
$sample.profit.ranking
$sample.profit_by_direction
$sample.sales
$sample.coverage_stress
$b.accounts.cases | Format-Table horizon, costs, complete, completed, wins, return_pct, max_drawdown_pct, benchmark_return_pct
```

Open **benchmark-demo/orders.html** and scroll to **How much did the
forecast add?** Accuracy bars use a 0–100% scale. The ranking charts
show ROC AUC on a 0–1 scale with a marker at 0.5. The account controls
above the section change the funded account view. The four forecast
cards always show the original offers.

## Read the example

For the fictional 15-session window at normal costs, the original
shortlist contains 12 offers. Four go unfilled. Eight complete.

| Question | What the example shows |
| --- | --- |
| Did the model predict profit correctly? | Seven of eight answers were correct. The model predicted no profit eight times, matching the always-negative rule. |
| How many profitable sales did the model identify? | Zero. It missed the one profitable sale. Recall is zero. Precision is undefined because there were no positive calls. |
| How often did a sale actually make money? | One of eight completed sales earned a strictly positive net gain. The 95% Wilson interval is wide, about 2% to 47%. |
| Was the sale price higher than the entry? | The direction model predicted eight rises. Only one occurred. This question excludes the effect of fees on profit. |
| Did the funded account make money? | The original account completed three sales and lost about 148 USD. Its return still exceeded the index over that account window. |

The two groups of sales differ because a funded account has a shared
cash balance and position limits. Use `accounts.cases` for account return,
maximum drawdown and the index over the same window. A missing account
return stays blank even if some sales have settled. Without
`--funded-horizons`, `accounts` is null.

## What did the extra dates add?

Continue in the same PowerShell session. Set the boundary before
examining results. The last eligible close in this demo is December 24.

```powershell
$cut = stocklab replay-horizons @inputs --release-before 2025-12-25 --benchmark-summary | ConvertFrom-Json
$w = $cut.accounts.window_extension
$w | Format-List status, common_dates, swing_dates, extra_dates, through, observed_through
$w.scenarios | ForEach-Object { $_.costs; $_.original }
$cut.accounts.cases[0].calendar.years | Format-Table year, first_close, last_close, net_pnl, open_pnl_change, equity_change
```

Only one signal date leaves room for 90 sessions. Six leave room for
15. StockLab runs two **15-session** accounts through the same end date.
One takes signals only on the shared date. The other uses all six dates.
The original policy gives the following fictional results.

| Costs | Extra offers | Extra reservations | Extra sales | Change in net cash |
| --- | ---: | ---: | ---: | ---: |
| Normal | 10 | 1 | 1 | −$3.40 |
| Doubled | 10 | 1 | 1 | −$7.27 |

The confirmed policy shares that extra sale. Count it once. These
overlapping replays show sensitivity to the dates included. They cannot
validate a strategy on fresh data. Check each side's `complete` flag
before interpreting a change. See the [release review](release_review.md)
for unavailable comparisons.

## Read a year in the account

Open **Account by calendar year** in the dashboard. The first original
account covers just 21 closes from August 20 to September 17, 2025.
Its three sales lost $147.91 in total after charges. No positions were
open at the end. The row describes that observed period only.

If a December purchase closes in January, the sale and its charges
belong to January. December's closing equity already includes the
position's value. For each year, `net_pnl + open_pnl_change` explains
`equity_change` before display rounding. The drawdown uses the account's
running peak across year boundaries. For a complete account with a
profitable quarter, `net_without_best_quarter` subtracts the strongest
quarter by sale date and keeps all other fills fixed. A blank means the
comparison is unavailable.

## Who gets the cash?

For a [shared account comparison](cash_reservations.md), add
`--cash-reservations` to a [two-stage](two_stage_cash.md) or
[participation](participation_cash.md) replay. Use `--funded-horizons`
and `--order-dashboard` to see the chart. Each rule starts with the
same capital. Its 15-session and 90-session opportunities draw on
one balance, so reserving cash for one can displace the other.

Start with **Swing only**, **Positional only** and **Largest**. Largest
compares the smaller of the two cost forecasts for each horizon.
**Per session** divides that amount by the horizon length. **Veto**
can decline that choice. The two switch rules use earlier account
performance. **Risk switch** also penalizes a fall from peak equity.
Each rule waits for 90 earlier market sessions of reference results.

Compare normal and doubled costs within the same window. All bars in
that window use the same scale, centered on the zero return of idle cash.
Open **Account and sales** for the difference from Largest in percentage
points, the benchmark comparison, activity and closed sales. **Daily
vs largest** averages paired daily changes as percentage points of
starting capital. Its 95% intervals use blocks of 5, 10 and 20 sessions
when at least 80 complete pairs are available. A completed
sale can appear even when missing evidence prevents a full return.
A window spent entirely in warmup has no comparison dates.

**Continuous** keeps positions across the cutoff. **Paused** excludes
earlier proposals whose holding windows cross it, including in the
accounts that score the two horizons. **Restart** begins with fresh
capital and the last paused scores. **What changed after the cutoff?**
counts changes in choices and reasons separately. Open **Account and
sales** to compare later returns from the same starting date. A sale
of an earlier purchase counts only the change since the previous close
in the later return. The chart uses standard stops. When present, `adverse_costs`
in the JSON gives the separate stop stress results. Historical
comparisons alone cannot establish forecast accuracy or approve a rule.

## Does issuer history change the pick?

Add `--qualification-history` to the [two-stage](two_stage_cash.md)
or [participation](participation_cash.md) replay. Keep `--cash-from`,
`--release-before` and either `--two-stage-cash` or `--participation-panel`.
Use `--funded-horizons --order-dashboard orders.html` to see the comparison.
Short examples can have no comparable dates.

The four rules choose from the same eligible positional stocks. A stock
needs positive projected net cash and a positive order quantity at both
cost levels to qualify. A repeat means the issuer qualified at least
once in the preceding 90 market sessions. An earlier qualification counts
even if no rule chose that stock.

| Rule | How it ranks the same stocks |
| --- | --- |
| Largest | Take each stock’s lower cash forecast across the two costs. Pick the highest of these values. |
| Fresh | Prefer the fewest earlier qualifications, breaking ties by Largest and then ticker. |
| Relative | Adjust the lower forecast for past errors relative to other stocks on the same date, using the doubled-cost inputs. |
| History | Add the logarithm of one plus the issuer’s prior qualification count as a predictor in Relative. |

Start with **History vs Relative** to isolate what the extra predictor
changes. Both models refit each January on the same earlier dates with
multiple qualifiers and fully resolved outcomes. Compared dates include
days when all four rules sat out. **Competing** counts dates when
multiple stocks qualified. **Withheld** covers earlier signals whose
holding windows reach or cross the cutoff.

Each bar counts dates when the two choices differed. A known refusal
to fill contributes zero. Pending or unresolved outcomes stay in
**Unknown**. **Known difference** sums History’s net cash minus the
other rule’s on dates when both outcomes are known. **Without best
date** removes the largest paired difference to show how much a single
date mattered. Open **Orders by rule** for missing outcomes and wins
among completed sales. The 95% Wilson interval assumes independent
outcomes and can be too narrow when holding periods overlap.

Standalone orders can overlap and compete for capital. Open **Funded
accounts** to compare returns, drawdowns and the benchmark under the same
cost and stop assumptions. **Continuous** carries positions across the
cutoff. **Restart** begins with fresh capital. An incomplete valuation
leaves the full return unavailable. When a **Common close** exists,
compare History’s equity with Relative’s on the last close shared by
all four accounts. The unrealized amount values History’s open positions
at that close. Those holdings have yet to sell.

## Should a fifth close change the exit?

Add `--hold-review` to the [cash reservations](cash_reservations.md)
example. Keep `--funded-horizons --order-dashboard orders.html` for
the chart. Use `--hold-summary` as the sole summary flag to inspect
the JSON. The [exit guide](hold_review.md) includes a runnable example
and the rules for timing, fitting and execution.

Use the optional [exit window comparison](hold_review.md#compare-exit-windows)
to isolate the effect of additional mature swing signals. Compare the
continuous and restarted accounts separately. A change in the number
of eligible dates alone can change the apparent winner.

Start with **Later · Exit pairs**. The comparison covers positions
eligible for review after the fifth close. A request may first execute
at the next opening. Check **Annual training support** before comparing
forecast errors. Unsupported rules keep the original plan. Missing
outcomes stay unknown even if an early sale was possible.

Each bar counts requests by how the simulated early exit fared against
holding. The labels give the counts in the same order. Mean change uses
all known pairs on scored dates, including unchanged decisions, in
basis points. A positive change can mean a smaller loss. To isolate
the effect of the wider distance range, compare **Distance** with
**Ordinary** and **Distance + downside** with **Downside**.

Open **Funded accounts** and compare the original rule with requesting
every exit, exiting below entry and the four estimated rules. Check
requests against review sales and blocked openings. Each funded rule
can reuse only its own available cash. Compare the same horizon, cost
and stop setting across continuous and restart windows. An incomplete
account leaves its full return unavailable. The common close measures
open positions alongside completed sales.

## Did the filter pick better stocks?

A filter can avoid losses by sitting out entire days, even when it
removes profitable stocks on other days. Try an example with eight
fictional signal dates. It uses scripted confirmations and fixed
forecasts. No model was trained.

```powershell
$run = stocklab demo --format date-controls --market us --output timing-demo | ConvertFrom-Json
$run.decisions
$c = $run.cases[0].date_controls
$c.original, $c.matched, $c.confirmed | Format-Table completed, wins, net, max_drawdown_pct
$c.effects
$c.rotations
```

Open **timing-demo/dates.html**, choose the 15-session account with
normal costs and find **Dates and stock choices**. Six of eight dates
had at least one confirmation. Four of those dates had a mix of accepted
and rejected stocks. The other two had two confirmations each.

| Step | Offers submitted for sizing | Change in net cash |
| --- | --- | ---: |
| Original | All eligible original offers | Starting comparison |
| Matched | All original offers on the six retained dates | +$2,576.10 |
| Confirmed | Only the stocks that also passed confirmation | −$331.31 |
| Overall | Confirmed compared with original | +$2,244.79 |

**The confirmed account still lost money.** The matched account lost
$51.93 after costs. Removing stocks on retained dates increased the loss
to $383.24. At doubled costs the date effect was +$2,586.69 and the
within-date effect was −$347.81. Displayed amounts round independently.
The `effects` strings preserve the exact difference in local currency.

Each account starts with the same capital. It makes new reservations
using its own cash and holdings, pays its own charges and attempts
its own exits. The two changes include any effects on later purchases.
A retained date may still produce no purchase. An issuer notice or an
original rejection removes an offer before the date count. A missing
reservation cannot be counted as a decision to skip.

### Hold the quarterly count fixed

- **Shifted schedules** move the pattern of kept and skipped dates
  around the eligible dates in each calendar quarter. Each stock
  stays on its original day. The number of dates stays fixed in each
  quarter. The number of stocks, fills and dollars invested can change.
- For a largest quarter of `N` eligible dates, use fractions `j/N` of
  a turn for `j` from 1 through `N−1`. In a quarter of `n` dates move
  forward by `j × n / N`, rounding halves up. Wrap within that quarter.
  Remove repeats and any schedule identical to the matched dates.
- **Strongest forecast per date** keeps the same quarterly counts.
  For each eligible offer, estimate a one-lot gain using the allocation
  cost calculation and divide by that lot's value at the signal close.
  Use the lower score across the two cost schedules. A date gets its
  highest offer score. Earlier dates win ties. The account then sizes
  the original offers on each retained date.

Both controls use information from later in the quarter. They cannot
serve as trading rules or independent observations. In the US example,
three distinct shifts all did worse than the matched account. This
does not establish timing skill. If any shift or the matched account
is unsettled, the rotation comparison withholds its statistics.
With no distinct alternatives the median stays null.

The **two or more confirmations** account uses only decisions available
at that close. It keeps all the original offers when at least two distinct
issuers pass confirmation. Read its sales, drawdown and index comparison
separately. With no sales the win rate and expectancy remain unknown.

For a registered replay, reuse `$inputs` from [Run a benchmark](#run-a-benchmark).

```powershell
$review = stocklab replay-horizons @inputs --date-controls --benchmark-summary | ConvertFrom-Json
$review.accounts.cases[0].date_controls
```

The short practice book stays in warm-up. Its confirmation votes equal
the original votes. The separate scripted demo above illustrates changes
without altering the training requirements.

## What if stops fill at the session low?

Try a separate fictional US example with a July 11 intraday drop and
an August 8 opening gap. Use a fresh output directory. Both accounts
sell at the opening price when a stock opens at or below its stop.
If the stock starts above the stop and reaches it later, one account
uses the stop price and the other uses the day's low. Both then apply
slippage and costs. Each account sizes later purchases with its own cash.

```powershell
$s = stocklab demo --market us --format stop-fills --output stop-demo | ConvertFrom-Json
$stopInputs = @(
  "--evidence", $s.evidence, "--as-of", $s.as_of, "--selector", "full",
  "--book", $s.book, "--study-id", $s.study_id, "--funded-horizons"
)
$stops = stocklab replay-horizons @stopInputs --stop-fill-review --benchmark-summary --order-dashboard stop-demo/stops.html | ConvertFrom-Json
$check = $stops.accounts.cases[0].stop_fill_review
$check.standard.stop_counts
if ($check.complete) {
  $check.bridge.direct.net_change
  $check.bridge.downstream.net_change
  $check.net_change
  $check.max_drawdown_change_pp
}
```

In **stop-demo/stops.html**, select the original 15-session account
and find **Intraday stop fills**. With normal costs, three stops
triggered below the stop at the open and two triggered intraday.
The original account closed ten sales. Its net loss grew from
$2,780.45 to $4,620.18 under the lower fill assumption.

| Costs | Matched intraday stops | Other sales | Total cash change | Deeper drawdown |
| --- | ---: | ---: | ---: | ---: |
| Normal | −$1,878.26 | +$38.53 | −$1,839.73 | 1.83 pp |
| Doubled | −$1,854.06 | +$35.29 | −$1,818.77 | 1.81 pp |

The first column of changes compares sales of equal quantities.
Other sales include resized, added or displaced purchases. The doubled
cost account closed eleven sales, so its smaller change reflects a
different set of trades. The 90-session accounts had no sales and
no measurable win rate. Daily bars cannot tell us the actual fill.
See [how stop prices are compared](confirmation.md#compare-stop-execution-prices)
for the separate adverse scenario and how to handle incomplete accounts.

## Did higher scores find winners?

Start with `$sample.profit.ranking`. In the fictional example the one winner
ranked second among eight sales. All eight scores fell below the 0.50
cutoff. The model could put the winner near the top and still miss it.

| Measure | Fictional result | How to read it |
| --- | --- | --- |
| Pooled ROC AUC | 6/7, about 0.857 | Compare every scored positive with every scored negative. A higher positive score earns one point and a tie earns half. Random ordering averages 0.5. |
| Within-date ROC AUC | 1.0 on one of six scored dates | Compare stocks from the same decision. Only one date included both outcomes. A single comparison date gives little evidence about repeatability. |
| Average precision | 50% against a 12.5% positive share | Admit scores from highest to lowest, grouping ties. Average precision weights each group's cumulative precision by the share of positives it adds. |
| Balanced accuracy | 50% | At the fixed cutoff the model missed the sole winner and correctly rejected all seven nonwinners. Give recall and specificity equal weight. |

**Count missed opportunities.** `missed_positives` counts positive outcomes with
a score below 0.50. `positive_abstentions` counts positive outcomes without a
score. `recall` covers the scored positives. `all_positive_recall` also
includes those abstentions in its denominator. Neither measure assigns
an outcome to an unresolved offer.

**Compare like with like.** Read `direction.ranking` for price rises and
`profit.ranking` for positive net cash. `profit_by_direction` reuses the
direction scores and checks them against net wins on those same sales.
A score for a price rise cannot tell you the probability of profit after
costs. Check each cost case separately because the completed sales can change.

Pooled ROC AUC and average precision require both classes. At doubled
costs the example has seven completed swing sales and no net wins.
Both profit ranking measures are unavailable. A blank within-date AUC
means no signal date has both classes. Each mixed date has equal weight.
Undated observations enter only the pooled comparison.

Use `comparable_years` and `years_above_baselines` to check consistency.
A comparable signal year needs at least one mixed date. A year clears
all three comparisons when both AUCs exceed 0.5 and average precision
exceeds that year's scored positive share. In the full replay,
`swing.original.normal.all.profit_forecast.ranking.by_signal_year`
shows the underlying counts. These descriptive comparisons reuse the
same sales. They cannot establish calibration, a profitable strategy
or independent accuracy.

## Check the denominator

Each case covers one horizon (15 or 90 sessions) and one cost schedule
(normal or doubled). Check these counts before comparing percentages.

1. **Signal dates.** Start with `planned_dates`, `elapsed_dates` and
   `recorded_dates`. Check `missed_dates`, `open_dates`, `empty_dates` and
   `dates_with_gaps`. An empty recorded shortlist is a valid decision.
2. **Offers.** `reservations` equals `mature` plus `pending` plus
   `outside_calendar`. Maturity requires the entire scheduled window
   to have elapsed, even when a trade exited early.
3. **Price paths.** For each evidence version, `complete_paths` plus
   `excluded_paths` equals `mature`. Read `included` and `excluded` separately.
   A sale before a later gap can appear under `excluded.completed`.
   Only completed sales on complete paths enter the observed win rate.
4. **Outcomes.** Within either group, sum `completed`, `unfilled`, `skipped`
   and `unresolved`. Unresolved offers split into `unresolved_before_entry`
   and `unresolved_after_entry` for simulated orders. A statistical row
   without execution fields stays in `unresolved_stage_unknown`.
   A missing or unusable opening session
   contributes to `missing_opening_session`, a subset of the first count.
   Check the reason maps for other causes such as missing cost evidence.
   An unknown opening cannot establish a refusal or a zero return.
5. **Scored forecasts.** Each of `direction` and `profit` has its own
   `scored` and `abstained` counts. Check `unresolved_predictions` and
   `accuracy_bounds_pct` for sensitivity to the unresolved predictions on
   included paths. The bounds leave excluded paths and pending dates out.

`original` reconstructs what was available at each scheduled end.
`latest` uses corrections available by the requested cutoff. Compare
`coverage_gained` and `coverage_lost` before attributing any change to
the model. `first_per_issuer` omits repeated offers through each original
holding window. Overlap can make conventional win intervals too narrow.

## Could missing sales change the conclusion?

Consider a second fictional example. One of three completed sales was
profitable, two more offers have unresolved outcomes and two potential
sales lack complete price paths. Assume there are no other offers.

| Question | Where to look | Example |
| --- | --- | --- |
| How often did a completed sale earn money? | `sales.net_win_rate_pct` | 1 of 3, or 33.3% |
| How much of the complete-path sample settled? | `sales.conditional_coverage_pct` | 3 of 5, or 60% |
| What if both unresolved offers lost or both won? | `sales.net_win_rate_bounds_pct` | 1 of 5 to 3 of 5, or 20% to 60% |
| What if the two excluded sales could also go either way? | `coverage_stress.net_win_rate_bounds_pct` | 1 of 7 to 5 of 7, or 14.3% to 71.4% |

The dashboard shows the wider range in gold when there are ungraded
offers. `coverage_stress.ungraded` counts unresolved offers on either
kind of path plus completed sales on excluded paths. Even when an exit
preceded the gap, this scenario withholds its label. Both ranges omit
confirmed refusals, skips, pending windows and offers outside the calendar.
For price direction use `sale_rise_rate_pct` and `sale_rise_rate_bounds_pct`.

Each ungraded offer may supply a positive outcome, a negative outcome
or no sale. Only defined rates enter the range. With only unresolved
offers the observed rate stays null and a possible rate can span 0–100%.
With no possible sales even the range is null. These scenarios describe
missing evidence. The Wilson interval uses only observed sales and
addresses sampling uncertainty. Neither measures future performance.

### Could the prior forecast win instead?

Read `profit` and `direction` separately. `advantage_over_prior_pp` is
forecast accuracy minus prior accuracy in percentage points.
`advantage_over_prior_bounds_pp` gives each unresolved prediction the
same outcome for both rules. Only `unresolved_prior_disagreements`
can change the difference in correct counts. Agreements can still dilute
the percentage difference. A range spanning zero leaves the ordering
uncertain. These comparisons stay on complete paths.

Use `precision_bounds` for the possible fraction of positive calls that
were correct and `recall_bounds` for the possible fraction of positives
identified among scored calls. Both run from zero to one. Unknown
outcomes without a forecast count as `unresolved_abstentions`. They
affect potential sale rates but cannot produce a correct forecast.

## Understand the controls

- The prior uses the frozen baseline probability. Both it and the
  original forecast make a positive call at 0.5 or above. The constant
  controls predict the same answer on every scored sale.
- `paired_advantage_pp` is the model's accuracy minus the always-negative
  accuracy, in percentage points. `balanced_accuracy_pct` weights the
  positive and negative classes equally and requires both to occur.
  `precision` and `recall` are fractions between zero and one.
- `brier` measures mean squared probability error. Compare it with
  `prior_brier` on the same scored observations. Lower is better.
- `benchmark` compares independent sales with the configured index on
  matched windows. Check `matched` and `unmatched`. Use the separate
  [five-session dashboard](dashboard.md) to compare ranking with the
  eligible pool, or [check the ranking review](rank_review.md) for a
  uniform-selection control.
- With [two-stage](two_stage_cash.md) or [participation](participation_cash.md)
  settings, `cash.cases` reports date-weighted forecast errors and paired
  cash changes. A known refusal earns zero cash in that study. Use
  `--cash-summary` in a separate run for the complete decision checks
  and the [full-pool ranking at both costs](two_stage_cash.md#when-a-better-ranking-keeps-the-same-leader).
  This comparison includes sized orders outside the original shortlist.

## Ask an agent

Configure [the local MCP server](agents.md) with `serve --horizon-replay`
and the same arguments in `$inputs`. The read-only tool
`review_benchmarks()` returns the same summary. Use `replay_horizons()`
for order detail. Match `study_id`, `reservation_set_id` and `evidence_id`
before joining the reports. Match `accounts.comparison_id` for a funded
comparison and `cash.review_id` for a cash study.

> For both cost schedules, did the profit forecasts identify any winners
> that the always-negative rule missed? Show missed winners and false
> positives. Compare original and corrected coverage. Give the completed
> sales, net wins, interval and index comparison. Separately report each
> funded account's return and drawdown. Flag any missing evidence.

Historical comparisons do not validate a model for live use. For
prospective evaluation, [register the schedule](study.md) and preserve
the original inputs and decisions before outcomes arrive.
