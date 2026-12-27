# Review a series of saved screens

Use `review-archive` to check a sequence of [economic snapshots](snapshots.md)
against one dated market dataset. Provide the exact files to include. This command
does not scan directories, update records or place trades.

## Reproduce an example

Run these commands in an empty local directory. All prices are synthetic.

```sh
stock-pick-lab demo --market us --output archive.csv
stock-pick-lab capture --data archive.csv --as-of 2025-12-22 --benchmark INDEX:DEMO_US --policy economic --output dec-22.snapshot.json
stock-pick-lab capture --data archive.csv --as-of 2025-12-23 --benchmark INDEX:DEMO_US --policy economic --output dec-23.snapshot.json
stock-pick-lab capture --data archive.csv --as-of 2025-12-29 --benchmark INDEX:DEMO_US --policy economic --output dec-29.snapshot.json
stock-pick-lab review-archive --data archive.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US --snapshots dec-22.snapshot.json dec-23.snapshot.json dec-29.snapshot.json
```

The example has three decision dates. Two have five later sessions and one
is pending. Of nine selected slots under normal costs, three are completed,
three are unfilled and three are pending. These counts check the mechanics.
Keep real snapshots private because they contain prices and selection details.

## Audit the denominator

- Check `records`, `first_signal` and `last_signal` against your own list.
  `archive_id` binds the included snapshot digests in date order.
  `context.input_id` identifies the market data used to resolve outcomes.
- Reconcile `eligible` with `selected + unselected`. The remaining screened
  rows appear in `excluded`. A date with no picks is an abstention.
- Inspect `decision_coverage` before interpreting an abstention or a high
  hit rate. A missing input can remove a losing opportunity before it ever
  reaches the fill denominator.
- Reconcile `normal.picks.signals` with completed, skipped, unfilled,
  unresolved and pending counts. `completion_pct` includes pending signals in
  its denominator. Only completed fills enter the hit rate. A win requires a
  strictly positive net return. Inspect the doubled-cost run for sensitivity.
- Compare `vs_eligible_pool` and `vs_benchmark` within the same cost scenario.
  Both use the [five-session policy](economics.md). The pool includes all
  eligible listings, even those below the saved limit. The benchmark uses
  the first open through the fifth close after fees and slippage.

Matched means give each usable mature date equal weight. Unused slots stay
in cash. Unknown outcomes exclude affected pairs from the matched means.
The paired block intervals require at least 80 mature dates with no missing
pairs. `overlapping_dates` counts decisions less than five sessions after
the preceding decision, including pending dates. Correlated selections can
make Wilson intervals too narrow. The archive provides no compounded return,
drawdown or funded portfolio estimate.

## Check original decision coverage

The audit reconstructs the supplied listings and benchmark at each signal,
including signals whose outcomes are pending. An observation received after
the decision can fill a gap in today's file while the original screen still
has `missing_session`, `history_gap` or `benchmark_gap`. The audit also checks
the selector's warmup, price conflicts and withdrawals, unresolved identity,
action reviews and calendar validity. A failed trend filter, an explicitly
ineligible listing or a zero-volume session alone does not indicate missing
data.

Within `decision_coverage`, `dates_with_gaps` is the sum of
`abstentions_with_gaps` and `dates_with_picks_and_gaps`. A partially covered
pool can still generate picks. Each entry in `gaps` records the date,
selected count, number of affected listings and reason codes.
`dates_by_reason` counts a date once per code, so those counts may overlap.

These diagnostics preserve recorded picks, realized hypothetical fill
counts and comparisons. An abstention leaves idle cash in the replay.
Missing signal inputs can bias that comparison even if every selected fill
has a known outcome. `dates_without_detected_gaps` covers only supplied
inputs. Missing universe members or sessions absent from the calendar
cannot be inferred. CSV files lack receipt clocks, so they can reveal
observed holes but cannot establish what arrived before the decision.

## Compare a fixed schedule in Python

Use this opt-in mode for a dated evidence market and economic snapshots
captured with a limit of three. The ordinary CLI review above can also
handle overlaps, gaps and pending windows.

```python
from stock_pick_lab.archive import review_archive

report = review_archive(market, snapshots, scheduled=True)
results = report["schedule_comparison"]
funded = results["normal"]["shared_cash"]
stressed = results["doubled"]["shared_cash"]
```

The supplied decision dates must fall exactly five exchange sessions apart
and each must have a mature five-session horizon. Include abstentions.
The first supplied date starts the schedule. The caller must check the
intended start and end dates because the review cannot detect omissions
outside that interval. A CSV alone cannot establish the calendar.

`record_digests` and `record_clocks` map each ISO decision date to the
checked snapshot digest and declared UTC capture time. The two cost
scenarios in `schedule_comparison` apply the [same controls and cash
constraints](economics.md) to exactly those windows. Compare the independent
top-three and eligible-pool counts with the archive. Use only `shared_cash`
for funded estimates. Missing exposures can withhold path results and
window-end drawdown can miss losses between observations. This mode supplies
no independent evidence of capture timing or future accuracy.

## Use your own records

Provide 1 to 10,000 economic snapshot paths in any order. Keep the same
exchange, benchmark, selector, turnover floor, limit, capital and fee setting.
For a dated manifest use `--evidence` in place of `--data`. The review checks
each original market prefix and recomputes each screen. Duplicate dates,
inconsistent inputs, reversed capture clocks and incompatible settings stop
the review. A manifest capture must also follow the calendar decision time.

For dated economic captures, keep the supplied future sessions through
the planned exit. The snapshot binds their dates and opening, closing and
decision times. You can extend a partial calendar. Changing a supplied
session can move the simulated trade and stops the review. On a holiday,
the last completed decision remains the evidence cutoff. The requested
review date must also have arrived in the exchange time zone.

Local checks cannot verify when a file was made or whether the supplied set
omits losses. Treat results as historical diagnostics. The 80% hypothesis
remains unverified.
