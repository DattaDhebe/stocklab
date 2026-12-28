"""Offline summary of frozen probabilities, estimated payoffs and realized outcomes."""

from html import escape
from pathlib import Path

from .order_dashboard import _STYLE, _facts, _number
from .study import _outside_forecast_book

_TRIAL_STYLE = """
.coverage{display:flex;flex-wrap:wrap;gap:10px 24px;justify-content:space-between;
padding:16px 22px;margin-top:16px;border-radius:16px}
.coverage dd{font-size:21px}.coverage dt{font-size:13px}
.twins{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;margin:16px 0}
.axis{margin:18px 0 10px;height:14px;background:#e9eff7;border-radius:5px;position:relative}
.axis i,.axis b,.axis:after{position:absolute;top:0;height:100%}
.axis i{background:#88b4ff;border-radius:5px}
.axis b{width:4px;background:#153da7;top:-4px;height:22px;transform:translateX(-2px);border-radius:3px}
.axis:after{content:"";left:80%;top:-3px;height:20px;border-left:2px dashed #75460c}
.twins section+section .axis i{background:#78d5c5}
.twins section+section .axis b{background:#005846}
.scale{display:flex;align-items:center;justify-content:space-between;color:#465b75;font-size:13px}
.scale span{color:#75460c}
.group{margin:16px 0}.group b{color:#244cb7}
.scroll{overflow:auto;margin:12px 0}
.scroll:focus-visible{outline:3px solid #244cb7}
table{width:100%;border-collapse:collapse;min-width:540px;font-size:14px}
caption{text-align:left;color:#465b75;padding-bottom:6px}
th,td{padding:8px 6px;text-align:right;border-bottom:1px solid #dae3f1}
th:first-child{text-align:left}thead{background:#eef4fc}th{font-weight:600}
@media(max-width:780px){.twins{grid-template-columns:minmax(0,1fr)}}
@media print{.scroll{overflow:visible}table{min-width:0}.axis{print-color-adjust:exact}}
"""


def _count(n):
    if type(n) is not int or n < 0:
        raise ValueError("Invalid trial count")
    return n


def _rate(value):
    if value is not None and (type(value) not in (float, int) or not 0 <= value <= 100):
        raise ValueError("Invalid trial rate")
    return _number(value, suffix="%")


def _coverage(report):
    support, floors = report["support"], report["minimum"]
    facts = []
    for key, label in (("completed", "Completed fills"), ("distinct_dates", "Decision dates"),
                       ("cohort_span_days", "Span in days")):
        amount = support[key]
        text = f"{_count(amount):,}" if amount is not None else "Unavailable"
        facts.append(f'<div><dt>{label}</dt><dd>{text} / {_count(floors[key]):,}</dd></div>')
    return f"""<dl class="coverage flow">{"".join(facts)}</dl>
<p>All stages together · Observed / required minimum · {_count(support["submitted"]):,} submitted ·
{_count(support["purged_rows"]):,} removed for overlap · {_count(support["unfilled"]):,} unfilled after removal ·
{_count(support["unresolved"]):,} unresolved before removal</p>"""


def _scenario(label, case, fills):
    n, wins = _count(case["completed"]), _count(case["wins"])
    pay = case["policy_payoffs"]
    supported, positive = _count(pay["supported"]), _count(pay["positive"])
    below, unsupported = _count(pay["below_cutoff"]), _count(pay["unsupported"])
    zero, negative = _count(pay["zero"]), _count(pay["negative"])
    hit = case["hit_rate_pct"]
    low, high = case["wilson_95_pct"]
    if (not n or n != fills or wins > n or pay["completed"] != n or supported + below + unsupported != n
            or positive + zero + negative != supported or hit != round(100 * (wins / n), 6)
            or not 0 <= low <= high <= 100):
        raise ValueError("Inconsistent trial results")
    classification = case["classification"]
    metrics = _facts((
        ("Classification accuracy", _rate(classification["accuracy_pct"])),
        ("Constant baseline accuracy", _rate(classification["fit_rate_accuracy_pct"])),
        ("Brier score", _number(case["brier"])),
        ("Log loss", _number(case["log_loss"])),
        ("Positive expectancy", f"{positive:,} of {supported:,}" if supported else "No supported forecasts"),
    ))
    return f"""<section><h3>{label}</h3><p>Hit rate after costs</p>
<div class="metric"><b>{_rate(hit)}</b><strong>{wins:,} of {n:,} fills profitable</strong></div>
<div class="axis" aria-hidden="true"><i style="left:{low:.4f}%;width:{high-low:.4f}%"></i>
<b style="left:{hit:.6f}%"></b></div><div class="scale">0%<span>80% hypothesis · dashed line</span>100%</div>
<p>95% Wilson interval · {_rate(low)} to {_rate(high)}</p>{metrics}
<p>{zero:,} at break-even · {negative:,} negative estimates</p>
<p>{below:,} below the 55% cutoff · {unsupported:,} without band support</p></section>"""


def _threshold(value):
    return _rate(None if value is None else 100 * value)


def _bands(normal, stress):
    rows = []
    for index, (a, b) in enumerate(zip(normal["bands"], stress["bands"], strict=True)):
        if a["completed"] != b["completed"] or a["dates"] != b["dates"]:
            raise ValueError("Different policy samples")
        if not _count(a["completed"]):
            continue
        rows.append(f'<tr><th scope="row">{20*index}–{20*(index+1)}%</th>'
                    f'<td>{a["completed"]:,}</td><td>{_count(a["dates"]):,}</td>'
                    f'<td>{_threshold(a["break_even_probability"])}</td>'
                    f'<td>{_threshold(b["break_even_probability"])}</td></tr>')
    return f"""<section class="group"><h2>Break-even probability</h2>
<p>Each band uses average returns on earlier wins and non-wins. A forecast must exceed its
break-even probability to have positive expectancy. The comparison runs before rounding.</p>
<div class="scroll" role="region" tabindex="0" aria-label="Break-even thresholds by forecast band">
<table><caption>Policy stage · Bands include their lower edge. Only the final band includes its upper edge.</caption>
<thead><tr><th scope="col">Forecast</th><th scope="col">Fills</th><th scope="col">Dates</th>
<th scope="col">Normal fees</th><th scope="col">Doubled fees</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div>
<p>Support requires 20 or more fills across at least five dates, with at least five wins and five non-wins.
The outer test only assesses expectancy for forecasts of 55% or more in supported bands.</p></section>"""


def _fixed(pay):
    rows = []
    note = ""
    for key, label in (("positive", "Positive"), ("zero", "Break-even"), ("negative", "Negative")):
        original = pay["realized"][key]
        stress = original["double_cost"]
        n = _count(original["completed"])
        wins, remaining = _count(original["wins"]), _count(stress["wins"])
        if (n != pay[key] or n != stress["completed"] or not remaining <= wins <= n
                or wins - remaining != stress["wins_lost"]):
            raise ValueError("Inconsistent fixed group")
        if not n:
            continue
        before, after = (_number(100 * item["mean_return"], signed=True, suffix="%") for item in (original, stress))
        if key == "positive" and wins and original["positive_mean"] is False:
            note = (f'<p class="warning">Among the positive estimates, {wins:,} of {n:,} fills earned money '
                    f'at normal fees, yet the mean return was {before}. Losses offset the gains.</p>')
        rows.append(f'<tr><th scope="row">{label}</th><td>{n:,} fills</td><td>{wins:,} → {remaining:,}</td>'
                    f'<td>{wins-remaining:,} wins lost</td><td>{before}</td><td>{after}</td></tr>')
    if not rows:
        return ""
    return f"""<section class="group"><h2>What changed on the same fills?</h2>
<p>Keep the groups from the normal fee estimate. Count actual net wins and average the returns
per fill in each group, first at normal fees and then at doubled fees.</p>{note}
<div class="scroll" role="region" tabindex="0" aria-label="Repriced outcomes on the same fills">
<table><caption>Outer test · Actual results by original expected return</caption>
<thead><tr><th scope="col">Estimate</th><th scope="col">Sample</th><th scope="col">Wins</th>
<th scope="col">Change</th><th scope="col">Normal return</th><th scope="col">Doubled fee return</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div></section>"""


def _results(report):
    outer = report["outer"]
    if report["status"] == "insufficient_evidence" and outer is None:
        reasons = " · ".join(escape(key.replace("_", " ")) for key in report["blockers"])
        return f'<section class="group"><h2>Insufficient evidence</h2><p>Scores withheld.</p><p>{reasons}</p></section>'
    if report["status"] != "diagnostic_only" or report["blockers"] or report["support"]["unresolved"]:
        raise ValueError("Missing or conflicting trial status")
    sample = report["partitions"]["outer_test"]
    fills = _count(sample["completed"])
    normal, stress = outer["net"], outer["double_net"]
    policy, revised = normal["policy_payoffs"], stress["policy_payoffs"]
    missing = _count(policy["unfilled"])
    if missing != revised["unfilled"] or missing + fills != sample["retained"]:
        raise ValueError("Inconsistent outer coverage")
    return f"""<h2 class="group">Outer test · {_count(sample["dates"]):,} dates with fills</h2>
<p>Both fee schedules use the same completed fills and exclude {missing:,} unfilled outer observations.
Only positive net returns count as wins.
The shaded range can understate uncertainty when outcomes are correlated.</p>
<div class="twins">{_scenario("Normal fees", normal, fills)}{_scenario("Doubled fees", stress, fills)}</div>
<p>Classification accuracy also credits correctly predicted non-wins at a 50% cutoff.
Lower Brier scores and log loss indicate less forecast error. Positive expectancy counts estimates
of a gain under each fee schedule. Group membership can change.</p>
{_fixed(policy)}{_bands(policy, revised)}"""


def _page(report):
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>StockLab | Frozen probability trial</title><style>{_STYLE}{_TRIAL_STYLE}</style></head>
<body><main><header><div><div class="brand">StockLab · {escape(report["kind"])}</div>
<h1>Frozen probability trial</h1></div><span class="pill">Unverified · Research only</span></header>
<p>{escape(report["exchange"])} · Through {escape(report["as_of"])} ·
{_count(report["horizon_sessions"])} sessions per forecast</p>
{_coverage(report)}{_results(report)}
<footer>Source timing, coverage and calibration are unverified. These diagnostics cannot establish
future accuracy, approve a model or authorize trades.</footer></main></body></html>
"""


def write_trial_dashboard(report, output: Path) -> None:
    """Create an aggregate-only HTML view without identifiers or external assets."""
    _outside_forecast_book(output)
    path = Path(output)
    if path.suffix.lower() != ".html":
        raise ValueError("Choose a new .html file for the trial dashboard")
    if path.exists():
        raise FileExistsError("Choose a new trial dashboard file")
    try:
        content = _page(report)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError):
        raise ValueError("Supply the complete trial review") from None
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)
