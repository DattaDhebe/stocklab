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

**Keep the JSON private.** It includes prices, features and rejection reasons for every listing. Capture creates a new file only, requesting owner-only permissions on POSIX. On Windows, use a folder with restricted access. Keep an independent dated copy if provenance matters. A local timestamp and checksums can be regenerated. They cannot prove when a screen was made, establish a genuine forward study or verify future accuracy.
