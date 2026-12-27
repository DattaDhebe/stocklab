# Does a price rise cover the cost of this many shares?

A stock can sell above its entry price and still lose money after fees. Ask your agent to compare a specific quantity on the two original signal dates.

> Use the swing horizon and 100 shares. What changed in the filings, news and forecast since the previous decision? Show the cash requirement, planned stop loss and estimated probability of a net gain at ordinary and doubled costs. Flag an invalid lot, a quantity above the independent limits or insufficient historical evidence. How often did the extra check change the shortlist?

The estimate is an optional historical diagnostic. It leaves the original forecast, direction, rank, stop and target intact. Never increase the proposed size just to pass a threshold.

## Try it offline

Run this Python example from a fresh directory with the CLI installed. The fictional book is deliberately short. It shows the cost and risk calculations while withholding probabilities with insufficient support.

```python
import json
import subprocess


def lab(*args):
    return json.loads(subprocess.check_output(["stocklab", *args]))


demo = lab("demo", "--market", "us", "--format", "horizon-replay", "--output", "sizes")
inputs = ["--evidence", demo["evidence"], "--selector", "full",
          "--book", demo["book"], "--study-id", demo["study_id"]]
picks = lab("pick-stocks", *inputs, "--as-of", demo["last_signal"],
            "--horizon", "swing", "--order-size", "100")
for pick in picks["matches"]:
    pair = pick["order_analysis"]
    print(pick["ticker"], pair["change_pp"])
    for date in ("previous", "current"):
        row = pair[date]
        if row is None:
            print(date, "No matching recorded offer")
            continue
        for cost in ("normal", "doubled"):
            case = row[cost]
            print(row["signal_date"], cost, case["required_cash"], case["planned_stop_loss"],
                  case["within_independent_limits"], case["probability"], case["reasons"])

review = lab("replay-horizons", *inputs, "--as-of", demo["as_of"],
             "--quantity-model", "--funded-horizons", "--detail-limit", "2")
print(review["quantity_review"]["status"], review["quantity_review"]["checks"])
print(review["quantity_model"]["overlap"]["swing"]["states"])
```

For [MCP](agents.md), start the server with the same signal-date inputs, `--horizon-replay` and `--quantity-model`. Ask for `pick_stocks(horizon="swing", order_size=100)` or choose `positional`. The server computes the annual samples once at startup. Use `--positive-feedback` as well to inspect a separate [positive-call comparison](feedback_review.md). Each model compares against the original refit. Neither feeds the other.

## Check the agent's answer

Try one of these requests on the fictional US book above. Keep the same
`swing` horizon and 100 shares in each language.

**English**

> Compare 100 shares on the two signal dates. Show cash needed and planned
> loss at the stop under ordinary and doubled costs. Which orders exceed the
> limits? Flag missing forecasts and explain any unavailable profit estimates.

**हिन्दी**

> दोनों संकेतों की तारीखों पर 100 शेयरों की तुलना करें। सामान्य और दोगुनी लागत पर
> कितनी नकदी चाहिए और स्टॉप पर अनुमानित नुकसान कितना होगा? किन ऑर्डरों की
> मात्रा सीमा से ज़्यादा है? बताएँ कि कौन सा पूर्वानुमान उपलब्ध नहीं है और लाभ की
> संभावना का अनुमान क्यों नहीं लगाया जा सकता।

**日本語**

> 2回のシグナルについて、100株ずつで比較してください。通常のコストとその2倍の
> コストで、必要資金と損切り時の想定損失を示してください。どの注文が上限を超えますか。
> 欠けている予測を明示し、利益が出る確率を推定できない場合は理由を説明してください。

**Español**

> Compara 100 acciones en las dos fechas de señal. Muestra el efectivo necesario
> y la pérdida prevista al alcanzar el nivel de salida por pérdidas, con costes
> normales y duplicados. ¿Qué órdenes superan los límites? Indica qué pronósticos
> faltan y por qué no se puede estimar la probabilidad de obtener un beneficio.

The example returns three sets of amounts in USD, rounded to cents.
The loss columns show the planned loss if the stop fills as assumed.

| Ticker | Signal date | Cash | Loss | Cash at twice the cost | Loss at twice the cost |
| --- | --- | ---: | ---: | ---: | ---: |
| XNAS:SPL_TURN | 2025-08-26 | 14,412.30 | 803.07 | 14,420.94 | 826.69 |
| XNAS:SPL_TURN | 2025-08-27 | 14,419.34 | 824.09 | 14,427.99 | 847.70 |
| XNAS:ALPHA | 2025-08-27 | 25,169.24 | 1,536.83 | 25,184.33 | 1,577.92 |

All three proposals exceed the independent limits at both cost levels.
`XNAS:ALPHA` has no matching earlier offer. The book lacks enough earlier
sales to estimate a net gain for either stock. Leave the probabilities
and their changes unavailable. A price forecast cannot fill this gap.

## Read one pick

- Supply a whole-share count between 1 and 2,147,483,647. A missing forecast for that date never carries forward. The earlier record must refer to the same issuer. An invalid lot withholds the cash calculation and probability.
- `required_cash` and `planned_stop_loss` use the upper edge of the permitted entry range and the recorded stop. They describe the requested size, even if it exceeds the limits. A gap or blocked sale can produce a larger loss. Check `within_independent_limits`, `max_independent_quantity` and `prior_volume_cap` at both dates. Independent limits omit other holdings.
- The [annual estimate](quantity_fits.md) uses the lower edge of the entry range, where fixed charges take a larger share. `probability` multiplies the earlier refit's price-rise probability by the weighted fraction of earlier rising sales that would have paid the proposed charges. The estimate excludes distributions. Missing history leaves a null probability. A zero probability requires a supported calculation.
- `change_pp` compares the same proposed size across decisions in percentage points. Inspect any splits, lot changes and currency units before interpreting it. A constant number of shares can represent a different exposure. Check `above_prior` for a strict comparison with the original annual net-profit prior.
- Use native venue costs with this option. To explore alternative rates or a custom raw price move separately, see [price scenarios](picks.md#read-the-price-scenarios). Use `--retry-after-receipt` for a separate replay with later retry openings. Compare the same `quantity_replay_id` and retry policy.

## Check whether the rule made a difference

`quantity_model.overlap` counts original offers that also passed the unmodified refit, before issuer review or funding. Where charges are proportional or fixed, compare the last failing and first passing lots for the original gross hurdle and the doubled-cost probability test.

| Status | Meaning |
| --- | --- |
| `already_covered` | Passing the ordinary hurdle also clears the probability test. |
| `stricter` | Some quantities clear the ordinary hurdle and fail the additional test. |
| `ordinary_never` or `stressed_never` | No supported whole lot passes the stated test within the size range. |
| `unsupported` | Evidence or costs are missing. |
| `stepped_charges` | Rounded variable charges can reverse an earlier pass. Inspect individual proposals instead of assuming a single minimum. |

These mathematical boundaries ignore the cash, liquidity and risk limits. Compare `quantity_audit.refit.all.stressed_vetoed` with `stressed_unsupported` in the [funded comparison](quantity_accounts.md). Even a stricter threshold can leave every actual purchase unchanged. Check `fixed_fill_stress` to distinguish the same fills at higher costs from changes in the purchases themselves.

## Read the eleven checks

For the swing comparison use rank allocation, standard stops, first-close issuer review, [dated notices](notices.md) and a `--split-on` boundary separating the first three signal years from year four. The first year is the warmup. The following two form the main sample. The fourth can be partial. Keep positional results separate.

1. On identical completed control purchases, probability error must fall over the first three years and must not increase in the main sample. Check each period at both cost levels.
2. Ordinary net profit must at least match the control. Require positive expectancy and a profit factor above 1.5. Doubled-cost profit must be positive and improve on the control.
3. Closing drawdown must not increase at either cost level. The follow-up account must have positive ordinary net profit.

Missing years, unfinished accounts, unavailable estimates and inactivity cannot establish improvement. `quantity_review` distinguishes measured failures from unknown checks. Even a full pass describes development data. It cannot demonstrate future profitability or authorize a trade.
