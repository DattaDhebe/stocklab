# Did repeated forecasts teach the model the same lesson twice?

Two forecasts one day apart for the same issuer can share nearly
all of their next 15 sessions. Counting both can give one price move
extra weight. Use `--training-spacing` to test what happens when only
the first offer in each window can teach the model. **Every original
offer still counts in the evaluation.** The comparison leaves the
stock picker, saved forecasts and forward grades unchanged.

## Run a fictional example

Install a checkout containing this option using `python -m pip install ".[mcp]"`.
Run the following Python example in an empty directory.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = lab("demo", "--format", "horizon-replay", "--market", "us",
           "--compress", "--output", "spacing-demo")
inputs = ["--evidence", demo["evidence"], "--selector", "full",
          "--as-of", demo["as_of"], "--book", demo["book"],
          "--study-id", demo["study_id"]]
result = lab("replay-horizons", *inputs, "--training-spacing",
             "--funded-horizons", "--detail-limit", "2")
for horizon in ("swing", "positional"):
    audit = result[horizon]["training_spacing"]
    sample = audit["comparison"]["overall"]["normal"]["all"]
    print(horizon, sample["offers"], audit["training"])
    for model in ("original", "refit", "delayed", "spaced"):
        errors = sample["models"][model]["profit"]
        print(model, errors["scored"], errors["brier"], errors["false_negative"])
for case in result["funded"]["scenarios"]:
    print(case["horizon"], case["costs"], case["spacing_attribution"])
print(result["spacing_review"]["status"], result["spacing_review"]["blocked_by"])
```

The US example evaluates 12 offers at each horizon. Three reserve a
training window and nine repeat an issuer inside a reserved window.
The history ends during warmup. Neither correction activates and all
12 checks remain unknown. Zero difference in the completed accounts
tells us nothing about an active correction. Use a new output directory
for `uk`, `india` or `japan`.

## Follow a reservation

```mermaid
flowchart TD
    A[Original ranked offer] --> B[Evaluate on the original schedule]
    A --> C{Issuer already reserved?}
    C -->|Yes| D[Skip for training and keep the original deadline]
    C -->|No| E[Reserve through the last scheduled session]
    E --> F{Usable original forecast and settled sale?}
    F -->|No| G[No label and no earlier release]
    F -->|Yes| H[Wait for a strictly later signal]
    H --> I[Add the date batch to the next fit]
```

Each horizon has its own calendar. Assume the first swing offer arrives
on session 1 and the next 15 sessions end on session 16. An offer on
session 16 stays out of training. A new offer on session 17 can reserve
a window. An earlier sale, price gap, rejection, abstention or unfilled
order cannot free it sooner. On the same date rank order breaks ties.
Keep issuer identifiers stable across ticker changes. Share classes with
a common identifier share the restriction.

A label needs a completed isolated sale at normal cost on the original
evidence. An [exit before a later gap](recovery.md) must also survive
the original receipt checks. Both ordinary and doubled costs enter
evaluation. The doubled case and the shared accounts never supply
labels. `awaiting_release` counts eligible sales still waiting for
a later signal. `released_sales` and `released_dates` describe what
actually reached the fit. Outside-calendar offers remain visible in
the parent horizon's coverage.

`reserved` and `skipped_repeats` include offers still waiting for the
last scheduled session. The comparison and its details cover elapsed
windows only. Check the parent horizon's `pending` count before
comparing totals. A pending date can still appear in
`dates_without_training_sale`.

## Separate the training sample from the start date

| Forecast | What changes |
| --- | --- |
| `prior` | Uses the recorded baseline probabilities. |
| `original` | Uses the original stock forecast. |
| `refit` | Learns from earlier eligible sales, including repeated issuers. |
| `delayed` | Uses the original probabilities until the spaced estimate activates, then the ordinary refit. |
| `spaced` | Learns from the reserved windows only. |

The corrections use the same [score feature](horizons.md) and equal
total weight for each training date. Both need a later calendar year,
at least 300 sales and at least 120 signal dates. The spaced fit uses
separate errors for sale-price rises and positive net profit. It keeps
the refit's gross estimate. The shared accounts keep original sizing
inputs. Compare `training.first_refit` and `training.first_spaced` to
see when each correction first applied.

The [gross return comparison](order_review.md#test-a-change-to-the-return-estimate)
adds a separate account. It keeps the spaced probability votes and changes
the estimated price return used by the allocation and cost checks.

Read `comparison` for the full sample, the two years after warmup and
the next follow-up year. Compare all offers and the original positives
separately. Check completed counts, abstentions, unresolved outcomes,
Brier scores, calibration, false negatives and the always-negative
comparison. A lower Brier score means the probabilities were closer
to the observed outcomes on that sample. A missing score stays unknown.

For a funded comparison, look at each horizon, cost setting and account
separately.

- `spacing_matches` measures every forecast on the purchases completed
  by each account. A model can improve on the same sales and still
  produce worse results when it changes which offers pass.
- `spacing_attribution` splits the total change in ending cash into
  `delayed_minus_refit` and `spaced_minus_delayed`. These are exact
  decimal amounts in the account's currency. Both include the later
  effects of holding different positions. Cash, existing holdings and
  risk limits carry through activation. An incomplete account withholds
  the split. Inspect each pair's last common close instead.
- `spacing_review` uses the [fixed swing checks](forecast_deviation.md)
  against the refit. Review `blocked_by` and the required years before
  interpreting the result. The delayed control cannot override a failed
  comparison. Even a full historical pass needs independent evidence.

For [MCP](agents.md), add `--horizon-replay --training-spacing --funded-horizons`
to the same startup inputs. Ask the agent to call `replay_horizons()`
and explain which issuers were skipped for training, how many offers
were evaluated and when each estimate first had enough evidence.
