# Check the holding behind a simulated sale

Use a version 3 [paper sales book](sales.md) when you have separate
records of the holding, the simulated execution and the final exit.
The reviewer checks that all three describe the same transaction.
It keeps disputed sales in the counts and withholds their results.

## Try the fictional ledger

Run these commands in an empty directory.

```sh
stock-pick-lab demo --market uk --format evidence --output market.json
stock-pick-lab demo --market uk --format sale-chain --output chain.json
stock-pick-lab review-sales --evidence market.json --as-of 2025-12-31 --paper-sales chain.json
```

The demo has five lots. One remains open and one reports an incorrect
return. Of the three matched sales, one gained money, one broke even
and one lost money after fees. The profitable execution omits its
optional volume. Try the same commands with `us`, `japan` or `india`
for both demo files. Keep the generated files fictional.

## Prepare a book

Start with the [lot and fill fields](sales.md#describe-one-lot).
Set `format` to the integer `3`. Add two arrays, `positions` and
`executions`, each with at most 20,000 receipts. Keep one venue, source,
calendar, currency and quote scale per file. Use local raw prices and
integer share counts. Preserve issuer IDs and leading zeros in full
`EXCHANGE:SYMBOL` tickers. Each lot represents one purchase and at most
one sale of the entire holding.

An open lot has `exit` set to `null`. For each closed lot, add
`execution_id`, `reported_price_pnl` and `reported_price_return_pct`
to its exit. The execution ID must identify exactly one visible
execution. Use decimal strings for prices, fees, profit and return.
Use only the field names shown here. Keep the original recording times
and independent receipts. Reconstructing a holding from the sale would
remove the independent check.

Both receipt types require the following fields.

| Fields | Meaning |
| --- | --- |
| `id`, `lot_id`, `entry_id` | Unique receipt ID within the array, lot ID and purchase fill ID. |
| `ticker`, `issuer` | Listing and issuer on the lot. |
| `opened_at` | Purchase receipt time, when the holding was recorded. |
| `quantity` | Shares at the prior exchange event for a position, shares sold for an execution. |
| `received_at` | When this separate receipt became available. |

Complete each **position** with these fields.

| Fields | Meaning |
| --- | --- |
| `entry_at`, `entry_price`, `entry_quantity`, `entry_fee` | Original purchase fill time, raw price, shares and local fee. |
| `bar_at`, `mark_price` | Last exchange event supporting the holding before the sale and its raw price. |
| `marked_at` | When the holding was marked using that event. |

Complete each **execution** with these fields.

| Fields | Meaning |
| --- | --- |
| `position_id`, `exit_id` | Position receipt ID and sale fill ID. |
| `previous_event_at` | Same instant as the position's `bar_at`. |
| `print_at`, `price`, `fee` | Sale fill time, raw price and local fee. |
| `volume` | Optional integer volume at that print, at least the quantity sold and at most the day's volume. Omit entirely if unknown. |

To audit the original selection too, include both `study_id` and
`decisions`. Follow the [forecast link rules](sales.md#trace-a-purchase-to-the-original-forecast)
and supply the corresponding `--book`, `--study-id` and selector.
Without those fields the reviewer makes no inference about the original pick.

## Follow the clocks

Supply timestamps with seconds and a UTC offset. Equivalent instants
match across offsets. Digits after six fractional places must be zero.
Only receipts visible by the [evidence cutoff](evidence.md) enter the
counts, conflict checks and review identity. Invalid receipt timestamps
prevent the review from determining visibility and cause an error.

- The previous exchange event must be at or after the purchase print
  and strictly before the sale print. The holding must have opened by
  the sale print. If the previous event is the purchase itself, its
  mark price must equal the purchase price.
- The mark must be at or after both the opening receipt and the previous
  event. The position receipt follows or coincides with the mark.
  A quiet holding can be recorded after the sale print if that earlier
  exchange event still supports it.
- The execution receipt must be at or after the sale print and the
  position receipt, and at or before the final exit receipt.
- Reusing an opening, execution, sale print or receipt makes the affected
  sales ambiguous. Separate lots on the same ticker need distinct
  purchase times, opening receipt times and sale prints.

Every purchase, mark and sale must fall inside a reviewed session with
a traded raw bar. Each price must lie in its daily range. At the exact
open or close it must equal that boundary price. Daily volume and lot
checks apply even when the execution omits volume. Splits change the
share count independently through the mark and then through the sale.
Unresolved actions and fractional shares prevent grading.

## Check the return

Multiply each price by its own share count and the venue's `unit_scale`.
Fees are already in local currency. Use these amounts before adding any
dividend.

```text
outlay = entry_price * entry_quantity * unit_scale + entry_fee
price_pnl = sale_price * sale_quantity * unit_scale - sale_fee - outlay
price_return_pct = 100 * price_pnl / outlay
```

Report the exact signed `price_pnl`. For `price_return_pct`, supply the
exact quotient or round it once to 18 significant digits with ties to
even. For example, a purchase of two shares at 100 plus a fee of 1 and a
sale at 101 with zero fee and unit scale 1 gives `"1"` and
`"0.497512437810945274"`. A rounded `"0.5"` conflicts with this claim.
Version 3 has no binary floating-point exception. A tiny negative amount
remains a loss. Settled income affects only the separate economic result.

## Interpret the counts

Read `chain.checked_sales` as the number of visible exits. It equals
`matched_sales + disputed_sales`. The two visible receipt counts include
unmatched claims. Unmatched positions lack a visible lot and entry pair.
Unmatched executions lack a visible lot, entry and exit combination.
If a visible execution points to a lot without a visible exit by lot ID,
entry ID, position ID or the same ticker and opening receipt time, the
lot is unavailable. Look for `execution_without_exit` in the lot reasons.
`chain.conflicted_open_lots` counts these separately from checked sales.
A later exit receipt can resolve the conflict only from its receipt time.
Inspect `chain.reasons` for failed checks even if a decision also failed.
An internally matched chain still needs the standard issuer, volume,
action and optional decision checks. Read `states`, `decisions`,
`price.completed` and `economic.completed` separately.

Daily bars can contradict a receipt but cannot prove an intraday print,
independent custody or complete reporting. The review cannot authorize
trades, establish forecast accuracy, train a model or promote a strategy.
