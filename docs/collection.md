# Add observations to a dated market history

Use `extend-evidence` with authorized local [evidence exports](evidence.md).
It combines two version 1 JSON files for one venue. Keep each import and its
result private. The importer never connects to a provider.

For reviewed RSS and Atom snapshots, use [import-news](news_feeds.md).
Both commands check input bytes again before publishing the new file
and before accepting an identical retry. Use stable regular files on a
local filesystem that supports hard links. These checks cannot lock out
a writer after the final check. Close active exports first.

## Try a repeated export

Run in an empty directory. These commands use fictional Japanese prices.

```sh
stock-pick-lab demo --format evidence --market japan --output base.evidence.json
stock-pick-lab extend-evidence --base base.evidence.json --batch base.evidence.json --output next.evidence.json
stock-pick-lab extend-evidence --base base.evidence.json --batch base.evidence.json --output next.evidence.json
```

The first command after generation writes a normalized manifest. All
claims were present in the base. The retry reports `written: false`,
`added: 0` and `updated: 0`. An existing output with different bytes
stops the import. Keep an original copy of both exports. A file digest
identifies those bytes and cannot establish when they were received.

## Connect an incremental export

1. Export through the last completed session. Include the expected sessions
   even when the feed missed a price. Use the actual receipt clocks and review
   times. Keep any prospective calendar for a [study](study.md) in a separate
   planning copy. The final decision in the base defines the protected cutoff.
2. Supply the same profile in the batch, including all non-array fields.
   The arrays can contain only additions, overlap earlier dates or repeat the
   entire history. Omit an array if unchanged. Order sessions by ascending
   date. Overlapping sessions must match, subject to the review rule below.
3. Use a new output file. Reuse that same name only for an identical retry.
   Use the result as the next base after reviewing the report.

```sh
stock-pick-lab extend-evidence --base day1.evidence.json --batch incoming.evidence.json --output day2.evidence.json
stock-pick-lab data-health --evidence day2.evidence.json --as-of 2025-12-31 --selector full
```

For each supplied array, `groups` reconciles received rows to new,
repeated and, where applicable, supplemented rows relative to the base.
The top-level added and updated counts describe this write. Inspect
`health.rows` separately for price observations visible at the new cutoff.
A newly added row may be excluded, unresolved or still awaiting its receipt.
`gaps` groups missing or unresolved observations into runs of expected
sessions by ticker, including benchmark and sector indices. Verify conflicts
and issuer history before requesting a re-export. No absent price is filled
with zero or a previous close.

## Corrections and conflicts

- Entry reviews have a separate receipt history. A new claim reviewed
  at or before the last base decision can change an earlier pick even
  when the price history is identical. Preserve the old study and start
  a separate one for that correction. Equivalent retries and genuinely
  later reviews remain valid.
- A revised price needs a new revision and a later receipt. Two competing
  claims for the same version stay unresolved. Identical claims with the
  same timestamp expressed in different offsets count as repeats.
- An overlapping session may gain its first action review. An existing
  dividend may gain a payment date and settlement receipt. Earlier terms
  cannot be replaced. Changes that alter the base decision digest fail.
- Calendar amendments, profile changes and corrected historical timestamps
  require a new source history and a separate study. Retain both versions.
  A ticker with competing issuer mappings is withheld from ranking.
- This in-memory adapter limits each input and the normalized output to
  64 MiB. It needs a destination filesystem that supports hard links for
  publishing a complete file without overwriting another writer. Use bounded
  windows with sufficient warmup for larger collections.

The importer can reconcile supplied data only. Compare its gap list with
an independently reviewed exchange calendar, history of membership, action
inventory and provider receipts before interpreting any result.
