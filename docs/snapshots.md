# Save a screen and check it later

Capture from the CLI to keep the original ranking, including stocks that missed the shortlist. To let a client inspect one result, start the server with `--snapshot signal.snapshot.json`. It verifies and evaluates the record once at startup. The read-only `evaluate_forward()` tool accepts no paths.

Try a synthetic example in a trusted private directory. The demo counts weekdays and ignores exchange holidays.

```sh
stock-pick-lab demo --output demo.csv
stock-pick-lab capture --data demo.csv --as-of 2025-12-24 --benchmark INDEX:NIFTY50 --limit 3 --horizon 5 --cost-bps 20 --output signal.snapshot.json
stock-pick-lab evaluate --data demo.csv --as-of 2025-12-26 --benchmark INDEX:NIFTY50 --snapshot signal.snapshot.json
stock-pick-lab evaluate --data demo.csv --as-of 2025-12-31 --benchmark INDEX:NIFTY50 --snapshot signal.snapshot.json
```

The first check returns `pending` with three sessions remaining. The second evaluates exactly the first five observed exchange sessions after the original cutoff. See [the replay rules](replay.md) for entry prices, costs, exits and missing outcomes. Compare `picks` with `watch_pool` and check `unresolved` and `skips` before quoting a hit rate.

For your own records, capture after a completed session. Later, supply an expanded CSV that preserves all previous observations. Keep the same exchange, benchmark and minimum turnover. The check rebuilds the original candidates and compares a digest of the selected venue and benchmark rows through the cutoff. Changed history, settings or ranking invalidate the comparison. Save revised data as a separate study.

For the [economic policy](economics.md), use `capture --policy economic` on CSV or supply [dated evidence](evidence.md). Keep the same selector and manifest profile for evaluation. Record format 2 includes budgets, prior volume and the original stop. Each decision uses the recorded calendar decision time. Evaluation projects the same prefix before joining later raw prices. A later correction can affect the outcome without rewriting an earlier ranking. To review multiple compatible records, see [archive review](archive.md).

When using `--evidence`, keep the [original file](evidence.md#keep-inputs-available-while-saving)
in place and unchanged until `capture` finishes. Load a separate,
updated file for a later evaluation.

**Keep the JSON private.** It includes prices, features and rejection reasons for every listing. Capture creates a new file only, requesting owner-only permissions on POSIX. On Windows, use a folder with restricted access. Keep an independent dated copy if provenance matters. A local timestamp and checksums can be regenerated. They cannot prove when a screen was made, establish a genuine forward study or verify future accuracy.

## Find gaps before scoring

When a price is wrong, a provider can repair the record more easily if you
give them the exact session and instrument. Use this example with fictional
prices in a new directory. It checks five scheduled sessions per original
pick and keeps the index separate.

```sh
stocklab demo --format evidence --market us --output prices.json
stocklab capture --evidence prices.json --as-of 2025-12-24 --selector full --policy economic --output original.snapshot.json
stocklab audit-forward --evidence prices.json --as-of 2025-12-30 --selector full --snapshot original.snapshot.json
stocklab audit-forward --evidence prices.json --as-of 2025-12-31 --selector full --snapshot original.snapshot.json
```

Read `picks[].sessions` in date order. The top-level `counts` cover all five
slots for each selection. The benchmark has its own counts.

| Status | What to check |
| --- | --- |
| `observed` | A matching receipt was visible by the review cutoff. A zero share count can still prevent a fill. |
| `missing` | The scheduled decision passed without a visible observation. |
| `future` | The scheduled decision has yet to occur. Later reports stay hidden. |
| `unscheduled` | The supplied calendar ends before this slot. No date is guessed. |
| `invalid` | A visible original or correction has invalid prices, volume or both. Check `reasons`. |
| `withdrawn` | The latest valid revision withdrew the observation. |
| `conflict` | The revisions, issuer or listing could not be reconciled, or the source explicitly disputed a receipt. |

Only `observed` has a receipt timestamp. One corrupt correction prevents
falling back to an earlier price on the same date. Every other session
remains visible. An audit never emits a partial price history, outcome or
accuracy estimate. The `complete` flag covers selected receipts and any
configured benchmark. An empty selection cannot establish coverage.

An explicit [provider dispute](evidence.md) counts as a price conflict
even if the numbers match another receipt. The audit withholds the price
from the time the dispute became visible. A simulated sale requiring
that price stays unresolved at both cost levels.

Use the original selector and turnover floor. The audit checks the saved
decision and its calendar first. Changed original history, malformed clocks,
unassignable dates and invalid settings can stop the whole audit. Inspect
the provider's records before running `evaluate` against a valid manifest.
Its `session_audit` uses the same receipt checks alongside the simulation.
An early sale can remain observable despite a later gap in the five dates.

## Compare one economic screen

Use a new private folder. This example reviews a fictional Japanese screen
one session before its evaluation date and again at the fifth decision.

```sh
stock-pick-lab demo --format evidence --market japan --output jp.evidence.json
stock-pick-lab capture --evidence jp.evidence.json --selector full --as-of 2025-12-24 --policy economic --output jp.snapshot.json
stock-pick-lab evaluate --evidence jp.evidence.json --selector full --as-of 2025-12-30 --snapshot jp.snapshot.json
stock-pick-lab evaluate --evidence jp.evidence.json --selector full --as-of 2025-12-31 --snapshot jp.snapshot.json
```

First compare `capture_timing.captured_utc` with `next_open_utc`.
An exact opening timestamp counts as late. `at_or_after_horizon` is
null if the original record lacked the fifth decision clock. The
[archive review](archive.md#when-were-the-picks-saved) groups the
original results by timing. A late capture can still describe a
historical replay. A local clock cannot prove a forward prediction.

Next read `diagnostic_status` and `diagnostic_blockers`. A screen can
reach `status="evaluated"` even when a missing price affected the original
ranking, or an exit remains unresolved.

| Diagnostic status | Interpretation |
| --- | --- |
| `unavailable` | The agent has no snapshot configured. |
| `pending` | More sessions are required. The economic comparison has no results yet. |
| `incomplete` | At least one coverage, costs, benchmark or outcome check failed, or a scenario had no completed fills. Report the reasons and the partial counts. |
| `diagnostic_only` | This local replay can describe the recorded screen. Its capture time and performance are unverified. |

For an economic snapshot, inspect these fields together.

1. `decision_coverage` checks the original candidates at the original
   cutoff. A late price today cannot repair a missing price then.
2. `normal.picks` and `doubled.picks` count strictly positive net results
   over completed fills. Show wins, completed, unresolved, skipped and
   unfilled counts. Inspect `mean_trade_net_pct` alongside `hit_rate_pct`.
   The Wilson interval can understate uncertainty for correlated stocks.
3. Compare `eligible_pool`, `vs_eligible_pool` and `vs_benchmark` within
   each cost scenario. Check `benchmark_coverage` and `matched_windows`.
   A benchmark observation by itself cannot establish a matched result.
   A null difference is unknown. One date cannot measure portfolio
   drawdown or provide evidence of a repeatable edge.

The original `summary` remains the normal-cost result. The historical CSV
target experiment uses its own picks and watch-pool measures. For a
shared account and several dates, run a [scheduled archive review](archive.md).
All local evaluations report `verified_forward=false` and
`verified_accuracy=false`.

## Keep a replayable build

Current screens calculate stop and target boundaries from exact decimal
price ratios. A stock right on the 10% risk limit can differ from an older
screen calculated with floating-point subtraction. Replay older economic
records with their original build. Keep the original CSV screen and wheel
together too, since recomputing a boundary can change a historical pick.

Save a trusted wheel in a new private folder **before** the first capture.
Keep the wheel, Python version, dependency versions, original evidence and
study receipts together. Use a fresh environment if you need to install a
different release. This example builds the current checkout, records a
fictional screen and compares its calculation code with the saved wheel.

```sh
python -m pip wheel --no-deps --wheel-dir dist .
python -m pip install --force-reinstall --no-deps dist/stock_pick_lab-0.3.0.dev0-py3-none-any.whl
stock-pick-lab demo --format evidence --market us --output practice.evidence.json
stock-pick-lab capture --evidence practice.evidence.json --as-of 2025-12-24 --selector full --output practice.snapshot.json
stock-pick-lab verify-release --record practice.snapshot.json --wheel dist/stock_pick_lab-0.3.0.dev0-py3-none-any.whl
```

Use the wheel filename for your version. The install command assumes
you have already [installed the dependencies](../README.md). Give each
build a separate folder, including multiple builds with the same version.
Do not overwrite the earlier copy.

The offline `verify-release` command also accepts a [study plan](study.md)
or the `plan.study.json` file from a [forecast book](forecasts.md).
It reads local files without installing, importing or extracting the archived code.
Inspect both flags in a successful JSON response.

| Result | What to do |
| --- | --- |
| `record_matches_wheel` is true | This wheel has the same replay modules and release identifier as the record. Keep its `wheel_sha256` with your independent inventory. |
| `installed_matches_record` is true | The currently loaded evaluator matches the saved identifier. The usual data, calendar and receipt checks still apply. |
| Either flag is false | Identify the original trusted build before continuing. Keep other builds and their results separate. |
| Missing identifier or invalid file | Preserve the original. Older unpinned economic records require the original release. Never add a new identifier to old records. |

The `implementation` field identifies the package release and the SHA-256
digest of an ordered list of evaluator sources, including cost rules, action
adjustments, selection and outcome accounting. Line endings are normalized.
Local paths, timestamps and bytecode are excluded. The server reads these
sources at startup. Restart it after installing a different build. A match
does not verify authorship, dependencies, timestamps, market data or accuracy.
Check provenance independently before installing any wheel.

The verifier reads the canonical pure-Python wheel produced by this project.
It accepts records up to 16 MB and wheels up to 12 MB. Each approved module,
metadata file and bundled skill may appear once. The verifier limits the
directory to that list before reading entries. It allows up to 2 MB per file
and 16 MB total expanded size. Keep input files on local
storage. A historical CSV target snapshot uses its existing format 1 checks.
If a corrected boundary changes a decision, reproduce that snapshot with
its original build.
