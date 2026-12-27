# Check five-session price direction

Use this read-only diagnostic for an existing archive of forecasts. It asks
whether the fifth subsequent close exceeded a hypothetical opening price.
An earlier stop can still have caused a loss. Use the [economic replay](economics.md)
for after-cost fills and [trial review](validation.md) for profit probabilities.

Save this fictional input as `direction.json` in a private directory and run

```sh
stock-pick-lab review-direction --manifest direction.json
```

```json
{
  "format": 1, "exchange": "XTKS", "model": "example-1", "kind": "synthetic",
  "as_of": "2025-01-14", "test_year": 2025,
  "sessions": ["2025-01-06", "2025-01-07", "2025-01-08",
               "2025-01-09", "2025-01-10", "2025-01-14"],
  "rows": [
    {"date": "2025-01-06", "ticker": "XTKS:001", "issuer": "Company-1",
     "probability": 0.6, "trend": 0.04, "momentum": 1.5,
     "close": 10000, "stop": 9900, "open": 10000, "open_ok": true,
     "closes": [9800, 9990, 10000, 9999, 10006], "known": "2025-01-14"}
  ]
}
```

The final close beats 10005 under five basis points of slippage and falls
short of 10010 at ten basis points. Both checks reuse the original forecast.
One observation cannot establish accuracy.

## Supply the complete screened pool

* Keep one venue, fixed price tick, model version and study kind
  (`synthetic`, `historical` or `forward`) per file. Supply all exchange-local
  sessions through the cutoff in chronological order, including exceptional
  sessions. The file limit is 16 MB and 10,000 sessions.
* Include each eligible ticker and issuer once per signal date. Record the
  original close, stop and controls before the next opening. Use positive
  `trend` equal to close / SMA200 − 1. Divide 63-session return by the
  population deviation of 20 daily log returns times √63 for `momentum`.
  Use null momentum and probability for unavailable history or deviation
  at most 1e-12. Record the external probability of a rise on every other
  name, or abstain across the entire date with nulls. Before `test_year`
  supply null probabilities.
* Express prices in integer ticks. Set `open_ok` false for unavailable,
  restricted or single-price openings. Use a null opening if missing. The
  opening must exceed the original stop. Both quoted and slipped prices
  must fall within 0.5% of the signal close. Half ticks round upward.
* Supply up to five later closes in session order. Use nulls for missing
  quotes, issuer changes or unsupported corporate actions. Never shorten
  the path to bridge a gap. Before session five, supply exactly the available
  session slots and a null receipt. At maturity, `known` is the date the
  complete path or a documented gap became known. If the outcome has yet
  to arrive, leave both the receipt and final close null.

## Read the controls

`overall` and `years` cover signals starting in the first test year.
Accuracy and Brier error give each known observation equal weight. A
forecast of 0.5 counts as up. A flat price counts as a non-rise.
`accuracy_bounds` assigns all unknown labels incorrectly and then correctly.
Pending and unfilled rows stay separate. A mature path with any missing
close stays unknown even if the opening was refused. Only a complete
observation can be classified as unfilled. The bounds describe missing
labels only. The report verifies neither the calendar nor original forecast
timing.

The fixed 0.5 control needs no history. Each January the prior-frequency
control uses known five-basis-point outcomes on earlier decision dates
whose last receipt strictly preceded January 1. A missing receipt withholds
the entire date. Each admitted date has equal weight. Require 300 known
outcomes across 120 dates and both classes. The same control applies under
stress. A group with incomplete control coverage receives null prior scores.

Each ranking reserves up to three places before inspecting openings. Ties
use ascending ticker. Compare `top_known` with `reserved_slots` for coverage.
Paired rise rates give equal weight to dates with three known choices per
ranking, no unknowns in the comparable pool and at least four known outcomes.
Missed choices remain vacant. No model is trained, promoted or served.

## Optional check for delayed forecast errors

```sh
stock-pick-lab review-direction --manifest direction.json --recent-errors
```

This adds a separate `recent_errors` diagnostic. The original scores,
rankings and opening decisions remain unchanged. The one-date example
above returns `insufficient_evidence`.

The check starts with an empty history in `test_year`. For each earlier
signal date, it averages the rise indicator minus the **original** forecast
across known five-basis-point outcomes. A receipt becomes usable only after
its entire receipt date has passed. If different names arrive at different
times, each receipt contributes only to subsequent calculations. Missed
fills and unknown paths supply no feedback.

After 63 qualifying dates, the diagnostic adds half the mean error of
the latest 63 signal dates and clips the result to [0, 1]. It gives each
date equal weight and carries history across years. The annual prior has
its own error history based on the rate available for each original signal.
Adjusted estimates and the ten-basis-point scenario never supply feedback.

Compare `adjusted_known` with `known` and `adjusted_dates` with
`forecast_dates`. Scores include the initial waiting period.
`primary` groups the first three test years. `years` includes each year
separately, including later or partial years. For a comparison after the
three-year window, each year needs known labels, there must be no pending
horizons, and both adjustments and prior controls need coverage.

The five-basis-point comparison checks whether Brier error fell against
the original model, prior, adjusted prior and fixed 0.5 control. It also
checks for a reduction against the original model in at least two years
and no decline in overall accuracy at the 0.5 boundary. Failure returns
`criteria_not_met`. Even a `research_only` result reuses historical
observations and gives no independent evidence about returns.
