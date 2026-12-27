# When simulated cash becomes available

A signal fixes the names that can use the next opening. Check the
reservation rule before comparing share counts. The toolkit uses different
budgets for independent sale labels, shared daily cash and intraday accounts.

| Simulation | Fixed at the signal | What opening prices can change |
| --- | --- | --- |
| [Independent five-session sale](economics.md) | Ticker, stop, prior volume and a money budget of 10% of starting capital. The displayed share count is a preview. | Size whole lots at the slipped opening within that budget and prior volume cap. Reject an ineligible opening. |
| [Shared daily cash](economics.md#reading-the-comparisons) | Reserve names and whole shares in priority order. Commit cash and planned stop loss together. | Accept the reserved quantity or decline the entry. A cheaper purchase cannot enlarge another allocation. |
| [Intraday account](minute_account.md) | Reserve a single name and maximum quantity at the signal close. | The sizing open can reduce or cancel the reservation. A separate execution open can accept or reject the submitted quantity. |

## Five-session cash example

Suppose two stocks in the same sector pass the correlation check. Each
closed at 100, has a stop at 96 and trades in individual shares. Assume
100,000 in cash and initial capital, ample volume, one currency unit
per price unit, 20 basis points in round-trip fees and 5 basis points of
slippage per side.

The sector can use 10,000. The maximum entry after slippage is 100.50
and the purchase fee adds 0.1005 per share at that price. The first
stock reserves 99 shares for 9,959.4495. Its planned stop loss fits
the risk limit. The 40.5505 left in this sector cannot reserve even
one share of the second stock.

If the first stock opens at 99.50, the shared account still buys at
most 99 shares. The independent sale calculation can fit 100 shares
in its own 10,000 budget. If the first stock opens at 101, the price
gap disqualifies it. Neither opening makes the second stock eligible
for the shared account.

The shared account uses consecutive five-session windows. The fifth
session's scheduled decision releases the balance for the next signal,
including any proceeds from earlier stops. A missing mark during
exposure can halt that account. [Dated evidence](evidence.md) arriving
later may resolve an independent label without revising the earlier
funded balance. A simple CSV cannot establish when a price was received.

## Intraday example

Use the same initial cash and percentage charges, a fixed fee of 1 per
sale and lots of ten shares. Assume a signal at minute 105 with a close
of 100, a stop of 95 and a target of 115. The account reserves 90 shares
after checking the purchase cost, planned stop loss and net reward.
If the sizing print at minute 110 is 101, only 80 shares fit. In the
delayed policy, a minute 111 opening of 99 retains those 80 shares.
An opening of 102 breaks the risk limit and rejects the whole order.
The runner-up at minute 105 gets no replacement order.

Each new five-minute decision checks slot availability ten seconds
after its boundary. If the last report needed for a sale arrives one
microsecond after that cutoff, the stock still occupies the slot for
that decision. A later setup may use the released cash. An unresolved
holding at segment end halts that account.

The [learned comparison](minute_replay.md) uses the same reservation
sequence as the fixed rule. It admits training sales only when their
required receipts precede the opening of the new test block. A later
target or stop can change the outcome of a purchase without changing
the preceding shortlist.

## Verify the examples

From a source checkout, run the synthetic regression tests.

```sh
python -B -m unittest tests.test_signal_budget -v
```

These examples test chronology and accounting. They cannot establish
opening liquidity, validate a return forecast or authorize an order.
