# Does a ticker change hide usable history?

A new symbol normally starts with an empty price history. StockLab can
replay the same dates twice to measure how often that reset removes a
stock from a screen. The comparison uses only the price and volume
features from the old ticker. An order, stop, filing, prediction or
outcome always stays with its original listing.

```sh
stocklab demo --format renames --market japan --output change.renames.json
stocklab review-renames --evidence change.evidence.json --renames change.renames.json --as-of 2025-12-31
```

The demo writes two new files and refuses to overwrite either one.
Try `us`, `uk`, `japan` or `india` in separate directories. Use a
fresh local folder for each run.

## How to read the comparison

```mermaid
flowchart LR
    A[Same dated evidence] --> B[Reset at new ticker]
    A --> C{Identity, dates and prices agree?}
    C -->|Yes| D[Reuse features within 253 sessions]
    C -->|No| E[Keep reset and explain why]
    B --> F[Freeze both rankings before entry]
    D --> F
    E --> F
    F --> G[Check the opening and fifth close]
    G --> H[Compare shared, added and displaced stocks]
```

These **fictional examples** use 16 signal dates each. The first two
columns count stock and date pairs with an observable fifth-close label
at five basis points of entry slippage. A stock can appear on several
dates. These counts say nothing about win rates.

| Market | Reset | Linked | Added with a pending outcome | Dates with a different top three |
| --- | ---: | ---: | ---: | ---: |
| US | 22 | 25 | 4 | 8 |
| UK | 20 | 24 | 3 | 7 |
| Japan | 18 | 21 | 3 | 7 |
| India | 18 | 20 | 4 | 6 |

In the Japan demo, `overall.normal.linked.known` rises by three.
Five former top-three slots are displaced across the replay.
`recent_differences` shows up to 20 changed screens. Check the
original and linked names, then inspect `top_three` under both
`normal` and `doubled`. An addition pending its fifth close has
no direction label. Neither an unfilled opening nor a missing price
counts as a correct call.

## Supply a dated change

Use the demo files as a working example. The second input is the
[dated raw evidence](evidence.md) for one exchange. A CSV lacks the
identity, previous-close and receipt records required for this test.
Keep real inputs outside source control.

| Field in the change file | Meaning |
| --- | --- |
| `format`, `source_id`, `calendar_id`, `exchange` | Version 1 and the exact identifiers of the evidence source, calendar and market. |
| `start` | First signal date. Include at least 252 preceding scheduled sessions. The review includes each date through `--as-of`, up to 10,000 signals. |
| `changes` | One to 500 individual changes. Use each ticker and security identifier in only one pair. Chained changes are unsupported. |
| `date`, `old`, `new`, `issuer` within each change | First session of the new ticker, two qualified tickers and their common issuer. The old listing must end on the immediately preceding session. |
| `old_id`, `new_id` | Independent security identifiers from each record, such as an exchange-provided issue identifier. They must match. A common company name is insufficient. |
| `old_received_at`, `new_received_at` | Offset-aware times of the two closing records between each close and its scheduled decision. A late receipt cannot repair a failed check at the first new close. |
| `previous_close` | Previous close quoted by the first new record in raw quote units. It must exactly match the old listing's last close. |
| `annual` | Use `{}` for a coverage study with no fitted forecasts. |

The full selector screens the entire venue, retains up to 500 WATCH
stocks by the 20-session traded-value proxy and ranks them again.
Ties use the qualified ticker. Each dated change in `changes` reports
its first decision, how many windows used the old history, and any
later breaks. Gaps, competing listings, unreviewed sessions and
corporate actions can prevent a link. The linked screen expires once
the new ticker has its own 253 sessions.

The comparison uses the [five-session direction rule](shortlist.md)
at five and ten basis points, with the same ranking for both costs.
It evaluates the price at the fifth close relative to the slipped
entry. It does not simulate selling, charge taxes or establish a net
return. Use [economic comparisons](economics.md) for that question.

## Optional annual models

For a historical comparison, supply each model year as a four-digit
key in `annual`. Give both `original` and `linked` a frozen model
object for that year. Each object has the following fields.

- `model_id`, `training_start`, `trained_through`, `released_at`.
  Use ISO dates and an offset-aware release timestamp. All training
  outcomes must have matured by the last training date. The local
  release date must follow it and precede the test year.
- `completed` and `distinct_dates`. At least 300 observations on
  120 dates over at least 1,095 days are required.
- `prior`, `intercept` and `slope`. Supply the prior rise frequency
  strictly between zero and one. Use a logistic model fitted externally
  to `score / 100 - 0.5` with both coefficients between −100 and 100.
  Every WATCH name in the capped pool receives an estimate from the
  same annual model. Without a supplied model, the score remains a rank.

StockLab checks declared dates and counts. It cannot authenticate the
training sample, original receipts, calibration or model release.
Compare `shared` on identical outcomes, and `added` against the
linked annual prior. Lower Brier error is better. A constant 0.5
forecast has Brier error 0.25 on known binary labels. Accuracy bounds
include unresolved forecasts. The paired Brier comparison weights each
date equally and withholds block intervals for missing pairs or fewer
than 80 dates.

`comparison` groups the first three calendar years beginning with
`start` and all later years separately. Both periods need lower error
on shared labels and lower error than the prior on additions, with
positive net coverage in the first period at five basis points.
A missing comparison returns `insufficient_evidence`. Check individual
`years` for partial coverage and both slippage assumptions. Even a
`research_only` result reuses historical dates. No model is trained
or promoted, and the ordinary picker keeps its original history rule.
