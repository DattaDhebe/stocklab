# Did a better return forecast earn more after costs?

A small change in the forecast can move a stock below the minimum
return needed to cover its fees. Compare three estimates on the same
completed sales, then see how each changed the purchases a simulated
account could make. The original protection levels stay fixed.

## Open the comparison

After [installing StockLab](../README.md), run the example in a new
directory. It creates fictional data and a local interactive report.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = lab("demo", "--market", "us", "--format", "horizon-replay",
           "--compress", "--output", "stop-demo")
inputs = ["--evidence", demo["evidence"], "--as-of", demo["as_of"],
          "--selector", "full", "--book", demo["book"],
          "--study-id", demo["study_id"]]
result = lab("replay-horizons", *inputs, "--funded-horizons",
             "--stop-correction", "--order-dashboard", "returns.stocklab.html")
review = result["stop_review"]
print(review["status"], review["failed"], review["unknown"])
for horizon in ("swing", "positional"):
    study = result[horizon]["stop_correction"]
    sample = study["comparison"]["overall"]["normal"]["all"]
    print(horizon, sample["offers"], sample["completed"], sample["adjusted"])
for case in result["funded"]["scenarios"]:
    print(case["horizon"], case["costs"], case["benchmark_return_pct"])
    for name in ("spaced", "gross_fit", "stop_fit"):
        account = case[name]
        print(name, account["complete"], account["return_pct"],
              account["max_drawdown_pct"], account["sales"]["completed"])
```

In **returns.stocklab.html**, switch between the spaced, gross correction
and stop distance accounts. Compare the cost test, completed sales and
benchmark. Scroll to **Stop distance correction** for the paired errors.

In the fictional US swing example, 12 offers give eight completed
sales when each stock is simulated on its own. The rank-funded account
closes only three purchases. The example is too short for either
correction to activate. All 16 checks remain unknown. Identical results
during warmup tell us nothing about how a trained correction would perform.

## Follow one signal

```mermaid
flowchart TD
    A[Signal close and original stop] --> B[Fractional distance to stop]
    C[Earlier completed sales released before the signal] --> D[Fit ordinary return errors]
    C --> E[Fit errors divided by their own stop distances]
    B --> F[Multiply the fitted value by today's distance]
    E --> F
    D --> G[Percentage correction]
    F --> H[Stop distance correction]
    I[Original estimate] --> J[Compare all three on the same completed sales]
    G --> J
    H --> J
    J --> K[Compare separate accounts after costs]
```

Suppose the signal closes at 100 with a stop at 94. The distance is
6% of the close. If the fitted error is +0.25 in units of that distance,
add 1.5 percentage points to the original estimate. A 4% forecast becomes
5.5%. The signal still has a stop at 94. The adjustment can be negative.

| Account | Gross return used for the cost test |
| --- | --- |
| `spaced` | Original annual forecast |
| `gross_fit` | Annual forecast plus the [percentage correction](order_review.md) |
| `stop_fit` | Annual forecast plus the correction scaled by the original stop distance |

All three use identical probability votes, original ranks, and the same
ordinary cost hurdle. Doubled costs affect sizing and proceeds. Different
orders can change later cash, position limits and losses. Each
`stop_matches` entry compares all three estimates on that account's
own closed sales. Use `stop_fit_vs_spaced` and `stop_fit_vs_gross_fit`
for changes to the funded accounts. A halt withholds that comparison.

## What the test measures

- Each horizon has its own [training calendar](training_spacing.md).
  The first offer reserves its issuer's window even if refused.
  Training uses settled normal-cost sales released strictly before the
  signal. The warmup year must end and at least 300 sales across 120
  signal dates must be available. Each date has equal weight.
- The training target is the realized gross price return minus the
  annual estimate, divided by the original fractional distance from
  close to stop. The predictor is the recorded direction probability
  minus its prior, divided by 0.10 and bounded between −4 and +4.
  The linear fit adds 120 and 25 to the intercept and slope diagonal
  entries. The two probability fits are unchanged.
- Errors use fractional price returns before costs or distributions.
  Bias is forecast minus realized return. The chart converts mean
  squared error to squared percentage points. The `all`, `active`,
  `annual_positive` and `joint_positive` groups overlap. Inspect
  `raw_statuses`, abstentions and missing sales alongside the means.
- Eight swing checks compare forecast errors against both controls
  in the two years after warmup and separately in the following year.
  Errors must decrease for all paired sales and may not increase on
  original positive calls. Each tested year needs active completed pairs.
- Eight more checks cover the rank-funded swing account with standard
  protection and first-close notice review. The earlier account must
  earn a positive net result above both controls with no deeper drawdown
  than either, positive expectancy and profit factor above 1.5.
  Earlier doubled costs and the later normal-cost account each need a
  positive net result. A settled idle account earns zero. With no losses,
  this review leaves the profit-factor test unknown.

For that fixed account review, supply the [dated notices](notices.md)
with `--notices` and use `--split-on` at the start of the fourth signal
year. See the [two-period account setup](feedback_review.md). Check
`blocked_by` for incomplete periods and gaps. Omit `--funded-horizons`
and the dashboard to inspect only isolated forecasts. For an agent,
enable `--horizon-replay --stop-correction` at [MCP startup](agents.md).

This historical test never changes the recorded picks, promotes a
model or supplies independent evidence of stock-picking accuracy.
