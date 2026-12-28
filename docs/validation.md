# Review a frozen probability trial

Use this local check when you already have forecasts recorded for a fixed
five-session study. It reviews an external model's calibration and rejects
overlapping label dates. It cannot authenticate the input, fit a model, publish
predictions or change the screener.

## Try a fictional trial

With the development version installed, run these commands in a new directory.

```sh
stocklab demo --format trial --market uk --output trial.json
stocklab review-trial --manifest trial.json --trial-dashboard trial.html
```

Open `trial.html` offline. The dashboard shows how often the forecasts
were right, how many fills earned money, and whether the gains covered
the losses. The shaded bands show uncertainty around the observed win rates.
The dashed 80% line marks a research question. The example uses invented
weekday sessions and returns. Choosing `us`, `india` or `japan` changes
the exchange and symbols on the same numerical example.

For JSON alone, omit `--trial-dashboard`. A read-only review leaves the
manifest unchanged. To track later updates, use `--checkpoint` in a
separate invocation. Keep the original data and any checkpoints private.

## Try a trial with missing evidence

Save this small example as `trial.json` in a **private directory**. Run the command
twice. The first review reports insufficient evidence. The second skips scoring
and returns `unchanged`.

```sh
stock-pick-lab review-trial --manifest trial.json --checkpoint review.json
```

```json
{
  "format": 1, "kind": "synthetic", "trial": "pilot-1", "exchange": "XLON",
  "model": "forecast-v1", "source": "fixture-1", "policy": "study-v1",
  "registered_on": "2019-12-01", "horizon_sessions": 5, "as_of": "2025-06-30",
  "starts": {
    "fit": "2020-01-01", "calibration": "2022-01-01", "policy": "2023-01-01",
    "outer_test": "2024-01-01", "holdout": "2026-01-01"
  },
  "rows": [
    {"date": "2025-06-02", "ticker": "XLON:ABC.L", "probability": 0.61,
     "state": "completed", "end": "2025-06-09", "known": "2025-06-10",
     "net": 0.004, "double_net": -0.001},
    {"date": "2025-06-30", "ticker": "XLON:002", "probability": 0.32,
     "state": "unresolved", "end": null, "known": null, "net": null, "double_net": null}
  ]
}
```

## Prepare the cohort

Use a single venue, source, policy and model version. Give each an opaque ID.
Keep `synthetic`, `historical`, `forward` and `paper` trials separate. Each manifest
represents a complete eligible cohort, including unselected listings. Include
each exchange-qualified ticker at most once per decision date.

* All dates are exchange-local. The five starts define contiguous intervals
  including the start and excluding the next start. Registration must precede
  the outer test. Keep holdout data outside the file. The cutoff must precede
  the holdout, and all dates must be consistent with that cutoff.
* Use null probabilities during fitting and separate calibration. For policy
  and outer-test rows supply the frozen probability of a strictly positive
  after-cost return conditional on a completed fill. Never convert rank to
  probability. Preserve the original forecast even when costs change.
* For completed fills, supply fractional returns on **identical fills** at
  normal and doubled costs. A flat return is a non-win. For `unfilled`, supply
  both dates and null returns. For `unresolved`, leave dates and returns null.
  The label must end after the decision and be known at or after its end.
  An end or receipt reaching the next stage removes **the entire decision date**.

Registration must fall on or before the review cutoff and strictly
before the outer test. Every review in a reused checkpoint must meet
that timing rule. StockLab leaves a conflicting checkpoint unchanged.
Preserve it and review the original registration and cutoff dates before
starting a separate trial.

## Interpret the review

The review withholds outer scores if any eligible outcome is unresolved or
if the retained data contains fewer than 300 completed fills, 120 distinct
decision dates or 1,095 days between first and last completed decision dates.
Fitting needs 20 completed fills over four dates. Calibration needs eight
over two dates. Both stages need wins and non-wins. Policy and outer test
each require a completed fill.

The best available status is `diagnostic_only`. Read both cost scenarios.

| Output | Interpretation |
| --- | --- |
| `hit_rate_pct` | Wins divided by all completed outer fills. This describes the whole submitted cohort. Use a separate selection replay for top picks. The 80% hypothesis remains unverified. |
| `wilson_95_pct` | Approximate 95% interval under independent fills. Clustering by date and issuer can make this interval too narrow. |
| `brier`, `log_loss` | Mean squared probability error and mean negative natural log likelihood. Likelihoods have a floor of 1e-15. Each date with completed outcomes receives equal total weight. Lower scores indicate less error. |
| `bins` | Five equal-width probability bands. Each includes its lower endpoint and the last includes 1. Compare weighted forecasts with observed frequencies. |
| `policy_supported` | Count of completed outer fills with forecasts of at least 0.55 whose policy-stage band has at least 20 completions on five dates, including five wins and five non-wins. Support alone gives no profitability estimate. |
| `positive_expectancy` | Count of supported fills with positive estimated net return from the forecast and its policy-stage band. Mean wins and non-wins use the original equal-date weights conditioned on band and class. These estimates do not determine actual fills. |
| `vs_fit_rate` | Paired Brier difference against the date-weighted fitting win rate. Negative means lower error. An unfilled outer slot makes the paired date incomplete. |

Read `classification` separately from `hit_rate_pct`. The fixed 0.5 threshold
counts a tie as a predicted win. A zero return is an actual non-win.
`true_wins`, `false_wins`, `missed_wins` and `true_nonwins` partition the
completed outer fills. `accuracy_pct` counts both correct classes and
`fit_rate_accuracy_pct` uses the same threshold on the normal fitting rate.
Both percentages give each completed fill one vote. If every sale loses money,
a model predicting only non-wins has perfect classification accuracy and a
zero hit rate. The threshold has no effect on selection or calibration.

Use `outer.fit_predicts_win` for the baseline's decision. StockLab
averages the fitting dates' exact win fractions before comparing the
result with one half. A tie predicts a win. A value just below one half
can also display as `0.5` in `outer.fit_rate` after rounding. Both cost
scenarios use the same original decision.

Paired intervals use 300 circular moving-block bootstrap draws for each of
5, 10 and 20 consecutive **observed decision dates** with seeds 1729 plus
block length. The 95% percentile intervals require 80 complete dates and no
missing pairs. These intervals leave out selection bias and repeated testing.

## When does a forecast cover its costs?

Read `outer.net.policy_payoffs`. Start with `completed`, then subtract
`below_cutoff` and `unsupported` to get `supported`. An unfilled order
stays outside all of those counts. Within supported fills, `positive`,
`zero` and `negative` describe **estimated** returns.

In the fictional trial, earlier winners in the highest probability band
earned 2% on average. Other fills lost 8% on average. An 80% forecast
therefore breaks even. A gain requires a higher probability. If doubled
fees leave winners with 1% and increase the average loss to 9%, the
break-even probability rises to 90%. StockLab uses exact fractions for
the comparison, even when the displayed values round to a tie.

For each policy band, `break_even_probability` equals the magnitude of
the mean non-win divided by the difference between the two means.
Unsupported bands have a null threshold. Earlier policy dates provide
the weights and payoffs. Later outer outcomes play no role in that estimate.

| Question | Where to look |
| --- | --- |
| Which expectations were positive? | `outer.net.policy_payoffs.bands` gives counts by forecast band with its earlier sample size and break-even probability. |
| How did those fills turn out? | `outer.net.policy_payoffs.realized.positive` shows actual wins, flat fills, losses, dates and the mean fractional return per fill. Empty groups have null rates. |
| Did these same fills survive doubled costs? | Read `double_cost` inside the same group. `wins_lost` includes former wins that broke even. |
| Which estimates stay positive if we change the policy payoffs too? | `outer.double_net.policy_payoffs` uses doubled costs on the earlier policy observations and recomputes the groups using unchanged forecasts. |

The group means give each completed fill equal weight. They exclude unfilled
orders and do not represent a shared account. A high win rate can coexist
with a negative mean return. Review the full cohort, cost sensitivity and
uncertainty before drawing conclusions about any subset.

## Resume locally

Point the same command at the complete updated manifest. Keep original rows
and predictions, add decisions after the last reviewed cutoff and resolve
pending labels only with newly available receipts. Changed settlements,
removed decisions or revised parameters require a separate study. An update
recomputes the affected trial, retaining earlier evidence IDs, support,
blockers and score summaries. A later cutoff without new evidence closes
the intervening dates to backfills and skips the calculations.
On the first review of a checkpoint created before `policy-payoffs-v2`,
StockLab keeps the existing history and appends one recalculation with
the new scoring method. The evidence ID stays the same for unchanged
observations. This recalculation adds no independent evidence.
The checkpoint uses local checksums and a
single-writer lock. After an interruption verify the original evidence and
that no writer is active before clearing a leftover `.lock` file.

The manifest and checkpoint each have a 16 MB limit. A review admits at
most 200,000 rows, 100,000 fit rows and 10,000 decision dates. Keep the
original dated records separately. Local files cannot prove registration
time, data provenance, sealed forward collection, absence of omitted trials
or an untouched holdout. A production probability would require independent
verification of those conditions and a reviewed model adapter.

## Check the numerical implementation offline

```sh
python -m stock_pick_lab.model_check
```

This separate self-test accepts no inputs. It generates four fictional
listings on a weekday calendar, screens the full pool weekly, and simulates
five-session reference lots with normal and doubled costs. The stress
case reprices the original quantity on the same exit date, even if
the higher debit would exceed the original budget. A label becomes
available only after the fifth session. The same chronological boundaries,
whole-date purges and evidence thresholds apply. The generator stops before
the holdout. No fitted parameters are saved.

The logistic model uses close / SMA200 − 1, SMA50 / SMA200 − 1 and
arithmetic ATR14 / close. It runs 200 gradient steps of 0.05 with an L2
penalty of 0.1. Separate sigmoid calibrations of the frozen raw logit and
the trend feature use only calibration dates, 300 steps of 0.05 and L2 of
0.01. Each fit starts at zero, leaves the intercept unpenalized and gives
each date equal weight. Its own partition determines means and population
standard deviations. A constant feature uses scale 1. Standardized values
are clipped to the range from −10 to 10.

The report compares the calibrated model with the separately calibrated
trend and the constant fitting win rate. Both cost scenarios use the same
forecasts. The fixture and its test assertions check software behavior only.
These numbers cannot establish an edge, authenticate a model or forecast
an actual stock.
