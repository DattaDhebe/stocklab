# Record price forecasts before entry

Use this workflow to ask whether a **fixed external forecast** identified
profitable stocks. Each signal has an original screen, a probability or
abstention for every eligible listing, and a deadline before the next
opening. Keep the ordinary [top-three study](study.md) separate. The
forecast comparison cannot change the screener or approve a model.

Keep the [original build](snapshots.md#keep-a-replayable-build) for the full
experiment. The plan and economic captures must match the installed
calculation code. A mismatch blocks reservation and review. Keep the
external model identifier separate from this implementation identifier.

## Try an offline example

Use a new directory. This Python example works on Windows, macOS and Linux
after installation.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))

demo = lab("demo", "--format", "forecasts", "--market", "us", "--output", "practice")
review = lab("review-forecasts", "--evidence", demo["evidence"], "--selector", "full",
             "--as-of", demo["as_of"], "--book", demo["book"], "--study-id", demo["study_id"])
print(review["reservation_coverage"])
print(review["disjoint"]["direction"]["normal"]["scored"])
print(review["disjoint"]["economics_blocked_by"])
```

The example generates six daily screens on fictional prices. The scores
alternate between 0.60 and 0.40. Its timestamps are fictional and the
example trains no model. Try `uk`, `japan` or `india` with a new output
folder. See [the results guide](shortlist.md) for the difference between a
correct forecast and a profitable sale.

## Freeze the experiment

Start with a [dated evidence file](evidence.md) for a completed base
session. Supply the full warmup, a benchmark, local fees and a prospective
calendar through the final fifth close. Choose a new private directory.
Use the same selector, exchange, turnover floor and price units throughout.
The examples below use placeholders for local dates and digests.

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

## Record each signal

After the declared local decision, capture the whole eligible and
excluded population. Include dates when nothing passes.

```sh
stock-pick-lab capture --evidence today.evidence.json --selector full --as-of SIGNAL_DATE --policy economic --limit 3 --capital 100000 --output today.snapshot.json
```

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

```sh
stock-pick-lab reserve-forecast --evidence today.evidence.json --selector full --as-of SIGNAL_DATE --book pilot.forecast-book --study-id STUDY_SHA256 --snapshot today.snapshot.json --forecasts today.forecasts.json
```

Finish within five minutes of the original snapshot and strictly more than
30 seconds before the eligible opening. A receipt requires a completed
write and a second clock check. The command reuses an identical completed
reservation and refuses changed scores. It stores the original snapshot,
WATCH scores, four ordered lists and completion receipt in the book. Keep
the returned `reservation_id` for external witnessing.

Keep this directory private and dedicated to one study. Each input or
reservation file is limited to 16 MB. A mismatched pair, leftover
`.pending` marker or unrecognized file blocks grading. Preserve interrupted
attempts and investigate the original storage and clock evidence. Do not
delete markers, edit timestamps or backfill a missed forecast.

## Audit as new sessions arrive

```sh
stock-pick-lab review-forecasts --evidence latest.evidence.json --selector full --as-of LATEST_DATE --book pilot.forecast-book --study-id STUDY_SHA256
```

Read `missed_dates`, `pending_dates`, `decision_coverage` and `limitations`
before looking at accuracy. All elapsed original dates retain their place,
including unrecorded dates. A missed mature window blocks the corresponding
economic comparison. The audit ID includes the outcome evidence and the
receipt inventory. Checking the same inputs twice leaves the files unchanged.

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
