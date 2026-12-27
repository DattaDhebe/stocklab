# Compare two holding periods on the same stocks

A five-session direction forecast asks whether the fifth close will
exceed the entry price. A stop or target can close a position much sooner
than its maximum holding period. Stock Pick Lab can record two additional
estimates for each ranked stock.

| Profile | Maximum sessions from entry | Recorded estimates |
| --- | ---: | --- |
| `swing` | 15 | Higher sale price, net gain, signed gross return |
| `positional` | 90 | Higher sale price, net gain, signed gross return |

**Both longer horizons are ungraded.** The original five-session forecast
still has its own evaluation. The comparison never allocates capital,
changes the direction vote or supplies a verified probability.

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
No elapsed date proves a fill.

The intended simulation uses the study capital independently per listing,
entry at the next eligible session's opening with entry day counted as
session one, an initial stop, a capped target with blocked-sale retries
and standard local charges. Reliable grading requires the original entry
decision, execution and exit evidence, corporate actions, costs and the
whole observation window. Until those checks are available, graded sales
stay zero and net profit and accuracy stay null.
