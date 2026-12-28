# Can a top-three list find a winner and still lose money?

Yes. In this fictional US example, a ranking based on the estimated
chance of a profitable sale finds at least one winner on all four
fully observed comparison dates. Yet it loses **$22.55 per slot** at
normal costs. Ranking the same eligible stocks by the original
five-session direction forecast earns **$24.59 per slot** in this example.

The other sales matter. So does the size of each loss.

## Reproduce the comparison

After [installation](../README.md), run this Python in an empty directory.
All data, model coefficients and calendars in the example are fictional.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = lab("demo", "--format", "slot-replay", "--market", "us", "--output", "example")
inputs = ["--evidence", demo["evidence"], "--as-of", demo["as_of"],
          "--selector", "full", "--book", demo["book"], "--study-id", demo["study_id"]]
audit = lab("review-forecasts", *inputs)
args = [*inputs, "--reservation-set-id", audit["reservation_set_id"],
        "--release-before", "2025-12-25", "--rank-review",
        "--funded-horizons", "--order-review"]
result = lab("replay-horizons", *args, "--order-dashboard", "rankings.html")
review = result["rank_review"]
for horizon in ("swing", "positional"):
    print(horizon, review[horizon]["status"])
    for period in ("released", "later"):
        for cost in ("normal", "doubled"):
            case = review[horizon][period][cost]
            comparison = case["purchase"]
            sales = case["sales"]["profit_first"]
            print(period, cost, comparison["complete_dates"], comparison["incomplete_dates"])
            print(comparison["mean_cash"], comparison["winner_frequency"])
            print(sales["wins"], "wins in", sales["completed"], "completed sales")
            overlap = case["overlap"]
            print(overlap["qualifying_dates"], "qualifying dates", overlap["disjoint_windows"], "disjoint windows")
            for group in ("first", "repeat"):
                part = overlap["profit_first"][group]
                print(group, part["offers"], part["completed"], part["wins"], part["win_bounds_pct"])
```

Open **rankings.html** and find **Top three by profit probability**.
Look at the released swing results. The purchase rules left more
than three eligible names on five of six signal dates. One of the
five dates has an unknown result somewhere in the eligible pool.

| Selection on the four complete dates | Normal USD per slot | Doubled USD per slot | Dates with a winner at normal costs |
| --- | ---: | ---: | ---: |
| Profit rank | −22.55 | −37.56 | 4 of 4 |
| Direction rank | +24.59 | +6.97 | 3 of 4 |
| Uniform draw, expected | −6.25 | −23.60 | 88.75% |
| Cash | 0.00 | 0.00 | 0% |

Across **all six** mature dates at normal costs, the profit-ranked
purchase list produced 6 winning sales out of 16 completed sales.
One more offer did not fill. These are overlapping simulations.
Neither the four-date comparison nor the fill count establishes
independent performance. No later-period comparison is available
in this short example.

## How much of the list repeats an earlier signal?

In this example, **11 of 17 offers** on the profit-ranked list repeat
an issuer. All six qualifying dates fit inside a single 15-session
window. Counting 16 completed sales as independent observations
would overstate how much market history this example covers.

| Profit rank at normal costs | Offers | Completed sales | Net wins | USD per completed sale |
| --- | ---: | ---: | ---: | ---: |
| First offers | 6 | 5 | 2 | −65.76 |
| Repeats | 11 | 11 | 4 | −2.56 |

The first offer reserves the issuer through its scheduled end session.
If a 15-session signal starts at session 10, an offer for the same
issuer at session 25 counts as a repeat. At session 26 it can be a
first offer again. A refusal or early sale keeps the original end
date. Repeats never extend it or bring in a replacement stock.

Read `overlap` within each period and cost. Each ranking and horizon
has its own reservations. They follow the recorded issuer across
symbol changes. A withheld signal can reserve an issuer across the
cutoff. Missing decisions leave gaps in that history. Both costs use
the same offers. See `details[].first_offers` for their tickers.

- `qualifying_dates` counts mature dates with at least one eligible
  purchase. `disjoint_windows` counts the maximum number of those
  signal-to-end windows with no shared session. Different companies
  can still react to the same event.
- `profit_first` and `direction_first` each group sales in two ways.
  Compare `first` with `repeat` to check concentration. Separately,
  `limited` covers pools of three or fewer. In larger pools, `same`
  and `different` compare the selected names regardless of their order.
  Each grouping accounts for every offer. Adding the two groupings
  together would count each offer twice.
- `win_bounds_pct` and `rise_bounds_pct` show how unresolved offers
  could affect net wins and price rises. For two wins in five
  completed sales with one additional unknown, the range is 2/6 to
  3/6. Known no-fills stay out. With no completed or unresolved
  offers, both ranges are unavailable. These ranges describe missing
  outcomes. The Wilson interval separately describes sampling uncertainty.

## What changes when the cutoff moves?

```mermaid
flowchart TD
    A[Original WATCH screen] --> B[Keep recorded direction scores]
    B --> C[First three by direction]
    C --> D[Apply purchase checks after selection]
    B --> E[Apply purchase checks to every candidate]
    E --> F[First three by direction]
    E --> G[First three by profit estimate]
    E --> H[Uniform selection of the same size]
    F --> I[Compare cash and winners on the same dates]
    G --> I
    H --> I
```

The engine freezes both horizons and all lists before reading opening
or sale outcomes. It checks the original model, calendar, signal prices,
issuer identities and forecasts. A second pass must reproduce the
selections and reserved sizes exactly. The `selection_id` identifies
these choices. The `review_id` also binds the split, receipts, missing
dates and outcomes. Changing the number of details shown leaves both
IDs unchanged.

- **Ranking** uses every direction-scored WATCH listing, including
  blocked orders. A direction score of zero is valid. An explicit
  abstention stays out of both lists. Missing profit estimates sort
  last. Exact ties use the qualified ticker.
- **Purchase** also requires a positive ordinary quantity and a
  protected-sale price-rise estimate of at least 0.50. The estimated
  probability of a net gain must exceed the profile's original training
  prior and cannot exceed the price-rise estimate.
- **After the cutoff** applies the purchase checks only to the first
  three direction-ranked stocks. Vacancies stay empty. Every selection
  keeps its original place after a refusal or missing opening.

The five lists appear under `sales` and in each dated detail.

| Field | Candidates | Order |
| --- | --- | --- |
| `original` | Direction-scored | Direction |
| `profit` | Direction-scored | Estimated probability of a profitable sale |
| `direction_first` | Passed purchase checks | Direction |
| `profit_first` | Passed purchase checks | Estimated probability of a profitable sale |
| `after_cut` | Original three that passed purchase checks | Direction |

In `details[].listings`, inspect `direction_rank`, `judgment`, the
estimates and both planned quantities. `reconstructed` flags a listing
outside the original three. These estimates come from the same frozen
[15- and 90-session profiles](horizons.md). They were never recorded as
original calls. This review does not fit a new model or change rankings
in the current stock picker.

## What counts as evidence?

Use `--rank-review --release-before YYYY-MM-DD` with `replay-horizons`.
Choose the date before examining results. With the
[read-only server](agents.md), add `--horizon-replay` and ask for
`replay_horizons().rank_review`. The funding and order flags in the
example enable the separate dashboard. The ranking comparison itself
works without them.

- **Time.** Released windows end strictly before the chosen exchange-local
  date. Later signals start on or after it. Earlier windows crossing the
  boundary are withheld, even if a sale closed early. Only fully elapsed
  windows inside the registered calendar can be graded. The original
  terminal decision sets the evidence cutoff. A later price repair cannot
  rescue a missing session.
- **Orders.** Each listing gets a separate budget of one tenth of study
  capital and a planned stop allowance of one two-hundredth. The signal
  close determines a maximum whole-lot quantity under that venue's
  costs and prior volume. The same selections run under both cost schedules.
  A doubled-cost reservation can be smaller. These isolated budgets cannot
  measure portfolio drawdown. Use [funded accounts](order_review.md) for
  shared cash, concurrent holdings and portfolio measures.
- **Cash.** Vacancies, zero-sized orders with known costs and confirmed
  no-fills contribute zero. Missing costs, incomplete price paths on a
  positive ticket or an unresolved sale keep cash unknown. The order
  simulation uses an opening in the next session, a stop, a capped target
  and a time exit. Daily bars cannot establish execution priority.
- **Benchmark.** Use `paired_benchmark.purchase` for the same eligible
  dates with complete stock and index data. Each slot receives one
  tenth of study capital. Divide its net cash by that budget and
  subtract the index return over the full window. `mean_excess_pp`
  averages those differences in percentage points. Unused cash earns
  zero. Check `dates` and `missing_index` before interpreting the
  average. The separate `mean_benchmark_return` is a fractional index
  return over all mature windows with available benchmark prices.
- **Matched dates.** A choice date has more than three candidates in
  the relevant pool. Each such date with a fully observed pool has
  equal weight. Compare `chosen` (profit), `reference` (direction),
  `uniform` and `cash` within the same cost schedule. Different costs
  can have different complete dates. Reordering the same three tickers
  leaves membership unchanged.
- **Uniform expectation.** For three distinct names from a pool of
  size `n` containing `w` winners, the probability of at least one
  winner is `1 − C(n − w, 3) / C(n, 3)`. Expected cash per slot equals
  the pool mean. No random seed or simulated draws are needed.
- **Uncertainty.** `winner_bounds` varies missing winner labels on
  every choice date. The same unknown stock gets the same outcome in
  each alternative. Bounds on differences preserve that overlap.
  They describe missing evidence. Wilson intervals on completed sales
  describe sampling uncertainty under an independence assumption that
  overlapping holdings can violate.

The historical checks require higher purchase cash per slot than the
direction ranking, uniform selection and cash in both periods and at
both costs. Profit-ranked purchases also need positive mean cash per
completed sale and a profit factor above 1.5. A failed check yields
`failed`. Without a failing check, missing comparisons, incomplete
purchase evidence or an undefined profit factor leave
`insufficient_evidence`. Even `met_in_sample` only supports further
research. The review cannot establish forward accuracy or promote a model.
