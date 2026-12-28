# What was known before a date?

A December sale can belong to a forecast whose scheduled assessment
falls in January. Counting just the early sales favors short holding
times. Use `--release-before YYYY-MM-DD` with a [historical replay](horizons.md)
to compare the original results with an earlier period that waits for
every purchase window to end.

The boundary is an exclusive exchange-local date. It can fall on a
weekend. Choose a date after the first planned signal and no later than
the last session of the original study calendar. Pick the boundary
before studying the results.

With `--rank-review`, the same boundary also separates the
[top-three comparison](rank_review.md). Its order simulations have
independent budgets. Use the funded report for shared portfolio results.

## Try the offline dashboard

After [installation](../README.md), run the example in a new directory.
Open `windows.html` and find **Forecast windows**. The six fictional
signal dates illustrate the difference between a 15-session swing
and a 90-session position with the same cutoff.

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
        "--release-before", "2025-09-14", "--profit-review", "--funded-horizons",
        "--order-review", "--detail-limit", "0"]
report = lab("replay-horizons", *args, "--order-dashboard", "windows.html")
review = report["release_review"]
print("Last scheduled session before the cutoff", review["through"])
for name in ("swing", "positional"):
    window = review[name]
    print(name, window["released"]["last_planned_signal"])
    for group in ("released", "withheld", "later"):
        sample = window[group]["all"]
        print(group, sample["reservations"], "pending", sample["pending"])
    for group in ("signal_only", "released"):
        normal = window[group]["all"]["original"]["normal"]["all"]
        print(group, normal["completed"], normal["net_win_rate_pct"], normal["mean_net_return_pct"])
for account in review["funded"]["scenarios"]:
    print(account["horizon"], account["costs"], account["due"], account["original"]["complete"])
```

The US example has 12 offers per horizon. Six swing windows end by
Friday, September 12. The other six and all 12 positional windows
cross Sunday's cutoff. There are no later signals. A missing
positional account means there was no full window to fund.

## Read the groups

| Group | Which offers count |
| --- | --- |
| Released | The final scheduled session was strictly before the chosen date. Only mature observations can supply grades. |
| Withheld | The signal came earlier but its full window crosses the cutoff or runs beyond the frozen calendar. |
| Later | The signal was on or after the chosen date. |
| Signal only | A separate retrospective control combining earlier signals, including crossing windows. Its results can use later prices. |

The first three groups partition the original offers. The fourth
overlaps them. The chart counts offers, including pending ones. An
early target, stop or failed purchase cannot move a withheld offer
into the earlier score. `withheld.early_exits` counts complete-path
sales dated before the boundary using terminal evidence. These sales
remain excluded. Omit `--detail-limit 0` to see examples.

Compare `all` with `first_per_issuer`. The replay reserves each issuer
in the original order through its scheduled release. A crossing offer
can still block a second offer during the later period. The split
leaves the original training history intact. Outcomes can inform later
fits only after their usual release.

## Compare predictions and cash

- Under `original`, check both cost settings, completed sales, unfilled
  offers, exclusions, uncertainty and the matched benchmark. A correct
  prediction of a decline can improve direction accuracy without
  generating a profitable purchase.
- Under `walk_forward`, compare the rolling correction with the original
  forecast and with the fit frozen at the start of the year. Each
  comparison uses its own jointly supported offers. A negative Brier
  change favors the rolling forecast. Check the date-weighted result
  too. The bounds vary unresolved outcomes for both methods together.
  They do not measure sampling uncertainty.
- With `--funded-horizons`, `release_review.funded` reruns the earlier
  account from its original starting capital using only eligible signal
  dates. The account retains the chosen allocation, costs and protection
  rules. Check completion before interpreting a return or drawdown.
  `through` is the scheduled endpoint. A report run sooner can still
  be pending. No position is assigned an invented liquidation price.
- With `--profit-review`, the [swing exit comparison](profit_review.md)
  uses the same frozen decisions on each side of the boundary. The
  ordinary reports, including any `--split-on` account cohorts, stay
  unchanged.

For [agents](agents.md), start `stocklab serve` with the same `args`
and `--horizon-replay`. Call `replay_horizons` with an empty object.
The server keeps the cutoff fixed. For sources that arrive after the
close, set [`history_ready_at`](evidence.md) before registering the
study. A retrospective split cannot make previously examined data an
independent validation set.
