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

Try `2025-10-01` for both commands' `--as-of` value to see the shorter
window finish first. For agent access add `--horizon-replay` to
[`serve`](agents.md#compare-forecasts-and-recent-reports) with the same
inputs. The CLI and MCP tool use the same calculations.

### Check what changed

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
