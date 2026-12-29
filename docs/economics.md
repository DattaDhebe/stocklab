# Compare five-session stock picks

Use `compare-strategies` to ask whether sorting helped after estimated fees and slippage.
Use `paper-plan` for the assumptions and size of one hypothetical position. Neither command
places orders. These examples use the [fictional US dataset](../README.md).

```sh
stock-pick-lab demo --market us --output demo.csv
stock-pick-lab compare-strategies --data demo.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US --selector full --capital 100000 --cost-bps 20
stock-pick-lab paper-plan --ticker XNAS:SPL_WAVE --data demo.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US --selector full --capital 100000 --cost-bps 20
```

Start with `windows`, `eligible` and `excluded`. Under `normal.top_3`, reconcile
`selected` with `completed + unfilled + skipped + unresolved`. Check `unselected` and
`abstentions` as well. Compare the matched dates under
`normal.comparisons.top_3.eligible_pool`. Repeat with `doubled` and check how many
fills changed. A cost-sensitive strategy can lose both return and coverage.

Read `decision_coverage` alongside those counts. It separates dates with picks and
missing evidence from abstentions with gaps. A later correction can complete a
price series without fixing what was knowable at the earlier signal. The report
retains these dates, including idle cash. See the [archive audit](archive.md)
and an [issuer notice comparison](notices.md) for worked examples.

The example has 39 complete windows. Look for `exit_capacity_or_limit` in
`normal.shared_cash.outcomes`. Thin trading in the fixture leaves a sale unresolved,
so the account stops taking new positions and its ending cash stays unknown.
The independent labels keep testing later dates.

## What the simulation assumes

The execution policy is `open-stop-five-v1`. The [selector](method.md) determines
the rankings and initial stops. Each comparison uses the same five-session windows,
starting after the selector's first full history. A trailing partial window stays unused.
For an individual decision, [capture and evaluate](snapshots.md) with `--policy economic`.

1. Freeze every WATCH candidate, its stop, prior volume and an independent budget
   of 10% of initial capital in local currency. The saved `quantity` is a preview
   using the highest allowed slipped price plus entry fees.
2. Test the very next session's open. Both the open and the slipped entry must be within
   0.5% of the signal close. The open must exceed the stop, and the slipped entry must
   be at most 10% above the stop when measured as a fraction of entry. A rejected
   fill leaves cash in its slot. Never promote another candidate afterward. Size
   at the actual simulated opening price including slippage and entry fees. Cap
   quantity at 1% of prior volume, round down to whole lots and freeze the result.
3. Take the first stop touch, including on entry day. Use the lower of the open and
   stop before sell slippage. Otherwise exit at the fifth close. This policy has no
   profit target. The [earlier replay](replay.md) tests a separate target rule.
4. Wait for the fifth session's scheduled decision before evaluating a dated
   window. A custom cutoff between its close and decision leaves it pending.
   Only require bars through a declined
   opening or exit. Later reported volume can disprove
   capacity but cannot reduce the proposed quantity. Entry and exit together may
   use at most 1% of a session's shares. Missing observations, locked fills, fills
   at or beyond supplied price bounds and insufficient exit capacity leave the
   outcome unresolved. An unaffordable opening lot counts as unfilled.
5. Compute net return as the difference between net sale proceeds plus confirmed
   distributions and total entry outlay, divided by that outlay. Only a strictly
   positive return is a win. Unknown labels never contribute a return or a win.

The `prior_volume_cap` is the largest whole-lot quantity at the prior
volume limit, in signal-date shares. A known split can change the share
units used by the independent opening calculation. When prior volume
blocks a lot, look for `entry_blocker` set to `prior_volume`. An already
open position uses the volume on its attempted exit date. A thin intervening
day alone cannot cancel the sale. Inspect `exit_capacity` for reported
volume, shares consumed by an earlier same-session purchase, remaining
capacity, required shares and any blocker. This check cannot establish
actual market depth.

The round-trip fee input is divided equally between sides. At 20 basis points,
charge 0.1% of each slipped transaction's value. Apply 5 basis points of adverse
slippage to each price. The doubled run uses 0.2% per side and 10 basis points of
slippage. Both runs freeze the same ranks. Costs may change size, entry eligibility
and realized results.

A manifest can add separate transaction tax assumptions with `buy_tax_bps` and
`sell_tax_bps`. Each takes 0 to 1,000 basis points and defaults to zero. For
example, with a round-trip fee of 20 and taxes of 7.5 on purchases and 30 on
sales, the model adds 17.5 basis points to slipped purchase value and deducts
40 basis points from slipped sale value. The stress run doubles all three
inputs. The same assumptions apply to reference fills, budget and risk limits,
the simulated benchmark and [saved decisions](archive.md).

For proportional costs, `--cost-bps` replaces only the round-trip fee. Exclude
any taxes already included in that fee when specifying separate rates.

For per-fill fees, same-session charges, caps, minimums, rounding or taxes on commissions, use an
[itemized charges profile](charges.md) in the manifest. It replaces all three
proportional rates. A zero `fee_bps_round_trip` with a `charges` profile still
incurs the profile's costs. The benchmark uses a fractional holding with an
initial gross value of 10% of capital in each window. Its return includes
charges on both sides. Economic captures bind the profile to the decision.
Evaluated fills show the individual charges on each executed side.

Both models omit account-wide invoice adjustments, personal taxes, partial
executions, queue position and settlement financing.

Keep venue assumptions stable throughout each calculation. A change to effective
fees, transaction taxes, the default lot or quote conversion during screening or
outcome review invalidates the calculation. An adapter must supply a positive
integer lot and a positive, finite currency amount per quote unit.

## Which data can support an outcome

Simple [CSV](data.md) inputs assume raw prices, one quote unit per currency unit,
one share per lot, separate issuers, no corporate actions and 20 basis points of
round-trip fees by default. Missing exchange-wide sessions are invisible. Supply
a dated manifest to specify local units, lots, calendars, issuers, sectors, fees,
price bounds, actions and when evidence became available. Without a manifest fee
or an explicit override, fee-dependent manifest outcomes are unresolved.

For an action at the independent entry open, translate the signal close and stop.
A split also scales prior volume. An ex-dividend buyer earns no distribution.
On a held position, an eligible split changes whole units and the stop inversely.
A dividend reduces the stop per share and adds cash only after confirmed settlement.
The simulation withholds a result for fractional or unsupported lots, uncertain
action timing, unconfirmed distributions owed to the holder or a missing
action review during exposure. It requires terms known before the effective open.
These checks rely on the supplied records. They cannot certify data or real bills.

For a completed saved pick, `date` is the simulated exit date. With a dated
manifest, `label_available_at` gives the latest of the fifth decision, the
price receipts and action reviews used through exit, and any required dividend
settlement receipt. A correction arriving later can therefore change the
availability time. Keep observations out of training until that time has passed.
CSV inputs and incomplete trades leave this field null. Benchmark comparisons
require a bar for every session and calendar coverage from open through
decision whenever the manifest specifies a review interval.

## Compare opening eligibility with simulated entries

On each evaluated pick, `opening_proxy` describes whether the recorded next
open passes the price, stop and sizing checks. Its `quantity` is the proposed
whole-lot size using the frozen budget and prior volume, or the previously
reserved size for shared cash. The simulation records this diagnostic before
checking the entry session's high, low, volume or supplied price bounds.
The ranking, admission rules and outcome calculation stay the same.

| `opening_proxy.eligible` | Interpretation |
| --- | --- |
| `true` | A positive quantity passed the opening checks. Inspect `entry_blocker` for any subsequent refusal. |
| `false` | The raw or slipped price, risk check or available whole-lot size failed. The proposed quantity is zero. |
| `null` | The check could not run. Examples include a missing opening bar, uncertain action terms and a skipped reservation. |

Read `normal.top_3.opening_proxy` and its doubled-cost counterpart. The
`passed` count equals `entered + blocked`. The `blockers` counts follow
the simulator's first applicable refusal in order. A zero-volume or
single-price session counts as `locked`, then a supplied boundary can block
entry as `price_limit`, then insufficient daily volume counts as `capacity`.
The `blocked_pct_of_passed` value is null when nothing passed. A later missing
bar or failed exit leaves the entry counted. Archive counts exclude pending
decisions. Among mature selections, `passed + rejected + not_assessed`
accounts for every pick.

For example, a 15-share proposal can pass using yesterday's volume of 1,550.
If today's volume ends at 1,499, the daily capacity check allows only 14
shares. The proxy keeps 15 and the simulator declines the entry in full.
Daily data cannot establish when the opening price was received, queue
position or available opening liquidity. `receipt_verified` stays false.

## Reading the comparisons

| Result | Interpretation |
| --- | --- |
| `top_1`, `top_3` | Mean return across the intended slots per window. Vacant and unfilled slots stay in cash. |
| `eligible_pool` | Equally weighted return across all WATCH listings, including the picks. A small pool can invest a larger fraction than a three-slot screen. |
| `trend_1`, `trend_3` | Descending close divided by SMA200, breaking ties by ticker. |
| `random_1`, `random_3` | Deterministic ordering by the SHA-256 digest of `fixed-v1/YYYY-MM-DD/EXCHANGE:SYMBOL` in UTF-8. |
| `cash`, `benchmark` | Zero interest and an optional fully invested index from next open to fifth close under the same modeled costs. Check local session alignment and the index return convention. |
| `shared_cash` | Separate top-three simulation using one balance and restricted position sizes. |

Independent equal-slot returns are selection diagnostics. Their sizing checks use
an identical reference budget for each stock, even for a large pool. Each complete
window compounds into the next one. An unresolved slot suppresses the window and
the corresponding path totals. Drawdown uses window-end balances and can miss
losses inside a window.

`hit_rate_pct` divides wins by completed fills. The 80% hypothesis and the 50%
reference point are descriptive comparisons. Neither implies a validated success
probability. `mean_trade_net_pct` and `profit_factor` also use completed fills.
Profit factor divides summed positive returns by absolute summed losses. It is
unavailable without losses. Shared market moves can make the Wilson interval too
narrow. Check losses, sample sizes and missing outcomes before drawing conclusions.

`mean_excess_pp` averages window return differences in percentage points on
matched dates only. `hit_rate_lift_pp` averages the difference between the two
date-level completed-fill hit rates where both have completed fills and no unknown
outcomes. The [paired uncertainty calculation](validation.md) uses **fractional
returns** and requires 80 complete aligned dates. Missing pairs suppress the
interval, even where the matched-only mean is available.

## How shared capital changes the result

The funded simulation and `paper-plan` use `reserved-stop-five-v2`. Size before the
open at the highest permitted slipped price, including fees and the stop-risk
limits below. This quantity is fixed. An entry-day action leaves the funded
outcome unresolved. An unaffordable lot at reservation counts as skipped.
The funded simulation starts each window with at most the lesser of initial
capital and current cash. It reserves the first three choices in rank order.
No cash from failed entries is recycled into lower ranks in the same window.

The account checks each reservation against the original signal, maximum
entry price, lot, remaining budget and planned stop allowance. The
opening capital is the first observed peak. An inconsistent reserve,
an entry debit above the reserve or a peak below starting capital stops
the calculation. Unpaid dividends cannot finance another purchase.

- Cap each position at 10% and all positions at 20%. Limit planned stop loss
  including costs to 0.5% per position and 1% in total. Version 2 also limits
  the combined planned loss to the cash remaining above 90% of the previous
  peak. For example, with a 100,000 peak and 90,200 cash, all new stop risks
  together must fit within 200. A gap can lose more.
- Allow one position per issuer and at most 10% per supplied sector. A listing
  without a sector or any dated review has no sector check. Once a matching
  [sector review](evidence.md#update-a-sector-classification) arrives,
  pending, expired or conflicting classifications skip new allocations with
  `sector_unavailable`. The skip consumes no cash. Previous exits and
  independent outcomes remain eligible for evaluation. Use up to 126 aligned
  prior returns and require at least 60. Reject a second exposure if correlation
  is unknown or exceeds +0.8. Both stocks need positive volume, a nonzero
  trading range and valid adjusted prices on every scheduled date. A missing
  day cannot be replaced with an older one. A negative correlation passes
  this signed test. The [optional paper account limit](portfolio_risk.md#compare-a-proposal-with-each-holding)
  checks both signs over a shorter window.
- The ordinary and doubled scenarios share the decision's sector evidence
  and adjusted price history. A change during calculation invalidates the
  comparison. A missing correlation for one pair blocks that pair.
  [Longer account replays](order_review.md) also check the current sector
  of existing holdings before adding exposure.
- Release proceeds at the fifth scheduled decision. Even a receipt arriving
  one microsecond later on that session stays outside the funded path.
  A later correction may resolve an independent historical label. It cannot retroactively
  fund another position. Unknown exposure halts new funding and suppresses cash
  totals. A 10% peak-to-window-end decline halts new positions.
- When funding stops, `first_halt` identifies the original signal, the
  window end when the problem was assessed and each unresolved ticker,
  date and reason. Later skipped signals cannot overwrite that evidence.
  A drawdown halt has an empty unresolved list. A missing price supplies
  neither a sale nor a value for the open position.
- Read `mean_entry_exposure_pct` as the mean fraction of opening cash spent,
  including fees. `gross_turnover_pct` sums both sides' slipped transaction
  values over initial capital. `cash_profit_factor` uses amounts gained and lost.

## Compare funded accounts through the same date

`common_horizon` compares the normal-cost funded account (`baseline`) with
the doubled-cost account (`alternative`). A [scheduled archive](archive.md)
includes the same comparison under `schedule_comparison`. Overlapping or
unscheduled snapshots do not define a funded path.

Each observation is the cash balance after a complete five-session window.
The accounts must start with equal capital and use the same consecutive
windows. Stop both comparisons **before the first window with an unknown
balance on either side**. A known cash balance after a drawdown halt or an
abstention remains usable.

| Field | How to read it |
| --- | --- |
| `status` | `complete`, `partial` or `no_common_window`. Check `total_windows` to distinguish insufficient history from an immediate interruption. |
| `last_common_end` | Last session with two usable balances. Both accounts use this endpoint for every metric in the comparison. |
| `first_unknown`, `first_excluded_end` | Accounts missing a balance at the first excluded window end and the date of that endpoint. Check each account's `first_halt` for the specific reason and session. |
| `common_windows`, `excluded_windows`, `excluded_sessions` | Windows retained and the rest of the scheduled observations removed from both paths. Each omitted window covers five supplied sessions. |
| `baseline`, `alternative` | Counts through the common endpoint, ending cash, change from starting capital, total return and peak-to-window-end drawdown. The running peak includes starting cash. |
| `common_net_difference`, `common_return_difference_pp` | Alternative minus baseline through the common endpoint, in local currency and percentage points. |
| `full_net_difference`, `full_return_difference_pp` | The same differences over every scheduled window. Both stay null unless the comparison is complete. |

For example, if one sale is unresolved during the second of three windows,
keep only the first window and exclude ten sessions from both accounts.
Even a completed sale in the interrupted window falls outside these counts.
If the first window is already unknown, the report withholds both paths'
cash, returns, drawdowns and differences. Starting capital alone gives no
observed return.

The simulation never inserts a daily valuation, forces an exit or carries an
earlier balance into an unknown window. The cutoff depends on later events,
so it cannot guide a trading date or support extrapolation. Check
`decision_coverage` separately. A known cash balance can coexist with missing
data that affected an earlier screen.

All outputs are hypothetical. Synthetic examples test mechanics only.
