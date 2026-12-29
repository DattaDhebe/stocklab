# Will the forecast study fit?

A daily forecast can take up little space on its own. A useful study needs
every original candidate, including abstentions and failed listings, plus the
later prices needed to check the forecasts. Use `forecast-capacity` to
estimate those requirements before recording. It reads local evidence and
writes no files.

## Try a new study

Run in an empty folder after installing this checkout. These are invented
sizes for a fictional market. Choose your own storage assumptions for real work.

```sh
stocklab demo --format evidence --market uk --output planning.evidence.json
stocklab forecast-capacity --evidence planning.evidence.json --selector full --as-of 2025-06-30 --windows 40 --cadence 1 --reservation-bytes 30000 --source-bytes 200 --free-bytes 250000
```

The example plans 40 daily decisions. Seven full reservations fit before
the next one exceeds the available space. Seven records consume 224,336
bytes including receipt allowances. The remaining space can hold all
102 assumed source updates through the last 90-session terminal and five
further sessions. These quantities describe a storage scenario.

| Period | Dates with space through the terminal session | Non-overlapping dates |
| --- | ---: | ---: |
| Five sessions | 7 | 2 |
| 15 sessions | 7 | 1 |
| 90 sessions | 7 | 1 |

The seven 90-session windows overlap. They cannot establish seven independent
results. Compare the estimate with a different budget, then check how
[the actual book](forecasts.md) handles late records and unpriced sales.

## Allow for temporary files

A price update might need a working copy while an importer checks it.
The copy can be deleted before the next forecast is recorded. A manifest
kept with each update uses space for the rest of the study.

Try the same fictional UK case with 50 bytes of retained metadata per
update and 5,000 bytes of temporary workspace.

```sh
stocklab forecast-capacity --evidence planning.evidence.json --selector full --as-of 2025-06-30 --windows 40 --cadence 1 --reservation-bytes 30000 --source-bytes 200 --source-metadata-bytes 50 --source-scratch-bytes 5000 --free-bytes 250000
```

| Per-session assumptions | Forecasts that fit | Price updates that fit | 90-session terminals covered |
| --- | ---: | ---: | ---: |
| 200 bytes of prices | 7 | 102 | 7 |
| Add 50 bytes of metadata | 7 | 102 | 7 |
| Also reserve 5,000 temporary bytes | 7 | 82 | 0 |

In the last case the seven forecasts and 82 updates use 244,836 bytes.
The next update needs 5,250 bytes at once. Only 5,164 are free. The
86-byte shortfall blocks price collection before the first long-term
outcome, even though the final 250-byte file would fit.

Both options require `--source-bytes`. Use nonnegative whole bytes.
Include only costs you have not already reserved. Temporary space becomes
available after each successful update, before the forecast and receipt.
With `--source-free-bytes`, that space belongs to the separate evidence
budget. Today's existing source costs nothing extra.

With either option, inspect these fields in `projection`.

- `source_growth_bytes` includes `source_metadata_growth_bytes`.
  Temporary workspace adds no retained bytes.
- `source_peak_bytes` is the most space occupied by new evidence and
  workspace together. `combined_peak_bytes` includes new forecast
  records and receipts present at the same time. Both peaks describe
  successful steps only.
- `source_limit_date` and `source_shortfall_bytes` identify the first
  price update that cannot fit and how many more bytes that one update
  needs. These fields are null if no price update ran out of space.
  `first_limit_date` may be earlier if forecasts filled the book first.
  Check `blocked_by` for `source_scratch_space` when only temporary space
  is short, or `source_space` when even the retained files exceed the budget.

For MCP, pass `source_metadata_bytes` and `source_scratch_bytes` to
`forecast_capacity`. These inputs affect planning only. The tool cannot
change the registered calendar or any retained forecast.

## Compare compressed storage

Suppose the same 30,000-byte original fits in an 8,000-byte gzip file. Set
both sizes to model this assumption. The command leaves the study untouched.

```sh
stocklab forecast-capacity --evidence planning.evidence.json --selector full --as-of 2025-06-30 --windows 40 --cadence 1 --reservation-bytes 30000 --stored-bytes 8000 --source-bytes 200 --free-bytes 250000
```

Under this assumption **24 records fit**, using 241,152 bytes including
receipt allowances. That leaves room for only 44 daily source updates.
None of the 90-session windows can reach its terminal date on this budget.
Adding `--source-free-bytes 30000` gives prices a separate budget and makes
room for all 24 terminal dates. Actual gzip sizes depend on the records.

Compression changes the disk estimate. The per-file and full-study limits
still count the complete original bytes, including the final newline.
To store compressed reservations, choose `--compress` when preparing a new
forecast book. Existing books keep the format chosen at registration.

### Measure the savings on a fictional book

The six daily reservations in each [offline demo](forecasts.md#try-an-offline-example)
gave these results on Windows with Python 3.11.9 and zlib 1.3.1. Each row
compares the same records before and after compression. All 24 reservations
passed full review. The measurements exclude the plan, receipts and price
history. Records and library versions can change the ratio.

| Fictional market | Original bytes | Gzip bytes | Space saved |
| --- | ---: | ---: | ---: |
| India | 88,083 | 23,873 | 72.90% |
| Japan | 91,601 | 24,324 | 73.45% |
| UK | 90,302 | 24,485 | 72.89% |
| US | 89,287 | 24,189 | 72.91% |

To measure your installation, run this in Python after installing StockLab.
The example uses a temporary directory and deletes only its own fictional files.

```python
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

def stocklab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

with TemporaryDirectory() as folder:
    for venue in ("india", "japan", "uk", "us"):
        demo = stocklab("demo", "--format", "forecasts", "--compress",
                        "--market", venue, "--output", str(Path(folder) / venue))
        report = stocklab("review-forecasts", "--evidence", demo["evidence"], "--selector", "full",
                          "--as-of", demo["as_of"], "--book", demo["book"], "--study-id", demo["study_id"])
        print(venue, report["recorded_dates"], report["capacity"]["storage"])
```

## Check a retained book

Supply the same selector, turnover filter and evidence through at least
the latest recorded signal. The stored study determines cadence and window
count. Omit both options. The command verifies the original records, including
the candidate population, timing and receipts. It rejects a stale view that
would hide an existing reservation.

```sh
stocklab forecast-capacity --evidence latest.evidence.json --selector full --as-of YYYY-MM-DD --book pilot.forecast-book --study-id STUDY_SHA256 --free-bytes 200000000 --source-bytes 250000 --source-free-bytes 100000000
```

- A **new study** starts on the supplied venue session after the selected
  close. `--windows` takes 1 to 2,000 signals and `--cadence` takes 1 or 5
  sessions, defaulting to 5. The clock is hypothetical. Historical planning
  cannot make a past reservation valid.
- A **saved study** uses the actual startup clock after verifying its files.
  A missed date keeps its place, including in the non-overlapping schedule.
  Estimates for the two longer periods require the original horizon models.
  Added dates cannot expand their registration. Refresh the server after
  a deadline or when the underlying data changes.
- `--candidate-rows` counts all candidates per decision. It must cover at
  least the largest recorded population and the current cross section.
  Omit it to use the larger of those two counts. Future listings can increase it.
- `--reservation-bytes` includes the complete original record and its
  final newline. If omitted, the planner uses the largest verified record
  or the per-file limit when there is no record. It budgets another 2,048
  bytes per receipt. Use `preflight.reservation_bytes_max` from
  [forecast-status](forecasts.md#check-the-next-deadline) for a current estimate.
- `--stored-bytes` estimates one gzip file before the receipt allowance.
  Use it for a proposed study or a book registered with compression. For
  a compressed book with both size options omitted, the planner uses the
  largest observed original and the largest stored file independently.
  With no recorded size, or when only the original size is supplied, it
  allows 65,536 extra bytes per record for possible gzip expansion.
  `assumptions.stored_basis` identifies which estimate was used.
- `--free-bytes` means usable additional space after existing files, the plan,
  backups, temporary writes and a safety margin. Omit it to test internal
  limits alone. The tool never reads the host's free-space counters.
- `--source-bytes` estimates new evidence retained per future venue session,
  including sessions between forecasts. Omission excludes source growth.
  Use `--source-free-bytes` for a separate evidence budget. Otherwise each
  source uses the shared budget before that session's reservation.

## Read the output

`schedule` divides planned dates into recorded, missed, unavailable,
additional and storage-constrained dates. `projection.blocked_by` and
`first_limit_date` explain where the budget runs out. Separate the internal
row and reservation-byte limits from the space for all retained files.

For compressed books, `inventory.storage` compares the verified original
and stored reservation totals. `projection.new_reservation_bytes` counts
the additional originals toward the study limit. `projection.new_stored_bytes`
estimates the gzip files on disk. `projection.book_growth_bytes` adds the
receipt allowances. `stored_file_limit` flags an estimate larger than the
reader's maximum stored file size, the lesser of the assumed original size
and 16,000,000 bytes plus a 65,536-byte allowance for gzip overhead.

For each horizon, `with_terminal` counts the recorded or projected signals
that could have a terminal observation. `outside_calendar` and
`missing_source` account for the rest. `with_followup` requires five more
supplied sessions for a possible new study. A calendar date cannot establish
a valid price, order, exit, review interval or a profitable outcome.
Check `reviewed_sessions` and [the venue calendar](forecasts.md#check-calendar-coverage).
Only a replay can evaluate the received evidence.

## Is there time to record another signal?

For each horizon, `with_followup` counts windows with five additional
sessions covered by the calendar and storage estimate. That count equals
`with_followup_time` plus `followup_too_late`. The first counts dates
when the terminal decision falls strictly before the next opening minus
30 seconds. The second counts dates where recording is already closed
at the decision. Both counts include past windows. For a registered
study, use `forecast-status` to check which signal you can record now.

For example, suppose the next session opens at 00:00:20 local time.
The recording deadline is 23:59:50 on the preceding day.

| Terminal decision | Time available under the clock rule |
| --- | --- |
| 23:59:49.999999 | One microsecond, with no assurance of finishing |
| 23:59:50 | None |
| 23:59:51 | None |

Use the [forecast calendar](forecasts.md#check-the-next-deadline)
to see the exact UTC clocks. A separate signal at maturity needs a
previously prepared schedule, current reviews, data and an actual
reservation before its deadline. Starting a new plan at maturity
makes the following session its first signal.

For an agent, enable the [read-only capacity tool](agents.md#compare-forecasts-and-recent-reports).
Record `projection_id` with your assumptions. A changed budget can change
the projection without changing the original forecasts.
