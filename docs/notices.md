# Compare two issuer notice timings

An announcement can arrive too late to change a screen and still affect an open position.
Use `review-notices` to test both possibilities on the same historical offers. This is a
local simulation. It does not change the selector or the saved forward archive.

## Try a fictional notice

Generate a [dated example](evidence.md) in a new directory.

```sh
stock-pick-lab demo --format evidence --market us --output us.evidence.json
```

Save the following JSON as `us.notices.json` in the same directory.

```json
{
  "format": 1,
  "exchange": "XNAS",
  "source_id": "demo-us-v1",
  "calendar_id": "fictional-weekdays-v1",
  "notices": [
    {
      "id": "demo-review",
      "ticker": "XNAS:ALPHA",
      "issuer": "demo-us-ALPHA",
      "published_at": "2025-04-18T15:00:00-04:00",
      "received_at": "2025-04-18T16:15:00-04:00",
      "through": "2025-04-24"
    }
  ]
}
```

```sh
stock-pick-lab review-notices --evidence us.evidence.json --notices us.notices.json --selector full --as-of 2025-12-31
```

The fictional calendar gives 39 windows and 57 original offers. The first review on
April 21 withdraws one offer. The second review on April 22 comes after entry, so
it triggers an exit at the next open. In both cases a separate thinly traded stock
later lacks a usable exit. The report leaves `ending_cash` and `net_difference` null.

## Supply an inventory

Match `exchange`, `source_id` and `calendar_id` to one evidence file. Use a unique
notice ID, an exact qualified ticker and its issuer. The interval must belong to
one unambiguous listing. Keep a dated copy of every relevant notice, including
those that had no effect. Preserve both timestamps with explicit UTC offsets.
Enter the last applicable local date as `through` using information available
when the notice was received. Choosing expiry dates or warnings after seeing
losses invalidates an independent test.

- The first and second review clocks use the first and second supplied sessions
  **after** the exchange-local publication date. A same-day release never counts.
- Each review waits until the notice and mapping are available at a valid close.
  A late receipt can push both reviews to the same close. No review applies after
  the inclusive end date. Future receipts stay outside the report.
- The input limit is 16 MB, 10,000 visible notices and one million applicable
  notice dates across both schedules. Supply at most 10,000 complete windows.
- Keep the notice list local. The report echoes visible event identifiers,
  timestamps and affected listings. The MCP server accepts no client file paths.

### When another review names a different issuer

At each review close, StockLab checks [sector records](evidence.md#update-a-sector-classification)
for the same ticker during the listing's dates. A completed review naming
another issuer suspends the warning, even if an earlier close accepted it.
A later matching review can restore the warning at a valid close through
its original end date. A tie between issuers leaves the dispute open.
The report keeps the original event and records the number of disputed
closes for each affected schedule in `schedule[].identity_conflicts`.
The dates in `first_close` and `second_close` reflect the first applicable
close for each schedule. Either can be null.

The conflict also prevents the account from relying on the sector for a
new position. Earlier decisions stay fixed. A disputed warning cannot
trigger a sale, and the original position retains its price history and
protective exits. These checks compare the identities in the supplied
files. They cannot authenticate a listing or its issuer.

## Read the comparison

Check `decision_coverage` before the account results. The simulation freezes up
to three offers per [five-session window](economics.md). No fourth stock can take
a withdrawn slot. Each account starts with the same capital. Reservations, fees,
drawdown limits and later cash balances are applied separately.

| Field | Interpretation |
| --- | --- |
| `control` | Original shared-cash account for the same cost assumption |
| `flagged_offers` | Offers under a warning at the signal, including those already blocked |
| `withdrawn` | Offers declined specifically because of the review, after sizing and admission checks |
| `retained_offers` | Other offers, including skips and unfilled openings |
| `exit_attempts` | Positions scheduled for sale at the next open, including unresolved exits |
| `first_review_effect` | First effective withdrawal or close that scheduled a sale |
| `completed_after_review` and `lost_coverage` | Whether the review gained or lost an observable account balance |
| `net_difference` | Reviewed ending cash minus control ending cash in local currency, only when both are known |
| `common_horizon` | Reviewed account versus control through the last five-session window end before either balance becomes unknown |
| `paired` | Date-block comparison of window returns for settled paths, subject to sample requirements |

Read `normal.first_close.common_horizon` to compare the first review with
its normal-cost control. Here `baseline` means the control and `alternative`
means the reviewed account. Repeat for the second review and doubled costs.
Each pair can have a different `last_common_end`. The top-level
`common_horizon` compares only the two controls under normal and doubled costs.

If a review avoids a later missing sale, the earlier comparison can still
describe how much cash each account had before the interruption. Check
`excluded_windows` and `first_unknown`. The [common endpoint](economics.md#compare-funded-accounts-through-the-same-date)
is known in hindsight. A partial result never supplies the missing
full-period `net_difference` or `paired` uncertainty.

An earlier stop or scheduled fifth close takes priority over a new end-of-day
review. A blocked exit stays unresolved. A review that avoids an unknown exit
cannot reveal what the original account earned. Check both `normal` and
`doubled`, the count of completed fills, the first halt and drawdown. Neither
a checksum nor a hypothetical schedule authenticates a receipt or verifies accuracy.
