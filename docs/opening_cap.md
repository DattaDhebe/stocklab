# What if the next opening is too expensive?

A stock closes at 100. The next morning it opens at 99.98. With five
basis points of slippage the simulated purchase price is 100.02999.
That fits the ordinary entry band, but it exceeds the previous close.
Would refusing the purchase have improved the whole portfolio?

Use `--opening-cap` for an optional historical comparison. The
`refit` account keeps the original price band and the
[confirmation based on earlier sales](recovery.md). The `capped`
account uses the same confirmation and refuses a purchase when its
price after slippage exceeds the signal close. Both start with the
same cash. Neither can change the recorded forecasts or place orders.

## Try a fictional market

Run this in an empty directory after [installation](../README.md#try-a-fictional-market).
Change `us` to `uk`, `india` or `japan` to try other market profiles.

```python
import json
import subprocess


def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))


demo = lab("demo", "--market", "us", "--format", "horizon-replay", "--output", "openings")
inputs = ["--evidence", demo["evidence"], "--selector", "full", "--as-of", demo["as_of"],
          "--book", demo["book"], "--study-id", demo["study_id"]]
report = lab("replay-horizons", *inputs, "--funded-horizons", "--opening-cap", "--detail-limit", "100")
print(report["opening_review"]["status"])
for case in report["funded"]["scenarios"]:
    print(case["horizon"], case["costs"])
    change = case["capped_vs_refit"]
    if change is None:
        print("Incomplete", case["refit"]["halt"], case["capped"]["halt"], case["capped_last_common_close"])
        continue
    for name in ("refit", "capped"):
        book = case[name]
        sales = book["sales"]
        print(name, sales["wins"], "wins on", sales["completed"], "sales",
              sales["net_pnl"], "net", book["max_drawdown_pct"], "drawdown %")
    print("Change", change["net_change"], "by reason", change["removed_by_reason"], change["added_by_reason"])
    for row in case["opening_audit"]["details"]:
        if row["capped"]["reason"] == "above_signal_close":
            print(row["signal_date"], row["ticker"], row["capped"]["order"], row["refit"]["net_pnl"])
```

For [MCP](agents.md), start `stocklab serve` with those book and evidence
arguments and `--horizon-replay --funded-horizons --opening-cap`. Ask
for `replay_horizons()`. The server computes the comparison on startup.
Only the short fictional example uses a display limit of 100 here.
The report counts all offers even at `--detail-limit 0`.

### Check your answer

In the fictional US swing example at ordinary costs, find the 21 August
2025 signal for `XNAS:SPL_THIN`. Its next open of 107.20 becomes
107.2536 after slippage, above the 106.95 signal close. The original
account bought one share and lost about $3.40. The capped account
declined it. Both accounts still finished with three sales.

| Fictional swing account | Starting cash | Ending cash | Profit or loss |
| --- | ---: | ---: | ---: |
| Original refit | $100,000.00 | $99,852.09 | −$147.91 |
| Capped opening | $100,000.00 | $99,853.65 | −$146.35 |

The final improvement was only $1.56. The accounts made different later
purchases. Both lost money. The short history leaves all eight checks
unresolved, and the positional accounts closed no sales.

### Check an unfinished sale

Repeat the example in a fresh directory with `--market uk`. In the
swing comparison the refit account needs to sell ten shares of
`XLON:SPL_THIN` on 10 September 2025. Only five are available under
the volume rule. Look at `refit.halt.attempt` for the two quantities.
The capped account finishes, but the refit account has no final
cash value. Use `capped_last_common_close` for the earlier comparison.
Leave the final difference and the return on the blocked sale unknown.

## Trace one decision

1. Find the ticker, issuer, signal date and original rank in
   `opening_audit.details`. Both sides use the original dated signal.
   A skipped candidate has no order. A reserved order shows the cash,
   share count and stop budget committed at the close.
2. Compare `opening`, `slipped_open` and `adjusted_close`. The last
   value accounts for a known opening split or dividend. Equality
   passes the cap. Charges and taxes are billed separately. Quote
   prices use the listing's units. Cash uses the account currency.
3. Check the reason. A raw or slipped gap, a stop or target conflict,
   and a locked opening have their own consequences. After these checks
   the cap runs before the opening volume test. No shares are bought on
   a refusal. The account cannot enlarge another order or call up a new
   name that morning. A later signal can use the freed capacity.
4. At exit, check the completed sale against its actual entry,
   adjusted quantity, stop or target, previous failed attempts and
   charges. A later unresolved corporate action during a closed trade
   can discredit the recorded proceeds. The account stops when it
   discovers the dispute and retains the original record for inspection.
   A missing final comparison stays unavailable.

## Separate two questions

| Question | Fields to inspect |
| --- | --- |
| How did a stricter entry rule change results at the same cost? | `capped_vs_refit` compares completed accounts. `above_cap` summarizes original purchases priced above the proposed limit. `opening_audit.cap_refusals` counts refusals on the alternative account's own path. These groups can differ. |
| What changed when costs doubled under the original rule? | Read `refit_cost_stress` on the normal scenario. `fixed_net` reprices the original fills. `remaining_effect` accounts for changes in actual purchases, sizes and exits. Together they give `doubled_net`. |

In both comparisons, `removed_by_reason` uses the other account's
reason for missing a purchase. Removing a profitable fill contributes
a negative amount. For cost stress the removed fill is first repriced
at doubled costs. `added_by_reason` shows purchases possible only in
the other account. A shared purchase can also change size or exit date.
The figures describe two paths. They cannot isolate the effect of removing
a single restriction.

Use `--scenario-grid` with a dated [notice file](notices.md) and a
`--split-on` signal date for the full comparison. The [eight review
checks](opening_review.md) require more history than this demo supplies.
Keep normal and doubled costs separate, include missing or unfinished
sales and compare the same horizon, currency, dates and benchmark.
A historical price cannot establish auction liquidity or future returns.
