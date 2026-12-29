# Audit a prospective five-session study

A local replay can be assembled after prices are known. This workflow adds
an independently pinned plan, a fixed schedule and signed statements from
an external witness. It checks whether the supplied records match those
statements. It cannot establish the witness's independence, the accuracy of
its clock, the legitimacy of a feed or whether other studies were discarded.

Use the standard [archive review](archive.md) for historical or incomplete
series. A signed study requires a separate witness service or reviewer
that you already trust. The CLI has no signing key, sends nothing and
never publishes a result.

Study, forecast and stop plans use the same 2,000,000-byte limit.
StockLab checks the serialized plan, including the final newline, and
reads it back in memory before creating its file or forecast directory.
The Python study builder takes its costs and benchmark from the loaded
evidence. Keep the [source file](evidence.md#keep-inputs-available-while-saving)
available and unchanged until `prepare-study` finishes. To change those
terms, prepare a new evidence file and plan.

## Freeze the plan

Use a version 1 [evidence manifest](evidence.md) containing the warmup,
a benchmark, a fee assumption, and a prospective calendar through the
final exit. The calendar must specify opening, close and decision times.
Future prices are unnecessary. A synthetic example checks only this step.

```sh
stock-pick-lab demo --market us --format evidence --output example.evidence.json
stock-pick-lab prepare-study --evidence example.evidence.json --selector full --as-of 2025-12-15 --windows 2 --output pilot.study.json
```

The first signal is the session immediately after the base date. Further
signals occur every five sessions. Each has five later sessions, including
its exit date. The plan binds the base evidence digest, calendar times,
selector, benchmark, turnover floor, fees, capital and policy versions.
When the source uses [itemized charges](charges.md), inspect the plan's
`charges` schedule. Its `cost_bps` setting is zero to avoid charging twice.
The primary test is the top three. Preserve the exact study file and its
`study_id` (SHA-256 of the file bytes including the final newline) separately.
Registration remains incomplete until the witness has recorded that ID
at or after the base decision and strictly before the first signal's open.

Use a private directory for real inputs. Agree on the plan, controls,
study length, data rights, timestamp process and treatment of amendments
before collecting any signal. Verify the witness's **public** key and
study ID independently of the submitted receipt file. Never supply private
keys. A changed calendar or missed deadline invalidates this audit.
Retain the failed study when recording a replacement plan.

## Record every signal

After each configured decision, run [capture](snapshots.md) with the same
settings. Include abstentions. For example, adapt this command to the actual
session and save a new file each time.

```sh
stock-pick-lab capture --evidence day.evidence.json --as-of 2025-12-16 --selector full --limit 3 --policy economic --output first.snapshot.json
```

Have the witness record the study ID, signal date and `record_sha256`
from the capture before the next session opens. It must only acknowledge a
single original record per scheduled date. The observed time must be at or
after capture and strictly before the following opening. The example dates
are historical and cannot acquire genuine prospective receipts now.

## Receipt contract

The witness uses [Ed25519](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/)
to sign one of the following ASCII strings with no trailing whitespace.
Replace each field in braces. The times use UTC and an explicit `+00:00`
offset, seconds and optionally one to six fractional digits. The exact
spelling is signed.

```text
stock-pick-lab/study-v1/{study_id}/registration/{seen_utc}
stock-pick-lab/study-v1/{study_id}/capture/{date}/{record_sha256}/{seen_utc}
```

The local receipt file has this shape. The placeholders are deliberately
invalid. Include one capture entry per scheduled date. Digests and the raw
32-byte public key use 64 lowercase hex characters. A signature uses 128.

```json
{
  "format": 1,
  "study_id": "<pinned study ID>",
  "registration": {"seen_utc": "<time>", "signature": "<hex>"},
  "captures": [
    {"date": "<YYYY-MM-DD>", "record_sha256": "<capture digest>",
     "seen_utc": "<time>", "signature": "<hex>"}
  ]
}
```

## Check a completed study

Install the optional verifier from the project checkout. Run the second
command with your own files, pinned values and the plan's exact last exit.
Use the same selector and turnover floor. Keep any later corrections for a
separate sensitivity analysis.

```sh
python -m pip install ".[witness]"
stock-pick-lab review-study --evidence complete.evidence.json --selector full --as-of 2025-12-30 --study pilot.study.json --study-id PINNED_ID --receipts pilot.receipts.json --witness-key PUBLIC_HEX --snapshots first.snapshot.json second.snapshot.json
```

The audit checks all scheduled dates and reproduces each selection. Examine
`normal.picks` for completed, unfilled, skipped and unresolved counts.
The hit rate counts strictly positive after-cost fills among completions.
Review [original decision coverage](archive.md#check-original-decision-coverage)
even if every selected fill resolved. The `incomplete_decision_coverage`
limitation means at least one recorded screen had missing or unreliable
inputs. A witnessed abstention can reflect a late stock or benchmark receipt.
Keep the original signal and its gaps visible when evaluating the study.
Check `schedule_comparison` for both cost scenarios, including same-date
eligible, trend, deterministic random, cash and benchmark controls. Read
the separate `shared_cash` report for funded exposure and drawdown. A
higher hit rate can still accompany losses. Inspect the uncertainty and
dependent observations before drawing conclusions.

## Compare prices at two cutoffs

Suppose the fifth session ends on Friday. A corrected closing price
arrives on Monday, before the end of a longer study. Which price
should a reader expect to see?

| Output under `normal` or `doubled` costs | Evidence used for the sale and benchmark |
| --- | --- |
| `due_date_comparison` | Prices available by that window's scheduled fifth decision. Friday's first price remains in the example. |
| `schedule_comparison` independent positions | Prices available by the final study decision. This includes Monday's correction. |
| `schedule_comparison` shared cash | The original funded simulation using scheduled decisions. Use this for exposure and drawdown. |

Both independent views keep the original signals, quantities planned
under each cost schedule, and matched controls. If the first usable
price arrives late, the earlier comparison can remain unresolved.
Look for `normal_due_incomplete_outcomes`, `normal_due_incomplete_controls`
and `normal_due_incomplete_benchmark`, and their doubled-cost equivalents.
Compare `comparisons.top_3.benchmark.matched_windows` and
`excluded_windows` before interpreting any change in excess returns.

`due_date_comparison.evidence_id` binds every original snapshot to
the evidence visible at its fifth decision, in schedule order. The
identifier can change when an observation reaches a later window even
if the earlier simulated sale stays the same. A standalone archive
review has no registered study schedule and omits this extra view.

The result keeps `verified_forward` and `verified_accuracy` false. The witness
acknowledges the plan and original screens only. Check outcome prices and
settlement receipts separately, including after the last capture. Signed
statements do not certify membership, local charges, action inventories,
complete trial history or original prices. The 80% hypothesis needs
independent evidence. No model is promoted by this workflow.
