# Cross-check two local quote reports

A recently received price can be an old trade. Stock Pick Lab checks
exchange events, local receipts and report times separately. The result
is a diagnostic at a recorded instant. It never replaces daily prices,
ranks stocks or authorizes an order.

In the development checkout, the entire quote window must stay on one
exchange-local session date. A clock rollback near midnight can briefly
return to the previous date even if both endpoints show today's date.
StockLab rejects that window. An ordinary crossing of UTC midnight is
valid when the local trading date stays the same.

## Try a price discrepancy

After [installing the CLI](../README.md#try-a-fictional-market), run
this example in a new directory. Switch both commands to `us`, `japan`
or `india` to try another fictional exchange.

```sh
stock-pick-lab demo --format evidence --market uk --output example.evidence.json
stock-pick-lab demo --format quotes --market uk --output example.quotes.json
stock-pick-lab review-quotes --evidence example.evidence.json --as-of 2025-12-31 --quotes example.quotes.json --max-gap-pct 2
stock-pick-lab analyze --evidence example.evidence.json --as-of 2025-12-31 --quotes example.quotes.json --ticker XLON:SPL_WAVE
```

In this example `XLON:ALPHA` is exactly at the 2% threshold.
`XLON:SPL_WAVE` differs by 2.4%. The second source has only a receipt
clock for that listing. Its underlying price age remains unknown.

The default threshold is 2%. For each pair the check compares
`100 × abs(secondary − primary) / primary` with the exact threshold before
rounding for display. A larger gap gives `discrepancy`. Equality gives
`within_tolerance`. An unreliable match gives `withheld` and hides both
prices. The overall status prioritizes withheld rows. Check `counts` and
the individual reasons for the rest of the report.

## Supply your own observations

Use the generated quotes file as a format example. Keep local inputs
private. The quote report has a 4 MiB limit. Use JSON numbers for prices
in the raw quote units declared by your [dated evidence](evidence.md).

| Field | Required content |
| --- | --- |
| `format`, `synthetic` | Integer 1 and a boolean marking invented data |
| `session`, `compared_at` | Selected exchange date and the instant both reports were available, no later than the evidence cutoff or current time |
| `listings` | One to 10,000 unique requests, each containing a qualified `ticker`, its `issuer` and optional paper `protection` |
| `primary`, `secondary` | Reports containing distinct `source_id` values, matching `exchange`, `currency`, `unit_scale` and `calendar_id`, a `reported_at` timestamp and a `quotes` list |
| Each quote | `ticker`, `issuer`, `price`, `received_at` and `event_at`. Only the secondary event may be omitted. |

Both reports must be at most 15 minutes old at comparison time. The
exchange event and receipt must be at most 90 seconds old whenever
supplied. Times must follow event, receipt, report and comparison order.
Use explicit UTC offsets and exact microsecond timestamps. Events must
fall within the supplied trading session. A receipt cannot precede the
open. A receipt just after the closing print is possible.

Each report may contain up to 10,000 quotes. The listing must match
exactly once across each full report. Even a duplicate with a different
issuer or an expired timestamp prevents comparison. Check the calendar,
venue, quote scale and identity that were known at the comparison time.
A malformed report or incompatible venue metadata stops the review.

## Recheck the daily prices behind a shortlist

Two fresh quotes can agree even when a correction has changed the daily
history behind a pick. To check the earlier prices, add a `selection`
object to a requested listing. In the UK demo above, retrieve the original
decision using the previous session.

This example reads the input ID from that decision and writes a separate
copy of the UK quote file. Keep the original input ID with a real decision.

```python
import json
import subprocess

def check(command, day, *args):
    return json.loads(subprocess.check_output(
        ["stocklab", command, "--evidence", "example.evidence.json", "--as-of", day, *args]))

original = check("analyze", "2025-12-30", "--selector", "full", "--ticker", "XLON:ALPHA")
with open("example.quotes.json", encoding="utf-8") as source:
    pair = json.load(source)
pair["listings"][0]["selection"] = {
    "signal_date": "2025-12-30", "input_id": original["context"]["input_id"],
    "admitted_at": "2025-12-31T16:00:00Z", "published_at": "2025-12-31T16:15:00Z",
}
with open("checked.quotes.json", "x", encoding="utf-8") as out:
    json.dump(pair, out)
report = check("review-quotes", "2025-12-31", "--quotes", "checked.quotes.json")
print(report["rows"][0]["selection"])
```

In `rows[0].selection`, expect `direct` and
`unchanged`. The four checks each show 253 distinct receipts and the same
digest. An older signal gives `carried` and keeps its own original window.

- `signal_date` is an earlier scheduled close. Preserve the ID from that
  session's standard decision. A changed snapshot gives `snapshot_mismatch`,
  even if a rewritten receipt leaves the price count unchanged.
- `admitted_at` records when the name joined the list. `published_at`
  records when the list became available. Use the actual times in order,
  starting at or after the decision. Both quote events must be at or after
  publication. A missing second event time withholds the check.
- `checks` covers the decision, admission, publication and comparison
  clocks. Each uses only receipts visible by that instant, over the 253
  sessions ending on the signal date. Exact repeat deliveries keep the
  first receipt. A valid sequence of revisions available at the decision
  uses the last revision and retains all versions in the digest.
- `first_changed` identifies the first later check with a different
  price history. A new revision, withdrawal, missing day, conflicting
  price or disputed issuer gives `withheld`. Later daily bars outside the
  frozen window cannot repair it. Preserve the archived decision and
  review a new one separately.

The original snapshot covers the whole dated input. Subsequent price
checks cover only the requested listing in that window. The check cannot
prove that the stock was selected or authorize a purchase. The quote
comparison and protection on any existing holding remain independent.

## Audit protection on an existing paper holding

Use `review-quotes` to compare a prior daily trend exit with the two
prints available at `compared_at`. This optional check describes one
observation. It cannot establish an earlier price crossing, verify a
holding or simulate a sale. It has no entry deadline and never changes
the ranking, a paper ledger or a backtest.

Add a `protection` object to the corresponding item in `listings` only.
Keep the two source reports unchanged. Each protection object requires
the first six fields. Add the seventh when you have retained refusal records.

| Field | What to record |
| --- | --- |
| `signal_date` | Exchange date of the immediately preceding session on the supplied calendar. |
| `input_id` | The original 64-character `context.input_id` from that session's dated analysis at its standard decision. Preserve the saved value across data revisions. |
| `observed_at` | When the levels and any pending trigger were recorded, at or after the prior decision and strictly before the quote session opened. |
| `stop`, `target` | Positive JSON numbers in the prior session's raw quote units. The stop must be lower than the target. |
| `pending` | `null`, `"stop"` or `"target"`. A carried trigger is a supplied claim. |
| `exit_history` | Optional [retained refusal evidence](#review-a-restored-paper-exit) for the same open lot. |

Read `rows[].protection` separately from the ordinary source comparison.
For example, two prices of 104 and 105 with a target of 105 can satisfy
the gap tolerance while disagreeing about a target crossing.

1. A supplied pending trigger retains priority and status `pending`,
   even when the quotes become unusable. If you supply refusal evidence,
   it must support that pending trigger. This records no new observation.
2. New observations require a unique eligible issuer, two fresh event
   times, matching trigger classifications within tolerance and an
   action inventory reviewed by comparison time. A receipt alone cannot
   support a trigger. Both prices at or below the stop or both at or
   above the target give status `observed` with that trigger.
3. Otherwise the [full daily rule](method.md) uses 253 completed sessions
   through the prior decision. An exit means the close fell below its
   50-session average or that average was below the 200-session average.
   The prior session needs an explicit calendar review current at both
   decisions. Expiry at the exact comparison instant prevents a trend
   observation. A changed reference, intervening correction, new
   corporate action or missing history also withholds the trend. A
   valid fresh stop or target still takes priority.

A known negative exit test with neither level reached gives `clear`.
Missing support gives `withheld` when no higher priority trigger exists.
Inspect `quote_reason`, `level_reason`, `trend_reason` and the nullable
`trend_exit`. A missing trend value cannot establish a negative result.

An overnight split divides both levels by the exact share ratio.
A cash dividend reduces both by its amount in quote units only if
settlement and any settlement review are visible by comparison time.
The amount must be smaller than the stop. Either action must match
the issuer and be known before the open. The resulting `effective_stop`
and `effective_target` are exact fractions as strings, such as `95/3`
after a three-for-one split. Unsupported adjustments withhold new
triggers. This price check computes no fees, cash income or returns.

## Review a restored paper exit

If a paper sale was refused, the quote or a later retry can survive a lost
decision record. Include the surviving records under `protection.exit_history`.
This synthetic example has one retained step and no matching decision.

```json
{
  "lot_id": "lot1", "proposal_id": "pick1", "opened_at": "2025-01-06T18:46:40Z",
  "steps": [
    {
      "id": "s1", "lot_id": "lot1", "proposal_id": "pick1",
      "ticker": "XNAS:007.A", "issuer": "CITY", "opened_at": "2025-01-06T18:46:40Z",
      "event_at": "2025-01-06T20:58:00Z", "received_at": "2025-01-06T20:58:01Z",
      "decided_at": null, "trigger": "stop", "reason": "volume"
    }
  ],
  "decisions": []
}
```

Use one to 2,000 combined records. Keep each array in time order, with
distinct attempt IDs within each array. Every record must identify the
declared lot and proposal, opening instant and requested listing. Use
`stop` or `target` for the trigger. Each completed refusal in `decisions`
has the step fields plus `"status": "refused"`. Supply the original
records. Copying a surviving step into a missing decision would fabricate
evidence.

Each event must follow the opening and the preceding attempt's last known
clock. Record its receipt at or after the event and its decision at or
after receipt, through the comparison time. Only a `volume` step may
have a null decision time. A `price_limit` retry always needs its decision
time. Equivalent offsets compare as the same instant. Fractional seconds
retain their precision up to a total timestamp length of 64 characters.

Inspect `rows[].protection.exit_history` in the result.

- A pending marker is supported only if every step and refusal agrees,
  including the clocks and trigger. Missing records or a missing marker
  keep the exit unresolved. A rebound cannot explain the original refusal.
- Both exchange events must follow `last_consumed_at`, the latest retained
  clock. If either repeats or predates it, `replayed_quote` is true. A
  fresh pair can still show a new stop or target breach after a missing
  decision. No retained step supplies a price, return or inferred fill.
- `same_session_volume_required` preserves a volume refusal for the
  current session. Quote reports do not establish executable volume or
  an available price limit. Recover the original records before relying
  on the lot. A fully missing history cannot be detected from later prices.

## Connect the check to an agent

Add `--quotes example.quotes.json` to `serve` with the same evidence
and date. The server reads the file once at startup. Ask the agent to
check `data_health` for the summary and `analyze_stock` or `pick_stocks`
for `quote_observation` on a matching issuer. A null observation means
the requested listing has no exact pair in this comparison. Use
`review-quotes` for all supplied rows and reasons.

Python callers must use the same evidence snapshot. The attachment
checks the session, decision cutoff, exchange, currency, price scale and
input identifier, which includes the dated calendar.

Report the comparison timestamp, age limits and any missing event time.
These observations are historical. Source labels alone cannot establish
that the feeds are independent.

If later prices agree after a conflict, retain the original observations
and their receipt times. Run the check again with the new evidence and
compare input IDs and the first changed session. A later agreement can
restore a current comparison. It cannot establish what caused the earlier
discrepancy, reopen a halted account or prove delivery of bonus shares.
See [the bonus replay](slot_study.md#when-the-share-count-changes).
