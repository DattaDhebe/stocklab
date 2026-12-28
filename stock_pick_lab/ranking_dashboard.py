"""Offline, aggregate-only comparison of archived stock rankings."""

from html import escape
from pathlib import Path

from .order_dashboard import _STYLE, _number
from .paired_dashboard import SALES_STYLE, sales_details
from .study import _outside_forecast_book

_COSTS = (("base", "Normal fees"), ("double", "Doubled fees"))
_RANK_STYLE = SALES_STYLE + """
.twins{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;margin:14px 0}
h2{margin:24px 0 6px}
.summary{margin:18px 0;display:flex;flex-wrap:wrap;gap:14px;justify-content:space-between;
padding:16px 24px;border-radius:15px}
.summary dd{font-size:23px}
.summary dt{font-size:14px}
.delta{color:#244cb7;font-size:26px;font-weight:700;letter-spacing:-.03em}
.gain{color:#006257}.loss{color:#a13925}
.chart{display:grid;grid-template-columns:7em 1fr auto;align-items:center;gap:9px;margin:16px 0;
font-size:14px;font-weight:600}
.chart strong{text-align:right}
.axis{position:relative;background:#eef3fa;border-radius:4px;height:14px}
.axis:after{content:"";position:absolute;left:50%;height:100%;border-left:1px solid #455e82}
.axis i{position:absolute;top:2px;height:10px;background:#375ee6;border-radius:3px}
.axis:nth-child(5) i{background:#007c70}.axis:nth-child(8) i{background:#74869d}
table{width:100%;border-collapse:collapse;font-size:14px}
caption{text-align:left;color:#465b75;font-size:13px;padding:6px 0}
th,td{text-align:right;padding:7px 4px;border-bottom:1px solid #dae3f1;vertical-align:top}
th:first-child{text-align:left}
th{font-weight:600}
thead th{font-size:13px;color:#455e82}
td span{display:block;color:#465b75;font-size:12px}
.diff{background:#eaf0ff;color:#173d98;font-weight:650}
.subset{margin-top:12px;padding:10px 12px;background:#f0f5fa;border-radius:10px;color:#354c69}
.scroll{overflow:auto}
.scroll:focus-visible{outline:3px solid #244cb7}
.scroll table{min-width:675px}
.years{margin-bottom:14px}
@media(max-width:950px){.twins{grid-template-columns:minmax(0,1fr)}}
@media(max-width:480px){.twins section{padding:14px 10px}table{table-layout:fixed}
.chart{grid-template-columns:6.2em minmax(2em,1fr) minmax(0,7em);font-size:13px}
table,thead th{font-size:12px}th,td{padding:6px 2px}.scroll table{table-layout:auto}}
@media print{.twins{display:block}.twins section{margin:10px 0}.axis{print-color-adjust:exact}
.scroll{overflow:visible}.scroll table{min-width:0}.years{break-inside:auto}}
"""


def _count(n, maximum=None):
    if type(n) is not int or n < 0 or maximum is not None and n > maximum:
        raise ValueError("Invalid ranking coverage")
    return n


def _pct(value):
    return _number(value, suffix="%", signed=True)


def _pp(value):
    return _number(value, suffix=" pp", signed=True)


def _rate(value):
    return _number(value * 100 if value is not None else None, suffix="%")


def _chart(rows, scale):
    # Use the same zero and range for both cost scenarios at this depth.
    bars = []
    for label, value in rows:
        number = _pct(value)
        width = 50 * abs(value) / scale if value else 0
        start = 50 - width if value and value < 0 else 50
        bars.append(f'<span>{label}</span><span class="axis" aria-hidden="true">'
                    f'<i style="left:{start:.4f}%;width:{width:.4f}%"></i></span>'
                    f'<strong>{number}</strong>')
    return f'<div class="chart">{"".join(bars)}</div>'


def _row(label, item, dates, *, pool=False):
    covered = _count(item["complete_dates"] if pool else item["return_dates"], dates)
    if covered < dates and (item["mean_win_pct"] is not None or item["mean_return_pct"] is not None):
        raise ValueError("Incomplete sale coverage")
    win = _number(item["mean_win_pct"], suffix="%")
    cash = "—"
    if not pool:
        known = _count(item["cash_dates"], dates)
        if known < dates and item["mean_net_cash"] is not None:
            raise ValueError("Incomplete cash coverage")
        cash = _number(item["mean_net_cash"], signed=True) + f"<span>{known:,} of {dates:,} dates</span>"
    return (f'<tr><th scope="row">{label}</th><td>{covered:,} of {dates:,}</td>'
            f'<td>{win}</td><td>{cash}</td></tr>')


def _interval(interval):
    if not interval or not interval["blocks"]:
        return '<p class="hint">95% return interval unavailable. It needs at least 80 fully paired dates.</p>'
    blocks = " · ".join(
        f'{_count(b["length"])} dates per block, {_pp(100 * b["lower"])} to {_pp(100 * b["upper"])}'
        for b in interval["blocks"]
    )
    return f'<p class="hint">95% block bootstrap intervals for the return gap · {blocks}</p>'


def _scenario(label, picks, pool, n, scale):
    if picks["dates"] != n or pool["dates"] != n:
        raise ValueError("Mismatched ranking dates")
    paired = picks["paired_sales"]
    both = _count(paired["dates"], n)
    delta = picks["difference"]
    gap = delta["mean_return_pp"]
    if both < n and (gap is not None or delta["mean_win_pp"] is not None):
        raise ValueError("Incomplete paired sales")
    sign = "gain" if gap and gap > 0 else "loss" if gap and gap < 0 else ""
    rows = (("Model", picks["model"]), ("Control", picks["control"]), ("Eligible pool", pool))
    bars = _chart([(name, data["mean_return_pct"]) for name, data in rows], scale)
    body = "".join(_row(name, data, n, pool=data is pool) for name, data in rows)
    cash_dates = _count(delta["cash_dates"], n)
    if cash_dates < n and delta["mean_net_cash"] is not None:
        raise ValueError("Incomplete cash comparison")
    cash = _number(delta["mean_net_cash"], signed=True)
    subset = ""
    if both < n:
        diff = paired["difference"]
        subset = (f'<p class="subset"><b>Paired sales only · {both:,} of {n:,} dates</b><br>'
                  f'Model minus control · return {_pp(diff["mean_return_pp"])} · '
                  f'win rate {_pp(diff["mean_win_pp"])} · net cash '
                  f'{_number(diff["mean_net_cash"], signed=True)}. '
                  'Both lists sold in full on this subset. Missing dates can change the result.</p>')
    return f"""<section>
<h3>{label}</h3>
<p>Model minus control · mean net return</p>
<div class="delta {sign}">{_pp(gap)}</div>{bars}
<table><caption>All {n:,} decision dates · coverage and outcomes</caption>
<thead><tr><th scope="col">List</th><th scope="col">Fully sold dates</th>
<th scope="col">Win rate</th><th scope="col">Net cash</th></tr></thead>
<tbody>{body}<tr class="diff"><th scope="row">Model minus control</th><td>{both:,} of {n:,}</td>
<td>{_pp(delta["mean_win_pp"])}</td><td>{cash}<span>{cash_dates:,} of {n:,} dates</span></td>
</tr></tbody></table>{subset}{_interval(picks.get("return_uncertainty"))}
{sales_details(picks, archive=True)}</section>"""


def _depth(overall, key, title):
    n = _count(overall["dates"])
    first = overall["base"][key]
    model, control = first["model"], first["control"]
    places = _count(model["selected_places"])
    shared = _count(first["common_places"], places)
    changes = _count(first["membership_changed_dates"], n)
    reorders = _count(first["reorder_only_dates"], n - changes)
    cases = [(label, overall[k][key], overall[k]["pool"]) for k, label in _COSTS]
    scale = max(abs(item["mean_return_pct"] or 0) for _, picks, pool in cases
                for item in (picks["model"], picks["control"], pool)) or 1
    panels = "".join(_scenario(label, picks, pool, n, scale) for label, picks, pool in cases)
    missing = []
    for name, item in (("Model", model), ("Control", control)):
        if item["selected_places"] != places:
            raise ValueError("Unequal selection counts")
        counts = [_count(item[k]) for k in ("completed", "unfilled", "unresolved", "pending")]
        if sum(counts) != places:
            raise ValueError("Inconsistent outcome counts")
        if counts[0] < places:
            missing.append(f'{name} · Unfilled {counts[1]:,} · Unresolved {counts[2]:,} · Pending {counts[3]:,}')
    warning = f'<p class="warning">{"<br>".join(missing)}</p>' if missing else ""
    return (f'<h2>{title}</h2><p>Shared picks <b>{shared:,} of {places:,}</b> · '
            f'Different names on <b>{changes:,} of {n:,} dates</b> · Reordered only on {reorders:,} dates</p>'
            f'{warning}<div class="twins">{panels}</div>')


def _annual(years):
    rows = []
    for year, summary in sorted(years.items()):
        for key, label in _COSTS:
            case = summary[key]
            first = case["top_1"]
            rows.append(f'<tr><th scope="row">{escape(year)} · {label}</th>'
                        f'<td>{_count(summary["dates"]):,}</td>'
                        f'<td>{_pct(first["model"]["mean_return_pct"])}</td>'
                        f'<td>{_pct(first["control"]["mean_return_pct"])}</td>'
                        f'<td>{_pct(case["pool"]["mean_return_pct"])}</td>'
                        f'<td>{_pp(first["difference"]["mean_return_pp"])}</td>'
                        f'<td>{_pp(case["top_3"]["difference"]["mean_return_pp"])}</td></tr>')
    return f"""<section class="years"><h3>By decision year</h3>
<div class="scroll" role="region" aria-label="Yearly returns" tabindex="0">
<table><caption>Mean net returns · gaps show model minus control</caption>
<thead><tr><th scope="col">Year and fees</th><th scope="col">Dates</th>
<th scope="col">First pick</th><th scope="col">Control first</th><th scope="col">Eligible pool</th>
<th scope="col">First gap</th><th scope="col">Up to three gap</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div></section>"""


def _ordering(label, case, n):
    bounds = case["difference_bounds"]
    span = f"{_pp(100 * bounds[0])} to {_pp(100 * bounds[1])}" if bounds else "Unavailable"
    return f"""<section><h3>{label}</h3>
<p>Ordering · Model <b>{_rate(case["ordering"])}</b> · Control <b>{_rate(case["control_ordering"])}</b></p>
<p>Direction · Model {_rate(case["direction"])} · Control {_rate(case["control_direction"])}</p>
<p>{_count(case["scored_dates"], n):,} of {n:,} dates scored · {_count(case["comparable_pairs"]):,}
comparable pairs · {_count(case["missing_pairs"]):,} missing pairs</p>
<p>Ordering gap bounds allowing for missing pairs · {span}</p></section>"""


def _page(report):
    overall = report["overall"]
    dates = _count(overall["dates"])
    stats = (("Decision dates", "dates"), ("Sold", "completed"), ("Unfilled", "unfilled"),
             ("Unresolved", "unresolved"), ("Pending", "pending"))
    counts = "".join(f'<div><dt>{label}</dt><dd>{_count(overall[key]):,}</dd></div>' for label, key in stats)
    content = "<p>No decision dates in this archive.</p>"
    if dates:
        if report["exchange"] == "INDEX":
            content = "<p>Stock selection comparisons are unavailable for legacy index archives.</p>"
        else:
            content = f"""<p>Each decision date counts equally. Bars show average net returns after fees,
with zero at the center. Each list uses the same scale across fees. Gaps use percentage points (pp).</p>
{_depth(overall, "top_1", "First pick")}{_depth(overall, "top_3", "Up to three picks")}
{_annual(report["years"])}
<p>Lists keep their original picks, even if fewer than three names qualify. Returns and win rates average
across picks within each date and require every pick to sell on every date. Wins require positive net cash.
The eligible pool covers all archived names.</p>
<p>Net cash is the mean total per date in minor units. Unfilled picks contribute zero cash.
Shared unknown amounts cancel in the cash gap. The pool is a rate benchmark only.</p>"""
        ordering = "".join(_ordering(label, overall[key], dates) for key, label in _COSTS)
        content += f"""<h2>Ordering and direction</h2>
<p>Ordering measures which stock earned more after fees. Direction uses gross price changes on
scored dates. These diagnostics cover comparable dates only. Pairs can share stocks.</p>
<div class="twins">{ordering}</div>"""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>StockLab | Archived rankings</title><style>{_STYLE}{_RANK_STYLE}</style></head><body>
<main><header><div><div class="brand">StockLab · {escape(report["kind"])}</div>
<h1>Archived rankings</h1></div><span class="pill">Unverified archive · Research only</span></header>
<p>{escape(report["exchange"])} · Through {escape(report["as_of"])} ·
{_count(report["horizon_sessions"]):,} sessions per decision</p>
<dl class="summary flow">{counts}</dl>{content}
<footer>Dates can overlap. Archived ranks and timestamps are unverified.
Results cannot establish future accuracy or authorize trading.</footer></main></body></html>
"""


def write_ranking_dashboard(report, path: Path) -> None:
    """Write one self-contained HTML file without issuer, model or manifest identifiers."""
    _outside_forecast_book(path)
    path = Path(path)
    if path.suffix.lower() != ".html":
        raise ValueError("Choose a new .html file for the ranking dashboard")
    if path.exists():
        raise FileExistsError("Choose a new ranking dashboard file")
    try:
        content = _page(report)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError):
        raise ValueError("Supply the complete ranking review") from None
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)
