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
- When a receipt gives the original position's ID and exchange-qualified
  ticker, StockLab can use its missing signal or opening time to match other
  receipts in the receiving strategy. For example, one copy might record
  only the signal and a second local record only the opening. A match can
  reveal a duplicate sale. A different ticker still needs an explicit link.
  This check never fills in issuer evidence, training times or delivery times.
- Supply a stable issuer or `null`. A ticker mapping learned at another time
  can identify an issuer only with an explicit issuer observation for the
  same strategy, event type and instant. A nearby time cannot fill a gap.
- Use a regular local JSON file of up to 16 MB, with at least one outcome and
  at most 50,000 records across outcomes, receipts and any ticker aliases.
  The report includes a digest of the parsed input for comparison across runs.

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

## Check which results were available for an earlier ranking

Format 2 adds the times when the normal and doubled cost results arrived.
Use it when a historical ranking or model used earlier outcomes as inputs.
The original sale still determines the net amount and holding period.
A refusal under doubled costs can delay when the result becomes usable.

In this fictional London example, the second cost result arrives just
before midnight on 3 June. Save it as `paired.json`.

```json
{
  "format": 2, "synthetic": true, "currency": "GBP", "issuer_scope": "DEMO",
  "as_of": "2025-06-04T10:00:00Z",
  "outcomes": [
    {
      "trade_id": "P1", "strategy": "slow", "ticker": "XLON:AA", "issuer": "CO17",
      "signal_at": "2025-05-30T15:30:00Z", "opened_at": "2025-06-02T07:00:00Z",
      "ended_at": "2025-06-03T15:00:00Z", "known_at": "2025-06-03T15:01:00Z",
      "net_minor": 115,
      "cost_evidence": {
        "normal": {
          "state": "completed", "ended_at": "2025-06-03T15:00:00Z",
          "received_at": "2025-06-03T15:10:00Z"
        },
        "doubled": {
          "state": "unfilled", "ended_at": "2025-06-02T07:00:00Z",
          "received_at": "2025-06-03T22:59:59.999999Z"
        }
      }
    }
  ],
  "receipts": [
    {
      "trade_id": "P1", "strategy": "ranking", "ticker": "XLON:AA", "issuer": "CO17",
      "signal_at": "2025-05-30T15:30:00Z", "opened_at": null,
      "trained_at": "2025-06-04T09:00:00+01:00", "ranking_zone": "Europe/London"
    }
  ]
}
```

```sh
stocklab review-outcomes --input paired.json
```

The report keeps the original 115 pence. Its `timing` section counts one
completed position with both receipts (`paired_outcomes`), one refusal
(`doubled_unfilled`), one result received later than the execution receipt
(`delayed_by_costs`) and one checked ranking use (`ranking_uses`). Moving the
last receipt to `2025-06-03T23:00:00Z` makes it midnight on 4 June in London.
That ranking review then fails, even though it ran hours later.

- For each completed position, keep `known_at` as the execution receipt.
  Supply the two cost decisions exactly as shown. The normal decision must
  be completed and end at or after the sale. The doubled decision can be
  completed or unfilled and must end at or after opening. Each receipt must
  fall between its decision end and `as_of`, inclusive. For unresolved
  positions use `cost_evidence: null` and the original null outcome fields.
- Every receipt needs a `ranking_zone` field. For ordinary training or an
  identity link, set it to `null`. Training must occur strictly after the
  latest of the execution receipt and both cost receipts. For a ranking,
  supply the review instant in `trained_at` and the receiving strategy's
  IANA time zone in `ranking_zone`. All three receipts must fall on an
  earlier calendar day there.
- Use the same zone for every ranking by a given strategy. At any one
  review instant, all of that strategy's uses must agree, including
  partial links. Declare independent ranking schedules under distinct
  strategy IDs. StockLab checks the supplied times and labels. It cannot
  verify the chosen zone, recalculate charges or detect omitted uses.

## Match a restored ticker spelling to the same listing

Use format 3 when an archive spells a listed security differently from the
original record and you have dated evidence of the match. Formats 1 and 2
keep their existing matching rules. Format 3 adds a nonempty `ticker_aliases`
array to format 2 and keeps all its cost and training checks.

Save this fictional Tokyo example as `aliases.json`. The training receipt
has a different ID and only the opening time, expressed in UTC. The strategy
had documented the spelling before the signal.

```json
{
  "format": 3, "synthetic": true, "currency": "JPY", "issuer_scope": "DEMO",
  "as_of": "2025-01-24T09:00:00+09:00",
  "ticker_aliases": [
    {
      "strategy": "slow", "alias": "XTKS:0007.T", "canonical": "XTKS:0007",
      "issuer": "CO7", "known_at": "2025-01-17T11:00:00+09:00",
      "valid_from": "2025-01-01T00:00:00+09:00", "valid_until": "2025-02-01T00:00:00+09:00"
    }
  ],
  "outcomes": [
    {
      "trade_id": "T7", "strategy": "slow", "ticker": "XTKS:0007", "issuer": "CO7",
      "signal_at": "2025-01-20T15:30:00+09:00", "opened_at": "2025-01-21T09:00:00+09:00",
      "ended_at": "2025-01-23T15:00:00+09:00", "known_at": "2025-01-23T15:01:00+09:00",
      "net_minor": 2500,
      "cost_evidence": {
        "normal": {
          "state": "completed", "ended_at": "2025-01-23T15:00:00+09:00",
          "received_at": "2025-01-23T15:05:00+09:00"
        },
        "doubled": {
          "state": "completed", "ended_at": "2025-01-23T15:00:00+09:00",
          "received_at": "2025-01-23T15:06:00+09:00"
        }
      }
    }
  ],
  "receipts": [
    {
      "trade_id": "R7", "strategy": "slow", "ticker": "XTKS:0007.T", "issuer": null,
      "signal_at": null, "opened_at": "2025-01-21T00:00:00Z",
      "trained_at": "2025-01-24T08:00:00+09:00", "ranking_zone": "Asia/Tokyo"
    }
  ]
}
```

```sh
stocklab review-outcomes --input aliases.json
```

The report keeps one 2,500 yen result and counts one ranking use. Under
`aliases`, `declared` is 1, `outcomes` is 0 and `receipts` is 1. These last two
counts measure the input rows that used an alternate spelling. The report
omits the spellings and includes the declarations in its input digest.

- Declare the exact uppercase exchange and ticker on both sides. Both names
  must refer to the same security on the same exchange. A matching issuer
  alone cannot establish this. StockLab preserves punctuation, leading zeros
  and share series. It never strips a suffix automatically.
- Declare each alternate spelling once per strategy. Several spellings can
  point directly to one canonical ticker when their issuers agree. Repeated,
  chained, circular and unused declarations fail review. Keep the issuer
  consistent with every linked record. The declaration alone cannot resolve
  a missing issuer.
- The mapping must be known by the earliest linked signal or opening.
  Every supplied signal and opening for that position must fall on or after
  `valid_from` and strictly before `valid_until`. For example, moving the
  declaration's `known_at` to the opening fails even though the receipt omits
  the earlier signal. A declaration that covers only some uses of its
  alternate spelling also fails.
- A match still needs a shared ID or a matching event time in the same
  strategy. Existing exact links remain valid. Duplicate outcomes or
  duplicate receipts after matching fail review.

For an agent, add `--outcomes aliases.json` to your usual `stocklab serve`
command. The read-only `review_outcomes` tool takes no arguments and returns
the report loaded at startup. It has no effect on the stock screen.
