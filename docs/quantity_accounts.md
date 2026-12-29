# Does order size change the probability of covering costs?

Add `--quantity-model --funded-horizons` to
[`replay-horizons`](horizons.md) to test a size-dependent estimate
against the [recovered forecast](recovery.md). The comparison uses
historical simulated purchases. It cannot validate accuracy, change the
original ranking or authorize a trade.

For the read-only agent tool, start `serve` with the same inputs and
`--horizon-replay --quantity-model --funded-horizons`. For a hypothetical
share count at a specific signal, use `pick-stocks --order-size N` with
the dated book. Shared accounts always calculate their own quantities
from the cash and exposure at each close.

## Follow the closing proposal

The `refit` account retains its original decisions. The `quantity`
account starts with identical rules. Both use the same issuer review,
annual and refit probability checks, stop allowance and original gross
return hurdle. Only a positive, affordable whole-lot proposal clearing
those checks receives an order-size estimate.

The estimate keeps the refit probability of a price rise. It multiplies
that probability by the weighted fraction of earlier rises that would
cover the proposed order's costs. The annual sample uses only complete
sales whose observation windows ended before that year. Refused purchases
and unresolved sales supply no return. The estimate uses the signal close
and the proposed share count. A later split can change the executed share
count without changing the forecast.

Before adding a date to the annual sample, StockLab checks each sale
or refusal against the original listing, prices and available volume.
For example, if the stock hit its stop on session two, a sale at the
target on session eight cannot become a training win. The entire date
is rejected if a receipt, issuer, release date or exact price ratio
changes during the check. A verified sale before a data gap can still
count once its full 15- or 90-session window has elapsed.

For admission, the quantity account requires the **doubled-cost**
probability to exceed the annual net-profit prior, even in an ordinary
cost simulation. A tie or lower estimate produces `quantity_veto`.
Insufficient support produces `quantity_unavailable` and withholds the
account comparison. The account never treats an unavailable forecast as a
zero probability.

With `rank`, a failed proposal retains its correlation slot. `skip` and
`optimize` can use the remaining capacity for a different original offer.
Each ordering tests its own sizes, up to the original three names. Only
the chosen ordering enters the counts. Accounts across cost cases can
reserve different quantities and select different signals.

## Compare forecasts on identical purchases

In each `funded.scenarios` row, inspect `quantity_audit.refit` first.
It measures predictions on the control account's purchases. Then inspect
`quantity_audit.quantity` on the filtered account's purchases. Each audit
includes `all`, `by_signal_year` and three time slices relative to the
first planned signal year. `warmup` covers that year, `main` the next two
and `follow_up` the fourth. A year boundary alone never resets cash.

| Field | Interpretation |
| --- | --- |
| `proposed` | Sizes reaching the extra check after ordinary hurdles. |
| `stressed_gate` | Counts above, equal to or below the prior and unavailable. `stressed_vetoed` combines ties and lower estimates. `stressed_unsupported` counts unavailable estimates. In `refit`, these show what the additional check would have done on the control's sizes. |
| `issued` | Reservations. Counts reconcile to `unfilled`, `pending`, `open`, `unresolved` and `completed`. |
| `scored` | Completed purchases with all three estimates under that scenario's costs. `unsupported` counts completed purchases missing an estimate. `wins` covers all completions and `scored_wins` only the scored subset. |
| `brier` | Mean squared probability errors for `quantity`, `refit` and `prior` on those same scored purchases. Lower is better. |
| `lower_brier`, `no_higher_brier` | Exact comparisons of quantity against refit, null without scores or if any completed sale lacks a score. |

`last_proposals` shows the account-cost estimate in `actual` and the
double-cost estimate in `stressed` for the displayed scenario. The detail
limit leaves counts and calculations unchanged. Compare ordinary and
stressed results separately. The target is a positive net result after
costs and any settled income.

## Explain the cash change

`quantity_vs_refit` compares separately financed paths. Inspect net
profit, expectancy, profit factor, closing drawdown, benchmark excess and
exposure alongside sample size. For incomplete paths, use
`quantity_last_common_close` and check the halt or pending holdings.
The scenario's `complete` field refers to the original control pair.

Ordinary scenarios also contain `fixed_fill_stress.refit` and
`fixed_fill_stress.quantity`. For each account, keep both raw prices,
share counts, dates and distributions fixed. Increase slippage on both
legs and calculate the doubled invoices on those new turnovers, including
rounded taxes and any shared session charges.

1. Add the signed `slippage_effect` and `fee_effect` to `ordinary_net`
   to get `fixed_net`.
2. Add `remaining_effect` to get the independently replayed `doubled_net`.
   The `contributions` object splits this residual across removed, added
   and shared signal-date purchases. Shared purchases can change size or
   exit timing.

The fixed calculation measures cost sensitivity. It cannot establish
that the original quantity was still affordable or executable. A missing
or interrupted account withholds the full reconciliation. Overlapping
sales and repeated use of historical dates require independent review.
