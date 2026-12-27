# Check issuer exposure across venues

Two holdings in different currencies can represent the same company.
`exposure` values a supplied set of hypothetical long equity positions at
one common instant, then groups them by explicitly confirmed issuer.
It never compares ranks, estimates returns or submits orders.

## Run the example

Create two [fictional evidence files](evidence.md). The example uses a
US dollar base and quotes the London listing in hundredths of a pound.

```sh
stock-pick-lab demo --market us --format evidence --output us.evidence.json
stock-pick-lab demo --market uk --format evidence --output uk.evidence.json
```

Save this fictional manifest as `example.exposure.json`. Here the two
ALPHA listings have the same global issuer by construction. The separate
WAVE holding belongs to another company.

```json
{
  "version": 1,
  "basis": "raw_close",
  "base_currency": "USD",
  "positions_at": "2025-12-31T21:30:00Z",
  "positions": [
    {"ticker": "XNAS:ALPHA", "issuer": "demo-us-ALPHA", "quantity": 10},
    {"ticker": "XLON:ALPHA", "issuer": "demo-uk-ALPHA", "quantity": 500},
    {"ticker": "XNAS:SPL_WAVE", "issuer": "demo-us-SPL_WAVE", "quantity": 5}
  ],
  "links": [
    {
      "ticker": "XNAS:ALPHA", "issuer": "demo-us-ALPHA", "source_id": "demo-us-v1",
      "global_issuer": "FICTIONAL-A", "from": "2025-01-01", "through": "2025-12-31",
      "received_at": "2024-12-30T10:00:00Z", "verified_at": "2024-12-30T11:00:00Z",
      "verified_by_user": true
    },
    {
      "ticker": "XLON:ALPHA", "issuer": "demo-uk-ALPHA", "source_id": "demo-uk-v1",
      "global_issuer": "FICTIONAL-A", "from": "2025-01-01", "through": "2025-12-31",
      "received_at": "2024-12-30T10:00:00Z", "verified_at": "2024-12-30T11:00:00Z",
      "verified_by_user": true
    },
    {
      "ticker": "XNAS:SPL_WAVE", "issuer": "demo-us-SPL_WAVE", "source_id": "demo-us-v1",
      "global_issuer": "FICTIONAL-B", "from": "2025-01-01", "through": "2025-12-31",
      "received_at": "2024-12-30T10:00:00Z", "verified_at": "2024-12-30T11:00:00Z",
      "verified_by_user": true
    }
  ],
  "fx": [
    {
      "currency": "GBP", "base_currency": "USD", "rate": 1.25, "source_id": "sample-fx",
      "observed_at": "2025-12-31T21:00:00Z", "received_at": "2025-12-31T21:01:00Z"
    }
  ]
}
```

```sh
stock-pick-lab exposure --manifest example.exposure.json --evidence us.evidence.json uk.evidence.json --as-of 2025-12-31T21:30:00Z
```

Expect `status` of `complete`, `synthetic` set to true, three positions
and two issuer groups. Inspect `largest_issuer_pct` to see how much of the
stated gross equity value belongs to one issuer. Set a link's
`verified_by_user` to false and repeat. The affected position should show
`link_unverified`, and the aggregate totals and weights should be null.

## Supply a consistent snapshot

* Specify one [evidence file](evidence.md) per venue on the command line.
  No paths are read from inside the manifest. Use opaque labels and keep
  sensitive holdings and local files outside source control. The manifest
  limit is 1 MiB and the limit for each evidence file is 64 MiB.
* Use positive whole-share quantities as of the exact instant in
  `--as-of`, including any share-count changes already effective. Consolidate
  lots for the same ticker before entering them. Prices are unadjusted
  local closes. The convention excludes income, cash, debt, transaction
  costs and any claim about realizable proceeds.
* Copy `issuer` and `source_id` from the corresponding local evidence.
  Independently check the mapping before marking it verified. Its effective
  dates must span both the exchange-local closing date and the local date
  at the common cutoff, inclusively. Record receipt before or at verification.
  A ticker match alone establishes no link. The toolkit cannot authenticate
  your confirmation. Avoid conflicting mappings for share classes of one
  local issuer.
* Supply direct FX quotes in base currency per one unit of local currency.
  For a single-currency case supply `"fx": []`. The latest observation
  received by the cutoff wins. Different rates at that instant prevent a
  total. No inversion, interpolation or fallback to an older rate runs.
* The chosen price comes from the latest supplied session that opened by
  the cutoff. Its decision must be complete and the raw close must have
  positive volume, a valid mapping and an action review. A missing close
  or an open session leaves that position unresolved. If present, the
  calendar review must cover the local decision and common cutoff.
  Closes occur at different times. Verify each calendar's completeness.
* By default each close and FX observation must be at most 24 hours old.
  Tighten the limits with optional top-level `max_price_age_hours` and
  `max_fx_age_hours`, both integers from 1 through 24. A delayed receipt
  never resets observation age.

The calculation multiplies share quantity by the raw close, the venue's
`unit_scale` and the direct FX rate. Monetary results are decimal strings.
Issuer weights are percentages of the complete total. Under `withheld`,
inspect each position's `reason` and keep partial values separate. Missing,
stale or ambiguous evidence never becomes a zero valuation. Malformed
inputs return an error. Retain `input_id` and `venue_inputs` to compare
replays at the same instant.
