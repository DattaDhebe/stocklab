# Trace one simulated intraday account

Use this replay to explain which stock received a slot, why a purchase
failed and when cash from a sale became available. It uses one uninterrupted
segment of a [validated minute panel](minute_data.md). It cannot verify
execution depth, establish forecast accuracy or place an order.

## Inspect a fictional session

```python
from stock_pick_lab.minute_account import simulate_day
from stock_pick_lab.minute_panel import demo_panel, parse_panel

panel = parse_panel(demo_panel("uk"))
session = next(s for s in panel.sessions if s.date >= panel.test_start)
day = simulate_day(panel, session, panel.capital,
                   ranking="technical", stress=1, delay=1, reserve=10)
for event in day.events:
    print(event["minute"], event["ticker"], event["kind"],
          event["status"], event["reason"])
if day.unresolved:
    print("Unresolved position", day.unresolved)
else:
    assert day.cash == panel.capital + sum(s.net for s in day.sales)
    print("Closing cash in ticks", day.cash)
```

The Python account uses integer ticks of **0.00000001 local currency units**.
Minute zero starts at the supplied segment opening. Each event retains the
original `signal` minute and its own `minute`. Several events may refer to
one decision. Count `buy` events with status `filled` for simulated
purchases and use `day.sales` for completed round trips.

## How a slot moves through the account

| Stage | Rule |
| --- | --- |
| Candidate | At each five-minute boundary from minute 105, use only setups available ten seconds later. The account allows one position or outstanding instruction and up to three filled purchases per date. |
| Rank | Sort by descending technical score or signal turnover, then ticker. An optional training filter admits only positive supplied means for the exact ticker and pattern. Larger means come first. The comparison preserves exact fractions even if displayed means tie. |
| Reserve | Try up to three ranked names in order. Only a failed size at the signal lets the next name claim that opening. Keep all candidates and exclusions in the event list. |
| Size | Five minutes later, wait ten seconds for a traded opening print and the intervening minute reports. Withhold the reservation for late reports, a traded stop or target touch during the wait, an unavailable opening or a failed size. A cost test may also veto the purchase. |
| Submit | The immediate case (`delay=0`) hypothetically uses the sizing print despite the time needed to observe it. The delayed case (`delay=1`) uses the next minute's opening. Both keep the submitted quantity fixed. A failed order occupies the instruction interval and cannot hand its opening to another name. |

For example, a signal at minute 105 uses the sizing open at minute 110.
The delayed purchase attempts minute 111. A veto at 110 leaves the next
signal free to seek an opening at 115 or later. A submitted order that
fails the minute volume check blocks the 110 signal.

An optional Python `veto(ticker, execution_index, price, quantity)` receives
the price already observed for sizing. It must use only earlier evidence
and return a JSON object with `reason` set to null to proceed or a nonempty
reason to withhold the purchase. The event retains this object as `cost_test`.
The caller supplies training means and prior evidence for any cost test.

## Quantity, charges and capacity

A whole-lot purchase including fees may use up to 10% of current cash.
The planned loss at the stop including both fees must fit within 0.5% of
cash. The net target gain must cover that planned loss. The sizing print
can reduce the reserved quantity. A subsequent opening outside the stop
and target range, at either boundary, or one that breaks a sizing
constraint rejects the order.
Gaps and failed sales can produce a larger realized loss.

Each side pays its own price times shares times `cost_bps / 20000`,
rounded up to an integer tick. Add `fixed_fee` once to a filled sale.
Stress doubles each complete charge. Rejected orders incur no fee.
Prices use the specified prints and protective levels with no additional
spread or slippage model.

Each minute permits at most `floor(volume / 1000)` shares for both sides
combined. After a purchase of 99 shares in a 130,000-share minute, only
31 remain available. A full immediate sale of 99 shares would fail. This
retrospective check cannot establish the liquidity available at the open.

## Sales and missing outcomes

An opening below the stop realizes the lower opening price. A clear opening
above target uses the target. If both levels trade within one minute and
their sequence is unknown, the stop wins precedence. A blocked protective
sale retries at subsequent openings, keeping its original trigger and
trigger minute. A target retry receives the **lower of the traded opening
and the original target**. A stop retry uses the traded opening.

For a target of 110, an opening of 118 with insufficient volume produces
no proceeds. If the first eligible retry opens at 125, the account credits
110 per share before charges. An opening of 94 instead credits 94.
The simulation computes the sale fee on the credited price. Both retry
timing policies use this rule.

Each target attempt keeps the planned `target` and the raw
`observed_price` in ticks. Its `price_source` is `open` for a gap or
retry and `high` for a touch within the minute. The high establishes a
touch only. The event's `price` records the capped attempt, and only a
filled sale changes cash. Without traded volume, the price, observation
and source remain null.

Keep the final 10 or 30 minutes for liquidation. Exclude late entries
before ranking and attempt to sell at each five-minute opening during the
reserve. Protection remains active after a rejected liquidation. An
unsold holding appears in `day.unresolved`. Stop that account and withhold
its ending performance. Remaining cash excludes the purchase debit and
assigns no liquidation value to the holding.

### Compare retry timing

The default `retry_after_receipt=False` preserves the original standing
instruction replay. It can use a later opening while the failed minute's
report is still in transit. To measure sensitivity, repeat the same call
with `retry_after_receipt=True`. Keep the two runs separate.

In the stricter replay, the retry minute must **start strictly after**
the last report needed to establish the first refusal. This includes
the original purchase and every intervening minute through the refusal.
A delayed purchase report can therefore set the boundary, even when
the refusal itself arrived earlier. A report arriving at 09:56:00 UTC
rules out the 09:56 open even if its print reaches the observer later.
For a protective sale the next possible opening is 09:57. A scheduled
liquidation still waits for a five-minute liquidation slot. Both cases
require sufficient traded volume for the original quantity.

The account tracks the first failed liquidation and the first failed
protective sale separately. Later failed retries leave those times fixed.
If both apply, a retry must clear both times. A first stop or target
remains active after a failed liquidation, including during a minute
whose scheduled retry was premature. A new level touch cannot replace a
pending protective trigger. An ineligible retry leaves cash and fees
unchanged and cannot close a lot or produce a return.

If limited volume blocked a scheduled liquidation and a protective
sale in the same minute, the rejection records `blocked_protection`.
The next eligible attempt retains that stop or target, even after
a rebound. The replay checks the purchase and each refusal in order
before reporting settlement. Keep exact integer microsecond delays.

Strict sell events give the UTC minute start in `opening_at`, that minute's
report time in `received_at`, the applicable time boundary in `retry_after`
and the observed retry opening in ticks in `retry_open`. The last two fields
are null on initial attempts. A missing print also leaves `retry_open` null.
For an otherwise liquid early attempt, look for `stop_retry_not_yet_known`,
`target_retry_not_yet_known` or `liquidation_retry_not_yet_known`. A
rejected quote is evidence only. Include prices in proceeds only for
`filled` events.

### Cash and outcome availability

`Sale.cost` includes the original purchase charge. `gross` measures the
price difference times shares. `net` deducts both charges. Zero net is
breakeven. `Sale.available` includes the latest applicable minute receipt
through the sale. Hold the slot until that evidence is available.
`Day.available` also counts rejected orders, including reports arriving
on a later date. It is null if there were no submissions. When carrying
cash between dates, wait until that receipt precedes the next segment
before reusing the account.
