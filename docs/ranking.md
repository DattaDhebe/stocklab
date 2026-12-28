# Compare two frozen rankings

Did the new ordering favor the higher after-cost return on the same date?
Did the same names keep coming first? The local review accepts previously
recorded ranks and direction calls on a common eligible pool. It does no
fitting, threshold search, selection replacement or portfolio simulation.

## Did the model beat the control's actual picks?

Run this example in an empty directory with the development version installed.
It creates a fictional archive and an offline dashboard. Both commands
require a new output path.

```sh
stocklab demo --format ranking --market us --output saved-ranks.json
stocklab review-ranking --manifest saved-ranks.json --ranking-dashboard ranking.html
```

Open **ranking.html**. Three fictional dates show how the answer changes
with the number of stocks you select. The model's first pick beat the
eligible pool and trailed the control's first pick. For up to three
names, the model came out ahead. The comparison has too few dates for
an uncertainty interval.

| US example | Model first pick | Control first pick | Eligible pool | First pick gap | Top three gap |
| --- | ---: | ---: | ---: | ---: | ---: |
| Normal costs | +0.95% | +1.58% | −0.17% | −0.63 pp | +0.49 pp |
| Doubled costs | +0.83% | +1.46% | −0.29% | −0.63 pp | +0.49 pp |

These are equally weighted mean net returns and model minus control
differences in percentage points. The demonstration uses made-up prices,
weekday dates and flat charges. Try `uk`, `india` or `japan` with separate
outputs. The examples share the same fictional rankings and vary the
fees. They provide no evidence about market performance.

For an [agent](agents.md), add `--ranking-manifest saved-ranks.json` to
your usual `stocklab serve` command and call `review_ranking()`. The
server loads the report once. The report has its own venue, date and
coverage, independent of the active shortlist.

## Try a single date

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

`overall` and each entry in `years` report the first and last observed
decision dates. Calendar years may be partial. The file cannot establish
whether any dates or eligible names were omitted.

### Compare selected stocks

Start with `overall.base.top_1` and `overall.base.top_3`, then check
`overall.double`. Each cost case uses the same submitted lots. Lower ranks
come first and the qualified ticker breaks ties. Select up to three stocks
on each side before looking at direction or outcomes. A refusal never
brings in a substitute. Legacy `INDEX` files retain their ordering results
and have no stock selections.

| Field | How to read it |
| --- | --- |
| `pool` under each cost | All eligible stocks. An unknown sale outside both lists can hide this average while leaving both selected lists measurable. |
| `common_places` | Number of shared names summed across dates. Reordering the same stocks counts under `reorder_only_dates`. |
| `both_complete` | Dates when every stock selected by either side had a completed sale. Check `model_only_complete`, `control_only_complete` and `neither_complete` for gaps. |
| `model` and `control` | Mean return and strictly profitable fraction in percent. Each date has equal weight. Within a date each pick has equal weight, except for `mean_principal_weighted_return_pct`. |
| `difference` | Model minus control. Return and win gaps use percentage points. Full gaps require both lists to be complete on every submitted date. |
| `paired_sales` | A separate comparison restricted to fully sold dates. This subset can be biased. |
| `return_uncertainty` | Fractional return differences and 95% moving-block intervals from 80 to 10,000 fully paired dates. Repeated issuers and overlapping dates can share risks. |

`mean_net_cash` is the mean of daily sums in submitted minor units.
Verified unfilled orders contribute zero cash. Pending and unresolved
orders leave cash unknown. Identical orders cancel in the cash difference,
even when their proceeds are unknown. That cancellation cannot establish
either list's profit or win rate. These isolated lots cannot measure
drawdown on a shared account.

Expand **Individual sales and missing outcomes** to see the
[sensitivity calculation](paired_orders.md#could-missing-sales-change-the-answer).
The control is the first list and the model is the second. Pending dates
and overdue receipts both add unknowns. Earlier confirmed sales on
incomplete dates still count toward `observed`. Costs are in the same
minor units as proceeds. An archive can include cash distributions
without recording them separately, so the price-rise and settled-income
fields stay unavailable. The original gross direction score is unchanged.

Keep `selection_id` alongside the original decisions. It covers the
study identifiers, horizon, dates, tickers, issuers, ranks and calls.
New receipts and a later cutoff change `input_id` without changing
`selection_id` when the decision table stays fixed. Adding another
signal date changes both. Neither identifier proves when a call was made.

### Compare the entire ordering

Ordering and gross direction scores are fractions. A single-name date
can have a first-pick return even though it provides no ordering pair.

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
