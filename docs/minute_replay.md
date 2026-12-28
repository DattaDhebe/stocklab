# Replay the intraday shortlist

A price can reach the target after a stock was rejected. To find out
what a historical account could have held, start before ranking. Keep
all eligible alternatives, failed sizing checks, withheld reservations,
unfilled orders and unknown exits. The replay works offline on a
[supplied minute panel](minute_data.md) for one exchange. The separate
[setup audit](intraday.md) checks one recorded pattern.

## Run a comparison

Use a new directory. The example prices and volumes are fictional.

```sh
stock-pick-lab demo --market uk --format minute-panel --output sample.intraday.json
stock-pick-lab replay-intraday --input sample.intraday.json --output saved.intraday.json
stock-pick-lab replay-intraday --input sample.intraday.json --minute-record saved.intraday.json
stock-pick-lab replay-intraday --input sample.intraday.json --minute-policy cost --minute-controls
stock-pick-lab replay-intraday --input sample.intraday.json --retry-after-receipt
```

The default technical account buys the first stock on two dates.
It exits at a target and a stop. In the last session a submitted
purchase is rejected because the execution minute has too little volume.
Check `counts.buy_rejected` and the `participation` reason. A missed
purchase never enters the denominator of closed sales.

A new `--output` file is created exclusively. To check one later, use
the same settings and supply it as `--minute-record`. The entire report
must match, including implementation, input, policy, training folds,
event digests and displayed events. Editing a rejection count, deleting
an order or swapping inputs fails even when ending cash stays the same.
Preserve the original report independently. A matching local digest
cannot establish authenticity or when the record was made.

Reports with `target_cap_version` equal to 1 apply the planned price
ceiling to every [target attempt](minute_account.md#sales-and-missing-outcomes),
including retries. The capped sale flows through fees, cash, training
returns and test results in both pooled and individual accounts. Raw
observations enter the event digest even when `--minute-limit 0` hides
all event details. Keep reports produced by earlier releases with the
matching implementation.

## Five execution scenarios

Choose `--minute-policy` before looking at returns. The first eligible
decision uses 105 completed minutes, then waits five more minutes for
a sizing open. A zero-volume or late sizing print cannot qualify.
See the [account rules](minute_account.md) for price units, lots,
participation, stops, targets and retry timing.

| Policy | Entry after the sizing minute starts | Time reserved for exits | Extra requirement |
| --- | --- | --- | --- |
| `immediate` | Same print, hypothetical | 10 minutes | Observed sizing open |
| `delayed` (default) | Next minute | 10 minutes | Separate execution check |
| `reserve` | Next minute | 30 minutes | Earlier end to reservations |
| `coverage` | Next minute | 30 minutes | 20 usable prior windows |
| `cost` | Next minute | 30 minutes | A strictly positive estimated gain after charges |

The two window checks take the previous 20 sessions on the account's
calendar. Each must share the local opening time and segment length.
At the same execution minute in each prior segment, divide the highest
traded price through its end by that minute's traded opening price.
Require every close receipt by today's sizing decision. A missing
opening trade or late window withholds the purchase. The cost case
applies the average ratio to today's sizing price, rounds down to an
accounting tick and caps the result at the candidate's original target.
The `cost_test` object retains the raw `mean_high_factor`, the capped
`estimated_sale` in ticks and `estimated_net` in currency units after
both invoices on the proposed quantity.
An earlier high is an optimistic observation. It establishes neither
available volume nor the ability to exit at that price.

## Read the results

- `coverage` records the input population, short histories and shared
  calendar. `opportunities` counts setups and disagreements before
  entry deadlines or capital constraints. Each listing and five-minute
  decision contributes a setup or a primary exclusion.
- `accounts` compares technical and turnover rankings under ordinary
  and doubled charges. Each has a fixed rule and a separate learned
  rule. The first account is fixed, technical, ordinary cost. Each
  starts from the same cash at the test boundary. Cash earns zero.
- A separate training account continues across the test dates. Every
  20 test sessions the learned rule freezes a new ranking. Only sales
  whose receipts preceded that block's first open contribute. Each
  listing and pattern needs 20 sales and a strictly positive arithmetic
  mean of net profit divided by entry cost. Exact ratios decide ties
  and eligibility. Check `last_fold` for published counts and means.
- A missing exit halts that account. A training halt withdraws learned
  estimates from the first block where the failure is known. A delayed
  receipt cannot change an earlier block. The fixed test keeps its
  own cash and history. Pending settlement defers reuse of the account.
- Use `--minute-controls` to replay each listing alone on shared dates
  and on its own supplied dates. A stock with 20 earlier sessions can
  have an individual comparison even when it lacks the 240 required
  for the main pool. Insufficient controls stay visible. Do not add
  these overlapping accounts together.
- `last_events` shows the last five events per pooled test account.
  Use `--minute-limit` from 0 through 100. Event prices, turnover,
  fees and balances use integer ticks, 100 million per currency unit.
  Account totals and estimated cost-test profit use local currency.
  The default assumes standing protective exits and retries are in place
  at entry, so they can operate before the agent receives a rejection.
  Add `--retry-after-receipt` to require a later opening strictly after
  the purchase and all minute reports through the first refusal are
  known. Equality is too early. See [retry timing](minute_account.md#compare-retry-timing)
  for a delayed receipt or a simultaneous blocked exit. Compare both reports
  separately and keep the same timing flag when checking a saved file.
  A new discretionary purchase must wait for available cash.
- Report strictly positive net wins over completed sales, the Wilson
  interval, price rises without profit, net expectancy per sale and
  closing drawdown. A halted account has no final return or drawdown.
  Idle cash has no win rate. There is no market benchmark in this
  panel. Dependence can make the intervals too narrow.

### What remains measurable after a halt?

Read `observed_drawdown` for each account. It counts reconciled closes
in `closes` and ends at `through`. A date skipped for pending settlement
and a date ending with unresolved holdings contribute no close. Starting
cash establishes the initial peak. With no closes, the maximum percentage
is null. `worst_date` is the first date of the deepest positive decline
and is null if there was no decline.

For example, an account starting at 100,000 and closing at 99,591.60
has an observed decline of 0.4084%. If the next session ends with an
unresolved holding, the observed figure remains available. Full-period
`closing_drawdown_pct`, `return_pct` and `closing_cash` stay null.
Prices between closes can imply larger losses.

## Ask the agent

```sh
stock-pick-lab demo --market uk --format evidence --output daily.evidence.json
stock-pick-lab serve --evidence daily.evidence.json --as-of 2025-12-31 --minute-panel sample.intraday.json --minute-record saved.intraday.json
```

The [MCP server](agents.md) validates the venue and receipt cutoff at
startup. It exposes `replay_intraday()` only when configured. The daily
universe and minute panel stay separate.

> Where did the rankings disagree? Show the selected stock, its stop,
> target and rejection reason. Did earlier sales support the learned
> rule? Show unsettled holdings, fees and doubled-cost results before
> comparing either account with cash.

This is a historical simulation. It cannot verify execution, improve a
live model automatically or authorize orders.
