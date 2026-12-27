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

For each horizon, `with_terminal` counts the recorded or projected signals
that could have a terminal observation. `outside_calendar` and
`missing_source` account for the rest. `with_followup` requires five more
supplied sessions for a possible new study. A calendar date cannot establish
a valid price, order, exit, review interval or a profitable outcome.
Check `reviewed_sessions` and [the venue calendar](forecasts.md#check-calendar-coverage).
Only a replay can evaluate the received evidence.

For an agent, enable the [read-only capacity tool](agents.md#compare-forecasts-and-recent-reports).
Record `projection_id` with your assumptions. A changed budget can change
the projection without changing the original forecasts.
