# Did the price move before we saw the report?

Use `review-reactions` to compare what happened after a company released
information with what happened after the same information became available
for analysis. This is a historical price comparison. It leaves rankings,
recorded predictions, targets and stops unchanged.

## Try a fictional example

Run in an empty directory after [installation](../README.md).

```sh
stock-pick-lab demo --market uk --format evidence --output news.json
stock-pick-lab review-reactions --evidence news.json --as-of 2025-12-31 --reaction-limit 3 --reaction-dashboard openings.html > responses.json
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

## Compare the first open with the previous close

Open **openings.html**. The optional chart uses all groups, even at
`--reaction-limit 0`. Choose a new HTML file outside forecast books.
Use the links to switch between news and filings under each clock.
One-, three- and five-session cards use matching spacing. A later card
can have fewer starts because it excludes more overlapping reports.

Read `available.sentiment.spacing["3"].kept.horizons["3"]` for the
three-session news result. Each row uses the same listing, issuer,
session path, benchmark and final decision time for all three returns.

| Interval | Measurement in percentage points |
| --- | --- |
| Previous close to final close | `median_excess_pp` |
| Previous close to first full opening | `opening_comparison.median_gap_excess_pp` |
| First full opening to final close | `opening_comparison.median_open_excess_pp` |

Each excess subtracts the benchmark return from the stock return.
For example, if both closed at 100, opened at 103 and 97 respectively
and finished at 105 and 101, the stock led by 4 points from the close.
It trailed by about 2.18 points from the open. Returns compound on each
side. Adding the two excesses or their medians gives no reliable total.

`paired` is the denominator throughout. `beat_benchmark` counts positive
excess from the previous close. Subtract `lost_lead` and add `gained_lead`
from `opening_comparison` to get `beat_from_open`. A tie never counts as
a lead. Inspect `issuers` and `start_dates` before judging sample size.
In the fictional UK example, 16 available news groups share two opening
dates. Their median first-session excess from the open is −0.86 points.
The publication clock gives +0.44 points.

Individual groups expose `opening_pairs["1"]`, `["3"]` and `["5"]` with
raw percentage moves for the stock and benchmark. A missing intermediate
benchmark bar can leave a stock move visible with a null pair. The
longer window can incorporate corrections that reached it after the
first decision. Never borrow that later opening for the first window.
The prices cannot prove simultaneous execution at either opening.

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

If another disputed report of the same type could share that start,
the group stays in the price comparison and loses eligibility for the
single-report subset. Check each clock separately. A late receipt can
fall outside the window even when publication preceded the opening.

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

## Look for another report before the last close

Spacing the starts cannot isolate a single announcement. A headline at
the fifth **opening** waits for session six to start its own measurement.
It can still affect the first window's fifth **close**.

| Event | Session 1 | Sessions 2–4 | Session 5 | Session 6 |
| --- | --- | --- | --- | --- |
| First report | Start | Measure | End at close | |
| Later headline | | | Published at open | Start |

For each source and clock, `follow_ups["5"]` uses the same starts as
`spacing["5"]["kept"]`. The one- and three-session tables work the same
way. Check all visible filings and news for that exact listing and
issuer, from the first opening inclusive to the final close exclusive.
This includes weekends and reports with a skipped, unpriced or pending
start. Each report identity counts once. An update of the same record
does not create another event.

| Field | What to check |
| --- | --- |
| `observed` | At least one other report fell inside the window. Individual `horizons` include `follow_up.first_at` in UTC and counts by source. |
| `none_observed` | A complete window with no further report in the supplied data. Feed coverage remains unverified. |
| `uncertain` | No definite later report and an incomplete calendar, pending end or conflicting disclosure. Check `follow_up.reasons`. |
| `all` | Every retained group with issuer counts for priced stocks and paired comparisons. |
| `single_report` | The subset of `none_observed` that began with exactly one report of this source type. |

The first three categories partition the retained starts. A definite
follow-up can be visible before the window finishes. In that case
`complete` stays false. Check pending and missing prices separately.
Never use this retrospective information to clear a proposed entry.

In the fictional UK example, all eight retained five-session news
windows contain a later report. The three-session sample has eight
windows with no further observed report and eight pending windows.
Continue the earlier Python example to check your own denominators.

```python
for days, table in report["available"]["sentiment"]["follow_ups"].items():
    subset = table["single_report"]
    print(days, table["observed"]["groups"], table["uncertain"]["groups"])
    print(subset["paired"], subset["paired_issuers"], subset["top_paired"])
    print(subset["leave_one_issuer_out"]["median_excess_pp"])
```

For both `all` and `single_report`, compare the pooled median with
`issuer_balanced`, the median of issuer medians. `top_priced` and
`top_paired` use different denominators. The reported issuer is the
first in identifier order among any tied leaders. The omission ranges
drop one issuer at a time without refilling gaps. `undefined` counts
omissions leaving no usable denominator. These ranges describe how
sensitive a result is to one issuer. Sampling uncertainty remains.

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
