# Did the price move before we saw the report?

Use `review-reactions` to compare what happened after a company released
information with what happened after the same information became available
for analysis. This is a historical price comparison. It leaves rankings,
recorded predictions, targets and stops unchanged.

## Try a fictional example

Run in an empty directory after [installation](../README.md).

```sh
stock-pick-lab demo --market uk --format evidence --output news.json
stock-pick-lab review-reactions --evidence news.json --as-of 2025-12-31 --reaction-limit 3 > responses.json
```

The example news was published at the close and received at the next
open. That open was too late to have the information **before** trading.
Compare the two first full sessions using Python.

```python
import json
from pathlib import Path

report = json.loads(Path("responses.json").read_bytes())
for clock in ("publication", "available"):
    sample = report[clock]["sentiment"]
    group = sample["details"][-1]
    print(clock, group["ticker"], group["start"], group["late_for_start"])
    for days in ("1", "3", "5"):
        table = sample["spacing"][days]
        result = table["kept"]["horizons"][days]
        print(days, "sessions", result["priced"], "priced",
              result["paired"], "paired", result["median_excess_pp"],
              "median excess in pp,", table["excluded"]["groups"], "overlaps")
```

For [agent access](agents.md), add `--reactions` to a dated `serve`
command. The read-only `review_reactions()` tool uses the startup data
and accepts no paths or other arguments. Restart to use a newer cutoff.
Both interfaces accept `--reaction-limit` at startup, from 0 to 100,
default 20. This limits the last displayed groups per clock and source.
The totals, full detail digests and review ID stay fixed.

## Read the clocks and the counts

Supply [dated evidence](evidence.md) with local sessions, raw prices,
action reviews, a benchmark and timestamped `filings` or `sentiment`.
Use real timestamps with offsets. A publication date alone cannot
establish a pre-open release. Keep unknown times out of this analysis.

| Field | Interpretation |
| --- | --- |
| `publication` | First published time of a visible report. This retrospective view can include information received after the move. |
| `available` | First usable record. News waits for receipt and any second source. Filings also wait for review. |
| `late_for_start` | Reports unavailable before the group's opening. Check this especially under publication. |
| `mixed_day` | Close-to-close move on a day when a report arrived at the open or during trading. Part of that move may precede the report. |
| `before_calendar` and `awaiting_start` | Reports before supplied coverage or still awaiting a later opening. Both counts are in reports, outside the group total. |
| `claims` | Visible rows, unique identities, conflicting histories and identities without a consistent initial receipt. |

Use the first supplied session whose opening is strictly later than
the relevant time. Pre-open news can use that same day. News during
trading, after close, on a holiday or over a weekend waits for the
next supplied opening. Do not infer dates beyond the cutoff.

News IDs and filing periods identify reports within each ticker and
issuer. Duplicate receipts and valid revisions count once. An ambiguous
initial claim has no reliable start. A later dispute preserves the first
window and increments `conflicted_reports`. A group containing only
disputed reports has no price result. A valid independent report in the
same group can still support a comparison.

Group by source type, exact listing, issuer and first full session.
Several reports at one start count as one observation. The same event
can appear in both filings and news. Do not sum the two samples or
treat publication and availability as independent observations.

## Check overlapping windows

For each listing and issuer, keep the earliest start, then skip every
other start inside its window. With five-session spacing, sessions 1
through 5 belong to the first start. Session 6 is eligible even when
a report arrived on session 5. Missing prices still reserve their
window. The selection never uses returns.

Each spacing table has `kept` and `excluded` summaries with **all three**
horizons. One-session spacing retains every start. To avoid overlapping
five-session returns within an issuer and listing, use
`spacing["5"]["kept"]["horizons"]["5"]`. Longer horizons than spacing
can still overlap. Different stocks can share the same market shock.

## Interpret the move

- Raw returns run from the previous close through the first, third or
  fifth full session. Each window uses the information available by
  that session's scheduled decision. Check pending and unavailable
  counts, gaps in price coverage, issuer mismatches and corporate actions.
- A missing benchmark can leave a priced stock with no paired excess.
  Excess equals stock return minus benchmark return in percentage points.
  Use the paired count when discussing benchmark outperformance.
- `opening_gap_pct` and `open_to_close_pct` split the first day at its
  open. The baseline uses up to 20 daily changes strictly before the
  earliest publication date in the group. At least 15 usable pairs are
  required. `larger_than_usual` compares absolute first-day excess with
  the median absolute excess. `relative_volume` divides first-day volume
  by the median paired volume, withheld when share units are uncertain.
- These moves exclude costs and distributions. They cannot establish
  causation, tradability or prediction accuracy. Use the
  [historical forecast replay](horizons.md) to study simulated sale
  prices, net outcomes and errors on the original ranked stocks.
