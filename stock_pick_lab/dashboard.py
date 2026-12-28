"""Offline HTML and SVG views over the same simulations as the research CLI."""

from html import escape
from pathlib import Path

from .dashboard_chart import chart, percent
from .economics import compare_strategies
from .replay import backtest

_NAMES = {"top_3": "Top three", "eligible_pool": "Eligible pool", "benchmark": "Benchmark",
          "trend_3": "Trend", "random_3": "Fixed random", "cash": "Cash"}


def _outcomes(book):
    """Map both engines to the same stages without calling unknown entries refusals."""
    csv = "resolved_trades" in book
    return {
        "selected": book["signals" if csv else "selected"],
        "completed": book["resolved_trades" if csv else "completed"],
        "unfilled": book["skips" if csv else "unfilled"],
        "skipped": 0 if csv else book["skipped"],
        "unresolved_before_entry": book["unresolved_before_entry"],
        "unresolved_after_entry": book["unresolved_after_entry"],
        "abstentions": book["abstentions"],
    }


def _scenario(report, key, capital=None):
    economic = "normal" in report
    if economic:
        case = report[key]
        books = {k: case[k] for k in _NAMES if case.get(k) is not None}
        pairs = case["comparisons"]["top_3"]
        fee = case["fee_bps_round_trip"]
        cost = ("No fee schedule" if fee is None else
                f'{fee:g} bp fees + taxes and {case["slippage_bps_each_side"]:g} bp slippage per side')
        if case.get("charges"):
            cost += " + venue charges"
        detail = (f'Capital {capital:,} {report["context"]["currency"]}. '
                  f'Buy tax {case["buy_tax_bps"]:g} bp. Sell tax {case["sell_tax_bps"]:g} bp.')
    else:
        fee = report["round_trip_cost_bps"]
        cost = f"{fee:g} bp round trip"
        detail = "Equal slots. Raw prices with no corporate action adjustments."
        books = {"top_3": report["picks"], "eligible_pool": report["watch_pool"]}
        pairs = {"eligible_pool": report["vs_watch_pool"]}
        if report["benchmark"] is not None:
            books["benchmark"] = report["benchmark"]
            pairs["benchmark"] = report["vs_benchmark"]
    top = books["top_3"]
    summary = {k: top[k] for k in ("total_return_pct", "max_drawdown_pct", "complete_windows",
                                    "hit_rate_pct", "wilson_95_pct", "wins", "unresolved")}
    summary.update(_outcomes(top), matched_windows=pairs.get("benchmark", {}).get("matched_windows"),
                   mean_excess_pp=pairs.get("benchmark", {}).get("mean_excess_pp"))
    series = report["series"]
    return {"summary": summary, "books": books, "pairs": pairs,
            "returns": series[key if economic else "normal"], "dates": series["dates"],
            "start": series["start"], "cost_label": cost, "warnings": report["warnings"], "assumptions": detail,
            "unused": report["unused_sessions_after_warmup"],
            "gaps": report["decision_coverage"]["dates_with_gaps"]}


def _simulate(market, cost_bps, capital):
    if hasattr(market, "evidence"):
        budget = 100000 if capital is None else capital
        report = compare_strategies(market, cost_bps, budget, include_series=True)
        return {key: _scenario(report, key, budget) for key in ("normal", "doubled")}
    if capital is not None:
        raise ValueError("Use dated evidence for capital and order sizing")
    fee = 20. if cost_bps is None else cost_bps
    if type(fee) not in (int, float) or not 0 <= fee <= 500:
        raise ValueError("CSV costs must be 0 to 500 bp to include the doubled scenario")
    return {key: _scenario(backtest(market, cost_bps=fee * multiplier, include_series=True), key)
            for key, multiplier in (("normal", 1), ("doubled", 2))}


_STYLE = """
*{box-sizing:border-box}
body{margin:0;color:#14253e;background:#f4f7fc;font:16px/1.5 system-ui,sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1176px;margin:auto;padding:24px 28px 50px}
h1,h2,summary{line-height:1.22;letter-spacing:-.02em}
h1{font-size:clamp(22px,4vw,32px);margin:0}
h2{font-size:21px;margin:0 0 12px}
p{margin:8px 0;color:#415570}
header{margin-bottom:18px}
label{cursor:pointer;font-weight:600;display:inline-block;padding:9px 18px;border-radius:12px;margin:0 4px 14px 0}
input{position:absolute;opacity:0;width:1px;height:1px}
input:checked+label{background:#193353;color:white}
input:focus-visible+label,summary:focus-visible,.scroll:focus-visible{outline:3px solid #216ae4;outline-offset:2px}
#base:checked~.doubled,#stress:checked~.normal{display:none}
svg{display:block;width:100%;height:auto}
.compact{display:none}
.panel,details{background:white;padding:22px;margin:18px 0;border:1px solid #d7e1ec;border-radius:18px}
.scroll{overflow:auto;max-height:440px}
table{border-collapse:collapse;text-align:right;width:100%;font-size:15px;white-space:nowrap}
th,td{padding:11px 12px;border-bottom:1px solid #dde6ef}
tr:last-child td,tr:last-child th{border-bottom:0}
th:first-child{text-align:left}
thead th{position:sticky;top:0;color:#415570;background:#f4f7fc}
tbody tr:hover{background:#f0f6ff}
.primary{color:#006356;background:#e8f8f3;font-weight:600}
summary{cursor:pointer;font-size:19px;font-weight:650}
.note{color:#7a4607;background:#fff6de;border-radius:12px;padding:12px 16px}
li{margin:.45em 0}
@media screen and (max-width:760px){
main{padding:16px 12px;overflow-wrap:anywhere}.panel,details{padding:16px}
header{font-size:14px;margin-bottom:12px}label{padding:8px 12px;font-size:15px}table{font-size:14px}
.wide{display:none}.compact{display:block}
.figure{background:#0e2036;border-radius:18px;padding:15px 0;color:#c4d4e6;font-size:13px}
.figure>div{padding-inline:14px}
.venue,.legend{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap}
.venue b{background:#343541;color:#ffd194;font-size:11px;padding:4px 8px;border-radius:14px}
.figure h2{color:white;font-size:20px;margin:10px 0 8px}
.legend{font-size:12px;color:#e4edf8;margin-bottom:5px}
.legend span:before{content:"";display:inline-block;width:16px;margin:0 5px 3px 0;border-top:3px solid #50e2bd}
.legend .eligible_pool:before{border-top:3px dashed #ffbe73}
.legend .benchmark:before{border-top:3px dotted #9baeff}
.figure svg{max-width:500px;margin:auto}
/* Map the shared 665 by 240 plot to the phone view, leaving room for the axes. */
.plot{transform:translate(185px,44px) scale(1.34,1.72) translate(-106px,-219px)}
.plot>text{font-size:26px}
.plot path[stroke-width]{stroke-width:5px}.plot path[stroke-dasharray="none"]{stroke-width:6px}
.plot circle{r:7px}
.metrics{display:grid;grid-template-columns:1fr 1fr;padding:13px;gap:10px;background:#172e48;
border-radius:12px;margin:10px 0}
.metrics dd{font-size:clamp(20px,6vw,27px);font-weight:650;color:white;margin:0}
.wins{grid-column:1/-1;border-top:1px solid #3a5068;padding-top:9px;
display:flex;flex-wrap:wrap;justify-content:space-between;align-items:baseline}
.wins dd{font-size:16px}.wins dd:last-child{font-size:13px;font-weight:400;color:#c4d4e6;width:100%}
.foot{font-size:12px}}
@media print{body,main{background:white;padding:0}.panel,svg{break-inside:avoid}
label,input{display:none}.scroll{max-height:none;overflow:visible}table{font-size:11px}th,td{padding:6px}}
"""


def _table(headers, rows, title):
    head = "".join(f'<th scope="col">{escape(h)}</th>' for h in headers)
    return (f'<div class="scroll" role="region" aria-label="{title}" tabindex="0"><table aria-label="{title}">'
            f'<thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def _row(name, cells, primary=False):
    attr = ' class="primary"' if primary else ""
    return (f'<tr{attr}><th scope="row">{escape(name)}</th>' +
            "".join(f"<td>{escape(str(cell))}</td>" for cell in cells) + "</tr>")


def _comparison(data):
    rows = []
    for key, metrics in data["books"].items():
        pair = data["pairs"].get(key)
        delta = pair["mean_excess_pp"] if pair else None
        rows.append(_row(_NAMES[key], [
            percent(metrics["total_return_pct"], signed=True), percent(metrics["max_drawdown_pct"]),
            percent(metrics.get("hit_rate_pct")), metrics["complete_windows"],
            pair["matched_windows"] if pair else "—", f"{delta:+.3f} pp" if delta is not None else "—",
        ], key == "top_3"))
    return _table(["Strategy", "Net return", "Max drawdown", "Win rate", "Priced", "Matched", "Top three minus"],
                  rows, "Strategy comparisons")


def _trade_counts(data):
    rows = (_row(_NAMES[key], _outcomes(book).values(), key == "top_3")
            for key, book in data["books"].items() if key not in {"benchmark", "cash"})
    return _table(["Strategy", "Selected", "Completed", "Unfilled", "Skipped",
                   "Unknown before entry", "Unknown after entry", "Dates without picks"], rows, "Trade outcomes")


def _windows(data):
    series = {k: v for k, v in data["returns"].items() if v is not None}
    rows = (_row(day, [percent(v * 100, signed=True) if v is not None else "Missing" for v in values])
            for day, *values in zip(data["dates"], *series.values(), strict=True))
    return _table(["Window end", *(_NAMES[k] for k in series)], rows, "Returns by window")


def _section(key, data, context):
    summary = data["summary"]
    warnings = "".join(f"<li>{escape(item)}</li>" for item in dict.fromkeys(context["warnings"] + data["warnings"]))
    note = ""
    if not data["dates"]:
        note = "Insufficient history for one complete window."
    elif any(m["total_return_pct"] is None for m in data["books"].values()):
        note = "Missing outcomes. Each affected path omits its total return and drawdown. Check matched counts."
    if not context["benchmark"]:
        note = (note + " No benchmark supplied. Compare with the eligible pool.").strip()
    caution = f'<p class="note">{note}</p>' if note else ""
    return f"""
<section class="{key}">
<div class="figure" role="region" aria-label="Performance chart">{chart(data, context, key, embedded=True)}</div>
{caution}
<div class="panel">
<h2>How did the picks compare?</h2>
{_comparison(data)}
<p>Priced counts windows with known returns. Matched counts windows priced on both sides.
The last column is the average top-three return minus each comparison on those dates, in percentage points.</p>
<p>Win rate counts profitable completed simulations.
{summary["unresolved"]} unresolved top-three trades. {data["gaps"]} decision dates with input gaps.
A dash means unavailable or inapplicable.</p>
</div>
<details open><summary>What happened to the selected orders?</summary>
{_trade_counts(data)}
<p>Unfilled orders were declined at the opening. Skipped orders were set aside before the opening.
Both leave cash in the slot. Unknown outcomes before entry lack a confirmed purchase or refusal.
Unknown outcomes after entry have a purchase but no complete sale. Both leave the window return unknown.</p>
<p>Dates without picks count entire windows with no selection. Only completed sales enter the win rate.</p></details>
<details><summary>Inspect each five-session window</summary>
<p>Net changes within each window. Missing returns stay unknown.</p>{_windows(data)}</details>
<details open><summary>Method and limitations</summary>
<p>{escape(data["cost_label"])}. {escape(data["assumptions"])}
{data["unused"]} sessions after warmup outside complete windows.</p>
<ul>{warnings}</ul></details>
</section>"""


def _html(scenarios, context, economic, selector):
    method = ("Dated evidence · independent slots with stops and time exits" if economic
              else "Daily CSV · fixed slots with stops, illustrative targets and time exits")
    label = "Synthetic or mixed inputs" if context["data_kind"] == "synthetic_or_mixed" else "Unverified local inputs"
    sections = "".join(_section(k, v, context) for k, v in scenarios.items())
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>StockLab | Benchmark comparison</title><style>{_STYLE}</style></head>
<body><main><header><h1>StockLab · Benchmark comparison</h1>
<p>{label} · {method}</p>
<p>Requested cutoff {escape(context["as_of"])} · Selector {escape(selector)}
· Minimum turnover {context["min_turnover"]:,}</p></header>
<input type="radio" name="cost" id="base" checked><label for="base">Normal costs</label>
<input type="radio" name="cost" id="stress"><label for="stress">Doubled costs</label>
{sections}
<footer><p>Local research only. Historical simulations cannot verify future accuracy or returns.</p></footer>
</main></body></html>
"""


def write_dashboard(market, output: Path, *, cost_bps=None, capital=None):
    """Produce a new local summary without embedding source files, raw quotes or local paths."""
    from .study import _outside_forecast_book

    _outside_forecast_book(output)
    output = Path(output)
    fmt = output.suffix.lower()
    if fmt not in (".html", ".svg"):
        raise ValueError("Choose a new .html or .svg file")
    if output.exists():
        raise FileExistsError("Choose a new dashboard file")
    context = market.context()
    scenarios = _simulate(market, cost_bps, capital)
    content = (_html(scenarios, context, hasattr(market, "evidence"), market.selector) if fmt == ".html"
               else chart(scenarios["normal"], context, "normal"))
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)
    return {"output": str(output), "verified_accuracy": False, "data_kind": context["data_kind"],
            "exchange": context["exchange"], "as_of": context["as_of"], "benchmark": context["benchmark"],
            "windows": len(scenarios["normal"]["dates"]),
            **{k: v["summary"] for k, v in scenarios.items()}}
