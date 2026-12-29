# Which pick gets the cash?

A stock can win the [first-choice comparison](two_stage_cash.md#did-the-first-choice-beat-the-pool)
and still have no room in the account. This historical replay offers at
most one order per signal date. A swing holding can consume cash or
sector capacity that a later positional order needs. A refused order
leaves its place empty. Each decision rule gets its own starting balance.
Only the two horizons within that rule share capital.

## Run a local example

Use the development checkout in a separate environment. In PowerShell,
choose a fresh directory for the fictional evidence.

```powershell
python -m pip install ".[mcp]"
$d = stocklab demo --market us --format slot-replay --output practice-shared | ConvertFrom-Json
$inputs = @(
  "--evidence", $d.evidence, "--selector", "full", "--as-of", $d.as_of,
  "--book", $d.book, "--study-id", $d.study_id,
  "--two-stage-cash", "--cash-from", $d.first_signal,
  "--release-before", "2025-12-25", "--cash-reservations"
)
$r = stocklab replay-horizons @inputs --funded-horizons --order-dashboard practice-shared/orders.html --reservation-summary | ConvertFrom-Json
$w = $r.windows.continuous
$w | Format-List scheduled_dates, warmup_dates, comparison_dates, pending_dates
$w.costs.normal.accounts.largest
$w.adverse_costs.doubled.accounts.switch
```

Open **practice-shared/orders.html** and find **Who gets the cash?** The
six-date example is too short for a comparison. A blank return is
expected. Repeat with `uk`, `japan` or `india` in a fresh directory.
For a [participation study](participation_cash.md), use the local
`--participation-panel` option in place of `--two-stage-cash`. Preserve
its receipt digest and the original study installation.

Use `--cash-reservations` without `--reservation-summary` to keep the
complete replay, including the unchanged isolated cash study. The funded
results are under `cash_reservations`. The dashboard also needs the
ordinary funded comparison. The [MCP server](agents.md) accepts the
same startup settings with `stocklab serve --horizon-replay @inputs`.
Call `review_cash_reservations()` with no arguments. The server reads
the comparison from its startup snapshot. Match `study_id`, the context
and `cash_review_id` with the original cash report's `review_id`.

## Follow one decision

Imagine a 15-session swing candidate with forecasts of 9 and 6 in the
account currency under ordinary and doubled charges. A 90-session
positional candidate has forecasts of 16 and 12. Each has a positive
forecast in both cases. The larger conservative estimate is 12, so
**Largest** selects the positional offer. **Per session** chooses
swing because 6 divided by 15 exceeds 12 divided by 90.

These are estimates for the original proposed quantities. StockLab
keeps the largest lower forecast within each horizon at full precision.
A tie within that horizon goes to the first exchange-qualified ticker
in ascending order. It can come from outside the recorded three.
The original screen rank remains visible in the decision history.
An exact cross-horizon tie goes to swing after any rule-specific
tie breakers. Changing the assumed costs or the stop fill in the
funded replay never revises the selected stock.

| Rule | Selection for the next reservation |
| --- | --- |
| `direct` | Larger positive lower forecast from the direct model |
| `swing` | Challenger's positive swing offer only |
| `positional` | Challenger's positive positional offer only |
| `largest` | Larger positive lower forecast from the challenger |
| `swing_first` | Prefer swing whenever both qualify |
| `positional_first` | Prefer positional whenever both qualify |
| `per_session` | Divide the lower forecast by the scheduled holding length |
| `veto` | Keep the per-session choice only if its protected score is positive |
| `switch` | Highest positive protected score among qualifying offers |
| `return_switch` | Highest positive prior net change among qualifying offers |

The final two rules break ties by the per-session forecast, then swing.
A veto cannot switch stocks. Every account checks available cash, open
positions, signal-day limits, lot sizes, portfolio risk and the original
stop and target. If the available quantity differs from the one that
was forecast at that cost, the account records
`forecast_quantity_changed`. It never extrapolates that forecast to
a smaller purchase. A failed opening never triggers a substitute.
The separate funded scenarios use rank allocation, the configured issuer
notice schedule when supplied and the original session decisions. Flags
for alternate ranking or delayed target review in other studies do
not change these execution rules.

## What could the selector know?

Starting at the first planned signal on or after `--cash-from`, two
reference strategies independently follow the challenger's swing and
positional offers at each fee level under standard stops. They mark
open positions each session, including quiet days. The selector uses
the preceding 90 completed sessions, ending at the prior close. Its
first 90 sessions supply history only. A change in closing equity
can include a gain on an unsold holding. It is never a training label.

Within that trailing window, add the changes in equity starting from
zero. Keep the largest fall from a running high, including a decline
from the starting value. The protected score is the net change less
that fall, in account currency. Use the worse score across the two
fee assumptions. For instance, changes of +10, −6 and +3 with all
other days flat give a net change of 7, a largest decline of 6 and
a protected score of 1. If doubled costs produce a score of −1, the
protected choice fails. A lost reference mark makes that strategy's
score unavailable. Idle cash earns zero.

## Compare carrying positions with starting over

The three windows receive the same frozen forecasts. Each has its
own simulated accounts for scoring the two horizons. This distinction
matters when a skipped order would have changed the next decision.

* **Continuous** keeps every eligible signal and carries holdings,
  cash and drawdown limits across `--release-before`.
* **Paused** withholds pre-cutoff offers whose 90-session window
  reaches or crosses the cutoff. Existing positions continue to be
  valued and can exit. Cash and protections carry forward. The pause
  applies to the reference accounts too. Missing offers on deliberately
  excluded dates cannot spoil their scores.
* **Restart** opens a fresh account at the first scheduled signal
  on or after the cutoff. Its reference accounts inherit the paused
  path's last 90 changes through the preceding close and then start
  with fresh capital. Missing changes remain unknown until they roll
  out of the window. Restarting never repairs an earlier observation.

The method `prior-equity-v2` separates these histories. Earlier
development builds used `prior-equity-v1` with one continuous history
for all three paths. Keep the original environment for those results.
Changing the reference policy can change every later choice.

### What changed after the cutoff?

Use `boundary.start` to find the first common later signal. Compare
`scheduled_dates`, `observed_dates` and `comparison_dates`. The last
count includes only dates when the offers could be compared, including
dates when neither offer was positive. The replay checks that earlier
funded and reference ledgers agree before the paths diverge. See
`matched_prefix_sessions` for the length of this shared history.

* `boundary.pause` compares continuous trading with a pause.
* `boundary.reset` compares a pause with a fresh start.

In each pair, `score_changes` counts dates when a horizon's net or
protected score changed, including a change in availability. For
`veto`, `switch` and `return_switch`, check `choice_changes` and
`reason_changes` separately. Switching from swing to positional keeps
the reason `selected`. Two abstentions can instead have different
reasons. A rule can lack a positive offer (`no_offer`), lack a needed
reference (`missing_reference`) or reject all the scores it checked
(`nonpositive`). The counts can overlap. Do not add them together.

Compare the same dates using each account's `later` section. A position
worth 1,100 at the previous close that cost 1,000 and sells for 1,150
after fees contributes 50 to the later change in equity. Its full sale
profit is 150. Counting all 150 again would credit the earlier gain
twice. The calculation includes changes in all other holdings and cash.
`positions` and `pending` describe the opening inventory. Reservations,
unfilled orders, purchases and sales count events from the first common
session onward, so a pending order can fill without a new reservation.

`later.return_pct` divides the change by `starting_equity`. The section
is `null` if there is no observed common start
or the account already lost its valuation. An incomplete path can show
observed events, but its net change and return remain unavailable.
Return differences reflect the combined effect of cash, positions,
drawdown limits and feedback. A restart covers fewer dates, so compare
full-period totals only between continuous and paused accounts.

## Read coverage before returns

Check `scheduled_dates`, `comparison_dates`, `competing_dates`,
`warmup_dates`, `withheld_dates`, `unscored_dates`, `missing_dates`,
`outside_calendar_dates` and `pending_dates`. Incomplete forecasts
cause abstention. The account needs a comparison date, a complete
signal archive for its active schedule, a valid calendar through
the last planned 90-session exit, all required valuations and no
unresolved positions to report a full return. The index needs its own
continuous price evidence. A complete idle account can show zero.
An unavailable result remains null.

Use `costs.normal` and `costs.doubled` for standard stops, then
`adverse_costs` for a stress test using the session low on a triggered
stop. Check each account's `chosen`, `considered`, `reserved`,
`reasons` and `unfilled`. Compare completed net wins, the Wilson
interval, mean net cash, profit factor, turnover, exposure, maximum
drawdown and excess against the index. Observed sales remain a partial
sample when marks are missing. Overlapping trades can make a simple
win interval look too narrow.

For a complete account, `session_sharpe` divides mean session return
by its sample standard deviation, with zero interest and idle sessions
included. It uses changes between closes without assuming an annual
session count. An estimate needs two intervals and nonzero variation.
`net_without_best_issuer` removes the highest contributing issuer across
all its listings without reinvesting. It is unavailable without sales.
If every issuer lost money, this removes the smallest loss.

`edge_vs_largest_pp` compares total returns with Largest in percentage
points. `paired_daily_pp` compares daily changes divided by initial
capital, also in percentage points, including idle intervals.
The 95% circular block intervals use 5, 10 and 20 sessions and require
at least 80 paired intervals. Histories above 10,000 intervals omit
this resampling. Keep these units separate from total returns and the
cash amounts used in the feedback score.

`--detail-limit 0` hides dated rows while retaining all decisions in
`decision_id` and all comparisons in `comparison_id`. The separate
`details_id` covers the displayed history. These identifiers detect
changes within a report and cannot authenticate its origin. The ten
rules reuse historical observations. No comparison certifies accuracy
or authorizes trading, retraining or automatic promotion.
