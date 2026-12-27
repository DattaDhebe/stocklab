# Do newer sales improve the forecast?

Try a comparison in which the same stock can receive two different
probabilities for covering its costs. Both models see exactly the same
earlier sales. One gives each eligible date equal weight. The other
halves the weight for every 365 days since the scheduled release.

## Try the comparison

After [installation](../README.md), run this example in a new folder.
Before opening the report, predict whether the more recent observations
will change which stocks qualify.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = lab("demo", "--format", "horizon-replay", "--market", "us",
           "--compress", "--output", "weights-demo")
inputs = ["--evidence", demo["evidence"], "--as-of", demo["as_of"],
          "--book", demo["book"], "--study-id", demo["study_id"],
          "--selector", "full"]
result = lab("replay-horizons", *inputs, "--recency", "--funded-horizons",
             "--order-dashboard", "recent.stocklab.html")
print(result["recency_review"]["status"])
for horizon in ("swing", "positional"):
    study = result[horizon]["recency"]
    sample = study["comparison"]["overall"]["normal"]["all"]
    print(horizon, study["training"])
    print("Completed", sample["completed"], "adjusted", sample["adjusted"])
    for model in ("spaced", "recent"):
        print(model, sample["models"][model]["profit"]["brier"])
for case in result["funded"]["scenarios"]:
    pair = case["recent_vs_spaced"]
    change = pair["return_change_pp"] if pair is not None else "incomplete"
    print(case["horizon"], case["costs"], "return change in points", change)
```

Open **recent.stocklab.html** and find **Recency weighting**. In the
fictional US book both methods have zero adjusted completions. The
short history leaves all twelve checks unknown. A tie during warmup
cannot establish which rule works better. An incomplete account has
no final return comparison. Inspect `recent_last_common_close` for
the last shared valuation. Choose a different output path for each run.

Start the MCP server with the same inputs and `--horizon-replay
--recency --funded-horizons`. The read-only `replay_horizons()` tool
uses the startup configuration. Try asking your agent this question.

> Did the newer sales change any decisions? Show how many forecasts
> actually changed after warmup. Compare errors on the same purchases,
> then compare the two accounts with normal and doubled costs. Identify
> missing evidence and years with too few completed sales.

## What stays fixed

Both models use the [same issuer spacing](training_spacing.md), fixed
ranks, sale rules, fees and size limits. A repeated issuer remains in
the evaluation even while excluded from training. Each horizon has its
own history. A sale contributes only after the scheduled 15- or 90-session
window ends, even when an early stop closed the position.

Each contributing date shares its weight equally among its retained
sales. The sum of weights is rescaled to the number of dates before
fitting. For example, two equally sized groups released 365 days apart
get one third and two thirds of the combined weight. Their effective
date count is 1.8. This value, the squared sum of the weights divided
by the sum of their squares, measures concentration. It says nothing
about whether the trades were independent.

The correction can begin only after the first year and at least 300
released sales on 120 dates. These are activation thresholds for a
historical experiment. Each binary outcome gets its own correction
to the annual estimate. The input is the five-session probability
minus its prior, divided by 0.10 and limited to ±4. The intercept
and slope penalties are 120 and 25. Corrected probabilities stay
between zero and one. The original gross estimate still determines
whether the account can cover costs. Neither model can add a purchase
that the original rule excluded.

## Read the evidence

- Use `recent_minus_spaced` for paired Brier score changes. Lower is
  better. Inspect unresolved bounds, false positives, missed rises,
  log loss and calibration separately for a rise and a profitable sale.
- `recency_matches` scores both forecasts on each named account's
  actual simulated purchases. The two populations can overlap.
- `recent_vs_spaced` compares independent accounts with shared cash
  among their holdings. Check net results, drawdown and benchmark
  performance. A failed or incomplete account cannot establish a gain.
- `recency_review` checks the two years after warmup and the following
  year separately. Each period requires lower profit error, no higher
  rise error and no higher profit error among original positive calls.
  The six account checks cover a higher positive net result, positive
  expectancy, profit factor above 1.5, no deeper closing drawdown,
  positive net profit at doubled costs and positive follow-up profit.

The fixed swing account comparison requires rank allocation, standard
protection, supplied notices, first-close review and a cohort split
aligned to the follow-up year. Check `blocked_by` for missing dates.
An idle completed candidate fails the positive-profit test. Positional
results are separate. Even twelve passes would describe only historical
data. The option never changes saved predictions or promotes a model.
