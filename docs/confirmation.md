# Would a second opinion have saved cash?

A stock may look profitable on its own while consuming the cash needed
for a later pick. This historical comparison follows two portfolios with
the same initial cash, original stock rankings and exchange sessions.
The first portfolio uses the recorded forecasts. The second can decline
a purchase when a forecast adjusted for earlier errors disagrees.

To test a limit on the next opening, [compare the same closing
reservations](opening_cap.md) under two entry rules. Follow the
refusals and any replacement purchases on later dates.

## Run a fictional comparison

[Install Stock Pick Lab](../README.md#try-a-fictional-market) and run this
example in an empty directory. It works offline. Use `india`, `uk` or
`japan` in place of `us` to try a different local profile.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--format", "horizon-replay", "--market", "us", "--output", "practice")
args = ["--evidence", demo["evidence"], "--selector", demo["selector"],
        "--book", demo["book"], "--study-id", demo["study_id"], "--as-of", demo["as_of"]]
audit = lab("review-forecasts", *args)
report = lab("replay-horizons", *args, "--funded-horizons", "--detail-limit", "4",
             "--reservation-set-id", audit["reservation_set_id"])
funded = report["funded"]
print("Starting cash per account", funded["initial_cash"], funded["currency"])
for pair in funded["scenarios"]:
    print(pair["horizon"], pair["costs"], pair["cohort"])
    for name in ("original", "confirmed"):
        book = pair[name]
        print(name, "Offers", book["considered"], "Reserved", book["reserved"])
        print("Closed sales", book["sales"]["completed"], "Wins", book["sales"]["wins"])
        print("Ending cash", book["ending_cash"], "Drawdown %", book["max_drawdown_pct"])
        print("Skipped or unfilled", book["reasons"], "Halt", book["halt"])
    if pair["complete"]:
        print("Change in local currency", pair["difference"]["net_change"])
    else:
        print("Last common valuation", pair["last_common_close"])
```

The demo has six consecutive signal dates. No earlier 15- or 90-session
result could have become available before the last signal. The two
accounts should agree in every complete pair. This checks that the
calculation cannot learn from later prices. It supplies no evidence that
confirmation improves performance.

Try the UK demo to examine a failed exit. In the 15-session comparison,
`original.halt.attempt` shows how many shares the account needs to sell
and how many the volume limit allows. That day cannot supply a final
price for the whole holding. In the Japan demo, look for
`size_below_lot` when the budget cannot buy a whole lot.

## Did more signal dates change the result?

Add `--release-before 2025-12-25` to the funded replay above. In
`release_review.funded.window_extension.scenarios`, read `original`
and `confirmed` separately. Each compares [two swing schedules](release_review.md#which-swing-dates-would-a-longer-horizon-exclude)
under the same cost and allocation assumptions.

- `extra_offers` counts additional shortlist entries. `extra_reserved`
  counts funded orders. `extra_sales` counts completed sales from those
  later signals. An earlier purchase that closes during the extension
  belongs to the common schedule.
- Use `distinct_extra_sales` once per scenario. It already includes
  `shared_extra_sales`, matched by signal date, ticker and issuer.
- `net_change` gives extended minus common net proceeds in local
  currency as a decimal string, calculated before rounding.
  A positive `max_drawdown_change_pp` means a deeper drawdown.
  Check each account's `halt` and `last_valued` if either side remains
  incomplete. Its comparison fields stay null.

## What did each pick earn?

The account can make money on a handful of sales while most of its
picks never reach the market. Use `funded.proposal_cash` to measure
what the whole shortlist contributed in local currency. Each row
matches the same signal dates, horizon, allocation, stop and notice
timing under normal and doubled costs.

Continue the example above or open the [order dashboard](order_review.md).

```python
for group in funded["proposal_cash"]:
    print(group["horizon"], group["cohort"], group["ranks"], "original picks")
    for name, pair in group["accounts"].items():
        for cost in ("normal", "doubled"):
            side = pair[cost]
            if side is None:
                print(name, cost, "unavailable")
                continue
            print(name, cost, side["per_rank"], "per pick", side["per_order"], "per order",
                  side["per_sale"], "per sale", side["per_date"], "per scheduled signal date")
        print(name, "Change per pick", pair["change_per_rank"], funded["currency"])
```

In a separate fictional example, the opening volume allowed 78 shares.
Ordinary costs left room in the budget for 79, so the first order
failed. Higher costs reduced the order to 78 shares. That purchase
blocked a second pick in the same stock two sessions later.

| Cost assumption | Picks | Skipped | Reserved | Unfilled | Sold | Net cash | Cash per pick |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Normal | 2 | 0 | 2 | 1 | 1 | +20.85 | +10.43 |
| Doubled | 2 | 1 | 1 | 0 | 1 | −67.75 | −33.87 |

Both accounts sold at a higher price than they paid. The second
account lost money after costs. The change was −44.30 per pick.
The accounts bought on different dates, so comparing only purchases
they shared would miss both outcomes.

Each average divides ending cash less starting cash by a different count.
Use `ranks` for every recorded pick before filters, `reserved` for
orders with a positive quantity, `completed` for closed sales and
`planned_dates` for scheduled signal dates including empty lists.
The averages for orders and sales can cover different samples across costs.
Accounts that replace the shortlist have their own [comparison](slot_study.md).

An empty denominator gives a null average. A confirmed refusal contributes
zero cash per order and supplies no sale or direction grade. The account
must reach its scheduled end even if every pick was skipped. An unfinished
account or unavailable quantity estimate leaves that side null. A missing
batch also leaves the total pick count unknown. The change always subtracts
normal from doubled and needs both sides and at least one pick.
Check drawdown and benchmark returns in the matching scenarios. Repeated
picks can overlap and do not establish independent performance.

## Which decisions can change?

1. Keep the original top three in their recorded order, including empty
   slots. Use the issuer and sector classification available on that date.
2. Require the original profit estimate to exceed its training mean and
   the estimated chance of a higher sale price to reach 0.50. A profit
   estimate above the sale-rise estimate fails this research rule.
3. In the confirmed account, repeat the same checks on the
   [score adjustment](horizons.md#learn-from-earlier-forecast-errors).
   Until it is available, the original decision stands. A veto cannot
   promote a rejected stock or introduce a fourth name.
4. Test estimated proceeds using the original gross return estimate for
   both accounts. Use the low end of the permitted opening range, ordinary
   charges and slippage, including the more expensive applicable invoice
   for a same-day sale. Doubled costs affect sizing and realized charges.
5. Reserve whole lots before the next opening. A failed purchase leaves
   its slot unused. A later signal can use the freed cash. A stock added
   to the confirmed account can therefore have passed both forecasts in
   the original account too.

## Follow the money

Each account starts with the study's full capital in local currency.
At a signal close, subtract current holdings and outstanding stop risk
from the limits. The budget base is the smaller of closing equity and
initial cash. The research limits are 20% gross exposure, 10% per stock
or classified sector, 1% total planned loss and 0.5% per new position.
A gap can exceed these planned losses. The simulator refuses duplicate
issuers and correlated positions above 0.8 using 126 prior session returns.
It declines a second exposure when that comparison is unavailable.

The simulator checks opening gaps, adjusted stop and target levels, price
limits, session volume and lot sizes. Follow the [exit assumptions](horizons.md#interpret-the-simulation).
A closing drawdown of 10% suspends new reservations for the rest of the
account. Existing holdings still need priced exits. Held shares are
marked at their daily closes. Supported settled cash distributions are
included in equity and become spendable on sale. An unpaid dividend,
unsupported split or missing valuation can interrupt an account.

Compare the accounts against uninvested cash at zero interest and, where
covered, the local benchmark held from the first eligible opening to
the final scheduled close. Fixed benchmark costs use starting capital.
`mean_exposure_pct` averages invested closing value as a share of closing
equity. `turnover_pct` sums gross purchases and sales over starting cash.

- Read `complete`, each account's `halt` and `last_common_close` first.
  Missing records, forecasts still open, unavailable dates and incomplete
  sales can withhold final comparisons. A late bar cannot repair a missing
  daily valuation. Independent [sale summaries](horizons.md) use a
  different observation clock and can include later evidence.
- `sales` counts only completed exits through the last known close.
  Its gross profit includes distributions and execution slippage, before
  explicit charges. The net win rate divides strictly positive net sales
  by completed sales. No completed sales means no measured win rate.
  Overlapping exposure limits the interpretation of the Wilson interval.
- `difference` matches the original signal date, ticker and issuer.
  `bridge` separates removed, shared and added sales. Their signed changes
  sum to confirmed minus original proceeds after costs. Check
  `shared_changes` for differences in quantities, timing and exit reasons.
  Compare `net_without_best_listing` with `net_without_best_issuer`.
  The latter groups all symbols of one issuer, including renamed
  stocks. Inspect `completed_without_best_issuer` before interpreting
  the remaining net cash. Zero remaining sales give no evidence about
  other companies.

## Stress the same comparison

Add these options to `replay-horizons --funded-horizons` or to
[`serve --horizon-replay --funded-horizons`](agents.md#compare-forecasts-and-recent-reports).
Keep the original assumptions and reservation ID with the report.

| Option | Research question |
| --- | --- |
| `--allocation rank` | What happens when an earlier eligible name keeps its correlation slot even after failing the size or cost test? This is the default. |
| `--allocation skip` | What changes if only funded reservations consume correlation slots? |
| `--allocation optimize` | Which of at most six possible allocation orders maximizes projected net gain under the skip rule? Ties preserve original rank order. |
| `--stop-case adverse` | What if every triggered stop fills at the session low before slippage, including opening gaps? |
| `--stop-fill-review` | How does a lower [intraday stop fill](#compare-stop-execution-prices) affect cash, later orders and drawdown? |
| `--notices FILE` | How would [dated issuer notices](notices.md) block purchases and cause an attempted sale at the next opening, capped at the target? |
| `--review-delay second_close` | What changes if notice review waits until the second eligible close? The first close is the default. |
| `--split-on YYYY-MM-DD` | Compare signals before the date and signals from it onward with fresh cash. Each side follows its own exits. Their observation windows can overlap. Earlier errors remain available according to the original learning clock. |
| `--scenario-grid` | Run both horizons, both cost cases, three allocations and two stop cases. With a notice file, run both review schedules. With a split too, this gives 96 pairs. |

With the grid, `--detail-limit` keeps the last 0 to 100 account events
only for the selected allocation, stop and review settings. All scenarios
retain their totals. Choose the main assumptions before evaluation.
The grid is a sensitivity check. Picking the strongest result afterward
would give an unreliable estimate of future performance.

## Compare stop execution prices

Run `replay-horizons` with `--funded-horizons --stop-fill-review` and
the default standard stop. The review runs a separate account for each
policy. The prices below apply before slippage to exits triggered by a stop.

| Setting | Opens at or below the stop | Opens above the stop and reaches it later |
| --- | --- | --- |
| Standard | Opening price | Stop price |
| Intraday review | Opening price | Session low |
| Adverse | Session low | Session low |

Use `--scenario-grid` to include adverse scenarios alongside the review.
The CLI rejects `--stop-case adverse` combined with `--stop-fill-review`.
Daily bars cannot establish the actual execution price.

For each standard case in `funded.scenarios`, inspect
`stop_fill_review.original` and `stop_fill_review.confirmed` separately.
The [dashboard example](order_review.md#compare-intraday-stop-fills)
shows how to skip cases without a review. The same paths apply under
`release_review.funded.scenarios` when using `--release-before`.
In `--benchmark-summary`, `accounts.cases[].stop_fill_review` covers
the original account only.

Check `complete` for each comparison. If either side is unfinished,
inspect `halt_reason` and `last_valued` under `standard` and `intraday`.
Changes and `bridge` stay null. For settled accounts, `net_change`
is intraday minus standard in local currency. It equals the sum of
`bridge.direct.net_change` and `bridge.downstream.net_change` before
rounding. A skipped or unfilled purchase contributes no sale.
