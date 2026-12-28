# Would selling after a profitable close have helped?

A stock can finish Tuesday above break-even and open Wednesday at a
loss. StockLab records the decision at Tuesday's close and tests the
sale at a later opening. The comparison keeps the original 15-session
swing offers, ranks, entry sizes and forecast grades.

| Rule | Decision |
| --- | --- |
| Hold | Keep the original stop, target and time exit. |
| Book | After the first eligible profitable close, try to sell the whole position at the next executable opening. |
| Learned | Choose Book only when the frozen model predicts higher net proceeds. Otherwise keep Hold. |

## Run the offline example

After [installation](../README.md), run this Python example in a new
directory. It creates fictional prices and a dated forecast book.
Open `exits.html` and find **Swing exits**. Omit `--detail-limit 0` to
inspect individual decisions and opening attempts in the JSON.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = lab("demo", "--format", "horizon-replay", "--market", "us", "--output", "example")
inputs = ["--evidence", demo["evidence"], "--as-of", demo["as_of"],
          "--selector", demo["selector"], "--book", demo["book"], "--study-id", demo["study_id"]]
audit = lab("review-forecasts", *inputs)
args = [*inputs, "--reservation-set-id", audit["reservation_set_id"],
        "--profit-review", "--funded-horizons", "--order-review", "--detail-limit", "0"]
report = lab("replay-horizons", *args, "--order-dashboard", "exits.html")
review = report["profit_review"]
for cost, result in review["costs"].items():
    sample = result["comparison"]["all"]["annual_positive"]
    print(cost, "Matched", sample["paired"], "Unresolved after review", sample["unresolved_reviewed"])
    for rule, policy in sample["policies"].items():
        print(rule, policy["wins"], policy["win_rate_pct"], policy["equal_date_return"])
print(review["verdict"]["status"])
```

For JSON alone, add `--profit-review` to a [historical replay](horizons.md).
For [MCP](agents.md), start `stocklab serve` with the same `args` and
`--horizon-replay`. Call `replay_horizons` with an empty object. The
server uses the configured book and cannot write the dashboard.

## Follow the decision

1. Wait for the original window to mature. Reconstruct each session
   with the evidence available at that venue's decision time. A later
   price revision cannot select an earlier exit. Changed observations
   on the decision path and incomplete histories can leave a pair unresolved.
2. Apply existing stop, target and time rules first. A pending target
   retry keeps priority. On a traded day with a nonzero range, test
   the close after slippage, both invoices and settled income. Use the
   actual share count and quote scale. The mark assumes separate purchase
   and sale sessions. It has to be strictly profitable.
3. Try the next opening, capped at the adjusted target. Respect splits,
   price limits and the one-percent daily volume cap. A blocked sale
   retries unless that would skip a stop or pass the deadline. Daily
   volume cannot establish opening liquidity. A gap can turn a profit
   into a loss.
4. Keep unresolved comparisons visible. `missing_opening` counts reviewed
   offers with no settled Book sale. `unresolved_holding` counts those
   without a usable Hold sale. They can overlap. With no review, all
   three rules keep the same completed sale.
5. After decisions are fixed, `hindsight` counts losing or flat holds
   with an eligible opening above entry or above break-even after costs.
   Each position counts once per measure. This diagnostic includes
   only income confirmed before the opening. A sale can also include
   income confirmed later that day by the decision cutoff. These
   observations never trigger a sale or train the model.

## What the model can learn

Each cost setting has its own annual ridge regression. The target is
Book minus Hold net cash divided by gross purchase value. A signal date
gets one vote, shared across its reviewed offers. A missing input or
unsettled pair withholds that date from training. Only original windows
that ended before January 1 of the signal year qualify. The minimum is
300 pairs on 120 dates, including both improvements and deteriorations.
Each slope carries a penalty of 25. The intercept is unpenalized.

The seven inputs are net profit relative to initial risk, close change
and pullback scaled by the initial stop distance, position in the
day's range, log volume relative to the signal, elapsed share of the
window and whether at least half the measured stocks are above their
200-session mean. Inputs are clipped to the range from −3 to 3.
An unavailable fit or missing feature keeps Hold. Check `training.annual`
before interpreting a tie.

## Read the comparison

The chart covers the original [annual positives](positive_feedback.md)
across all dates, including warm-up. Compare the JSON with the full
top-three pool under `comparison.all.all`. Each bar shows the win rate.
The signed return below it gives equal weight to each signal date.
Check the number of scored forecasts below the bars. With none,
Learned repeats Hold on every completed pair. Read `effects` for losses
avoided and gains missed. More wins can still mean lower returns.
`equal_date_return` averages cash profit divided by gross purchase value
within each signal date, then averages dates. It is a fraction. Win rates
and descriptive Wilson intervals are percentages. Overlapping positions
can move together.

If the schedule begins in year Y, the main review spans Y+1 through
Y+3 and the follow-up covers Y+4. Missing years stay missing. These
groups use the **signal year**. A December signal can mature in January
and share prices with the follow-up. Its result was unavailable in
December. To see what was known at a year-end decision, replay with
that session as the cutoff and keep pending offers out of the score.
The annual training cutoff already waits for the full window.
For a retrospective comparison add [`--release-before`](release_review.md).
`release_review.profit_review` shows the same three policies for released
windows and later signals, with crossing offers excluded from both.

The verdict checks for positive mean net cash, no fewer wins than Hold,
higher equal-date returns than both alternatives, a gain over Hold at
doubled costs, at least one earlier sale, complete reviewed pairs and
lower prediction error than both zero change and the historical mean.
The verdict has ten checks per period. For `year_coverage` to pass,
each signal year needs at least one annual-positive offer with both Hold
and Book proceeds observed under each cost schedule. The two schedules
can have different fills. Unfilled or skipped offers supply no pair.
An unresolved offer or missing proceeds in either schedule leave coverage
unknown for that period.

If doubled-cost evidence is incomplete, an apparent gain over Hold stays
unknown. An observed tie or loss still fails that check. Any failed check
makes the verdict `failed`. With no failures, a missing check yields
`insufficient_evidence`. Only 20 passes yield `met_in_sample`.

Each offer has a separate budget. The funded accounts shown elsewhere
on the page use their original exits. Even a passing historical check
would still need a separate portfolio simulation and independent
validation. The review cannot promote a strategy, change a pick or
authorize a trade.
