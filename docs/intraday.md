# Audit a recorded minute setup

For selection across several stocks, including withheld orders and
simulated exits, use the separate [intraday replay](minute_replay.md).

Use `audit-intraday` to check one historical attempt or refusal against an
uninterrupted segment of one listing. The command reads one local JSON file.
It cannot verify the feed, exchange calendar, actual receipt times or execution.
It does not place orders or estimate future returns.

## Try a fictional record

```sh
stock-pick-lab demo --format intraday --market us --output demo.intraday.json
stock-pick-lab audit-intraday --input demo.intraday.json
```

The example reconstructs a `breakout` with a signal close of 102, a stop of
98 and a target of 110. The average true range is 2. The recorded attempt is
five minutes after the signal. The other examples use `uk`, `japan` and
`india`. Their clocks and prices are fictional.

For a Python check, `demo_intraday` returns the same JSON-compatible dictionary.
Here a refusal still carries the original setup.

```python
from stock_pick_lab.intraday import audit_intraday, demo_intraday

data = demo_intraday("japan")
data["record"]["attempted"] = False
report = audit_intraday(data)
assert report["matched"] and report["eligible"] and not report["attempted"]
```

## Supply the original observations

Use the generated file as the schema. Every field is required. Keep the
original record and receipt times private. Do not reconstruct them from a
later price chart.

| Field | Meaning |
| --- | --- |
| `format`, `synthetic` | Integer 1 and a Boolean identifying fictional inputs. |
| `ticker`, `issuer` | Uppercase `EXCHANGE:SYMBOL` for one stock and an opaque issuer identifier. Repeat both exactly on every minute. |
| `currency`, `timezone` | Three uppercase currency letters and an IANA timezone such as `Asia/Tokyo`. |
| `segment_start`, `segment_end` | Inclusive start and exclusive end of one continuous trading segment provided by the caller. Do not bridge a lunch break, auction, halt or session boundary. |
| `signal_end` | Exclusive end of the five-minute signal bar. The required 105 minutes end here. |
| `decision_utc`, `attempt_utc` | Recorded decision and subsequent attempt or refusal times, both in UTC. |
| `minimum_turnover` | Explicit nonnegative minimum for signal close times five-minute volume, in the file's quote units. For a quote in pence this amount is in pence. No FX conversion or inferred venue minimum applies. |
| `reward_multiple` | Integer 1 or 2. |
| `minutes` | Array of 105 to 10,000 records. Each contains `ticker`, `issuer`, `start`, `received_at`, `open`, `high`, `low`, `close` and `volume`. |
| `record` | Object with Boolean `attempted`, the original `label`, `stop` and `target`. |

Write timestamps with a calendar date, `T`, seconds and an explicit offset.
Use `Z` or `+00:00` for UTC. Fractional seconds must be exact to the
microsecond. A feed may pad the fraction with zeros. For example,
`12:00:00.123456000Z` is equivalent to `12:00:00.123456Z`, while
`12:00:00.123456001Z` fails validation even at a decision cutoff.
Segment and minute boundaries and `signal_end` must fall on whole minutes.
Use UTC or the valid exchange-local offset at each boundary.

The five-minute grid starts at `segment_start`. The signal must end exactly
on that grid. The decision must be at or after the signal and strictly before the attempt.
The attempt must be at least five minutes after the signal and before the
segment ends. A delay never advances the signal window. Each minute must
finish before or at its receipt time. The 105 setup minutes must be received
by the decision. Extra minutes within the segment must also have been
received by the attempt. The audit ignores all extra bars after validating
their identity, timestamps, prices and volume. It orders minutes by absolute start time, rejects
duplicates and never fills a gap.

Use raw per-share prices from 0.00000001 to 1,000,000,000,000 in consistent
units and a nonnegative integer share count below 10¹⁸ per minute. Use JSON
numbers with up to eight decimal places for prices, levels and the turnover
minimum. Check that the numbers retain the intended precision after JSON
decoding. Internal calculations use exact ratios of the decoded values.
Recorded levels round independently to eight decimal places, ties to even.
Displayed metrics can have fewer significant digits. This precision convention
does not establish an exchange tick size.

## How a setup qualifies

The audit groups the required history into 20 prior five-minute bars and one
signal bar. Each uses its first open, highest high, lowest low, last close
and summed volume. The first and last minutes must report positive volume.
At least one minute with positive volume must support each extreme.

1. Prior total volume must be positive. Signal volume must reach the mean of
   the prior 20 volumes. Signal high must exceed low and close times volume
   must reach the declared minimum.
2. Each true range is the greater of the high and previous close minus the
   lesser of the low and previous close. ATR is the simple mean of the final
   14 true ranges, including the signal.
3. Three times ATR must be positive and at most 10% of the signal close.
   That close must be at most the mean of the prior 20 closes plus three ATR.
4. Distance is the larger of twice ATR and the signal close minus the lowest
   low of the final five bars plus one quarter ATR. Distance cannot exceed
   10% of the close. Subtract the distance and round to the recorded stop.
   A rounded stop more than 10% below the close also fails `stop_risk`.
   The target is close plus the reward multiple times the unrounded distance.

The first matching pattern wins.

| Label | Required evidence |
| --- | --- |
| `reversal` | Signal low below every prior low and signal close above both the immediately preceding high and the signal open. |
| `breakout` | Signal close above every prior high. |
| `momentum` | Last three closes strictly increasing, ending above the mean of the prior 20 closes. |

A qualified setup must have the matching label and levels even when refused.
An unqualified refusal must have `attempted` set to `false` and null label,
stop and target. In that case `eligible` is false and `reasons` lists the
failed checks. An attempted entry without a qualifying setup, a mismatch
or malformed evidence fails the audit. A successful `matched` result measures
agreement with the supplied record only. It provides no evidence of
profitability, available liquidity or stock-picking accuracy.

To follow the recorded level through a hypothetical sale, use the
[minute panel replay](minute_replay.md). A target touch alone cannot
establish a fill. The [account](minute_account.md#sales-and-missing-outcomes)
checks traded volume and limits target proceeds to the original level,
including when a later opening permits a retry.

For each purchase the replay keeps the original terms, the observed minutes
and the sequence of refused sales until the position closes or the session
ends. If a stop first fails for lack of volume, a later rebound still counts
as a stop retry. Each retry uses its own opening price and remaining volume.
Reports can arrive together or out of order. Cash stays tied up until the
latest required report is available.

The replay also checks the five completed minutes between the signal and
sizing, including their receipt delays. It retains the opening price used
for sizing and the delay before that print was observed. It checks these
observations before processing the purchase and again before reporting a
sale or unresolved position. A missing or replaced observation stops the
replay, even if the replacement would have produced the same quantity.

For example, suppose sizing used a 10:15 opening price of 100 and a delayed
purchase used the 10:16 open. A later report that the 10:15 price reached
95 cannot trigger a stop on that position. The 10:15 high, low and final
share count were unknown at sizing. A change to the opening price itself
would invalidate the evidence used to size the order.

A complete sequence with no eligible sale leaves an unresolved position.
A missing step, changed observation or disputed receipt makes the replay
fail before it can credit proceeds or report an unresolved position. These
checks establish consistency within a simulation. They cannot authenticate
market data or confirm an actual fill.
