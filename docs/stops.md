# Does stop distance improve stock selection?

A stop 6% below the close is three daily volatility units away if recent daily
volatility was 2%. If volatility falls to 1% with the same gap, the distance
doubles. An agent can show which number changed using
[`pick_stocks`](picks.md). A separate offline experiment measures whether
knowing the distance helped predict later sales.

Each training date requires simulated outcomes tied to its original
listings, session window, charges and exit rules. An inconsistent execution
receipt stops the review before that date contributes any labels.

## Run a fictional comparison

Install the [local CLI](../README.md#try-a-fictional-market). In a new directory,
run this Python example with the virtual environment active. It creates a
fictional evidence file and a plan. Use new filenames for a new study.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--market", "us", "--format", "stops",
           "--output", "practice.evidence.json")
inputs = ["--evidence", demo["evidence"], "--selector", demo["selector"]]
plan = lab("prepare-stops", *inputs, "--as-of", demo["base"],
           "--windows", str(demo["windows"]), "--holdout-start", demo["holdout_start"],
           "--output", "distance.study.json")
report = lab("review-stops", *inputs, "--as-of", demo["as_of"],
             "--study", "distance.study.json", "--study-id", plan["study_id"])
print(report["status"], report["blocked_by"])
if report["comparison"] is not None:
    sample = report["comparison"]["top_3"]
    change = sample["sale_rise"]["with_stop_minus_control"]
    print("Matched sales and dates", sample["sales"], sample["dates"])
    print("Brier change", change["brier"], change["paired"]["reason"])
    for cost, case in report["funded"].items():
        print(cost, case["with_stop_vs_control"]["full_net_difference"])
```

The example uses invented weekday prices and six test dates. Change the
market to `india`, `uk` or `japan` to exercise other currencies, time zones,
lot sizes and fees. These examples cannot establish accuracy or profitability.

To inspect a decision separately, use the example file with this command.

```sh
stock-pick-lab pick-stocks --evidence practice.evidence.json --selector full --as-of 2025-02-12 --compare-sessions 5 --max-stop-sigma 4
```

The ceiling is optional. It applies to the uncapped percentage gap between
the decision close and the original long stop, divided by the population
standard deviation of 20 daily log returns in percent. A missing stop,
a rejected stock or volatility at or below 1e-10 percent gives no distance.
The stop can belong to a technically eligible listing even when other
signals disagree. Only eligible rise scenarios show conditional long levels.

## Keep the evaluation separate

1. Supply [dated evidence](evidence.md) for a single exchange, with a
   benchmark, costs, historical membership and a calendar through the last
   exit. Choose the last session before January as the base. Fix the
   selector, capital, number of five-session windows and first protected
   date before inspecting results. Every exit must precede that date.
2. Keep the [evidence file](evidence.md#keep-inputs-available-while-saving)
   and any reference book's plan available and unchanged until
   `prepare-stops` finishes. Save the plan, study ID, original evidence
   and installer privately.
   Preparation fixes the implementation, inputs and schedule without
   fitting a model. A changed base, schedule or implementation fails review.
   Keep the original wheel to review older plans.
3. Review on a completed session before the protected date. `pending`
   withholds scores until every scheduled window has run. A later review
   still uses the evidence available at each original decision and exit.
   Local checksums alone cannot establish who saw the data or when.
4. Check `annual` for the training cutoff, support, omitted immature dates
   and forecast digest for each year. Each January the fit expands using
   only whole windows completed by the preceding year's final session.
   This can include prior test years. A year with insufficient evidence
   stops the comparison. The protected period stays unused.

## What the two models see

Both models use the same eligible stocks. Training starts at the first
warmed-up session and advances five sessions at a time. Test signals start
on the first session after the base and follow the same cadence across
year boundaries. Each independent sale uses one tenth of initial capital
as its budget and follows the [five-session policy](economics.md).
Unfilled, skipped and unresolved offers remain visible in coverage.

The control uses the following fixed inputs, each clipped to the range
from −4 to 4. Divisors apply to fractional changes unless indicated.

| Measurement | Divisor |
| --- | ---: |
| Close relative to the 200-session moving average, minus one | 0.25 |
| Close relative to the 50-session moving average, minus one | 0.10 |
| 63-session momentum | 0.20 |
| 20-session log volatility | 0.025 |
| Drawdown from the highest of 63 closes | 0.10 |
| Volatility-adjusted momentum | 2 |

The second model adds only `capped_input`, the stop distance in daily
volatility units divided by four and capped at four. Both models need
the same seven available measurements for a matched comparison.

Each fit requires at least 300 completed observations on 120 distinct
dates spanning at least 1,095 days. It needs examples of sales at or below
entry, higher sales without profit and higher sales with profit.
Unresolved training sales and gaps in decisions block fitting.
Each date has total weight one. Both stages use logistic regression with
a fixed L2 penalty of 25 on slopes. The second stage keeps the original
weights for higher sales only. Multiplying its conditional profit estimate
by the estimate of a higher sale gives a net-win estimate. A dividend can
violate this assumption. Such a win blocks training and remains visible
as `wins_without_rise` if observed during evaluation.

## Read the results

- Inspect `blocked_by` and `coverage` first. The primary comparison is
  the change in mean squared probability error (Brier score) per matched
  sale among the original three picks. A negative value favors adding
  stop distance. Compare both models with the annual training rate
  (`prior`). Inspect net profit separately from sale price.
- Check precision, recall and the number of positive calls at 0.5.
  `top_1` and `eligible_pool` give additional comparisons. The paired
  95% block intervals describe the **equal-date** difference and require
  at least 80 matched dates, beyond a single signal year.
- Compare three continuous funded accounts at normal and doubled costs.
  The original account has no model scores. Each model can keep an
  original top-three pick only if profit probability strictly exceeds the
  annual training rate, sale-rise probability reaches 0.5 and profit
  probability does not exceed sale-rise probability. No replacements enter.
  Costs affect simulated fills and sizing. Model scores stay fixed.
- Check cash, benchmark returns, drawdown, profitable fills and the last
  common window. The funded accounts can hold different stocks. A missing
  full-period result stays unknown. Funded sale summaries use the first
  year's rates as a fixed comparison across years.

`diagnostic_only` means a historical comparison ran. The scores are
uncalibrated. The CLI saves no fitted model, changes no ranking and
does not create externally witnessed [forecast records](forecasts.md).

## Compare against recorded forecasts

Use a joint forecast book for the same exchange, original population,
selector, capital and dates. This adds a fourth funded account. The
example below uses fictional records and both of their identifiers.
It checks the archived forecasts and replays the account without
changing any inputs.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--market", "us", "--format", "stop-controls", "--output", "recorded")
inputs = ["--evidence", demo["evidence"], "--selector", "full"]
end = ["--as-of", demo["as_of"]]
audit = lab("review-forecasts", *inputs, *end, "--book", demo["book"],
            "--study-id", demo["study_id"])
reference = ["--reference-book", demo["book"]]
plan = lab("prepare-stops", *inputs, *reference, "--as-of", demo["base"],
           "--reference-id", demo["study_id"], "--reference-set-id", audit["reservation_set_id"],
           "--windows", str(demo["windows"]), "--holdout-start", demo["holdout_start"],
           "--output", "comparison.study.json")
report = lab("review-stops", *inputs, *reference, *end, "--study", "comparison.study.json",
             "--study-id", plan["study_id"])
print(report["status"], report["blocked_by"])
if report.get("recorded", {}).get("reproduced"):
    group = report["recorded"]["comparison"]["top_3"]
    print("Matched sales", group["sales"], "missing pairs", group["without_recorded_pair"])
    print("Sale Brier change", group["sale_rise"]["with_stop_minus_recorded"]["brier"])
    for cost, case in report["funded"].items():
        delta = case["with_stop"]["vs_recorded"]
        print(cost, delta["last_common_end"], delta["full_net_difference"])
        if delta["bridge"]:
            for group in ("omitted", "shared", "added"):
                print(group, delta["bridge"][group]["net_effect"])
```

For a study planned before any forecasts arrive, omit `--reference-set-id`.
The study then binds only the original plan. Preserve the set ID from
the first completed audit for future checks. A checksum cannot establish
independent custody. The comparison requires the matching software
version for both plans. Keep older records with their original installer.

The recorded policy retains its own profit hurdle. The comparison checks
the benchmark, the original unfiltered account and the recorded joint
account against a separate [funding replay](profit.md). A missing
reservation blocks the comparison. An explicit abstention stays in the
coverage count. Only completed sales with both recorded estimates enter
the recorded comparison. The primary six-input and seven-input sample
is unchanged. A daily book can supply the same disjoint windows when its
first signal and last exit match exactly.

Each `vs_recorded` difference subtracts the recorded account. The
`attribution` field compares the two fitted models directly. Both use
the initial run of windows with known cash on both sides. Read
`first_changed_signal` for the first decision with changed sales and
`first_changed_sale` for the earliest affected exit. Positive
`cost_effect` means explicit costs decreased. Gross includes slippage
and distributions. The quantity component covers proportional changes
at the same execution terms. Removing the strongest positive listing
contribution is a sensitivity check with all other fills held fixed.
It does not reallocate the freed cash.
