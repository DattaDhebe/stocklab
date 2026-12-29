# Record price forecasts before entry

Use this workflow to ask whether a **fixed external forecast** identified
profitable stocks. Each signal has an original screen, a probability or
abstention for every eligible listing, and a deadline before the next
opening. Keep the ordinary [top-three study](study.md) separate. The
forecast comparison cannot change the screener or approve a model.

Keep exports outside the forecast book. A dashboard, snapshot or
extra directory inside it would stop the next review. The CLI checks
for an existing forecast plan before creating those outputs. For a book
named `pilot.forecast-book`, save the dashboard beside it as
`pilot.stocklab.html`. Keep one writer per book.

Keep the [original build](snapshots.md#keep-a-replayable-build) for the full
experiment. The plan and economic captures must match the installed
calculation code. A mismatch blocks reservation and review. Keep the
external model identifier separate from this implementation identifier.

If you also have probabilities for a higher sale price and a positive
net result, [register a funded comparison](profit.md) with
`--profit-reference` before the first signal. The examples below use
the original direction-only format.

To preserve separate estimates for two longer holding periods, supply
[`--horizon-models`](horizons.md) at preparation. Both estimates follow
the direction model's original ranking. The five-session audit leaves
their performance ungraded.

## Store complete forecasts in less space

Add `--compress` to `prepare-forecasts` for a new study. To try it offline,
add the same flag to the demo command below. Python callers can pass
`compress=True` to `prepare_forecasts`. Plain JSON remains the default.
The plan fixes the format for the whole experiment. Keep existing books
and their original builds unchanged.

Each compressed reservation is one `.reservation.json.gz` file. It includes
the full screen, rejected listings, abstentions and original probabilities.
Keep the plan, the compressed files and the small JSON receipts together.
Gzip offers no confidentiality. Store the directory privately.

- Before recording, `forecast-status` with both inputs estimates
  `preflight.stored_bytes_estimate` using the current timestamp.
- After recording, `capacity.storage` reports original bytes, stored bytes,
  bytes saved and the percentage saved for elapsed reservations. A negative
  saving means gzip used more space. Status reads the receipt inventory.
- Run `review-forecasts` to check both byte counts and SHA-256 digests,
  decode each file and reconstruct the original decisions. The reader
  rejects extra gzip members, truncation and unexpected files. Local
  receipts alone cannot prove when a prediction was recorded.

The 16 MB file limit and 4 GB book limit apply to the full JSON, including
its final newline. Use the [capacity planner](forecast_capacity.md) to
budget separately for receipts and the prices needed to evaluate outcomes.
If collecting prices requires temporary files, include
[`--source-scratch-bytes` and `--source-metadata-bytes`](forecast_capacity.md#allow-for-temporary-files)
in the projection. A full set of forecasts can still run out of space
before the last outcome is due.

## Try an offline example

Use a new directory. This Python example works on Windows, macOS and Linux
after installation.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--format", "forecasts", "--market", "us", "--output", "practice")
status = lab("forecast-status", "--evidence", demo["evidence"], "--selector", "full",
             "--as-of", "2025-12-24", "--book", demo["book"], "--study-id", demo["study_id"])
print(status["current"], status["pending_outcomes"], status["capacity"])
review = lab("review-forecasts", "--evidence", demo["evidence"], "--selector", "full",
             "--as-of", demo["as_of"], "--book", demo["book"], "--study-id", demo["study_id"])
print(review["reservation_coverage"])
print(review["disjoint"]["direction"]["normal"]["scored"])
print(review["disjoint"]["economics_blocked_by"])
print(review["all"]["listing_continuity"]["rank"]["top_3"])
print(review["all"]["issuer_outcomes"]["normal"]["rank"]["top_3"])
```

The example generates six daily screens on fictional prices. The scores
alternate between 0.60 and 0.40. Its timestamps are fictional and the
example trains no model. Try `uk`, `japan` or `india` with a new output
folder. See [the results guide](shortlist.md) for the difference between a
correct forecast and a profitable sale.

## Count repeat picks

The fictional US example above has six recorded dates. The `rank`
list takes up to three scored names per date, including scores below
0.50. At normal costs the overlapping `all` schedule produces the
following counts.

```mermaid
flowchart LR
    A["12 offers across 6 dates"] --> B["5 distinct listings"]
    A --> C["5 unfilled"]
    A --> D["7 completed sales"]
    D --> E["5 after-cost wins"]
    D --> F["3 issuers with sales"]
    F --> G["1 issuer supplied 4 of the 7 sales"]
```

The win rate is 5/7. Giving each issuer with a sale equal weight
yields 66.7%. Leaving out each of the three issuers in turn gives
results ranging from 33.3% to 100%, with as few as three sales left.
These are overlapping simulations. The primary `disjoint` schedule
has just one completed sale in this list, so it cannot support that
comparison. Read [the counting rules](shortlist.md#check-how-often-the-list-changes)
before interpreting a high win rate.

## Trace a frozen pick

Use the same `review` from the example. To inspect the last dated decision,
run the following in the same Python session.

```python
audit = review["window_audit"]
last = audit["windows"][-1]
print(last["signal_date"], last["entry_utc"], last["matures_on"], last["registration"])
print(last["continuity"])
for selection in last["selections"]:
    print(selection["ticker"], selection["ranks"], selection["probability"], selection["outcomes"])
```

The CLI returns the latest ten elapsed dates in chronological order. Add
`--window-limit 0` for totals only, up to `--window-limit 100` for more dates,
or `--signal-date YYYY-MM-DD` for a particular elapsed signal. Display filters
preserve the study totals, `evidence_id` and `window_audit.sha256`. The digest
covers the full ordered collection, including omitted dates. Before adding
each mature selection, the audit checks the direction against the price
path and the simulated receipt against the listing, dates and cost scenario.

Each window records the exchange dates and UTC clocks for the signal,
recording deadline, next eligible opening and fifth decision. Check whether
the forecast was recorded, missed or still open. A missed date can mature
without a forecast. A pending pick has no outcome yet. An abstention can
belong to a recorded screen with empty shortlists.

The four ordered lists share one selection per issuer listing. Each selection
retains its original ranks and probability. A score of 0.50 meets the
direction threshold. Compare `outcomes.normal` and `outcomes.doubled` for
the price label, execution status, quantity, exit reason and after-cost
result. Only completed sales have `net_win`. Check
`disjoint.economics_blocked_by` before quoting portfolio comparisons.
Overlapping windows are included in `all`. Read [the outcome guide](shortlist.md)
for the exact denominators.

## Did a later price change the result?

A provider can deliver a missing close on the next day or correct a price
after the holding period ends. A forecast can therefore look better or worse
when you rerun the review. The original probability and rank stay fixed.

| Question | Known by each fifth decision | Known at the review cutoff |
| --- | --- | --- |
| How did non-overlapping picks do? | `due_date_comparison.disjoint` | `disjoint` |
| What happens if dates overlap? | `due_date_comparison.all` | `all` |
| What happened to this selection? | `due_date_outcomes` | `outcomes` |
| Which dates lacked usable evidence? | `due_date_session_gaps` | `session_gaps` |

Pending selections have null gap lists. A mature selection with an empty
list has no observed gaps in that view. Look at `window_audit.coverage`
for totals across all mature selections, even with `--window-limit 0`.
`selection_sessions` counts five dates per selected listing per signal.
A listing in multiple rankings contributes once per signal. Compare
`due_date_gap_sessions` with `gap_sessions` to see what changed since the
original decision. Each affected date counts once even with several reasons.

Use the same `review` object to inspect the complete non-overlapping sample.

```python
for cost in ("normal", "doubled"):
    print(cost, review["outcome_revisions"]["disjoint"][cost])
    for view in (review["due_date_comparison"], review):
        sample = view["disjoint"]
        print(sample["direction"][cost]["calls"]["brier"])
        if sample["economics"] is None:
            print(sample["economics_blocked_by"])
        else:
            print(sample["economics"][cost]["calls"]["net"])
```

Each cost schedule counts each mature selected listing once per date,
even when several lists include it. `changed` counts any difference in
the displayed grade, including timing. `direction_changed` includes moves
to or from unknown. `newly_completed` and `no_longer_completed` count
changes in sale availability. `net_win_flipped` requires a completed sale
in both views and a switch between positive and nonpositive net profit.
These counts can overlap. Display filters leave the totals unchanged.

For example, if the fifth close arrives on day six, the scheduled view
can still show an unresolved sale while the later view shows a win.
That is one newly completed sale and zero win reversals. Check
`revised_selection_outcomes` in `limitations` and trace the affected pick.
The counts cover the four frozen lists. A change to an unselected score
can still affect the broader `scored` direction statistics.

For one stock, `last_mature.due_date` shows the scheduled grade if
available. In `track_record.due_date`, compare `scored.changed` for
direction changes with `calls.changed` for changes to execution status
or net profit under each fee assumption. Existing filters continue to
use the review-time fields. Both views rely on the supplied receipt
history. They cannot establish independent custody or verified accuracy.

## Freeze the experiment

Start with a [dated evidence file](evidence.md) for a completed base
session. Supply the full warmup, a benchmark, local fees and a prospective
calendar through the final fifth close. Choose a new private directory.
Use the same selector, exchange, turnover floor and price units throughout.
The examples below use placeholders for local dates and digests.

Keep the [base evidence](evidence.md#keep-inputs-available-while-saving)
and any files supplied with `--profit-reference` or `--horizon-models`
available and unchanged until `prepare-forecasts` finishes.

```sh
stock-pick-lab prepare-forecasts --evidence base.evidence.json --selector full --as-of BASE_DATE --book pilot.forecast-book --windows 20 --cadence 5 --capital 100000 --model-id MODEL_SHA256 --trained-through TRAINING_DATE --rise-prior 0.48
```

- Pin the model artifact and its preprocessing settings with one SHA-256
  digest. Supply the last training date and the observed rise frequency on
  the original training sample. The example rate 0.48 is illustrative.
  Keep the model frozen for this experiment. Use a new study for a refit.
- Save the returned `study_id` separately. The plan binds the base inputs,
  schedule, model ID, settings, control policy and training prior. The
  software cannot authenticate the training dates or the model's origin.
- The first signal is the next session after the base. The default cadence
  is every five sessions. Use `--cadence 1` for daily signals. Both use a
  five-session horizon. Choose 1 to 2,000 original signal dates.
- Register the plan before the first signal opens. A plan file alone
  cannot establish registration. For a witnessed audit, arrange the
  external receipts below before collecting any scores.

## Check calendar coverage

Run this check before preparing a forecast book or when updating the
venue file. It reads the supplied schedule without fetching prices.

```sh
stock-pick-lab demo --format evidence --market japan --output sessions.json
stock-pick-lab forecast-calendar --evidence sessions.json --as-of 2025-12-24
```

This fictional calendar has five more dates. It covers the five-session
direction window. The 15-session swing window needs ten more dates and
the 90-session positional window needs 85. The demo uses artificial
weekdays, including December 25. Use a reviewed venue calendar for research.

- `entry` gives the very next supplied opening in local time and UTC.
  A new reservation must finish **strictly before** `complete_before_utc`,
  30 seconds before that opening. No later opening can replace it.
- `horizons` gives each terminal date and shortfall. `last_deadline_utc`
  is the last deadline that fits in the dates after the signal. A null
  value means too few dates remain. `last_supplied_deadline_utc` also
  considers past dates. These are planning limits, independent of the live clock.
- `missing_with_followup` counts any extra dates needed to start a
  separate five-session forecast at maturity. A follow-up is optional.
- `followup` compares the terminal decision with the next opening
  on the supplied calendar. It is null if the terminal date is missing.
  A missing next opening leaves `time_available` unknown. Even with
  five more sessions, the opening deadline can rule out recording.
- `reviewed_sessions` counts consecutive dates whose review was known
  at the signal and covers both opening and decision. A missing review
  is `unknown` and remains unverified. A review known to be pending or
  expired blocks recording for the affected five-session window. The
  file alone cannot prove all exchange sessions are present.
- Each horizon's `reviewed_windows` counts overlapping starts with an
  explicit review covering the signal decision and every following open
  and decision through maturity. `from_current_signal` identifies a
  window starting now. `first` and `last` show the corresponding local
  opening, UTC deadline and terminal date, or null if none qualify.
  The count respects the registration and cadence when a book is supplied.
  It ignores elapsed wall time and prior reservations. A different start
  after a review gap cannot substitute for a missed entry.

With a book, inspect `calendar` in `forecast-status` for the original
registration limits. A window has `registered: true` only on a scheduled
signal covered by that plan. Appending dates cannot expand a registration.
Each new reservation binds the next five dates and review information
visible at the signal. For longer forecasts this extends through the
earlier of session 90 and the original calendar end. Later receipts stay
outside that comparison. Keep the matching installed build for each book.

### Check an annual worksheet

Use `--worksheet` to find dates to investigate before requesting more
session evidence. The calendar file still controls every forecast. No
worksheet can insert an opening, assign hours or extend a review.

For an offline example, use `sessions.json` from the Japan demo above.
Run this Python in the same directory to make two **fictional** notices
and calculate their byte counts and checksums.

```python
import hashlib
import json

def year(number, closed):
    return dict(year=number, source_id="annual", weekdays=[1, 2, 3, 4, 5],
                closed=closed, special=[], hours_pending=[])

years = [year(2025, []), year(2026, ["2026-01-01"])]
trades = [{"source_id": "january", "from": "2026-01-01", "through": "2026-01-06",
           "dates": ["2026-01-02", "2026-01-05", "2026-01-06"]}]

def receipt(name, rows):
    original = json.dumps(rows, sort_keys=True).encode()
    return dict(source_id=name, sha256=hashlib.sha256(original).hexdigest(),
                bytes=len(original), received_at="2025-12-22T02:00:00Z")

sheet = dict(version=1, exchange="XTKS", timezone="Asia/Tokyo",
             calendar_id="fictional-weekdays-v1", assembled_at="2025-12-23T04:00:00Z",
             documents=[receipt("annual", years), receipt("january", trades)],
             years=years, trade_dates=trades)
with open("demo.worksheet.json", "x", encoding="utf-8") as out:
    json.dump(sheet, out)
```

```sh
stock-pick-lab forecast-calendar --evidence sessions.json --as-of 2025-12-24 --worksheet demo.worksheet.json
```

Look under `worksheet.horizons.swing`. The ten additional dates run
through January 15 in this example. Including a later five-session
follow-up takes the check through January 22. Only the first three
candidate dates also appear in the separate trade table. The actual
calendar still ends on December 31.

* Match the venue, time zone and calendar ID exactly. Supply up to 96
  [document receipts](evidence.md#attach-a-calendar-inventory) by
  `assembled_at`, no later than the signal. For real research retain the
  original documents separately and hash their actual bytes. The tool
  compares metadata and user-transcribed dates. It cannot authenticate
  the sources, detect every amendment or read documents for you.
* Each annual declaration lists regular ISO weekdays (Monday 1 through
  Sunday 7). Record closures, exceptional openings and special dates
  awaiting hours in mutually exclusive lists, including weekend exceptions.
  Use unique values in increasing order. Two declarations for one year
  must agree on every exception. Use `trade_dates: []` without a separate
  source. Otherwise provide every trade date in each inclusive range
  within one year. Settlement and mock dates cannot confirm openings.
* Check `missing_dates`, `unexpected_sessions` and `unresolved_dates`
  between the first and last supplied dates. Any conflict there withholds
  projections. Years without a declaration appear in `unchecked_years`.
  Future candidates stop at a missing year or a special date awaiting
  hours. A null `last_candidate` means no extension is needed or the
  worksheet cannot cover it. Check `missing_sessions` to distinguish them.
* Keep this optional file outside version control. The file limit is
  1,000,000 bytes. The output digest binds the worksheet and original
  calendar snapshot separately from the forecast registration.

### Check special hours

Version 1 checks dates only. To compare session times, set the worksheet
version to 2 and add a `special_hours` list. For each date in an annual
`special` list, cite a separate hours document in `documents`. The
following fictional entry uses a shorter class and a later market close.

```json
{
  "source_id": "hours-2025",
  "date": "2025-12-24",
  "open": "2025-12-24T09:00:00+00:00",
  "closes": {
    "early": "2025-12-24T12:00:00+00:00",
    "regular": "2025-12-24T13:00:00+00:00"
  },
  "history_ready_at": "2025-12-24T13:15:00+00:00"
}
```

Use UTC or the venue's actual offset on that local date. Supply at most
366 rows and 1 to 96 class identifiers per row. Check
`worksheet.special_hours` for missing or disputed hours. The session
must match the opening and latest close. Its decision must allow time
for daily data, and any explicit history time must agree. A mismatch
inside the supplied span withholds projections. A future unresolved
special date stops the projection before that date. Even a match
remains planning evidence and cannot change the registered calendar.

## Check the next deadline

Use `forecast-status` to check the next scheduled signal against the
current clock. The `calendar` section describes the evidence date.
After a missed opening, `recording_windows` shows the dates available
for the next signal in `recording`. When the schedule is exhausted,
`recording_windows` is null. Always check the recording state before
acting on the dates. An expired review can still block a reservation.

For each enabled horizon, check `missing_registered` first. A positive
number means the original calendar was too short. The terminal date and
follow-up fields stay null even if you supply more dates later. A disabled
horizon has no shortfall estimate. For example, a plan with 15 sessions
after its first signal and a five-session cadence has only ten left for
the second. Missing the first deadline leaves the second swing forecast
five sessions short. The original forecast stays missed.

```sh
stock-pick-lab forecast-status --evidence today.evidence.json --selector full --as-of SIGNAL_DATE --book pilot.forecast-book --study-id STUDY_SHA256
```

Use the completed session date on the exchange. The command reads the
plan and elapsed local receipts without grading or writing. For a
historical cutoff it ignores later scores. It reports the following.

- `current` is null on a day outside the schedule. Otherwise its state
  is `open`, `missed` or `recorded`. An open slot still needs a valid
  snapshot and a completed reservation. Clocks in this report use UTC.
- `recording` uses the live clock and the plan's cadence. For
  `wait_for_decision`, wait until `not_before_utc`. For `refresh_evidence`,
  load that completed signal date and check again. For `snapshot_required`,
  capture a fresh screen and run preflight. Resolve `calendar_unavailable`
  against the original review records. This warning takes precedence
  even before the decision if the known review blocks that window.
  With `schedule_exhausted`, there
  is no remaining slot. Never backdate a snapshot.
- `next_signal` gives the first scheduled session after the supplied
  date. `pending_outcomes` pairs each recorded signal with its fifth
  session. A scheduled maturity date cannot guarantee a usable price.
- `capacity` counts all candidates in elapsed reservations, including
  rejected listings, abstentions and outcomes still pending. Allow
  1,200,000 rows and 4,000,000,000 reservation bytes per book, whichever
  runs out first. Plans and completion receipts are separate. For example,
  5,000 candidates per day would use the row allowance in 240 sessions.
  Check disk space and allow for the per-file limit as well.

Use [forecast-capacity](forecast_capacity.md) to test a whole schedule
against the row allowance, retained records and projected storage.
The receipt inventory uses local counts, checksums and file sizes.
This catches accidental receipt edits. It cannot authenticate the records.
The full review checks open slots after reading all receipts. If the
deadline passes during scoring, rerun the review to obtain consistent
counts of open and missed dates.
Use `review-forecasts` to reconstruct the original population and verify
its markers. New books use version 2 completion receipts. Keep the
previous build for existing studies and start a new study after changing
the calculation code.

## Record each signal

After the declared local decision, capture the whole eligible and
excluded population. Include dates when nothing passes.

```sh
stock-pick-lab capture --evidence today.evidence.json --selector full --as-of SIGNAL_DATE --policy economic --limit 3 --capital 100000 --output today.snapshot.json
```

Check `forecast_input.within_limit` on the capture summary. An oversized
economic snapshot remains available for ordinary replay. Even a snapshot
that fits may exceed the reservation limit once the forecasts are added.

Have your model adapter read that snapshot and produce a private JSON file.
The prediction is the probability that the fifth closing price exceeds the
simulated entry price, conditional on a valid entry. Use this shape, replacing
the placeholders with the values from the original plan and snapshot.

```json
{
  "format": 1,
  "model_id": "MODEL_SHA256",
  "date": "SIGNAL_DATE",
  "record_sha256": "SNAPSHOT_RECORD_SHA256",
  "forecasts": [
    {"ticker": "XNAS:EXAMPLE", "issuer": "ACME", "probability": 0.57},
    {"ticker": "XNAS:OTHER", "issuer": "SECOND", "probability": null}
  ]
}
```

Include **every** original candidate, with exact ticker and issuer. Give
rejected listings a null probability. Null on a WATCH listing is an explicit
abstention. Never infer a probability from the stock's position in the list.

Optionally check the complete batch before writing. Pass both files to
`forecast-status`. The command checks the requested probabilities,
population, wrapped record size, capacity and time remaining.

```sh
stock-pick-lab forecast-status --evidence today.evidence.json --selector full --as-of SIGNAL_DATE --book pilot.forecast-book --study-id STUDY_SHA256 --snapshot today.snapshot.json --forecasts today.forecasts.json
```

Inspect `preflight.ready` and `preflight.blocked_by`. The snapshot expires
at the inclusive `complete_by_utc` time. The opening buffer uses a strict
`complete_before_utc` cutoff. Both apply. This check reserves no space or
time. The writer repeats the checks with its own timestamp and refuses a
batch exceeding capacity in full. Keep the original denominator intact.
Use `preflight.reservation_bytes_max` to budget for the start timestamp.
The writer may need seven more bytes than the preview if the preview
fell exactly on a whole second.

Keep the evidence, snapshot and submitted forecasts in place and
unchanged during preflight and throughout `reserve-forecast`, including
an exact retry. Each command checks its own inputs. A successful
preflight cannot protect files changed between commands.

```sh
stock-pick-lab reserve-forecast --evidence today.evidence.json --selector full --as-of SIGNAL_DATE --book pilot.forecast-book --study-id STUDY_SHA256 --snapshot today.snapshot.json --forecasts today.forecasts.json
```

Finish within five minutes of the original snapshot and strictly more than
30 seconds before the eligible opening. The recorder checks its clock
after input validation and compression, around each file write and
before and after removing the `.pending` marker. Time spent syncing
files and checking the new bytes, earlier file identities and interruption
marker counts toward the same deadline. A clock that moves backwards
also stops the attempt. Use one writer per book. These checks cannot
make external concurrent writes atomic.

The book stores the original snapshot, WATCH scores, four ordered lists
and a completion receipt. Keep the returned `reservation_id` for external
witnessing. An exact retry reads the completed pair without writing, even
after the deadline. A changed score fails.

Keep this directory private and dedicated to one study. Save exports,
demos, trial checkpoints and agent instructions in a separate directory.
Both the CLI and Python library reject these outputs inside a recognized
forecast book. After copying a book, check access permissions and run
`review-forecasts` with the original installation and study ID. An empty
reservation or receipt for an elapsed signal blocks status checks and new
reservations even if the other file survived the copy.

Each input or reservation file is limited to 16 MB. A mismatched pair, leftover
`.pending` marker or unrecognized file blocks grading. Preserve interrupted
attempts and investigate the original storage and clock evidence. Do not
delete markers, edit timestamps or backfill a missed forecast.

If an error says the reservation and receipt were already published,
preserve both files and the error. Investigate the inputs and publication
time before counting the forecast. A successful retry only confirms
that the files match. It cannot prove the forecast was timely.

## Audit as new sessions arrive

Save the returned `reservation_set_id` alongside the study ID. It binds
all recorded dates and receipt digests visible in this review. A newly
recorded forecast changes the set ID. A subsequent price correction alone
leaves it unchanged. Use the final set ID to [compare against this
book](stops.md#compare-against-recorded-forecasts). Witnessing still uses
the individual `reservation_id` for each date.

```sh
stock-pick-lab review-forecasts --evidence latest.evidence.json --selector full --as-of LATEST_DATE --book pilot.forecast-book --study-id STUDY_SHA256
```

Read `open_dates`, `missed_dates`, `pending_dates`, `decision_coverage` and `limitations`
before looking at accuracy. All elapsed original dates retain their place,
including unrecorded dates. Open slots count toward incomplete coverage.
They become missed when the recording deadline passes. Pending dates
count elapsed signals whose five-session horizon has yet to finish.
A missed mature window blocks the corresponding
economic comparison. The audit ID includes the outcome evidence and the
receipt inventory. Checking the same inputs twice leaves the files unchanged.

The CLI and the MCP server at startup check both the full and disjoint
counts against the elapsed venue calendar, even when `--window-limit 0`
hides all dates. Only mature recorded signals can contribute graded picks.
On displayed dates, `recorded_utc` comes from the original receipt and can
follow the signal decision. A completed sale's `label_available_at` must
fall between the fifth decision and the chosen review cutoff. For the
due-date comparison, both bounds are the fifth decision.

For an optional signed audit install the `witness` extra and add
`--receipts pilot.receipts.json --witness-key PUBLIC_KEY_HEX`. Use the
[study receipt format](study.md#receipt-contract) with this forecast plan's
ID. The signed capture field `record_sha256` must contain the **reservation ID**
returned after completion. A snapshot digest by itself omits the forecasts.
The witness must acknowledge each completed reservation at or after its
completion time and strictly more than 30 seconds before entry. Supply
one receipt for each recorded date, including pending windows. A witnessed
registration alone gives zero witnessed forecast dates.

A signature only establishes what the given key signed. Independently check
the key, clock, full list of experiments, model identity, data rights and
outcome provenance. Local files cannot prove that other books or receipts
were never discarded. All reported results remain research diagnostics.
