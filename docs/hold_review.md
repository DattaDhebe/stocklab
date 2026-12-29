# Should a fifth close change the exit?

Suppose a simulated purchase still has an open position after five
sessions. What would happen if the account requested a sale at the next
opening? StockLab compares that path with keeping the original stop,
target and time limit. It uses the observations available at each close.
This historical comparison leaves the recorded strategy unchanged.

## Try a fictional account

Use the [development checkout](../README.md#try-the-development-checkout)
in a separate environment. In PowerShell, choose an unused directory.

```powershell
python -m pip install ".[mcp]"
$d = stocklab demo --market us --format slot-replay --output practice-hold | ConvertFrom-Json
$inputs = @(
  "--evidence", $d.evidence, "--selector", "full", "--as-of", $d.as_of,
  "--book", $d.book, "--study-id", $d.study_id,
  "--two-stage-cash", "--cash-from", $d.first_signal,
  "--release-before", "2025-12-25", "--cash-reservations", "--hold-review"
)
$r = stocklab replay-horizons @inputs --hold-summary --funded-horizons --order-dashboard practice-hold/orders.html | ConvertFrom-Json
$r.periods.released.swing.normal | Format-List dates, proposals, reviews, unsupported, unknown, scored_dates
$r.support.swing.normal
$r.funded.restart.swing.costs.normal.accounts.ordinary
```

Open **practice-hold/orders.html** and find **Should a fifth close change
the exit?** In the released swing group at normal costs, 23 of 33 proposals
reach review. One comparison lacks a complete pair of sales. All 23 have
too little training history for a fitted rule. No signal falls in the later
period, so the restarted account has no return to report.
Try `uk`, `japan` or `india` in another directory.
For a [participation study](participation_cash.md), replace
`--two-stage-cash` with `--participation-panel PATH` and retain the
original panel digest. Both routes need [cash reservations](cash_reservations.md).

Omit `--hold-summary` to retain the full replay with results under
`hold_review`. The dashboard requires `--funded-horizons`. For
[read-only agent access](agents.md), start the server with
`stocklab serve --horizon-replay @inputs`. Call `review_holding_exits()`
without arguments. Match its `reservation_id` to `comparison_id` from
`review_cash_reservations()`. Compare the study, cutoff, currency and
synthetic flag before interpreting an account change.

## Follow one position

1. Count the purchase session as session one. Keep the current stop and
   target in force. A sale before the fifth close removes the position
   from the review. A pending target retry, a fifth bar without volume
   or range, or unavailable marks can also prevent a comparison.
2. At the fifth close, express the preceding bars in the same share
   units, including known splits and dividend adjustments. Measure the
   price path, position in the five-session range, distance to the stop
   and recent volume. Decide whether to request an exit.
3. The first execution opportunity is the **next opening**. An opening
   through the stop or target still triggers the existing protection.
   A volume, quote lock or price limit can block the request. Continue
   the ordinary protection and retry if the position remains open.
   Several blocked openings may belong to one request.
4. Compare net returns on the two paths after charges and slippage.
   If holding loses 80 basis points and the earlier sale loses 30, the
   early exit improves the result by 50 basis points. Both sales lost
   money. An unavailable exit keeps the pair unknown.

## Compare the rules

| Account | What triggers a request |
| --- | --- |
| `original` | Keep the original plan throughout |
| `all` | Request a sale after every eligible fifth close |
| `weak` | The fifth close is below the adjusted entry |
| `ordinary` | The predicted return from holding minus exiting is negative |
| `downside` | The prediction is negative after weighting losses 1.5 times during training |
| `distance` | The ordinary model with more detail on stops between 5% and 10% below entry |
| `distance_downside` | Combine the distance change with the loss weighting |

The four models fit separately for swing (15 sessions) and positional
(90 sessions) orders, at normal and doubled costs. Each uses eight
inputs. Ordinary caps the entry-to-stop percentage at five. Distance
subtracts five before clipping to the range from −5 to +5, preserving
differences across the full 0% to 10% range. Downside changes the
training target for each path. Reported gains always use actual
simulated net returns.

The fit stays fixed for the original signal year. Only complete pairs
whose full holding windows ended before January 1 of that year can
enter training. Each signal date gets equal weight. The model needs
at least 300 pairs on 120 dates spanning 1,095 calendar days, with
both positive and negative differences for each objective. Unsupported
models keep the original exit.

## Read the results

Start with the [dashboard guide](benchmarks.md#should-a-fifth-close-change-the-exit).
In `periods`, **released** signals and their full windows precede the
cutoff. **Withheld** signals start earlier but reach or cross it.
**Later** signals start on or after the cutoff. Compare the same horizon
and costs. Reconcile `proposals` with `reviews` and `before_review`.
The latter separates pending, unallocated, unfilled, completed,
unresolved and ineligible orders. Check how many dates have supported, known outcomes. An
unknown pair can also lack model support.

`net_change_bps` measures average improvement over keeping the original
plan. A supported model that keeps the position contributes zero on a
known pair. Average across known pairs within each date, then across
scored dates. The paired intervals resample blocks of 5, 10 and 20
scored dates when supported. Compare the forecast errors against both
zero and the historical mean. Review changed requests separately from
the average across all pairs.

In `funded`, each rule gets its own capital and sees the same offers
for that horizon. A different exit can change later buying power.
**Continuous** carries earlier positions. **Restart** starts fresh at
the first later signal. Check standard and adverse stops under both
cost schedules. StockLab compares each Original account with its
matching reservation ledger across all 16 settings.

Compare returns, drawdown, completed sales, exposure and the benchmark.
`edge_vs_original_pp` is available only if both accounts finish.
The common close marks the last day all seven accounts could be valued
in that setting. Open positions still carry risk. Their value cannot
supply an exit or a win. These overlapping historical comparisons
cannot establish future accuracy, promote a model or authorize trades.
