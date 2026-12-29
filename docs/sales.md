# Review simulated sales after fees

Use `review-sales` to check whether a higher sale price translated into
a profit. Supply a local [evidence file](evidence.md) and a separate JSON
file of simulated long positions. Each lot has one purchase and at most
one sale of the whole holding. The review reads the files without changing
them. It cannot place orders or verify that a fill actually occurred.

In the development checkout, even a position without a visible exit
needs valid corporate-action evidence for the purchase session. Missing
or stale coverage can produce `actions_unknown`. An unsupported purchase-day
bonus produces `unsupported_action`. A later notice stays outside an
earlier cutoff. For the separate historical simulator, see how StockLab
[checks adjusted stops and targets](horizons.md#when-displayed-prices-tie).

## Try the UK example

Run these commands in a new directory.

```sh
stock-pick-lab demo --market uk --format evidence --output market.json
stock-pick-lab demo --market uk --format sales --output lots.json
stock-pick-lab review-sales --evidence market.json --as-of 2025-12-31 --paper-sales lots.json
```

The fictional book contains four visible lots. One remains open. All three
closed lots sold at higher prices. After the recorded fees, one made money,
one broke even and one lost money. Compare `states`, `price` and `economic`
before looking at individual rows in `details`.

Use `--sales-limit 0` for totals only. By default, the review shows the
20 most recent lots by visible receipt time. You can request up to 100.
The limit leaves the totals and `review_id` unchanged.

## Describe one lot

Save this smaller example as `one.json` alongside the UK demo evidence.
Use the same review command with `--paper-sales one.json`.

```json
{
  "format": 1,
  "kind": "paper_sales",
  "synthetic": true,
  "source_id": "demo-uk-v1",
  "calendar_id": "fictional-weekdays-v1",
  "exchange": "XLON",
  "currency": "GBP",
  "unit_scale": 0.01,
  "lots": [
    {
      "id": "lot-1",
      "ticker": "XLON:ALPHA",
      "issuer": "demo-uk-ALPHA",
      "entry": {
        "id": "fill-1",
        "filled_at": "2025-12-29T10:00:00+00:00",
        "received_at": "2025-12-29T10:01:00+00:00",
        "price": "270.00",
        "fee": "0.10",
        "quantity": 100
      },
      "exit": {
        "id": "fill-2",
        "filled_at": "2025-12-30T15:00:00+00:00",
        "received_at": "2025-12-30T15:01:00+00:00",
        "price": "270.30",
        "fee": "0.20",
        "quantity": 100,
        "reported_price_pnl": "0"
      }
    }
  ]
}
```

Here prices are in pence and fees are in pounds. Multiply each price by
its share count and `unit_scale` once. The purchase cost GBP 270.00 before
fees and the sale brought in GBP 270.30. The two fees used up the entire
GBP 0.30 gain. Expect `price_rise` to be true, `price.net_pnl` to be
`"0"` and `price.result` to be `"breakeven"`.

Repeat the check with `--as-of 2025-12-29`. Only the entry receipt is
visible then, so the lot is open and both win rates are `null`.

### Prepare your own simulated receipts

- Match the source, calendar, exchange, currency and numeric quote scale to
  the evidence. Keep each venue in a separate file. Mark fictional records
  with `"synthetic": true`. Use distinct lot and fill IDs. Keep private account
  details out of these records.
- Match the full `EXCHANGE:SYMBOL` and issuer to the dated listing. Preserve
  leading zeros. Supply a positive integer share count in valid lot units,
  up to 2,147,483,647 shares per fill.
  Use `"exit": null` for an open position. A sale must dispose of the full
  quantity after any intervening splits. Partial sales and shorts are outside
  this format.
- Write `price` and `fee` as decimal strings with a leading digit, such as
  `"0.10"`. Supply the simulated price in quote units and the total charges
  for that fill in local currency. Prices must be positive and fees nonnegative. Both
  accept up to 60 decimal places and a maximum value of 10^18.
  Include any taxes in the fee. A fee of `"0"`
  declares zero charges. The review uses the recorded charges directly.
- Give each timestamp an explicit UTC offset. Place the fill inside the
  exchange session, with the exit strictly after entry. A receipt can arrive
  at or after its fill. The sale receipt must arrive no earlier than the
  purchase receipt. Use `--as-of` for the venue's decision date. An entry
  received later remains invisible. A visible purchase with an exit receipt
  still to come appears open.
- Check the raw daily price range, trading calendar and corporate action
  reviews. The review adds all visible purchases and sales of each listing
  on the same day and compares that share count with reported volume.
  A missing review, mismatched issuer, price outside the bar or incorrect
  sale quantity can leave the lot `unavailable`. Inspect `reason`.

Limit the book to 10,000 lots and 16,000,000 bytes. Use the fields shown
above. Malformed fields or duplicate identifiers can invalidate the file.

## Check a restored holding

When you have separate records of a decision to hold or an unsuccessful
exit, add an optional `holding_events` array to a [version 3 sales
book](sale_chain.md). Keep up to 20,000 records. A restored position
and an execution can agree on an old trade even though a later decision
already used the sale print.

Here is one fictional record using the UK purchase above.

```json
{
  "id": "hold-1",
  "lot_id": "lot-1",
  "entry_id": "fill-1",
  "ticker": "XLON:ALPHA",
  "issuer": "demo-uk-ALPHA",
  "opened_at": "2025-12-29T10:01:00+00:00",
  "kind": "hold",
  "event_at": "2025-12-30T14:59:59+00:00",
  "received_at": "2025-12-30T15:00:04+00:00",
  "price": "270.25",
  "quantity": 100
}
```

Use `hold` or `unfilled_exit` for `kind`. Match the purchase receipt
time in `opened_at`. Record the raw price in local quote units and
the shares held at that trade, including any effective split. For a
restored event, add `recovered_at` at or after receipt. The record must
be available by the review cutoff and by the final sale receipt.

The example uses a trade one second before the sale. Its receipt can
arrive after the sale print if it arrives by the execution receipt.
A sale at 14:59:59 would reuse that trade and lose both grades.
Each decision needs its own ID and a new trade after the opening
receipt. In receipt order the trades must advance across holds,
unfilled exits and recorded [volume shortages](sale_chain.md#a-holding-check-found-too-few-shares).
Break ties between simultaneous receipts by exchange time.

Check `chain.holding_events` and `chain.unmatched_holding_events` for
coverage. Details show counts by kind for matched records.
`holding_clock` flags a replayed trade or inconsistent timing.
`holding_mark` flags a conflicting price, quantity or mark time on the
same trade, or an open position's stale mark. `holding_unverified`
flags unsupported receipts. A separate hold cannot supply a missing
position, prove a sale or establish that the history is complete.

## Read a sale label

In each graded row, inspect `sale_labels`. Monetary amounts are exact
decimal strings. Use `result` for classification even if the displayed
percentage rounds to zero.

| Field | Meaning |
| --- | --- |
| `price_rise` | Sale value before charges exceeded the purchase value, using the share count on each side. |
| `gross_price_pnl` | Sale value less purchase value before fees and income. |
| `charges` | Total buy and sell charges in the local currency. |
| `price.net_pnl` | Gross price change less both charges. |
| `settled_income` | Confirmed distributions attributable to the holding, or `null` while settlement is unknown. |
| `economic.net_pnl` | Price profit or loss plus settled income. The entire `economic` label is `null` while income is pending. |

Both labels divide net profit by the purchase value plus buy charges to
calculate `net_return_pct`. Strictly positive amounts count as wins.
Breakeven sales count as completed sales. A purchase on the ex-date does
not receive that dividend. A previously held lot can have a price loss and
an economic win once the distribution has settled and any required review
is available.

For each summary, `completed + without_result` should equal `visible_lots`.
Compare the two `completed` counts before comparing `win_rate_pct`.
A `pending_income` lot can contribute to the price count alone. Open and
unavailable lots supply no realized return. A zero denominator leaves
the rate unavailable. Overlapping lots can make `wilson_95_pct` too narrow.
These receipts cannot establish selection accuracy, portfolio drawdown or
independent forward performance.

### Reconcile a previously reported amount

An exit can include `reported_price_pnl`, a signed decimal string for
price profit after fees, excluding distributions. The reviewer compares
its numeric value with the exact result. A match gives `reconciliation`
of `exact`. Omitting the field gives `not_supplied` on a graded lot.

For a single unchanged quantity, an older calculation can change the
sign or produce a false breakeven. The only accepted discrepancy must
reproduce this specific binary64 calculation in the order shown.

```text
((sell_price - buy_price) * quantity * unit_scale - buy_fee) - sell_fee
```

The recorded amount must equal the decimal rendering of that result and
its win, loss or breakeven classification must differ from the exact one.
The reviewer marks this case `legacy_binary64` and keeps the exact label.
It applies no tolerance. A conflicting claim leaves the lot ungraded with
`price_pnl_conflict`. Reconcile each order separately.

## Trace a purchase to the original forecast

Ask “Which simulated purchases came from a recorded rise call? Which
sales did you leave out of the profit calculation, and why?” A version 2
book connects simulated fills to a [forecast study](forecasts.md). The
study fixes what was selected before the next session opened. Supply
the original forecast book, its independently saved study ID and the
same selector and turnover floor.

Run this example in a new directory after installation.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--market", "japan", "--format", "forecast-sales", "--output", "linked")
args = ["--evidence", demo["evidence"], "--selector", demo["selector"],
        "--book", demo["book"], "--study-id", demo["study_id"]]
report = lab("review-sales", *args, "--as-of", demo["as_of"], "--paper-sales", demo["paper_sales"])
print(report["decisions"])
for row in report["details"]:
    print(row["ticker"], row["status"], row["reason"], row["forecast"])
first = lab("pick-stocks", *args, "--as-of", "2025-12-17", "--call-filter", "called")
print([item["ticker"] for item in first["matches"]])
```

The four fictional lots give one closed result and one open position.
A decision that took 301 seconds and two conflicting receipts leave
the other two lots unavailable. Both remain in the counts. Neither
contributes a profit, loss or quantity estimate. The simulated exits
are independent of the model's five-session evaluation.

To use your own book, keep the lot and fill fields from version 1. Set
`format` to the integer `2` and add `study_id` and a `decisions` array at
the top level. The generated `linked/demo.sales.json` shows the full shape.
Each decision requires the following fields.

| Fields | Checks |
| --- | --- |
| `lot_id`, `entry_id` | Exactly one visible receipt for both the lot and its entry fill. |
| `ticker`, `issuer`, `quantity` | Match the original listing and simulated purchase. Quantity is an integer. |
| `signal_date`, `reservation_id` | Match the preceding venue session and its saved reservation. The ticker must be in that session's original rise calls. Each call can support only one lot. |
| `requested_at`, `decided_at` | Request at or after forecast completion. Decide within zero to 300 seconds, inclusive. |
| `accepted`, `received_at` | Require the JSON boolean `true` and a receipt at or after the decision, strictly before the entry session opens. |
| `expires_at` | The simulated purchase must occur strictly before expiry. |

Give exact zoned clocks with seconds. Extra fractional digits beyond
microseconds must be zero. Invalid receipt dates prevent reliable
inventory checks. A receipt received after the review cutoff stays
outside the review, including duplicate detection. Preserve the actual
recording times. Local consistency cannot establish independent custody.

Check `decisions` before interpreting a result.

- `recorded_calls` counts the original rise calls whose next session
  has elapsed. It equals `linked_lots + calls_without_lot`. An open
  purchase can have a valid link. `missing_signals` counts scheduled
  dates without records, so the number of calls on them is unknown.
- `linked_lots + disputed_lots` equals `visible_lots`. Inspect each
  disputed lot's reason. `unmatched_receipts` counts visible decisions
  whose lot and entry IDs match no visible purchase.
- Look up the original rank, probability and reservation under
  `details[].forecast`. The optional sale and profit estimates apply to
  the original model policy. An arbitrary simulated exit cannot grade them.

Version 1 reviews have `decisions` set to null. Use them without
`--book` on the CLI. A server can load an unrelated version 1 sales
file alongside a forecast book, with no link inferred.

## Compare with historical research

Completed [five-session simulations](economics.md) and
[15- or 90-session replays](horizons.md) use the same distinction between
price and economic results. Their simulated fills already reflect the
policy's slippage and [charges](charges.md). Read `sale_labels.price`
to isolate the sale after expenses and `sale_labels.economic` to include
settled distributions. A higher sale price alone says nothing about whether
either outcome was profitable. A simulated exit remains subject to its own
policy's evidence and settlement requirements.

## Ask an agent

After [installing the MCP extra](agents.md), configure the local stdio
server with the same inputs.

```sh
stock-pick-lab serve --evidence market.json --as-of 2025-12-31 --paper-sales lots.json
```

Call `review_sales()` without arguments. The server fixes the book and
cutoff at startup. Restart it to change the inputs. A useful prompt is
“Which lots rose in price but failed to earn a profit after fees? Show the
two completed counts and explain any pending income or unresolved lots.”
