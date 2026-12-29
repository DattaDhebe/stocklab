"""Standalone aggregate view of a completed or in-progress historical order review."""

import re
from base64 import b64encode
from datetime import date
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from html import escape
from math import ceil, isfinite, ulp
from pathlib import Path

_CAUSES = {
    "negative_price": "Negative projected sale price",
    "nonpositive_before_charges": "No gain before charges",
    "fixed_charges_decisive": "Fixed charges decisive",
    "other_charges": "Other charges",
    "inseparable": "Charges inseparable",
}
_LABELS = {
    "swing": "Swing · 15 sessions", "positional": "Positional · 90 sessions",
    "all": "All dates", "none": "No notices", "normal": "Normal costs", "doubled": "Doubled costs",
    "rank": "Rank order", "rsi": "RSI", "gross_fit": "Gross correction", "cost_hurdle": "Cost test",
    "standard": "Standard stop", "adverse": "Adverse stop", "stop_fit": "Stop distance",
    "quantity_veto": "Quantity veto", "size_below_lot": "Size below lot",
    "prior_market": "Previous session", "same_market": "Same close",
}

# Only numeric indexes select pre-rendered panels. No report content enters this script.
_SCRIPT = """
const scenario = document.querySelector('#scenario');
const account = document.querySelector('#account');
const panels = document.querySelectorAll('article');
function showAccount() {
  const target = scenario.selectedIndex * account.length + account.selectedIndex;
  panels.forEach((panel, index) => panel.hidden = index !== target);
  document.querySelector('#selected').textContent = panels[target].querySelector('h2').textContent;
}
scenario.addEventListener('change', showAccount);
account.addEventListener('change', showAccount);
showAccount();
"""

_STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#f4f7fc;color:#14253e;font:16px/1.45 system-ui,sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1168px;padding:28px 30px 42px;margin:auto;overflow-wrap:anywhere}
header,.line{display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap}
h1,h2,h3,p,dl,dd{margin:0}
h1,h2,h3{line-height:1.22;letter-spacing:-.025em}
h1{font-size:clamp(24px,4vw,34px)}
h2{font-size:22px}
h3{font-size:19px}
p,footer{color:#465b75;font-size:14px}
.brand,small,label{font-weight:700;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#455e82}
.brand{display:flex;gap:9px;align-items:center;color:#2652cc;margin-bottom:5px}
.brand:before{content:"";height:21px;width:26px;background:linear-gradient(#375ee6,#375ee6) 0 100%/6px 46%,
linear-gradient(#375ee6,#375ee6) 50% 100%/6px 74%,linear-gradient(#007c70,#007c70) 100% 100%/6px 100%;
background-repeat:no-repeat;border-bottom:2px solid #14253e}
.pill{display:inline-block;background:#fff1d6;color:#7b4409;padding:5px 11px;border-radius:20px;
font-size:13px;font-weight:650}
.good{color:#006257;background:#daf5eb}
nav,.grid,.cards{display:grid;gap:16px;margin:16px 0}
nav{grid-template-columns:minmax(0,3fr) minmax(180px,1fr)}
nav>div,section,select{min-width:0}
label{display:block;margin-bottom:5px}
select{width:100%;max-width:100%;font:inherit;border-radius:11px;background:white;color:#14253e;
padding:10px;border:1px solid #bacce0;text-overflow:ellipsis}
select:focus-visible{outline:3px solid #375ee6;outline-offset:2px}
.grid{grid-template-columns:minmax(0,1.4fr) minmax(0,1fr)}
.cards{grid-template-columns:repeat(3,minmax(0,1fr))}
section{padding:21px 22px;background:white;border:1px solid #d8e2ee;border-radius:18px}
section p,.line+p,header+p{margin-top:8px}
.flow{background:#10243d;border:0;color:white}
.flow p,.flow small,.flow dt{color:#c3d4eb}
.steps{display:grid;gap:13px;margin:20px 0}
.step{display:grid;grid-template-columns:100px minmax(0,1fr) minmax(36px,auto) 58px;gap:12px;
align-items:center;text-align:right}
.step span:first-child{text-align:left;font-size:15px}
.step span:last-child{color:#c4d6ee;font-size:14px}
.track{height:13px;background:#28415f;border-radius:5px;overflow:hidden}
.track i{display:block;height:100%;background:#91adff;border-radius:5px}
.step:last-child i{background:#50dfc1}
.shares{display:flex;gap:12px;flex-wrap:wrap;justify-content:space-between;border-top:1px solid #39516d;
padding-top:12px;font-size:13px}
.shares dd{font-size:19px}
dd{font-weight:650}
.metric{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin:8px 0}
.metric b{font-size:clamp(25px,3vw,36px);letter-spacing:-.025em}
.metric strong{color:#264bb6;font-size:16px}
.facts{margin-top:10px}
.facts div{display:flex;gap:14px;justify-content:space-between;padding:6px 0;border-bottom:1px solid #e5ebf3;
font-size:14px}
.facts div:last-child{border:0}
.facts dt{color:#354c69}
.facts dd{text-align:right}
.warning{background:#fff2dc;color:#704106;padding:10px 14px;border-radius:11px;margin-top:10px}
.hint{margin-top:12px;font-size:13px}
.distribution{display:flex;height:14px;border-radius:6px;background:#e5ebf3;margin-top:16px;overflow:hidden}
.key{display:inline-block;width:.75em;height:.75em;margin-right:.55em;border-radius:3px}
.allowed{background:#007c70}.refused{background:#c75234}.unavailable{background:#77889f}
.sr{position:absolute;width:1px;height:1px;clip-path:inset(50%);overflow:hidden}
footer{padding:5px 2px;max-width:90ch}
@media(max-width:900px){main{padding:20px 15px}.grid,.cards{grid-template-columns:repeat(2,minmax(0,1fr))}
.flow,.cards section:last-child{grid-column:1/-1}.grid section:nth-child(2){grid-column:1/-1}}
@media(max-width:620px){main{padding:17px 12px}section{padding:17px 15px}nav,.grid,.cards{grid-template-columns:minmax(0,1fr);
gap:11px;margin:12px 0}.step{grid-template-columns:84px minmax(0,1fr) auto 48px;gap:7px}
.step span:first-child,.step span:last-child{font-size:13px}.shares{gap:7px}.shares dt{font-size:12px}}
@media print{body{background:white}main{padding:0}nav{display:none}section{break-inside:avoid}
.flow{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _name(key):
    return _LABELS.get(key, key.replace("_", " ").capitalize())


def _number(value, *, suffix="", signed=False):
    if value is None:
        return "Unavailable"
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError("Invalid dashboard amount")
    if 0 < abs(value) < .005:
        return (f"{value:+.2g}" if signed else f"{value:.2g}") + suffix
    return (f"{value:+,.2f}" if signed and value else f"{value:,.2f}") + suffix


def _facts(rows):
    return '<dl class="facts">' + "".join(
        f"<div><dt>{escape(label)}</dt><dd>{escape(str(value))}</dd></div>" for label, value in rows
    ) + "</dl>"


def _reasons(title, counts):
    if not counts:
        return ""
    rows = [(_name(k), n) for k, n in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))]
    return f'<p class="hint"><b>{title}</b></p>' + _facts(rows)


def _flow(order):
    opening = order["opening"]
    counts = (("Considered", order["considered"]), ("Proposed", order["proposed"]),
              ("Reserved", order["reserved"]), ("Filled", opening["filled"]), ("Completed", order["completed"]))
    total = order["considered"]
    steps = []
    for label, count in counts:
        if type(count) is not int or not 0 <= count <= total:
            raise ValueError("Invalid order review count")
        share = 100 * count / total if total else 0
        rate = f"{share:.1f}%" if total else "—"
        steps.append(f'<div class="step"><span>{label}</span><div aria-hidden="true" class="track">'
                     f'<i style="width:{share:.5f}%"></i></div><b>{count:,}</b><span>{rate}</span></div>')
    lots = (("Proposed", order["proposed_shares"]), ("Reserved", order["reserved_shares"]),
            ("Filled", opening["filled_shares"]))
    shares = "".join(f"<div><dt>{label} shares</dt><dd>{value:,}</dd></div>" for label, value in lots)
    return f"""<section class="flow"><h3>From signal to sale</h3>
<p>Orders at each stage · share of all offers considered</p>
<div class="steps">{''.join(steps)}</div><dl class="shares">{shares}</dl></section>"""


def _performance(case, book, benchmark):
    complete = book["complete"]
    result = _number(book["return_pct"] if complete else None, suffix="%", signed=True)
    comparison = case["benchmark_return_pct"]
    difference = book["excess_vs_benchmark_pp"] if complete and comparison is not None else None
    spread = _number(difference, signed=True, suffix=" pp")
    summary = _facts([
        (f"Benchmark · {benchmark}", _number(comparison, suffix="%", signed=True)),
        ("Maximum drawdown", _number(book["max_drawdown_pct"] if complete else None, suffix="%")),
        ("Ending cash", _number(book["ending_cash"] if complete else None)),
        ("Last valued", book["last_valued"] or "Unavailable"),
    ])
    return f"""<section><h3>Account return after costs</h3>
<div class="metric"><b>{result}</b><strong>{spread} vs benchmark</strong></div>
{summary}<p class="hint">The benchmark holds through the full window. The difference is in percentage points.</p>
</section>"""


def _orders(order, book):
    opening = order["opening"]
    breakdown = _facts([
        ("Not sized", order["unsized"]), ("Zero quantity", order["zero_quantity"]),
        ("Opening refused", opening["unfilled"]), ("Opening pending", opening["pending"]),
        ("Unresolved openings", opening["unresolved"]), ("Open positions", book["open_positions"]),
        ("Unresolved positions", book["unresolved"] - opening["unresolved"]),
    ])
    return (f"<section><h3>Order status</h3>{breakdown}"
            '<p class="hint">Not sized means no quantity was calculated. Zero means sizing found no whole lot.</p>'
            + _reasons("Before reservation", order["reasons"]) + _reasons("At the open", opening["reasons"])
            + "</section>")


def _costs(order):
    causes = order["cost_causes"]
    summary = _facts([(label, causes[k]) for k, label in _CAUSES.items()])
    return f"""<section><h3>Cost test</h3>
<p>{order['cost_hurdle']:,} of {order['proposed']:,} positive sizes failed the projected gain test.</p>
{summary}<p class="hint">The test uses ordinary rates even under doubled costs. Fixed charges are decisive
when removing them alone restores a gain. Mixed charges may resist separation.</p></section>"""


def _sales(sales, currency):
    n = _count(sales["completed"])
    wins = _count(sales["wins"], n)
    rate = 100 * wins / n if n else None
    if (wins + _count(sales["losses"], n) + _count(sales["breakeven"], n) != n
            or sales["net_win_rate_pct"] != rate or type(sales["net_win_rate_pct"]) is bool):
        raise ValueError("Inconsistent completed sales or win rate")
    summary = _facts([
        ("Wins", sales["wins"]), ("Losses", sales["losses"]), ("Break-even", sales["breakeven"]),
        ("Net win rate", _number(rate, suffix="%")),
        ("Gross profit or loss", _number(sales["gross_pnl"] if n else None, signed=True)),
        ("Charges", _number(sales["charges"] if n else None)),
        ("Net profit or loss", _number(sales["net_pnl"] if n else None, signed=True)),
    ])
    note = f"Settled results in {currency}" if n else "No completed sales"
    return (f"<section><h3>Completed sales</h3><p>{escape(note)}</p>{summary}"
            '<p class="hint">Gross includes slippage and paid income. Charges are deducted once. '
            'Open positions have no sale result.</p></section>')


def _scenario(case):
    return " · ".join(_name(case[k]) for k in ("horizon", "costs", "cohort", "allocation", "stop", "review"))


def _market_panel(case, name, currency):
    if name not in ("prior_market", "same_market"):
        return ""
    data = case["market_checks"][name]
    limit = 3 * _count(case["planned_dates"]) if case["original"]["halt"] else case["original"]["considered"]
    total = _count(data["proposals"], limit)
    counts = {k: _count(data[k], total) for k in ("allowed", "refused", "unavailable")}
    if sum(counts.values()) != total:
        raise ValueError("Inconsistent market proposal counts")
    bars, legend = [], []
    for key, value in counts.items():
        share = value * 100 / total if total else 0
        bars.append(f'<i class="{key}" style="width:{share:.5f}%"></i>')
        rate = f"{share:.1f}%" if total else "—"
        legend.append(f'<div><dt><i class="key {key}"></i>{key.capitalize()}</dt>'
                      f'<dd>{value:,} · {rate}</dd></div>')
    role = "Primary test" if name == "prior_market" else "Sensitivity check"
    effects = '<p class="warning">Cash comparison unavailable until both accounts settle.</p>'
    audit = data["attribution"]
    if audit is not None:
        if audit["reconciled"] is not True or not (case["original"]["complete"] and case[name]["complete"]):
            raise ValueError("Expected reconciled market accounts")
        labels = (("refused_effect", "Refused purchases"), ("unavailable_effect", "Missing evidence"),
                  ("indirect_effect", "Other purchases and resizing"), ("net_change", "Total cash change"))
        effects = _facts([(label, _number(float(audit["cash"][k]), signed=True)) for k, label in labels])
    reasons = _reasons("Reasons can overlap", data["reasons"])
    return f"""<div class="grid"><section><h3>Market conditions</h3>
<p>{role} · {total:,} scheduled proposals before funding, including any after an account halt</p>
<div class="distribution" aria-hidden="true">{''.join(bars)}</div>
<dl class="facts">{''.join(legend)}</dl>{reasons}</section>
<section><h3>Cash change vs original</h3><p>After costs · {escape(currency)}</p>{effects}
<p class="hint">Positive values mean more ending cash. A skipped purchase can free cash for later picks.
The check only affects new purchases.</p></section></div>"""


def _slot_counts(row, maximum=None):
    n = _count(row["offers"], maximum)
    reserved = _count(row["reserved"], n)
    purchases = _count(row["purchases"], reserved)
    completed = _count(row["completed"], purchases)
    if (n != reserved + _count(row["skipped"])
            or reserved != purchases + _count(row["unfilled"]) + _count(row["pending_orders"])
            or purchases != completed + _count(row["open_positions"])):
        raise ValueError("Inconsistent shortlist purchases")
    return n, completed, _count(row["wins"], completed)


_CHOICE_STYLE = """
.slot-preview{margin:16px 0}
.slot-columns{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:24px;align-items:center}
.slot-columns .distribution{height:18px;gap:2px}
.slot-columns .reordered{background:#4665d4}
.slot-key{display:flex;gap:5px 16px;flex-wrap:wrap;font-size:13px;margin-top:9px}
.slot-columns .metric b{font-size:26px}
@media(max-width:760px){.slot-columns{grid-template-columns:minmax(0,1fr);gap:0}}
@media print{.slot-preview{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _slot_preview(case, screen, currency):
    """Compare up to three names on the same isolated budget before any account is funded."""
    choices = screen.get(case["horizon"], {}).get("choices")
    if choices is None:
        return ""
    title = ('<section class="slot-preview"><div class="line"><h3>Three slots by projected gain</h3>'
             '<span class="pill">Preview only</span></div>')
    row = choices.get(case["cohort"])
    if row is None:
        return title + '<p>Preview unavailable for this group of dates.</p></section>'
    dates = _count(row["dates"], _count(case["planned_dates"]))
    priority = _count(row["priority_dates"], dates)
    membership = _count(row["membership_dates"], priority)
    changed = _count(row["list_changed"], priority)
    different = _count(row["membership_changed"], membership)
    reordered = _count(row["order_only"], changed)
    replacements = _count(row["replacements"], 3 * different)
    # Each date with four or more choices needs at least one name outside
    # the three slots. Every additional replacement needs another candidate.
    eligible = _count(row["eligible"], None if membership else dates + 2 * priority)
    if (changed != reordered + different or replacements < different
            or eligible < 2 * priority + 2 * membership + replacements - different
            or screen.get("preliminary_costs", "normal") != "normal" or screen.get("reserves_cash", False) is not False):
        raise ValueError("Inconsistent slot preview")
    coverage = f"{dates:,} of {case['planned_dates']:,} planned dates reviewed"
    note = ('<p class="hint">Each stock is priced alone at ordinary costs, even in doubled-cost scenarios. '
            'This preview comes before shared funding and measures no investment outcomes.</p></section>')
    if not priority:
        status = "No eligible stocks" if dates else "No dates reviewed"
        if eligible:
            status = "No date had two eligible stocks to reorder"
        return title + f"<p>{status} · {coverage}.</p>" + note
    bars, legend = [], []
    for label, key, n in (("Unchanged", "unavailable", priority - changed), ("Order only", "reordered", reordered),
                          ("Different members", "allowed", different)):
        if n:
            bars.append(f'<i class="{key}" style="width:{100 * n / priority:.5f}%"></i>')
        legend.append(f'<span><i class="key {key}"></i>{label} <b>{n:,}</b></span>')
    swaps = "1 replacement" if replacements == 1 else f"{replacements:,} replacements"
    return title + f"""<p>Compare the first three affordable stocks in screen order with the same pool
ranked by highest projected net gain in {escape(currency)}. Exact ties keep screen rank.</p>
<div class="slot-columns"><div><div class="metric"><b>{changed:,} of {priority:,}</b>
<strong>lists changed</strong></div><p>{eligible:,} eligible stock appearances · {coverage}.
The bar covers dates with at least two choices.</p></div><div>
<div class="distribution" aria-hidden="true">{''.join(bars)}</div><div class="slot-key">{''.join(legend)}</div>
<p>{membership:,} dates with more than three choices · {swaps}</p></div></div>
{note}"""


def _slot_panel(case, currency):
    if "slot_sales" not in case:
        return ""
    cards = []
    for name, title, summary in (
        ("original", "Original", "Take three, then check probabilities."),
        ("qualified", "Qualified", "Check probabilities, then take three."),
        ("affordable", "Affordable", "Also check lot size and net gain first."),
    ):
        account = case[name]
        row = case["slot_sales"][name]
        tail = row["below_top_three"]
        total, sales, wins = _slot_counts(row)
        lower, extra, tail_wins = _slot_counts(tail, total)
        if (account["considered"] != total or account["sales"]["completed"] != sales
                or wins != account["sales"]["wins"] or not 0 <= wins - tail_wins <= sales - extra <= total - lower
                or row["settled"] is not account["complete"]):
            raise ValueError("Inconsistent shortlist totals")
        width = 100 * lower / total if total else 0
        profit = _number(account["sales"]["net_pnl"], signed=True) if sales and account["complete"] else "Unavailable"
        brier = " / ".join(_brier(row["profit"][k]["brier"], sales) for k in ("forecast", "prior"))
        facts = _facts([("Offers from rank 4+", f"{lower} of {total}"), ("Purchases", _count(row["purchases"], total)),
                        ("Closed from rank 4+", f"{extra} of {sales}"), ("Profit error", brier),
                        (f"Settled net ({currency})", profit)])
        cards.append(f"""<section><h3>{title}</h3><p>{summary}</p>
<div class="distribution" aria-hidden="true"><i class="allowed" style="width:{width:.4f}%"></i></div>
{facts}</section>""")
    return f"""<h3>Before the first three</h3>
<p>Teal shows offers from rank four or lower. Each list has its own account under the selected scenario.
Profit error compares the forecast and its training prior on the same closed sales. Lower Brier scores are better.
An idle or incomplete account has no settled comparison.</p><div class="cards">{"".join(cards)}</div>"""


_MARK_STYLE = """
.slot-marks{margin:16px 0}
.mark-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:24px;align-items:center;margin-top:12px}
.mark-grid .metric b{font-size:26px}
.mark-bars{padding:14px 16px;background:#f1f5fc;border-radius:13px;font-size:14px}
.mark-axis{position:relative;background:#dce5f2;height:10px;border-radius:4px;margin:5px 0 10px}
.mark-axis i{position:absolute;height:100%;border-radius:4px}
.mark-axis:after{content:"";position:absolute;left:50%;top:-3px;height:16px;width:2px;background:#435876}
@media(max-width:720px){.mark-grid{grid-template-columns:minmax(0,1fr);gap:12px}}
@media print{.mark-bars{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _mark_axis(amount, scale):
    offset = float(50 * Fraction(amount) / scale)
    return f"""<div class="mark-axis" aria-hidden="true">
<i class="{'refused' if amount < 0 else 'allowed'}"
style="left:{50 + min(0, offset):.5f}%;width:{abs(offset):.5f}%"></i></div>"""


_CALENDAR_STYLE = """
.account-calendar{margin:16px 0}
.year-row{display:grid;grid-template-columns:1fr 1.25fr 1fr;align-items:center;gap:18px;
border-top:1px solid #d8e2ee;margin-top:12px;padding-top:12px}
.year-row h4{margin:0;font-size:16px}
.year-row p{margin:3px 0 0;font-size:13px}
.year-amounts{padding:10px 12px;border-radius:10px;background:#f1f5fc}
.year-amounts>div{display:grid;grid-template-columns:112px 1fr minmax(76px,auto);gap:8px;
align-items:center;font-size:13px;line-height:1.8}
.year-amounts .mark-axis{margin:0;height:8px}
.year-amounts .mark-axis:after{height:14px}
.year-amounts b{text-align:right}
.year-quarter{border-top:1px solid #d8e2ee;padding-top:10px;margin-top:12px}
@media(max-width:960px){.year-row{grid-template-columns:1fr 1.1fr;gap:5px 14px}
.year-amounts{grid-column:2;grid-row:1/3}}
@media(max-width:700px){.year-row{grid-template-columns:minmax(0,1fr);gap:8px}
.year-amounts{grid-area:auto;padding:8px}.year-amounts>div{grid-template-columns:100px 1fr minmax(55px,auto);
font-size:12px;gap:5px}}
@media print{.account-calendar{break-inside:auto}.year-row{break-inside:avoid;print-color-adjust:exact}}
"""


def _account_calendar(book, currency):
    if "calendar" not in book:
        return ""
    from .account_calendar import checked_calendar

    report = checked_calendar(book)
    years = report["years"]
    status = "Complete account" if report["complete"] else "Observed closes only"
    title = (f'<section class="account-calendar"><div class="line"><h3>Account by calendar year</h3>'
             f'<span class="pill">{status} · {escape(currency)}</span></div>')
    if not years:
        return title + '<p>No closing valuations available.</p></section>'
    measures = (("Equity change", "equity_change"), ("Realized net", "net_pnl"),
                ("Open P&amp;L change", "open_pnl_change"))
    scale = max(abs(Fraction(row[k])) for row in years for _, k in measures) or 1
    rows = []
    for row in years:
        bars = "".join(
            f'<div><span>{label}</span>{_mark_axis(row[key], scale)}<b>{_number(row[key], signed=True)}</b></div>'
            for label, key in measures)
        rows.append(f"""<div class="year-row"><div>
<h4>{_count(row["year"])} · Return {_number(row["return_pct"], suffix="%", signed=True)}</h4>
<p>{escape(row["first_close"])} to {escape(row["last_close"])} · Closes {row["closes"]:,}</p>
<p>Equity {_number(row["opening_equity"])} → {_number(row["closing_equity"])}
<br>Drawdown {_number(row["max_drawdown_pct"], suffix="%")}</p></div>
<div class="year-amounts">{bars}</div>
<div><p><b>Sales {row["completed"]:,}</b> · Price rises {row["sale_rises"]:,} · Net wins {row["wins"]:,}</p>
<p>Bought in prior years {row["carried_sales"]:,} · Charges {_number(row["charges"])}
<br>Open positions {row["open_positions"]:,}</p></div></div>""")
    selling = report["selling_years"]
    summary = (f'Realized net was positive in <b>{report["profitable_years"]:,} of {selling:,}</b> '
               'years with sales' if selling else 'No completed sales in this interval')
    best = report["best_quarter"]
    if report["complete"] and best:
        summary += (f' · Best sale quarter <b>{escape(best["quarter"])}</b> · Sales {best["completed"]:,}'
                    f' · Realized net <b>{_number(best["net_pnl"], signed=True)}</b>'
                    f' · Net without it <b>{_number(report["net_without_best_quarter"], signed=True)}</b>'
                    '<br>The calculation removes that quarter’s net result and keeps all other fills fixed.')
    elif report["complete"] and selling:
        summary += ' · No sale quarter had a net gain.'
    return title + f"""<p>Years may be partial. Holdings carry forward. Each sale counts in its exit year.
Equity change includes realized net and the change in open profit or loss.</p>
{''.join(rows)}
<p class="hint">Bars share a scale with zero at the center. Drawdown is the largest drop during each year
from the running peak since the account began.</p>
<p class="year-quarter">{summary}</p></section>"""


def _slot_marks(case, currency):
    """Display only the common window. Later account totals may include different sales."""
    marks = case.get("slot_marks") or {}
    if "affordable_vs_original" not in marks:
        return ""
    title = '<section class="slot-marks"><h3>Affordable vs Original</h3>'
    mark = marks["affordable_vs_original"]
    if mark is None:
        return title + '<p>No shared close. The equity difference is unavailable.</p></section>'
    day = date.fromisoformat(mark["date"])
    sessions, excluded = _count(mark["sessions"]), _count(mark["excluded_sessions"])
    settled = mark["settled"]
    if (str(day) != mark["date"] or type(settled) is not bool or (settled and excluded)
            or not 1 <= sessions <= (day - date.fromisoformat(case["first_signal"])).days + 1):
        raise ValueError("Invalid shared close")
    groups = ("shared", "added", "omitted")
    counts = {key: _count(mark[key]["purchases"]) for key in groups}
    amounts = {key: _net(mark[key]["change"]) for key in groups}
    change = _net(mark["equity_change"])
    if (sum(map(Fraction, amounts.values())) != Fraction(change)
            or any(not counts[k] and amounts[k] for k in groups)):
        raise ValueError("Unreconciled marked equity change")
    positions = []
    for key, label, extra in (("before", "Original", "omitted"), ("after", "Affordable", "added")):
        sold, held = _count(mark[key]["completed"]), _count(mark[key]["open"])
        if sold + held != counts["shared"] + counts[extra] or settled and held:
            raise ValueError("Inconsistent purchases at shared close")
        positions.append((label, f"{sold:,} sold · {held:,} still held"))
    unit = escape(currency)
    scale = max(abs(Fraction(d)) for d in amounts.values()) or 1
    bars = []
    for key, amount in amounts.items():
        bars.append(f"""<div class="line"><span>{key.capitalize()} · {counts[key]:,}</span>
<b>{_lot_cash(amount)}</b></div>{_mark_axis(amount, scale)}""")
    note = '<p class="hint">Both accounts settled.</p>'
    if not settled:
        note = ('<p class="warning"><b>Partial comparison.</b> Equity includes any holdings still open. '
                'This difference cannot establish available cash, a completed sale or a full return.</p>')
    if mark["matched_cash_change"] is not None:
        difference = _net(mark["matched_cash_change"])
        if (settled or not 0 < mark["before"]["open"] == mark["after"]["open"] <= counts["shared"]
                or difference != change or day < date.fromisoformat(case["last_signal"])):
            raise ValueError("Inconsistent conditional cash at shared close")
        cash = _lot_cash(difference)
        note += (f'<p><b>Conditional cash difference · {cash} {unit}</b>. '
                 'Both accounts halted. This assumes identical future receipts on matching open holdings.</p>')
    span = "1 session" if sessions == 1 else f"{sessions:,} sessions"
    later = "1 later session" if excluded == 1 else f"{excluded:,} later sessions"
    return title + f"""<p>Last shared close · {day} · {span} including the first signal · {later} excluded</p>
<div class="mark-grid"><div><div class="metric"><b>{_lot_cash(change)} {unit}</b>
<strong>Marked equity difference</strong></div>{_facts(positions)}</div>
<div class="mark-bars">{''.join(bars)}<p class="hint">Purchase counts and contributions in {unit}.
Zero is at the center. Right favors Affordable.</p></div></div>{note}</section>"""


_SHORTLIST_STYLE = """
.shortlist-costs{margin:16px 0}
.shortlist-costs h4{font-size:16px;margin:0 0 10px}
.shortlist-costs .line b{font-size:17px;color:#173d97}
.shortlist-costs summary{cursor:pointer;color:#214aab;font-weight:650;margin-top:8px}
.shortlist-costs summary:focus-visible{outline:3px solid #375ee6;outline-offset:2px}
.shortlist-costs .facts{margin-top:5px}
.shortlist-costs .facts div{padding:3px 0}
"""
_LIST_PAIRS = (("affordable", "original"), ("affordable", "qualified"), ("qualified", "original"))
_COST_FIELDS = ("normal_change", "fee_effect", "slippage_effect", "fixed_change", "decision_effect",
                "doubled_change", "shared", "added", "omitted")


def _shortlist_card(pair, values, counts, scale, unit):
    after, before = pair
    names = f"{after.capitalize()} vs {before.capitalize()}"
    title = f"<h4>{names}</h4>"
    normal, doubled = ((counts[after][i], counts[before][i]) for i in (0, 1))
    if not any(normal + doubled):
        if any(values.values()):
            raise ValueError("Cost comparison without purchases")
        return f'<div class="mark-bars">{title}<p>No purchases in either list.</p></div>'
    change = values["doubled_change"]
    outcome = ""
    if not any(doubled):
        outcome = "No doubled-cost purchases"
    elif not all(doubled):
        outcome = f"{(before if doubled[0] else after).capitalize()} had no doubled-cost purchases"
    elif not change:
        outcome = "Tie at this close"
    figures = _facts([(label, _lot_cash(values[key])) for label, key in zip(
        ("Normal costs", "Fees", "Slippage", "Same orders", "Decisions"), _COST_FIELDS[:5], strict=True)])
    groups = _facts([(key.capitalize(), _lot_cash(values[key])) for key in _COST_FIELDS[6:]])
    return f"""<div class="mark-bars">{title}
<div class="line"><span>Doubled costs</span><b>{_lot_cash(change)} {unit}</b></div>
{_mark_axis(change, scale)}{f'<b>{outcome}</b>' if outcome else ''}{figures}
<details><summary>Decision breakdown<span class="sr"> for {names}</span></summary>{groups}<p>Purchases in list order ·
Normal {normal[0]:,} vs {normal[1]:,} · Doubled {doubled[0]:,} vs {doubled[1]:,}</p></details></div>"""


def _shortlist_costs(setting, currency):
    title = '<section class="shortlist-costs"><h3>Shortlist cost comparison</h3>'
    common = setting["common"]
    if common is None:
        return title + "<p>No close shared by all six accounts. Comparison unavailable.</p></section>"
    day = date.fromisoformat(common["date"])
    runs, later = _count(common["sessions"]), _count(common["excluded_sessions"])
    due = date.fromisoformat(setting["due"]) if setting["due"] is not None else None
    settled = common["settled"]
    if (str(day) != common["date"] or not 1 <= runs <= (day - date.fromisoformat(setting["first_signal"])).days + 1
            or type(settled) is not bool or due and day > due or settled and (day != due or later)):
        raise ValueError("Invalid close for shortlist costs")
    counts = {}
    for name in ("original", "qualified", "affordable"):
        account = common["accounts"][name]
        arms = (account["normal"], account["doubled"])
        if settled and any(arm["open"] for arm in arms):
            raise ValueError("Settled shortlist has open purchases")
        counts[name] = tuple(_count(arm["completed"]) + _count(arm["open"]) for arm in arms)
    rows = {}
    for pair in _LIST_PAIRS:
        source = common["comparisons"]["_vs_".join(pair)]
        values = rows[pair] = {k: _net(source[k]) for k in _COST_FIELDS}
        normal, fees, slip, fixed, decisions, doubled, shared, added, omitted = map(Fraction, values.values())
        if normal + fees + slip != fixed or fixed + decisions != doubled or shared + added + omitted != decisions:
            raise ValueError("Inconsistent shortlist cost effects")
    total, first, second = rows.values()
    if any(Fraction(total[k]) != Fraction(first[k]) + Fraction(second[k]) for k in _COST_FIELDS):
        raise ValueError("Inconsistent shortlist comparisons")
    unit = escape(currency)
    scale = max(abs(Fraction(row["doubled_change"])) for row in rows.values()) or 1
    cards = "".join(_shortlist_card(pair, row, counts, scale, unit) for pair, row in rows.items())
    status = ("All six accounts settled" if settled else "Partial comparison · Marks may include open holdings")
    return title + f"""<p><b>{status}</b> · {day} · {runs:,} session{'s' if runs != 1 else ''}
· {later:,} later session{'s' if later != 1 else ''} excluded</p>
<p>Hypothetical equity differences in {unit} at the last close shared by all six accounts.
Each card subtracts the second list from the first. Bars share a scale. Right of zero favors the first list.</p>
<div class="cards">{cards}</div>
<p class="hint">Fees and slippage reprice the same ordinary purchases and sales at doubled costs.
Open lots use only the purchase side. Decisions show the remaining difference when each list runs again
at doubled costs. Shared, added and omitted purchases compare each list with its ordinary orders.</p>
<p class="hint">These marks cannot establish a realized gain or a full return.</p></section>"""


def _cost_window(row):
    return tuple(row[k] for k in ("cohort", "horizon", "allocation", "review", "stop",
                                  "first_signal", "last_signal", "planned_dates", "due"))


def _cost_panels(report, cases, currency):
    study = (report.get("slot_review") or {}).get("cost_comparisons")
    if study is None:
        return [""] * len(cases)

    settings = study["settings"]
    by_setting = {_cost_window(s): s for s in settings}
    if (study["policy"] != "shortlist-costs-v1" or study["training_allowed"] is not False
            or len(by_setting) != len(settings) or set(by_setting) != set(map(_cost_window, cases))):
        raise ValueError("Expected matching shortlist cost settings")
    panels = {k: _shortlist_costs(s, currency) for k, s in by_setting.items()}
    return [panels[_cost_window(case)] for case in cases]


def _check_rank_cash(side, book, ranks):
    if not book["complete"] or book["reasons"].get("quantity_unavailable"):
        if side is not None:
            raise ValueError("Unexpected proposal cash for an unavailable account")
        return
    sales = book["sales"]
    if (ranks != book["considered"] or _count(side["reserved"]) != book["reserved"]
            or _count(side["skipped"]) + side["reserved"] != ranks
            or _count(side["unfilled"]) != book["unfilled"] or _count(side["completed"]) != sales["completed"]
            or side["unfilled"] + side["completed"] != side["reserved"]
            or type(side["net"]) not in (int, float) or not isfinite(side["net"]) or side["net"] != sales["net_pnl"]
            or (not side["completed"] and side["net"])):
        raise ValueError("Proposal totals differ from the settled account")
    amount = side["per_rank"]
    if not ranks:
        if amount is not None:
            raise ValueError("Unexpected cash per rank for an empty shortlist")
    elif (type(amount) not in (int, float) or not isfinite(amount)
          or abs(side["net"] / ranks - amount) > ulp(amount)):
        raise ValueError("Inconsistent cash per ranked proposal")


def _proposal_panel(account, ranks, currency):
    title = '<section class="slot-marks"><h3>Net cash per ranked proposal</h3>'
    normal, doubled, change = account["normal"], account["doubled"], account["change_per_rank"]
    if not ranks or normal is None or doubled is None:
        if change is not None:
            raise ValueError("Unexpected cash change without two settled accounts and ranked proposals")
        message = ("Unknown proposal count" if ranks is None else "No ranked proposals" if not ranks else
                   "Both accounts must settle and all required quantity estimates must be available")
        return title + f'<p class="warning">{message}. Comparison unavailable.</p></section>'

    a, b = normal["per_rank"], doubled["per_rank"]
    # Each reported amount was rounded separately after exact division.
    if (type(change) not in (int, float) or not isfinite(change)
            or abs(b - a - change) > ulp(a) + ulp(b) + ulp(change)):
        raise ValueError("Inconsistent proposal cash change")
    scale = Fraction(max(abs(a), abs(b)) or 1)
    cards = []
    for label, side in (("Normal costs", normal), ("Doubled costs", doubled)):
        amount = side["per_rank"]
        counts = _facts([("Reserved orders", side["reserved"]), ("Skipped proposals", side["skipped"]),
                         ("Unfilled orders", side["unfilled"]), ("Completed sales", side["completed"])])
        idle = "<p>No completed sales</p>" if not side["completed"] else ""
        cards.append(f"""<div class="mark-bars"><div class="line"><b>{label}</b>
<b>{_number(amount, signed=True)} {escape(currency)}</b></div>
{_mark_axis(amount, scale)}{counts}{idle}</div>""")
    count = "1 ranked proposal" if ranks == 1 else f"{ranks:,} ranked proposals"
    return title + f"""<p>Both simulations divide the net gain or loss by {count},
including skipped proposals and unfilled orders. Costs can change which orders fill.</p>
<div class="mark-grid">{''.join(cards)}</div>
<p>Doubled minus normal per proposal · <b>{_number(change, signed=True)} {escape(currency)}</b></p></section>"""


def _proposal_panels(funded, cases, names, currency):
    if "proposal_cash" not in funded:
        return [{} for _ in cases]
    by_cost = {(_cost_window(c), c["costs"]): c for c in cases}
    settings = funded["proposal_cash"]
    expected = {(_cost_window(row), cost) for row in settings for cost in ("normal", "doubled")}
    if len(expected) != 2 * len(settings) or len(by_cost) != len(cases) or expected != by_cost.keys():
        raise ValueError("Expected paired proposal cash windows")
    panels = {}
    for row in settings:
        window, ranks = _cost_window(row), row["ranks"]
        if ranks is not None:
            _count(ranks)
        # These two accounts replace the original shortlist before sizing.
        if row["accounts"].keys() != set(names) - {"qualified", "affordable"}:
            raise ValueError("Expected the original shortlist accounts")
        panels[window] = {}
        for name, account in row["accounts"].items():
            for cost in ("normal", "doubled"):
                _check_rank_cash(account[cost], by_cost[window, cost][name], ranks)
            panels[window][name] = _proposal_panel(account, ranks, currency)
    return [panels[_cost_window(case)] for case in cases]


_STRESS_STYLE = """
.stress{margin:16px 0}
.stress .cards{grid-template-columns:repeat(auto-fit,minmax(min(100%,255px),1fr));gap:12px;margin-bottom:8px}
.stress-card{display:flex;flex-direction:column;padding:15px;background:#f1f5fc;border-radius:13px}
.stress-card h4{margin:0;font-size:17px}
.stress-card>p:first-of-type{flex:1}
.stress-card .distribution{height:9px;margin-top:7px}
.stress-card .facts{font-size:14px;margin:8px 0 3px}
.stress-card .facts div{padding:3px 0}
.stress-card .metric{font-size:13px;margin:0;padding-top:8px;border-top:1px solid #c9d6e6}
.stress-card .metric b{font-size:19px;color:#173d97}
.stress-card .hint{margin-top:3px}
@media print{.stress-card{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _stress_mark(case, book, mark, currency):
    """Each alternative can share a different closing date with Affordable."""
    control = case["affordable"]
    dates = (book["last_valued"], control["last_valued"])
    if None in dates:
        if mark is not None:
            raise ValueError("Unexpected stress comparison without a closing valuation")
        return '<div class="metric">No shared close with Affordable</div>'
    day = min(map(date.fromisoformat, dates))
    settled = book["complete"] and control["complete"]
    if mark is None:
        raise ValueError("Missing shared close for cost check")
    excluded = _count(mark["excluded_sessions"])
    if (str(day) != mark["date"]
            or not 1 <= _count(mark["sessions"]) <= (day - date.fromisoformat(case["first_signal"])).days + 1
            or mark["settled"] is not settled or type(control["complete"]) is not bool
            or case["due"] and day > date.fromisoformat(case["due"])
            or settled and (excluded or str(day) != case["due"])):
        raise ValueError("Invalid shared close for cost check")
    delta = _net(mark["equity_change"])
    before, after = (Fraction(_net(mark[k]["equity"])) for k in ("before", "after"))
    if min(before, after) <= 0 or after - before != Fraction(delta):
        raise ValueError("Inconsistent stress comparison")
    label = "Settled" if settled else "Partial"
    return f"""<div class="metric"><b>{_lot_cash(delta)} {escape(currency)}</b> vs Affordable</div>
<p class="hint">{label} · Shared close {day}</p>"""


def _stress_card(case, name, summary, currency):
    stress = case["slot_stress"]
    book, order = stress["accounts"][name], stress["orders"][name]
    total = _count(book["considered"])
    proposed = _count(order["proposed"], total)
    refused = _count(order["cost_hurdle"], proposed)
    reserved = _count(book["reserved"], proposed - refused)
    completed = _count(book["sales"]["completed"], reserved)
    held, pending, unresolved = (_count(book[k]) for k in ("open_positions", "pending_orders", "unresolved"))
    if (order["reconciled"] is not True or type(book["complete"]) is not bool
            or _count(order["considered"]) != total or _count(order["reserved"]) != reserved
            or _count(order["completed"]) != completed
            or any(_count(source["reasons"].get("cost_hurdle", 0)) != refused for source in (book, order))
            or reserved != completed + held + pending + unresolved + _count(book["unfilled"])
            or book["complete"] and (held or pending or unresolved or book["halt"])):
        raise ValueError("Inconsistent stress order counts")
    if book["complete"]:
        status = "Settled" if completed else "Idle · no purchases"
    else:
        status = "Halted" if book["halt"] else "In progress"
    count = f"{refused:,} of {proposed:,}" if proposed else "No positive sizes"
    fraction = 100 * refused / proposed if proposed else 0
    bar = (f'<i class="refused" style="width:{fraction:.5f}%"></i>' if refused else "")
    orders = _facts([("Cost refusals", count)])
    totals = _facts([("Completed sales", f"{completed:,}"), ("Unresolved", f"{unresolved:,}"),
                     ("Open", f"{held:,}"), ("Pending", f"{pending:,}")])
    comparison = _stress_mark(case, book, stress["marks"][name + "_vs_affordable"], currency)
    return f"""<div class="stress-card"><div class="line"><h4>{name.capitalize()}</h4>
<span class="pill">{status}</span></div><p>{summary}</p>
{orders}<div class="distribution" aria-hidden="true">{bar}</div>{totals}{comparison}</div>"""


def _stress_panel(case, currency):
    if "slot_stress" not in case:
        return ""
    stress = case["slot_stress"]
    costs = case["costs"]
    if (stress["policy"] != "shortlist-stress-v1" or stress["training_allowed"] is not False
            or costs not in ("normal", "doubled") or stress["charged_costs"] != costs
            or stress["hurdle_costs"] != "doubled"):
        raise ValueError("Expected a historical shortlist cost check")
    variants = (
        ("guarded", "Keep the ordinary Affordable list."),
        ("rescreened", ("Check the full pool in screen order. Require a projected gain at both ordinary and doubled "
                        "costs, each at its own size.")),
        ("ranked", ("Sort the rescreened pool by the smaller of the two projected net gains, highest first. "
                    "Ties keep screen rank.")),
    )
    cards = "".join(_stress_card(case, name, summary, currency) for name, summary in variants)
    purchases = stress["control_hurdle"]["purchased"]
    total, positive, flat, negative = (_count(purchases[k]) for k in ("count", "positive", "break_even", "negative"))
    if total != positive + flat + negative:
        raise ValueError("Inconsistent Affordable purchase counts")
    coverage = (f"Affordable purchases with a projected gain at doubled costs · <b>{positive:,} of {total:,}</b>. "
                f"At the reserved sizes, {flat:,} broke even and {negative:,} fell short of estimated costs."
                if total else "No Affordable purchases to check at the reserved size.")
    return f"""<section class="stress"><h3>Would these picks cover higher costs?</h3>
<p>Each account requires a positive projected gain at doubled costs for the size it can reserve.
This scenario charges {costs} costs. Each list keeps up to three names before issuer review.
Withdrawals leave empty slots.</p><p>{coverage}</p>
<div class="cards">{cards}</div>
<p class="hint">Bars show cost refusals among positive sizes. Counts cover each account’s own history.
Equity differences use each pair’s last shared close. Dates can differ. Partial values may include open holdings.</p>
</section>"""


_ACTION_STYLE = """
.bonus{margin:16px 0}
.bonus-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,288px),1fr));gap:12px;margin:16px 0}
.bonus-card{min-width:0;padding:16px;background:#f4f7fc;border-radius:13px}
.bonus-card h4{font-size:17px;margin:0 0 12px}
.bonus-card .line{font-size:14px}
.bonus-card .line b{color:#183e94}
.bonus-track{position:relative;margin:7px 0 14px;height:12px;border-radius:4px;background:#dfe7f2}
.bonus-track:after{content:"";position:absolute;left:50%;top:-4px;width:2px;height:20px;
background:#334965;transform:translateX(-1px)}
.bonus-track i{position:absolute;height:100%;border-radius:3px;background:#c75234}
.bonus-track.adjusted i{background:#007c70}
.bonus-zero{text-align:center;color:#465b75;font-size:12px;margin-top:-9px}
.bonus-card .facts{border-top:1px solid #c9d6e6;padding-top:5px}
.bonus-card .facts div:last-child{font-weight:700}
@media print{.bonus{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""

_ACTION_FIELDS = {
    "previous_close", "close", "high", "quantity", "conditional_quantity", "numerator", "denominator",
    "screen_rank", "rank", "raw_change_pct", "raw_change_pct_exact", "adjusted_change_pct",
    "adjusted_change_pct_exact", "gross_proceeds", "slippage", "charges", "net_proceeds",
    "conditional_cash", "control_cash", "required_proceeds", "shortfall", "at_least_control", "reason",
}


def _action_values(row):
    """Reconcile hypothetical price changes and cash before drawing any part of the comparison."""
    if (not isinstance(row, dict) or row.get("credited") is not False
            or row.get("execution_verified") is not False):
        raise ValueError("Expected an uncredited hypothetical bonus review")
    if row.get("status") == "unavailable":
        if type(row.get("reason")) is not str or not row["reason"].strip():
            raise ValueError("Missing reason for unavailable bonus scenario")
        return None
    if row.get("status") != "conditional" or not _ACTION_FIELDS <= row.keys() or row["reason"] is not None:
        raise ValueError("Incomplete conditional bonus scenario")
    if (not 1 <= _count(row["rank"], 3) <= _count(row["screen_rank"])
            or not _count(row["quantity"], 10**64)
            or not all(_count(row[k], 10**9) for k in ("numerator", "denominator"))
            or not all(type(row[k]) in (int, float) and 1e-8 <= row[k] <= 1e12
                       for k in ("previous_close", "close", "high")) or row["high"] < row["close"]):
        raise ValueError("Invalid bonus scenario units or prices")
    factor = 1 + Fraction(row["numerator"], row["denominator"])
    if _count(row["conditional_quantity"]) != row["quantity"] * factor:
        raise ValueError("Inconsistent hypothetical bonus share count")
    growth = Fraction(str(row["close"])) / Fraction(str(row["previous_close"]))
    raw, adjusted = 100 * (growth - 1), 100 * (growth * factor - 1)
    for field, value in (("raw_change_pct", raw), ("adjusted_change_pct", adjusted)):
        if (type(row[field]) not in (int, float) or row[field] != float(value)
                or row[field + "_exact"] != str(value)):
            raise ValueError("Inconsistent bonus price move")
    gross, slip, charges, net, cash = (Fraction(_net(row[k])) for k in
                                       ("gross_proceeds", "slippage", "charges", "net_proceeds", "conditional_cash"))
    if (gross <= 0 or slip not in (gross / 2000, gross / 1000) or min(charges, net) < 0
            or gross - slip - charges != net or cash < net):
        raise ValueError("Inconsistent hypothetical bonus proceeds")
    if row["control_cash"] is None:
        if any(row[k] is not None for k in ("required_proceeds", "shortfall", "at_least_control")):
            raise ValueError("Unexpected comparison with an unsettled control")
    else:
        control = Fraction(_net(row["control_cash"]))
        if (control < 0 or control - cash != Fraction(_net(row["shortfall"]))
                or control - cash + net != Fraction(_net(row["required_proceeds"]))
                or row["at_least_control"] is not (cash >= control)):
            raise ValueError("Unreconciled bonus cash comparison")
    return raw, adjusted


def _bonus_amount(text):
    amount = _net(text).copy_abs()
    return f"{amount:.3g}" if 0 < amount < Decimal(".005") else f"{amount:,.2f}"


def _action_card(name, row, values, scale, currency):
    heading = f'<div class="bonus-card"><h4>{_name(name)}</h4>'
    if values is None:
        reason = {"fractional_shares": "The ratio would produce fractional shares.",
                  "lot_mismatch": "The share count does not match the trading lot.",
                  "negative_proceeds": "Sale costs exceed the assumed proceeds."}.get(
                      row["reason"], "The evidence cannot support a hypothetical sale.")
        return heading + f'<span class="pill">Unavailable</span><p>{reason}</p></div>'
    parts = [heading]
    for label, style, move in (("Raw price", "raw", values[0]), ("Share-adjusted", "adjusted", values[1])):
        offset = float(50 * move / scale)
        parts.append(f"""<div class="line"><span>{label}</span><b>{_number(float(move), suffix="%", signed=True)}</b></div>
<div class="bonus-track {style}" aria-hidden="true">
<i style="left:{50 + min(0, offset):.5f}%;width:{abs(offset):.5f}%"></i></div>""")
    parts.append('<div class="bonus-zero">0%</div>')
    facts = [(f"Hypothetical cash ({currency})", _bonus_amount(row["conditional_cash"]))]
    if row["control_cash"] is None:
        facts.append(("Comparison", "Control unavailable"))
    else:
        gap = _net(row["shortfall"])
        facts.append(("Control cash", _bonus_amount(row["control_cash"])))
        facts.append(("Shortfall" if gap > 0 else "Above control" if gap < 0 else "Matches control",
                      _bonus_amount(row["shortfall"])))
    return "".join(parts) + _facts(facts) + "</div>"


def _action_panel(case, currency):
    audits = case.get("action_audit", {})
    names = ("original", "qualified", "affordable")
    if not isinstance(audits, dict) or not audits.keys() <= set(names):
        raise ValueError("Invalid bonus scenario accounts")
    if not audits:
        return ""
    values = {k: _action_values(audits[k]) for k in names if k in audits}
    scale = max((abs(v) for pair in values.values() if pair for v in pair), default=1)
    cards = "".join(_action_card(k, audits[k], pair, scale, currency) for k, pair in values.items())
    return f"""<section class="bonus"><div class="line"><h3>Bonus issue · price and share count</h3>
<span class="pill">Hypothetical sale at the high</span></div>
<p>Both bars compare consecutive closes. The second counts the additional shares.
All bars use the same scale, with zero in the center.</p>
<div class="bonus-grid">{cards}</div>
<p class="warning"><b>Delivery unverified. No equity credit.</b> This illustration assumes immediate delivery
and one sale at the session high after slippage and charges. The account stays halted.</p></section>"""


_LOT_LABELS = {"single_lot": "One lot only", "nonpositive": "No positive gain", "positive": "Positive gain"}
_LOT_STYLE = """
.lots{margin:16px 0}
.lot-grid{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:24px;align-items:start}
.lot-grid,.lot-summary{margin-top:15px}
.lots h4{margin:0;font-size:16px}
.lots .distribution{height:19px;gap:2px;margin:10px 0}
.lots .single_lot{background:#4665d4}.lots .nonpositive{background:#bc5924}.lots .positive{background:#007c70}
.lot-row{padding:10px 0;border-bottom:1px solid #e5ebf3;font-size:14px}
.lot-row p{margin:3px 0 0;font-size:13px}
.lot-replay{padding:16px;border-radius:13px;background:#f1f5fc}
.lot-replay .metric b{font-size:26px}
@media(max-width:760px){.lot-grid{grid-template-columns:minmax(0,1fr);gap:14px}}
@media print{.lot-grid{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _lot_totals(order, book):
    """Check the three reservation groups, including unresolved holdings after a halt."""
    groups, sales = order["lot_test"], book["sales"]
    if (set(groups) != _LOT_LABELS.keys() or order["reconciled"] is not True
            or type(book["complete"]) is not bool or _count(order["considered"]) != _count(book["considered"])):
        raise ValueError("Expected three reconciled lot groups")
    expected = {"reserved": book["reserved"], "unfilled": book["unfilled"], "pending": book["pending_orders"],
                "open": book["open_positions"], "unresolved": book["unresolved"], "completed": sales["completed"],
                "wins": sales["wins"], "rises": sales["sale_rises"]}
    amounts = {}
    for key, row in groups.items():
        n = _count(row["completed"])
        _count(row["wins"], n)
        _count(row["rises"], n)
        if (n + sum(_count(row[k]) for k in ("unfilled", "pending", "open", "unresolved")) != _count(row["reserved"])
                or (row["net_pnl"] is None) != (n == 0)):
            raise ValueError("Inconsistent lot outcomes")
        amounts[key] = Fraction(_net(row["net_pnl"])) if n else Fraction()
    if (any(sum(row[k] for row in groups.values()) != _count(value) for k, value in expected.items())
            or _count(order["reserved"], book["considered"]) != book["reserved"]
            or _count(order["completed"]) != sales["completed"]
            or book["complete"] and (book["pending_orders"] or book["open_positions"] or book["unresolved"])
            or float(sum(amounts.values())) != sales["net_pnl"]):
        raise ValueError("Lot groups do not match the account")
    return amounts


def _lot_cash(value):
    if not value:
        return "0.00"
    return f"{value:+.3g}" if value.copy_abs() < Decimal(".005") else f"{value:+,.2f}"


def _lot_replay(comparison, book, amounts, currency):
    other, audit = comparison["filtered"], comparison["filtered_review"]
    filtered = _lot_totals(audit, other)
    vetoes = _count(audit["quantity_veto"], other["considered"] - other["reserved"])
    if (audit["lot_test"]["positive"]["reserved"] != other["reserved"]
            or vetoes != audit["reasons"].get("quantity_veto", 0)):
        raise ValueError("Inconsistent lot filter decisions")
    sales = other["sales"]["completed"]
    title = (f'<div class="lot-replay"><h4>Filtered account</h4>'
             f'<p>Orders vetoed · {vetoes:,} &nbsp; Completed sales · {sales:,}</p>')
    effect = comparison["effect"]
    if not (book["complete"] and other["complete"]):
        if effect is not None:
            raise ValueError("Unexpected cash comparison before settlement")
        return title + '<p class="warning">Comparison incomplete. Both accounts must settle first.</p></div>'
    change, removed, subsequent = (_net(effect[k]) for k in ("net_change", "removed_only", "subsequent_change"))
    if (other["considered"] != book["considered"] or type(effect["drawdown_change_pp"]) not in (float, int)
            or Fraction(removed) != -amounts["single_lot"] - amounts["nonpositive"]
            or Fraction(change) != Fraction(removed) + Fraction(subsequent)
            or Fraction(change) != sum(filtered.values()) - sum(amounts.values())):
        raise ValueError("Inconsistent filtered account comparison")
    facts = _facts([
        ("Removing those sales alone", _lot_cash(removed)),
        ("Other account changes", _lot_cash(subsequent)),
        ("Maximum drawdown change", _number(effect["drawdown_change_pp"], signed=True, suffix=" pp")),
    ])
    return title + f"""<div class="metric"><b>{_lot_cash(change) if change else 'No change'}</b>
<strong>Net change · {escape(currency)}</strong></div>{facts}
<p class="hint">Filtered minus selected account. Freed cash can change which other orders fit.
A positive drawdown change means a deeper loss.</p></div>"""


def _lot_panel(case, name, currency):
    order, book = case["order_review"][name], case[name]
    comparison = case.get("lot_comparison", {}).get(name)
    if "lot_test" not in order and comparison is None:
        return ""
    amounts = _lot_totals(order, book)
    total = order["reserved"]
    bars, rows = [], []
    for key, label in _LOT_LABELS.items():
        row = order["lot_test"][key]
        count = row["reserved"]
        if count:
            bars.append(f'<i class="{key}" style="width:{100 * count / total:.5f}%"></i>')
        outcomes = "No completed sales"
        if row["completed"]:
            outcomes = (f'Sales {row["completed"]:,} · Net wins {row["wins"]:,} · Price rises {row["rises"]:,}'
                        f' · Net {_lot_cash(_net(row["net_pnl"]))} {escape(currency)}')
        outstanding = " · ".join(f"{_name(k)} {row[k]:,}" for k in ("pending", "open", "unfilled", "unresolved")
                                 if row[k])
        if outstanding:
            outcomes += " · " + outstanding
        share = f" · {100 * count / total:.1f}%" if total else ""
        rows.append(f'<div class="lot-row"><div class="line"><b><i class="key {key}"></i>{label}</b>'
                    f'<b>{count:,}{share}</b></div><p>{outcomes}</p></div>')
    label = "1 reserved order" if total == 1 else f"{total:,} reserved orders" if total else "No reserved orders"
    replay = intro = ""
    if comparison is not None:
        replay = _lot_replay(comparison, book, amounts, currency)
        intro = "The filtered account skips one-lot orders and orders with no positive gain at the smaller size."
    return f"""<section class="lots"><div class="line"><h3>One lot less</h3>
<span class="pill">Historical test</span></div>
<p>Would each reserved order still cover ordinary costs with one fewer trading lot?
The selected account keeps its original quantities. {intro}</p>
<div class="{'lot-grid' if replay else 'lot-summary'}"><div><h4>{label}</h4>
<div class="distribution" aria-hidden="true">{''.join(bars)}</div>{''.join(rows)}
<p class="hint">The bar groups reservations by projected gain. Sale results use the original orders.</p>
</div>{replay}</div></section>"""


_STOP_FILL_STYLE = """
.stop-fill{margin:16px 0}
.stop-fill .mark-bars p+.line{margin-top:12px}
"""


def _stop_fill_panel(case, name, currency):
    if name not in ("original", "confirmed") or "stop_fill_review" not in case:
        return ""
    from .stop_fill_review import checked_stop_fill_review

    comparison = checked_stop_fill_review(case)[name]
    books = (comparison["standard"], comparison["intraday"])
    counts = [
        (title, " → ".join(f'{_count(book[key]):,}' for book in books))
        for title, key in (("Reservations", "reserved"), ("Completed sales", "completed"))
    ]
    counts.extend(
        (title, " → ".join(f'{_count(book["stop_counts"][key]):,}' for book in books))
        for title, key in (("Opened below stop", "gap"), ("Opened at stop", "at_open"), ("Intraday stops", "intraday"))
    )
    result = ('<p class="warning">Comparison incomplete. Counts cover each account’s observed history. '
              'Both accounts must settle before cash and drawdown changes are available.</p>')
    if comparison["complete"]:
        bridge = comparison["bridge"]
        direct, other = (_net(bridge[key]["net_change"]) for key in ("direct", "downstream"))
        net = _net(comparison["net_change"])
        if Fraction(direct) + Fraction(other) != Fraction(net):
            raise ValueError("Inconsistent stop fill changes")
        scale = max(abs(Fraction(direct)), abs(Fraction(other))) or 1
        change = _number(comparison["max_drawdown_change_pp"], signed=True, suffix=" pp")
        returns = _number(comparison["return_change_pp"], signed=True, suffix=" pp")
        result = f"""<div class="mark-bars">
<div class="line"><b>Net cash change · {escape(currency)}</b><b>{_lot_cash(net) if net else 'No change'}</b></div>
<p>Return change {returns} · Drawdown change {change}</p>
<div class="line"><span>Matched intraday stops · {bridge["direct"]["count"]:,}</span>
<b>{_lot_cash(direct)}</b></div>{_mark_axis(direct, scale)}
<p>Lower fills {bridge["affected"]:,} · Same price {bridge["zero_spread"]:,}</p>
<div class="line"><span>Other sales</span><b>{_lot_cash(other)}</b></div>{_mark_axis(other, scale)}
<p>Resized {bridge["resized"]:,} · Removed {bridge["removed"]["count"]:,} · Added {bridge["added"]["count"]:,}</p>
<p class="hint">Changes use the session low case minus standard. Zero is at the center.
A positive drawdown change means a deeper loss.</p></div>"""
    return f"""<section class="stop-fill"><div class="line"><h3>Intraday stop fills</h3>
<span class="pill">Historical sensitivity</span></div>
<p>When the price opens above the stop and then reaches it, the replay uses the session low.
An opening at or below the stop keeps its opening price. Both cases apply slippage afterward.
Daily bars cannot establish the actual fill.</p>
<div class="mark-grid"><div><b>Standard stop → Intraday low</b>{_facts(counts)}
<p class="hint">Matched stops use the same quantity. A lower fill can leave less cash for later reservations
and change other sales.</p></div>{result}</div></section>"""


_DATE_CONTROLS_STYLE = """
.date-controls{margin:16px 0}
.date-controls .mark-bars p+.line{margin-top:12px}
.date-controls .mark-grid+.mark-grid{border-top:1px solid #d8e2ee;margin-top:16px;padding-top:16px;
align-items:start}
.date-controls .distribution{margin:10px 0 6px}
.date-controls .line span{font-size:14px}
@media print{.date-controls .distribution{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _date_effects(effects, currency):
    if effects is None:
        return ('<p class="warning">Comparison incomplete. Cash changes require settled original, '
                'matched and confirmed accounts.</p>')
    dates, stocks, total = (_net(effects[key]) for key in ("dates", "within_dates", "total"))
    if Fraction(dates) + Fraction(stocks) != Fraction(total):
        raise ValueError("Date and stock effects do not reconcile")
    scale = max(abs(Fraction(dates)), abs(Fraction(stocks))) or 1
    return f"""<div class="mark-bars">
<div class="line"><b>Net change · {escape(currency)}</b><b>{_lot_cash(total)}</b></div>
<p>Confirmed minus original after costs</p>
<div class="line"><span>Skipping dates</span><b>{_lot_cash(dates)}</b></div>{_mark_axis(dates, scale)}
<div class="line"><span>Filtering stocks on kept dates</span><b>{_lot_cash(stocks)}</b></div>
{_mark_axis(stocks, scale)}
<p class="hint">Zero is at the center. Each account uses its own cash, so each change includes
the effect on later purchases.</p></div>"""


def _date_rotations(row):
    if row["status"] == "no_alternatives":
        return "<p>No distinct schedule resulted from shifting the dates.</p>"
    total = _count(row["alternatives"])
    settled = _count(row["settled"], total)
    if row["status"] == "unsettled":
        return (f"<p>Settled schedules · {settled:,} of {total:,}. The matched account and all "
                "alternative schedules must settle before comparing results.</p>")
    if row["status"] != "complete":
        return "<p>Shifted results unavailable. The replay needs all signal dates and the full window.</p>"
    groups = (("better", "allowed"), ("tied", "unavailable"), ("worse", "refused"))
    if not total or settled != total or sum(_count(row[key]) for key, _ in groups) != total:
        raise ValueError("Inconsistent shifted schedule counts")
    bars, labels = [], []
    for key, color in groups:
        bars.append(f'<i class="{color}" style="width:{100 * row[key] / total:.5f}%"></i>')
        labels.append(f'<span><i class="key {color}" aria-hidden="true"></i>{key.capitalize()} {row[key]:,}</span>')
    low, middle, high = (_lot_cash(_net(row[k])) for k in ("low_net", "median_net", "high_net"))
    cash = f"Net {middle}" if total == 1 else f"Low {low} · Median {middle} · High {high}"
    sales = f'{_count(row["min_sales"]):,}'
    if row["max_sales"] != row["min_sales"]:
        sales += f' to {_count(row["max_sales"]):,}'
    risk = _number(row["min_drawdown_pct"], suffix="%")
    if row["max_drawdown_pct"] != row["min_drawdown_pct"]:
        risk += " to " + _number(row["max_drawdown_pct"], suffix="%")
    return f"""<p>{total:,} alternative{'s' if total != 1 else ''} compared with the matched account’s net result</p>
<div class="distribution" aria-hidden="true">{''.join(bars)}</div>
<div class="line">{''.join(labels)}</div>
<p>{cash}</p><p>Sales {sales} · Drawdown {risk}</p>"""


def _date_controls_panel(case, name, currency):
    if name not in ("original", "confirmed") or "date_controls" not in case:
        return ""
    from .date_controls import checked_controls

    review = checked_controls(case)
    counts = _facts([(title, f'{_count(review[key + "_dates"]):,}') for key, title in (
        ("eligible", "Eligible dates"), ("kept", "Kept dates"), ("skipped", "Skipped dates"),
        ("mixed", "Mixed dates"), ("multiple", "Two or more confirmations"))])
    accounts = []
    for key, label in (("matched", "Matched dates"), ("multiple", "Two or more confirmations"),
                       ("strongest", "Strongest forecast per date · retrospective")):
        book = review[key]
        if book is None:
            continue
        result = "Incomplete"
        if book["complete"]:
            amount = _lot_cash(_net(book["net"]))
            drawdown = _number(book["max_drawdown_pct"], suffix="%")
            result = f"{amount} · Drawdown {drawdown}"
        sales = _count(book["completed"])
        unit = "sale" if sales == 1 else "sales"
        accounts.append(f'<p>{label} · {sales:,} {unit}<br><b>{result}</b></p>')
    return f"""<section class="date-controls"><div class="line"><h3>Dates and stock choices</h3>
<span class="pill">Historical comparison</span></div>
<p>Observed dates · {_count(review["observed_dates"]):,} of {_count(review["planned_dates"]):,} planned.
An eligible date has an original offer after notices. One confirmation keeps the date.
On mixed dates, only some eligible stocks pass.</p>
<div class="mark-grid"><div>{counts}</div>{_date_effects(review["effects"], currency)}</div>
<div class="mark-grid"><div><b>Original offers on selected dates · {escape(currency)}</b>
{''.join(accounts)}
<p class="hint">Matched dates use all original offers where at least one passes confirmation.
The second account requires at least two to pass. The forecast comparison keeps the same
quarterly count as matched, ranking dates by projected gain per unit of signal value.</p></div>
<div><b>Shifted schedules</b>{_date_rotations(review["rotations"])}
<p class="hint">Each shift moves the keep and skip decisions among eligible dates within each quarter.
The schedules can overlap and use information from later dates.</p></div></div></section>"""


def _panel(case, name, currency, benchmark, first, preview="", costs="", stress="", proposal=""):
    order, book = case["order_review"][name], case[name]
    if (order["reconciled"] is not True or order["completed"] != book["sales"]["completed"]
            or order["considered"] != book["considered"] or order["reserved"] != book["reserved"]
            or sum(order["cost_causes"].values()) != order["cost_hurdle"]):
        raise ValueError("Expected reconciled order counts")
    badge = '<span class="pill good">Complete</span>'
    warning = ""
    if not book["complete"]:
        halt = book["halt"]
        badge = '<span class="pill">Halted</span>' if halt else '<span class="pill">Pending</span>'
        reason = (f"Stopped on {halt['date']} · {_name(halt['reason'])}." if halt
                  else "The full account window has not settled.")
        warning = f'<p class="warning">{escape(reason)} Sale totals include only completed exits.</p>'
    heading = escape(_name(name) + " · " + _scenario(case))
    span = (f"Signal on {case['first_signal']}" if case["planned_dates"] == 1 else
            f"Signals {case['first_signal']} to {case['last_signal']} · {case['planned_dates']} planned dates")
    return f"""<article{'' if first else ' hidden'}>
<div class="line"><h2>{heading}</h2>{badge}</div><p>{escape(span)}</p>{warning}
<div class="grid">{_flow(order)}{_performance(case, book, benchmark)}</div>
{_account_calendar(book, currency)}
{_stop_fill_panel(case, name, currency)}{_date_controls_panel(case, name, currency)}
{proposal}
{_market_panel(case, name, currency)}
{preview}
{_slot_panel(case, currency)}{_slot_marks(case, currency)}{costs}{stress}
{_action_panel(case, currency)}
<div class="cards">{_orders(order, book)}{_costs(order)}{_sales(book['sales'], currency)}</div>
{_lot_panel(case, name, currency)}
</article>"""


def _select(field, options):
    items = "".join(f"<option>{escape(text)}</option>" for text in options)
    return f'<div><label for="{field}">{field.capitalize()}</label><select id="{field}">{items}</select></div>'


_DEPENDENCE_STYLE = """
.dependence{margin:22px 0}
.group{margin-top:22px;border-top:1px solid #d8e2ee;padding-top:19px}
.overlap{margin:12px 0;color:#354c69;font-size:14px}
.overlap .track{background:#dbe5ff;height:9px;margin:8px 0}
.overlap .track i{display:block;height:100%;background:#365ee6}
.comparisons{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin-top:14px}
.cost{background:#f4f7fc;border-radius:12px;padding:16px}
.cost h4{margin:0;font-size:17px}
.cost h5{margin:15px 0 3px;font-size:15px}
.cost b{color:#183e94}
.axis{position:relative;height:8px;margin:13px 6px;background:#d7e1f0;border-radius:3px}
.axis i,.axis b,.axis span{position:absolute}
.axis i{height:100%;min-width:2px;background:#007c70;border-radius:3px}
.axis b{width:12px;height:12px;margin:-2px 0 0 -6px;border:2px solid white;border-radius:50%;background:#153c94}
.axis span{height:16px;width:2px;background:#425978;margin:-4px 0 0 -1px}
.cost .facts dd{white-space:nowrap}
@media(max-width:700px){.comparisons{grid-template-columns:minmax(0,1fr)}.cost{padding:13px}}
"""


def _count(n, maximum=None):
    if type(n) is not int or n < 0 or maximum is not None and n > maximum:
        raise ValueError("Invalid dashboard count")
    return n


def _net(value):
    if type(value) is not str or len(value) > 602 or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError("Invalid omission amount")
    return Decimal(value)


def _signed(value):
    return f"{value:+,f}" if value else "0"


def _comparison(case, name):
    control = _net(case["control_net"])
    bounds = [control, Decimal(0)]
    ranges = []
    for key, label in (("issuers", "One issuer omitted"), ("quarters", "One signal quarter omitted")):
        item = case[key]
        n = _count(item["cases"])
        counts = [(title, _count(item[field], n)) for field, title in (
            ("positive_to_nonpositive", "Profit lost"), ("deeper_drawdown", "Deeper drawdown"),
            ("other_net_changed", "Other sales changed net P&L"))]
        if not n:
            if item["min_net"] is not None or item["max_net"] is not None:
                raise ValueError("Unexpected range without omissions")
            ranges.append((label, None, None, ""))
            continue
        low, high = _net(item["min_net"]), _net(item["max_net"])
        if low > high:
            raise ValueError("Reversed omission range")
        effects = _facts([(title, f"{count:,} of {n:,}") for title, count in counts])
        bounds.extend((low, high))
        ranges.append((label, low, high, effects))

    # Convert only bounded percentages to binary64. Cash and its sign remain exact.
    start, end = Fraction(min(bounds)), Fraction(max(bounds))

    def point(value):
        return float(100 * (Fraction(value) - start) / (end - start)) if start != end else 50.0

    blocks = []
    for label, low, high, effects in ranges:
        blocks.append(f"<h5>{label}</h5>")
        if low is None:
            blocks.append("<p>No omission cases</p>")
            continue
        blocks.append(f"""<p>Net range <b>{_signed(low)} to {_signed(high)}</b></p>
<div class="axis" aria-hidden="true"><i style="left:{point(low):.5f}%;right:{100-point(high):.5f}%"></i>
<span style="left:{point(0):.5f}%"></span><b style="left:{point(control):.5f}%"></b></div>{effects}""")
    return (f'<div class="cost"><h4>{_name(name)}</h4><p>Control net <b>{_signed(control)}</b></p>'
            + "".join(blocks) + "</div>")


def _dependence_group(group, complete):
    horizon, cohort = group["horizon"], group["cohort"]
    if horizon not in ("swing", "positional") or cohort not in ("all", "earlier", "later"):
        raise ValueError("Invalid dependence group")
    overlap = group["overlap"]
    scenarios = _count(overlap["scenarios"])
    outcomes = overlap["completed"]
    total = _count(outcomes["appearances"])
    distinct = _count(outcomes["distinct_signal_issuer"], total)
    if (type(overlap["complete"]) is not bool or complete and not overlap["complete"]
            or not scenarios or total > scenarios * distinct):
        raise ValueError("Invalid dependence coverage")
    description = (f"{total:,}" if total else "No") + " completed appearance" + ("" if total == 1 else "s")
    scope = " · Partial history" if not overlap["complete"] else ""
    bar = ""
    if total:
        pairs = "pair" if distinct == 1 else "pairs"
        repeats = "repeat" if total - distinct == 1 else "repeats"
        bar = f"""<div class="overlap"><div class="track" aria-hidden="true">
<i style="width:{100*distinct/total:.5f}%"></i></div>
<div class="line"><b>{distinct:,} distinct issuer and signal date {pairs}</b>
<span>{total-distinct:,} {repeats}</span></div>
</div>"""
    cards = ""
    if complete:
        cases = "".join(_comparison(group[key], key) for key in ("normal", "doubled"))
        cards = f'<div class="comparisons">{cases}</div>'
    return f"""<div class="group"><h3>{_name(horizon)} · {_name(cohort)}</h3>
<p>{description} across {scenarios:,} scenarios{scope}</p>{bar}{cards}</div>"""


def _dependence(data, currency):
    if data["status"] not in ("complete", "incomplete") or not data["groups"]:
        raise ValueError("Invalid dependence review")
    complete = data["status"] == "complete"
    controls = _count(data["controls_verified"])
    replays = _count(data["omission_accounts"])
    groups = "".join(_dependence_group(g, complete) for g in data["groups"])
    note = f"""<p>Each replay omits one issuer or one quarter of new signals before sizing. It keeps earlier
positions and uses standard stops and the first review when notices are supplied.
Profit lost counts replays where a profitable control fell to zero or below.
Other sales can change the net result when cash or portfolio limits change.</p>
<p class="hint">Net profit or loss in {escape(currency)}. The bar shows the range, the dot marks the control
and the vertical line marks zero. Each cost panel uses its own scale.</p>""" if complete else (
        '<p class="warning">Incomplete review. All omission results are withheld.</p>')
    return f"""<section class="dependence"><div class="line"><h2>Account dependence</h2>
<small>{controls:,} control{'' if controls == 1 else 's'} checked ·
{replays:,} omission replay{'' if replays == 1 else 's'}</small></div>
<p>This comparison always uses the spaced account in rank order, regardless of the selections above.
An issuer on one signal date can appear in several scenarios. Repeats add no independent observations.</p>
{note}{groups}</section>"""


_STOP_STYLE = """
.stops{margin:22px 0}
.stop-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin:15px 0}
.stop-card{background:#f4f7fc;border-radius:12px;padding:16px}
.stop-card .track{background:#d8e2ee;height:7px;margin:8px 0 14px}
.stop-card .track i{display:block;height:100%;background:#375ee6}
.stop-card table{border-collapse:collapse;width:100%;text-align:right;font-size:14px}
.stop-card th,.stop-card td{padding:7px 4px;border-bottom:1px solid #d8e2ee}
.stop-card th{font-size:13px;color:#354c69}
.stop-card th:first-child{text-align:left}
.stop-card th span{display:block;font-size:12px;font-weight:400}
.stop-card td:last-child{font-weight:650;color:#183e94}
@media(max-width:930px){.stop-grid{grid-template-columns:minmax(0,1fr)}}
@media(max-width:480px){.stop-card{padding:12px 8px}.stop-card th,.stop-card td{font-size:12px;padding:6px 2px}}
"""


def _stop_error(value, paired):
    if value is None and not paired:
        return "—"
    if not paired or type(value) not in (int, float) or not isfinite(value) or value < 0:
        raise ValueError("Invalid paired mean squared error")
    # Fractional returns become percentage points before squaring.
    return _number(value * 10_000)


def _stop_card(horizon, sample):
    total = _count(sample["all"]["completed"])
    active = _count(sample["active"]["completed"], total)
    if active != _count(sample["all"]["adjusted"], total) or _count(sample["active"]["adjusted"]) != active:
        raise ValueError("Different counts of active forecasts")
    title = _name(horizon)
    n = f"{total:,} paired sale{'' if total == 1 else 's'}" if total else "No paired sales"
    bar = (f'<div class="track" aria-hidden="true"><i style="width:{100*active/total:.5f}%"></i></div>'
           if total else "")
    rows = []
    for key, label in (("all", "All forecasts"), ("annual_positive", "Annual positive"),
                       ("joint_positive", "Joint positive"), ("active", "Active only")):
        group = sample[key]
        limit = sample["annual_positive"]["completed"] if key == "joint_positive" else total
        size = _count(group["completed"], limit)
        _count(group["adjusted"], min(size, active))
        errors = "".join(f'<td>{_stop_error(group[name]["mse"], size)}</td>'
                         for name in ("original", "percentage", "corrected"))
        pairs = f"{size:,} pair{'' if size == 1 else 's'}"
        rows.append(f'<tr><th scope="row">{label}<span>{pairs}</span></th>{errors}</tr>')
    return f"""<div class="stop-card"><h3>{title}</h3>
<p>{n} · <b>{active:,} active</b></p>{bar}
<table><caption class="sr">{title} · Mean squared error in squared percentage points</caption>
<thead><tr><th scope="col">Group</th><th scope="col">Original</th><th scope="col">Percentage</th>
<th scope="col">Stop distance</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>"""


def _swing_checks(review, count):
    passed, failed, unknown = (_count(review[key], count) for key in ("passed", "failed", "unknown"))
    status, label = (("failed", "Failed") if failed else ("insufficient_evidence", "Insufficient evidence")
                     if unknown else ("met_in_sample", "Met in sample"))
    checks = tuple(review["checks"].values())
    if (review["status"] != status or review["horizon"] != "swing" or len(checks) != count
            or (passed, failed, unknown) != tuple(sum(item is flag for item in checks)
                                                 for flag in (True, False, None))):
        raise ValueError("Inconsistent historical review checks")
    return label, f"<b>{count} historical swing checks</b> · {passed} passed · {failed} failed · {unknown} unknown."


def _stop_comparison(report):
    label, summary = _swing_checks(report["stop_review"], 16)
    samples = {k: report[k]["stop_correction"]["comparison"]["overall"]["normal"] for k in ("swing", "positional")}
    cards = "".join(_stop_card(name, sample) for name, sample in samples.items())
    note = ""
    if any(not sample["active"]["completed"] for sample in samples.values()):
        note = """<p class="warning">Without active pairs, the effect of the correction cannot be measured.
The forecasts stay unchanged during the warmup year and until training covers at least 300 sales
across 120 signal dates.</p>"""
    return f"""<section class="stops"><div class="line"><h2>Stop distance correction</h2>
<span class="pill">{label}</span></div>
<p>{summary}
These forecast and account checks do not measure accuracy or establish future performance.</p>
<p><b>Normal costs · All dates.</b> Each row compares gross return forecasts on the same completed sales,
independent of the account selected above. Percentage applies the correction directly. Stop distance
scales it by the original distance to the stop.</p>
<p>Lower mean squared error is better. Values use squared percentage points. A dash means no paired sales.</p>
<div class="stop-grid">{cards}</div>{note}
<p class="hint">The bar shows the share of paired sales with an active correction.
The groups overlap. Annual positive uses the original annual decision. Joint positive also requires
the spaced model to agree. Rounded errors do not decide the checks.</p></section>"""


def _brier(value, total):
    if value is None and not total:
        return "—"
    if not total or type(value) not in (int, float) or not 0 <= value <= 1:
        raise ValueError("Invalid paired Brier score")
    return f"{value:.3g}" if 0 < value < .0001 else f"{value:.4f}"


def _probability_card(name, study, candidate):
    sample = study["comparison"]["overall"]["normal"]["all"]
    total = _count(sample["completed"])
    adjusted = _count(sample["adjusted"], total)
    training = study["training"]
    sales = _count(training["released_sales"])
    dates = _count(training["released_dates"], sales)
    effective = training["effective_dates"] if candidate == "recent" else None
    first = training["first_adjusted"]
    if (bool(sales) != bool(dates)
            or effective is not None and (type(effective) not in (float, int) or not 1 <= effective <= dates)
            or first is not None and (sales < 300 or dates < 120)
            or adjusted and not first or first is not None and str(date.fromisoformat(first)) != first):
        raise ValueError("Inconsistent probability training summary")
    title = _name(name)
    size = f"{total:,} paired sale{'' if total == 1 else 's'}" if total else "No paired sales"
    support = f"{sales:,} sales across {dates:,} dates" if dates else "No released training sales"
    if dates and candidate == "recent":
        support += f" · {_number(effective)} effective dates"
    rows = []
    for key, label in (("profit", "Net profit"), ("sale_rise", "Sale rise")):
        errors = [sample["models"][model][key]["brier"] for model in ("spaced", candidate)]
        if not adjusted and errors[0] != errors[1]:
            raise ValueError("Unadjusted forecasts must have matching errors")
        cells = "".join(f"<td>{_brier(value, total)}</td>" for value in errors)
        rows.append(f'<tr><th scope="row">{label}</th>{cells}</tr>')
    note = "" if adjusted else "<p>No adjusted sales. The unchanged forecasts give no evidence of an effect.</p>"
    return f"""<div class="stop-card"><h3>{title}</h3><p>{size} · <b>{adjusted:,} adjusted</b></p>
<table><caption class="sr">{title} · Brier scores for paired sales</caption>
<thead><tr><th scope="col">Outcome</th><th scope="col">Spaced</th><th scope="col">{_name(candidate)}</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>{note}
<p>Latest training · {support}</p><p>First adjustment · {first or 'None yet'}</p></div>"""


def _recency_comparison(report):
    label, summary = _swing_checks(report["recency_review"], 12)
    cards = "".join(_probability_card(name, report[name]["recency"], "recent") for name in ("swing", "positional"))
    return f"""<section class="stops"><div class="line"><h2>Recency weighting</h2>
<span class="pill">{label}</span></div>
<p>{summary} These historical checks do not measure accuracy.</p>
<p><b>Normal costs · All dates.</b> Both models use the same paired sales regardless of the account above.
Spaced weights training dates equally. Recent halves their relative weight every 365 days.
Lower Brier scores mean smaller probability errors. A dash means no paired sales.</p>
<div class="stop-grid">{cards}</div>
<p class="hint">Effective dates describe the concentration of training weights. They cannot establish
how many independent observations the study contains.</p></section>"""


_BREADTH_STYLE = """
.gaps{margin:17px 0 20px;border-top:1px solid #d8e2ee;padding-top:16px}
.gaps ol{margin:10px 0 0;list-style:none;padding:0;color:#354c69;font-size:14px}
.gaps li{display:grid;grid-template-columns:102px 140px minmax(0,1fr) 96px 184px;
align-items:center;gap:12px;padding:8px;border-top:1px solid #e5ebf3}
.gaps li:first-child{background:#eef4fe;border-radius:8px;border:0}
.gaps b,.gaps li span:last-child{text-align:right}
.gaps b{color:#14253e}
.gap-bar{position:relative;background:#dce6f4;display:block;height:11px;border-radius:4px}
.gap-bar:after{content:"";position:absolute;left:50%;height:19px;top:-4px;border-left:1px solid #354c69}
.gap-bar i{position:absolute;height:100%;min-width:1px}
.gap-left{right:50%;background:#964b93;border-radius:4px 0 0 4px}
.gap-right{left:50%;background:#007c70;border-radius:0 4px 4px 0}
@media(max-width:800px){.gaps li{grid-template-columns:minmax(100px,1fr) minmax(0,1.3fr);gap:5px 10px;padding:10px 6px}
.gaps li span:last-child{grid-area:2/2}.gaps li span:nth-child(2){grid-area:2/1}
.gaps li span:nth-child(2),.gaps li span:last-child{font-size:12px}.gap-bar{grid-area:3/1/4/3;margin:6px 0}}
@media print{.gap-bar{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _breadth_chart(history):
    total = _count(history["signal_dates"])
    rows = history["details"]
    if type(rows) is not list or len(rows) + _count(history["omitted"], total) != total:
        raise ValueError("Inconsistent breadth history length")
    if not rows:
        message = (f"{total:,} signal date{'' if total == 1 else 's'} omitted from this report"
                   if total else "No signal dates")
        return f'<p class="warning">{message}. No breadth observations to plot.</p>'
    previous = None
    for row in rows:
        signal, prior = row["signal_date"], row["as_of"]
        if (any(str(date.fromisoformat(day)) != day for day in (signal, prior))
                or prior >= signal or previous is not None and prior < previous):
            raise ValueError("Invalid breadth observation sequence")
        previous = signal
        measured = _count(row["measured"], _count(row["population"]))
        delta = _count(row["above_sma50"], measured) - _count(row["above_sma200"], measured)
        if (not measured or type(row["gap_pp"]) is not float or type(row["feature"]) is not float
                or row["gap_pp"] != 100 * delta / measured or row["feature"] != min(4, max(-4, 10 * delta / measured))):
            raise ValueError("Inconsistent breadth gap or sample")

    recent = rows[-6:]
    bound = 5 * max(1, ceil(max(abs(r["gap_pp"]) for r in recent) / 5))
    bars = []
    for row in reversed(recent):
        gap = row["gap_pp"]
        side = "right" if gap > 0 else "left"
        bar = f'<i class="gap-{side}" style="width:{50 * abs(gap) / bound:.5f}%"></i>' if gap else ""
        bars.append(f"""<li><strong><span class="sr">Signal </span>{row['signal_date']}</strong>
<span>Close {row['as_of']}</span><span class="gap-bar" aria-hidden="true">{bar}</span>
<b>{_number(gap, suffix=' pp', signed=True)}</b><span>{row['measured']:,} of {row['population']:,} measured</span></li>""")
    return f"""<div class="gaps"><div class="line"><h3>Latest {len(recent)} of {total:,} signal date{'' if total == 1 else 's'}</h3>
<p>Raw gap · −{bound} to +{bound} percentage points</p></div>
<ol aria-label="Breadth at the previous close">{''.join(bars)}</ol>
<p class="hint">Zero is at the center. A bar to the right means more stocks cleared the shorter average.
The model divides the gap by ten and limits the result to ±4.</p></div>"""


def _breadth_comparison(report):
    label, summary = _swing_checks(report["breadth_review"], 12)
    studies = {name: report[name]["breadth_gap"] for name in ("swing", "positional")}
    cards = "".join(_probability_card(name, study, "breadth") for name, study in studies.items())
    note = ""
    if any(study["training"]["first_adjusted"] is None for study in studies.values()):
        note = """<p class="warning">At least one horizon has no adjustment yet. Adjustments can start after
the warmup year once training covers at least 300 sales across 120 dates.</p>"""
    return f"""<section class="stops"><div class="line"><h2>Prior-session breadth gap</h2>
<span class="pill">{label}</span></div>
<p>{summary} These historical checks do not measure accuracy.</p>
<p>At the previous close, subtract the share of stocks above their 200-session average from the share
above their 50-session average. Both shares use the same stocks.</p>
{_breadth_chart(report['breadth_history'])}
<p><b>Normal costs · All dates.</b> Breadth adds this gap to the Spaced model. Each comparison uses the same
paired sales regardless of the account selected above. Lower Brier scores mean smaller probability errors.
A dash means no paired sales.</p><div class="stop-grid">{cards}</div>{note}</section>"""


_ISSUER_STYLE = """
.issuer-chart{margin:18px 0}
.issuer-chart .grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,330px),1fr));margin-bottom:0}
.issuer-chart .grid>div{padding:16px;background:#f1f5fc;border-radius:13px}
.issuer-chart h3{margin:0 0 12px}
.issuer-chart .line b{color:#173d97}
.issuer-chart .hint{margin:0 0 15px}
.issuer-chart .hint:last-child{margin-bottom:0}
.issuer-scale{position:relative;background:#dce6f2;height:8px;border-radius:6px;margin:14px 7px 10px}
.issuer-scale::before{content:"";position:absolute;top:-5px;left:50%;height:18px;border-left:1px solid #415474}
.issuer-range,.issuer-dot{position:absolute;border-radius:9px}
.issuer-range{top:1px;height:6px;min-width:2px;background:#5279bd}
.issuer-dot{top:50%;width:16px;height:16px;transform:translate(-50%,-50%);background:#122c54;border:2px solid white}
@media print{.issuer-scale{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _issuer_row(label, sample):
    score = sample["original"]["normal"]["all"]["profit_forecast"]
    n = _count(score["scored"])
    missing = _count(score["unresolved_predictions"])
    margin = _count(score["correct"], n) - _count(score["always_negative_correct"], n)
    point = score["paired_advantage_pp"]
    bounds = score["paired_advantage_bounds_pp"]
    if (n + missing != _count(score["predictions"]) or (point is None) != (n == 0)
            or (bounds is None) != (n + missing == 0)):
        raise ValueError("Inconsistent profit prediction counts")
    marks, measured, interval = "", "Unmeasured", "No predictions"
    if bounds is not None:
        if not isinstance(bounds, list) or len(bounds) != 2 or any(
                type(v) not in (float, int) or not -100 <= v <= 100 for v in bounds):
            raise ValueError("Invalid paired accuracy bounds")
        low, high = bounds
        if low > high:
            raise ValueError("Reversed paired accuracy bounds")
        interval = _number(low, signed=True) + " to " + _number(high, signed=True, suffix=" pp")
        marks = f'<i class="issuer-range" style="left:{50 + low/2:.5f}%;width:{(high-low)/2:.5f}%"></i>'
    if point is not None:
        if type(point) not in (float, int) or not low <= point <= high or point != 100 * margin / n:
            raise ValueError("Inconsistent paired accuracy difference")
        measured = _number(point, signed=True, suffix=" pp")
        marks += f'<i class="issuer-dot" style="left:{50 + point/2:.5f}%"></i>'
    return f"""<div class="line"><strong>{escape(label)}</strong><b>{measured}</b></div>
<div class="issuer-scale" aria-hidden="true">{marks}</div>
<p class="hint">{n:,} scored · {missing:,} unresolved · {interval}</p>"""


def _issuer_chart(report):
    cards = []
    for name, length in (("swing", 15), ("positional", 90)):
        section = report[name]
        if type(section["horizon_sessions"]) is not int or section["horizon_sessions"] != length:
            raise ValueError("Expected the original replay horizon")
        full = _issuer_row("All offers", section)
        first = _issuer_row("First per issuer", section["first_per_issuer"])
        cards.append(f"<div><h3>{_name(name)}</h3>{full}{first}</div>")
    return f"""<section class="issuer-chart"><div class="line"><h2>Do repeat offers change the result?</h2>
<span class="pill">Normal costs · Original evidence</span></div>
<p>Profit forecast accuracy minus the accuracy of always predicting no net gain, in percentage points (pp).
Each offer uses its own budget. These results cover all dates across the original top three.</p>
<p>First per issuer skips repeat offers through the scheduled end, even if the first purchase never filled.</p>
<div class="grid">{''.join(cards)}</div>
<p class="hint">Each scale runs from −100 to +100 pp. A dot right of center favors the forecast.
The blue line shows possible differences if unresolved predictions settle or remain unscored.
Only completed sales with forecasts contribute to the dot.</p></section>"""


_CAPTURE_STYLE = """
.capture-chart{margin:18px 0}
.capture-chart .grid{grid-template-columns:repeat(2,minmax(0,1fr));margin-bottom:0}
.capture-chart .grid>div{background:#f1f5fc;border-radius:13px;padding:16px}
.capture-chart .line small{letter-spacing:.04em}
.capture-chart .capture-arm{margin:14px 0}
.capture-chart .capture-arm b{color:#173d97}
.capture-chart .capture-arm+.capture-arm b{color:#006257}
.capture-chart .capture-bar{margin:5px 0;background:#d7e1ef;border-radius:5px;height:10px;overflow:hidden}
.capture-chart .capture-bar i{display:block;height:100%;background:#375ee6}
.capture-chart .capture-arm+.capture-arm i{background:#007c70}
.capture-chart .capture-arm p{margin:0;font-size:13px}
.capture-chart .changes{border-top:1px solid #cdd9ea;padding-top:10px;font-size:14px}
@media(max-width:720px){.capture-chart .grid{grid-template-columns:minmax(0,1fr)}}
@media print{.capture-chart .grid>div{break-inside:avoid;print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _capture_arm(label, row, winners, passed):
    captured = _count(row["captured"], winners)
    missed = _count(row["missed"], winners)
    rate = row["capture_pct"]
    if (captured != passed or captured + missed != winners
            or (rate is None) != (winners == 0)
            or winners and (type(rate) not in (int, float) or rate != 100 * captured / winners)):
        raise ValueError("Inconsistent winner capture")
    bar = ""
    if winners:
        bar = (f'<div class="capture-bar" aria-hidden="true"><i style="width:{rate:.5f}%"></i></div>'
               f'<p>{captured:,} captured · {missed:,} missed</p>')
    return f"""<div class="capture-arm"><div class="line"><strong>{label}</strong>
<b>{_number(rate, suffix="%")}</b></div>{bar}</div>"""


def _capture_card(name, cost, sample):
    winners = _count(sample["eligible_wins"])
    pending = _count(sample["unresolved"])
    decisions = sample["by_decision"]
    # Only offers that passed the annual model enter either confirmation test.
    groups = ("retained", "removed", "added", "both_vetoed")
    wins = {k: _count(decisions[k]["wins"], _count(decisions[k]["completed"])) for k in groups}
    if winners != sum(wins.values()) or pending != sum(_count(decisions[k]["unresolved"]) for k in groups):
        raise ValueError("Inconsistent winner totals")
    refit = _capture_arm("Refit", sample["refit"], winners, wins["retained"] + wins["removed"])
    feedback = _capture_arm("Feedback", sample["feedback"], winners, wins["retained"] + wins["added"])
    count = "No settled winners" if not winners else "1 winner" if winners == 1 else f"{winners:,} winners"
    changes = (f'<div class="line changes"><strong>Winners after feedback</strong>'
               f'<span>{wins["added"]:,} added · {wins["removed"]:,} removed</span></div>') if winners else ""
    return f"""<div><div class="line"><h3>{_name(name)}</h3><small>{_name(cost)}</small></div>
<p>{count} · {pending:,} unresolved</p>{refit}{feedback}{changes}</div>"""


def _capture_chart(report):
    cards = []
    for name in ("swing", "positional"):
        comparison = report[name]["positive_feedback"]["comparison"]
        for cost in ("normal", "doubled"):
            cards.append(_capture_card(name, cost, comparison[cost]["winner_capture"]))
    return f"""<section class="capture-chart"><div class="line"><h2>Which profitable offers passed?</h2>
<span class="pill">All signal dates</span></div>
<p>Each bar shows the share of winners that passed a second check. A winner is an offer the annual model
accepted whose simulated sale earned a positive return after costs.</p>
<div class="grid">{''.join(cards)}</div>
<p class="hint">Added and removed winners compare feedback with the refit. Unresolved sales stay out
of the percentages. Each offer uses its own budget, separate from the selected funded account.</p></section>"""


_PROFIT_STYLE = """
.profit-chart{margin:18px 0}
.profit-chart .grid{grid-template-columns:repeat(2,minmax(0,1fr));margin-bottom:0}
.profit-chart .grid>div{background:#f1f5fc;border-radius:13px;padding:16px}
.profit-chart .profit-arm{margin-top:16px}
.profit-chart .profit-arm p{margin:0;font-size:13px}
.profit-chart .profit-arm p.line{margin-bottom:3px}
.profit-chart .profit-arm .loss{color:#a13724}
.profit-chart .profit-arm .gain{color:#006257}
.profit-chart .profit-bar{height:10px;margin:5px 0;border-radius:5px;background:#d7e1ef;overflow:hidden}
.profit-chart .profit-bar i{display:block;height:100%;background:#506784}
.profit-chart .book i{background:#375ee6}
.profit-chart .learned i{background:#007c70}
@media(max-width:720px){.profit-chart .grid{grid-template-columns:minmax(0,1fr)}}
@media print{.profit-chart .grid>div{break-inside:avoid;print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _profit_arm(sample, name):
    policies, n = sample["policies"], sample["paired"]
    row = policies[name]
    wins = _count(row["wins"], n)
    losses = _count(row["losses"], n - wins)
    early = _count(row["early_sales"], sample["reviewed_pairs"])
    rate = 100 * wins / n if n else None
    change = row["equal_date_return"]
    if (n and type(change) not in (int, float)) or (not n and change is not None):
        raise ValueError("Inconsistent swing exit return")
    if (_count(row["completed"]) != n or _count(row["breakeven"]) != n - wins - losses
            or row["win_rate_pct"] != rate or isinstance(row["win_rate_pct"], bool)
            or name == "hold" and early or name == "learned" and early > min(
                policies["book"]["early_sales"], sample["scored"])):
        raise ValueError("Inconsistent exit totals")
    detail = ""
    if name != "hold":
        effects = sample["effects"][name]
        avoided = _count(effects["avoided_losses"], min(policies["hold"]["losses"], n - losses))
        missed = _count(effects["missed_gains"], min(policies["hold"]["wins"], n - wins))
        if (avoided + missed > sample["reviewed_pairs"] or name == "learned" and
                any(effects[k] > sample["effects"]["book"][k] for k in ("avoided_losses", "missed_gains"))):
            raise ValueError("Inconsistent exit effects")
        detail = (f"<p>{early:,} early exit{'s' if early != 1 else ''} · "
                  f"{avoided:,} {'loss' if avoided == 1 else 'losses'} avoided · "
                  f"{missed:,} gain{'s' if missed != 1 else ''} missed</p>")
    if not n:
        return ""
    tone = "gain" if change > 0 else "loss" if change < 0 else "flat"
    mean = _number(change * 100, suffix="%", signed=True)
    return f"""<div class="profit-arm {name}"><div class="line"><strong>{_name(name)}</strong>
<span>{wins:,} win{'s' if wins != 1 else ''} · <b>{_number(rate, suffix="%")}</b></span></div>
<div class="profit-bar" aria-hidden="true"><i style="width:{rate:.5f}%"></i></div>
<p class="line">Mean return per signal date <b class="{tone}">{mean}</b></p>{detail}</div>"""


def _profit_card(cost, sample):
    n = _count(sample["paired"])
    reviewed = _count(sample["reviewed_pairs"], n)
    scored = _count(sample["scored"], reviewed)
    pending = _count(sample["unresolved_reviewed"])
    statuses = sample["statuses"]
    if (_count(statuses["reviewed"]) != reviewed + pending or _count(statuses["no_review"]) != n - reviewed):
        raise ValueError("Inconsistent swing exit pairs")
    arms = "".join(_profit_arm(sample, k) for k in ("hold", "book", "learned"))
    count = "No completed pairs" if not n else "1 completed pair" if n == 1 else f"{n:,} completed pairs"
    support = ""
    if n:
        support = (f"<p>Model scored {scored:,} of {reviewed:,} reviewed pair{'s' if reviewed != 1 else ''}.</p>"
                   if scored else "<p>No scored forecasts. Learned kept Hold for every completed pair.</p>")
    return f"""<div><h3>{_name(cost)}</h3><p>{count} · {pending:,} unresolved after review</p>
{arms}{support}</div>"""


def _profit_chart(review):
    costs = review["costs"]
    cards = "".join(_profit_card(k, costs[k]["comparison"]["all"]["annual_positive"])
                    for k in ("normal", "doubled"))
    return f"""<section class="profit-chart"><div class="line"><h2>Swing exits</h2>
<span class="pill">All signal dates</span></div>
<p>Bars show how often offers accepted by the original annual model earned a profit after costs.
Only completed pairs count. This isolated simulation can include training years and uses a separate
budget for each offer, independent of the funded account.</p>
<div class="grid">{cards}</div>
<p class="hint">Hold keeps the original exit rules. Book tries the next executable opening after the first
profitable close. A gap can erase the gain. Learned uses Hold unless the model predicts that Book will do better.
Early exits, losses avoided and gains missed compare each rule with Hold.</p></section>"""


_RELEASE_STYLE = """
.release-chart{margin:18px 0}
.release-chart .grid{grid-template-columns:repeat(2,minmax(0,1fr));margin-bottom:0}
.release-chart .grid>div{background:#f1f5fc;border-radius:13px;padding:16px}
.release-chart .release-bar{display:flex;height:14px;border-radius:7px;overflow:hidden;margin-top:14px}
.release-chart .released{background:#007c70}
.release-chart .withheld{background:#cf7000}
.release-chart .later{background:#375ee6}
.release-chart .row{padding-top:12px}
.release-chart .row+.row{border-top:1px solid #cdd9ea;margin-top:12px}
.release-chart .row p{margin:3px 0 0;font-size:13px}
@media(max-width:720px){.release-chart .grid{grid-template-columns:minmax(0,1fr)}}
@media print{.release-chart .grid>div{break-inside:avoid;print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _release_card(name, horizon):
    groups = ("released", "withheld", "later")
    sizes = {k: _count(horizon[k]["all"]["reservations"]) for k in groups}
    total = sum(sizes.values())
    rows = []
    for key, n in sizes.items():
        full, subset = horizon[key]["all"], horizon[key]["first_per_issuer"]
        first = _count(subset["reservations"], n)
        fields = ("mature", "pending", "outside_calendar")
        mature, pending, outside = counts = [_count(full[k], n) for k in fields]
        if sum(counts) != n or sum(_count(subset[k], full[k]) for k in fields) != first:
            raise ValueError("Inconsistent forecast window counts")
        rows.append(f"""<div class="row"><div class="line">
<strong><i class="key {key}" aria-hidden="true"></i>{key.capitalize()}</strong><b>{n:,}</b></div>
<p>{mature:,} mature · {pending:,} pending · {outside:,} outside calendar</p>
<p>{first:,} first per issuer</p></div>""")
    title = f"<h3>{_name(name)}</h3>"
    if not total:
        return f"<div>{title}<p>No forecast offers</p></div>"
    bars = "".join(f'<i class="{key}" style="width:{100 * n / total:.5f}%"></i>' for key, n in sizes.items())
    return f"""<div><div class="line">{title}<b>{total:,} offer{'s' if total != 1 else ''}</b></div>
<div class="release-bar" aria-hidden="true">{bars}</div>{''.join(rows)}</div>"""


def _release_chart(review):
    before, through = review["before"], review["through"]
    if (date.fromisoformat(before).isoformat() != before or date.fromisoformat(through).isoformat() != through
            or through >= before):
        raise ValueError("Expected a session strictly before the review boundary")
    cards = "".join(_release_card(k, review[k]) for k in ("swing", "positional"))
    return f"""<section class="release-chart"><div class="line"><h2>Forecast windows</h2>
<span class="pill">Through {through}</span></div>
<p>Bars count forecast offers. Only full windows ending before {before} enter earlier grades.
Withheld offers stay out even if a sale happened early. Later signals form a separate group.</p>
<div class="grid">{cards}</div>
<p class="hint">First per issuer counts a subset of each group. The other panels still show
the original funded accounts.</p></section>"""


_CASH_STYLE = """
.participation-cash{margin:18px 0}
.participation-cash .stop-card{min-width:0}
.participation-cash td b{display:block;color:#95401d;font-size:12px}
.participation-cash td b.improved{color:#006257}
.cash-bars{display:grid;gap:2px;margin:4px 0}
.cash-bars i{height:4px;background:#77889f;border-radius:3px}
.cash-bars i+i{background:#375ee6}
@media screen and (max-width:560px){
.participation-cash thead{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
.participation-cash tbody,.participation-cash table{display:block}
.participation-cash tr{display:grid;grid-template-columns:1fr 1fr 1.12fr;align-items:start;
border-bottom:1px solid #c4d4e8;padding:8px 0}
.participation-cash th[scope="row"]{grid-column:1/-1;border:0;padding-bottom:3px}
.participation-cash .stop-card th span{display:inline;margin-left:7px}
.participation-cash .stop-card td{border:0;min-width:0;text-align:left;font-size:12px}
.participation-cash td::before{display:block;font-size:11px;color:#425978;font-weight:600;margin-bottom:4px}
.participation-cash td:nth-child(2)::before{content:"Date RMSE"}
.participation-cash td:nth-child(3)::before{content:"Cash / date"}
.participation-cash td:nth-child(4)::before{content:"Checks"}
.participation-cash .cash-bars{margin-right:10px}}
@media print{.cash-bars{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


_CASH_ORDER_STYLE = """
.cash-order{border-top:1px solid #d8e2ee;padding-top:16px;margin-top:18px}
.cash-order h4,.cash-order h5{margin:0;font-size:16px}
.cash-order h5{font-size:14px;color:#153567}
.cash-order .period{background:white;border-radius:10px;padding:12px;margin-top:10px;font-size:14px}
.cash-order .period p{font-size:13px;margin:4px 0 0}
.cash-order .model{display:grid;grid-template-columns:min(41%,108px) 1fr auto;gap:7px;
align-items:center;margin-top:10px}
.cash-order .track{position:relative;margin:0;height:9px}
.cash-order .track:after{content:"";position:absolute;inset:0 auto 0 50%;border-left:2px solid #14253e;
box-shadow:-1px 0 white}
.cash-order .direct i{background:#637692}
.cash-order .change{border-top:1px solid #d8e2ee;margin-top:10px;padding-top:7px;font-size:13px}
.cash-order summary{cursor:pointer;color:#214aab;font-weight:650;margin-top:10px}
.cash-order summary:focus-visible{outline:3px solid #375ee6;outline-offset:2px}
.cash-order h6{margin:10px 0 0;font-size:14px}
.cash-order .choice-costs{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));
gap:12px;margin-top:8px;overflow-wrap:anywhere}
.cash-order .choice-costs .facts{margin:6px 0 0}
.cash-order .choice-costs .facts div{font-size:13px;padding:3px 0;flex-wrap:wrap;gap:2px 8px}
@media print{.cash-order .period{break-inside:avoid;print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _cash_order_scores(row, *, difference=False):
    def display(value):
        if value is None:
            return "Unavailable"
        if 0 < abs(value) < .0005:
            return f"{value:+.2g}" if difference else f"{value:.2g}"
        return f"{value:+.3f}" if difference and value else f"{value:.3f}"

    limits = row["bounds"]
    possible = "Unavailable"
    if limits:
        possible = display(limits[0]) if limits[0] == limits[1] else " to ".join(map(display, limits))
    return display(row["within_date_auc"]), possible


def _cash_errors(common, challenger, label):
    output = []
    for cost, title in (("normal", "Normal costs"), ("doubled", "Doubled costs")):
        row = common[cost]
        output.append(f"""<p><b>{title}</b> · {row["scored"]:,}/{row["positive_quantity"]:,} orders scored
<br>Dates with multiple scores {row["multi_order_dates"]:,} of {row["scored_dates"]:,}
<br>Missing forecasts {row["missing_forecast"]:,} · Missing outcomes {row["missing_outcome"]:,}</p>""")
        if row["scored"]:
            for name, key in (("Direct", "direct"), (label, challenger)):
                output.append(f"""<b>{name}</b>""")
                output.append(_facts([(title, _number(row[metric][key])) for title, metric in
                                      (("Total", "date_rmse"), ("Daily average", "level_rmse"),
                                       ("Within date", "within_date_rmse"))]))
            if not row["multi_order_dates"]:
                output.append("<p>No same-day comparison. A single order contributes zero within its date.</p>")
    return f"""<details><summary>Cash forecast errors</summary>
<p>Root mean squared error on the pool sized at both costs. A lower daily average error can hide
worse differences between stocks. Add the squared components to get the squared total.
Each date with a known forecast and outcome gets equal weight.</p>{''.join(output)}</details>"""


def _first_choice_cost(row, title, challenger, label):
    support = f"""<b>{title}</b><p>Scored {row["scored"]:,} of {row["dates"]:,}
<br>Completed {row["completed"]:,} · Unfilled {row["unfilled"]:,} · Unresolved {row["unresolved"]:,}</p>"""
    if not row["scored"]:
        return f"<div>{support}<p>No known outcomes.</p></div>"

    metrics = []
    for name, key in (("Direct", "direct"), (label, challenger)):
        metrics.extend([(f"{name} bias", _number(row["bias"][key], signed=True)),
                        (f"{name} RMSE", _number(row["rmse"][key]))])
    if row["completed"]:
        interval = " to ".join(_number(v, suffix="%") for v in row["wilson_95_pct"])
        metrics.extend([("Wins", f'{row["wins"]:,} of {row["completed"]:,}'),
                        ("Win rate", _number(row["win_rate_pct"], suffix="%")),
                        ("Wilson 95%", interval),
                        ("Expectancy", _number(row["expectancy"], signed=True)),
                        ("Profit factor", _number(row["profit_factor"]))])
    else:
        support += "<p>No completed sales.</p>"
    pool = row["pool"]
    if pool["dates"]:
        metrics.extend([("Complete pool dates", f'{pool["dates"]:,}'),
                        ("Cash vs pool", _number(pool["cash_lift"], signed=True)),
                        ("Extra bias", _number(pool["extra_bias"], signed=True))])
    else:
        support += "<p>No complete multi-stock dates.</p>"
    return f"<div>{support}{_facts(metrics)}</div>"


def _first_choice_difference(row, title):
    stats = row["uncertainty"]
    metrics = [("Cash per date", _number(row["cash_per_date"], signed=True)),
               ("Matched", f'{row["matched_dates"]:,} of {stats["dates"]:,}'),
               ("Shared unresolved", f'{row["shared_unresolved"]:,}')]
    if stats["blocks"]:
        for block in stats["blocks"]:
            limits = " to ".join(_number(block[k], signed=True) for k in ("lower", "upper"))
            metrics.append((f'{block["length"]}-date blocks', limits))
        note = "95% block bootstrap intervals"
    else:
        note = "Missing paired outcomes" if stats["missing"] else "Intervals need 80 dates"
    return f"<div><b>{title}</b>{_facts(metrics)}<p>{note}</p></div>"


def _cash_first_choices(first, scored, challenger, label, context):
    if not scored:
        return "<p>No first choices available.</p>"
    output = [f"""<p>Same first choice on {first["agreement_dates"]:,} of {scored:,} scored
date{"s" if scored != 1 else ""}, including zero or negative forecasts.</p>"""]
    for name, key in (("Direct", "direct"), (label, challenger)):
        choices = first["by_model"][key]
        positive = choices["normal"]["positive"]["dates"]
        output.append(f"""<details><summary>{name} first choice · All {scored:,} · Positive {positive:,}
<span class="sr"> for {context}</span></summary>""")
        for sample, title in (("all", "All first choices"), ("positive", "Positive first choices")):
            row = choices["normal"][sample]
            if not row["dates"]:
                output.append("<p>No positive first choices.</p>")
                continue
            if sample == "positive" and positive == scored:
                output.append("<p>All first choices had positive scores.</p>")
                continue
            normal = _first_choice_cost(row, "Normal costs", challenger, label)
            doubled = _first_choice_cost(choices["doubled"][sample], "Doubled costs", challenger, label)
            output.append(f"""<h6>{title}</h6>
<p>Outside top three {row["outside_top_three"]:,} · Ties {row["ties"]:,}</p>
<div class="choice-costs">{normal}{doubled}</div>""")
        output.append("</details>")
    normal = _first_choice_difference(first["difference"]["normal"], "Normal costs")
    doubled = _first_choice_difference(first["difference"]["doubled"], "Doubled costs")
    output.append(f"""<h6 class="change">Positive first choices · Paired cash</h6>
<p>{label} minus direct across all ranked dates. Idle dates earn zero.
A shared unresolved choice cancels in the difference.</p>
<div class="choice-costs">{normal}{doubled}</div>""")
    return "".join(output)


def _cash_order_window(title, window, challenger, label, horizon):
    from .cash_ordering import checked_ordering

    row = checked_ordering(window, challenger)

    def count(key, noun):
        return f'{row[key]:,} {noun}{"s" if row[key] != 1 else ""}'

    scored = row["scored_dates"]
    support = (f'Mature dates scored {scored:,} of {row["mature_dates"]:,}' if scored else
               f'No scored dates · {count("mature_dates", "mature date")}')
    head = f"""<div class="period"><div class="line"><h5>{title}</h5><b>{support}</b></div>
<p>Empty dates {row["empty_dates"]:,} · Dates missing forecasts {row["unscored_dates"]:,}</p>"""
    details = _cash_errors(row["common_errors"], challenger, label)
    details += _cash_first_choices(row["first_choices"], scored, challenger, label, f"{horizon} {title}")
    if not scored:
        return head + '<p>Within-date AUC unavailable</p>' + details + '</div>'

    models = []
    for name, key in (("Direct", "direct"), (label, challenger)):
        model = row[key]
        auc, bounds = _cash_order_scores(model)
        value = model["within_date_auc"]
        track = ('<span></span>' if value is None else
                 f'<span class="track" aria-hidden="true"><i style="width:{100 * value:.5f}%"></i></span>')
        models.append(f"""<div class="model {key}"><b>{name}</b>{track}<b>AUC {auc}</b></div>
<p>Possible {bounds} · Missed winners {model["missed_winners"]:,} of {row["winners"]:,}
<br>Dates with no positive score {model["idle_dates"]:,} · One {model["single_dates"]:,}
· Several {model["choice_dates"]:,}</p>""")
    difference, limits = _cash_order_scores(row["difference"], difference=True)
    return head + f"""<p>{count("orders", "order")} · {count("winners", "winner")} · {count("nonwinners", "non-winner")}
· {row["unknown"]:,} unknown<br>Mixed dates · {row["mixed_dates"]:,} observed · {row["possible_mixed_dates"]:,} possible</p>
{''.join(models)}
<div class="line change"><b>Difference {difference}</b><span>Possible {limits}</span></div>
<p>Leader changed on {row["changed_leader_dates"]:,} of {count("scored_dates", "scored date")}.</p>
{details}</div>"""


def _cash_order_chart(review, challenger, label):
    periods = (("Earlier", "released"), ("Later", "later"))
    horizons = ("swing", "positional")
    present = ["ordering" in review[name][key] for name in horizons for _, key in periods]
    if not any(present):
        return ""
    if not all(present):
        raise ValueError("Expected cash ordering for both horizons and both periods")
    cards = []
    for name in horizons:
        windows = "".join(_cash_order_window(title, review[name][key], challenger, label, _name(name))
                          for title, key in periods)
        cards.append(f'<div class="stop-card"><h4>{_name(name)}</h4>{windows}</div>')
    return f"""<div class="cash-order"><h3>Full WATCH pool · Did winners rank higher?</h3>
<p>Each model ranks all orders sized under both cost schedules by its lower net cash forecast.
Only dates with complete forecasts enter. Ranking winners earned positive net cash under both schedules.
A missed winner had a zero or negative score.</p>
<p>Within-date AUC compares winners with non-winners. Ties earn half credit and 0.5 is neutral.
Each mixed date with both outcomes counts equally. The difference is {label.lower()} minus direct.</p>
<p>First choices include the highest score even when it is zero or negative. Positive choices require both
forecasts from that model to exceed zero. Compare both models on the same chosen order.
Bias is forecast minus realized cash. Unfilled orders count as zero cash. Unresolved outcomes stay missing.</p>
<p>First-choice wins count profitable sales at each cost separately. Only completed sales enter win rate
and profitability. Overlapping orders can make Wilson intervals too narrow.</p>
<p>Cash vs pool and extra bias subtract the same day's pool averages from the first choice's net cash
and the choosing model's bias. Each complete multi-stock date counts equally.</p>
<div class="stop-grid">{''.join(cards)}</div>
<p class="hint">Possible ranges vary unknown outcomes and require at least one mixed date.
The leader changes when the first positive name differs or only one model has a positive score.
This historical comparison leaves the shortlist, checks and accounts unchanged.</p></div>"""


def _cash_row(period, cost, window, challenger):
    case = window[cost]
    top, delta, checks = case["top_3"], case["difference"], case["checks"]
    scheduled = _count(window["scheduled_dates"])
    dates = _count(case["dates"], scheduled)
    scored = _count(top["scored_dates"], dates)
    paired = _count(delta["matched_dates"], dates)
    incomplete = dates < scheduled
    if (case["incomplete"] is not incomplete or _count(window["states"].get("mature", 0)) != dates
            or sum(_count(n) for n in window["states"].values()) != scheduled):
        raise ValueError("Inconsistent cash comparison dates")
    lower = checks["lower_date_rmse"]["direct"]
    if top["models"].keys() != {"zero", "mean", "conditional", "direct", challenger}:
        raise ValueError("Unexpected models in cash comparison")
    direct, candidate = (top["models"][key]["date_rmse"] for key in ("direct", challenger))
    cash = delta["cash_per_date"]
    amount = _number(cash, signed=True)
    if (any((v is None) != (not scored) or v is not None and
            (type(v) not in (int, float) or not isfinite(v) or v < 0) for v in (direct, candidate))
            or (lower is None) != (not scored) or direct != candidate and lower is not (candidate < direct)
            or (cash is None) != (incomplete or not dates or paired != dates)
            or checks["positive_difference"] is not (cash > 0 if cash is not None else None)):
        raise ValueError("Inconsistent paired cash or forecast errors")

    flags = [checks["lower_date_rmse"][key] for key in ("direct", "zero", "mean", "conditional")]
    flags.extend(checks[key] for key in ("positive_difference", "positive_net_cash", "observed_positive_expectancy",
                                         "observed_profit_factor_above_1_5"))
    missing = checks["missing"]
    if (type(missing) is not list or any(f is not None and type(f) is not bool for f in flags)
            or ("incomplete_schedule" in missing) != incomplete
            or not missing and (not scored or None in flags or top["missing_forecast"] or top["missing_outcome"])
            or case["passed"] is not (None if missing else all(flags))):
        raise ValueError("Inconsistent cash decision")
    status = ("Incomplete" if incomplete else "Insufficient evidence" if missing else
              "Met in sample" if case["passed"] else "Failed")
    error = "Unavailable"
    if scored:
        scale = max(direct, candidate) or 1
        bars = "".join(f'<i style="width:{v / scale * 100:.5f}%"></i>' for v in (direct, candidate))
        tag = '<b class="improved">↓ Lower</b>' if lower else "<b>No reduction</b>"
        error = (f'{_number(direct)} → {_number(candidate)}'
                 f'<span class="cash-bars" aria-hidden="true">{bars}</span>{tag}')
    if cash is not None:
        amount += '<b class="improved">↑ Higher</b>' if cash > 0 else "<b>No gain</b>"
    return f"""<tr><th scope="row">{_name(period)}<span>{_name(cost)}</span>
<span>{dates:,}/{scheduled:,} mature · {scored:,} scored</span></th>
<td>{error}</td><td>{amount}</td><td>{status}</td></tr>"""


def _cash_chart(report, currency, challenger):
    review = report[f"{challenger}_cash"]
    two_stage = challenger == "two_stage"
    panel = "two-stage-cash" if two_stage else "participation-cash"
    label = "Two-stage" if two_stage else "Participation"
    if ("participation" in review) == two_stage:
        raise ValueError("Unexpected panel for the requested cash comparison")
    if two_stage:
        synthetic = report["context"]["data_kind"] == "synthetic_or_mixed"
        badge = "Synthetic inputs"
        title = "Does a two-stage model improve cash estimates?"
        model = "the two-stage model (blue). It multiplies purchase probability by estimated net cash if purchased."
    else:
        synthetic = review["participation"]["synthetic"]
        badge = "Synthetic panel"
        title = "Does participation improve cash estimates?"
        model = "the model with prior participation (blue)."
    start, before = review["cash_from"], review["release_before"]
    if (review["method"] != panel + "-v1" or review["currency"] != currency
            or not re.fullmatch("[A-Z]{3}", currency) or start >= before or type(synthetic) is not bool
            or any(str(date.fromisoformat(d)) != d for d in (start, before))
            or any(review[key] is not False for key in ("verified_accuracy", "verified_forward",
                                                       "automatic_promotion", "trading_authority", "shared_capital"))):
        raise ValueError("Invalid historical cash comparison")
    cards = []
    for name, length in (("swing", 15), ("positional", 90)):
        horizon = review[name]
        pairs = [(p, c) for p in ("released", "later") for c in ("normal", "doubled")]
        rows = "".join(_cash_row(p, c, horizon[p], challenger) for p, c in pairs)
        flags = [horizon[p][c]["passed"] for p, c in pairs]
        status = "failed" if False in flags else "insufficient_evidence" if None in flags else "met_in_sample"
        if horizon["status"] != status or _count(horizon["horizon_sessions"]) != length:
            raise ValueError("Inconsistent cash horizon")
        cards.append(f"""<div class="stop-card"><div class="line"><h3>{_name(name)}</h3>
<span class="pill">{_name(status)}</span></div>
<table><caption class="sr">{_name(name)} · {label} versus direct forecasts in {currency}</caption>
<thead><tr><th scope="col">Signal dates</th><th scope="col">Date RMSE</th>
<th scope="col">Paired cash<br>per date</th><th scope="col">Checks</th></tr></thead>
<tbody>{rows}</tbody></table></div>""")
    ordering = _cash_order_chart(review, challenger, label)
    html = f"""<section class="{panel}"><div class="line"><h2>{title}</h2>
<span class="pill">Standalone historical orders · {currency}{' · ' + badge if synthetic else ''}</span></div>
<p>Signals from {start}. Released windows end before {before}. Later signals start at that boundary.</p>
<p>Each row compares the original top three on its own scale. Bars show date-weighted root mean squared error
for the direct model (grey) and {model}
Paired cash is {label.lower()} minus direct per date after costs.</p>
<div class="stop-grid">{''.join(cards)}</div>
<p class="hint">Checks use unrounded values and additional controls. Lower error can coincide with lower cash.
Orders can overlap. These separate budgets cannot establish funded returns or future accuracy.</p>{ordering}</section>"""
    return html, _CASH_STYLE.replace(".participation-cash", "." + panel) + (_CASH_ORDER_STYLE if ordering else "")


_BENCHMARK_STYLE = """
.benchmark-board{margin:18px 0}
.benchmark-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-top:14px}
.benchmark-grid section{background:#f3f6fb;padding:16px;border-radius:14px;border:0}
.benchmark-grid h3{font-size:16px;margin:0 0 10px}
.benchmark-grid h4{margin:15px 0 6px;color:#153567;font-size:14px}
.benchmark-grid p{margin:6px 0;font-size:13px}
.benchmark-grid .baseline{display:grid;grid-template-columns:120px 1fr 82px;gap:6px;
align-items:center;font-size:13px;margin:4px 0}
.benchmark-grid .baseline b{text-align:right}
.benchmark-grid .baseline b:nth-child(2){grid-column:2/-1;color:#465b75}
.benchmark-grid .track{background:#dfe7f3;height:8px;border-radius:3px;overflow:hidden}
.benchmark-grid .track i{display:block;height:100%;background:#637692}
.benchmark-grid .prediction i{background:#2454d5}
.benchmark-grid .ordering{background:white;padding:8px 10px;border-radius:10px;margin-top:8px}
.benchmark-grid .auc .track{position:relative}
.benchmark-grid .auc .track:after{content:"";position:absolute;inset:0 auto 0 50%;border-left:2px solid #14253e;
box-shadow:-1px 0 white}
.benchmark-grid .possible{margin:10px 0;padding:9px 12px;border-left:3px solid #b47913;
background:#fff6e4;color:#593800;font-size:13px}
.benchmark-grid .possible .track{position:relative;background:#eadbbb;margin:7px 0}
.benchmark-grid .possible .track i{position:absolute;background:#96600a}
.benchmark-grid .entry-audit{border-top:1px solid #cfd9e8;padding-top:10px;margin-top:14px}
@media(max-width:800px){.benchmark-grid{grid-template-columns:minmax(0,1fr)}}
@media(max-width:420px){.benchmark-grid section{padding:12px}
.benchmark-grid .baseline{grid-template-columns:98px 1fr 76px;font-size:12px}}
@media print{.benchmark-grid section{break-inside:avoid}
.benchmark-grid .track,.benchmark-grid .track i{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _score_text(value, *, auc=False):
    if value is None:
        return "Unavailable"
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise ValueError("Invalid score ordering measure")
    return f"{value:.4f}" if auc else _number(100 * value, suffix="%")


def _comparison_bar(title, value, *, baseline=False, auc=False):
    style = "baseline" if baseline else "baseline prediction"
    if auc:
        style += " auc"
    label = f'<div class="{style}"><span>{title}</span>'
    if value is None:
        return label + '<b>Unavailable</b></div>'
    text = _score_text(value, auc=auc)
    return (label + '<span class="track" aria-hidden="true">'
            f'<i style="width:{100 * value:.6f}%"></i></span><b>{text}</b></div>')


def _ranking_bars(data):
    row = data["ranking"]
    n = _count(data["scored"])
    positives = _count(row["positives"], n)
    negatives = n - positives
    correct = _count(data["correct_negatives"], negatives)
    skipped = _count(row["positive_abstentions"], _count(data["abstained"]))
    pairs, tied, undated = (_count(row[k]) for k in ("pairs", "tied_pairs", "undated"))
    dates, mixed = _count(row["scored_dates"]), _count(row["mixed_dates"])
    sample = f"Both outcomes on {mixed:,} of {dates:,} scored dates" if dates else "No scored dates"
    if undated:
        sample += f" · {undated:,} undated"
    classified = f"{correct:,} of {negatives:,} negatives correctly classified" if negatives else "No scored negatives"
    observed = positives + skipped
    coverage = (f"{skipped:,} of {observed:,} observed positives had no score" if observed
                else "No observed positives")
    return f"""<p>Specificity {_score_text(row["specificity"])} · {classified}
<br>Abstentions {data["abstained"]:,} · {coverage}</p>
<div class="ordering">
{_comparison_bar("Pooled ROC AUC", row["roc_auc"], auc=True)}
{_comparison_bar("Within-date AUC", row["within_date_auc"], auc=True)}
<p>{pairs:,} pairs · {tied:,} tied · {sample}</p>
{_comparison_bar("Average precision", row["average_precision"])}
{_comparison_bar("Positive share", row["prevalence"], baseline=True)}
<p>Positive outcomes among scored sales · {positives:,} of {n:,}</p></div>"""


def _benchmark_bars(label, data):
    calls, hits, n = data["positive_calls"], data["correct_positive_calls"], data["scored"]
    ordering = _ranking_bars(data)
    parts = [f'<h4>{label} · {n} scored</h4>']
    gaps = data["unresolved_predictions"]
    bounds = data["advantage_over_prior_bounds_pp"]
    extra = ""
    if gaps:
        limits = " to ".join(_number(x, signed=True) for x in bounds)
        extra = f'<p>Unresolved forecasts {gaps} · Possible difference vs prior {limits} pp</p>'
    if not n:
        return parts[0] + '<p>No scored forecasts</p>' + extra + ordering
    for key, title in (("accuracy_pct", "Forecast"), ("prior_accuracy_pct", "Prior"),
                       ("always_negative_accuracy_pct", "Always negative")):
        value = data[key]
        if type(value) not in (int, float) or not 0 <= value <= 100:
            raise ValueError("Invalid historical forecast percentage")
        parts.append(_comparison_bar(title, value / 100, baseline=key != "accuracy_pct"))
    positives = _count(data["actual_positives"], n)
    missed = (f'Missed {_count(data["missed_positives"])} of {positives} scored positives' if positives
              else "No scored positives")
    parts.append(f'<p>Positive calls {calls} · Correct {hits} · {missed}</p>')
    parts.append(f'<p>Accuracy vs prior {_number(data["advantage_over_prior_pp"], signed=True)} pp</p>' + extra)
    return "".join(parts) + ordering


def _possible_rates(stress):
    if not stress["ungraded"]:
        return ""
    low, high = stress["net_win_rate_bounds_pct"]
    rises = " to ".join(_number(x, suffix="%") for x in stress["sale_rise_rate_bounds_pct"])
    return f"""<div class="possible"><b>Possible win rate · {_number(low, suffix="%")} to {_number(high, suffix="%")}</b>
<div class="track" aria-hidden="true"><i style="left:{low:.6f}%;width:{high-low:.6f}%"></i></div>
Price rises · {rises}<br>Coverage stress · {stress["ungraded"]} ungraded</div>"""


def _benchmark_card(case):
    sample = case["original"]
    sales = sample["sales"]
    included, excluded = sample["included"], sample["excluded"]
    total = {k: included[k] + excluded[k] for k in ("unresolved_before_entry", "unresolved_after_entry",
                                                   "unresolved_stage_unknown",
                                                   "missing_opening_session", "unfilled", "skipped")}
    unknown = total["unresolved_stage_unknown"]
    unknown_label = f"<br>Unknown stage {unknown}" if unknown else ""
    rates = sales["wilson_95_pct"]
    confidence = "Unavailable" if rates is None else " to ".join(_number(n, suffix="%") for n in rates)
    return f"""<section><h3>{_name(case["horizon"])} · {_name(case["cost"])}</h3>
<p><b>{sales["wins"]} of {sales["completed"]} sales profitable</b> · {_number(sales["net_win_rate_pct"], suffix="%")}
<br>95% Wilson interval · {confidence}</p>
{_possible_rates(sample["coverage_stress"])}
{_benchmark_bars("Price direction", sample["direction"])}
{_benchmark_bars("Profit after costs", sample["profit"])}
<div class="entry-audit"><b>{case["mature"]} mature offers · {sample["excluded_paths"]} excluded paths</b>
<p>Unfilled {total["unfilled"]} · Skipped {total["skipped"]} · Unknown before entry {total["unresolved_before_entry"]}
<br>Missing opening session {total["missing_opening_session"]} · Unknown after entry {total["unresolved_after_entry"]}
{unknown_label}<br>Pending {case["pending"]} · Outside calendar {case["outside_calendar"]}</p></div></section>"""


def _benchmark_chart(report):
    from .horizon_benchmark import benchmark_summary
    rows = benchmark_summary(report)["cases"]
    cards = "".join(_benchmark_card(case) for case in rows)
    return f"""<section class="benchmark-board"><div class="line"><h2>How much did the forecast add?</h2>
<span class="pill">Original evidence · Independent orders</span></div>
<p>Accuracy compares predictions on the same scored sales. The prior uses the frozen baseline.
Always negative predicts no rise or no profit every time.</p>
<p>ROC AUC measures how often a positive outcome scored above a negative one. Ties earn half credit.
On the 0 to 1 scale, 0.5 is neutral. The pooled comparison includes pairs across dates.
Within-date AUC weights each date with both outcomes equally. Compare average precision with the positive share
among scored sales. These measures describe score ordering, separate from the share of profitable sales.</p>
<div class="benchmark-grid">{cards}</div>
<p class="hint">Observed rates and forecast comparisons require complete paths. Coverage stress shows possible
win rates on a 0 to 100% scale if unresolved offers and excluded sales could go either way.
These ranges describe missing outcomes. Wilson intervals describe sampling uncertainty.
Entry and exit counts include excluded paths.
Missing opening sessions are a subset of unknown entries. Overlapping orders can narrow the intervals.
These results cover the original offers regardless of the account selected above.</p></section>"""


_RESERVATION_STYLE = """
.reservation-board{margin:18px 0}
.reservation-board .window{margin-top:20px;border-top:1px solid #d8e2ee;padding-top:16px}
.reservation-board .policies{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,390px),1fr));
gap:12px;margin-top:12px}
.reservation-board .rule{background:#f3f6fb;padding:12px 14px;border-radius:12px}
.reservation-board h4{margin:0 0 6px;color:#153567}
.reservation-board .fees{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,178px),1fr));gap:10px}
.reservation-board .track{position:relative;background:#dce4f0;height:10px;margin:8px 0}
.reservation-board .track:after{position:absolute;inset:0 auto 0 50%;content:"";border-left:2px solid #14253e}
.reservation-board .track i{position:absolute;background:#007c70}
.reservation-board .track .loss{background:#bb432a}
.reservation-board .amount{font-size:15px;font-weight:650}
.reservation-board .fees p,.reservation-board .fees b,.reservation-board .fees summary{margin:2px 0;font-size:13px}
.reservation-board summary{color:#214aab;font-weight:650;cursor:pointer}
.reservation-board summary:focus-visible{outline:3px solid #375ee6;outline-offset:2px}
.reservation-board .facts div{font-size:13px;padding:3px 0;flex-wrap:wrap;gap:2px 8px}
@media print{.reservation-board .rule{break-inside:avoid;print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""

_RESERVATION_RULES = (
    ("direct", "Direct"), ("swing", "Swing only"), ("positional", "Positional only"), ("largest", "Largest"),
    ("swing_first", "Swing first"), ("positional_first", "Positional first"), ("per_session", "Per session"),
    ("veto", "Veto"), ("switch", "Risk switch"), ("return_switch", "Return switch"),
)


def _paired_changes(paired):
    if not paired:
        return []
    rows = [("Daily vs largest", _number(paired["mean_excess"], signed=True, suffix=" pp")),
            ("Paired sessions", _count(paired["dates"]) - _count(paired["missing"]))]
    if paired["reason"]:
        reason = "Too few dates for intervals" if paired["reason"] == "insufficient_dates" else "Missing pairs"
        rows.append(("95% blocks", reason))
    else:
        for block in paired["blocks"]:
            bounds = " to ".join(_number(block[k], signed=True) for k in ("lower", "upper"))
            rows.append((f'95% · {_count(block["length"])} sessions', bounds + " pp"))
    return rows


def _after_cutoff(data):
    if not data:
        return ""
    total = _count(data["scheduled_dates"])
    observed = _count(data["observed_dates"], total)
    paired = _count(data["comparison_dates"], observed)
    day = date.fromisoformat(data["start"]).isoformat() if data["start"] else "No later signal"
    title = f"<h3>What changed after the cutoff?</h3><p>{day} · {observed} of {total} dates reviewed · {paired} comparable</p>"
    if not paired:
        return title + "<p>No paired choices available yet.</p>"
    groups = []
    for key, label in (("pause", "Continuous vs paused"), ("reset", "Paused vs restart")):
        pair = data[key]
        scores = pair["score_changes"]
        rows = []
        for rule, name in _RESERVATION_RULES:
            if rule not in ("veto", "switch", "return_switch"):
                continue
            changes = pair["rules"][rule]
            choices = _count(changes["choice_changes"], paired)
            reasons = _count(changes["reason_changes"], paired)
            text = (f'{choices} choice{"s" if choices != 1 else ""} · '
                    f'{reasons} reason{"s" if reasons != 1 else ""}')
            rows.append((name, text))
        groups.append(f'<div class="rule"><h4>{label}</h4>'
                      f'<p>Scores changed on {_count(scores["swing"], paired)} swing and '
                      f'{_count(scores["positional"], paired)} positional dates.</p>{_facts(rows)}</div>')
    return (title + '<p>Each count shows dates when a choice or its reason changed. A refusal can change '
            'reason while both accounts stay in cash.</p><div class="policies">' + "".join(groups) + "</div>")


def _later_metrics(row):
    later = row.get("later")
    if not later:
        return []
    return [
        ("Starting equity", _number(later["starting_equity"])),
        ("Carried positions", _count(later["positions"])), ("Pending at cutoff", _count(later["pending"])),
        ("Later reservations", _count(later["reservations"])), ("Later unfilled", _count(later["unfilled"])),
        ("Later purchases", _count(later["purchases"])), ("Later sales", _count(later["sales"])),
        ("Later net change", _number(later["net_change"], signed=True)),
        ("Later return", _number(later["return_pct"], signed=True, suffix="%")),
    ]


def _reservation_cost(row, cost, scale, context):
    value = row["return_pct"] if row["complete"] else None
    amount = _number(value, signed=True, suffix="%")
    bar = ""
    if value is not None:
        width = 50 * (abs(value) / scale) if scale else 0.
        left = 50 - width if value < 0 else 50
        style = ' class="loss"' if value < 0 else ""
        bar = (f'<div class="track" aria-hidden="true">'
               f'<i{style} style="left:{left:.6f}%;width:{width:.6f}%"></i></div>')
    state = "Incomplete" if not row["complete"] else "Idle" if not row["considered"] else "Complete"
    sales = row["sales"]
    counts = [(title, f'{_count(row[key]):,}') for key, title in (
        ("considered", "Considered"), ("reserved", "Reserved"), ("unfilled", "Unfilled"),
        ("open_positions", "Open positions"), ("pending_orders", "Pending orders"), ("unresolved", "Unresolved"))]
    metrics = _facts([
        ("vs largest", _number(row.get("edge_vs_largest_pp"), signed=True, suffix=" pp")),
        *_paired_changes(row.get("paired_daily_pp")),
        ("vs benchmark", _number(row["excess_vs_benchmark_pp"], signed=True, suffix=" pp")),
        ("Exposure", _number(row["mean_exposure_pct"], suffix="%")),
        ("Turnover", _number(row["turnover_pct"], suffix="%")),
        ("Swing choices", _count(row["chosen"]["swing"])), ("Positional choices", _count(row["chosen"]["positional"])),
        *counts,
        ("Observed sales", _count(sales["completed"])), ("Net wins", _count(sales["wins"])),
        ("Win rate", _number(sales["net_win_rate_pct"], suffix="%")),
        ("Mean net cash", _number(sales["mean_net_pnl"], signed=True)),
        ("Profit factor", _number(sales["profit_factor"])),
        ("Session Sharpe", _number(row.get("session_sharpe"), signed=True)),
        ("Net without best issuer", _number(row.get("net_without_best_issuer"), signed=True)),
        *_later_metrics(row),
    ])
    return f"""<div><b>{_name(cost)} · {state}</b><div class="amount">Return {amount}</div>{bar}
<p>Drawdown {_number(row["max_drawdown_pct"], suffix="%")}</p>
<details><summary>Account and sales<span class="sr"> · {context} · {_name(cost)}</span></summary>
{metrics}</details></div>"""


def _reservation_window(data, title, policy):
    costs = data["costs"]
    fees = ("normal", "doubled")
    values = [costs[c]["accounts"][key] for key, _ in _RESERVATION_RULES for c in fees]
    scale = max((abs(row["return_pct"]) for row in values
                 if row["complete"] and row["return_pct"] is not None), default=0.)
    periods = [date.fromisoformat(data[k]).isoformat() if data[k] else "Unavailable" for k in ("start", "due")]
    counts = " · ".join(f"{label} {_count(data[key + '_dates']):,}" for key, label in (
        ("scheduled", "Scheduled"), ("warmup", "Warmup"), ("withheld", "Withheld"),
        ("unscored", "Unscored"), ("missing", "Missing"), ("comparison", "Compared"), ("competing", "Competing")))
    for key, label in (("outside_calendar_dates", "Outside calendar"), ("pending_dates", "Pending")):
        if key in data:
            counts += f" · {label} {_count(data[key]):,}"
    benchmarks = " · ".join(f'{_name(c)} · Benchmark {_number(costs[c]["benchmark_return_pct"], signed=True, suffix="%")}'
                             for c in fees)
    if not data["comparison_dates"]:
        benchmarks += " · No comparison dates"
    cards = []
    if data["comparison_dates"] or any(r["considered"] or r["sales"]["completed"] for r in values):
        for key, label in _RESERVATION_RULES:
            pair = "".join(_reservation_cost(costs[c]["accounts"][key], c, scale, f"{title} · {label}") for c in fees)
            cards.append(f'<div class="rule"><h4>{label}</h4><div class="fees">{pair}</div></div>')
    else:
        cards.append('<p class="warning">All rules · Return Unavailable · No offers to compare at either cost.</p>')
    return f"""<div class="window"><div class="line"><h3>{title}</h3><small>{' to '.join(periods)}</small></div>
<p>{policy}</p><p>{counts}</p><p>{benchmarks}</p><div class="policies">{''.join(cards)}</div></div>"""


def _reservation_chart(report, currency, challengers):
    from .cash_reservations import checked_reservations

    row = checked_reservations(report)
    if (challengers != [row["challenger"]] or row["currency"] != currency
            or not re.fullmatch("[A-Z]{3}", currency) or row["verified_accuracy"] is not False):
        raise ValueError("Incompatible reservation comparison")
    model = "Two-stage" if row["challenger"] == "two_stage" else "Participation"
    windows = row["windows"]
    cards = "".join(_reservation_window(windows[key], title, policy) for key, title, policy in (
        ("continuous", "Continuous", "Carry positions across the cutoff and keep cross-boundary proposals."),
        ("paused", "Paused", "Withhold crossing offers in the funded and reference accounts. Keep marking holdings."),
        ("restart", "Restart", "Start from the paused scores with fresh capital and no earlier holdings.")))
    adverse = (" See adverse_costs in the JSON for a separate adverse stop replay."
               if any("adverse_costs" in window for window in windows.values()) else "")
    return f"""<section class="reservation-board"><div class="line"><h2>Who gets the cash?</h2>
<span class="pill">{model} · Historical shared capital</span></div>
<p>Each rule starts with {_number(row["initial_capital"])} {currency} and shares that balance across horizons.
Rules wait for 90 preceding market sessions of reference results. Direct uses direct forecasts.
The other rules use {model.lower()} forecasts. Compare 15-session swing with 90-session positional offers.</p>
<p>Largest compares the lower of each offer’s two cost forecasts. Per session divides by the holding period.
Veto can decline that choice. Risk switch penalizes drawdowns when comparing earlier results.</p>
<p>Each window uses one scale centered on idle cash at 0%. Left is loss and right is gain.
The paired columns show standard stops at normal and doubled costs.{adverse}</p>
<p class="hint">Completed sales describe observed outcomes only. Missing evidence can leave the account
return unavailable even when sales closed. No new training, verified accuracy or automatic promotion.</p>
{_after_cutoff(row.get("boundary"))}{cards}</section>"""


_QUALIFICATION_STYLE = """
.qualification-board{margin:18px 0}
.qualification-board .cohort{border-top:1px solid #d8e2ee;padding-top:16px;margin-top:18px}
.qualification-board .comparisons{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));
gap:12px;margin:12px 0}
.qualification-board details .comparisons{grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr))}
.qualification-board .comparison{min-width:0;padding:13px;background:#f3f6fb;border-radius:12px}
.qualification-board h4{margin:0;color:#153567}
.qualification-board .comparison p{font-size:13px;margin:4px 0}
.qualification-board .comparison strong{display:block;font-size:14px;margin-top:9px}
.qualification-board .comparison p+strong{border-top:1px solid #d8e2ee;padding-top:8px}
.qualification-board .segments{display:flex;overflow:hidden;height:11px;border-radius:4px;margin:6px 0}
.qualification-board .better{background:#007c70}
.qualification-board .worse{background:#bc442e}
.qualification-board .tied{background:#6f82a1}
.qualification-board .unknown{background:repeating-linear-gradient(120deg,#d5deea 0 4px,#9fb0c6 4px 6px)}
.qualification-board details{margin-top:10px}
.qualification-board summary{cursor:pointer;color:#214aab;font-weight:650}
.qualification-board summary:focus-visible{outline:3px solid #375ee6;outline-offset:2px}
@media print{.qualification-board .comparison{break-inside:avoid;print-color-adjust:exact}}
"""

_QUALIFICATION_RULES = ("largest", "fresh", "relative", "history")


def _qualification_pair(pair, cost, dates):
    n = _count(pair["different"], dates)
    fields = ("better", "worse", "tied", "unknown")
    counts = {name: _count(pair[name], n) for name in fields}
    if sum(counts.values()) != n:
        raise ValueError("Changed choices do not reconcile")
    header = f"<strong>{_name(cost)}</strong>"
    if not n:
        return header + "<p>No changed choices</p>"
    bar = "".join(f'<i class="{name}" style="width:{value * 100 / n:.6f}%"></i>'
                  for name, value in counts.items() if value)
    legend = " · ".join(f"{_name(name)} {value:,}" for name, value in counts.items())
    delta = _number(pair["net_difference"], signed=True)
    remaining = _number(pair["without_best_date"], signed=True)
    return f"""{header}<p>{n:,} different · {legend}</p><div class="segments" aria-hidden="true">{bar}</div>
<p>Known difference {delta} · Without best date {remaining}</p>"""


def _qualification_orders(rules):
    lines = []
    for key in _QUALIFICATION_RULES:
        row = rules[key]
        chosen = _count(row["selected"])
        if sum(_count(row[k]) for k in ("completed", "unfilled", "unknown")) != chosen:
            raise ValueError("Inconsistent qualification outcomes")
        volume = " · ".join(f"{_count(row[k], chosen):,} {k}" for k in
                            ("selected", "repeats", "completed", "unfilled", "unknown"))
        wins = _count(row["wins"], row["completed"])
        rate = _number(row["win_rate_pct"], suffix="%")
        net = _number(row["net_on_known"], signed=True)
        lines.append(f"<strong>{_name(key)}</strong><p>{volume}</p><p>{wins:,} wins · {rate} · Known net {net}</p>")
        if row.get("wilson_95_pct") is not None:
            low, high = row["wilson_95_pct"]
            lines.append(f'<p>95% Wilson interval {_number(low, suffix="%")} to {_number(high, suffix="%")}</p>')
    return "".join(lines)


def _qualification_period(period, name):
    total = _count(period["scheduled_dates"])
    n = _count(period["comparison_dates"], total)
    competing = _count(period["competing_dates"], n)
    offers = _count(period["qualifiers"])
    repeats = _count(period["repeats"], offers)
    summary = f"""<div class="cohort"><h3>{_name(name)}</h3>
<p>{n:,} of {total:,} dates compared · {competing:,} competing · {offers:,} qualifiers · {repeats:,} repeats</p>"""
    causes = ("missing", "warmup", "unscored", "outside_calendar")
    reasons = [f"{_count(period[k + '_dates'], total - n):,} {k.replace('_', ' ')}"
               for k in causes if period.get(k + "_dates")]
    if reasons:
        summary += f'<p>Excluded dates · {" · ".join(reasons)}</p>'
    if not n:
        return summary + '<p class="warning">No comparable decisions</p></div>'
    costs = period["costs"]
    fees = ("normal", "doubled")
    cards = []
    for control in ("relative", "largest", "fresh"):
        pairs = "".join(_qualification_pair(costs[k]["comparisons"][control], k, n) for k in fees)
        cards.append(f'<div class="comparison"><h4>History vs {_name(control)}</h4>{pairs}</div>')
    orders = "".join(f'<div class="comparison"><h4>{_name(k)}</h4>{_qualification_orders(costs[k]["rules"])}</div>'
                     for k in fees)
    return (summary + f'<div class="comparisons">{"".join(cards)}</div>'
            f'<details><summary>{_name(name)} · Orders by rule</summary>'
            f'<div class="comparisons">{orders}</div></details></div>')


def _qualification_accounts(window, label):
    heading = f"<details><summary>{label} · Funded accounts</summary>"
    if not _count(window["comparison_dates"]):
        return heading + '<p class="warning">No comparison dates · Return Unavailable</p></details>'
    common = window.get("common", {}).get("all")
    if common:
        through = date.fromisoformat(common["through"]).isoformat()
        heading += f"<p>Common close {through} · All four accounts have valuations through this date.</p>"
    cards = []
    for group, stop in (("costs", "standard"), ("adverse_costs", "adverse")):
        for fee in ("normal", "doubled"):
            scenario = window[group][fee]
            lines = []
            for key in _QUALIFICATION_RULES:
                row = scenario["accounts"][key]
                result = _number(row["return_pct"] if row["complete"] else None, suffix="%", signed=True)
                risk = _number(row["max_drawdown_pct"] if row["complete"] else None, suffix="%")
                lines.append(f"""<strong>{_name(key)}</strong><p>Return {result} · Drawdown {risk}</p>
<p>{_count(row["sales"]["completed"]):,} sales · {_count(row["unresolved"]):,} unresolved</p>""")
            if common:
                mark = common[group][fee]["history"]
                change = _number(mark["vs_relative"]["total"], signed=True)
                lines.append(f"""<strong>Common close · History vs Relative {change}</strong>
<p>History · Realized {_number(mark["realized"], signed=True)} · Unrealized {_number(mark["held"], signed=True)}
· {_count(mark["open_positions"]):,} open</p>""")
            benchmark = _number(scenario["benchmark_return_pct"], suffix="%", signed=True)
            cards.append(f"""<div class="comparison"><h4>{_name(stop)} · {_name(fee)}</h4>
<p>Benchmark {benchmark}</p>{"".join(lines)}</div>""")
    return heading + f'<div class="comparisons">{"".join(cards)}</div></details>'


def _qualification_chart(report, currency, challengers):
    from .qualification_history import checked_history

    data = checked_history(report)
    if (data["kind"] != "qualification_history" or challengers != [data["challenger"]]
            or data["currency"] != currency or not re.fullmatch("[A-Z]{3}", currency)
            or data["verified_accuracy"] is not False or type(data["synthetic"]) is not bool):
        raise ValueError("Incompatible qualification history")
    model = "Two-stage" if data["challenger"] == "two_stage" else "Participation"
    source = "Synthetic or mixed" if data["synthetic"] else "Unverified inputs"
    periods = "".join(_qualification_period(data["periods"][k], k) for k in ("released", "withheld", "later"))
    accounts = "".join(_qualification_accounts(data["funded"][k], _name(k)) for k in ("continuous", "restart"))
    return f"""<section class="qualification-board"><div class="line"><h2>Does issuer history change the pick?</h2>
<span class="pill">{model} · {source} · {currency}</span></div>
<p>Each rule sees the same eligible stocks. Largest ranks by the lower of each stock’s two cash forecasts.
Fresh favors fewer qualifications in the previous 90 market sessions. Relative adjusts for past forecast errors.
History adds the issuer’s qualification count to that same model.</p>
<p>Start with History vs Relative. Bars show only dates when choices differed. From left to right, History
did better, worse, tied or had an unknown result. Differences subtract the other rule’s net cash from History’s
in {currency}, using known pairs only. Unknown includes pending results.</p>
<p class="hint">Compared dates include days when all rules sat out. Competing dates have multiple qualifiers.
Withheld signals have holding windows that reach or cross the cutoff. Win rates use completed sales.</p>
{periods}<div class="cohort"><h3>Check the funded paths</h3>
<p>Standalone orders can overlap, making Wilson intervals too narrow. Compare returns within each account
window. A restart begins with fresh capital.
Incomplete valuations leave full returns unavailable. These historical results cannot verify accuracy.</p>
{accounts}</div></section>"""


_HOLD_STYLE = """
.hold-board{margin:18px 0}
.hold-board h3{margin:18px 0 8px}
.hold-board h4{margin:0;color:#153567}
.hold-board details{margin:10px 0}
.hold-board summary{cursor:pointer;color:#214aab;font-weight:650}
.hold-board summary:focus-visible{outline:3px solid #375ee6;outline-offset:2px}
.hold-pairs{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(100%,395px),1fr));margin:12px 0}
.hold-pairs>div{background:#f3f6fb;border-radius:12px;padding:14px;min-width:0}
.hold-pairs p{font-size:13px;margin-top:5px}
.hold-pairs .decision{padding-top:10px;margin-top:10px;border-top:1px solid #d8e2ee}
.hold-pairs .decision strong{font-size:14px}
.hold-pairs .distribution{margin-top:7px;height:10px}
.hold-pairs .better{background:#007c70}.hold-pairs .worse{background:#bc442e}
.hold-pairs .tied{background:#6f82a1}
.hold-pairs .unknown{background:repeating-linear-gradient(120deg,#d5deea 0 4px,#9fb0c6 4px 6px)}
@media print{.hold-pairs .decision{break-inside:avoid;print-color-adjust:exact}}
"""

_HOLD_NAMES = {"original": "Original", "all": "Request every exit", "weak": "Below entry",
               "ordinary": "Ordinary", "downside": "Downside", "distance": "Distance",
               "distance_downside": "Distance + downside"}


def _hold_policy(key, policy, supported):
    counts = ("better", "worse", "tied", "unknown")
    requests = _count(policy["requests"], supported)
    different = _count(policy["different"], supported)
    outcomes = {k: _count(policy[k], requests) for k in counts}
    changes = {k: _count(policy["changed_" + k], different) for k in counts}
    if sum(outcomes.values()) != requests or sum(changes.values()) != different:
        raise ValueError("Fifth-close decisions do not reconcile")
    gain = _number(policy["net_change_bps"], signed=True, suffix=" bp")
    line = f'<div class="decision"><strong>{_HOLD_NAMES[key]} · Mean change {gain}</strong>'
    line += f'<p>{requests:,} requests · ' + " · ".join(f"{v:,} {k}" for k, v in outcomes.items()) + "</p>"
    if requests:
        bar = "".join(f'<i class="{k}" style="width:{100 * v / requests:.6f}%"></i>' for k, v in outcomes.items() if v)
        line += f'<div class="distribution" aria-hidden="true">{bar}</div>'
    if key != "ordinary":
        base = "Downside" if key == "distance_downside" else "Ordinary"
        line += f'<p>{different:,} changed vs {base}'
        if different:
            line += " · " + " · ".join(f"{v:,} {k}" for k, v in changes.items())
        line += "</p>"
    paired = policy["paired"]
    if paired and paired["blocks"]:
        intervals = " · ".join(f'{_count(b["length"])} dates {_number(b["lower"])} to {_number(b["upper"])}'
                               for b in paired["blocks"])
        line += f'<p>95% intervals in bp · {intervals}</p>'
    else:
        line += "<p>95% intervals unavailable</p>"
    return line + "</div>"


def _hold_pairs(score, horizon, cost):
    dates, n = _count(score["dates"]), _count(score["reviews"])
    total = _count(score["proposals"])
    before = {k: _count(score["before_review"][k]) for k in
              ("pending", "unallocated", "unfilled", "completed", "unresolved", "ineligible")}
    if n + sum(before.values()) != total:
        raise ValueError("Unreconciled fifth-close proposals")
    unsupported = _count(score["unsupported"], n)
    unknown, cap = _count(score["unknown"], n), _count(score["at_cap"], n)
    scored = _count(score["scored_dates"], min(dates, n - unsupported, n - unknown))
    heading = f"""<div><h4>{_name(horizon)} · {_name(cost)}</h4>
<p>{total:,} proposals · {n:,} reviews · {unsupported:,} unsupported · {unknown:,} unknown · {cap:,} at the cap</p>
<p>{dates:,} signal dates · {scored:,} scored dates</p>"""
    if total > n:
        heading += "<p>Before review · " + " · ".join(f"{v:,} {k}" for k, v in before.items() if v) + "</p>"
    if not scored:
        warning = ("No eligible fifth closes" if not n else "Insufficient training history" if n == unsupported
                   else "No supported pair with both exits known")
        return heading + f'<p class="warning">{warning}</p></div>'
    policies = score["policies"]
    rows = "".join(_hold_policy(k, policies[k], n - unsupported) for k in
                   ("ordinary", "downside", "distance", "distance_downside"))
    errors = " · ".join(f'{_name(k)} {_number(score["mean_absolute_error_bps"][k])}'
                        for k in ("zero", "mean", "ordinary", "distance"))
    return heading + f"<p>Mean absolute error in bp · {errors}</p>{rows}</div>"


def _hold_case(scenario, stop, fee):
    accounts, common = scenario["accounts"], scenario["common"]
    benchmark = _number(scenario["benchmark_return_pct"], suffix="%", signed=True)
    title = f'<div><h4>{_name(stop)} · {_name(fee)}</h4><p>Benchmark {benchmark}</p>'
    if common:
        through = date.fromisoformat(common["through"]).isoformat()
        title += f"<p>Common close {through}</p>"
    active = any(_count(row["reviews"]) for row in accounts.values())
    if not active:
        title += '<p class="warning">No eligible fifth closes · Original plan retained</p>'
    lines = []
    for name, label in _HOLD_NAMES.items():
        row = accounts[name]
        n = _count(row["reviews"])
        if type(row["complete"]) is not bool or n + _count(row["ineligible"]) != _count(row["open_at_fifth"]):
            raise ValueError("Invalid funded review coverage")
        requests = _count(row["requests"], n - _count(row["unsupported"], n))
        completed = _count(row["sales"]["completed"])
        sold = _count(row["review_sales"], min(requests, completed))
        wins = _count(row["sales"]["wins"], completed)
        gain = _number(row["return_pct"] if row["complete"] else None, suffix="%", signed=True)
        risk = _number(row["max_drawdown_pct"] if row["complete"] else None, suffix="%")
        both = row["complete"] and accounts["original"]["complete"]
        edge = _number(row["edge_vs_original_pp"] if both else None, suffix=" pp", signed=True)
        if not active and name != "original":
            continue
        lines.append(f"""<div class="decision"><strong>{label} · Return {gain}</strong>
<p>Drawdown {risk} · vs original {edge}</p>
<p>{n:,} reviews · {row["unsupported"]:,} unsupported · {requests:,} requests
· {sold:,} review sales · {_count(row["blocked_openings"]):,} blocked openings</p>
<p>{wins:,} wins in {completed:,} sales · {_count(row["unresolved"]):,} unresolved</p>""")
        if common and not all(a["complete"] for a in accounts.values()):
            mark = common["accounts"][name]
            lines.append(f"""<p>Equity {_number(mark["equity"])} · Realized {_number(mark["realized"], signed=True)}
· Unrealized {_number(mark["held"], signed=True)} · {_count(mark["open_positions"]):,} open</p>""")
        lines.append("</div>")
    return title + "".join(lines) + "</div>"


def _hold_chart(report, currency, challengers):
    from .hold_review import checked_hold

    data = checked_hold(report)
    control = report["cash_reservations"]
    if (challengers != [control["challenger"]] or data["currency"] != currency or not re.fullmatch("[A-Z]{3}", currency)
            or type(data["synthetic"]) is not bool):
        raise ValueError("Incompatible fifth-close comparison")
    source = "Synthetic or mixed" if data["synthetic"] else "Unverified inputs"
    cutoff = date.fromisoformat(data["release_before"]).isoformat()
    periods, accounts, support = [], [], []
    for window in ("later", "released", "withheld"):
        pairs = "".join(_hold_pairs(data["periods"][window][h][cost], h, cost)
                        for h in ("swing", "positional") for cost in ("normal", "doubled"))
        periods.append(f'<details{" open" if window == "later" else ""}><summary>{_name(window)} · Exit pairs</summary>'
                       f'<div class="hold-pairs">{pairs}</div></details>')
    for h in ("swing", "positional"):
        for fee in ("normal", "doubled"):
            for year, row in data["support"][h][fee].items():
                if not re.fullmatch("[0-9]{4}", year) or type(row["ready"]) is not bool:
                    raise ValueError("Invalid annual holding support")
                state = "Ready" if row["ready"] else "Unsupported"
                support.append(f"""<p>{year} · {_name(h)} · {_name(fee)} · {state} · {_count(row["observations"]):,} pairs
· {_count(row["dates"]):,} dates · {_count(row["span_days"]):,} days</p>""")
        for window in ("continuous", "restart"):
            table = data["funded"][window][h]
            cards = "".join(_hold_case(table[g][c], stop, c) for g, stop in
                            (("costs", "standard"), ("adverse_costs", "adverse")) for c in ("normal", "doubled"))
            accounts.append(f'<details><summary>{_name(window)} · {_name(h)}</summary>'
                            f'<div class="hold-pairs">{cards}</div></details>')
    return f"""<section class="hold-board"><div class="line"><h2>Should a fifth close change the exit?</h2>
<span class="pill">{source} · {currency}</span></div>
<p>Compare keeping the original plan with requesting an exit after five sessions. The earliest sale is at the
next opening. A stop or target crossed at the open takes priority. No automatic promotion or verified accuracy.</p>
<h3>Isolated orders</h3>
<p>Later signals start on {cutoff}. Withheld signals predate that cutoff but reach it before maturity.
An unsupported model keeps the original plan. Unknown pairs lack at least one sale and can also be unsupported.</p>
<p>Each change measures the gain over keeping the plan in basis points (bp), averaging known pairs within each
scored date first. Bars count requests from left to right by better, worse, tied and unknown outcomes.
Changed decisions compare each variant with the named model. The ordinary stop distance input caps at 5%.</p>
<details><summary>Annual training support</summary>{"".join(support) or "<p>No training windows</p>"}</details>
{"".join(periods)}
<h3>Funded accounts</h3>
<p>Continuous carries positions across the cutoff. Restart uses fresh capital. Compare each return with Original
in percentage points (pp). Incomplete accounts have no full return. Common close values include unsold positions.</p>
{"".join(accounts)}</section>"""


def _rolling_counts(horizon, fee, counts):
    signals = _count(counts["signals"])
    ready = _count(counts["ready"], signals)
    absent = _count(counts["no_fit"], signals)
    approved, unknown, short, nonpositive = (
        _count(counts[k], ready) for k in ("approved", "unknown_recent", "short_history", "nonpositive"))
    if ready + absent != signals or approved + unknown + short + nonpositive != ready:
        raise ValueError("Unreconciled rolling forecasts")
    return f"""<div><h4>{_name(horizon)} · {_name(fee)}</h4>
<p>{signals:,} signals · {ready:,} ready · {absent:,} without a fit</p>
<p>Of the ready fits · <b>{approved:,} approved</b> · {unknown:,} unknown prior results
· {short:,} short histories · {nonpositive:,} nonpositive gains</p></div>"""


def _window_rule(cases, key, label):
    rows, returns = [], []
    for scope, name in (("joint_swing", "Joint swing"), ("full_swing", "Full swing"),
                        ("joint_positional", "Positional")):
        book = cases[scope]["accounts"][key]
        if type(book["complete"]) is not bool:
            raise ValueError("Invalid exit window coverage")
        reviews = _count(book["reviews"])
        requests = _count(book["requests"], reviews - _count(book["unsupported"], reviews))
        sold = _count(book["review_sales"], min(requests, _count(book["sales"]["completed"])))
        gain = book["return_pct"] if book["complete"] else None
        value = _number(gain, signed=True, suffix="%")
        rows.append(f"<p>{name} {value} · {requests:,} requests · {sold:,} review sales</p>")
        returns.append((gain, book["last_valued"]))
    (joint, end), (full, through), _ = returns
    matched = joint is not None and full is not None and end and end == through
    change = _number(full - joint if matched else None, signed=True, suffix=" pp")
    return f'<div class="decision"><strong>{label} · Swing change {change}</strong>{"".join(rows)}</div>'


def _window_chart(report):
    from .exit_windows import checked_windows

    data = checked_windows(report)
    source = "Synthetic or mixed" if report["hold_review"]["synthetic"] else "Unverified inputs"
    span = data["coverage"]
    total = _count(span["scheduled"])
    through = ("Calendar through " + date.fromisoformat(span["through"]).isoformat()
               if span["through"] is not None else "Calendar unavailable")
    parts = (("unavailable", "joint", "joint"), ("allowed", "extra_swing", "extra swing"),
             ("immature", "immature", "immature"))
    if sum(_count(span[k], total) for _, k, _ in parts) != total:
        raise ValueError("Unreconciled exit window coverage")
    legend = " · ".join(f'<i class="key {css}"></i>{span[k]:,} {label}' for css, k, label in parts)
    bar = "".join(f'<i class="{css}" style="width:{100 * span[k] / total:.6f}%"></i>'
                  for css, k, _ in parts if span[k])
    if bar:
        bar = f'<div class="distribution" aria-hidden="true">{bar}</div>'
    fees = ("normal", "doubled")
    support = "".join(_rolling_counts(h, c, data["rolling"][h][c])
                      for h in ("swing", "positional") for c in fees)
    blocks = []
    for start in ("continuous", "restart"):
        table = data["accounts"][start]
        for group, stop in (("costs", "standard"), ("adverse_costs", "adverse")):
            cards = []
            for fee in fees:
                cases = {k: table[k][group][fee] for k in ("joint_swing", "full_swing", "joint_positional")}
                joint, full = (cases[k]["common"] for k in ("joint_swing", "full_swing"))
                common = (date.fromisoformat(joint["through"]).isoformat()
                          if joint and full and joint["through"] == full["through"] else "Unavailable")
                main = "".join(_window_rule(cases, k, _name(k)) for k in ("original", "rolling", "reviewed"))
                others = "".join(_window_rule(cases, k, _HOLD_NAMES[k])
                                 for k in ("all", "weak", "distance", "distance_downside"))
                cards.append(f"""<div><h4>{_name(fee)}</h4><p>Shared swing close {common}</p>{main}
<details><summary>Four other exit rules</summary>{others}</details></div>""")
            blocks.append(f"""<details{"" if blocks else " open"}><summary>{_name(start)} · {_name(stop)}</summary>
<div class="hold-pairs">{"".join(cards)}</div></details>""")
    return f"""<section class="hold-board exit-windows"><div class="line">
<h2>What do later swing signals change?</h2><span class="pill">{source} · {through}</span></div>
<p>Joint dates allow 90 sessions of follow-up. Full swing adds later dates with at least 15 sessions left.
Immature signals have fewer than 15. Each date counts once.</p>
{bar}<p><b>{total:,} scheduled</b> · {legend}</p>
<p>Forecast gaps across the schedule · {_count(span["missing"], total):,} missing
· {_count(span["unscored"], total):,} unscored</p>
<h3>When can the rolling forecast request a sale?</h3>
<p>Rolling learns from results released in the previous 252 sessions. Reviewed uses that forecast only
if each half of 126 sessions has enough history, positive gains and no unknown outcome on a requested sale.
Approval applies only to this simulation. A single unknown sale can affect many forecast dates.</p>
<details><summary>Forecast support by horizon and cost</summary><div class="hold-pairs">{support}</div></details>
<h3>Account returns after costs</h3>
<p>Swing change subtracts the joint return from the full return in percentage points (pp).
Both accounts must finish on the same date. The shared swing close is the last valuation for every swing rule.
Positional uses only joint dates.
Review sales count requests that filled. The accounts can share trades.</p>
{"".join(blocks)}</section>"""


def _page(report):
    funded, context = report["funded"], report["context"]
    cases = funded["scenarios"]
    if not cases or funded.get("order_review") is not True:
        raise ValueError("Supply a funded order review")
    stop_fills = "stop_fill_id" in funded
    if stop_fills:
        from .horizon_funding import _stop_fill_id

        if _stop_fill_id(cases) != funded["stop_fill_id"]:
            raise ValueError("Changed account stop comparisons")
    elif any("stop_fill_review" in case for case in cases):
        raise ValueError("Unexpected stop fill review")
    date_controls = "date_controls_id" in funded
    if date_controls:
        from .date_controls import controls_id

        if controls_id(cases) != funded["date_controls_id"]:
            raise ValueError("Changed date controls")
    elif any("date_controls" in case for case in cases):
        raise ValueError("Unexpected date controls")
    names = sorted(cases[0]["order_review"], key=lambda key: key != "original")
    if not names or any(set(case["order_review"]) != set(names) for case in cases):
        raise ValueError("Expected matching accounts in each order review")
    currency = funded["currency"]
    benchmark = context["benchmark"] or "Not supplied"
    kind = "Synthetic or mixed inputs" if context["data_kind"] == "synthetic_or_mixed" else "Unverified local inputs"
    if report.get("kind") == "scripted_date_demo" and context["data_kind"] == "synthetic_or_mixed":
        kind = "Scripted confirmations · Fictional data · No trained model"
    caption = escape(f"{context['exchange']} · As of {context['as_of']} · Starting cash "
                     f"{_number(funded['initial_cash'])} {currency}")
    previews = [_slot_preview(case, funded.get("slot_screen") or {}, currency) for case in cases]
    costs = _cost_panels(report, cases, currency)
    stress = [_stress_panel(case, currency) for case in cases]
    proposals = _proposal_panels(funded, cases, names, currency)
    panels = "".join(_panel(case, name, currency, benchmark, i == 0 and name == names[0],
                           previews[i], costs[i], stress[i], proposals[i].get(name, ""))
                     for i, case in enumerate(cases) for name in names)
    study = funded.get("account_dependence")
    if study is not None:
        panels += _dependence(study, currency)
    style = _STYLE + (_DEPENDENCE_STYLE if study is not None else "")
    if any(previews):
        style += _CHOICE_STYLE
    if any(costs):
        style += _SHORTLIST_STYLE
    if any(stress):
        style += _STRESS_STYLE
    calendars = any("calendar" in case[name] for case in cases for name in names)
    if (calendars or stop_fills or date_controls or any(proposals) or any(costs)
            or any("affordable_vs_original" in (c.get("slot_marks") or {}) for c in cases)):
        style += _MARK_STYLE
    if stop_fills:
        style += _STOP_FILL_STYLE
    if date_controls:
        style += _DATE_CONTROLS_STYLE
    if calendars:
        style += _CALENDAR_STYLE
    if any("lot_test" in order for case in cases for order in case["order_review"].values()):
        style += _LOT_STYLE
    if any(case.get("action_audit") for case in cases):
        style += _ACTION_STYLE
    if report.get("kind") == "historical_horizon_replay":
        panels += _benchmark_chart(report)
        style += _BENCHMARK_STYLE
    if any("first_per_issuer" in report.get(k, {}) for k in ("swing", "positional")):
        panels += _issuer_chart(report)
        style += _ISSUER_STYLE
    if report.get("feedback_review") is not None:
        panels += _capture_chart(report)
        style += _CAPTURE_STYLE
    if report.get("profit_review") is not None:
        panels += _profit_chart(report["profit_review"])
        style += _PROFIT_STYLE
    if report.get("release_review") is not None:
        panels += _release_chart(report["release_review"])
        style += _RELEASE_STYLE
    if report.get("rank_review") is not None:
        from .choice_dashboard import render_choices
        panels += render_choices(report["rank_review"])
    if report.get("stop_review") is not None:
        panels += _stop_comparison(report)
    if report.get("recency_review") is not None:
        panels += _recency_comparison(report)
    if report.get("breadth_review") is not None:
        panels += _breadth_comparison(report)
        style += _BREADTH_STYLE
    challengers = [name for name in ("participation", "two_stage") if report.get(f"{name}_cash") is not None]
    if len(challengers) > 1:
        raise ValueError("Supply one standalone cash comparison per dashboard")
    if challengers:
        chart, cash_style = _cash_chart(report, currency, challengers[0])
        panels += chart
        style += cash_style
    if "cash_reservations" in report:
        panels += _reservation_chart(report, currency, challengers)
        style += _RESERVATION_STYLE
    if "qualification_history" in report:
        panels += _qualification_chart(report, currency, challengers)
        style += _QUALIFICATION_STYLE
    if "hold_review" in report:
        panels += _hold_chart(report, currency, challengers)
        style += _HOLD_STYLE
    if "exit_windows" in report:
        panels += _window_chart(report)
        style += (".exit-windows .immature{background:repeating-linear-gradient("
                  "120deg,currentColor 0 2px,transparent 2px 5px)}")
    if challengers or any(report.get(key) is not None for key in ("stop_review", "recency_review", "breadth_review")):
        style += _STOP_STYLE
    if report.get("paired_orders") is not None:
        from .paired_dashboard import PAIRED_STYLE, render_paired_orders

        if report["paired_orders"]["currency"] != currency:
            raise ValueError("Expected the same currency for paired orders and funded accounts")
        panels += render_paired_orders(report["paired_orders"])
        style += PAIRED_STYLE
    token = b64encode(sha256(_SCRIPT.encode()).digest()).decode()
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';
script-src 'sha256-{token}'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>StockLab | Funded order review</title><style>{style}</style></head><body>
<main><header><div><div class="brand">StockLab · Historical simulation</div>
<h1>Funded order review</h1></div><span class="pill">{kind}</span></header>
<p>{caption}</p>
<nav aria-label="Review controls">{_select('scenario', map(_scenario, cases))}{_select('account', map(_name, names))}</nav>
<noscript>Enable local JavaScript to switch from the first scenario and account.</noscript>
<div class="sr" id="selected" role="status"></div>
{panels}
<footer>Research only. Simulations cannot establish future performance or authorize trades.
Reservations are conditional. Splits can change share counts before an opening.
Unavailable results stay separate from zero returns.</footer></main>
<script>{_SCRIPT}</script></body></html>
"""


def write_order_dashboard(report, path: Path) -> None:
    """Create an offline summary without embedding individual offers, trades or paths."""
    from .study import _outside_forecast_book

    _outside_forecast_book(path)
    path = Path(path)
    if path.suffix.lower() != ".html":
        raise ValueError("Choose a new .html file for the order dashboard")
    if path.exists():
        raise FileExistsError("Choose a new order dashboard file")
    try:
        content = _page(report)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError):
        raise ValueError("Supply the complete funded order review") from None
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)
