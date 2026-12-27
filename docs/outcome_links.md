# Check whether strategies counted the same market move

Two simulated positions can earn separate returns while holding the same
issuer at the same time. StockLab keeps both returns and reports how many
completed positions have disjoint holding periods for each issuer.

## Try a synthetic example

Save the following as `example.json`. The second strategy received the first
position under a different ticker. A separate receipt supplies the issuer at
the same signal instant, expressed in another time zone.

```json
{
  "format": 1, "synthetic": true, "currency": "CAD", "issuer_scope": "DEMO",
  "as_of": "2025-04-15T21:00:00Z",
  "outcomes": [
    {
      "trade_id": "T1", "strategy": "slow", "ticker": "XTSE:AA", "issuer": null,
      "signal_at": "2025-04-10T20:00:00Z", "opened_at": "2025-04-11T13:30:00Z",
      "ended_at": "2025-04-15T15:00:00Z", "known_at": "2025-04-15T15:02:00Z",
      "net_minor": 240
    },
    {
      "trade_id": "T2", "strategy": "fast", "ticker": "XNAS:BB", "issuer": "CO17",
      "signal_at": "2025-04-11T20:00:00Z", "opened_at": "2025-04-14T13:30:00Z",
      "ended_at": "2025-04-14T17:30:00Z", "known_at": "2025-04-14T18:00:00Z",
      "net_minor": -135
    }
  ],
  "receipts": [
    {
      "trade_id": "T1", "strategy": "fast", "ticker": "XNAS:BB", "issuer": null,
      "signal_at": "2025-04-10T20:00:00Z", "opened_at": null,
      "trained_at": "2025-04-15T19:00:00Z"
    },
    {
      "trade_id": "R4", "strategy": "fast", "ticker": "XNAS:BB", "issuer": "CO17",
      "signal_at": "2025-04-10T16:00:00-04:00", "opened_at": null, "trained_at": null
    }
  ]
}
```

```sh
stocklab review-outcomes --input example.json
```

`overall` reports two completed positions, one win, one loss and 105 Canadian
cents after costs. Only one holding fits without overlap. Each strategy has
one such position in isolation. Adding the two strategy counts would overstate
the combined sample. The training receipt arrives after the first result was
known. Changing its `trained_at` to the first result's `known_at` fails review.

`training_uses` counts each combination of linked position, receiving
strategy and training instant once. Two partial receipts for that same
event still count as two records in `receipts`.

## Prepare your file

- Use the exact fields above, with one issuer identifier namespace and one
  reporting currency. Perform any currency conversion before export. Supply
  integer net amounts in the currency's minor units after all assumed costs.
  Use offset timestamps with seconds. Fractional seconds retain their full
  precision within the 64-character timestamp limit.
- Include each opened position once in `outcomes`. Signals must precede
  openings. An exit must follow the opening and be known by `as_of`. For an
  unresolved position set `ended_at`, `known_at` and `net_minor` to `null`.
  Results with no completed positions return a null net amount.
- Supply an empty `receipts` array if there are no links. Otherwise include
  at least one signal or opening clock per receipt. A null `trained_at` records
  identity evidence only. Each declared training use must link to an outcome
  known strictly before that use. Undeclared training cannot be detected.
- Use a globally consistent `trade_id` across strategies. Matching identifiers
  connect receipts. Matching ticker and signal or opening instant connect
  receipts within one strategy. The event type must match. StockLab follows
  those links in any order and rejects contradictory clocks, duplicate outcomes
  and ticker reassignment within a strategy. Split reassigned tickers into
  separate reviews.
- Supply a stable issuer or `null`. A ticker mapping learned at another time
  can identify an issuer only with an explicit issuer observation for the
  same strategy, event type and instant. A nearby time cannot fill a gap.
- Use a regular local JSON file of up to 16 MB, with at least one outcome and
  at most 50,000 combined outcomes and receipts. The report includes a digest
  of the parsed input for comparison across runs.

## Read the counts

Unknown results remain visible under `unknown`. Completed positions without a
resolved issuer contribute to `unresolved_issuer` and the financial totals.
For the remaining positions, StockLab takes the earliest exit for each issuer,
then admits subsequent holdings that open at or after the preceding exit.
This gives the maximum `non_overlapping` count. The remaining identified
positions count toward `overlap`. No return is discarded in this calculation.

Disjoint holdings can still move together. This audit cannot establish
statistical independence, authenticate the source, verify accuracy, approve
a model or authorize trading.
