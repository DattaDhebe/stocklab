# Reading a frozen forecast comparison

Use the [forecast workflow](forecasts.md) to record probabilities before
entry. The audit asks two separate questions. Did the fifth close exceed
the simulated buy price? Did a purchase make money after its protective
stop, charges and any settled distributions?

[Trace a frozen pick](forecasts.md#trace-a-frozen-pick) to see the original
ranking and both grades on the same listing. The [benchmark dashboard](dashboard.md)
uses a separate historical screen and does not grade reserved forecasts.

For example, suppose a stock opens at 100.00, touches a stop at 98.00
and closes the fifth session at 102.00. With five basis points of
slippage the reference entry is 100.05. A forecast of a rise is correct
on price. A simulated sale at the stop loses money. This fictional
example explains why `direction` and `economics` can disagree.

## Start with the population

The original screen determines which listings have WATCH status. Every
one needs a probability from zero through one or an explicit abstention.
A missing recording leaves the entire session missing. A recording of
all abstentions counts toward coverage and produces no offers.

The audit checks four ordered lists of up to three names. Each uses
only scored WATCH listings. A tie goes to the alphabetically earlier
exchange-qualified ticker. A rejected or unfilled offer stays in place.

| List | Descending order | Eligibility |
| --- | --- | --- |
| `calls` | Probability of a rise | At least 0.50, inclusive |
| `rank` | Probability of a rise | Every score |
| `trend` | Close divided by the 200-session moving average | Every score |
| `momentum` | Volatility-adjusted 63-session momentum | A score and a usable momentum value |

`reservation_coverage` counts all elapsed signal dates and their WATCH
rows, including missing and pending dates. The outer forecast report also
counts original rows excluded from WATCH. Review its decision coverage
for gaps in the supplied universe. A complete set of recordings alone
cannot establish that a historical listing or price was available.

The primary schedule, `disjoint`, takes the first eligible entry and
reserves five sessions. The next eligible entry must follow the full
fifth session. Empty, missed and stopped windows occupy the same span.
`all` also includes overlapping windows. The two schedules share evidence.
Never pool them or add results across lists and cost assumptions.

## Check how often the list changes

Compare `listing_continuity.rank.top_1` and `listing_continuity.rank.top_3`
within either schedule. The same fields exist for `calls`, `trend` and
`momentum`. Both cost scenarios use the same selections. Every
recorded place counts, including pending and subsequently unfilled
offers. With no recorded dates, `listing_continuity` is null.

StockLab pairs the exchange-qualified ticker with its issuer at the
original decision. A renamed stock can count as two listings for one
issuer. A symbol reassigned to another company starts a new listing.
The record ID changes with the date and never identifies a company.

| Previous list | Current list | Retained | Added | Departed | New fraction |
| --- | --- | ---: | ---: | ---: | ---: |
| A, B, C | B, A, C | 3 | 0 | 0 | 0 |
| B, A, C | A, D | 1 | 1 | 2 | 1/2 |
| A, D | Empty | 0 | 0 | 2 | Unavailable |

In the first row the leader changed and the three names stayed the
same. In the second, only two names qualified. Divide additions by
the **current** number of places. The aggregate `new_fraction` uses
total additions divided by `compared_places`. The first recorded list
counts toward `selected_places` and distinct names only. A recorded
abstention is an observed empty list.

Each schedule compares consecutive recorded decisions within that
schedule. A missed decision leaves a gap. Check `gap_comparisons` for
the number of comparisons across gaps. Each displayed window shows
`continuity` against the preceding recorded decision in `all`, even
if that decision falls outside the display limit. Check
`previous_signal_date` and `missed_between`. Missing, open and first
recorded dates have no comparison.

### Compare instrument assignments

With [dated assignment starts](evidence.md#record-instrument-assignment-changes),
compare `assignment_continuity` with `listing_continuity` in each schedule.
Each assignment is identified by venue-qualified ticker, issuer and
effective start. The mapping comparison uses only information available
at the original signal. Rankings, simulated sales and issuer totals stay
the same.

For example, a stock leads on two dates under the same ticker and issuer.
If a new assignment began between the signals, the two first picks count
as one listing, one issuer and two assignments. The second observation
retains the listing but records one assignment departure and one addition.

Read `known_places`, `unknown_places` and `distinct_assignments` for
the selected depth. A missing start on either list withholds that
comparison. A fully mapped first pick can still be compared when another
name in the top three is unknown. A window shows the start in
`selections[].assignment_from`. If no assignment history was visible
on recorded dates, the schedule's `assignment_continuity` is null.

### Check dependence on one issuer

Read `issuer_outcomes.normal.calls.top_3` alongside `doubled` on the
same schedule. Only mature offers enter these counts. Check the
completed, skipped, unfilled and unresolved counts before comparing
the number of issuers offered with the number that supplied sales.

- `largest_completed_share_pct` measures the largest issuer's share of
  completed sales by count. `equal_issuer_win_rate_pct` averages each
  issuer's net win rate with one vote per issuer with completed sales.
- `omit_one_win_rate_range_pct` removes each issuer's completed sales
  in turn and gives the lowest and highest remaining win rates.
  `omit_one_remaining_min` is the smallest remaining sale count. The
  range needs two issuers with completed sales. Both win statistics
  are unavailable while the schedule's economics are blocked.

The calculation keeps every other fill fixed. It measures sensitivity
to concentration. It cannot establish independence, estimate cash
turnover or replace a funded portfolio replay.

## Read a result

Start with `disjoint.coverage` for the number of mature, missed and
pending dates. Check `disjoint.offers` for the number of recorded
selections in each list. A window matures at its fifth decision time.
Pending offers never enter realized results.

### Direction

`disjoint.direction.normal.scored` covers every scored row in recorded
mature windows. Replace `scored` with a list name to inspect that subset.
Both `normal` and `doubled` use raw prices in the exchange's quote units.
Slippage is respectively five or ten basis points with decimal arithmetic.
This is a price comparison without a quantity or queue simulation.

All five sessions need positive-volume bars, consistent identities and
reviewed action coverage. Any corporate action during the five sessions,
an unverifiable opening or a missing bar leaves direction unknown. A
confirmed opening outside the entry band or risk limits is unfilled.
An exact tie between fifth close and slipped opening counts as a non-rise.

- `positive_predictions` and `negative_predictions` include every score
  in the subset. `known`, `unfilled` and `unknown` partition those scores.
- Accuracy, precision, recall, specificity, balanced accuracy, confusion
  counts and Brier score use known outcomes. All rates are fractions from
  zero to one. A zero denominator gives null.
- `coverage` divides known outcomes by known plus unknown. Accuracy
  bounds count every unknown as wrong or right. Verified unfilled
  openings are outside the calculation. The bounds describe missing
  evidence and do not estimate sampling uncertainty.
- `non_rise` always forecasts probability zero. `prior` uses the
  predeclared constant probability when supplied. Both use the same
  known observations. A lower Brier score indicates a smaller mean
  squared probability error.

#### Check both classes

Read the four counts together. They sum to `known` for each forecast
or control. A probability of exactly 0.50 counts as a predicted rise.

| Forecast | Fifth close above slipped opening | Fifth close flat or lower |
| --- | --- | --- |
| Rise | `true_positive` | `false_positive` |
| Non-rise | `false_negative` | `true_negative` |

`missed_rises` equals `false_negative`. Use the `scored` population
for this check. The `calls` list excludes negative forecasts, so its
recall cannot tell you how many rises the wider model missed.
Abstentions, missing recordings, pending windows, unfilled openings
and unknown paths add no missed rises.

Precision measures the share of predicted rises that came true. Recall
measures the share of observed rises correctly predicted. Specificity
measures the share of observed non-rises correctly predicted.
`balanced_accuracy` averages recall and specificity, giving each class
equal weight. It is null unless both classes occur.

For example, take ten fictional observations with two rises. A model
that always predicts a non-rise has accuracy 0.80 and misses both rises.
Its recall is 0, specificity is 1 and balanced accuracy is 0.50.
Precision is null because the model predicted no rises.

The [archived direction review](direction.md) uses the same counts for
its model and controls on its own integer-tick price paths. Compare
`non_rise` with `half`, which always predicts a rise at 0.50. An
unavailable annual prior has zero scored observations and null rates.
The optional recent-error comparison keeps the original labels for
each slippage case.

### Simulated money

`disjoint.economics.normal.calls` is the primary after-cost result.
Each offer receives a fixed budget of one tenth of the reference
capital in local currency. The [economic simulator](economics.md)
sizes each purchase using actual simulated opening prices and applicable
lots, fees and limits. The doubled case recomputes quantities and gates.
Idle slots and confirmed unfilled offers contribute zero. There is no
compounding or transfer of unused funds between slots.

The hit rate divides strictly profitable completed sales by all completed
sales, including break-even sales. Expectancy uses the same denominator.
Profit factor divides total gains by absolute losses and is null without a
loss. Rates are fractions except `wilson_95_pct`, which is in percent.
Repeated issuers and market conditions can make that interval too narrow.

`calls_minus_per_session` compares the total net amount for calls with
each alternative, including zero-return cash. It subtracts decimal
amounts before dividing by the number of mature sessions. Sessions with
no offers stay in that denominator.

Read `economics_blocked_by` when `economics` is null. An empty mature
schedule, missing charges, a missed mature recording or an unsettled
selection in either cost case withholds the schedule's monetary results.
`execution_counts` still shows completed, unfilled, skipped, unresolved
and idle counts for recorded mature sessions. An unknown price for a
name outside every list affects the wider direction review only.

### Match the fifth close to the sale

Open `disjoint.price_outcomes.normal.calls` to see how each price
outcome relates to the fill for that same offer. The comparison is
available for all four lists, both cost assumptions and both schedules.
The wider `direction.scored` population includes names outside those
lists and has no corresponding set of simulated purchases.

Each recorded mature offer appears once in `by_direction`. The five
rows are `rise`, `flat`, `fall`, `unknown` and `unfilled`. Each shows
the number offered and counts of completed, unfilled, skipped and
unresolved simulations. Completed sales split into wins, losses and
break-even results. A known rise can have an unfilled purchase if the
budget cannot buy one lot. A missing fifth bar can leave an earlier
stop sale in the `unknown` row. A bar filed under the wrong session or
ticker also leaves the price path unknown.

- `matched_sales` counts only completed sales with a known fifth-close
  direction. Compare this count with both `offered` and `completed`.
- `correct` counts matched forecasts that called a rise at 0.50 or
  above, or a non-rise below 0.50, and got that outcome.
- `correct_but_lost` counts those correct forecasts with strictly
  negative net cash. A correct non-rise can still lose money on a
  simulated long purchase in a comparison list.
- `stopped_then_rose` counts stop sales where the fifth close exceeded
  the slipped purchase price, regardless of the forecast. In the opening
  example, the same offer contributes to both this count and
  `correct_but_lost`.

When `amounts_available` is true, each row shows `gross_after_slippage`
including settled distributions, explicit `costs` and `net` in local
currency. Add the five net amounts to reconcile the corresponding
economic result, including sales without a known fifth close. The
simulator uses decimal amounts before reporting numbers. Empty rows
contribute zero. If the schedule withholds economics or a group's
gross amount is unavailable, all three amounts in that group are
null. Counts remain visible. Check the schedule's coverage for missed
recordings, which have no attributable offers.

For one issuer, `track_record.price_outcomes.normal.scored` pairs every
mature scored opportunity on its disjoint schedule. Use `calls` for the
positive subset or `doubled` to stress costs. These groups are independent
of three-name list membership. Each follows its corresponding issuer
net eligibility, including missing mature recordings, uncertain identity
and unresolved allocations.

## Python integration

`freeze_shortlists(watch, probabilities)` returns the four ticker lists
for a complete original WATCH cross section. `audit_shortlists(market,
schedule, capital=100000.0, prior=None)` accepts a dated evidence market
and a dictionary keyed by original signal dates as Python `date` objects.
Supply every elapsed date, using `None` for a missed recording. Recorded
values contain exactly `probabilities` and `shortlists`. The audit
reconstructs each screen and checks the lists. The caller must separately
verify the schedule, original probabilities, capture times and custody.
The calculations perform no training, trading or model promotion. All
accuracy and forward-evidence claims remain unverified.
