# Should the shortlist skip stocks that exceed the budget?

A high-ranked stock can require more cash than the account has for a
single position. Even one affordable lot can cost more in fees than the
model expects to earn. StockLab can replay three ways of choosing up to
three names at each close.

| List | When a stock takes a slot |
| --- | --- |
| Original | Take the first three scored names, then check their sale forecasts. A refusal leaves the slot unused. |
| Qualified | Check sale forecasts across the screen first, then take up to three passing names in the original order. |
| Affordable | Also require a whole lot and a positive estimated gain after ordinary costs before assigning a slot. |

## Try the offline example

After [installation](../README.md), run this Python example in a fresh
directory. It creates fictional prices and a book of dated forecasts.
The HTML file works offline.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = lab("demo", "--market", "us", "--format", "slot-replay", "--output", "slots")
args = ["--evidence", demo["evidence"], "--selector", demo["selector"],
        "--book", demo["book"], "--study-id", demo["study_id"], "--as-of", demo["as_of"],
        "--funded-horizons", "--slot-study"]
report = lab("replay-horizons", *args, "--order-dashboard", "slots.stocklab.html")
screen = report["funded"]["slot_screen"]["swing"]
print(screen["reviewed"], screen["feasible"], screen["slots"])
print(report["slot_review"]["stress_screen"]["swing"]["cohorts"]["all"])
for cohort, counts in screen["choices"].items():
    print(cohort, counts["order_only"], counts["membership_changed"], counts["membership_dates"])
for case in report["funded"]["scenarios"]:
    if case["horizon"] == "swing":
        lower = case["slot_sales"]["affordable"]["below_top_three"]
        print(case["costs"], lower["offers"], lower["purchases"], lower["completed"])
        test = case["slot_stress"]
        print(test["charged_costs"], test["control_hurdle"]["purchased"])
        for name, account in test["accounts"].items():
            print(name, account["reserved"], account["sales"]["completed"], account["return_pct"])
```

Open **slots.stocklab.html** and choose **Affordable**. Under **Before the
first three**, the teal bars show how many offers came from rank four or
lower. The same stock can appear on several dates.

```mermaid
flowchart LR
    A[33 positive calls across six closes] --> B[9 too small for one lot]
    A --> C[24 fit alone]
    C --> D[7 beyond the daily limit]
    C --> E[17 offers]
    E --> F[9 from the first three]
    E --> G[8 from deeper ranks]
    G --> H[Normal costs · 0 closed]
    G --> I[Doubled costs · 1 closed]
```

The two cost assumptions use the same shortlist. Higher charges can
reduce sizes and change which later purchases fit. That is why the
example has one completed purchase from a lower rank under doubled
costs and zero under normal costs. Neither count measures a cost advantage.
Switch the demo to `uk` for an example where some purchases lack a known
exit and the complete account comparison is withheld.

## Preview a different ranking

With `--slot-study`, `funded.slot_screen[horizon].choices` compares two ways
to fill three slots from the same affordable candidates. One keeps screen
order. The other ranks by highest projected cash gain in local currency,
using exact amounts and breaking ties by screen rank. Each feasible candidate
has a `gain_rank` in the details, even beyond third place. Others have `null`.
This preview uses ordinary costs even for the doubled-cost scenario.
It runs before funding and produces no trades or account results.

Read `all` without a split. With `--split-on`, `earlier` covers signals
before that date and `later` starts on it. Each group reports integer counts.

- `dates` includes recorded signal dates whose offers can be reconstructed,
  even empty lists. `eligible` sums feasible candidates across those dates.
- `priority_dates` counts dates with at least two candidates.
  `membership_dates` counts dates with more than three. If it is zero,
  nobody could be replaced. Otherwise zero `membership_changed` means the
  same stocks stayed on the list despite alternatives. Their order can change.
- `list_changed` counts dates with either a reshuffle of the same names
  (`order_only`) or different names (`membership_changed`).
  `replacements` totals the new names across dates.

## What the replay knows

Each signal uses its own decision time, eligible listings, identity,
price history, model and calendar. The book supplies five-session scores
for the screen. StockLab sorts them from highest to lowest and breaks ties
by ticker. A missing score excludes a name from all three lists. A low
score can still have a rank.

The book stores 15- and 90-session sale forecasts for the first three.
StockLab checks those against the frozen model and reconstructs estimates
for the remaining ranks. Only the recorded forecasts have an original
receipt. The replay uses the registered model without refitting it or
changing current picks. A positive call requires a sale-rise estimate
of at least 50% and an after-cost profit estimate above its training
prior and no higher than the sale-rise estimate.

Each initial size uses a fresh copy of the starting budget, a 10% position
cap, a 0.5% stop-risk cap and at most 1% of signal volume. It respects local
quote units and whole lots. Sizing uses the top of the opening band. The
gain test uses its lower edge, 99.5% of the signal close, with slippage
and both sides of the venue charge schedule. A hypothetical target price
plays no role in this test. For a target-based illustration see
[budget-aware picks](picks.md).

Each list then enters a separate shared account. Issuer notices, existing
holdings, cash, correlation, sector, risk limits and the opening price can
still prevent a purchase. A refusal at that stage never reopens a slot.
The account resizes each proposal, including under doubled charges, and
tests the new quantity against ordinary charges. The preliminary size
reserves no cash.

## Read the evidence

- `funded.slot_screen` counts every WATCH row on recorded signals inside
  the horizon calendar. Check `reasons`, `sizing_limits` and `from_below_third`.
  Each detail shows its original rank and the slots it took. The digest
  covers all rows even if `--detail-limit` hides the examples.
- `slot_purchases` counts added, omitted and shared purchases, including
  positions still open at the last booked close. `slot_sales` separates open
  entry costs, closed profit, price rises and outcomes by original rank.
  Check the sample size and uncertainty before comparing the model with
  its training prior. Lower Brier scores mean smaller probability errors.
- Compare `affordable_vs_original` and `affordable_vs_qualified`. The
  account summaries include turnover, exposure, drawdown and benchmark
  results. A missing comparison means at least one account is unsettled.
  Only completed purchases enter after-cost win rates.
- To examine a prespecified split, add `--split-on 2025-08-25` to this demo.
  Each group starts with fresh cash. Their holding periods can overlap.
  Without a split, all ten `slot_review` checks remain unknown.

The primary review uses swing signals, standard stops, rank allocation and
the first issuer-review schedule when notices are supplied. It checks
positive net profit, improvement over each control, drawdown against each
control, positive average profit, profit factor above 1.5, profit after
removing the best profitable listing at fixed quantities, and positive
results under doubled costs and in the later group. Closed sales can
describe average profit and profit factor during a halt. Full-account
checks require settlement. Positional results stay separate.

Compare `slot_sales.affordable.without_best_listing` with
`slot_sales.affordable.without_best_issuer` as a separate sensitivity
check. For example, a company earns 10 under one ticker and 8 after a
rename. Another company loses 6. Removing only the first listing leaves
a gain of 2. Removing the whole issuer leaves a loss of 6. Both checks
keep the other simulated orders and quantities fixed. The issuer check
leaves `positive_net` unavailable when no sales remain. The original
ten review checks still use the listing comparison.

For an agent, pass the same inputs and flags to `stocklab serve` with
`--horizon-replay`. Omit the dashboard output path. The read-only
`replay_horizons()` tool reports the configured comparison. Repeated
settings share observations. No scenario can verify forward accuracy,
activate a model or authorize trading.

## Compare portfolios before a price goes missing

If one account loses a reliable price on Tuesday, the other might still
sell on Friday. Use the **last shared close** to compare their values on
the same date. A later sale cannot change the earlier comparison. The
dashboard shows Affordable minus Original, with a breakdown by purchase.
The CLI and agent also compare Qualified against Original and Affordable
against Qualified.

Read `case["slot_marks"]["affordable_vs_original"]` in the example below.
A missing shared valuation gives `null`. A difference of `"0"` means the
accounts had equal value. Amounts are decimal strings in the market's
cash currency. Use the full precision when checking totals.

| Field | What to check |
| --- | --- |
| `date`, `sessions`, `excluded_sessions` | The common window includes the first signal. Exclusions count later observed sessions in this scenario. |
| `before`, `after` | Each side shows cash, marked equity, drawdown through this close, sold and open counts, and fees. |
| `closed_net`, `open_change` | Add both to starting cash to recover equity. Open change includes price movement and settled income less entry charges. No exit fee is assumed on a holding. |
| `shared`, `added`, `omitted` | Match signal date, listing and issuer even when ranks change. Omitted purchases enter with the opposite sign. Each group separates completed and open amounts. |
| `equity_change` | Sum the three signed contributions. A positive value favors the first list in the comparison name. |
| `matched_cash_change` | A separate conditional difference when both books stop with identical outstanding positions and histories after all scheduled decisions. It assumes identical future receipts. |

When `settled` is false, keep the full return unknown. The date depends
on later interruptions and cannot serve as an exit rule. In
`slot_review.mark_comparisons.groups`, compare lead, deficit and tie
counts by period, horizon, costs and list pair. `matched_cash` is a subset
of `partial`. Each count describes a scenario, and many scenarios use
the same prices.

## Why higher costs can change the winner

Open **Shortlist cost comparison** in the order dashboard. Read the date
first. Each card compares two lists at the last close available for all
three lists under both cost schedules. A bar to the right favors the first
list. A tie with purchases and a day when both lists held only cash have
different labels.

Suppose the ordinary account buys 79 shares. Under doubled costs only 78
fit the budget. If volume allows a sale of 78 shares on the target day,
the larger position might have to try again tomorrow. To explain the
difference, StockLab first reprices the same 79 shares, then recalculates
the invoices for 78 on the same dates, then compares the actual simulated
exit. A flat session charge can stay the same when the share count falls.

In `slot_review.cost_comparisons.settings`, choose the same cohort,
horizon, allocation, stop and issuer review. Each setting has one
`common` record, or `null` when the six accounts never shared a close.
Under `common.accounts`, read one list at a time.

| Question | How to check the amounts in local currency |
| --- | --- |
| How much did the ordinary account gain or lose? | `normal_change` is marked equity less starting cash. |
| What would the original orders cost under stress? | Add signed `fee_effect` and `slippage_effect` to `normal_change` to get `fixed_change`. Held shares incur entry costs only. |
| What changed when the account ran again? | Add `decision_effect` to `fixed_change` to get `doubled_change`. The decision effect sums the signed changes for `shared`, `added` and `omitted` purchases. |
| Did the same purchase have a different outcome? | `shared.size_effect` uses the new quantity and the original exit path. `shared.exit_effect` is the remainder, including differences in exit timing, paid income or an outstanding holding. `resized` and `different_exit` can count the same purchase. |
| Which sales made money? | Read `completed`, `rises` and `net_wins` separately in `normal` and `doubled`. Expectancy is average net profit per completed sale. Profit factor is unavailable without a loss. |

For a head-to-head result, `common.comparisons.affordable_vs_original`
subtracts Original from Affordable for each amount. The matching entry
under `common.shared_effects` splits the shared amount by size and exit.
Add `extensions.normal.affordable_vs_original.later_change` to the
ordinary difference to recover the ordinary pair's own `slot_marks`
difference. Check `extra_sessions` before comparing those endpoints.
Repeat with `doubled`. Extra days can change the apparent winner.

Repricing assumes proportional income and preserves the original path even
when an order would be unaffordable. `excess_charges` counts hypothetical
sale bills above proceeds. Treat the entire comparison as exploratory.
An unsettled mark cannot measure a completed return. No amount here is a
training label or independent accuracy evidence.

## Would these picks cover higher costs?

In the [offline example](#try-the-offline-example), open the section with
this heading. The comparison asks whether demanding a larger margin
before committing cash changes the outcome. It runs automatically with
`--funded-horizons --slot-study`. The original three lists and their
ten research checks stay separate.

Suppose a stock fits the budget at 100 shares and the sale forecast
leaves a small profit after ordinary costs. After doubling fees and
slippage, only 99 shares fit and the estimate is negative. Guarded keeps
the stock in its slot and tests the size its own portfolio can reserve.
Rescreened can give that slot to a lower-ranked stock before the list
freezes. After that, a rejection leaves the slot empty.

| Compare | What changes |
| --- | --- |
| Guarded vs Affordable | Keep the Affordable names. At the proposed quantity, require strictly positive projected gain after doubled costs. |
| Rescreened vs Guarded | Start from all positive calls. Check ordinary and doubled costs separately at each schedule's own whole-lot size. Select up to three passing both, in original screen order. |
| Ranked vs Rescreened | Sort that same passing pool by the smaller of the two projected cash gains. Take up to three. Original rank breaks ties. |

```mermaid
flowchart TD
    A[Positive forecasts at the signal close] --> B[Ordinary sizing and fees]
    A --> C[Doubled sizing and fees]
    B --> D[Affordable names]
    B --> E[Positive under both schedules]
    C --> E
    D --> F[Guarded]
    E --> G[Rescreened in original order]
    E --> H[Ranked by smaller projected gain]
    F --> I[Freeze each list before issuer review]
    G --> I
    H --> I
    I --> J[Check doubled costs at each account's proposed size]
    J --> K[Replay the next opening and charge the scenario rates]
```

Each alternative maintains independent cash and holdings. All three
recheck doubled costs before reserving, even when the scenario charges
ordinary costs. The optimizer uses this same hurdle to compare order
permutations. A projected gain assumes a purchase. No estimate of the
probability of buying enters this ranking.

### Reading the counts

* **Before allocation**, use `slot_review.stress_screen` by horizon and
  cohort. The counts `normal_only`, `doubled_only`, `both` and `neither`
  sum to `positive`. Even a higher fee schedule can move an invoice below
  a rounding boundary. `dropped` and `added` compare Rescreened with
  Guarded. `order_only` and `membership_changed` count dates when Ranked
  rearranges or replaces names from Rescreened. Use `funded.stress_examples`
  for individual quantities and projected gains. Hiding these rows leaves
  the summary and all decisions unchanged.
* **At reservation**, read the scenario's `slot_stress.orders` by list.
  A cost refusal counts a positive quantity that failed the doubled
  hurdle. An issuer veto and an order too small for one lot have separate
  reasons. The scenario's `charged_costs` apply to actual paper cash flows.
* **After the opening**, check `slot_stress.control_hurdle.purchased`.
  This checks Affordable purchases using the quantities reserved at their
  original signal closes. A later split cannot rewrite that estimate.
  `completed` is a subset of `purchased`. Add purchases, unfilled orders
  and pending openings to reconcile `reserved`. These counts describe
  forecasts. Use `accounts` for simulated sales and drawdowns.
* **At comparison**, `slot_stress.marks` shows a separate date for each
  pair. Never chain differences across unequal dates. A missing valuation,
  an idle account and a settled loss have different meanings. An idle
  account has no measured success rate.

These historical alternatives reuse the same observations. They cannot
establish independent accuracy, provide training labels or authorize orders.

## When the share count changes

In this fictional example, the first three stocks cost too much for a
single position. The affordable list buys the fourth. A previously
announced bonus of one additional share per existing share takes
effect at the next open.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = lab("demo", "--market", "us", "--format", "bonus-replay", "--output", "bonus")
args = ["--evidence", demo["evidence"], "--selector", demo["selector"],
        "--book", demo["book"], "--study-id", demo["study_id"], "--as-of", demo["as_of"],
        "--funded-horizons", "--slot-study"]
report = lab("replay-horizons", *args, "--order-dashboard", "bonus.stocklab.html")
print(report["slot_review"]["action_audit"])
for setting in report["slot_review"]["cost_comparisons"]["settings"]:
    common = setting["common"]
    if common is not None:
        print(setting["horizon"], common["date"], common["settled"],
              common["comparisons"]["affordable_vs_original"])
for case in report["funded"]["scenarios"]:
    if case["horizon"] == "swing":
        row = case["action_audit"]["affordable"]
        print(case["costs"], row["raw_change_pct"], row["adjusted_change_pct"], row["shortfall"])
        mark = case["slot_marks"]["affordable_vs_original"]
        if mark is not None:
            print(mark["date"], mark["equity_change"], mark["after"]["open"], mark["settled"])
```

Open **bonus.stocklab.html** and select **Swing**. Look for *Bonus issue*.
The quoted close falls from 100 to 50.10. Counting two shares for each
previous share gives 100.20, a **0.20% increase** before costs. Delivery
and sale eligibility remain unverified.

| Fictional US swing account | Ordinary costs | Doubled costs |
| --- | ---: | ---: |
| Raw close change | −49.90% | −49.90% |
| Change assuming delivery | +0.20% | +0.20% |
| Hypothetical cash vs original at the high | +17.82 USD | −4.01 USD |
| Completed sales | 0 | 0 |

The comparison assumes the entire holding could be sold at the session
high less slippage and sale charges, with cash held idle thereafter.
The original account finishes in cash. A positive `shortfall` means
the hypothetical balance would fall below that control. Both scenarios
reuse one event. Neither contributes to win rate or model training.

StockLab uses the purchased lot and previous booked balance. It withholds
the comparison for uncertain timing, conflicting prices, fractional units,
other open holdings or orders, or an unfinished control. A missing bonus
record cannot be inferred from the price move. See the
[evidence format](evidence.md) for the required terms.
