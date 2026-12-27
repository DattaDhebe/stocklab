# Estimate local transaction charges

Use an itemized schedule when one percentage cannot capture the cost of a
hypothetical purchase and sale. The [five-session simulation](economics.md)
uses the same schedule for every eligible listing and the local benchmark.
All amounts are in the manifest currency after quote conversion.

## Supply one schedule

Add the following `charges` field to a dated evidence manifest. The numbers
are fictional. Omit `cost_bps`, `buy_tax_bps` and `sell_tax_bps` or set each
to zero. A nonzero `--cost-bps` override is also rejected.

```json
{
  "charges": {
    "version": 1,
    "buy": [
      {"name": "service", "bps": 10, "fixed": 0.025, "increment": 0.05},
      {"name": "venue", "fixed": 0.5, "increment": 1},
      {"name": "tax", "bps": 1000, "on": ["service", "venue"], "increment": 0.01}
    ],
    "sell": [
      {"name": "commission", "bps": 8, "minimum": 1, "maximum": 5, "increment": 0.01}
    ]
  }
}
```

Both `buy` and `sell` lists are required. Each permits up to 16 lines. An empty
list means no side-specific charges. Supply at least one line overall.

| Field | Meaning |
| --- | --- |
| `name` | Unique on that side. Start with an ASCII letter and use up to 32 letters, digits or underscores. |
| `increment` | Positive local currency step with at most eight decimal places. Use 1 for whole units or 0.05 for multiples of five hundredths. |
| `bps` | Rate in basis points, from 0 to 10,000. The default is zero. |
| `fixed` | Amount added once per billed side or session of one position. The default is zero. Supply a positive rate or fixed amount. |
| `minimum`, `maximum` | Optional lower and upper bounds on the line. Each must be a multiple of the increment. |
| `on` | Optional list of distinct earlier direct lines in the same group. The rate applies to their rounded sum. Requires a positive rate. |

Use finite JSON numbers. Currency inputs accept values from zero through
10¹⁵ with the positive step rule above. Use generic names because outputs
and captures contain the schedule. Keep account identifiers, documents and
other private material out of the manifest.

## Reconcile a purchase

Each direct line starts with `fixed + slipped transaction value × bps / 10000`.
Apply the bounds, then round to the nearest increment with ties up. A dependent
line uses the sum of its named direct charges as the base. An unfilled side
incurs no charge.

For a purchase worth 100, the service charge of 0.125 rounds to 0.15 and the
venue charge of 0.5 rounds to 1. The tax is 10% of 1.15, rounded to 0.12.
Total charges are **1.27**. At the same notional, the stress total is **2.54**.
Stress first recalculates nominal charges using the stressed fill value, then
doubles each completed line once. Stress also doubles price slippage.

Check a proposed schedule locally before running a comparison.

```python
import json
from pathlib import Path

from stock_pick_lab.charges import estimate_charges

profile = json.loads(Path("manifest.json").read_text(encoding="utf-8"))["charges"]
print(estimate_charges(profile, "buy", 100))
print(estimate_charges(profile, "sell", 100, doubled=True))
```

## Combine charges for an entry and sale on the same day

Version 1 bills each fill separately. Use version 2 when a fee applies once
to the combined purchase and sale value of **one position on one exchange
session**. Keep per-fill fees in `buy` and `sell`. Add 1–16 `session` lines
with names distinct from both side lists. Each group computes its own
dependent taxes. This example uses fictional local currency amounts.

```python
from stock_pick_lab.charges import estimate_round_trip

profile = {
    "version": 2, "buy": [], "sell": [],
    "session": [
        {"name": "clearing", "bps": 10, "increment": 0.01},
        {"name": "processing", "fixed": 1, "increment": 0.01}
    ]
}
for same_day in (True, False):
    print(estimate_round_trip(profile, 4, 4, same_session=same_day))
```

On the same day, the purchase costs 1.00. Combining both values gives a
clearing charge of 0.008 rounded to 0.01. The fixed line has already been
paid, so the sale adds only 0.01. The total is **1.01**. With separate
sessions, each clearing line rounds to zero and the fixed line applies
twice, giving **2.00**. Use `doubled=True` for a stress comparison. The
multiplier applies once to each rounded amount.

In an [economic replay](economics.md), the exchange session determines
which calculation applies. Read `charge_timing`, `buy_charges` and
`sell_charges`. Buying power uses the purchase invoice alone. A funded
reservation allows for the larger planned stop loss across both sale
timings because rounding can move the cost either way. Unit conversion
and adverse slippage precede fee calculation.

For a hypothetical move, compare the ordinary separate-session result
with the nested `same_session` result. The same dates and quantities
are assumed for each matched cost comparison. A blocked sale produces
no realized profit estimate. See [stock scenarios](picks.md).

## Would an assumed move cover expenses?

Add `--gross-move-pct` to [paper-plan](economics.md) for a static comparison.
This example uses the fictional US demo and assumes a sale 0.5% above the
raw opening price.

```sh
stock-pick-lab paper-plan --data demo.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US --selector full --ticker XNAS:SPL_WAVE --capital 100000 --cost-bps 20 --gross-move-pct 0.5
```

In Python or MCP, use `gross_move_pct`. The value must be a finite number
greater than −100 and at most 1,000. Zero means no change in raw price.
Omitting the input leaves the comparison out of the report.

Read `cost_sensitivity.normal` and `cost_sensitivity.doubled` separately.
Both start at a hypothetical raw open 0.5% below the signal close. For a
close of 100 and an assumed move of 0.5%, the raw open is 99.50 and the
raw sale is 99.9975. Each scenario reserves its own whole-lot quantity
under the funded plan's capital, volume and stop-risk limits. The assumed
move has no effect on this reservation.

Each side applies adverse slippage before converting to local currency and
calculating charges. `outlay` includes purchase charges. `proceeds` deducts
sale charges. `net_pnl` is their difference in the manifest currency, and
`net_pct` divides that difference by outlay and multiplies by 100.
`covers_costs` includes an exact break-even result, which earns zero profit.
`positive_after_costs` requires a strictly positive net amount before display rounding.
Both flags stay unknown for refused or unresolved cases.

Compare `normal` with `doubled_same_quantity` to isolate cost effects on the
original quantity. `positive_under_both_at_original_size` tests both amounts
and stays unknown if either cannot be calculated. A positive result can coexist
with a refused `doubled` position because only that case reapplies the budget
and stop-risk limits. The [stock comparison](picks.md) calls this last case
`custom.doubled_resized` and assumes an opening at the decision close.
In the demo above, both cases reserve 11 shares. The assumed 0.5% move
leaves about 0.199% after normal costs and −0.101% under doubled costs.

If the assumed opening fails a stop check, `reserved_quantity` can be
positive while `quantity` is zero. A refused or unresolved case includes
its reason and leaves profit, return and expense coverage null. An
illustration assumes both prices are available. It cannot predict an
opening, verify future liquidity, account for intervening stops or actions,
or authorize a trade. It leaves rankings and simulated outcomes unchanged.

## Interpret the outputs

- The independent entry uses the largest whole-lot quantity affordable with
  purchase charges and the prior volume limit. Shared capital also reserves
  the potential stop loss, including both purchase and sale charges. It fixes
  quantity before the open.
- Sales use actual simulated exit value, including stop gaps and slippage.
  Sale charges above gross proceeds require extra funding. The model leaves
  that outcome unresolved with `charges_exceed_proceeds`.
- The fractional benchmark starts each window with `benchmark_gross_notional`
  equal to 10% of initial capital. Entry outlay adds purchase charges to that
  amount. Net proceeds deduct sale charges from the slipped exit value.
  Negative proceeds leave the benchmark return unknown.
- Check `charge_multiplier` and `charges` in each scenario. In an evaluated
  economic snapshot, inspect `buy_charges` and `sell_charges` for the line
  amounts and totals. A different profile invalidates the saved decision.

This is a constant, user-supplied assumption for one research period.
Separate periods with different tariffs and check the effective dates and
rounding rules against your own records. The model cannot validate billing
evidence or reproduce aggregation across positions, account tiers, grouped debits,
settlement adjustments, rebates or personal taxes. Treat comparisons as
hypothetical when those differences matter.
