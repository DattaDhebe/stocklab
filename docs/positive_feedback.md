# Can earlier positive calls improve a forecast?

A forecast can classify many losses correctly and still be poor at
identifying profitable purchases. Use `replay-horizons --positive-feedback`
to study the stocks the original model would have accepted. It adds a
second estimate based on earlier outcomes in that group. Original ranks,
forecasts, costs, decision thresholds and forward grades stay unchanged.

## Run a fictional example

After [installation](../README.md), run this Python example in a new
directory. It creates a simulated book, verifies the reservation set
and runs a [historical replay](horizons.md) with shared accounts.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--format", "interrupted", "--market", "us", "--output", "example")
inputs = ["--evidence", demo["evidence"], "--as-of", demo["as_of"],
          "--selector", demo["selector"], "--book", demo["book"], "--study-id", demo["study_id"]]
audit = lab("review-forecasts", *inputs)
report = lab("replay-horizons", *inputs, "--reservation-set-id", audit["reservation_set_id"],
             "--positive-feedback", "--funded-horizons", "--order-dashboard", "offers.html")
for name in ("swing", "positional"):
    section = report[name]["positive_feedback"]
    print(name, section["states"])
    for cost in ("normal", "doubled"):
        sample = section["comparison"][cost]["annual_positive"]
        print(cost, sample["offers"], sample["completed"], sample["unresolved"], sample["adjusted"])
        print(sample["feedback_minus_refit"]["profit"])
        capture = section["comparison"][cost]["winner_capture"]
        print("Eligible winners", capture["eligible_wins"], "Unresolved", capture["unresolved"])
        for method in ("refit", "feedback"):
            branch = capture[method]
            print(method, branch["captured"], branch["missed"], branch["capture_bounds_pct"])
print(report["feedback_review"]["status"])
for case in report["funded"]["scenarios"]:
    matched = case["funded_matches"]["all"]
    print(case["horizon"], case["costs"], matched["feedback"]["matched"]["completed"])
```

This example has 12 swing offers in warm-up. Eight isolated sales
complete at normal costs and seven at doubled costs. Only two purchases
in each swing account have a matching isolated sale. No positional offer
meets the original positive test. Zero measured change during warm-up
and a missing comparison both leave the question open.

## How feedback works

1. Keep the original top three offers in order, including rejections.
   An **annual positive** is an offer whose frozen horizon forecast puts
   sale-rise probability at or above 0.5 and profit probability strictly
   above its own prior and no higher than sale-rise probability.
   This definition uses the probabilities before any adjustment.
2. Freeze the unmodified [recovered Score estimate](recovery.md) for
   every signal. Wait for the entire 15-session swing or 90-session
   positional window to end strictly before a later signal. A sale
   before a coverage gap still waits for its scheduled maturity.
3. For each earlier annual positive with a completed, independently
   sized normal-cost sale, subtract the frozen Score probability from
   the actual binary outcome. Do this separately for a higher sale price
   and a net profit. Each contributing signal date gets one vote, using
   the mean error across its eligible sales. Two sales on one date
   therefore have the same total influence as one on another date.
4. Divide each sum of date means by the contributing date count plus
   120. Apply these offsets only to original positives after warm-up,
   once Score has at least 300 completed sales over 120 dates and the
   positive subset has at least 25 contributing dates. Earlier qualified
   outcomes from warm-up count toward support. Until all conditions hold,
   keep the Score estimate. Neither an adjusted forecast nor a funded
   outcome can feed back into training.
5. Limit probabilities to the unit interval and repeat the same decision
   test. A profit estimate above sale-rise probability fails confirmation.
   The original gross estimate still determines the cost hurdle and sizing.

`--positive-feedback` includes the recovery audit. It can run alongside
the separate RSI and peer comparisons. Those corrections never enter
this fit. Keep the same [retry timing](horizons.md#wait-for-a-target-refusal-receipt)
when comparing runs.

## Compare the same offers

Use `positive_feedback.last_projections` for the latest signal and
`details` for elapsed examples. Each projection shows the original rank
and issuer, training counts, latest released terminal dates, offsets,
forecast probabilities and judgments. `training_*` fields describe the
positive subset and `score_training_*` fields describe the broader fit.
The projected counts include pending offers. The outcome comparison
uses elapsed windows only. Check `missed_dates`, `open_dates`, `pending`
and `outside_calendar` before drawing conclusions.

For each cost case, read these groups under `comparison`.

| Group | Offers included |
| --- | --- |
| `all` | The full recorded ranking, including rejections and abstentions |
| `annual_positive` | The original model's passing forecasts |
| `refit_confirmed` | Original positives also accepted by the unchanged Score fit |
| `feedback_confirmed` | Original positives also accepted after feedback |

`raw_statuses` counts all outcomes. The primary `completed` denominator
requires both a sale and matched forecasts. `adjusted` counts those
sales where the support conditions permitted the offset. Refused,
unresolved and unfilled offers supply no return. `net_pnl` sums the
individual simulated results with a separate budget per listing.
Use the funded reports to assess shared capital and drawdown.

`models` compares `original`, `refit` and `feedback` on each group's
same sales. Look at the number of positive calls, their precision,
classification accuracy and the always-negative control. In
`feedback_minus_refit`, a negative observed Brier difference means
lower mean squared probability error. The bounds allow each unresolved
case to be absent, positive or negative. They describe missing outcomes
only. They do not measure sampling uncertainty.

## Which profitable offers passed?

Open `offers.html` from the example. The chart shows how many winners
survived each second check. It covers all elapsed offers, even when
the dashboard is displaying one funded scenario. Compare the 15-session
and 90-session charts separately under normal and doubled costs.

Suppose five offers passed the annual model. In five separate simulations,
one earned 6 and four lost 3 each after costs. A forecast that predicts
no profit on every offer gets four classifications right. If the new
confirmation rule rejects all five, it misses the only winner.

| Measure in this fictional example | Result |
| --- | ---: |
| Correct profit classifications | 4 of 5 |
| Correct if always predicting no profit | 4 of 5 |
| Profitable offers that passed confirmation | 0 of 1 |
| Completed sales from those confirmations | 0 |
| Win rate on confirmed sales | Unavailable |

Read `winner_capture` under `positive_feedback.comparison.normal` or
`doubled`. The same report is available in `main`, `follow_up` and
`by_signal_year`. The eligible winners are completed original positives
with strictly positive net cash. For each method, `captured` plus
`missed` equals `eligible_wins`. When there are no known winners,
`capture_pct` is null. A value of zero means the method missed every
known winner.

| `by_decision` group | Refit | Feedback |
| --- | --- | --- |
| `retained` | Passed | Passed |
| `removed` | Passed | Rejected |
| `added` | Rejected | Passed |
| `both_vetoed` | Rejected | Rejected |

The four groups partition the original positives. Two more groups keep
`original_rejection` and `abstained` visible outside that denominator.
Each group reports skipped, unfilled, unresolved and completed offers,
price rises, net wins, losses, break-even sales and total net cash.
Compare `added` and `removed` even if both methods kept the same number.

`capture_bounds_pct` lets unresolved offers become winners or remain
outside the denominator. The low end assigns possible wins to rejected
offers and the high end to accepted offers. Each endpoint requires at
least one winner. If none is possible, the bounds are null. These are
missing-outcome scenarios. They cannot measure sampling uncertainty.

For binary forecasts, `recall` measures the fraction of actual positives
called positive at 0.5. A confirmation also depends on the original vote,
the sale-rise estimate and the profit prior. A profit estimate of 0.47
can pass a prior of 0.45 when the sale-rise estimate is 0.60.
Always check [the funded books](funded_matches.md) for shared cash,
changed purchases, exposure and drawdown.

## Read the fixed checks

If the first planned signal year is Y, Y is warm-up. The primary
sample is `swing.positive_feedback.comparison.main.normal.annual_positive`
for Y+1 and Y+2 together. `follow_up` uses Y+3, possibly partial.
`by_signal_year` reports each observed year separately. Missing years
are never replaced. Look for lower profit Brier error and no increase
in sale-rise error in both periods. The checks require completed sales
in each named year and at least one adjusted sale per period.

For [funded comparisons](confirmation.md), provide a matching
`--notices` file, set `--split-on` to the start of Y+3 within the plan
and request `--scenario-grid` with `--funded-horizons`. The 96 scenarios
span two cohorts, horizons, costs, stops and review delays across three
allocations. Each cohort starts with the original capital. Yearly
breakdowns within a cohort do not restart the accounts.

- Inspect `funded_matches.all` and `funded_matches.by_signal_year` for
  each scenario. Follow original positives through agreement, issuer
  review, reservations, purchases and sales. Within each arm, `funded`
  scores both forecasts on the same completed purchases. `matched`
  compares those purchases to completed isolated sales, including changes
  in size, price, exit reason and charges.
- Read `feedback_vs_refit` for the change in the account as a whole.
  The primary comparison uses swing, rank allocation, standard stops,
  first-close issuer review and normal costs for Y through Y+2. Check
  for higher positive net profit, positive mean profit per sale, profit
  factor above 1.5 and no increase in closing drawdown. Also require
  positive net cash results under doubled costs and in Y+3 at ordinary
  costs. Missing comparisons cannot pass.

`feedback_review` collects these observations. Even `met_in_sample`
requires fresh independent review. Overlapping positions and repeated
issuers can make evidence look stronger than it is. No result grants
trading authority or promotes a model.

For [agent access](agents.md), start `serve --horizon-replay --positive-feedback`
with the same book and dated evidence. Use `replay_horizons()` for the
report and `pick_stocks(horizon="swing", feedback_filter="reviewed")`
for signal-time estimates. An absent projection stays absent, even if
the same ticker had an earlier forecast.
