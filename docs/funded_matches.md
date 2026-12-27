# Follow a forecast into a simulated account

Add `--positive-feedback --funded-horizons` to a [historical horizon
replay](horizons.md). This compares a forecast corrected using earlier
[recovered sales](recovery.md) (`refit`) with a second forecast that also
uses earlier errors on positive calls (`feedback`). Each can veto an
original positive call. Neither can promote a rejected name. The same
original ranks, gross projection and cost hurdle apply to both accounts.
The allocator never receives the isolated outcome.

## Read one comparison

Start with a JSON report from `replay-horizons`. This example prints both
profit forecasts' Brier scores on the **same sales** made by each simulated
account. Lower Brier scores indicate smaller squared probability errors.

```python
for case in report["funded"]["scenarios"]:
    if "funded_matches" not in case:
        continue
    sample = case["funded_matches"]["all"]
    print(case["cohort"], case["horizon"], case["costs"], case["review"])
    for name in ("refit", "feedback"):
        arm = sample[name]
        actual = arm["funded"]
        print(name, actual["completed"], arm["refusals"])
        for model, targets in actual["models"].items():
            print(model, targets["profit"]["brier"])
    change = case["feedback_vs_refit"]
    print(change["checks"] if change else case["feedback_last_common_close"])
```

The detailed match appears for the rank allocation, standard stops and
first-close issuer review. Without a notice input the review reads `none`.
That case cannot satisfy a comparison requiring first-close review.
Use `--scenario-grid` with a notice file and a split date for 96 scenarios
across two cohorts, two horizons, ordinary and doubled costs, three
allocations, two stop assumptions and two review times. Other variants
retain the account comparison without repeating the detailed match.

## Trace the denominator

`funded_matches.all` pools the cohort. `by_signal_year` groups the same
records by their original exchange date, even when the sale occurs in a
later year. A year boundary preserves cash and open positions. An explicit
cohort split starts a separate account.

| Field | Which offers enter |
| --- | --- |
| `full_pool` | All recorded shortlist offers, including abstentions. Missing dates appear separately under `missing_dates`. |
| `positive` | The original annual forecast passed its probability tests. |
| `agreed` | The annual forecast and this account's confirmation both passed. |
| `issuer_clear` | The account reached the offer and no applicable issuer notice blocked it. |
| `reserved` | The account set aside capital for an opening purchase. |
| `bought` | The purchase entered the account ledger. |
| `completed` | The account settled the entire position. |

The last five fields belong to each arm, `refit` and `feedback`.
Each stage counts its members in `offers` and summarizes their
**isolated** outcomes under that scenario's costs. For example,
`feedback.completed.offers` counts all settled feedback sales.
`feedback.completed.completed` counts the subset with an isolated sale
too. An independent full-budget purchase can fail the volume test while
a smaller account purchase succeeds. Pending windows, skipped offers,
unfilled orders and unresolved outcomes contribute no isolated return.

At every stage, `scored` counts isolated sales that completed with all
three forecasts. `unscored` counts all other offers at that stage.
`completed_without_model` identifies the subset that settled after an
abstention. The observed rise and win rates include those settlements.
The forecast scores and the `always_no_rise_accuracy_pct` control use
only the same `scored` sales.

Read `models.original`, `models.refit` and `models.feedback` at each
stage. A probability of at least 0.5 counts as a positive prediction for
that outcome. This scoring threshold is separate from the tests used to
admit a purchase.

| Field within each model | Interpretation |
| --- | --- |
| `sale_rise.accuracy_pct` | Percentage of correct price direction predictions, including correctly predicted non-rises. |
| `sale_rise.precision` | Fraction of `positive_calls` that rose, with the numerator in `correct_positive_calls`. No predicted rises gives null. |
| `profit.accuracy_pct` | Percentage that correctly classified positive net proceeds after the purchase debit, charges and settled income. Breakeven is a non-win. |

For example, compare `positive.models.refit.sale_rise.accuracy_pct` with
`positive.always_no_rise_accuracy_pct` before drawing conclusions about
selection. Both are null if there are no scored outcomes.

For each account, `statuses` partitions the original offers. `unreached`
marks an offer after the account halted. `refusals` retains the reasons
for skipped offers and unfilled orders. The detail display limit does
not affect these counts. `funded` scores the three frozen predictions on
this account's settled sales, including the other model's vetoes. Compare
each target's accuracy with `always_negative_accuracy_pct`. A price rise
and a net gain after charges and settled income can disagree.

## Explain a cash difference

`matched` joins the funded and isolated sales by signal date, ticker and
issuer. Its `changed` counts cover quantities, entry and sale dates,
prices, exit reason, charges and outcome signs. For this intersection
only, the net difference equals the gross size effect plus the gross
price and income effect minus the change in charges. The size effect
values the change in initial shares at isolated gross profit per initial
share. The remainder includes differences in sale timing. Empty matches
have null cash effects. These sums do not measure portfolio performance.

`feedback_vs_refit` compares the two funded accounts when both finish.
Its checks use unrounded results for higher and positive net profit,
positive expectancy, profit factor strictly above 1.5 and no increase
in maximum closing drawdown. Profit factor is unavailable without
losses. Inspect `benchmark_return_pct` and each account's
`excess_vs_benchmark_pp` on the same dates. A missing benchmark stays
unknown. If either account is incomplete, use `feedback_last_common_close`
and inspect the halt. The scenario's top-level `complete` refers to the
original and confirmed controls.

These historical sales overlap and can share issuers. They cannot
establish independent accuracy, promote a model or authorize trading.
