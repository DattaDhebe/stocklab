# Did broader participation improve a forecast?

On the previous close, count how many stocks finished above their
50-session average and how many finished above their 200-session average.
Use the same population for both. The difference in shares is the **breadth
gap**, expressed in percentage points. A positive gap means more stocks
cleared the shorter average. It cannot tell you whether an individual stock
will rise.

## Try the offline comparison

After [installation](../README.md), run this in a fresh folder. The inputs
are fictional. The example prints the previous session's observation,
compares forecasts and writes a local interactive chart.

```python
import json
import subprocess

def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = lab("demo", "--format", "market-replay", "--market", "us", "--output", "market")
inputs = ["--evidence", demo["evidence"], "--selector", "full"]
pick = lab("pick-stocks", *inputs, "--as-of", "2025-08-26", "--breadth-context")
b = pick["prior_breadth"]
print(b["as_of"], b["gap_pp"], b["measured"], b["excluded"])
report = lab("replay-horizons", *inputs, "--as-of", demo["as_of"],
             "--book", demo["book"], "--study-id", demo["study_id"],
             "--breadth-gap", "--funded-horizons", "--order-dashboard", "breadth.stocklab.html")
print(report["breadth_review"]["status"])
for case in report["funded"]["scenarios"]:
    print(case["horizon"], case["costs"], case["breadth_orders"]["breadth"])
```

Open **breadth.stocklab.html** and find **Prior-session breadth gap**.
On August 25, one fewer stock out of eight cleared the short average.
The signal for August 26 uses that observation, a gap of −12.5 percentage
points. No index close is needed. Compare this with the [two-index
test](market_filter.md), which needs both indexes to permit a purchase.

### Follow the money

The ordinary-cost swing account in this demo has twelve confirmed offers.
The numbers below answer two different questions.

```mermaid
flowchart LR
    A[12 confirmed offers] --> B[Separate simulations]
    A --> C[One shared account]
    B --> D[8 completed sales]
    B --> E[4 unfilled purchases]
    C --> F[3 positive sizes]
    F --> G[3 purchases and sales]
```

Each separate simulation has its own full budget. The funded account has
to share cash and respect existing holdings. Read `breadth_orders` to trace
issuer checks, annual calls, confirmations, sizing, costs and openings.
Check `order_review` for reasons. When a sale cannot be priced, the affected
account can halt and its final comparison stays unavailable.

The demo has no adjusted forecasts. **All twelve checks are unknown.**
The study cannot establish an accuracy rate or support changing the model.

## How the study keeps the comparisons fair

- Supply [dated evidence](evidence.md) and a [frozen horizon book](forecasts.md).
  The input requires the exact prior trading session, its calendar, action
  reviews and at least one eligible equity with all 253 sessions. Check the
  population and exclusions. An empty or invalid observation stops the study.
- The learner divides the signed gap by ten and clips it to ±4. It uses
  separate regressions for a sale-price rise and positive earnings after
  costs. Each adds the gap to the original direction score correction.
  The intercept penalty is 120 and each slope penalty is 25.
- Both models reserve the same issuer through the original release date,
  including unfilled offers. They use only earlier normal-cost sales with
  deadlines strictly before the signal. Each contributing date has equal
  weight. Corrections start after the first calendar year and require at
  least 300 released sales over 120 dates. Neither the gross estimate used
  for sizing nor the recorded shortlist changes.
- For each horizon, read `breadth_gap.comparison.by_signal_year` alongside
  `main` and `follow_up`. Compare the prior, annual, spaced and breadth
  forecasts on identical outcomes. Inspect Brier scores, log loss, calibration,
  positive calls, missed rises and the always-negative baseline. The
  `breadth_minus_spaced` bounds show how unresolved outcomes could affect
  each difference.
- The six forecasting checks use years two and three together, then year
  four separately. Each period needs lower profit Brier error, no higher
  price-rise error and no higher profit error on annual positive calls.
  The six account checks require higher positive earlier net earnings,
  positive expectancy, profit factor above 1.5, no deeper drawdown and
  positive earnings under doubled costs and in the later ordinary-cost period.
  Use `--notices`, the first close review, standard protection, rank
  allocation and `--split-on` at the fourth year boundary. The primary
  review covers swing only. Positional results remain separate.
- The input history and both forecasts are bound to the replay even with
  `--detail-limit 0`. The dashboard shows up to six retained dates. Missing
  schedules, idle accounts and zero adjustments cannot establish a pass.

## Ask an agent

Start [MCP](agents.md) with `--breadth-context` for `market_overview()` and
`pick_stocks()`. For the comparison, add `--horizon-replay --breadth-gap
--funded-horizons --order-review` and the evidence, book, date, selector and
study ID above.

> Show the previous close, breadth gap and excluded stocks. Did the extra
> input change a forecast? Compare the same sales in both accounts. Explain
> how many positive calls could be funded, what the benchmark returned and
> whether any later period reversed the earlier result.
