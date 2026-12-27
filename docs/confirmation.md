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
  Check `net_without_best_listing` for dependence on one issuer and listing.

## Stress the same comparison

Add these options to `replay-horizons --funded-horizons` or to
[`serve --horizon-replay --funded-horizons`](agents.md#compare-forecasts-and-recent-reports).
Keep the original assumptions and reservation ID with the report.

| Option | Research question |
| --- | --- |
| `--allocation rank` | What happens when an earlier eligible name keeps its correlation slot even after failing the size or cost test? This is the default. |
| `--allocation skip` | What changes if only funded reservations consume correlation slots? |
| `--allocation optimize` | Which of at most six possible allocation orders maximizes projected net gain under the skip rule? Ties preserve original rank order. |
| `--stop-case adverse` | What if the stop fills at the daily low before slippage? The standard case uses the stop or a worse opening. |
| `--notices FILE` | How would [dated issuer notices](notices.md) block purchases and cause an attempted sale at the next opening, capped at the target? |
| `--review-delay second_close` | What changes if notice review waits until the second eligible close? The first close is the default. |
| `--split-on YYYY-MM-DD` | Compare signals before the date and signals from it onward with fresh cash. Each side follows its own exits. Their observation windows can overlap. Earlier errors remain available according to the original learning clock. |
| `--scenario-grid` | Run both horizons, both cost cases, three allocations and two stop cases. With a notice file, run both review schedules. With a split too, this gives 96 pairs. |

With the grid, `--detail-limit` keeps the last 0 to 100 account events
only for the selected allocation, stop and review settings. All scenarios
retain their totals. Choose the main assumptions before evaluation.
The grid is a sensitivity check. Picking the strongest result afterward
would give an unreliable estimate of future performance.
