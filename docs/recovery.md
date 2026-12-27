# Did a later price gap hide an earlier loss?

Suppose a stock hits its stop in October and a December price is missing.
The [standard historical replay](horizons.md#replay-the-original-ranked-stocks)
requires observations for every scheduled session. That rule can exclude
a sale that finished weeks before the gap.

Use `--recover-sales` to study these exclusions separately. It adds
`recovery` to both the 15-session and 90-session results. The original
rank, forecasts, full-window summaries and forward grades stay unchanged.

## Try a fictional interruption

Run this Python example after [installation](../README.md) in a new
directory. The generated US book has no December 17 price for
`XNAS:ALPHA`. The review keeps the stock's later quotes out of any
interrupted sale.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--market", "us", "--format", "interrupted", "--output", "gap")
inputs = ["--evidence", demo["evidence"], "--selector", demo["selector"],
          "--as-of", demo["as_of"], "--book", demo["book"], "--study-id", demo["study_id"]]
book = lab("review-forecasts", *inputs)
report = lab("replay-horizons", *inputs, "--recover-sales", "--funded-horizons",
             "--reservation-set-id", book["reservation_set_id"])
audit = report["positional"]["recovery"]
print("Missing date", demo["gap_date"])
for cost in ("normal", "doubled"):
    extra = audit["interrupted"][cost]
    sample = audit["comparison"][cost]
    print(cost, "extra losses", extra["losses"], "unresolved", extra["states"]["unresolved"])
    print("Sales before and after", sample["original"]["completed"], sample["expanded"]["completed"])
    print("Profit calls", sample["expanded"]["models"]["refit"]["profit"]["positive_calls"])
    print("Change in profit error", sample["expanded"]["refit_minus_earlier"]["profit"])
for row in audit["details"]:
    print(row["ticker"], row["signal_date"], row["normal"]["reason"], row["first_gap"])
```

The 90-session results illustrate how two cost assumptions change the sample.

| Cost assumption | Sales with complete windows | Additional sales | Additional losses | Known opening refusals among interrupted cases | Unresolved holdings | Expanded sales |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Normal | 2 | 4 | 4 | 0 | 1 | 6 |
| Doubled | 2 | 3 | 3 | 1 | 1 | 5 |

The four additional normal-cost sales hit their stops in October.
A fifth holding was still open when the data stopped. At doubled costs
one attempted entry failed its price test. The fictional profit model
made zero positive calls on the expanded sales. It classified the losses
correctly, yet it identified no winners. Such a result provides no
evidence of a profitable stock picker.

## Check what was knowable

- A simulation starts with the original ranked offer, position budget,
  stop, target, charges, participation limits and exit rules. A refusal
  at the signal or an observed opening remains a refusal.
- Stop at the first unusable session. A missing first open, an unsold
  holding or a blocked exit without a successful retry leaves the outcome
  unresolved. The last visible close cannot substitute for a sale.
- Use claims available by the scheduled terminal decision. A withdrawal
  can invalidate a price. Price receipts, action reviews or dividend
  confirmations arriving after the last intact decision cannot rescue a
  sale that depends on them. A later, disjoint ticker assignment can be
  separated only when the original listing has an explicit end. An
  overlapping identity remains ambiguous.
- Check `original_exclusion` and `first_gap` in `recovery.details`.
  These details cover interrupted offers. The ordinary `details` section
  still covers the full replay. `--detail-limit 0` hides individual rows
  without changing totals or the evidence ID. The two limits apply separately.
- A label enters the separate fit only after the original window ends
  strictly before a later signal. An early exit never advances the learning
  date. Only normal-cost, scored, completed sales supply training errors.
  The [date weights and minimum sample](horizons.md#learn-from-earlier-forecast-errors)
  remain fixed. This short demo never meets them.

## Separate a larger sample from a better forecast

Use `recovery.interrupted` for the extra cases and `recovery.expanded` for
the combined independent simulations. Each cost case reports wins, losses,
coverage, a Wilson interval, returns and matched benchmark observations.
The benchmark runs through the full scheduled window. Overlapping sales
can make intervals too narrow. The figures describe separate simulated
positions with their own budgets.

Read `recovery.comparison.normal` and repeat for `doubled`.

1. Compare `original.models.earlier` with `expanded.models.earlier`.
   The forecast rule is the same. Only the set of observed sales changed.
2. On `expanded.models`, compare `earlier` with `refit`. Both face the
   same sales. Check the frozen forecast and training prior alongside them.
   Brier error is the mean squared probability error. Lower is better.
   Read sale-price and profit errors separately. Count positive calls and
   correct positive calls before interpreting classification accuracy.
3. Check `expanded.support`. Before sufficient history accumulates, the
   adjustment falls back to the frozen forecast. `refit_only` counts
   sales where only the expanded fit was active. `raw_statuses` includes
   model abstentions. A sale without a forecast cannot enter the paired score.
4. Inspect `expanded.refit_minus_earlier.profit`. The bounds allow each
   unresolved case to stay unfilled or finish with either outcome. Negative
   changes favor the refit. If the range crosses zero, missing results can
   reverse the comparison. The bounds hold forecasts fixed, supply no
   labels for training and carry no confidence level. Without graded sales
   the observed change is unavailable.
5. Check each signal year in `recovery.comparison.by_signal_year`, including
   partial years. Inspect both cost cases. A favorable pooled result alone
   cannot establish a reliable improvement.

## Compare the same funded decisions

Add `--funded-horizons` to include an independent `refit` account alongside
the [original and confirmed accounts](confirmation.md). The refit can veto
an original offer. Its gross estimate for sizing remains the original one.
`recovery.confirmation_changes` counts decisions before funding and includes
projected offers whose outcomes are pending. These counts can differ from
actual simulated purchases.

Check `refit_vs_confirmed` for net changes and drawdown differences in
percentage points. A positive drawdown change means a larger decline.
A halt in either account leaves this comparison unavailable. Inspect
`refit_last_common_close` and each account's halt reason. The existing
`complete` field covers the original versus confirmed pair.

For a connected agent, enable `--horizon-replay --recover-sales` at
[server startup](agents.md) with the same inputs. Call `replay_horizons()`.
This historical sensitivity check cannot authorize trading, qualify a model
or establish forward accuracy.
