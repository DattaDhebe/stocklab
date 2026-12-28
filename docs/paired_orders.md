# Does accounting for order size change which stocks rank first?

Compare two rankings on the **same eligible stocks at the same close**.
Both estimate the chance of a net gain. One uses the frozen price model.
The other uses the model's price-rise estimate and the fraction of prior
rises large enough to cover the proposed order's costs.

In the fictional US example the first pick changes on one of the two
earlier swing dates. The top three contain the same names on both dates,
in a different order. Their net cash is identical. Only one date has
confirmed sales for every pick, so the dashboard leaves the full win
comparison unavailable.

## Open the dashboard

Install the development checkout with `python -m pip install ".[mcp]"`.
Run this Python example in an empty directory. It uses generated prices,
invented model coefficients and a fictional weekday calendar. It takes
longer than a simple screen because it checks the earlier sale history.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = lab("demo", "--market", "us", "--format", "paired-replay", "--output", "example")
inputs = ["--evidence", demo["evidence"], "--selector", "full", "--as-of", demo["as_of"],
          "--book", demo["book"], "--study-id", demo["study_id"]]
audit = lab("review-forecasts", *inputs)
args = [*inputs, "--reservation-set-id", audit["reservation_set_id"],
        "--paired-orders", "--release-before", demo["release_before"],
        "--funded-horizons", "--order-review"]
result = lab("replay-horizons", *args, "--order-dashboard", "orders.html")
review = result["paired_orders"]
for horizon in ("swing", "positional"):
    for period in ("released", "later"):
        window = review[horizon][period]
        print(horizon, period, window["scored_mature_dates"], "scored of", window["mature_dates"])
        for cost in ("normal", "doubled"):
            row = window[cost]["top_3"]["overall"]
            print(cost, row["membership_changed_dates"], "membership changes")
            print(row["both_complete"], "dates with all sales", row["difference"])
```

Open **orders.html** and find **Did the order-aware ranking change the
result?** Try `uk`, `india` or `japan` in a fresh directory. For JSON alone
omit the funded, order review and dashboard options. For an agent use
`stocklab serve --horizon-replay` with the same `args` and call
`replay_horizons()`. The server binds the inputs at startup.

## Read the result

| Field | Interpretation |
| --- | --- |
| `released` | The full observation window ended strictly before the cutoff. |
| `later` | The signal itself falls on or after the cutoff. |
| `withheld_dates` | Recorded earlier signals whose full window could not be released before the cutoff. |
| `unscored_dates` | A mature screen lacks a required estimate. Check `unavailable_scores` and `pools`. |
| `membership_changed_dates` | At least one selected name differs between the lists. |
| `reorder_only_dates` | The same names appear in a different order. |
| `difference` | The order estimate's result minus the price estimate's result. |
| `paired_sales` | Only dates with confirmed sales for every pick on both nonempty lists. Selection bias can affect this subset. |

Inspect `details` for the original signal date, names, exact probabilities,
issuer, quantities, no-fill reasons and cash by cost case. A listing outside
the original offers has a reconstructed forecast. The detail limit changes
only the number of examples shown. The selection identifier binds both
rankings before settlement. The review identifier also includes the period
split and outcomes.

## What the comparison holds fixed

* Rebuild the complete WATCH screen using the evidence visible at its
  scheduled decision. Check the original forecasts against the saved book.
  Size each order independently with one tenth of study capital and a
  planned loss allowance of one two-hundredth. Use only positive ordinary
  reservations. Neither the prior five-session rank nor the earlier
  keep decision can remove a stock from this comparison.
* Use [annual order estimates](horizons.md) from dates whose full sale
  windows matured before the signal year. Require at least 300 completed
  sales on 120 distinct dates, including rises and non-rises. A missing
  estimate on any eligible stock withholds both rankings for that date.
* Sort each estimate from highest to lowest, breaking exact ties by
  exchange-qualified ticker. Compare first place and up to three names.
  Freeze those names under both cost schedules. Size the doubled-cost
  orders separately. Never replace a failed opening with the next stock.
* Use only evidence available by the scheduled terminal decision. An
  independently confirmed sale before a later gap can count. An open
  holding or a missing opening cannot supply a completed sale.

## Why cash and return coverage differ

An empty slot or a verified refusal contributes zero cash. Missing proceeds
make the affected list's cash mean unknown. Identical orders cancel before
calculating the difference. For example, suppose both lists include A,
whose sale is unresolved. The price list also earned 12 on B and the order
list earned 17 on C. The difference is 5 even though neither list has a
known total. An unmatched unresolved order would also hide the difference.

Returns divide each sale's after-cost gain, including settled income,
by its purchase principal before fees. Average across picks within each
date, then across dates. Wins require a strictly positive gain. A single
unfilled or unresolved selection prevents a full return or win comparison.
Index returns use the whole horizon. A missing index value hides the
benchmark mean.

Means describe scored mature dates. Report missed, open, pending and
unscored dates alongside them. For 80 to 10,000 complete dates,
`overall.return_uncertainty` gives moving-block intervals on the difference
in **fractional** returns. Overlapping dates and repeated issuers can share
risks. These intervals cannot correct for trying multiple strategies.

The primary historical check uses the swing top three. Each signal year
within each period needs positive order cash and a positive difference at
both costs. Missing dates or cash prevent a pass. Review positional and
first-place results separately. The comparison cannot promote a model or
establish forward accuracy. Use the [funded replay](horizons.md) for
account cash, drawdown and exposure.
