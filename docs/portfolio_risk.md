# Why a recovered account can still be suspended

A paper account starts at 20,000, reaches a 5% loss and then finishes
above its starting value. Did a proposal still fit the rules when it
was checked again? `review-risk` answers that question for a single
completed session. It compares two paths through the same holdings.

## Try the fictional account

Use a checkout containing `review-risk`. In a virtual environment, run
`python -m pip install ".[mcp]"` from the repository root. Use a fresh
working directory for these three commands.

```sh
stocklab demo --format evidence --market uk --output demo.evidence.json
stocklab demo --format risk --market uk --output demo.risk.json
stocklab review-risk --evidence demo.evidence.json --as-of 2025-12-31 --risk-book demo.risk.json
```

The two fictional sources agree throughout. The account holds 100
shares and GBP 10,000 in cash. Each quoted penny is worth GBP 0.01.
The first observation values the position at 100 × 10,000 × 0.01.

| Observation | Raw price in pence | Equity in GBP | Margin above daily limit | Entry check |
| --- | ---: | ---: | ---: | --- |
| Initial check | 10,000 | 20,000 | 1,000 | `within_limits` |
| Price falls | 9,000 | 19,000 | 0 | `suspended` |
| Price recovers | 10,500 | 20,500 | 1,500 | `suspended` |

A proposal to add 100 shares would use all GBP 10,000 at the first
price. The assumed stop at 9,500 pence risks GBP 500 plus GBP 10 in
costs. No shares change hands. At the last price the proposed entry
would need GBP 10,500, even if the loss rule had never triggered.

```mermaid
flowchart TD
    A[Opening balances and whole shares] --> B[Check both price reports]
    B -->|Missing holding mark| C[Withhold a clear result for the session]
    B -->|Complete| D[Revalue the account separately for each source]
    D -->|Both reach the same limit| E[Record the first breach and suspend entries]
    D -->|Sources disagree at a limit| C
    D -->|Both below limits| F{Earlier breach or gap?}
    F -->|Yes| G[Keep the earlier restriction]
    F -->|No| H[Check proposed cost and loss at the stop]
    B --> I[Report any carried exit trigger separately]
```

Switch both demo commands to `india`, `japan` or `us` with fresh output
names. The examples keep the same local totals and use the selected
exchange's own time zone, units, currency and lot size. They provide
software checks only. They contain no completed sales or accuracy sample.

## Supply a private book

Use the generated JSON as a template. Keep both the input and the
report private. Supply a UTF-8 object up to 4 MiB. Write quantities,
prices, balances and costs as JSON numbers. Monetary outputs use exact
decimal strings so a display rounding decision cannot change a limit.

| Field | Meaning |
| --- | --- |
| `format`, `synthetic`, `session`, `currency` | Integer 1, a boolean marking fictional inputs, the exchange date and the venue's currency |
| `cash`, `unpaid_income` | Spendable cash and a separate nonnegative receivable in settlement currency. Include income in only one balance. |
| `opening_equity`, `prior_peak` | Positive opening basis and a high water mark at least as large. A breach already present at the open counts. |
| `daily_loss_bps`, `drawdown_bps` | Integer limits from 1 to 10,000 basis points. A value of 500 means 5%. |
| `max_gap_pct` | Maximum difference between sources in percent, from 0 to 100 |
| `positions` | One to 1,000 distinct holdings with `ticker`, `issuer` and positive whole-share `quantity` up to one trillion |
| `proposal` | Optional single purchase with the same fields, a raw-unit `stop` and total `entry_cost` and `exit_cost` in settlement currency. Use a whole number of listing lots. |
| `snapshots` | One to 100 complete [quote comparisons](quotes.md#supply-your-own-observations) in increasing time order with stable source roles |

Use current session quantities after any opening split. Keep cash,
unpaid income, holdings, proposal and any [carried exit
levels](quotes.md#audit-protection-on-an-existing-paper-holding) fixed.
A book with sales, deposits, intraday settlements or changes to the
proposed quantity requires a separate analysis. The review cannot
reconstruct those movements or carry state across sessions. For
multi-currency holdings use the [exposure report](exposure.md).

Each snapshot must request exactly the held listings plus any separate
proposal. Include the same simulation flag in the book and the snapshots.
Both reports need a recent exchange event for each valued listing.
Advance event times for each source and stock. Each quote passes the
usual issuer, calendar, freshness and gap checks at its comparison time.
The session decision must also have a reviewed action inventory.
An unresolved opening adjustment prevents valuation. This is a
retrospective review. A later inventory review cannot establish what
was known during trading.

## Read the decision

1. For each source, add cash, unpaid income and each position's
   `quantity × raw_price × unit_scale` once. Update that source's peak.
   Subtract the daily floor and the peak-based floor separately from
   equity. For example, the daily floor is
   `opening_equity × (10000 − daily_loss_bps) / 10000`.
2. A zero or negative margin on both paths for the same rule records
   `first_breaches`. A suspension survives later gaps and rebounds.
   Disagreement at a limit or a missing holding price prevents a clear
   result for the remaining history. See `first_incomplete_at` and
   `reviews[].reasons`. Later marks cannot recover an unknown peak.
3. Read `entry_check` separately. A missing price for a new candidate
   leaves the existing portfolio visible. A proposal must fit spendable
   cash including entry costs. Its assumed loss through the stop plus
   both costs must leave a positive margin under each rule on both
   paths. Check `proposal_reasons` and each source's `proposal` if the
   checks differ. A prior unresolved protective exit on the same stock
   prevents a clean entry check. Exit observations remain visible during
   suspension.

The proposal uses explicit cost assumptions. It does not price the
entire account through its stops. Gaps, slippage, fees and losses on
other holdings can increase the loss. Use the [funded replay](economics.md)
for simulated fills and actual reservation limits. Neither command places
orders.

## Verify a restart

Retain the latest `risk_id` independently of the book. Append the next
paired observations while preserving the entire original sequence.
Repeat the review with `--prior-risk-id` and the saved value, or supply
both options to [the agent server](agents.md) at startup.

```sh
stocklab serve --evidence demo.evidence.json --as-of 2025-12-31 --risk-book demo.risk.json
```

Call `review_risk()` without arguments. The server returns its startup
snapshot. Restart it to review additional observations. With a supplied
ID, `prior_verified` confirms the saved sequence under the same evidence,
implementation, account and quotes. A changed prefix or a rollback before
that ID fails. An unpinned replay checks only the history supplied.
The digest cannot authenticate a source, detect observations omitted
before the first review or establish that the supplied ID is the latest.
