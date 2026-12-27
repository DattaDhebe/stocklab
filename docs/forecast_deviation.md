# Do unusually high or low forecasts need a larger correction?

A model can look accurate by calling nearly every sale a loss. It can also
improve a probability estimate on the same trades while making a worse
choice of purchases. StockLab lets you inspect both effects separately.
The optional `--forecast-deviation` diagnostic leaves recorded predictions,
the current stock picker and forward grades unchanged.

## Try the historical comparison

After [installation](../README.md), run this Python example in a fresh
directory. The small fictional book exercises both horizons and lacks
the history required for a fitted correction.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = lab("demo", "--format", "horizon-replay", "--market", "us",
           "--compress", "--output", "correction-demo")
result = lab("replay-horizons", "--evidence", demo["evidence"], "--selector", "full",
             "--as-of", demo["as_of"], "--book", demo["book"], "--study-id", demo["study_id"],
             "--forecast-deviation", "--funded-horizons", "--detail-limit", "1")
review = result["deviation_review"]
print(review["status"], review["unknown"], review["blocked_by"])
for horizon in ("swing", "positional"):
    audit = result[horizon]["forecast_deviation"]
    sales = audit["comparison"]["overall"]["normal"]["all"]
    print(horizon, audit["states"], sales["completed"], sales["unresolved"])
    for name in ("prior", "original", "refit", "deviation"):
        score = sales["models"][name]["profit"]
        print(name, score["brier"], score["false_negative"], score["balanced_accuracy"])
```

Expect `insufficient_evidence` and 12 unknown checks. The demo can still
have completed purchases. An unavailable comparison never counts as a pass.
Change the market to `india`, `japan` or `uk` and use a new output directory
to compare coverage, currency and simulated costs. Keep venues separate.

## Which outcomes can change a later estimate?

```text
original screen ──► rank and probabilities frozen
                           │
                           ├──► dated refit and alternative ──► account comparisons
                           │
                           └──► isolated sale or missing result
                                           │
                              full 15 or 90 sessions elapse
                                           │
                             first strictly later signal
                                           │
                             update from known sales only
```

The two horizons have separate histories. A completed sale on day three
of a 15-session forecast waits until after session 15 to enter training.
The projection for session 15 still uses the older fit. An unfilled order,
a refusal, an abstention or an unresolved sale contributes no training
label. This comparison includes [eligible exits before a gap](recovery.md).
It uses the original evidence available at the terminal decision.

Each signal date contributes a total weight of one, divided equally among
its completed, scored sales at normal costs. The first signal year is
reserved for warmup. At least 300 released sales on 120 dates are required
to adjust a later estimate. These are training minima for a diagnostic.
They cannot establish a valid probability or independent accuracy.

| Forecast | What it uses |
| --- | --- |
| `prior` | The fixed training rate for this outcome |
| `original` | The stock estimate recorded at the signal |
| `refit` | The [existing correction](horizons.md#learn-from-earlier-forecast-errors) based on the five-session score |
| `deviation` | The same released sales and an additional term for the distance between the stock estimate and its own prior |

For each outcome, fit the observed indicator minus its original probability.
The inputs are a constant, the five-session probability minus its prior and
the original outcome probability minus its prior. Divide each difference by
0.10 and limit it to the range from −4 to 4. Ridge penalties are 120 for the
constant and 25 for each other coefficient. Add the fitted error to the
original probability and constrain the result to [0, 1]. Until the fit
qualifies, the alternative matches the refit. View the features, coefficients
and latest released date in `details` or `last_projections`.

Both accounts start from the original accepted ranks. A confirmation can
veto an offer. It cannot replace an excluded stock. The alternative keeps
the same gross estimate, order sizing rules and cost hurdle. A net-win
probability above the price-rise probability fails the consistency check.

## Compare the same sales first

Use `comparison.overall.normal.all` and repeat with `doubled`. The
`annual_positive` group holds the original accepted offers fixed.
`by_signal_year` shows normal-cost counts, including years with no labels.
Check pending dates and missing reservations in the enclosing replay.

- `sale_rise` compares sale price with entry price. `profit` checks whether
  net proceeds exceed costs after fees and settled income. A price rise
  can lose money.
- A forecast of 0.50 or higher calls a positive outcome. Inspect both
  [error directions](shortlist.md#check-both-classes) and the local-currency
  `net_pnl` in each cell. Compare `accuracy_pct` with the always-negative
  baseline. Precision, recall, specificity and balanced accuracy are
  fractions. Missing denominators return null.
- Smaller Brier scores and log loss indicate lower prediction error.
  A zero probability assigned to the observed event makes log loss
  unbounded. StockLab reports null and counts `impossible_outcomes`.
  Calibration groups use intervals of width 0.20, including the lower
  boundary. The final bin includes 1. Empty bins are omitted.
- A negative `deviation_minus_refit.profit.observed` favors the alternative
  on known sales. The lower and upper limits allow each unresolved sale
  to remain absent or take either label. These are sensitivity bounds.
  They do not measure sampling uncertainty.

## Then compare purchases and shared cash

With [funded accounts](funded_matches.md), inspect each scenario's
`deviation_matches.refit` for predictions on the control's purchases.
`deviation_matches.deviation` repeats that comparison on the alternative's
purchases. The two purchase sets may differ. Check `deviation_vs_refit` for
the change in shared cash and closing drawdown. A halted account withholds
the complete comparison. Isolated cash totals cannot measure portfolio returns.

The fixed `deviation_review` examines swing sales. Its main period pools the
two signal years after warmup. The following year is a separate check.
For each period the rule requires lower net-win Brier error on all scored
sales, no higher price-rise error, and no higher net-win error on the fixed
original positive group. Each required year needs adjusted and completed
sales. Positional results are reported separately.

The six account checks use rank allocation, standard stops and first-close
notice review. Supply the [original notices and scenario settings](feedback_review.md)
and split the accounts at the start of the follow-up year. The earlier
account includes warmup. Require higher positive net profit, positive
expectancy, profit factor above 1.5 and no higher drawdown. Require positive
net profit at doubled costs in the earlier account and at ordinary costs in
the later account. Missing years, incomplete schedules, unresolved coverage
or missing comparisons prevent a passing review. A measured failure remains
visible. Even a full historical pass cannot promote a model.

For an agent, enable `serve --horizon-replay --forecast-deviation` with the
same evidence and book. Add `--funded-horizons` for the cash comparison.

> Did the extra correction reduce missed rises and net-win errors on the
> same sales? Show the sample sizes and unresolved outcomes. Then compare
> the purchases, drawdown and doubled-cost results. Explain what is still
> unknown before drawing a conclusion.
