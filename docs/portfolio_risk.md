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

## When the opening balance is unknown

You can have a reliable previous peak even when the session's opening
balance is missing. To reproduce this case, keep the two files above
and run this snippet in the same directory.

```python
import json
import subprocess
from pathlib import Path

book = json.loads(Path("demo.risk.json").read_bytes())
book.update(opening_equity=None, drawdown_bps=500)
with Path("missing-open.json").open("x", encoding="utf8") as target:
    json.dump(book, target)
report = json.loads(subprocess.check_output([
    "stocklab", "review-risk", "--evidence", "demo.evidence.json",
    "--as-of", "2025-12-31", "--risk-book", "missing-open.json",
]))
print(report["first_breach_details"]["drawdown"])
print(report["drawdown_history"]["primary"])
```

| Reading | Equity in GBP | Peak in GBP | Decline from peak | Entry check |
| --- | ---: | ---: | ---: | --- |
| First pair | 20,000 | 20,000 | 0% | Withheld |
| Both reports reach the 5% limit | 19,000 | 20,000 | 5% | Suspended |
| Recovery | 20,500 | 20,500 | 0% | Suspended |

The first pair cannot establish the opening balance. Set
`opening_equity` to JSON `null` explicitly and supply a positive
`prior_peak`. A missing key, zero or a negative amount is invalid.
Every review carries `opening_equity_missing`. Both `loss_from_open`
and `daily_margin` stay null. No proposed quantity or stop budget for
a new position is available. Version 2 can still report existing stop
exposure when prices, holding details and costs support it.

`first_breaches` gives the first time each rule triggered.
`first_breach_details` preserves the limit in basis points and the exact
reference, equity, loss and remaining margin for each source at that time.
A drawdown already present at a known opening uses an `opening` measurement.
For later observations both sources must reach the same limit together.
An isolated trigger on one feed cannot confirm a shared breach.

`drawdown_history` reports the worst percentage decline separately
for each source. It counts a known opening and each usable paired
valuation, retaining the earliest observation in a tie. With no
valuation the percentage is null. Gaps can hide a deeper decline.
A later recovery never erases a measured breach. Use the same book and
`--prior-risk-id` to verify a saved prefix. A changed balance or limit
requires a separate review.

## Size a new position

Version 2 asks how much room remains **after the existing holdings
reach their stops**. Use a checkout with the `risk-sizing` demo installed
and run these commands in a fresh directory.

```sh
stocklab demo --format evidence --market uk --output market.json
stocklab demo --format risk-sizing --market uk --output sizing.json
stocklab review-risk --evidence market.json --as-of 2025-12-31 --risk-book sizing.json
```

Both fictional sources price the existing holding at GBP 100 per share.
The new candidate costs GBP 40 in one report and GBP 40.50 in the other.
The first account check has GBP 10,000 in cash. Even so, the proposed
200 shares exceed its risk budget.

```mermaid
flowchart LR
    A[GBP 20,000 equity] --> B[Open risk cap of GBP 1,100]
    C[Entry debit of GBP 10,102] --> D[Holding risk of GBP 523.5916]
    E[Net stop proceeds of GBP 9,578.4084] --> D
    B --> F[GBP 576.4084 remains]
    D --> F
    F --> G[Primary allows 111 shares]
    F --> H[Secondary allows 101 shares]
    G --> I[101 shares fit both reports]
    H --> I
```

Switch both demo commands to another market. Each row uses its own
currency, quote units, lot size and fictional fees. The three columns
show `reviews[].joint_quantity` for a fixed stop as the held price changes.

| Market | Initial mark | Mark falls 2% | Mark rises 5% above initial |
| --- | ---: | ---: | ---: |
| US | 105 | 103 | 38 |
| UK | 101 | 99 | 36 |
| Japan | 100 | 100 | 0 |
| India | 103 | 101 | 37 |

When the held price rises, a fall back to the same stop would give up
more value. This can reduce capacity for the new position. In the last
Japanese comparison even a single 100-share lot exceeds the remaining
limit. These are independent checks on frozen holdings. The first
quantity never becomes a purchase in the second observation.

### Supply the sizing inputs

Start with the [book fields below](#supply-a-private-book). Set `format`
to 2 and use the following changes. Use one listing per issuer, including
the proposed new position.

| Input | Version 2 meaning |
| --- | --- |
| `positions[]` | Add raw `entry` and `stop` prices in current share units and total paid `entry_cost` in settlement currency. A profitable holding can have a stop above its original entry. |
| `proposal` | Supply `ticker`, `issuer`, requested `quantity` and raw `stop`. The requested whole lots cap the search. Omit the proposal to review existing risk alone. |
| `proposal.max_abs_correlation_bps` | Optional integer from 1 to 10,000. Withhold sizing if any absolute correlation reaches this limit or cannot be measured. Omit the field to skip this check. |
| `proposal.reservation` | Optional [saved paper limits](#recheck-a-saved-proposal) on quantity, debit and combined exposure. |
| `purchase_history` | Optional [purchase and sale receipts](#reconcile-a-restored-inventory) for reconciling the frozen holdings and [dated cash](#could-a-restore-count-the-same-cash-twice). |
| `max_trade_risk_bps`, `max_open_risk_bps`, `max_exposure_bps` | Three additional integer limits, each 1 to 10,000 basis points of current marked equity. |
| Evidence manifest | Supply the [venue cost assumptions](economics.md) for future transactions. Include explicit zero rates when appropriate. Missing costs leave the stop budget unknown. |

### Recheck a saved proposal

Use the [UK sizing example](#size-a-new-position). Suppose an earlier
paper reservation limited all holdings to 70% of marked equity. At
GBP 20,000 equity and GBP 10,000 already invested, only GBP 4,000
remains. Even if the current account limit is 90%, entry fees and
slippage must fit inside that GBP 4,000.

```python
import json
from pathlib import Path

book = json.loads(Path("sizing.json").read_bytes())
candidate = book["proposal"]
candidate["reservation"] = {
    "ticker": candidate["ticker"], "issuer": candidate["issuer"],
    "stop": candidate["stop"], "currency": "GBP", "quantity": 200,
    "cash": 10000, "equity": 20000, "marked": 10000, "max_debit": 4000,
    "max_exposure_bps": 7000, "recorded_at": "2025-12-31T15:00:00Z",
}
with Path("reserved.json").open("x", encoding="utf8") as out:
    json.dump(book, out)
```

```sh
stocklab review-risk --evidence market.json --as-of 2025-12-31 --risk-book reserved.json
```

In this example, 98 shares fit both feeds.
Check `reviews[0].secondary.exposure`. It shows the effective
`limit_bps`, the sum of all marked positions, the cash ceiling and
the remaining room. Each price source recalculates these amounts at
each comparison. The lower of the current and saved exposure limits
applies. Negative room prevents new purchases and leaves existing
positions intact. Look for `reservation_debit` and
`reservation_quantity` among the failed limits.

The saved limit must be 1 to 8,000 whole basis points. Use the
original paper account values, settlement currency, requested whole
lots and raw stop. The maximum debit must be positive and fit both
the saved cash and the original remaining exposure. The reservation
must have been recorded by the first comparison. Both proposal trades
must follow the reservation. A missing or earlier trade, or an exact
tie, adds `reservation_quote_stale`. An invalid reservation
adds `reservation_invalid` and withholds sizing. Existing stops remain
visible. The report checks internal consistency only. It cannot
authenticate an approval or reserve funds.

### Reconcile a restored inventory

If a restart lost a position, an unchanged cash figure can suggest
there is room for another purchase. In format 2, supply all surviving
fill receipts independently. Add a stable `lot_id` to each position
and its original opening time in `opened_at` for today's purchases
or `carried_from` for earlier sessions. Add a top-level
`purchase_history` to the frozen book. For example, the following
Python snippet extends the preceding UK example.

```python
position = book["positions"][0]
position.update(lot_id="example-1", carried_from="2025-12-30T15:00:00Z")
book["purchase_history"] = {
    "fills": [{
        "source": "decision", "lot_id": position["lot_id"],
        "ticker": position["ticker"], "issuer": position["issuer"],
        "quantity": position["quantity"], "opened_at": position["carried_from"],
        "received_at": "2025-12-30T15:00:01Z",
    }],
    "sales": [],
}
with Path("restored.json").open("x", encoding="utf8") as out:
    json.dump(book, out)
```

```sh
stocklab review-risk --evidence market.json --as-of 2025-12-31 --risk-book restored.json
```

Check `reviews[].purchase_reconciliation` for counts and reasons.
Only include actual simulated fills in `fills`. Use at most one record
per lot from each source (`proposal`, `decision`, `evaluation`,
`step` or `archive`). A step must describe a completed fill. Verify
archived inputs against their original records before importing them.
An approval alone provides no purchase evidence. If a retained
`entry_history` event records an accepted fill, its proposal ID
must identify the corresponding lot.

Each distinct purchase needs exactly one open holding or one full
sale. In `sales`, use the lot ID, ticker, issuer, quantity and opening
time from the fill. Add `sold_at` and the sale's own `received_at`. A sale must
follow its purchase. A sale of the same ticker from a different
opening cannot release exposure. An empty `positions` array requires
a proposal and the purchase history. Supply at least one fill and
at most 10,000 rows across fills, sales and optional dividends.

Use one venue's calendar and consistent current share units throughout.
Both trading instants must be in known sessions. Use explicit offsets
and receipt times no later than the first comparison. Matching opening
times allow equivalent UTC offsets, compact or ISO week dates on
journal records and extra zero fractional digits. A submicrosecond
difference cannot be rounded away. For same-session positions,
the stricter [trade checks](#check-reported-trades-against-intraday-bars) still apply.

Conflicting, missing or repeated records withhold valuations and
new sizes. Existing stop warnings remain visible on usable paired
quotes. The risk ID covers the supplied history. The report omits
raw receipts and lot IDs. This check cannot detect a purchase
missing from every record. Quantity-only receipts leave cash unchecked.

### Could a restore count the same cash twice?

The fictional UK account above paid GBP 10,102 for 100 shares,
including GBP 2 in fees. Suppose it still holds the shares after a
restart and the original GBP 20,102 reappears as cash. Without a
later credit, the most it could have left is GBP 10,000.

```python
import json
from pathlib import Path

book = json.loads(Path("restored.json").read_bytes())
book["purchase_history"]["fills"][0]["cash_before"] = 20102
book["cash"] = 20102
with Path("disputed.json").open("x", encoding="utf8") as out:
    json.dump(book, out)
```

```sh
stocklab review-risk --evidence market.json --as-of 2025-12-31 --risk-book disputed.json
```

Check `reviews[0].purchase_reconciliation.reasons` for
`cash_debit_shortfall`. Equity and new sizes stay unavailable even
when quotes improve. A stop reached on a usable pair still appears
in `unresolved_holdings`. The review cannot execute a sale or modify
the account.

Use decimal numbers in the book's settlement currency. Apply the same
split conversions as the holdings. Keep all available receipts from the
earliest cash observation through the first quote comparison.

| Evidence | How to record it |
| --- | --- |
| Cash immediately before a purchase | Add `cash_before` to its fill. A lost value can be `null` if a matching independent copy or original equity check supplies it. |
| Actual purchase cost | For open positions, the check multiplies quantity by raw entry and quote scale, then adds the paid entry cost. For sold lots in the checked period, include that total as `entry_debit` on a fill. An explicit debit must agree with any surviving basis. |
| Sale | Include `gross_proceeds` on each relevant sale. Gross proceeds at the sale time give a generous upper bound before selling costs. |
| Dividend | Add a `dividends` array to `purchase_history`. Each item has a unique `id`, positive `amount`, `settled_at` and `received_at`. Use `null` for an unpaid settlement. Only payments settled by receipt count as possible credits. |
| Earlier dispute | Preserve `purchase_history.cash_disputed` as `true` while a disputed balance remains unresolved, even after a protective sale or payment. The review reports `cash_dispute_retained`. |

Each recorded balance sets an upper bound. Later purchases reduce
it once per lot, and only credits at or after that balance can
replenish it. An older sale cannot pay twice. A credit arriving after
an unaffordable purchase cannot fix it. At a shared instant, the
review allows credits and applies only the matching debit to each new
balance because the purchase order is unknown. It applies every debit
to any earlier bound. Staying below these bounds does not establish
the correct balance. Omitted records and external deposits require
independent reconciliation.

If only an original `evaluation` survives, its optional `equity_check`
can supply the missing cash. Include `approved: true`, the filled
`quantity`, `loss_equity`, `sizing_equity`, `marked` and a `prices`
object keyed by every lot held just before the purchase. Use original
raw prices in current share units. Both equity readings must agree
and the prices must reproduce the original marked total. The difference
is the implied cash. Use direct cash evidence instead when there is
unpaid income, any dividend history or a simultaneous purchase or sale.

The review withholds totals for missing support (`cash_evidence_missing`),
different amounts on matching copies (`cash_receipt_conflict`) or invalid
amounts, receipt times or repeated dividend IDs (`cash_receipt_invalid`).

### Compare a proposal with each holding

Try the fictional India example in a fresh directory.

```sh
stocklab demo --format evidence --market india --output market.json
stocklab demo --format risk-correlation --market india --output book.json
stocklab review-risk --evidence market.json --as-of 2025-12-31 --risk-book book.json
```

Look at the first review. The signed coefficient is about **+0.559**.
The default in this example is 8,000 basis points (0.80), so 103 shares
fit both reports. Change `max_abs_correlation_bps` in the proposal to
`5000` and repeat the last command. The same pair now reaches the 0.50
limit. The account stays clear, but `joint_quantity` becomes `null`.
The paper check is hypothetical. It records no purchase.

```mermaid
flowchart TD
    A[New proposal and existing holdings] --> B[21 adjusted closes through the prior decision]
    B --> C[20 daily returns for each stock]
    C --> D{Every pair measurable?}
    D -->|No| E[Withhold proposal size]
    D -->|Yes| F{Any magnitude at or above the limit?}
    F -->|Yes| E
    F -->|No| G[Check cash, stops and other limits]
    A --> H[Always review existing holdings]
    H --> I[Keep marks, reached stops and first loss breaches]
```

Read `reviews[].correlation.pairs` for every holding. The report retains
the sign. At a limit of 0.80, both +0.80 and −0.80 block the proposal.
The decision uses the unrounded magnitude. A value near zero describes
little linear association in this sample. It cannot establish future
diversification or predict the next price.

| Pair status | Interpretation |
| --- | --- |
| `clear` | The absolute Pearson correlation is below the selected limit. Other checks can still prevent sizing. |
| `limit` | The magnitude reaches the limit. Look for `correlation_limit` in `proposal_reasons`. |
| `unknown` | No usable estimate. Read the pair's `reason`. A missing coefficient is distinct from zero. |

StockLab freezes the 21 scheduled closes before the quote session and
uses simple returns between consecutive closes. It requires matching
issuers, usable adjustments, positive volume and a trading range on
each date. Flat returns have no measurable correlation. A new revision
received during the quote session invalidates affected pairs from its
receipt onward. Repeating an identical observation has no effect.
The summary reports `limit` first, then `unknown`, then `clear`. Check
all pairs for simultaneous problems. A changed limit requires a fresh
review of the full book.

This option applies only to version 2 paper proposals. The historical
[shared cash](economics.md) and longer holding replays retain their
signed limit above +0.80 and use 60–126 and 126 returns respectively.

### Check reported trades against intraday bars

Reuse the UK `market.json` from the sizing example. This fictional book
records an exchange trade available at purchase and a later trade from
the primary source.

```sh
stocklab demo --format risk-trades --market uk --output trades.json
stocklab review-risk --evidence market.json --as-of 2025-12-31 --risk-book trades.json
```

Read `reviews[].trade_audit` for cumulative counts at each comparison.

| Evidence available | Retained | Checked | Pending | Forming | Conflicts | Status | `joint_quantity` |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| Entry bar complete | 2 | 1 | 1 | 0 | 0 | `clear` | 101 |
| Later bar still forming | 2 | 1 | 1 | 1 | 0 | `clear` | 99 |
| Completed bar received | 2 | 2 | 0 | 1 | 1 | `withheld` | `null` |

The primary trade exceeds the completed bar's entire volume. Look for
`/primary_size_above_volume` in the last review's `reasons`. Both current
balances remain visible and no loss limit was breached. The earlier
reviews stay clear because the completed bar was unavailable then.

| Optional version 2 input | What to supply |
| --- | --- |
| `positions[].opened_at` | Purchase time in this session, no later than the first comparison. Required for the other trade fields. Each holding quote needs `event_at > opened_at`. |
| `positions[].entry_print` | An object with `event_at`, `received_at`, raw `price` and whole-share `quantity`. Use a session trade with `event_at <= received_at <= opened_at`. |
| `trade_size` on a holding quote in either report | Actual positive whole-share trade size. Supply `event_at` and a valid quote pair. Never substitute the holding quantity or lot size. |
| `snapshots[].trade_bars` | A nonempty array. Each bar needs matching `ticker`, `issuer`, `opened_at`, interval `start` and `end`, raw `low` and `high`, reported `volume`, `observed_at` and `received_at`. Completed intervals for a holding must not overlap. |

Include known UTC offsets on all trade timestamps. A trade stays pending until a bar covers
`start <= event_at < end` and satisfies
`end <= observed_at <= received_at <= compared_at`. A bar observed
early stays incomplete even if delivered late. Supply a fresh observation
after it closes. StockLab checks each price and totals the reported
sizes for each feed within the interval. Both feeds may report the same
trade, so their sizes stay separate. The entry trade has its own check.
If a feed's total exceeds the bar volume, every observation in that
group counts as disputed. A conflict blocks sizing for the remaining history.

Bars cannot prove a fill, trigger a pending exit or establish the order
of stop touches. Independent stop checks and confirmed suspensions still apply. Keep
the original trade records and bars when [verifying a restart](#verify-a-restart)
with `--prior-risk-id`. The risk ID covers both.

### What if a holding is missing an entry price, fee or stop?

Keep each key in the existing position and set only the unknown values
to JSON `null`. For example, change `"entry_cost"` to `null` in the first
position of `sizing.json` and repeat the review. A zero fee means the
holding actually cost nothing to enter beyond its purchase price.

| Unknown field | What a complete pair of quotes can still show |
| --- | --- |
| `entry` or `entry_cost` | Equity, loss limits, whether the stop was reached and, with sale costs, further loss to the stop |
| `stop` | Equity, loss limits and any known entry debit. The stop crossing and further loss are unknown |

The report lists `missing_holding_fields` by ticker and records
`holding_basis_missing` from the session opening. A confirmed breach
still suspends entries after prices recover. Otherwise the review is
withheld. In either case `open_risk`, `limits` and `joint_quantity`
remain null across the account. A missing opening balance history
still prevents the equity comparison. Correcting a term starts a new
history with a different risk ID.

A proposed purchase always needs a positive stop. Missing keys, invalid
numbers and unknown quantities still fail validation.

### How the stop budget is calculated

The review uses five basis points of adverse slippage on each future
leg. For a holding it sells at the lower of the mark and the stop,
less slippage and sale charges. For a proposal it prices a purchase
at the current quote plus slippage and applies the full stop cost.
When charges depend on session totals, the proposal reserves the larger
of a same-session or separate-session bill. Positions with `opened_at`
use the same conservative rule for a future stop. The calculation
uses the actual entry basis. If that basis is missing, a session charge
can leave the stop proceeds unknown. Other positions are treated as
carried in from the prior session.

1. For each position, `mark_to_stop` measures further loss from the
   current mark. `open_risk` measures loss from the higher of the mark
   and the paid entry debit. Floor each loss at zero and sum by source.
2. Subtract further loss from the daily and drawdown margins. Subtract
   open risk from its own cap. This keeps a loss already reflected in
   today's equity from consuming the daily allowance twice.
3. Compare the candidate's debit with cash and remaining exposure.
   Compare loss through its stop with all four loss allowances. A
   positive allowance can be used exactly. An observed breach still
   suspends new entries. See `failed_limits` for the requested quantity,
   `sized` for the largest fitting lot count in shares and
   `next_lot_limits` for the reasons one more lot fails.
4. Use `joint_quantity` for the smaller of the two capacities, including
   zero. Check `proposal_disagreement` when one source gives a different
   verdict. A null quantity means the check is unavailable or was never
   requested. A missing holding quote, an earlier suspension or an
   unresolved exit on **any** holding prevents a joint size. A reached
   stop or a conflict with carried protection persists after a rebound.
   Individual estimates can still explain a limit during suspension.

Actual gaps, volume restrictions and execution costs can worsen losses.
This comparison cannot establish whether any shares could be purchased.

## Supply a private book

Use the version 1 `risk` demo as a template. Keep both the input and the
report private. Supply a UTF-8 object up to 4 MiB. Write quantities,
prices, balances and costs as JSON numbers. Monetary outputs use exact
decimal strings so a display rounding decision cannot change a limit.

| Field | Meaning |
| --- | --- |
| `format`, `synthetic`, `session`, `currency` | Integer 1, a boolean marking fictional inputs, the exchange date and the venue's currency |
| `cash`, `unpaid_income` | Spendable cash and a separate nonnegative receivable in settlement currency. Include income in only one balance. |
| `opening_equity`, `prior_peak` | Positive opening basis or explicit `null`. The peak must be positive and cover any known opening. |
| `prior_balances` | Optional [closing history](#check-the-opening-balance) for either book format. An empty array declares missing evidence. |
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
reconstruct those movements or roll positions into a new session. For
multi-currency holdings use the [exposure report](exposure.md).

To check for a disputed earlier price, include the optional
[`selection` record](quotes.md) on the proposed listing in every
snapshot. Keep the record unchanged. A changed price history adds
`selection_changed` to `proposal_reasons`. Other missing or disputed
evidence adds `selection_unavailable`. Both withhold proposal sizing.
Check `reviews[].selection` for details. The existing holdings still
receive their ordinary loss and protection checks.

Each snapshot must request exactly the held listings plus any separate
proposal. Include the same simulation flag in the book and the snapshots.
Both reports need a recent exchange event for each valued listing.
Advance event times for each source and stock. If one report omits a
stock or supplies conflicting quotes, a valid trade in the other report
still counts for sequence checks. Both prices stay withheld for that
pair. For example, if the first source reports a trade at 10:03 and the
second source omits the listing, the next first-source trade must be
later than 10:03. A new receipt for the same trade fails the review.
Each quote passes the usual issuer, calendar, freshness and gap checks.
The session decision must also have a reviewed action inventory.
A later inspection cannot repair a review that missed that decision.
An unresolved opening adjustment prevents valuation. This is a
retrospective review. A later inventory review cannot establish what
was known during trading.

## Check the opening balance

To compare the opening values with earlier closes, add this field to
either fictional UK book above. The amounts are in pounds. Use the
existing `review-risk` command again.

```json
{
  "prior_balances": [
    {
      "sequence": 1,
      "session": "2025-12-30",
      "observed_at": "2025-12-30T16:30:00Z",
      "received_at": "2025-12-30T16:31:00Z",
      "equity": 20000,
      "peak": 20000
    }
  ]
}
```

Use one row per consecutive exchange session ending on the previous
session. Start the supplied sequence at 1 and advance by one each time.
The calendar must cover each close and decision. Record the observation
at or after that session's close and the receipt between the observation
and the decision, including exact ties. Supply the UTC offset on each
timestamp. Comparisons preserve fractional seconds beyond microseconds.
The peak must cover the equity at each close and never fall. The last
equity and peak must exactly match a supplied opening balance and `prior_peak`.

With an explicitly unknown opening, the closing history must still
pass its sequence, clock and peak checks. A valid previous close allows
the peak comparison. The opening remains unknown, so `rollover.status`
stays `withheld` with reason `opening_equity_missing`. A conflicting
history blocks both valuations.

`rollover.status` is `consistent` when these checks agree. A missing,
repeated, late or out-of-order balance, a lower peak or a different
opening basis sets it to `withheld`. Read `rollover.reason` for the first
problem. Both valuations and the entry check stay unavailable from the
open, even after prices recover. Carried exit checks remain visible.
Version 2 also retains reached stops from usable quote pairs in
`unresolved_holdings`. No current quote can replace an earlier close.

Omit `prior_balances` to review the original single-session assumptions
without this check. The saved risk ID covers the entire supplied history.
Keep the same book and append only new quote pairs when verifying that
ID. A consistent history cannot prove the completeness of earlier
records, the first peak, or the source of the balances.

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

For either book format, include any [retained exit refusal](quotes.md#review-a-restored-paper-exit)
on the holding in every snapshot. Keep its history unchanged throughout the
review. The saved `risk_id` includes these records. A retained refusal on
any open lot blocks new exposure even on another ticker. When balances
are clear, `entry_check` becomes `protection_unresolved`. Check
`proposal_reasons` for the affected ticker. A fresh quote pair can still
show a loss limit or protective breach. A pair that reuses either consumed
event cannot value the account. This leaves a gap in the peak history and
withholds a clear result on later snapshots.

The version 1 proposal uses explicit cost assumptions. It does not price the
entire account through its stops. Gaps, slippage, fees and losses on
other holdings can increase the loss. Use the [funded replay](economics.md)
for simulated fills and actual reservation limits. Neither command places
orders.

## Check action coverage before sizing

Set `"require_entry_review": true` inside `proposal` in either paper
book format. Load the same [dated inventory](evidence.md#review-upcoming-corporate-actions)
as the screen. Each quote comparison checks the current trading session
against the previous completed session using only reviews and announcements
visible at `compared_at`. The check expires no later than the current close.
At the close it cannot roll the proposal into tomorrow.

If the calendar specifies [quote hours](evidence.md#set-the-quote-hours-for-an-individual-session),
the comparison must fall inside that interval. Both price events must
also be inside it. A late receipt cannot make a pre-opening price usable.
Look for `quote_not_open` or `no_quote_window` in the review and
`primary_event_before_quote_open` or `secondary_event_before_quote_open`
in the proposal reasons. Existing positions retain their own stop and
valuation checks throughout the supplied session.

Inspect `reviews[].entry_review` and `proposal_reasons`. A blocked or
unavailable review withholds the new quantity. Holding marks, stops and
loss limits still run. A clear account can have an unavailable proposal.
The risk ID binds each requested review so a changed visible record can
invalidate a saved prefix. Leave the flag out to run the existing account
checks alone. A shortlist filter does not set this book field for you.

## When a proposal expires

A new purchase depends on the value of the positions already held.
In this fictional UK account, the proposed stock has a recent price.
The primary quote for the existing holding is already 75 seconds old.
It leaves just 15 seconds before the 90-second age limit.

Use a fresh directory and a checkout with `risk-window`. The same
exercise works with `us`, `japan` and `india` using the expiry returned
for that market. The times below are in UTC for the UK example.

```sh
stocklab demo --market uk --format entry-review --output panel.json
stocklab demo --market uk --format risk-window --output book.json
stocklab review-risk --evidence panel.json --as-of 2025-12-31 --risk-book book.json
stocklab review-risk --evidence panel.json --as-of 2025-12-31 --risk-book book.json --risk-at 2025-12-31T16:00:15.000001Z
```

| Time | What happened | Shares available for the full proposal |
| --- | --- | ---: |
| 15:58:45 | The primary feed recorded a trade in the holding `XLON:ALPHA`. | No comparison yet |
| 16:00:00 | Both sources supported the requested size. | 100 |
| 16:00:15 | That trade reached the age limit exactly. | 100 |
| 16:00:15.000001 | The first unusable instant arrived. | Unavailable |

Set `require_holding_reviews` to `true` inside `proposal` in either book
format to enable this check. It includes the proposal's own entry review.
An explicit `require_entry_review` of `false` would contradict that request.
Leave the new field out to keep the existing proposal-only behavior.

- Each comparison checks every frozen position and the proposed listing.
  An existing position in the same listing shares one review. Every
  listing needs two usable trade times inside the supported quote hours.
  Inspect `holding_reviews`, `entry_review` and `proposal_reasons` for gaps.
- The earliest deadline wins. Session close, quote close, calendar and
  action review deadlines exclude equality. The quote and receipt age
  limit of 90 seconds and report age limit of 15 minutes include equality.
  `limits` lists all inputs tied for the earliest expiry. The window
  stays withheld for a reduced size or unresolved protective exit.
- `--risk-at` checks the **last** comparison at an offset-aware timestamp
  from that comparison through the evidence cutoff. It cannot reprice
  the book or renew the offer. A new review or announcement can invalidate
  an earlier size before expiry. Record a fresh comparison to use it.
  The original `risk_id`, balances and historical `joint_quantity` remain
  reproducible. The window has its own `review_id`.

Inspect the last row of `reviews` and read `proposal_window.quantity`
at `checked_at`. Only `available` carries the requested full quantity.
`withheld`, `review_changed` and `expired` return `null`. These are
retrospective checks on supplied evidence. A window cannot establish
liquidity, a fill or permission to trade.

For an agent, pass the same options to `stocklab serve` and call
`review_risk()`. The tool returns the result saved at startup. Its
clock does not advance between calls.

## Review retained entry decisions

After restoring a partial account history, add the following field inside
`proposal` in the UK `risk-sizing` example. Run the same review again. This
optional check works with both book formats.

```json
{
  "entry_history": {
    "proposal_id": "P7",
    "recovered_at": "2025-12-31T16:28:00Z",
    "last_consumed_at": null,
    "steps": [
      {
        "id": "Q1", "proposal_id": "P7", "ticker": "XLON:SPL_WAVE",
        "issuer": "demo-uk-SPL_WAVE", "kind": "quote_refusal",
        "observed_at": "2025-12-31T16:27:55Z",
        "event_at": "2025-12-31T16:27:53Z",
        "received_at": "2025-12-31T16:27:54Z", "replaced_at": null
      }
    ],
    "decisions": []
  }
}
```

The first pair of trades occurred exactly at recovery. This leaves
`joint_quantity` null and adds `entry_quote_consumed` to the proposal
reasons. Both later pairs advance beyond that time. The normal checks
allow 99 shares and then 36. The value of the holding remains visible
throughout.

Supply up to 2,000 records across `steps` and `decisions`. Use one stable
`id` per event and proposal, at most once in each list. Each record needs
the proposal ID, ticker, issuer, kind and observation time shown above.
Use offset timestamps no later than the first comparison. Fractional
seconds beyond microseconds are preserved.

- For `quote_refusal`, supply all three quote clocks with `null` for
  missing values. If the replacement quote has separate trade and
  delivery times, include both `replacement_event_at` and
  `replacement_received_at` alongside `replaced_at`. Either value may be
  `null`. A refusal in either list or a saved `last_consumed_at` requires
  both trades to be strictly later than recovery, the saved time and all
  retained clocks for this proposal. A later report of the same trade
  cannot clear the restriction.
- For other kinds, replace the three quote clocks with the boolean
  `accepted`. An accepted `rejection`, `release`, `cancellation`, `expiry`,
  `supersession` or `fill` closes this proposal. A failed attempt leaves it
  unchanged. An `approval` cannot reopen a closed proposal or waive the
  account checks.

Read `reviews[].entry_history` for matching, missing or conflicting
copies, terminal decisions and the quote cutoff. Conflicting copies
and closed proposals withhold sizing for the entire review. Records
for other proposal IDs cannot close this proposal. The risk ID covers
the supplied history, including records omitted from the report.
An event missing from both lists and all saved clocks cannot be recovered.

### Review a damaged refusal

For a risk review, a damaged timestamp in a refusal leaves the other
timestamps usable. The report adds `entry_history.malformed_clocks` only
when such damage occurs for this proposal. It counts unreadable values
in each copy, including a missing observation supplied as `null`. The
first comparison then sets a minimum cutoff for both quote sources.
Older trades and exact ties cannot support sizing. A later pair can
still be checked against the ordinary limits. Holding values and
confirmed loss limits remain visible.

For example, change the UK refusal's `observed_at` to `null` and repeat
the review. Check the first comparison time against `last_consumed_at`.
The malformed count is one, even though the trade and receipt times
survived. A valid time after the first comparison still invalidates
the input. Conflicting timestamps still block the proposal. This
recovery applies only to refusals in `review-risk`. Approval and closing
decisions still require valid observations. [Purchase verification](sale_chain.md)
keeps its strict receipt format and cannot use a damaged refusal to
grade a sale.

### Check session volume after an approval

Reuse the UK `market.json` from [the sizing example](#size-a-new-position).
This version 2 book proposes 200 shares. Two automatic approvals recorded
cumulative volumes of 1,000 and then 900 shares. The higher reading sets
the floor for the session.

```sh
stocklab demo --format risk-volume --market uk --output volume.json
stocklab review-risk --evidence market.json --as-of 2025-12-31 --risk-book volume.json
```

| Primary | Secondary | Suffix in `proposal_reasons` | `joint_quantity` |
| ---: | ---: | --- | ---: |
| Missing | 1,000 | `primary_volume_missing` | `null` |
| 1,000 | 999 | `secondary_volume_regressed` | `null` |
| 1,000 | 1,100 | Both reach the floor | 36 |

All three account checks remain `clear`. The first two comparisons
return `proposal_unavailable` for `entry_check`. The third uses the
usual stop and cost limits. Reported volume cannot establish liquidity
or a fill.

For an automatic approval, include the same `approval_quote` on the
accepted `approval` in both `entry_history.steps` and `entry_history.decisions`.
Include exactly `event_at`, `received_at` and `session_volume`. The times
must satisfy `event_at <= received_at <= observed_at` by the first
comparison. Different UTC offsets can represent the same instant.
A lone automatic approval adds `approval_unconfirmed`. Conflicting
copies add `entry_history_conflict`. Either blocks sizing. Manual
approvals omit the quote.
The trade time must fall between the session opening and close. Receiving
yesterday's trade today cannot carry yesterday's volume into this session.
A release keeps the earlier evidence visible and closes the proposal.

When replacing a cancelled proposal, keep the old automatic approval
and its cancellation in both lists under their original IDs. A release,
expiry, rejection or supersession has the same effect. The earlier quote
still sets a minimum for the same ticker, issuer and exchange session.
For example, if the cancelled approval recorded 150 shares, a replacement
for 10 shares needs fresh readings of at least 150 on both feeds.
Reusing the old trade triggers `volume_stale`. One-sided or conflicting
copies of the approval or closure trigger `approval_unconfirmed`.
The replacement needs its own approval. The old decision cannot close
or approve it. An unrelated open request supplies no minimum. StockLab
cannot reconstruct approvals or closures omitted from both lists.

On current quotes, add `session_volume` only for the proposed listing.
Use cumulative shares traded this session, an integer from 0 to
1,000,000,000,000,000 or `null` when unknown. The same range applies to
approval quotes. Both current events must advance beyond the approval
quote or the review flags `entry_quote_consumed`.

An automatic approval or a current volume field adds
`reviews[].proposal_volume`. It shows both readings, the count of matched
approvals with known volume in this session (`approvals`) and their
maximum (`floor`). A reading below the requested quantity triggers
`volume_shortfall` even without a floor. Otherwise, when a floor exists,
a missing or lower reading blocks sizing. Each reason names the source.
When a report is late, ambiguous or stale, its reading appears as `null`.
The other report can still show a valid reading.

An earlier quote refusal can also explain a volume shortage. In a
format 2 history, include the same optional field on the original
`quote_refusal` in both `steps` and `decisions`.

```json
{"shortage": {"session_volume": 40, "required_shares": 70}}
```

Both counts are whole shares in the range above. The reported count
must be smaller than the required count. Keep the original proposal
and event identifiers, listing and timestamps. Conflicting or one-sided
records produce `shortage_unconfirmed`.

If the next proposal requests only 20 shares, both feeds must still show
at least 40 for that listing and session. The earlier request for 70
explains the refusal. The highest reported count sets the new floor.
A new request for 80 would need at least 80. Each feed needs a new
observation after the refusal and recovery. A later receipt
of the old quote cannot clear the warning. Check `shortages` and
`shortage_floor` separately from the approval `floor`. Higher approval,
feed and current quantity requirements still apply. A refusal absent
from both histories cannot be reconstructed.

StockLab also remembers each feed's highest usable count across the
snapshots for this proposal. The two sources can report at different
times. Each must reach its own prior count as well as the approval
floor. A valid trade on one feed still counts when its counterpart is
late. A replayed approval trade cannot raise the minimum. The
`floor` field continues to show only the matched approval minimum.

For example, take an approval floor of 100 shares and a request for 10.
If one feed reports 150, 120, 145 and 150, the two middle readings
trigger `volume_regressed`. The final reading clears that feed's
volume warning. A missing count cannot erase the 150 or clear a
shortfall. Without an approval minimum or an outstanding volume
warning, the count remains optional. Replaying the complete book
after a restart restores the same checks.

A warning can coincide with a price refusal. Suppose a 10-share
proposal has a stop of 35. If the primary feed reports nine shares
at 35 and the two prices agree within tolerance, `proposal_reasons`
includes both `primary_volume_shortfall` and `primary_stop_reached`.
Even if the next count rises to 15, a disputed price or a price at
or below the stop on either feed keeps the warning open. The count
of 15 still raises that feed's minimum. When both prices are fresh,
within tolerance and above the stop, the primary feed must report at
least 15 shares again. Omitting its count leaves sizing unavailable.

## Verify a restart

StockLab reads the paper account again before returning its review. If a
holding, quote, receipt time or other input changes during the calculation,
the review stops. This includes a new trade at the same price. Wait for
the writer to finish and repeat the review. Whitespace and object key
order can change without invalidating the input.

This check compares two reads. It cannot detect an edit that was undone
before the second read or a later update. Use a stable local snapshot
when preparing a report for an agent.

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
