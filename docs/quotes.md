# Cross-check two local quote reports

A recently received price can be an old trade. Stock Pick Lab checks
exchange events, local receipts and report times separately. The result
is a diagnostic at a recorded instant. It never replaces daily prices,
ranks stocks or authorizes an order.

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
| `listings` | One to 10,000 unique requests, each containing a qualified `ticker` and its `issuer` |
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
