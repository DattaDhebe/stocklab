# Did one stock or quarter drive the result?

A single stock can appear in several backtests on the same signal date.
Count the distinct decisions first. Then test what the account would
have earned without that issuer, including the effect on other trades.

## Run the example

After [installing StockLab](../README.md), run this in an empty directory.
It generates fictional prices, a forecast book and an offline report.

```python
import json
import subprocess

def stocklab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))

demo = stocklab("demo", "--market", "us", "--format", "horizon-replay",
                "--compress", "--output", "dependence-demo")
args = ["--evidence", demo["evidence"], "--as-of", demo["as_of"],
        "--selector", "full", "--book", demo["book"],
        "--study-id", demo["study_id"], "--funded-horizons",
        "--account-dependence"]
result = stocklab("replay-horizons", *args, "--order-dashboard",
                  "dependence.stocklab.html")
audit = result["funded"]["account_dependence"]
print(audit["status"], audit["blocked_by"], audit.get("interrupted"))
for group in audit["groups"]:
    sales = group["overlap"]["completed"]
    print(group["cohort"], group["horizon"], sales["appearances"],
          sales["distinct_signal_issuer"])
    if audit["status"] == "complete":
        for cost in ("normal", "doubled"):
            case = group[cost]
            for key in ("issuers", "quarters"):
                span = case[key]
                print(cost, key, case["control_net"], span["cases"],
                      span["min_net"], span["max_net"], span["deeper_drawdown"])
```

Open **dependence.stocklab.html** and scroll to **Account dependence**.
The US swing example produces 12 completed appearances across four settings.
Only **three** distinct issuer and signal date pairs produced those sales.
Even those three decisions can share market risk.

| Fictional swing account | Net result in USD | Range after omitting one issuer | Other sales changed net profit |
| --- | ---: | ---: | ---: |
| Normal costs | −147.91 | −164.63 to −9.34 | 2 of 3 runs |
| Doubled costs | −183.01 | −179.37 to −29.55 | 2 of 3 runs |

The blue dot marks the unchanged account. The green bar spans the replay
results. Each panel has its own scale and a vertical mark at zero. Here
the account lost money in every issuer replay. All signals fall in the
same quarter, so omitting that quarter keeps the account entirely in cash.

## Why replay the whole account?

```mermaid
flowchart TD
    A[Recorded offers in original rank order] --> B[Check notices and both forecast votes]
    B --> C[Keep all confirmed offers]
    B --> D[Skip one issuer or one signal quarter]
    C --> E[Apply limits and fees, simulate fills and exits]
    D --> F[Recalculate available cash and size each remaining order]
    F --> G[Simulate fills and exits on the same calendar]
    E --> H[Compare net profit, completed sales and drawdown]
    G --> H
```

Suppose two highly correlated stocks compete for one place. The first
can claim the place and then fail the fee test. Its recorded profit is
zero. Removing it before sizing may allow the second stock to enter.
Simply subtracting the first stock's profit would miss that change.

In each detail row, `subtraction_net` removes only the excluded sales.
`replay_net` recomputes the whole account. Their difference,
`other_net_change`, accounts for additional, lost and resized positions.
`positive_to_nonpositive` counts profitable controls that reached zero
or a loss in the replay. Compare `max_drawdown_pct` and
`deeper_drawdown` as well. A profitable account can still have a larger
decline from its peak.

## What stays fixed

- This optional review enables [training spacing](training_spacing.md) and
  uses the spaced account in rank order. It preserves the recorded
  shortlist, original return estimate, model inputs and training history.
  It never promotes a lower-ranked stock into the shortlist.
- Count appearances across normal and doubled costs with standard and
  adverse stops. Supplying `--notices` adds both review times, for eight
  settings. Missing notices leave news coverage unknown. Separate 15-session
  swing and 90-session positional windows. Use `--split-on YYYY-MM-DD`
  to separate earlier and later signals.
- The review reproduces each control before testing omissions. At each
  cost level it uses standard stops and the first review when available.
  The account and scenario menus above the section, `--scenario-grid`
  and the optional gross return correction leave this rule unchanged.
- Remove each issuer with a confirmed offer, including those never filled.
  Separately skip new offers by the local calendar quarter of the signal,
  including empty quarters between the first and last signals. Earlier
  positions still follow the same exit rules. Actual fills and sale dates
  can change when size changes.
- The JSON includes counts from offers through completion. Within one
  setting, multiple listings of an issuer on one date count once.
  `opportunity_ceiling` bounds the number of distinct completed decisions.
  `--detail-limit 0` hides the previews while preserving totals and digests.

If any required account cannot finish or costs are unknown, **all net
ranges are withheld**. Inspect `blocked_by`, the account halts under
`overlap.accounts` and, when present, `interrupted`. The omitted issuer
can differ from the position that halted. Try the `uk` demo in a fresh
directory to see an unresolved exit.

Each additional issuer or quarter requires another account replay.
Start with one venue. For a read-only agent, see [MCP setup](agents.md).
These historical comparisons add no independent test observations.
Use them to identify concentration risk and plan a future test. Choosing
what to exclude from the same outcomes would bias the result.
