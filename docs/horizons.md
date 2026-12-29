# Compare two holding periods on the same stocks

A five-session direction forecast asks whether the fifth close will
exceed the entry price. A stop or target can close a position much sooner
than its maximum holding period. Stock Pick Lab can record two additional
estimates for each ranked stock.

| Profile | Maximum sessions from entry | Recorded estimates |
| --- | ---: | --- |
| `swing` | 15 | Higher sale price, net gain, signed gross return |
| `positional` | 90 | Higher sale price, net gain, signed gross return |

**Both longer horizons remain ungraded in forward research.**
You can [simulate historical exits](#replay-the-original-ranked-stocks)
without changing the five-session evaluation, original ranking or accounts.

## Compare forecasts with simple rules

Use [the historical benchmark report](benchmarks.md) to review all
four horizon and cost combinations together. `--benchmark-summary`
and the read-only `review_benchmarks()` tool report observed wins,
paired forecast scores, missing openings, excluded paths and the
effect of later corrections. The report uses all recorded offers
even when `--detail-limit 0` hides individual orders.

## Compare cash forecasts

In the development checkout, use the [two-stage replay](two_stage_cash.md)
to separate opening probability from net cash on completed sales. Use the
[participation replay](participation_cash.md) to test an additional market
input. Both preserve the original proposals, compare 15 and 90 sessions
and repeat at doubled costs. Choose one comparison per run.

The [order dashboard](order_review.md) shows the paired cash change next
to forecast error. The eight cases in `--cash-summary` use the same
cutoffs. If a signal predates the split but its scheduled end reaches or
crosses it, both evaluation periods exclude it. The extra `signal_only`
view in the two-stage report illustrates the effect of that exclusion.

Use `swing.ordering` and `positional.ordering` in the cash summary to
[compare the full pool](two_stage_cash.md#when-a-better-ranking-keeps-the-same-leader)
on both sides of the split. A date can contain a clear winner but only
one positive forecast. Check how often the model could choose among
several positive forecasts before attributing a cash result to ranking.

## When displayed prices tie

With dated evidence, a split, bonus or dividend can leave earlier prices
with recurring decimals. Near a trend boundary StockLab checks the
original quotes and adjustment ratios before deciding whether a close
or moving average is strictly higher. Equal averages alone cannot trigger
a trend entry or reversal. The comparison can therefore differ from what
two rounded chart labels suggest.

The stop-width limit is inclusive. A close of 100 and a stop of 90
meet the 10% screen limit. If the modeled purchase instead costs 100.10,
the same stop is more than 10% below entry. The simulated order can be
refused even when the screen passed. For a stop at the rounding boundary,
the paper plan checks the original range history again. Cost reservations
still use the recorded order price. Keep archived studies with the
software version that produced their receipts.

In the development checkout, the original prices and adjustment ratios
also determine the true ranges used for stops, targets and the optional
extension limit. For example, if a split leaves the exact stop just
below 96, a low of 96 does not touch it even when the displayed stop
rounds to 96. The simulator checks the original levels and each later
adjustment before accepting a completed sale. A detached receipt must
have one consistent sequence of adjustments across all ex-dates.

## Try a disagreement

After [installing the CLI](../README.md#try-a-fictional-market), run the
following in a new directory. All companies, weights, prices, timestamps
and training counts are fictional.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--format", "horizons", "--market", "us", "--output", "periods")
inputs = ["--evidence", demo["evidence"], "--selector", demo["selector"],
          "--book", demo["book"], "--study-id", demo["study_id"]]
screen = lab("pick-stocks", *inputs, "--as-of", "2025-12-24",
             "--horizon", "swing", "--horizon-filter", "disagree")
for row in screen["matches"]:
    current = row["current"]["forecast"]
    print(row["ticker"], current["model_rank"], current["probability"])
    for name, estimate in current["horizons"].items():
        print(name, estimate["judgment"], estimate["profit_probability"],
              estimate["sale_rise_probability"], estimate["expected_gross"])
    print("Change in percentage points", row["horizon_changes"])

audit = lab("review-forecasts", *inputs, "--as-of", demo["as_of"])
print("Mature five-session dates", audit["mature_dates"])
print("Longer sale grades", audit["horizons"]["swing"]["graded_sales"])
```

The US example includes `XNAS:SPL_THIN`. Its five-session rise estimate is
0.40. It remains in the direction ranking. The swing estimates pass the
illustrative conditions and the positional sale-rise estimate falls below
0.50. This disagreement carries no performance claim.

### Ask an agent

Use the same evidence, book, study ID and date to [start the server](agents.md).
Then call `pick_stocks(horizon="swing", horizon_filter="disagree")`. The
server reads the selected book at startup. Clients cannot replace it.

- `horizon` selects the recorded direction model's original top three,
  in rank order. Below-half scores keep their slots. Only names with a
  recorded direction score can rank. An abstention in either longer model
  leaves that name in place.
- `horizon_filter="kept"` finds passing estimates. `removed` finds
  failed conditions. `abstained` covers missing inputs. `disagree` requires
  both estimates to be available and only one to pass. Select a particular
  failure using `profit_above_sale_rise`, `below_prior`, `at_prior` or
  `below_half`.
- Inspect `current.forecast.horizons` and `previous.forecast.horizons`.
  `horizon_changes` compares recorded judgments, probability changes and the
  signed gross return change in percentage points. It stays null when
  either ranked observation is missing or the issuer changed. The original
  five-session estimates and [prior sale filters](picks.md#check-the-last-sale)
  keep their meanings. An unrepresentable gross change is null with
  `gross_change_reason="outside_numeric_range"`.

## Freeze your own profiles

Start a new [forecast book](forecasts.md#freeze-the-experiment). Add
`--horizon-models local.horizons.json` to `prepare-forecasts`.
The demo creates `periods/demo.horizons.json` as a complete format example.
Keep this input, the book and its original installer private. The plan
stores the validated coefficients. Save the returned `study_id`
separately. The CLI omits the coefficient bundle from its preparation
summary. A refit requires a new study.

Supply numeric JSON. The top-level object has `format` equal to 1 and
`models` with exactly `swing` and `positional`. Each profile requires
the following fields.

| Fields | Meaning |
| --- | --- |
| `horizon_sessions`, `model_id` | 15 or 90 as appropriate and a distinct 64-character lowercase hexadecimal identifier for the external model |
| `trained_through`, `released_on` | Local dates in YYYY-MM-DD order. Training must finish by release and release by the base session. |
| `completed`, `distinct_dates`, `cohort_span_days` | At least 300 completed training sales on 120 dates spanning at least 1,095 days |
| `sale_rise`, `profit`, `gross` | Three linear projections, each with an intercept followed by six slopes |
| `sale_rise_prior`, `profit_prior`, `gross_prior` | Separate historical means. Gross return is a signed fraction. |
| `sale_rise_weight`, `profit_weight`, `gross_weight` | Fixed fractions from zero to one for retaining each projection's difference from its own mean |

Use the six [scaled price measurements](stops.md#what-the-two-models-see)
in table order. The inputs stop at the original decision close. Clip each
raw probability to the interval from zero to one. For each response return
`prior + weight × (projection − prior)`. Signed gross return can be
negative and has a lower bound of −1 after weighting. A value of 0.02
means a gross return of 2% before costs. It is separate from the net-win
probability.

The implementation checks the supplied metadata and freezes the profiles
across calendar years. It cannot verify the training population, model
origin, freshness, reliability weights or calibration. Use only outcomes
released by the training cutoff, including the whole 15- or 90-session
delay for an early exit. Estimate weights on earlier observations and
keep the final evaluation untouched.

## Read a reservation audit

Follow the usual [recording steps](forecasts.md#record-each-signal).
No extra scores go in the request. Both forecasts, issuer, input digest
and model rank go into the same reservation before the eligible opening.
Replay checks every original row and recalculates both estimates. Changed
inputs, reordered listings or edited estimates invalidate the record.

The model rule rejects a profit estimate greater than the sale-rise
estimate. Then profit must strictly exceed its own training mean and
sale-rise probability must reach 0.50. This is a research assumption.
Distributions can make a flat or lower sale profitable.
Comparisons use decimal projections before conversion to display numbers.
Use `profit_probability_exact` and `sale_rise_probability_exact` to audit
a close decision. These strings preserve the computed values for the
parsed coefficients and scaled features, including differences too small
to display in the rounded changes.

`review-forecasts` reports missing, open and empty dates separately.
Each horizon counts judgments and recorded dates without a passing
estimate, including empty rankings. `elapsed_windows` and `pending_windows`
count listing forecasts by the number of subsequent supplied sessions.
Use `registered_elapsed_windows`, `registered_pending_windows` and
`outside_calendar` to partition all reservations by their original scope.
`outside_calendar_elapsed` counts out-of-scope forecasts whose dates have
since passed. An appended session cannot extend the original registration.
No elapsed date proves a fill. [Estimate coverage](forecast_capacity.md)
before committing to a long study.

## Replay the original ranked stocks

This fictional book starts early enough for both windows to finish.
Run the following example in an empty directory. The second command
checks the recorded forecasts. The third simulates exits using exactly
that set of reservations. Save the reservation ID separately to detect a
changed set in later runs.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--format", "horizon-replay", "--market", "us", "--output", "historical")
inputs = ["--evidence", demo["evidence"], "--as-of", demo["as_of"],
          "--selector", demo["selector"], "--book", demo["book"], "--study-id", demo["study_id"]]
audit = lab("review-forecasts", *inputs)
report = lab("replay-horizons", *inputs, "--reservation-set-id", audit["reservation_set_id"],
             "--detail-limit", "2")
print("Missed dates", report["missed_dates"], "Decision coverage", report["decision_coverage"])
for name in ("swing", "positional"):
    assert audit["horizons"][name]["accuracy"] is None
    section = report[name]
    print(name, "Pending", section["pending"], "Changed", section["changed_observations"])
    for vintage in ("original", "latest"):
        view = section[vintage]
        print(vintage, "Excluded", view["excluded_paths"], view["gap_reasons"])
        for cost in ("normal", "doubled"):
            for group in ("all", "kept"):
                result = view[cost][group]
                print(cost, group, result["wins"], "net wins in", result["completed"],
                      "sales", result["states"], "Matched", result["benchmark"]["matched"])
```

In each `original` and `latest` view, `gap_reasons` counts the first
failure for each excluded path. The detailed `session_gaps` list includes
every affected date, even after an early exit. Compare `gap_sessions`
with `session_gap_reasons`. Two problems on one date count as one
affected session and two reasons. These counts cover all offers in the
group, including details omitted from display. Overlapping forecasts can
count the same exchange date more than once.

Try `2025-10-01` for both commands' `--as-of` value to see the shorter
window finish first. For agent access add `--horizon-replay` to
[`serve`](agents.md#compare-forecasts-and-recent-reports) with the same
inputs. The CLI and MCP tool use the same calculations.

Use [`--release-before YYYY-MM-DD`](release_review.md) to test the earlier
period with only forecasts whose full windows ended before a local date.
Compare this with the signal-date grouping and check how many early sales
would otherwise enter the results. Funded accounts get a separate rerun.

Use [`--profit-review`](profit_review.md) to compare the original swing
exit with an attempt to sell after the first profitable close and a
model that chooses between them. The comparison leaves the original
grades and funded accounts unchanged.

Add [training spacing](training_spacing.md) to test one training
window per issuer while scoring every original offer. Before a
simulated sale can teach a later correction, StockLab checks the
recorded quantity, timing, costs and proceeds against its original
execution window. Ordinary costs and doubled costs can lead to
different quantities and exit dates. Each must match its own evidence.

Use the [order review](order_review.md) to see the proposed shares and
fees before a refusal. The optional gross return correction tests
whether better estimates with the same votes change funding after costs.

### Check what changed

A purchase can be refused at doubled costs even if it filled at normal
costs. An unpriced or blocked sale remains unresolved. StockLab checks
refused openings against the dated replay before using the paired
outcomes for learning. Booked exits with share counts must also agree
with the fixed levels, time of entry, share changes, income and slippage.
Compact labels without those quantities cannot verify those cash flows.

- `original` uses the evidence available by each window's scheduled final
  decision. `latest` includes corrections received through the requested
  cutoff. A withdrawal can affect different windows at different times.
  Neither view reranks stocks using later prices.
- A window stays pending until all 15 or 90 sessions have elapsed, even
  after an early exit. Missing prices, unresolved actions, calendar gaps
  and changed identities can exclude an elapsed path. Check
  `excluded_states` and `excluded_completed` for sales outside the sample.
  A label timestamp alone cannot establish that the full path was available.
- `all` covers the recorded ranked names with complete paths. `kept`
  restricts that group to the original passing estimates. Compare the
  counts before interpreting the rates. A filter can leave no sales.
  A missing rate is unknown.
- `details` contains the last rows ordered by signal date and then rank.
  Use `--detail-limit` from 0 to 100 per horizon (default 20). A page can
  start partway through a date. The limit never changes the totals or
  `evidence_id`. Check `attempts` for opening gaps, blocked sales and
  capped prices, and `adjustments` for changes to shares and levels.

### Interpret the simulation

Each listing has its own copy of the study budget. The next session is
day one. Both the opening price and simulated purchase must stay within
0.5% of the adjusted signal close. The study checks the stop, target,
10% entry risk limit, lot size, price limits and a 1% volume cap.
An opening through a target caps the sale price. Otherwise a bar touching
both levels tests the stop first. A gap below the stop can worsen the
exit. A blocked target can carry forward to a later opening. A blocked
stop or an unavailable final sale leaves the outcome unresolved.

Normal and doubled costs each apply their own slippage and local charges,
so even the number of completed sales can change. A sale rise compares
the split-adjusted sale value with the purchase value before fees and
cash distributions. A win requires strictly positive net profit after
charges and supported settled distributions. `profit_forecast` and
`sale_rise_forecast` compare scored probabilities with their own recorded
priors using Brier scores. A correct loss forecast is still a losing sale.

The benchmark holds for the whole window. Fixed index fees use the full
study budget as the reference notional. Compare only matched sales.
Overlapping observations can make the descriptive Wilson interval too
narrow. These independent positions have no shared portfolio return or
drawdown. Daily prices cannot prove a fill or the intraday sequence.
This report cannot establish forward accuracy or authorize a model change.

To see how overlapping purchases compete for the same cash, add
`--funded-horizons` and read the [separate account comparison](confirmation.md).

If a price gap after a sale removed it from the original sample, use the
optional [pre-gap sale review](recovery.md). This leaves both existing
summaries intact and keeps unresolved positions visible.

### Wait for a target refusal receipt

The default model treats a blocked target as a standing instruction
that can retry at the next session's open. To test a strategy that
first needs to learn of the refusal, add `--retry-after-receipt` to
`replay-horizons` or `serve --horizon-replay`. Using the earlier example,
compare the same frozen reservations under both timing assumptions.

```python
delayed = lab("replay-horizons", *inputs, "--retry-after-receipt",
              "--reservation-set-id", audit["reservation_set_id"])
assert report["evidence_id"] != delayed["evidence_id"]
for name in ("swing", "positional"):
    print(name, delayed[name]["retry_timing"]["original"]["normal"])
```

The first blocked target bar's receipt is the earliest time the
simulation can know the refusal. A retry requires a later session whose
opening is **strictly after** that receipt. For example, a refusal
received at Tuesday's 09:30 opening rules out that opening even when
Tuesday has ample volume. The next eligible opening can improve or
worsen the sale. The target cap, adjusted share count, slippage, fees
and volume limits still apply. A blocked stop, a stop breach while a
retry is unavailable or a missing final exit remains unresolved.
No retry extends the original 15- or 90-session horizon.

Inspect `target_trigger_day`, `target_refusal_received_at`, `retry_days`
and `retry_opened_at` in the sale details. Each retry attempt records
its exchange opening and whether it followed the first refusal. A
liquid but premature opening has `blocked_by` set to
`target_retry_not_yet_known`. Later failed attempts never reset the
first refusal clock. `label_available_at` keeps the original maturity
and evidence requirements for learning from completed sales.

Read `retry_timing` separately for `original`, `latest` and, when enabled,
the expanded `recovery` sample, under both cost assumptions. `reviewed`
includes all elapsed offers, even paths excluded from performance.
`premature_openings` counts all retry openings at or before the receipt,
including illiquid ones. `delayed_offers` counts offers with at least one
otherwise executable opening withheld for timing. `blocked_targets`
splits into `completed_retries` and `unresolved_after_refusal`.

Funded accounts already require each daily bar at that day's scheduled
decision, before the following open. A late bar can halt an account.
Changing independent sale labels can still affect later confirmations
once their windows mature. The timing option changes the evidence ID
even when no retry occurs. Keep the two comparisons separate.

## Learn from earlier forecast errors

The historical replay compares each recorded estimate with two adjustments
learned from older price and profit forecasts. The original book stays
unchanged. The exercise runs locally when you request a replay. It does
not update the ranking, trade plan or model files.

Continue with the `report` from the example above. The six fictional dates
overlap. Even with all outcomes visible at the end of the example, none
had matured before those six decisions. The correct result is zero
released sales and no measured benefit.

```python
for name in ("swing", "positional"):
    section = report[name]
    walk = section["walk_forward"]
    print(name, "Outside original calendar", section["outside_calendar"])
    print("Last signal", walk["last_signal"], "Learned through", walk["training_through"])
    print("Earlier sales", walk["released_sales"], "Dates", walk["released_dates"])
    for row in walk["last_projections"]:
        print(row["ticker"], row["status"], row["models"])
    for cost in ("normal", "doubled"):
        comparison = walk[cost]
        change = comparison["score_minus_original"]
        print(cost, "Matched sales", comparison["completed"],
              "Change in squared error", change["gross_mse_change_pp2"])
        print("Added sales", change["added"]["count"], "Removed sales", change["removed"]["count"])
        print("Change in profit Brier score", change["profit_brier_change"],
              "Missing outcome range", change["profit_brier_bounds"])
        print("By signal date", comparison["by_date"])
        for model in ("original", "score"):
            kept = comparison["models"][model]["kept"]
            print(model, kept["count"], kept["mean_profit_probability_pct"],
                  kept["net_win_rate_pct"], kept["calibration_gap_pp"])
```

### Which sales can teach the next forecast?

When preparing a book, supply the prospective calendar through the last
signal plus 90 sessions. Preparation records the dates and clocks available
then. A shorter calendar still supports the five-session study. Longer
windows beyond its end count as `outside_calendar`, separate from pending
or mature windows. Appending dates later cannot repair them. A change to
a pinned session invalidates the calendar check. Retain the original build
for books recorded before this check.

Each horizon learns separately. A signal's eligible sales become available
as a group **after** their scheduled last session. A stop on day one, a
sale due today or a later correction cannot affect today's forecast.
Only completed normal-cost simulations with complete original paths and
recorded estimates contribute. The first planned signal year is reserved
for warmup. Adjustments start in a later year with at least 300 sales from
120 distinct signal dates. Those counts measure sample size. Overlapping
positions still share market conditions.

The replay checks the issued estimates, training counts and last release
against the current signal. It also checks the original window for gaps
and replays unresolved outcomes against the appropriate interruption
time. An unresolved receipt from another simulation could otherwise
hide a sale from the next fit.

### What does the comparison measure?

Each date contributes one unit of weight divided among its eligible sales.
The errors are realized minus original gross return, rise probability and
profit probability. Each later forecast uses all eligible earlier dates.

| Estimate | How to read it |
| --- | --- |
| `prior` | The original model's training averages. The profit average alone cannot clear its own hurdle. |
| `original` | The unchanged estimate for the originally ranked listing. |
| `offset` | Add the mean past error, shrinking it toward zero with 120 extra dates of zero error. |
| `score` | Estimate error from an intercept and the original five-session probability's difference from its training average, measured in tenths and capped at ±4. Squared coefficient penalties are 120 and 25 respectively. |

Corrections keep probabilities between zero and one and repeat the original
profit and sale-rise checks. `last_projections` shows up to the detail
limit for the last elapsed planned signal, including pending outcomes.
A missed or empty date has no substitute. Each mature detail includes
the estimate and training counts that applied on its own signal date.

Read `normal`, `doubled` and `by_signal_year` within `walk_forward`.
Each cost case scores all four estimates on identical completed sales
that were eligible for an adjustment. A negative
`gross_mse_change_pp2` means the score adjustment reduced mean squared
gross-return error in squared percentage points. Positive bias means the
forecast was too high. Check Brier scores, profit factor and the signed
net returns on added, removed and shared sales separately. A model may
lower its errors while selecting losing positions.

StockLab checks the reported probabilities, their exact values and the
prior estimates even when a proposal was skipped or went unfilled. If
both records give a ticker, issuer, signal date or rank, those fields
must match. Skipped and unfilled proposals stay in the status counts
and contribute no wins, losses or prediction scores.

For the broader complete-path sample, `conditional_coverage_pct` divides
completed sales by completed plus unresolved outcomes. The binary
`accuracy_bounds_pct` values show what happens if every unresolved
prediction is wrong or every one is right. They exclude abstentions,
unfilled entries, unavailable paths and pending windows. Show those
counts alongside the bounds. These scenarios are descriptive and do
not provide a confidence interval or independent validation.

### Why did the selection rate change?

Use `walk_forward.annual_updates` for each horizon. It asks how many of
the same ranked offers would have passed if the correction had stayed
fixed on January 1. The original forecasts and the profit hurdle in the
book stay fixed. Only the correction learned from earlier sales changes.
This comparison leaves the recorded picks and simulated accounts alone.

1. Check the year's `status`, `cutoff` and `training_through`. A frozen
   correction uses only sales whose scheduled release was **before**
   January 1. The first study year is warmup. If fewer than 300 sales or
   120 signal dates were available at the cutoff, the comparison stays
   unavailable for that year, even if rolling adjustments start later.
2. Compare `all` with `first_per_issuer`. Both use the same fitted
   correction. The second view drops repeated calls through each issuer's
   scheduled release. Each view compares its first scored date with all
   later scored offers that year. Each offer has one vote. `added` and
   `removed` show where the rolling correction changed the frozen decision.
3. Read the percentage-point changes together. `frozen_rate_change_pp`
   measures the difference in the share kept with the correction fixed.
   Different stocks and changes in their inputs can both contribute.
   `update_gap_change_pp` measures how much the gap between rolling and
   frozen rates changed. Their sum is `rolling_rate_change_pp`, subject
   to display rounding. The first gap can be nonzero if labels became
   available before the first signal but after the year began.

For example, suppose the frozen rule keeps 1 of 2 offers on the first
date and 3 of 4 later offers. Its rate rises 25 points. If the rolling
rule keeps 1 of 2 and then 2 of 4, its rate stays flat. The change in the
gap is minus 25 points. Check the counts before explaining a change
from a single date. These differences cannot establish a cause.

The denominator includes in-calendar offers before any fill or outcome
check, including pending windows. `abstained` and `uncompared` count
offers outside the paired rates. A missing comparison returns `null`.
Inspect `year_start` and `models.score` in the projected details to
compare individual calls. Check matched sales separately for profit.

### Check the stocks each model kept

Lower probability error across a whole market can coincide with losses
on the stocks a model picks. Check both results, even if the average
error improves.

1. **Count the offers.** Within `walk_forward.normal` and
   `walk_forward.doubled`, reconcile `adjusted_offers` with `dispositions`.
   Skips, unfilled entries, unresolved outcomes and excluded paths stay
   separate. Find warmup, abstentions and insufficient history under
   `mature_forecasts`. Pending windows have no grade.
2. **Compare the same sales.** In `score_minus_original`, a negative
   `profit_brier_change` or `sale_rise_brier_change` means a smaller
   average squared probability error for that target. StockLab subtracts
   the errors before rounding. Each target's `_brier_bounds` allows an
   unresolved offer to end with either label or no graded sale for both
   models. A range across zero leaves the direction of the difference
   uncertain. A missing comparison returns `null`.
3. **Give each date equal weight.** In `by_date`, each date with scored
   sales contributes one average error. Read `score_minus_original` inside
   `by_date` for the change and its `profit_brier_bounds` and
   `sale_rise_brier_bounds`. Unresolved sales may change a date's average.
   A date with only unresolved sales gets one vote if any sale resolves.
   Otherwise it contributes no error. This can give different limits
   from weighting each sale equally. A date with an unresolved offer
   or excluded path remains `incomplete` for counting winning opportunities,
   even if a winner is visible. Its known sales still enter error measures.
   On the remaining dates, compare `no_sales`, `no_net_wins` and
   `with_net_win`. Check whether the screen selected any of the winners.
4. **Inspect each selection.** In `models.original.kept` and
   `models.score.kept`, `calibration_gap_pp` is mean predicted chance of
   profit minus the observed net win rate, in percentage points. A positive
   gap means the model overestimated its win rate. Each model has its own
   denominator. Flat sales count as non-wins. Read `profit_brier`, net
   returns, average loss and sample size together.
5. **Check timing and costs.** Repeat by signal year and under
   `first_per_issuer.walk_forward`, which scores the same fitted models on
   fewer offers. It never refits from the subset. Signal years can share
   holding windows. Keep these retrospective comparisons separate from
   an independent holdout. Use a funded replay to measure account drawdown.

## Check whether repeat picks matter

A company can appear on a shortlist for several days during one price
move. Compare the full replay with `first_per_issuer` to see how much
those repeat picks affect the result. Every replay includes this view,
even with `--detail-limit 0`.

| Session after first offer | 15-session view | 90-session view |
| ---: | --- | --- |
| 0 | Keep the first offer | Keep the first offer |
| 15 | Skip the repeat on the final day | Skip the repeat |
| 16 | Keep a new offer | Skip the repeat |

The table follows one fictional issuer with offers on just these dates.
StockLab uses the issuer identity across ticker changes and year ends.
Each reservation lasts through the scheduled final session, even when
the entry fails, the model abstains or the position exits early. Skipped
repeats never extend it. A missing end on the frozen calendar blocks
later offers for that issuer and horizon. `unknown_release_overlaps`
counts those repeats within `overlapping`. Other issuers can still overlap.

Try this with `report` from the [fictional replay](#replay-the-original-ranked-stocks).
Selection happens before checking prices, costs or whether the filter
kept the offer. The same `selection_digest` applies to both cost cases
and both data vintages. Training, the full replay and the funded accounts
continue to use their original rules.

For a chart, add `--funded-horizons --order-review --order-dashboard first.stocklab.html`
to `replay-horizons` and open the new file. The **Do repeat offers change
the result?** panel compares profit forecasts at normal costs using the
original evidence. Its dots and ranges stay fixed when you switch the
account above. Use the JSON report below to check doubled costs.

```python
for name in ("swing", "positional"):
    full = report[name]
    first = full["first_per_issuer"]
    print(name, first["reservations"], "retained", first["overlapping"], "repeats")
    for label, sample in (("full", full), ("first", first)):
        view = sample["original"]
        print(label, sample["pending"], "pending", sample["outside_calendar"],
              "outside calendar", view["excluded_paths"], "excluded paths")
        for cost in ("normal", "doubled"):
            result = view[cost]["all"]
            p = result["profit_forecast"]
            print(cost, result["states"], p["scored"], "scored",
                  p["accuracy_pct"], p["always_negative_accuracy_pct"],
                  p["paired_advantage_pp"], p["paired_advantage_bounds_pp"])
```

Read `paired_advantage_pp` as the difference in percentage points between
the model and a constant negative prediction on the **same scored sales**.
For example, six correct predictions out of ten trail a baseline of seven
correct by ten points. The baseline predicts no net profit for
`profit_forecast` and no price rise for `sale_rise_forecast`. Each model
makes a positive call at an exact probability of 0.5 or higher.

To investigate a high accuracy figure with few positive calls, compare
`profit_forecast.ranking` and `sale_rise_forecast.ranking` across the
same horizons and costs. The [ranking guide](benchmarks.md#did-higher-scores-find-winners)
explains pooled and within-date ROC AUC, average precision and missed
positives. The full replay groups observations by the original signal
year, even if the simulated sale occurred the following year. The
dashboard and compact report retain the annual comparison counts.

The paired bounds allow each unresolved forecast to become a positive
outcome, a negative outcome or no graded sale. Only the
`unresolved_positive_calls` can change which side gets more predictions
right. When both sides predict no gain, a completed sale can still
change the denominator. Without scored sales, the observed advantage
is unknown. Bounds of `[0, 0]` alone can simply mean the two forecasts
always agree. These scenarios exclude pending windows, missing paths
and abstentions. They measure sensitivity to missing labels, separate
from sampling uncertainty and after-cost profitability.

## Test market and peer momentum

Can a stock's recent peers improve its probability estimates beyond the
market's move? Add `--peer-momentum` to `replay-horizons`. Continue with
`lab`, `inputs` and `audit` from the [fictional replay](#replay-the-original-ranked-stocks).
The small demo exercises fallback behavior. It cannot establish a benefit.

```python
report = lab("replay-horizons", *inputs, "--peer-momentum", "--funded-horizons",
             "--reservation-set-id", audit["reservation_set_id"], "--detail-limit", "2")
for name in ("swing", "positional"):
    study = report[name]["peer_momentum"]
    print(name, "Market", study["market"], "Peers", study["peers"])
    for cost in ("normal", "doubled"):
        sample = study["comparison"][cost]["adjusted_only"]["peers"]
        change = sample["peers_minus_market"]
        print(cost, "Paired sales", change["paired"],
              "Profit Brier change", change["profit_brier_change"])
```

For [agent access](agents.md#compare-forecasts-and-recent-reports), start
`serve --horizon-replay --peer-momentum` with the same inputs. Add
`--funded-horizons` for the account comparisons. The read-only
`replay_horizons()` tool returns the report prepared at startup.

### Which outcomes can teach the model

The normal and doubled-cost outcomes must describe the same original
offer. When supplied, the signal date, ticker, issuer and rank must agree.
A refusal can occur on the signal date. A dated sale must occur after
the signal and by the final session of its training window. A complete
window cannot also declare a gap.

StockLab checks supplied outcomes even when a peer feature is missing
or the model abstained. A quote check cannot count as a sale. A rejected
record leaves its decision available for correction. Older summaries
without a sale date cannot establish the exact time of execution.
The standalone peer comparison checks the signal and matched identities.
Only the training replay receives a terminal date to check the upper bound.

### How peers are selected

The original ranking stays fixed. Both features use evidence available
at the **previous session's decision** on the same exchange. A receipt
on the signal day cannot revise that history.

1. Require 252 consecutive supplied sessions with valid decision calendars
   and reviewed action inventories. Each eligible listing needs a stable
   issuer and complete daily prices with positive volume. Exclude ambiguous
   identities, all simultaneous eligible listings of a duplicated issuer,
   and names with a visible corporate action in that window.
2. End the correlation window 20 sessions before that previous close.
   Compute Pearson correlations on the preceding 126 daily log returns
   through that endpoint. Take the ten other securities with the largest
   strictly positive correlations, breaking ties by ticker. Constant
   return histories cannot form a match.
3. Measure each security's simple return from that endpoint to the
   previous close. The market return is the median across at least 100
   eligible securities, including the target. The peer return is the
   median across its ten matches. Divide the market return and the
   peer return minus the market return separately by 0.05, then clip
   each feature to the interval from −3 to 3.

Inspect `details[].peer_momentum.context` for the cutoff, eligible count,
exclusions and peer selection. A missing market or an ineligible target,
including an issuer mismatch, withholds both features. If fewer than ten
peers qualify, only the market feature remains.

### What changes a probability?

Each horizon estimates the chance of a higher sale price separately from
the chance of strictly positive profit after charges and supported cash
distributions. For each outcome, the market model uses one slope.
The peer model jointly fits market and peer slopes. Both minimize
weighted squared error with no intercept and a penalty of 25 times the
square of each slope. The response is the binary outcome minus the
original probability. Each signal date has total weight one, divided
among sales with the inputs required by that fit.

Only scored, completed, normal-cost sales with complete original paths
can teach a fit. Release them together **after** the scheduled 15th or
90th session, even for early sales. Each fit needs 300 such sales across
120 signal dates and a signal year later than the first planned year.
Read `training_through`, `training_dates`, `training_sales` and
`adjustment_counts` separately for `market` and `peers`.

Each model adds its correction directly to the frozen probability,
clips the result to the interval from zero to one and repeats the
[original judgment rules](#read-a-reservation-audit). The profit
probability must exceed its training mean and stay at or below the
sale-rise probability, which must reach 0.50. Gross return stays fixed.
An unavailable peer correction inherits the market result. An
unavailable market correction retains the original forecast. An original
abstention remains unscored. Check `status` and `source` in
`last_projections` to see which estimate each method actually used.

### Compare the same sales

Under each horizon's `peer_momentum.comparison`, inspect `mature`,
`excluded_coverage` and `abstained` alongside each cost's `raw_statuses`.
The coverage and abstention exclusions are disjoint. A scored sale needs
a complete original path and a completed exit in that cost case. Review
`normal`, `doubled` and `by_signal_year` separately.

- The full comparison includes fallback estimates. `after_warmup`
  excludes the first signal year but can still contain fallbacks.
  `adjusted_only.market` and `adjusted_only.peers` restrict each test to
  sales with that adjustment available. Compare models within one sample.
- A probability of at least 0.50 counts as a positive call. `precision`
  is the fraction of those calls that were correct and stays null without
  positive calls. `accuracy_pct` includes both positive and negative calls.
  A negative Brier change in `peers_minus_market` means smaller mean
  squared probability error.
- A correct loss prediction still loses money. Compare `kept`, `added`
  and `removed` sales by count, net win rate, mean net return and profit
  factor. Independent sales can overlap and use separate budgets.

With [funded comparisons](confirmation.md#run-a-fictional-comparison),
`market` and `peers` each manage separate cash. Both can admit or remove
names within the original three ranks. They use the same original gross
forecast, cost hurdle, allocation rules, stops and exit checks. The
confirmed account still permits only vetoes. Each of `market_vs_original`,
`peers_vs_original` and `peers_vs_market` reports the first account's
change relative to the second only when both finish. Check each account's
`complete`, `halt` and drawdown. Scenario-level `complete` and
`last_common_close` still refer to original versus confirmed. This
historical test never promotes a model or changes the recorded forecasts.

On a funded account, `observed_drawdown` counts valued closes through
`through` and retains the earliest `worst_date` of a positive decline.
The first close counts even before a full exposure interval elapses.
An account that halts keeps that history. Its full-period
`max_drawdown_pct` remains null. Compare accounts only on a shared
span, since their last valued dates can differ.
