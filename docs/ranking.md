# Compare two frozen rankings

Did the new ordering favor the higher after-cost return on the same date?
Did the same names keep coming first? The local review accepts previously
recorded ranks and direction calls on a common eligible pool. It does no
fitting, threshold search, selection replacement or portfolio simulation.

Save the fictional example in `ranking.json`, then run

```sh
stock-pick-lab review-ranking --manifest ranking.json
```

```json
{
  "format": 1, "exchange": "XTKS", "kind": "synthetic", "as_of": "2025-06-10",
  "policy": "fixed-5", "model": "challenger-1", "control": "reference-1",
  "horizon_sessions": 5,
  "rows": [
    {"date": "2025-06-02", "maturity": "2025-06-09", "ticker": "XTKS:0051",
     "issuer": "company-1", "rank": 1, "control_rank": 2, "up": true,
     "control_up": true, "state": "completed", "known": "2025-06-10",
     "outlay": 10000, "proceeds": 10200, "cost": 50},
    {"date": "2025-06-02", "maturity": "2025-06-09", "ticker": "XTKS:0052",
     "issuer": "company-2", "rank": 2, "control_rank": 1, "up": false,
     "control_up": true, "state": "completed", "known": "2025-06-10",
     "outlay": 10000, "proceeds": 10010, "cost": 50}
  ]
}
```

Both gross values increased. Only the first lot earned a net profit. The
challenger got one of two directions right and placed the higher net return
first. That makes its `direction` 0.5 and `ordering` 1. One pair provides
little evidence about future selections.

## Prepare your file

Use a separate file for each venue, policy, horizon, quote unit and study
kind (`synthetic`, `historical`, `forward` or `paper`). Retain the original
timestamped decisions separately. File contents and local hashes cannot
prove when predictions were made. The review accepts at most 16 MB, 10,000
decision dates and 1,000,000 within-date pairs.

* Submit all eligible names scored by both models on each decision date.
  A ticker and an issuer may each occur just once per date. Use a stable
  issuer identifier through ticker changes. Rank 1 is best. Submit positive
  integer ranks and Boolean forecasts of a strictly positive gross move.
* Use exchange-local dates. Supply the full horizon's original `maturity`
  for every row, even after an early exit. Keep the whole date `pending`
  before maturity with null receipt and amounts. At maturity use
  `unresolved` if the outcome remains unknown, also with nulls.
* For `completed` or `unfilled` outcomes set `known` to the first receipt
  date after the signal and through the cutoff. Unfilled amounts stay null.
  For completed lots supply positive gross entry outlay, nonnegative gross
  proceeds and nonnegative total costs as **integers in the same minor unit**.
  Keep the same lot, basis and cash distributions across both rankings.
  Review corporate actions and the actual calendar separately.

## Read the results

`overall` and each entry in `years` report the observed first and last
decision dates. Calendar years may be partial. Values are fractions.

* `base` uses (proceeds − outlay − costs) / outlay. `double` doubles costs
  on the same completed lots. A tie in realized return removes the pair.
  A tied prediction earns half credit. Each scored date gets equal weight.
  Direction uses completed names on those same dates, and `wins` counts
  strictly profitable completed lots across all dates.
* `difference_bounds` measures how far challenger ordering minus control
  ordering could move if unresolved pairs favored either side or dropped
  out as ties. Each hypothetical outcome applies to both models. Letting
  different pairs vary independently gives conservative bounds, including
  dates with no known pair. These bounds describe missing data only.
* `uncertainty` uses the [paired block method](validation.md). Missing
  pairs suppress intervals. Pairs sharing a lot do not provide independent
  evidence. An unfilled or pending lot contributes no pair.
* `top` counts first choices before outcomes, breaking ties by ticker.
  `largest_share` is one issuer's largest share of first-choice dates.
  `changed_vs_control` counts dates with a different first ticker. A missed
  fill stays missed. Concentration of first choices does not measure funded
  exposure, account profit or drawdown.
