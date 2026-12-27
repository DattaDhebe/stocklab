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
- Accuracy, precision, recall, confusion counts and Brier score use
  known outcomes. Precision measures how many predicted rises came true.
  Recall measures how many observed rises the model called. A zero
  denominator gives null.
- `coverage` divides known outcomes by known plus unknown. Accuracy
  bounds count every unknown as wrong or right. Verified unfilled
  openings are outside the calculation. The bounds describe missing
  evidence and do not estimate sampling uncertainty.
- `non_rise` always forecasts probability zero. `prior` uses the
  predeclared constant probability when supplied. Both use the same
  known observations. A lower Brier score indicates a smaller mean
  squared probability error.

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
