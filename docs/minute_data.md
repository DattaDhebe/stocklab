# Supply a minute panel for intraday research

A minute panel contains raw prices and receipt delays for several stocks on
one exchange. Use it to reconstruct all eligible setups on the same clock,
including periods when no stock qualified. To check just one recorded
attempt or refusal, see [Audit a recorded minute setup](intraday.md).

In the development checkout, every instant from the opening up to the
exclusive end of a minute session must belong to its exchange-local date.
The final interval may end exactly at midnight. A delayed receipt may
arrive on the next date. If a clock rollback briefly takes trading back
to the previous date, the panel fails validation.

## Try the fictional panel

```sh
stock-pick-lab demo --format minute-panel --market us --output sample.intraday.json
stock-pick-lab replay-intraday --input sample.intraday.json --minute-policy delayed
stock-pick-lab replay-intraday --input sample.intraday.json --minute-controls
```

Choose `us`, `uk`, `india` or `japan`. Each example supplies 240 prior
segments and three test segments ending on 19 December 2025. The fictional
150-minute segments deliberately repeat prices. The technical and turnover
scores favor different stocks. One test opening has only one traded share
to exercise rejection after submission. These examples test mechanics and
cannot establish predictive accuracy or executable liquidity.

## File format

Use the generated local JSON file as a template. Every listed field is
required. Keep source observations, review records and results private.
The CLI accepts files up to 64 MB. The demo symbols `SPL_A`, `SPL_B` and
`SPL_C` and issuer IDs `demo-A`, `demo-B` and `demo-C` are reserved.
Any one of these marks the entire panel and its controls synthetic even
when the input flag is false.

| Field | Meaning |
| --- | --- |
| `format`, `synthetic` | Integer 1 and a Boolean indicating fictional inputs. |
| `exchange`, `currency`, `timezone` | Uppercase exchange code, three uppercase currency letters and an IANA timezone such as `Europe/London`. |
| `capital` | Opening cash in local currency, from 0.01 through 10¹⁵. |
| `cost_bps`, `fixed_fee` | Integer round-trip basis points from 0 to 1,000 and a nonnegative fixed charge per sale in local currency, up to 10¹². |
| `minimum_turnover`, `reward_multiple` | Nonnegative minimum signal close times five-minute share volume in local currency, up to 5 × 10³⁰. The target uses 1 or 2 times the stop distance. |
| `test_start` | Inclusive first test date in exchange-local `YYYY-MM-DD` form. Earlier supplied sessions determine pool membership. |
| `listings` | Array of 1 to 100 objects with `ticker`, `issuer` and `lot_size`. Use distinct uppercase `EXCHANGE:SYMBOL` tickers, distinct stable opaque issuer IDs and positive whole lots of at most 10⁹ shares. Keep leading zeros. |
| `sessions` | Array of 241 to 5,000 objects with `start`, `end` and `observations`. The entire panel may contain up to 2,500,000 minute rows. |

Use raw local-currency units for **every** quote and amount. For example,
convert 125 pence to 1.25 when declaring GBP. The panel performs no
conversion or corporate action adjustment. Use JSON numbers with at most
eight decimal places. The parser stores prices, fees, capital and turnover
in units of 0.00000001 of the declared currency. That precision does not
define the exchange tick size.

### Trading segments

Supply one uninterrupted segment per local date in strictly increasing
order. The inclusive start and exclusive end lie on whole minutes. A segment
must contain 110 to 1,440 minutes in multiples of five. Use an ISO timestamp
with seconds and either UTC or the correct exchange-local offset. The
parser rejects fractional seconds that would lose precision at microsecond
resolution. Zero padding after the sixth decimal place is valid.

Do not bridge overnight gaps, halts or lunch breaks. For a split session
choose one comparable uninterrupted segment per date and disclose this
restriction when interpreting results. The file supplies its own schedule.
It cannot establish that an entire missing date, issuer or session was
included in the original opportunity set.

### Minute rows

`observations` maps each supplied ticker to an array. The first element
starts at the segment start. Each next element advances exactly one
minute. Supply exactly one row per minute. A missing listing for a whole
date is represented by omitting its key. Never fill missing minutes with
zero volume.

Each row contains seven ordered fields.

```json
[102, 103, 101, 102, 200000, 1000000, 2000000]
```

| Positions | Meaning |
| --- | --- |
| 1–4 | Raw open, high, low and close. Each lies between 0.00000001 and 10¹². Open and close must lie within the low and high. |
| 5 | Whole shares traded, from 0 to 10¹⁸ − 1. |
| 6 | `open_us`, the first traded opening price's availability in microseconds **after minute start**, from 0 to 59,999,999. Supply `null` exactly when volume is zero. |
| 7 | `close_us`, the complete minute record's receipt delay in microseconds **after minute end**, from 0 to 86,400,000,000. |

For a minute starting at 10:00:00, the example makes the opening price
available at 10:00:01 and the full record at 10:01:02. The opening print
does not reveal the completed minute's volume or price range. A reported
zero-volume row still needs a close receipt. Its prices cannot establish a
traded endpoint or support a five-minute extreme on their own.

## Which dates and stocks count

The parser validates all supplied rows, even for short histories. It first
counts pre-test sessions separately for each stock. A listing needs 240
such sessions to enter the main pool. It then intersects the dates for those
members. A shared training history can therefore contain fewer than 240
dates. At least one shared training date and one test date must remain.
Missing a pool member on any supplied test date invalidates the comparison.

`coverage.listings` preserves each listing's own training and test counts,
eligibility and exclusion reason. `coverage.excluded_dates` identifies
dates outside the shared grid. The panel's `latest_receipt` is the latest
UTC receipt across **all** supplied observations, including excluded ones.

For an individual comparison, `matched=True` uses the main pool's exact
dates. With `matched=False`, a listing needs 20 prior sessions and at least
one test session on its own dates. This can include a listing excluded from
the pool. Its own result reports the date basis and original pool membership.
Keep the accounts separate. Reusing a stock, date or price in more than one
comparison adds no independent evidence.

```python
from stock_pick_lab.minute_panel import demo_panel, parse_panel

panel = parse_panel(demo_panel("uk"))
ticker = panel.coverage["eligible"][0]
matched = panel.individual(ticker, matched=True)
own = panel.individual(ticker, matched=False)
session = matched.sessions[-1]
print(session.date, session.signals[105], session.excluded)
```

## Opportunity clock

The first signal closes 105 minutes after the segment starts. Signals repeat
every five minutes through five minutes before the end. Each decision uses
only the preceding 105 minutes of that listing and occurs ten seconds after
the signal closes. A receipt exactly at that cutoff qualifies. A receipt
one microsecond later excludes that setup. The same record may become
available for a later signal.

Each window uses [the 21-bar setup rules](intraday.md#how-a-setup-qualifies),
including traded endpoints and volume-supported extremes. The technical
score equals relative volume times signal close divided by the difference
between close and the recorded stop. Relative volume compares the latest
five-minute volume with the prior 20-bar mean. The score is an exact ratio.
Turnover is signal close times signal volume. Candidate lists are ordered
by ticker before account-specific ranking or sizing.

Every slot appears in `signals`, even when its list is empty. One primary
exclusion per unsuccessful listing and slot goes into `excluded`. Receipt
timing is checked first, followed by the traded signal close, bar integrity
and setup conditions. Summing candidate counts and exclusions recovers the
number of slots times the number of stocks. A candidate is only a
qualifying setup. Order submission, fills, rejection, sales and label
availability require their own checks.
