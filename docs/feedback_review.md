# Would earlier positive calls have changed this pick?

Ask your agent to compare one issuer at two decisions.

> Use the swing horizon and the reviewed feedback filter. Show me the original forecast, the estimate based on earlier sales, and the correction based on previous positive calls. What changed in filings, news, the stop and the target? Separate a rising sale price from a profit after costs. Tell me when the history is too short.

## Try it offline

Run this Python example from a fresh directory with the CLI installed. It creates a fictional US forecast book. It has too little training history for a new adjustment. A zero offset and an inconclusive comparison are expected.

```python
import json
import subprocess


def lab(*args):
    return json.loads(subprocess.check_output(["stock-pick-lab", *args]))


demo = lab("demo", "--format", "horizon-replay", "--market", "us", "--output", "practice")
book = ["--evidence", demo["evidence"], "--selector", "full",
        "--book", demo["book"], "--study-id", demo["study_id"]]
picks = lab("pick-stocks", *book, "--as-of", demo["last_signal"],
            "--horizon", "swing", "--feedback-filter", "reviewed")
for pick in picks["matches"]:
    pair = pick["feedback"]
    print(pick["ticker"], pick["current"]["direction"], pair["current"]["status"])
    print("Now", pair["current"]["models"])
    print("Before", pair["previous"] and pair["previous"]["models"])
    print("Change in profit probability in percentage points", pair["profit_change_pp"])

replay = lab("replay-horizons", *book, "--as-of", demo["as_of"],
             "--positive-feedback", "--funded-horizons", "--detail-limit", "0")
print(replay["feedback_review"]["status"], replay["feedback_review"]["checks"])
```

The first command uses the last scheduled signal. The later close provides time to evaluate the simulations. A query at that later close cannot reuse a stale pick.

## Use it with an agent

Start [the server](agents.md) with the same evidence, book, study ID, selector and signal date. Add `--horizon-replay --positive-feedback`. The server prepares the projections once at startup. Use `pick_stocks(horizon="swing", feedback_filter="reviewed")` or choose `positional`. Set `updated="either"` to require a new filing or news item. Keep the [entry and exit scenarios](picks.md) conditional on the original screen.

| Feedback filter | What it selects |
| --- | --- |
| `any` | Default picker without feedback fields |
| `reviewed` | All projected original ranks, including abstentions |
| `original_positive` | The original horizon forecast passed both tests |
| `confirmed` or `vetoed` | The feedback estimate agreed or disagreed with an original positive call |
| `added` or `removed` | Confirmation changed compared with the unmodified refit **on that date** |
| `adjusted` | Prior sales met the requirements for an extra correction, even if the decision stayed the same |

The two dated projections appear in `feedback.current` and `feedback.previous`. Check their signal dates, training cutoffs and fallback states. Probability changes compare the feedback estimates across dates. A missing prior forecast or changed issuer leaves the change unknown. For actual membership changes across decisions, use `call_filter`. A veto alone gives no basis for forecasting a price fall.

The CLI calculates this diagnostic when requested. For either interface add `--retry-after-receipt` to use the first eligible opening strictly after the refusal was received. By default blocked targets use the standing retry rule. Compare `feedback_retry_after_receipt` and `feedback_replay_id` with the same replay settings, evidence and cutoff. Report the funded `comparison_id` separately because cash and issuer review settings can differ. Keep the original installed version with each study.

## Read the ten checks

Read [how the corrections learn](positive_feedback.md) and [how to reconcile purchases](funded_matches.md). The checks are fixed for the swing horizon. The first planned signal year is the warmup. Years two and three form the main sample. The fourth is a separate follow-up and can be partial.

- On the same original positive calls at ordinary costs, compare mean squared probability errors against the refit. Net-profit error must fall and sale-rise error must stay level or fall in each sample. Inspect the bounds for unresolved outcomes.
- For the funded test, supply `--funded-horizons`, the [issuer notices](notices.md) via `--notices`, and `--split-on` at the start of the fourth signal year. Keep rank allocation, standard stops and first-close review. Earlier cash runs continuously through the first three years. The follow-up starts with fresh cash.
- The earlier ordinary account needs higher positive net profit, positive expectancy, a profit factor above 1.5 and no increase in closing drawdown. The earlier doubled-cost and later ordinary accounts must also be profitable. Missing comparisons, zero completed sales or an undefined profit factor cannot pass the corresponding check.

`feedback_review` reports the individual verdicts and counts. A measured failure stays visible alongside unknowns. Even `met_in_sample` is a development result. Check the benchmark, sample size, unresolved observations and overlapping exposures. Only independent evidence can test whether these findings carry forward. The diagnostic cannot change a recorded prediction or authorize a trade.

The simulator also checks that a completed sale has a valid exit reason and that any recorded final attempt matches the exit and was unblocked. A contradictory exit stops the comparison before it contributes to training. For externally supplied paper receipts use the [position and execution checks](sale_chain.md).
