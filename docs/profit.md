# Does a profit forecast improve the original three picks?

An investor can be right about the fifth close and still lose money on a
stop sale. To study the difference, freeze these three predictions for the
same signal and issuer before the next opening.

| Input | Event being forecast |
| --- | --- |
| `probability` | The fifth close exceeds the simulated entry after a valid entry. This remains the [direction study](forecasts.md). |
| `sale_rise_probability` | The actual simulated sale exceeds the purchase on the same share basis. A split changes the number of shares. Cash dividends have no vote here. |
| `profit_probability` | The completed position earns a strictly positive amount after slippage, charges and any recognized cash distributions. Break-even counts as a non-win. |

The last two forecasts are conditional on a completed sale in the
[five-session funded policy](economics.md). Use a separately identified
external model or model bundle. The lab cannot supply these predictions
from a chart, a headline, a fifth-close score or a historical success rate.

## Try a disagreement

Run this Python example in a new directory after [installation](../README.md).
All prices, counts, predictions and timestamps in the example are fictional.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--format", "funded", "--market", "us", "--output", "practice")
args = ["--selector", "full", "--evidence", demo["evidence"],
        "--book", demo["book"], "--study-id", demo["study_id"]]
picks = lab("pick-stocks", *args, "--as-of", "2025-12-24", "--profit-filter", "kept")
for pick in picks["matches"]:
    print(pick["ticker"], pick["forecast_change_pp"], pick["profit_change_pp"])

audit = lab("review-forecasts", *args, "--as-of", demo["as_of"])
trial = audit["funded_profit"]
print(trial["coverage"], trial["blocked_by"])
for cost in ("normal", "doubled"):
    case = trial[cost]
    if case:
        print(cost, case["common_horizon"], case["reconciliation"])
        print(case["sales"]["filtered"]["profit"])
```

On December 24 the recorded fifth-close probability for `XNAS:SPL_THIN`
falls from 0.60 to 0.40 while the net-profit forecast rises from 0.40 to
0.55. The second forecast passes the 0.40 training reference. It does
not count as an extra bullish vote.

In the two non-overlapping windows the original account has one
completed sale. At ordinary costs that sale earns about USD 203.42.
The filter removes it. The filtered account has no completed sales and
its win rate is **unknown**. The demonstration illustrates how the rule
can cost money. It provides no estimate of real performance.

## Prepare a separate forecast test

Start with the [forecast registration procedure](forecasts.md#freeze-the-experiment).
Before the first signal, prepare one private training file for the
strategy, model and period you will evaluate. Illustrative counts follow.
Replace the model placeholder with a lowercase SHA-256 digest covering
both sale models and their preprocessing.

```json
{
  "format": 1,
  "model_id": "SALE_MODEL_SHA256",
  "trained_through": "2024-12-31",
  "dates": [
    {"date": "2024-11-04", "known_on": "2024-11-12", "completed": 2, "wins": 1, "sale_rises": 1},
    {"date": "2024-12-02", "known_on": "2024-12-10", "completed": 10, "wins": 3, "sale_rises": 5}
  ]
}
```

Use every training signal date with settled sales, once, in chronological
order. `known_on` is when all included outcomes for that signal were
available. It must follow the signal and be on or before the end of
training. Training must finish by the base decision. Each date contributes
equal weight. The profit reference above is (1/2 + 3/10) / 2 = 0.40.
The sale-price reference is 0.50. Supply 1 to 10,000 dates with positive
integer sales counts. This input check establishes no statistical support.

```sh
stock-pick-lab prepare-forecasts --evidence base.evidence.json --selector full --as-of BASE_DATE --book pilot.forecast-book --windows 20 --cadence 5 --capital 100000 --model-id DIRECTION_MODEL_SHA256 --trained-through TRAINING_DATE --rise-prior 0.48 --profit-reference training.json
```

Save the returned study ID separately. The plan binds the rule, the
two model identities, reference rates, training counts, training cutoff
and digest of the canonical training file. Retain that file, the
original training evidence, model artifacts and [matching build](snapshots.md#keep-a-replayable-build).
Freeze a new study before using a new fit or reference. A direction-only
book cannot gain retrospective sale scores.

For each scheduled [capture](forecasts.md#record-each-signal), use
forecast input format 2. The sample below abbreviates the population.

```json
{
  "format": 2,
  "date": "SIGNAL_DATE",
  "record_sha256": "SNAPSHOT_RECORD_SHA256",
  "model_id": "DIRECTION_MODEL_SHA256",
  "profit_model_id": "SALE_MODEL_SHA256",
  "forecasts": [
    {"ticker": "XNAS:EXAMPLE", "issuer": "ACME", "probability": 0.40,
     "sale_rise_probability": 0.35, "profit_probability": 0.55},
    {"ticker": "XNAS:OTHER", "issuer": "SECOND", "probability": null,
     "sale_rise_probability": null, "profit_probability": null}
  ]
}
```

Include all three fields for **every** original candidate. An eligible
name may abstain on any target independently. Rejected names require
three nulls. Run `forecast-status`, `reserve-forecast` and
`review-forecasts` with the same arguments as in the direction workflow.
A reservation commits to the scores and the surviving original names.
Witnessing requires a signed registration and a signed receipt for each
recorded date. A local receipt cannot authenticate a clock, model or
training history.

## Read the result

The existing direction comparison remains primary. The optional
`funded_profit` test follows one fixed rule. Keep only members of the
original top three with a profit probability **strictly above** the
frozen date-weighted reference. Preserve order, leave ties and
abstentions out, and never fill a vacancy from a lower rank. The 0.5
classification threshold is separate from this rule.

- **Coverage.** Start with `all_windows_mature`, `blocked_by` and
  `coverage`. Daily signals use disjoint five-session windows anchored
  on the first planned signal. A missing reservation keeps its slot.
  Unobserved filtered cash stays unknown from the first missed mature
  window. The original screen can still be reconstructed from dated inputs.
- **Capital.** Each account starts with the same cash. Recalculate
  reservations, size, concentration, liquidity, charges and drawdown
  controls for each account and again under doubled costs. A kept name
  can still fail to fill. Read `original`, `filtered`, `benchmark`,
  `cash` and `paired` for each cost case. The benchmark uses only prices
  available by the fifth session's decision, just like the funded accounts.
  Drawdown is observed at window ends. An unknown close restricts
  reconciliation to the common prefix.
- **Sales.** Compare `sales.original` with `sales.filtered`. A completed
  subtotal excludes unsettled positions. The win rate is a fraction of
  all completed sales. Its Wilson interval uses percent units and can
  be too narrow when observations are dependent. Inspect expectancy,
  profit factor, explicit costs and net without the best listing.
- **Prediction quality.** Inspect `profit` and `sale_rise` separately
  within each set of sales. Each scored sale has equal weight. Compare
  precision, recall, Brier score and log loss with the same sales under
  the training prior and an always-negative prediction. Log loss floors
  the probability of the actual event at 1e-15. The five calibration
  bins include the lower endpoint and the last bin includes 1. Check
  the number of distinct dates. Small groups are descriptive only.
- **Attribution.** The `reconciliation.bridge` adds the cash effects of
  omitted, shared and added sales through the last jointly valued close.
  Shared positions can change size. Grouping the original trades by
  their scores cannot measure later changes in available cash.

Use a fresh independent population to evaluate any new rule. These
reports never authorize trading, certify calibration or promote a model.
