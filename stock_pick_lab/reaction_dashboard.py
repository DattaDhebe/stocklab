"""Portable overview of matched announcement windows. Omit all individual reports."""

from html import escape
from pathlib import Path

from .evidence import _require
from .reactions import review_id
from .study import _outside_forecast_book

_STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#eef3f4;color:#122d38;font:16px/1.5 system-ui,sans-serif}
main{width:min(1120px,94%);margin:1.5rem auto}
header{color:white;background:linear-gradient(120deg,#132839,#134750);padding:clamp(1rem,4vw,2.3rem);border-radius:18px}
h1{font-size:clamp(1.8rem,4vw,2.8rem);line-height:1.1;letter-spacing:-.04em;margin:1rem 0}
header p{max-width:68ch;margin:.5rem 0;color:#deeeed}
header b{font-size:.8rem;letter-spacing:.12em;color:#96e3ce}
nav,.line{display:flex;align-items:center;justify-content:space-between;gap:.7rem;flex-wrap:wrap}
nav{justify-content:flex-start;margin-top:1.4rem}
a{color:white;border:1px solid #9ecccf;padding:.4rem .8rem;border-radius:2rem;text-decoration:none}
a:focus,a:hover{background:#f8ffff;color:#132839}
h2{letter-spacing:-.03em;margin:1.7rem 0 .3rem}
h3{margin:0;font-size:1.1rem}
section>p,article p,footer{color:#455f68;font-size:.9rem;margin:.4rem 0 .9rem}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(310px,100%),1fr));gap:1rem}
article{padding:1rem;background:white;border:1px solid #d7e2e4;border-radius:14px;font-variant-numeric:tabular-nums}
article p:last-child{margin-bottom:0}
hr{height:1px;border:0;background:#dce8e9;margin:.9rem 0}
.bar{position:relative;background:#eef3f4;border-radius:3px;height:10px;margin:.4rem 0 .7rem}
.bar:after{content:"";position:absolute;left:50%;height:14px;top:-2px;border-left:1px solid #48636d}
.bar span{display:block;height:100%;background:#067765;position:absolute;border-radius:3px}
.bar span.negative{background:#bc5a32}
.num{font-size:.89rem;font-weight:650}
.count{font-size:.82rem;color:#146055;background:#e6f5f0;padding:.2rem .55rem;border-radius:6px}
footer{border-top:1px solid #c6dada;padding:1rem 0;margin-top:2rem}
@media print{section,article{break-inside:avoid}nav{display:none}*{print-color-adjust:exact}}
"""


def _values(row):
    pair = row["opening_comparison"]
    return (("Previous close", row["median_excess_pp"], row["beat_benchmark"]),
            ("Opening gap", pair["median_gap_excess_pp"], pair["beat_on_gap"]),
            ("First open", pair["median_open_excess_pp"], pair["beat_from_open"]))


def _bar(label, amount, wins, scale):
    width = 50 * (abs(amount) / scale) if scale else 0
    start = 50 - width if amount < 0 else 50
    direction = "negative" if amount < 0 else "positive"
    figure = f"{amount:+.2f}" if abs(amount) >= .005 else f"{amount:+.2g}" if amount else "0.00"
    return f"""<div class="line"><span>{label}</span><span class="num">{figure} pp · {wins} ahead</span></div>
<div class="bar" aria-hidden="true"><span class="{direction}" style="left:{start:.5f}%;width:{width:.5f}%">
</span></div>"""


def _card(width, row, scale):
    n = row["paired"]
    pair = row["opening_comparison"]
    total = row["priced"] + row["pending"] + row["unavailable"]
    missing = (f'{row["pending"]} pending · {row["unavailable"]} unavailable · '
               f'{row["priced"] - n} without benchmark')
    title = f'{width} session' + ("" if width == "1" else "s")
    if n:
        bars = "".join(_bar(*item, scale) for item in _values(row))
        content = f"""<p>Issuers {pair["issuers"]} · Opening dates {pair["start_dates"]}</p>
{bars}<hr><div class="line"><b>Lost lead {pair["lost_lead"]}</b><b>Gained lead {pair["gained_lead"]}</b></div>"""
    else:
        content = "<p>No paired returns for this window.</p>"
    return f"""<article><div class="line"><h3>{title}</h3><span class="count">{n} of {total} paired</span></div>
{content}<p>{missing}</p></article>"""


def _section(title, key, clock, sample):
    rows = [(n, sample["spacing"][n]["kept"]["horizons"][n]) for n in ("1", "3", "5")]
    scale = max((abs(v) for _, row in rows for _, v, _ in _values(row) if v is not None), default=0)
    cards = "".join(_card(n, row, scale) for n, row in rows)
    return f"""<section id="{clock}-{key}"><h2>{title}</h2>
<p>Reports {sample["reports"]} · Starting groups {sample["groups"]} · Before calendar {sample["before_calendar"]}
· Awaiting opening {sample["awaiting_start"]}</p><div class="grid">{cards}</div></section>"""


def _page(report):
    _require(report["kind"] == "disclosure_reactions" and report["review_id"] == review_id(report)
             and all(report[k] is False for k in ("verified_accuracy", "automatic_promotion", "trading_authority")),
             "Expected the original disclosure review")
    context = report["context"]
    venue, day = escape(context["exchange"]), escape(context["as_of"])
    sample = "Synthetic or mixed data" if context["data_kind"] == "synthetic_or_mixed" else "User-supplied data"
    links, panels = [], []
    for clock, timing in (("available", "Available"), ("publication", "Published")):
        for key, label in (("sentiment", "News"), ("filings", "Filings")):
            source = report[clock][key]
            if source["reports"]:
                title = f"{label} · {timing}"
                links.append(f'<a href="#{clock}-{key}">{title}</a>')
                panels.append(_section(title, key, clock, source))
    body = "".join(panels) or "<p>No reports with assignable starting times at this cutoff.</p>"
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>StockLab · Disclosure responses</title><style>{_STYLE}</style>
<main><header><b>STOCKLAB &nbsp; / &nbsp; {venue} &nbsp; / &nbsp; {day}</b>
<h1>Before and after the open</h1>
<p>{sample} · Historical price comparisons</p>
<p>Bars show median stock return minus benchmark return in percentage points.
“Ahead” counts groups with a strictly positive difference. Each section shares one scale centered on zero.</p>
<nav>{"".join(links)}</nav></header>
{body}
<footer><b>Reading the comparison</b>
<p>Available uses the first opening after receipt and any required checks.
Published uses the first opening after publication, which can predate receipt.
Each horizon skips overlapping starts for the same listing and issuer.</p>
<p>Compare returns from the previous close and the first open through the same final close.
The gap ends at that first open. A lost lead means the stock beat the benchmark from the close
but tied or trailed from the open. A gained lead means the reverse. The medians need not add up.</p>
<p>Repeated issuers, common dates and overlapping samples limit inference. Prices exclude trading costs and income.
These observations cannot establish causation, fills or forecast accuracy.</p></footer></main></html>"""


def write_reaction_dashboard(report, path: Path) -> None:
    """Create a new local file only after checking the complete report."""
    path = Path(path)
    _outside_forecast_book(path)
    _require(path.suffix.lower() == ".html", "Choose a new .html file for the disclosure review")
    try:
        content = _page(report)
    except (KeyError, TypeError, AttributeError, OverflowError):
        raise ValueError("Supply the full disclosure review") from None
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)
