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
| `session_volume` | Optional cumulative share count for this listing at `print_at`. Supply a whole number from 0 through 10¹⁵. Omit or use `null` if unknown. |

To audit the original selection too, include both `study_id` and
`decisions`. Follow the [forecast link rules](sales.md#trace-a-purchase-to-the-original-forecast)
and supply the corresponding `--book`, `--study-id` and selector.
Without those fields the reviewer makes no inference about the original pick.

## Check purchase approvals

An approval alone leaves the purchase pending. A partial fill still leaves
exposure to reconcile. Neither supplies a completed sale or a confirmed
opening refusal. Keep the original records separate so that a later
execution can resolve the decision.

In historical comparisons, a confirmed refusal earns zero cash for that
order. A pending order has no measured result. StockLab checks both cost
cases before using their outcomes. It rejects contradictory order states,
including those attached to a split or dividend on the opening date.
An adjustment on a refused opening must show zero shares and no credit.

Version 3 optionally checks whether the saved approval history agrees
with each simulated purchase. This historical consistency check cannot
verify a fill or grant trading authority. Omit `purchase_checks` to keep
the original review. This top-level array accepts up to 20,000 records.
When supplied, it requires one visible record per lot, including open lots.

Try adding `"purchase_checks": []` to a copy of the fictional UK book
and repeat `review-sales` on that copy. All five lots become
`unavailable` with reason `purchase_missing`. Both win rates are
`null` because neither outcome has a graded sale.

| Fields in each purchase check | What to record |
| --- | --- |
| `lot_id`, `entry_id`, `ticker`, `issuer` | The lot ID, its entry fill ID and the exact listing and issuer. Keep each purchase distinct. Reusing a proposal ID or submitting competing entry records makes the evidence ambiguous. |
| `received_at`, `quantity` | The same instant as `entry.received_at` and the original whole shares in `entry.quantity`, before any split. |
| `entry_history` | The [retained history](portfolio_risk.md#review-retained-entry-decisions) with `proposal_id`, `recovered_at`, `last_consumed_at`, `steps` and `decisions`. Supply only evidence available by `entry.filled_at`. |
| `approval_id` | The ID of the latest accepted approval for this proposal by the fill time. Both lists must contain matching copies. An accepted release closes the proposal even if another approval follows. |
| `session_volume` | Cumulative shares traded in this listing at purchase. Use a whole number from 0 through 10¹⁵ or `null` if unknown and no earlier approval or shortage requires a reading. |

Match all proposal records across the two lists. Give each approval
a distinct `observed_at`. The purchase must follow the last consumed
quote. Manual approvals omit `approval_quote`. For an automatic approval, save
its `event_at`, `received_at` and `session_volume` together in
[`approval_quote`](portfolio_risk.md#check-session-volume-after-an-approval)
on both copies. The quote must have arrived by the approval time.

Each reported total at approval or purchase must cover earlier buys
and sales of this listing in the session plus the proposed shares.
After buying 40 and selling 10, a new 20-share purchase requires at
least 70 shares of volume. The check includes simultaneous fills and
disputed lots in the supplied history.

The [sizing review](portfolio_risk.md#check-session-volume-after-an-approval)
checks the current quotes against the session's matched approval readings.
When a prior refusal recorded a shortage, preserve it in both parts
of the purchase's entry history. `purchase_volume.shortage_floor`
shows the highest reported count in a confirmed refusal for the same
listing and session. The combined `floor` also accounts for trusted earlier
readings. An earlier verified purchase can carry that requirement
forward once its receipt is available. A later receipt cannot change
an earlier decision. A standalone refusal needs its original history.

This historical check also tests **each replacement
automatic approval** against the highest earlier reading. A missing
or lower total at any replacement leaves the purchase disputed even
if volume recovers by the fill. For example, approval readings of
120 and 119 followed by a purchase reading of 130 still fail.
A manual approval supplies no reading and cannot erase a prior one.
The purchase itself must meet the highest earlier approved total.

For a replacement after cancellation, retain both copies of the old
approval and its closure in the new purchase history. The check applies
the old quote only once both decisions were visible. A cancellation
after the replacement approval can therefore raise the purchase minimum
without changing the earlier approval check. The same rule applies
after release, expiry, rejection or supersession. The trade must belong
to the same ticker, issuer and session. The original approval ID cannot
authorize a replacement purchase.

StockLab checks each reported count against the original issuer's raw
volume for that session. A later ticker reassignment cannot erase an
earlier volume dispute. Corrections apply from the review that can
first see them. An automatic approval must fall within that listing's
dates. Its earlier session can lack a daily bar, but a visible withdrawal
or unresolved conflict withholds the volume check. A valid replacement
can restore a withdrawn bar. A disputed history remains unresolved.

For the same ticker, issuer and exchange session, a reported total must
also cover earlier verified purchase and sale readings. If a checked purchase
recorded 120 shares, selling that lot and buying again at 100 leaves the
new purchase disputed even if all fills together used only six shares.
An unchanged reading of 120 passes this comparison.

Only a strictly earlier fill can set this minimum. Its matching purchase
check or completed sale must have arrived by the new approval's quote
event or the new fill time, whichever is being checked. The order of
lots, sales and checks in the file has no effect. You can still record
`null` when only another lot has supplied a reading. Missing readings
neither establish nor reset the minimum.

Read `reasons` and `details[].reason` for the cause. A failed check
withholds both price and economic results before the review applies
corporate actions to that lot.

| Reason | What failed |
| --- | --- |
| `purchase_missing` | No purchase record was visible by the cutoff. |
| `purchase_ambiguous` | Competing records or reused approvals prevent a unique match. |
| `purchase_volume` | Volume was too low, exceeded a visible session bar or a required reading was missing. |
| `purchase_unverified` | The purchase details conflict or the approval history cannot support the fill. |

When the records match, `details[].purchase_volume` shows the first
disputed approval or the final purchase. Compare `reported` with both
`required` and `floor`. A reading of 99 covers two shares but still
falls below an earlier total of 100. A `null` floor means no earlier
reading established a minimum for that session.

### Check a cumulative reading at sale

Use `executions[].session_volume` only when the source separately
reported the session total at the sale print. For example, a two-share
sale might have a print size of 10 and a session total of 120. Record
`"volume": 10, "session_volume": 120`. Keep the original receipt times.
The reviewer never substitutes a print size, a daily total or the sum
of simulated fills for a missing cumulative reading.

Even without `purchase_checks`, a reported sale total must cover the
print size and all visible shares bought or sold through that instant,
including simultaneous fills. It must meet the earlier verified minimum
and stay within the raw daily volume. A contradiction withholds both
grades with reason `sale_volume`. Compare `required`, `reported` and
`floor` in `details[].sale_volume` for numeric readings. A faulty print
size still has reason `execution_volume`.

The sale can raise the minimum for later readings only after the final
exit receipt arrives and the sale passes review, including any supplied
purchase and forecast checks. A disputed or incomplete sale cannot
raise the minimum or erase an earlier verified purchase reading.

### A holding check found too few shares

If the stock traded too few shares while a simulated lot was open,
you can retain that check in the optional format 3 array
`holding_shortages`. A check records a volume constraint only. It
cannot price the holding, change a stop or credit sale proceeds.

For example, a fictional account bought six shares today. With no
other fills it needs twelve cumulative shares to sell all six. If a
check finds eleven, preserve these fields together.

```json
{
  "id": "check-1",
  "lot_id": "lot-7",
  "entry_id": "buy-7",
  "ticker": "XNAS:DEMO",
  "issuer": "DEMO",
  "opened_at": "2025-12-10T15:00:01Z",
  "event_at": "2025-12-10T15:25:00Z",
  "received_at": "2025-12-10T15:25:03Z",
  "quantity": 6,
  "session_volume": 11
}
```

Use the exact opening receipt time for `opened_at`. The exchange trade
`event_at` must fall in a confirmed session, at or after opening and
no later than `received_at`. If restored, include `recovered_at` at
or after receipt. Reviews exclude checks unavailable at the cutoff or
when the sale was recorded. An exchange trade can precede the receipt
of a delayed check, but a sale must use a strictly newer trade than
the check itself. Reusing the same trade gives `holding_clock`.

Supply the quantity held that day, including any effective splits.
The reported session total must be a nonnegative whole count below
the shares filled through the trade plus the holding. A mismatched
opening, repeated check identifier or exchange event within the lot,
or unsupported count gives `holding_unverified`.

For a sale on the same local trading date, supply a fresh cumulative
total on the execution. A missing count gives `sale_volume` and
withholds both grades, even when the print size is known. The extra
requirement expires with the session and stays with this lot.

Compare `chain.holding_shortages` with `chain.unmatched_shortages`
to count visible checks and those without a visible lot. On matched
checks, inspect `details[].holding_volume` for `checks`,
`sale_session_checks`, `last_reported` and `last_required`. The last
two fields refer to the latest exchange event. An omitted history
cannot establish that a holding was monitored.

### Trace a release across receipts

Use the fictional UK market from the first example. This second book
adds purchase approvals to the same five lots.

```sh
stocklab demo --market uk --format sale-approvals --output approvals.json
stocklab review-sales --evidence market.json --as-of 2025-12-31 --paper-sales approvals.json
```

The apparent winner has two matching approval records. A minute before
the purchase, the proposal was released. The open lot's receipt retained
that release. StockLab follows the proposal ID across the visible book.

```mermaid
flowchart LR
    A[Approval] --> B[Release before purchase]
    B --> C[Reported purchase]
    D[Open lot receipt] -->|Retains the release| B
    C --> E[Withhold price and profit grades]
    D --> F[Open lot stays open]
```

| Fictional book | Graded sales | Net wins | Flat | Net losses | Unavailable | Open |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `sale-chain` | 3 | 1 | 1 | 1 | 1 | 1 |
| `sale-approvals` | 2 | 0 | 1 | 1 | 2 | 1 |

Look for `purchase_unverified` and read `details[].purchase_conflict`.
The counts in `chain.purchase_conflicts` appear when conflicts exist,
including with `--sales-limit 0`.

- `proposal_closed` means that either list records an accepted rejection,
  cancellation, release, expiry, supersession or prior fill by purchase
  time. A later approval cannot reopen that proposal.
- `decision_mismatch` means that a retained decision about the proposal
  disagrees with its history or the history omits a relevant record.
  Another receipt cannot supply a missing approval.

Only receipts visible by the review cutoff contribute evidence. An
event in a different receipt observed after the purchase cannot cancel
it retroactively. An unsuccessful attempt with a separate ID leaves
the proposal open. The example demonstrates record consistency and
provides no evidence of stock-picking accuracy.

## Follow the clocks

Supply timestamps with seconds and a UTC offset. Equivalent instants
match across offsets. For lot, position and execution timestamps,
digits after six fractional places must be zero.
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
After a partial restore, a surviving execution may name a position
whose lot ID changed. Every visible copy of that position can link
back through its lot or entry ID, or the same ticker and exact entry
or opening receipt time. Matching instants with different UTC offsets
count as equal. This evidence can dispute an open lot. A complete
sale still needs its own verified exit.
`chain.conflicted_open_lots` counts these and any open lots with failed
purchase checks separately from checked sales.
A later exit receipt can resolve the conflict only from its receipt time.
Inspect `chain.reasons` for failed checks even if a decision also failed.
An internally matched chain still needs the standard issuer, volume,
action and optional purchase and decision checks. Read `states`, `decisions`,
`price.completed` and `economic.completed` separately.

Daily bars can contradict a receipt but cannot prove an intraday print,
independent custody or complete reporting. The review cannot authorize
trades, establish forecast accuracy, train a model or promote a strategy.
