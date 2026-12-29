# Why did the account stay in cash?

A stock can pass a probability check and still be too expensive to
buy and sell. Trace each offer from the signal close to the next
opening and the eventual sale. Compare the results with the local
benchmark and see whether a revised return estimate changed the outcome.

## Open the order dashboard

Find **How much did the forecast add?** to compare price direction and
profit accuracy on the same sales as the prior and the always-negative
rule. Review all four cards. They follow the original offers at normal
and doubled costs, independent of the selected funded account. The
[benchmark walkthrough](benchmarks.md) shows why an apparently high
accuracy can coincide with zero correct positive calls.

In the development checkout, add a [two-stage cash
comparison](two_stage_cash.md#run-the-six-date-example) or a
[participation comparison](participation_cash.md#compare-the-decisions)
to a funded replay. Each walkthrough creates a local HTML file. The
cash panel compares standalone orders at both fee schedules. The other
account charts still use the original simulated portfolio.

Read each row on its own scale. Grey shows the direct estimate and blue
shows the alternative. Shorter bars indicate smaller date-weighted error.
The cash difference is the alternative list minus the direct list per
date. Missing bars with zero scored orders mean no comparison was possible.

To see how moving the ranking step changes the three selections,
try the [full screen example](rank_review.md) with the same dashboard.

Use a checkout with the order review installed. Run
`python -m pip install ".[mcp]"` from the checkout, then run this Python
example in an empty directory.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = lab("demo", "--market", "us", "--format", "horizon-replay",
           "--compress", "--output", "order-demo")
inputs = ["--evidence", demo["evidence"], "--as-of", demo["as_of"],
          "--selector", "full", "--book", demo["book"],
          "--study-id", demo["study_id"]]
result = lab("replay-horizons", *inputs, "--funded-horizons",
             "--gross-correction", "--order-dashboard", "orders.stocklab.html")
for case in result["funded"]["scenarios"]:
    print(case["horizon"], case["costs"])
    for name in ("spaced", "gross_fit"):
        audit = case["order_review"][name]
        print(name, audit["considered"], audit["proposed"], audit["reserved"],
              audit["completed"], audit["reasons"], audit["cost_causes"])
print(result["gross_review"]["status"], result["gross_review"]["unknown"])
```

Open **orders.stocklab.html** locally. Choose **Swing** and **Original**,
then switch costs and accounts. The fictional US example at normal costs
has a useful surprise. The account loses money and still beats its index.

Compare [cash per pick](confirmation.md#what-did-each-pick-earn) across
costs before drawing conclusions from the closed sales. The two accounts
can fill different orders from the same original shortlist.

| From signal to sale | Result in the example |
| --- | --- |
| Considered | 12 offers |
| Stopped before sizing | 9 repeated tickers already held |
| Proposed, reserved and filled | 3 orders at each stage |
| Completed | 3 sales, including 1 win and 2 losses after costs |
| Net result | −147.91 USD, about −0.15% of starting cash |
| Benchmark | About −1.49% over the same account window |

The return difference uses unrounded values. Three fictional sales
cannot measure stock-picking accuracy. For the positional account,
all 12 original forecasts were rejected. A complete cash account can
have a zero return and an unavailable win rate.

To see how much the result depends on one stock or signal quarter,
add `"--account-dependence"` to the replay command and use a new HTML
filename. Scroll to **Account dependence** for the [ranges at both
cost levels](account_dependence.md). This section always follows the
spaced account in rank order, even when you switch the account above it.

For a comparison of recent and equally weighted outcomes, add
`"--recency"` to the replay. **Recency weighting** shows Brier scores
for net profit and sale price rises on the same completed sales. Lower
scores mean smaller probability errors. Check the adjusted count first.
Without adjusted sales, the comparison cannot measure the effect of
giving more weight to recent outcomes. Effective dates describe how
concentrated those weights are.

The dashboard contains aggregate scenario results. Keep reports made
with private data local. Choose a fresh HTML filename for each export.
For JSON alone, replace `--order-dashboard orders.stocklab.html` with
`--order-review`. Neither option changes a simulated purchase.

## Track one account across years

**Account by calendar year** follows the selected scenario and account.
In the example’s loop, read `case[name]["calendar"]`. Check each row’s dates.
Years can be partial. **Observed closes only** means the pending or
halted account shows results through its last known valuation.

- **Return** measures equity change relative to starting cash for the
  first row and the previous year’s closing equity thereafter. Holdings
  carry forward. **Drawdown** is the largest drop during that year from
  the running peak since the account began.
- **Equity change** equals **Realized net** plus **Open P&L change**.
  A January sale can book a gain while equity falls from December’s
  higher valuation. Sales and charges count in the exit year. A price
  rise can still leave a loss after costs. The summary counts years
  with positive realized net among years with sales.
- For a complete account, **Best sale quarter** identifies the largest
  positive quarterly net result, if any. **Net without it** subtracts
  that contribution while keeping every other fill fixed.

## Separate skipped dates from stock choices

Reuse `lab` and `inputs` from the example above.

```python
dates = lab("replay-horizons", *inputs, "--funded-horizons", "--date-controls",
            "--order-dashboard", "dates.stocklab.html")
for case in dates["funded"]["scenarios"]:
    review = case["date_controls"]
    print(case["horizon"], case["costs"], review["kept_dates"], review["eligible_dates"])
    print(review["effects"], review["rotations"]["status"])
```

Open **dates.stocklab.html**. Select **Original** or **Confirmed** and
find **Dates and stock choices**. A date is eligible when at least one
original offer passes the notice checks. It stays in the matched account
if at least one of those offers passes confirmation, even if the account
cannot afford the order. On a mixed date, some eligible stocks pass and
others fail.

| Change | Before | After |
| --- | --- | --- |
| Skipping dates | Original account | All original offers on kept dates |
| Filtering stocks on kept dates | All original offers on kept dates | Confirmed offers only |

Each account starts with the same capital and sizes later orders with
its own available cash. The two changes add up to confirmed minus
original net cash before display rounding. The bars share a scale
with zero at the center. Incomplete comparisons withhold the changes.

The six consecutive signals in this demo arrive before any earlier
result is available to adjust a forecast. Look for unchanged decisions.
In a [separate fictional test](../tests/test_date_controls_chart.py),
skipping the first date improves the result by $19.76. On the second
date, the confirmed account buys a different stock that hits its stop.
This costs $257.98 relative to keeping all original offers that day.
Together the changes reduce cash by $238.22 at normal costs.

**Two or more confirmations** shows a separate account that considers
all original offers only on dates with at least two confirmations.
**Shifted schedules** moves the keep and skip pattern among eligible
dates while preserving the number kept each quarter. Better, tied and
worse count distinct alternatives relative to the matched account's
net result. The ranges show the alternatives' net cash, sale counts and
maximum drawdowns. These statistics require the matched account and
every alternative to settle. They can still appear when only the
confirmed account halts. If all eligible dates were kept, there is no
distinct shift. These schedules can overlap and use later decisions.
They provide a historical comparison only.

## Compare intraday stop fills

Reuse `lab` and `inputs` from the example above.

```python
stops = lab("replay-horizons", *inputs, "--funded-horizons", "--stop-fill-review",
            "--scenario-grid", "--order-dashboard", "stop-fills.stocklab.html")
for case in stops["funded"]["scenarios"]:
    if "stop_fill_review" in case:
        review = case["stop_fill_review"]["original"]
        change = review["net_change"] if review["complete"] else "incomplete"
        print(case["horizon"], case["costs"], case["allocation"], change)
```

Open **stop-fills.stocklab.html**. Choose a **Standard stop** scenario
and the **Original** or **Confirmed** account. **Intraday stop fills**
shows counts from standard to the [session low replay](confirmation.md#compare-stop-execution-prices).
The panel stays hidden for adverse stops and other accounts.

**Matched intraday stops** shows the net cash change on equal quantities.
**Same price** counts stops where the low equaled the trigger.
**Other sales** includes later purchases that changed size, appeared or
disappeared as available cash changed. A positive drawdown change means
a deeper loss. If either account is pending or halted, the panel shows
observed counts and withholds the changes.

## Follow a refusal

```mermaid
flowchart LR
    A[Original offer] --> B{Passed risk and forecast checks?}
    B -->|No| C[No size calculated]
    B -->|Yes| D{Whole lots fit?}
    D -->|No| E[Zero shares]
    D -->|Yes| F{Projected gain after costs?}
    F -->|No| G[Inspect charges and slippage]
    F -->|Yes| H[Apply any size veto and reserve cash]
    H --> I[Check the next opening]
    I --> J[Track position and settlement]
```

Read `order_review` on one funded scenario and one account. The dates,
capital, sector, issuer and correlation limits apply at the original
decision. A new dated sector assignment for a holding changes available
room for future reservations. If that review is pending, expired or
conflicting, `held_sector_unavailable` blocks new reservations while exits
remain active.

| Field | Meaning |
| --- | --- |
| `unsized` | No usable quantity. Check the signal, notice, portfolio or sizing reason. |
| `zero_quantity` | No whole lot fit within the constraints. |
| `proposed` | A positive size reached the cost test. |
| `cost_causes` | Counts partition the proposals that failed the cost test. |
| `reserved` | Orders that passed the cost test and any quantity veto. |
| `opening` | Filled, refused, pending or unresolved orders. A split can change share counts. |
| `completed` | Purchases with a settled sale. Open positions supply no realized result. |

The last `details` include the proposed quantity, assumed raw opening,
gross forecast, slippage, charges and net gain. The gain uses the low
end of the entry band, 99.5% of the signal close. A gain of exactly
zero fails. Doubling actual costs can change affordable size but the
closing check uses ordinary rates for that size.

If the projected gain after slippage is positive, check whether
removing fixed charges alone would restore a strictly positive gain.
That is `fixed_charges_decisive`. Mixed invoices can make this split
unavailable. Read `break_even` as an exact fractional **return** when
present. A rounded variable fee can change in steps, so the review
withholds a single threshold. A projected return below −100% stays
visible for error measurement and cannot fund a purchase.

## Would one lot less still cover costs?

In **One lot less**, each segment of the bar counts reservations in the
selected account. The review subtracts one full listing lot from the
proposed size and recalculates charges and slippage at ordinary rates.
The original reservations stay unchanged. For example, a 200-share
order on a listing with 100-share lots is tested at 100 shares.

| Segment | Smaller order at the signal close |
| --- | --- |
| One lot only | No full lot remains. Gain and charges are unavailable. |
| No positive gain | The projection breaks even or loses money after costs. |
| Positive gain | The projection still earns a strictly positive amount. |

The sale counts and net results under each segment come from the
original orders. A higher sale price can still leave a loss after costs.
No completed sales means there is no result to measure. The JSON field
`order_review[name].lot_test` keeps these groups even at `--detail-limit 0`.
When details are available, `one_lot_less` shows the lot size, smaller
quantity, gain and charges on reservations and proposals vetoed at the
quantity check. Only reservations enter the bar.

### Compare the filtered account

Select **Original**, **Confirmed** or **Spaced** when available. An
independent historical replay skips one-lot orders and orders with no
positive gain at the smaller size. It keeps the full proposed quantity
for orders that pass. Its own cash, open positions and risk limits can
change which later orders fit.

Read `lot_comparison[name]` in the same funded scenario. Check
`filtered` for the account and `filtered_review.quantity_veto` for
the number of additional refusals. When both accounts settle, `effect`
explains the change in ending cash in local currency.

| Field | Meaning |
| --- | --- |
| `removed_only` | The negative of the combined net result of completed sales in the first two groups. |
| `subsequent_change` | Remaining change from replaying the account, including different purchases and sizes. |
| `net_change` | Filtered ending cash minus the selected account's ending cash. Equals the two amounts above added together. |
| `drawdown_change_pp` | Filtered minus selected maximum drawdown in percentage points. A positive number means a deeper drawdown. |

A synthetic regression test illustrates why both amounts matter.
Skipping a losing sale saves 9.09. The freed cash allows another
purchase that loses 13.19. The filtered account ends with **4.10 less**
after rounding. A zero difference means both paths ended with the same
cash. An incomplete comparison has `effect: null`. These historical
checks cannot establish future profitability.

## Test a change to the return estimate

For a third estimate, [test the distance to the original stop](stop_correction.md)
with `--stop-correction`. It includes the percentage comparison below.

`--gross-correction` includes [training spacing](training_spacing.md).
It compares the annual gross price return with a corrected estimate
on the same isolated sales. Only released, completed ordinary sales
from the reserved issuer windows teach the correction. Each eligible
signal date gets equal total weight. The regression uses the original
score feature and penalties from the [horizon replay](horizons.md).
Until a later year with 300 earlier sales across at least 120 dates,
the estimates agree. The fictional example stays in this warmup.

Inspect `gross_correction.comparison` for each horizon. The groups
overlap. Annual positives passed the original vote, joint positives
passed that and the spaced vote, and active projections had enough
history to adjust. `mse` measures mean squared error, `mae` measures
mean absolute error and `bias` averages forecast minus realized return.
Returns are fractions. MSE uses squared fractions. Missing estimates,
unfilled purchases and unresolved outcomes remain separate.

The `spaced` and `gross_fit` accounts use the same votes. Only
`gross_fit` uses the correction to test costs and compare projected
gains in the optional allocation optimizer. Compare both forecasts on
each account's own purchases in `gross_matches`. These price returns
exclude distributions. Account cash includes paid distributions.
Read `gross_fit_vs_spaced` for changes to completed accounts and
`gross_fit_last_common_close` for partial paths.

`gross_review` checks the original swing comparison over the two years
after warmup and the following year. It requires lower overall MSE and
no increase on annual positives in each period. The fixed funded checks
use rank order, standard protection, first-close notices and a separate
follow-up account. They require higher positive net profit, no increase
in maximum drawdown, positive expectancy, profit factor above 1.5 and
positive results under doubled costs and during follow-up. Check
`blocked_by` before quoting any verdict. Unknown checks cannot pass.
An in-sample result cannot authorize trading or verify future performance.
