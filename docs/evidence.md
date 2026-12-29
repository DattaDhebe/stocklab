# Replay what was known at a local close

Use `--evidence` when a [daily CSV](data.md) would lose receipt times, issuer
links or corporate actions. Each JSON file describes one venue, one price
unit and a sequence of completed daily sessions. The reader opens just that
file. A provider adapter can write it from authorized exports without giving
the toolkit provider credentials.

## Try a complete fictional history

Generate a file, inspect a known disclosure and freeze the full candidate
pool on December 24. Evaluate the same record with four and then five more
sessions. Use new filenames when repeating this example.

```sh
stock-pick-lab demo --market us --format evidence --output demo.evidence.json
stock-pick-lab data-health --evidence demo.evidence.json --as-of 2025-12-24
stock-pick-lab analyze --evidence demo.evidence.json --as-of 2025-12-24 --ticker XNAS:ALPHA
stock-pick-lab capture --evidence demo.evidence.json --as-of 2025-12-24 --selector full --capital 1000000 --output demo.snapshot.json
stock-pick-lab evaluate --evidence demo.evidence.json --as-of 2025-12-30 --selector full --snapshot demo.snapshot.json
stock-pick-lab evaluate --evidence demo.evidence.json --as-of 2025-12-31 --selector full --snapshot demo.snapshot.json
```

The first evaluation should report `pending` with one session needed.
The second should report `evaluated`. Check the status of each choice.
A skipped or unfilled choice has no realized return. These dates come from
an offline simulation, so `verified_forward` stays false.

| `--market` | Example venue | Currency per quoted unit | Lot | Round-trip basis points |
| --- | --- | --- | --- | --- |
| `us` | XNAS | 1 USD | 1 | 12 |
| `uk` | XLON | 0.01 GBP | 1 | 35 |
| `japan` | XTKS | 1 JPY | 100 | 16 |
| `india` | NSE | 1 INR | 1 | 22 |

Each profile uses the CSV demo's eight stocks and one benchmark over 450
weekdays. The clocks, costs, lots, issuers and disclosures are fictional.
The calendar includes holidays and shortens December 24 to three hours.
Bars arrive one minute after close. An inventory review two minutes after
close records no actions, and the decision follows at five minutes.
Two quarterly reports per company illustrate year-over-year comparisons.
Scored events appear at the next session's open, after publication.
No live data, verified exchange rules or actual payouts are included.

## Check a small example

Save this fictional input as `private/market.json` in a local directory.
The example uses a shortened session and a quote worth 0.01 currency units.
The times and costs are illustrative.

```json
{
  "version": 1,
  "source_id": "sample-v1",
  "synthetic": true,
  "exchange": "XLON",
  "timezone": "Europe/London",
  "calendar_id": "fictional-days-v1",
  "currency": "GBP",
  "unit_scale": 0.01,
  "lot_size": 1,
  "cost_bps": 18,
  "price_basis": "raw",
  "sessions": [
    {
      "date": "2025-12-24",
      "open": "2025-12-24T08:00:00Z",
      "close": "2025-12-24T12:30:00Z",
      "decision": "2025-12-24T12:40:00Z",
      "calendar_received_at": "2025-12-22T10:00:00Z",
      "calendar_known_at": "2025-12-22T10:15:00Z",
      "calendar_expires_at": "2025-12-25T00:00:00Z",
      "actions_reviewed_at": "2025-12-24T12:32:00Z"
    }
  ],
  "listings": [
    {
      "ticker": "XLON:007.A",
      "issuer": "COMPANY7",
      "known_at": "2025-12-22T13:00:00Z",
      "from": "2025-12-24",
      "eligible": true,
      "sector": "utilities"
    }
  ],
  "bars": [
    {
      "date": "2025-12-24",
      "ticker": "XLON:007.A",
      "issuer": "COMPANY7",
      "open": 224,
      "high": 228,
      "low": 223,
      "close": 225,
      "volume": 9000,
      "received_at": "2025-12-24T12:31:00Z"
    }
  ],
  "actions": []
}
```

```sh
stock-pick-lab data-health --evidence private/market.json --as-of 2025-12-24
stock-pick-lab analyze --evidence private/market.json --as-of 2025-12-24 --ticker XLON:007.A
```

Expect one accepted observation and `NO_TRADE` with `short_history`. The
legacy screen needs 200 sessions. `--selector full` needs 253. With enough
history, use `compare-strategies` for the [five-session policy](economics.md)
and `capture` followed by `evaluate` for a [frozen screen](snapshots.md).
Keep predictions, model evaluations and later outcomes separate from this
market file. The CSV target replay does not handle these action records.

## Build a version 1 file

Fields in the example are required except `sector`, `cost_bps`,
`calendar_received_at`, `calendar_known_at`, `calendar_expires_at`,
`actions_reviewed_at` and `actions`. Other optional fields appear below.
Use UTF-8, JSON numbers, ISO dates and timestamps with a calendar date,
`T`, seconds and an explicit offset such as `+05:30` or `Z`. Except for
`calendar_received_at` and individual [calendar document receipts](#attach-a-calendar-inventory),
fractions must represent an exact number of
microseconds. For example,
`2025-01-05T17:05:00.123456000Z` represents the same receipt as
`2025-01-05T17:05:00.123456Z`. A nonzero digit beyond the sixth decimal
place makes the file invalid. The loader never rounds a late receipt back
to a decision deadline. Saved snapshots, forecast records and signed
[study receipts](study.md) retain their stricter UTC format with an explicit
`+00:00` and at most six fractional digits.

The loader rejects unknown and repeated object keys. Supply only finite prices and
whole-share volume. All records must be structurally valid, even those
after the requested date.

* **Provenance.** Use stable, opaque `source_id` and `calendar_id` labels.
  Both appear in health output and may reach an agent's model provider.
  Keep names, paths, URLs, tokens and sensitive identifiers out of all
  labels. Source and calendar IDs are 1–96 characters, start with an
  ASCII letter or digit and may also contain dots, underscores and
  hyphens. Other labels can also use ampersands and colons. Preserve the
  original rights, receipts and approvals locally. The reader always reports
  `feed_verified: false`. Set `synthetic` if any observation is fictional.
* **Market.** Use the [CSV identifier rules](data.md), a three-letter
  uppercase currency and an IANA time zone. Use the exact same venue code
  for all stocks. Additional venues work through configuration. `unit_scale`
  converts one price unit to currency. `lot_size` is the default positive
  whole-share lot. `cost_bps` is the assumed round-trip rate before slippage.
  Set `buy_tax_bps` and `sell_tax_bps` for additional proportional charges
  on the corresponding sides. Each defaults to zero. All three rates
  accept 0 to 1,000 basis points. Keep taxes out of the round-trip fee
  when specifying them separately. A fee override leaves these taxes in place.
  For per-side fixed amounts, minimum fees or rounded taxes, supply
  [itemized charges](charges.md) and omit the three proportional profile rates.
  Verify the fee schedule independently. Split files when units, local
  charges or venue conventions change. No cross-market FX conversion runs.
* **Calendar.** List every expected trading day in strictly increasing
  order. Include exceptional opens, omit holidays and supply actual early
  closes. Use UTC or the valid exchange offset on that date for open,
  close and decision. These clocks must resolve to that local date, with
  open before close and decision at or after close. No weekdays are
  inferred. Omit a bar if missing and retain its session. Absent cutoff
  dates and gaps withhold affected candidates. An omitted day in the
  calendar itself cannot be detected without a second calendar.
  Check `first_missing` in data health for the earliest expected observation
  requiring investigation per listing.
* **Daily history availability.** If a daily feed has a separate scheduled
  release, set `history_ready_at` on each affected session **before**
  registering a study. Use UTC or the venue's offset for that local date.
  For example, with a 13:00 close, a 13:05 decision and a release at
  `2025-12-24T16:00:00-05:00`, the earliest decision is 16:00 local time.
  A later configured decision still wins. Omit the field to keep the
  original calendar policy. This schedule does not prove delivery.
  Each price still needs its own timely receipt.

  The later time governs the whole decision, including visible news,
  reviews, capture, training and terminal grades. Explicit earlier
  cutoffs on these sessions are rejected. Calendar reviews must remain
  valid through that instant. To inspect the wait, compare
  `configured_decision_utc` and `history_ready_utc` in the forecast
  calendar or recording step. Both clocks are pinned. Changing either
  requires a new study even if the effective time stays the same.
  A copied snapshot keeps its original clock.
* **Calendar receipts.** Use `calendar_known_at` for the first instant the
  reviewed schedule was available and `calendar_expires_at` for the end of
  that review's validity. Supply both or omit both if unknown. When these
  fields are present, optionally include `calendar_received_at`, the first
  receipt of the source schedule. A receipt later than its review invalidates
  the file even if both timestamps precede today's replay. Preserve the
  original records and resolve inconsistencies at the source.
  Keep all fractional digits from the calendar document receipt.
  For a review at `2025-12-24T09:00:00Z`, a receipt at
  `2025-12-24T08:59:59.999999999Z` qualifies. One at
  `2025-12-24T09:00:00.000000001Z` is late. Import, historical replay
  and study preparation compare the full instant. Equivalent offsets and
  trailing zeros represent the same receipt. An overlapping import keeps
  the first timestamp text. A conflicting receipt prevents the update.
  Review times, session times and price observations still require exact
  microsecond precision.
* **Review timing.** Validity includes the start and excludes the end.
  Each session in the selected lookback must pass its own decision-time
  check. An expired or unavailable earlier review yields `calendar_history_gap`
  until that session leaves the lookback. A simulated fill additionally
  requires a valid review at that day's open. Without a declared interval
  the toolkit retains the supplied schedule and reports review status as
  unknown. Data health counts sessions with visible `calendar_receipts`,
  lists the number of `invalid_calendar_sessions` and names the earliest
  affected date in `first_invalid_calendar_session`. Receipts and review
  terms enter the input digest only when known. Optionally
  [attach a calendar inventory](#attach-a-calendar-inventory) to each covered session.
* **Inventory.** `actions_reviewed_at` records the time a complete action
  inventory for the venue and session became available, even on a day with
  no actions. Omit it when unknown. A missing or late review within the
  lookback prevents ranking. A review must be at or after the session open.
  Include `actions_received_at` with the review if you also have the inventory
  document receipt. It cannot follow the review. Both clocks enter the
  evidence identifier when the review is available.
* **Listings.** Supply an issuer identifier for every listing, a first
  effective date, optional inclusive `through`, optional `lot_size` override
  and the first time the mapping and eligibility were known. Multiple
  visible mapping rows for a ticker are ambiguous. Resolve reissued symbols
  upstream using separate histories. For multiple passing share classes of
  one issuer the first ticker in lexical order remains eligible. Other
  classes receive `duplicate_issuer` before final ranking.
  Use [dated sector reviews](#update-a-sector-classification) for a change
  in classification while the issuer stays the same.
* **Reassigned symbols in historical outcomes.** A later assignment can
  leave an earlier five-session result intact when the original listing
  has an explicit `through` and the new listing starts strictly after both
  that date and the window end. An overlap or a second assignment within
  the window leaves the identity unresolved. Independent fills and their
  benchmark use prices dated through the window end, including revisions
  and withdrawals received by the evaluation cutoff. An earlier dividend
  can settle later. The benchmark must have one issuer throughout that
  price history. These rules also apply to archived comparisons. Signals
  keep their original decision clocks, and funded cash remains subject to
  the evidence available at the end of each window.
* **Prices.** Use raw OHLC and volume with an actual receipt at or after
  close. Optionally include both `limit_down` and `limit_up` in quoted
  units. The entire bar must be inside the supplied limits. Declare a
  market-wide `benchmark` or a listing's `sector_index` as `INDEX:SYMBOL`
  and supply its bars with a stable identifier in `issuer`. Use price indices
  with the same session schedule. Relative strength uses 64 aligned closes,
  comparing stock growth adjusted for splits and bonus issues with index
  growth over 63 sessions. Both price comparisons exclude cash income.
  Missing sector history leaves that comparison empty.
* **Second market index.** For a two-index market check, set the optional
  top-level `market_index` to a distinct uppercase code such as
  `INDEX:SECOND`. Supply this index's raw bars on the same venue calendar.
  The check needs 253 consecutive sessions for both indices. It does not
  reuse an earlier price or substitute a sector index. A file without both
  roles still supports ordinary research. Its two-index check is unavailable.
* **Revisions.** Append changed bars with `revision` starting at zero by
  default, then 1, 2 and so on with strictly later receipts. Identical
  duplicates keep the earliest receipt. A gap, a tied revision clock or a
  disagreement within a revision leaves the group unresolved. Counts in
  `evidence.rows` reconcile visible source rows to accepted observations,
  excluded rows including superseded versions, duplicates and unresolved
  rows. Future receipts are outside the count.
* **Withdrawals.** If a source withdraws a published observation, append
  the original OHLCV with `withdrawn: true`, the next revision and the actual
  withdrawal receipt. From that instant the bar is unresolved and cannot
  supply a simulated fill. Append a later reviewed revision with its actual
  receipt to restore the observation. Keep the source's original review
  evidence separately. Competing claims for one revision remain unresolved
  even if another revision is present.
* **Provider disputes.** When the source explicitly contests a daily bar,
  append the reported values with `"disputed": true` and the actual
  `received_at`. An omitted flag and `false` are equivalent. Use a JSON
  boolean and keep withdrawals separate. A visible dispute blocks that
  listing or index on that session as a price conflict even if all
  numbers agree. Neither an identical retry nor a later numeric correction
  resolves the dispute. Preserve the original study and record any
  independently reconciled history as a separate evidence set. Earlier
  cutoffs still show what was known at that time.

## Record instrument assignment changes

An exchange or data provider can change the instrument mapped to a symbol
without a change of issuer. If your export records those events, add the
optional `assignment_starts` array to the evidence object. This example
uses the fictional London listing above.

```json
{
  "assignment_starts": [
    {
      "ticker": "XLON:007.A",
      "issuer": "COMPANY7",
      "from": "2025-12-24",
      "known_at": "2025-12-24T11:45:00Z"
    }
  ]
}
```

Use an exchange session in the matching listing interval for `from`,
and the first time the assignment was known, with a UTC offset, for
`known_at`. Include one row per new assignment, including the initial
one when known. A ticker can have only one start on a given session.
Leave raw provider identifiers out of the file.

A decision uses the latest effective start known by its cutoff within
the active listing interval. An earlier assignment cannot carry over to
a new listing, even when the ticker and issuer stay the same. A later
disclosure cannot change an earlier selection. A second listing record
can create an identity conflict, so keep mapping events separate from
listing records. These events cannot join price histories, repair a
rename or establish a right to trade.

The [forecast comparison](shortlist.md#compare-instrument-assignments)
reports how often mapping changes affect the selected names. Supply this
evidence from the start of a study. Existing reservations must replay
with their original visible inputs.

## Attach a calendar inventory

Use this optional session fragment to record which documents a local reviewer
checked. Generate the JSON from the exact bytes reviewed. The example uses
a fictional document. The outer evidence format stays at version 1.

```python
import hashlib
import json

document = b"Example holiday notice"
fragment = {
  "calendar_known_at": "2025-01-03T12:00:00Z",
  "calendar_expires_at": "2025-02-01T00:00:00Z",
  "calendar_review": {
    "version": 2,
    "review_id": "january-review",
    "reviewer_id": "desk-a",
    "verified_at": "2025-01-03T12:00:00Z",
    "sources": ["holiday-notice-1"],
    "documents": [
      {
        "source_id": "holiday-notice-1",
        "received_at": "2025-01-03T11:59:59.999999999Z",
        "sha256": hashlib.sha256(document).hexdigest(),
        "bytes": len(document)
      }
    ]
  }
}
print(json.dumps(fragment, indent=2))
```

* Select inventory version 1 for 1–40 sources or version 2 for 1–96.
  Both require a review ID and the complete inventory. Version 2 also
  requires a reviewer ID. Use opaque identifiers, never links or local paths.
* List each source ID once and supply exactly one matching receipt. Each ID
  identifies one document edition across the file. Give an amendment a new
  ID. Use 64 lowercase hexadecimal digits for SHA-256 and a positive integer
  byte count up to 10,000,000 per receipt and 64,000,000 in total per review.
  Matching digests must agree on byte count, even across reviews.
* All document receipts and any `calendar_received_at` must arrive by
  `verified_at`, including fractional seconds beyond six places. Verification
  must finish by `calendar_known_at`, strictly before expiry. Reuse the same
  review ID across sessions only with identical timing and inventory. Changing
  the inventory version or repeating it cannot renew an expired review.
* Historical decisions, economic snapshots, study plans and forecast windows
  bind the inventory only once its review is known. Reordering receipts or
  using an equivalent UTC offset preserves the same evidence. An import
  cannot replace an earlier inventory. Keep original documents separately.

The toolkit checks the consistency of supplied metadata. It never opens
documents or contacts a provider. A complete list cannot prove that the
underlying schedule includes every holiday or was externally verified.

## Optional events and disclosures

The arrays below use the same `ticker` and `issuer` as the listing.
Receipts on or before the decision are eligible. Use the latest of
publication, receipt and any required review for `known_at`.

| Array | Additional fields | Effect |
| --- | --- | --- |
| `actions` for a split | `kind` of `split`, `ex_date`, `known_at`, positive integer `numerator` and `denominator` | A 2 for 1 split divides earlier signal prices by two and doubles historical shares. |
| `actions` for a bonus issue | `kind` of `bonus`, `ex_date`, `known_at`, positive integer `numerator` and `denominator` | The numerator counts additional shares for each denominator of existing shares. A 1 for 1 issue doubles the share basis of the signal history. |
| `actions` for cash | `kind` of `dividend`, `ex_date`, `known_at`, positive `amount` per share in quote units | Earlier signal prices scale by (previous close − amount) / previous close. To recognize payment supply `pay_date` and an actual `settled_at` receipt on or after that local date. Include `settlement_reviewed_at` if a separate review is required. Cash stays unresolved through the instant before that review. |
| `filings` | `period_end`, `period` of `annual`, `half_year` or `quarter`, `scope`, `currency`, `basis`, `published_at`, `received_at`, `reviewed_at` | The latest reviewed period supplies financial ratios. Conflicting or stale results remain unknown. |
| `sentiment` | Event `id`, `published_at`, `received_at`, numeric `score` from −1 to 1 or a dated withdrawal | Mean and count of distinct active scores published in the trailing 168 hours. Missing evidence yields null. |

Only one action per listing and ex-date is supported. A known future
action has no effect until its ex-date is a completed session. Raw execution
quotes, turnover and relative volume stay in reported units. Filings and
sentiment are descriptive and have no ranking weight. Use consistent
currency units for optional filing amounts `revenue`, `net_profit`,
`operating_cash_flow`, `total_debt`, `cash_and_equivalents` and `total_equity`.
Margins, leverage and cash conversion need positive denominators. Yearly
comparisons require the same prior-year end date, period, currency, scope
and accounting basis. Profit change uses the absolute prior profit as
denominator. Maximum period ages are 550, 380 and 200 days respectively
for annual, half-year and quarterly filings. The same contiguous `revision`
rule applies by filing period end and by sentiment event ID.

### Record a bonus issue

For one additional share per three existing shares, include this fictional
record in the top-level `actions` array.

```json
{
  "ticker": "XLON:007.A",
  "issuer": "COMPANY7",
  "kind": "bonus",
  "ex_date": "2025-12-24",
  "known_at": "2025-12-23T12:00:00Z",
  "numerator": 1,
  "denominator": 3
}
```

Preserve both supplied integers, each from 1 to 1,000,000,000. The factor
for a bonus is `(denominator + numerator) / denominator`. For a split it
is `numerator / denominator`. On the ex-date the example converts a prior
signal price of 120 to 90 and a volume of 300 to 400. The ex-date bar
already uses the new units. Earlier decisions keep their original history.
An announcement response omits relative volume when its comparison spans
a share-unit change.

Use the actual evidence receipt and review times. A notice arriving at
the open does not count as known before the open. A notice arriving after
the session's inventory review makes that review stale. A mismatched issuer
or conflicting listing leaves the action unresolved. A later import cannot
replace the original terms for the same ticker and ex-date.

The adjustment supplies no evidence of share delivery or sale eligibility.
Do not attach cash, settlement or credit fields to a bonus. A holding
that crosses the ex-date still requires independent delivery evidence.

### Reports with two sources

For a filing or news score that requires a second source, include
`verification_received_at` alongside `received_at`. Use an ISO timestamp
with seconds and an explicit offset for each receipt. Both must be at or
after publication. News becomes available at the later receipt. Filing
review must finish at or after both receipts. The original publication
time still determines whether news belongs in a given lookback window.

For example, a news item published at 13:00 UTC with receipts at 13:05
and 13:20 is unavailable to a 13:15 decision. To supply that second
receipt, set `"verification_received_at": "2025-12-24T13:20:00Z"` on
the original dated item when it becomes available. Keep the real receipt
times even if the collection batch arrives later.

Keep source roles consistent within a filing period or event ID. For a
revision, either receipt can stay the same or move forward. A later
review cannot hide a backward receipt. Once a second source is supplied,
dropping it from a revision also creates a conflict. The affected
comparison remains unknown. A corrected publication date can still
move a story out of the news window. The lab cannot confirm source
independence or authenticate local timestamps.

The review considers only claims visible at the decision. If two issuers
claim the same ticker and filing period or the same ticker and news ID,
the affected report is disputed. A clean later revision cannot erase the
conflict. A disputed prior year withholds growth comparisons but leaves
the current period's ratios available. Ambiguous listing ownership
withholds both filing and news signals.

A disputed news story suppresses the average if any claimed publication
time falls inside the lookback. Once all those times are outside, other
stories can contribute again. Claims on another ticker or an unrelated
issuer's distinct story never supply a score.

For a [corrected headline](news_feeds.md) that drops an issuer, append
the next positive `revision` with `"withdrawn": true` and omit `score`.
Keep the story ID, listing, issuer, publication time and required source
links. Give the correction its own later receipt. A resolved withdrawal
removes just this story from the active mean. The original receipt stays
in historical reaction studies. A later scored revision can restore the
story. Gaps, ties and conflicting claims still withhold the comparison.

### Track changes to a published statement

For a filing or scored story backed by a specific document, you can
record the original notice and the bytes received. Start with the
[small fictional file](#check-a-small-example). This example adds one
reviewed quarterly statement.

```python
import hashlib
import json
from pathlib import Path

data = json.loads(Path("private/market.json").read_bytes())
body = b"Fictional quarterly revenue 100 and net profit 12"
notice = dict(ticker="XLON:007.A", issuer="COMPANY7",
              publication_id="bulletin-12", document_id="quarter-three",
              published_at="2025-12-24T10:00:00Z")
receipt = dict(document_id=notice["document_id"], received_at="2025-12-24T10:05:00Z",
               sha256=hashlib.sha256(body).hexdigest())
claim_time = "2025-12-24T10:08:00Z"
data["filing_documents"] = [receipt]
data["filing_notices"] = [dict(notice, received_at=claim_time)]
data["filings"] = [{
    **notice, **receipt, "verification_received_at": claim_time,
    "reviewed_at": "2025-12-24T10:15:00Z", "period_end": "2025-09-30",
    "period": "quarter", "scope": "group", "basis": "local", "currency": "GBP",
    "revenue": 100, "net_profit": 12
}]
with open("private/linked.evidence.json", "x", encoding="utf-8") as out:
    json.dump(data, out)
```

```sh
stock-pick-lab analyze --evidence private/linked.evidence.json --as-of 2025-12-24 --ticker XLON:007.A
```

The filing's profit margin is 0.12. To see a replacement, append
`dict(receipt, received_at="2025-12-24T12:39:00Z", sha256=hashlib.sha256(b"amended").hexdigest())`
to `filing_documents` before saving a **new** file. At the 12:40 decision,
the original statement is unavailable.

* Keep a stable opaque `document_id` for each source location and
  `publication_id` for each distinct publication. No paths or URLs are
  required. Hash the actual bytes received. Record changed bodies even
  if parsing failed. A failed request without bytes adds no document.
* With these fields, a filing or score must include all three identifiers
  (`publication_id`, `document_id`, `sha256`) plus the exact body receipt
  in `received_at` and exact successful notice receipt in
  `verification_received_at`. The notice must match the ticker, issuer,
  publication time and identifiers. A later revision cannot drop this link.
  The reader checks supplied receipt claims and never fetches a document.
* Contradictory issuers or tickers on the same publication, simultaneous
  first observations of competing versions, or different bytes at the same
  location at or after the selected receipt can invalidate that evidence.
  Repeating the original bytes cannot clear an intervening change. Append
  a reviewed revision with a fresh receipt to resolve a replacement.
  A dispute known only later leaves earlier decisions intact.
* A change to the comparison period suppresses year-over-year metrics
  while preserving current ratios. Agent updates give
  `filing_issue_known_at` for a source dispute. For valid growth figures,
  use `comparison_known_at` if present. A later review of the prior period
  can change growth without renewing the current filing's `known_at` or age.

## Reproducibility

`data-health` counts complete histories per listing. At least one listing
must cover the selector's entire warmup for `history_sufficient` to be true.
This check uses consecutive prices, action reviews and calendar validity.
The full selector also requires active volume for all 253 sessions.
Eligibility, benchmark alignment, freshness and the trend checks are separate.
Use `explain-rejection` to find the last break, its cause and the shortfall
within the required window. An observation received late may repair a gap.
The shortfall measures the current window and cannot predict the date of
eligibility. The 200-session mean uses the last 200 closes even on the
first qualifying full window. Keep the original warmup prices in the file.

Keep the profile, calendar and prior rows immutable and append new
evidence. The input digest binds the visible prefix, including ordering,
unresolved claims and local decision time. A later receipt cannot rewrite
an earlier decision. Changing a historical input can invalidate a saved
screen. A matching digest alone cannot establish when the data was
actually collected. For a reproducible capture use the session's configured
decision time.

```python
from datetime import date
from stock_pick_lab.evidence import load_evidence

evidence = load_evidence("private/market.json", date(2025, 12, 24))
market = evidence.market(selector="full")
print(market.health())
print(market.candidates(0))
```

An optional timezone-aware `cutoff` argument to `load_evidence` can
inspect a different same-day clock after the close. Historical sessions
still use their configured clocks. The loader works in memory. For large
archives, export a bounded research period with its full warmup and
retain delisted and rejected listings.

### Keep inputs available while saving

Keep the original evidence file in place and unchanged from
`load_evidence` until the operation finishes. This applies to screen
captures, study and stop plans, forecast plans and reservations,
including exact retries. A market projected from the same evidence
still depends on that file when saving.

StockLab checks local inputs at key steps. These checks do not lock
files or prove when a record was saved. Historical reviews can use
the evidence already loaded in memory. For a later session, save the
extended history in a new file and load that version.

## Update a sector classification

Give a sector change its own record in the optional `sector_reviews`
array. Another listing row could make the issuer ambiguous and prevent
the valuation of an open position. This example builds an independent
fictional input in a new directory.

```python
import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

path = Path("original.evidence.json")
lab("demo", "--format", "evidence", "--market", "uk", "--output", path)
data = json.loads(path.read_bytes())
listing = next(r for r in data["listings"] if r["ticker"] == "XLON:SPL_WAVE")
earlier, latest = data["sessions"][-2:]
expiry = datetime.fromisoformat(latest["decision"]) + timedelta(days=7)
data["sector_reviews"] = [{
    "ticker": listing["ticker"], "issuer": listing["issuer"], "sector": "transport",
    "received_at": earlier["decision"], "reviewed_at": latest["decision"],
    "expires_at": expiry.isoformat(),
}]
example = Path("sectors.evidence.json")
with example.open("x", encoding="utf-8") as stream:
    json.dump(data, stream)
result = lab("pick-stocks", "--evidence", example, "--as-of", latest["date"],
             "--sector-review", "current")
for row in result["matches"]:
    print(row["ticker"], row["previous"]["sector_review"],
          row["current"]["sector_review"], row["current"]["sector"])
```

Expect `XLON:SPL_WAVE pending current transport`. Each review requires
the six fields above and can include a `sector_index` such as `INDEX:TRANS`.
The receipt must precede or equal the review, which must precede expiry.
Use timestamps with seconds and explicit offsets. Fractional digits
beyond the sixth must be zeros.

| State | What the portfolio knows at the signal cutoff |
| --- | --- |
| `unreviewed` | No matching review receipt. Any original listing sector still applies. |
| `pending` | A receipt arrived but the first review is unfinished. Withhold the sector and index. |
| `current` | The latest completed review for this ticker and issuer is still valid. A pending replacement leaves it in force. |
| `expired` | The last review reached its expiry. Older classifications stay retired. |
| `conflict` | Reviews at the latest review time disagree about sector, index or expiry, or a review disputes the listed issuer. Resolve the conflict with a later review. |

`data-health` shows state counts under `evidence.sector_reviews` for
listings with applicable receipts. Pending, expired and conflicting states
block new shared portfolio allocations. An independent price signal may
still be visible. Check both dates using [stock picks](picks.md).

For the same ticker, a completed review naming a different issuer during
the current listing interval puts the classification in dispute. A
review from before the listing began cannot trigger this check. A tie
between issuers or an expiry cannot settle it. Supply a later review
for the listed issuer. A disputed holding cannot establish room for
additional sector exposure. The [notice comparison](notices.md#when-another-review-names-a-different-issuer)
also checks identity at each review close.

## Review upcoming corporate actions

Use the optional `entry_reviews` array for an explicit review of the
announcements available before a proposed entry. Record the announcements
themselves in `actions`. Keep the historical session's `actions_reviewed_at`
separate. A review of completed history cannot establish future coverage.

This fictional record covers one local effective date.

```json
{
  "ticker": "NSE:ALPHA",
  "issuer": "demo-india-ALPHA",
  "from": "2025-12-31",
  "through": "2025-12-31",
  "received_at": "2025-12-30T15:30:00+05:30",
  "reviewed_at": "2025-12-30T15:32:00+05:30",
  "expires_at": "2025-12-31T15:30:00+05:30",
  "source_expires_at": "2025-12-31T15:35:00+05:30",
  "basis_expires_at": "2025-12-31T15:35:00+05:30",
  "complete": true
}
```

All fields are required. Use an offset on every clock. Record receipt
before or at review and set each expiry after review. The three expiries
bound the inventory review, the underlying data source and the applicable
price or accounting basis. A `complete` value of true records the supplier's
claim for the inclusive date interval. StockLab cannot verify that claim.

1. Supply the next session with explicit `calendar_known_at` and
   `calendar_expires_at` valid at the decision. StockLab uses the next
   supplied session within seven exchange-local calendar days. It never
   infers a weekday opening or substitutes a later session for a gap.
2. Both sessions need an unambiguous eligible listing with the same
   issuer and lot size. The latest review visible by the cutoff must
   cover the entry date. Identical copies count once. Conflicting ties,
   a newer incomplete review or a newer expired review prevent coverage.
3. A known split, bonus or dividend on that next session blocks the
   entry check even if another deadline is earlier. Later ex-dates,
   later announcements and dividend settlement details stay outside
   this check. The result expires at the earliest of the session close,
   the calendar expiry and the three receipt expiries. This is the
   evidence deadline, `coverage_expires_at`.
4. Compare `review_id` for changes in the applicable records. These checks
   have their own identifier so adding an advance review leaves historical
   bar adjustments and recorded forecasts unchanged. An implementation
   update still requires the usual replay compatibility checks.

### Set the quote hours for an individual session

The optional `quote_open` and `quote_close` clocks belong together on a
session with a dated calendar review. Use UTC or a valid local offset.
Both must fall on the same exchange-local date in increasing order.
This fictional session has shorter quote hours than its daily bar.

```json
{
  "date": "2025-12-31",
  "open": "2025-12-31T09:15:00+05:30",
  "close": "2025-12-31T15:30:00+05:30",
  "decision": "2025-12-31T15:35:00+05:30",
  "calendar_known_at": "2025-12-29T09:15:00+05:30",
  "calendar_expires_at": "2025-12-31T16:00:00+05:30",
  "quote_open": "2025-12-31T09:25:00+05:30",
  "quote_close": "2025-12-31T15:15:00+05:30"
}
```

The check uses the overlap between those hours and the session, capped by
the evidence deadline. Without the pair, the supplied opening and close
bound quote support. StockLab has no built-in exchange hours for this check.
Use the dated hours of the particular market and data service. A single
interval cannot represent a lunch break or guarantee quote availability.

The opening is inclusive and expiry is exclusive. If the earliest possible
quote arrives at or after expiry, `no_quote_window` withholds the proposal
and preserves the evidence deadline. The check never carries a signal
forward to a later session. See the [working example](picks.md#check-the-next-session).

## Preserve payment and action receipts

An optional `settlement_reviewed_at` must be at or after the payment
receipt. Provide it with the first settlement record when required.
Adding it to a previously recognized settlement could rewrite the cash
balance. The importer rejects that change. Keep both original inputs and
start a separate study to investigate corrections.

An action for another issuer can prevent valuation on its ex-date.
The evidence identifier includes the rejected terms visible at the
cutoff. The calculation never applies the other issuer's action to
the stock. Unavailable payment details stay out of earlier identifiers.
For a stored forecast or snapshot, keep the [original installer](replay.md).
