"""Aggregate close-time ranking comparisons for the offline order dashboard."""

import re
from datetime import date
from fractions import Fraction
from html import escape

from .order_dashboard import _number

_STATUS = {"insufficient_evidence": "Insufficient evidence", "failed": "Checks failed",
           "met_in_sample": "Checks met in sample"}

SALES_STYLE = """
.sales{margin-top:8px;border-top:1px solid #cddaea;padding-top:5px;overflow-wrap:anywhere}
.sales summary{color:#244cb7;cursor:pointer;font-size:14px;font-weight:650;padding:5px 0}
.sales summary:focus-visible{outline:3px solid #375ee6;outline-offset:2px}
.sales table{table-layout:fixed;width:100%;font-size:13px;margin:9px 0}
.sales caption{text-align:left;color:#465b75;font-size:13px}
.sales th:first-child{width:36%}
.sales th,.sales td{padding:4px 3px}
.sales p{font-size:13px;margin:6px 0}
.sales .gap{background:#eaf0ff;color:#173d98;padding:9px 11px;border-radius:8px}
"""

PAIRED_STYLE = SALES_STYLE + """
.paired-orders{margin:18px 0;break-inside:auto}
.paired-orders h3{margin:0}
.paired-orders h4,.paired-orders h5{margin:0;font-size:16px}
.paired-orders .po-horizon{border-top:1px solid #cddaea;padding-top:18px;margin:20px 0 10px}
.paired-orders .po-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin:10px 0 18px}
.paired-orders .po-card{background:#f3f6fc;padding:16px;border-radius:14px;min-width:0}
.paired-orders .po-depth{color:#244cb7;font-weight:700}
.paired-orders .po-mix{display:flex;height:9px;background:#d8e2ee;border-radius:6px;overflow:hidden;margin:9px 0}
.paired-orders .po-change{background:#375ee6}
.paired-orders .po-sort{background:#007c70}
.paired-orders .po-card p,.paired-orders .po-coverage{font-size:13px;margin:5px 0}
.paired-orders table{width:100%;table-layout:fixed;border-collapse:collapse;font-size:14px;margin:10px 0}
.paired-orders th,.paired-orders td{text-align:right;padding:6px 3px;vertical-align:top}
.paired-orders th:first-child{text-align:left;width:29%}
.paired-orders th{font-weight:600}
.paired-orders thead{color:#465b75;font-size:12px}
.paired-orders tbody tr{border-top:1px solid #cddaea}
.paired-orders td span{display:block;font-size:12px;font-weight:500;color:#465b75}
.paired-orders tbody tr:last-child{background:#e1ebff;color:#173d98;font-weight:700}
.paired-orders .po-gap{color:#844300;font-weight:600}
.paired-orders summary{cursor:pointer;font-size:13px;color:#244cb7;font-weight:600;padding:3px 0}
.paired-orders .po-guide{margin-top:8px}
.paired-orders summary:focus-visible{outline:3px solid #375ee6;outline-offset:2px}
@media(max-width:820px){.paired-orders .po-grid{grid-template-columns:minmax(0,1fr)}}
@media(max-width:430px){.paired-orders .po-card{padding:11px}.paired-orders table{font-size:13px}}
@media print{.paired-orders .po-card{break-inside:avoid;print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _count(n, maximum=None):
    if type(n) is not int or n < 0 or maximum is not None and n > maximum:
        raise ValueError("Inconsistent paired ranking counts")
    return n


def _plural(n, label):
    return f"{n:,} {label}{'' if n == 1 else 's'}"


def _signed_count(n):
    if type(n) is not int:
        raise ValueError("Expected a whole count")
    return f"{n:+,}" if n else "0"


def _floor(item, unknown):
    """Preserve strict thresholds even when a rounded amount would hide a small deficit."""
    amount = item["unknown_cash_floor"]
    exact = item.get("unknown_cash_floor_exact")
    if (amount is None) != (unknown == 0):
        raise ValueError("Inconsistent missing cash threshold")
    shown = _number(amount, signed=True)
    if exact is not None:
        if type(exact) is not str or not re.fullmatch(r"-?[0-9]+(?:/[1-9][0-9]*)?", exact):
            raise ValueError("Expected an exact cash threshold")
        ratio = Fraction(exact)
        if (ratio if type(amount) is int else float(ratio)) != amount:
            raise ValueError("Inconsistent exact cash threshold")
        if ratio.denominator != 1:
            return ("+" if ratio > 0 else "") + str(ratio)
        amount = ratio.numerator
    if type(amount) is int:
        return _signed_count(amount) + ".00"
    if amount is None:
        return "—"
    return shown if amount == round(amount, 2) else f"{amount:+}"


def _sale_rate(count, rate, bounds, sales):
    count = _count(count, sales)
    shown = _number(rate, suffix="%")
    if (rate is None) != (sales == 0) or rate is not None and not 0 <= rate <= 100:
        raise ValueError("Invalid observed rate")
    if bounds is None:
        limits = "Unavailable"
    else:
        lo, hi = bounds
        limits = f'{_number(lo, suffix="%")} to {_number(hi, suffix="%")}'
        if lo is None or hi is None or not 0 <= lo <= hi <= 100:
            raise ValueError("Invalid rate limits")
    return f"{count:,} of {sales:,} · {shown}", limits


def _hypothesis(result):
    if result is None:
        return "Unavailable"
    text = {"upper_below_80": "Even the upper bound falls short",
            "depends_on_missing": "Depends on missing outcomes",
            "lower_at_least_80": "Lower bound at least 80%"}
    if type(result) is not str or result not in text:
        raise ValueError("Unknown win bound category")
    return text[result]


def _sales_column(arm, archive):
    item = arm["observed"]
    sales, unknown = _count(item["sales"]), _count(item["unknown"])
    if sales != arm["completed"] or unknown != arm["unresolved"] + arm.get("pending", 0):
        raise ValueError("Individual sales disagree with list coverage")
    wins, limits = _sale_rate(item["wins"], item["win_pct"], item["win_bounds_pct"], sales)
    result = {"Net wins": wins, "Unknown outcomes": f"{unknown:,}", "Possible win rate": limits}
    if "win_bound_vs_80" in item:
        result["80% net win hypothesis"] = _hypothesis(item["win_bound_vs_80"])
    if not archive:
        if item["rises"] is None:
            rises, span = "Unavailable", "Unavailable"
        else:
            rises, span = _sale_rate(item["rises"], item["rise_pct"], item["rise_bounds_pct"], sales)
        result.update({"Price rises": rises, "Possible rise rate": span,
                       "Settled income": _number(item["settled_income"], signed=True)})
    result.update({"Profit factor": _number(item["profit_factor"]),
                   "Before fees": _number(item["pre_fee_cash"], signed=True),
                   "Fees": _number(item["charges"]),
                   "Recorded net": _number(item["net_cash"], signed=True),
                   "Net per sale": _number(item["mean_net_cash"], signed=True),
                   "Missing net must exceed": _floor(item, unknown)})
    return result


def _sensitivity(data, first, second, left, right):
    diff = data["difference"]["sensitivity"]
    shared = _count(diff["shared_unknown"], data["common_places"])
    a, b = (_count(diff[k]) for k in ("first_only_unknown", "second_only_unknown"))
    gap = second["wins"] - first["wins"]
    lo, hi = diff["win_gap_bounds"]
    if (first["unknown"] != shared + a or second["unknown"] != shared + b
            or diff["known_win_gap"] != gap or (lo, hi) != (gap - a, gap + b)):
        raise ValueError("Inconsistent win gap or shared outcomes")
    floor = _floor(diff, a + b)
    threshold = (f"<br>Unmatched net gap must exceed <b>{floor}</b> for {right} to beat {left} on total cash."
                 if a + b else "")
    return f"""<p class="gap"><b>{right} minus {left}</b><br>
Known win count gap {_signed_count(diff["known_win_gap"])} · Possible gap {_signed_count(lo)} to {_signed_count(hi)}
<br>Known cash gap {_number(diff["known_cash_gap"], signed=True)}{threshold}</p>
<p>Shared unknowns {shared:,} · {left} only {a:,} · {right} only {b:,}.
Shared picks cancel in both gaps.</p>"""


def sales_details(data, *, archive=False):
    """Optional disclosure for individual results, independent of the full date means."""
    a, b, left, right = (("control", "model", "Control", "Model") if archive else
                         ("price", "order", "Price rank", "Order-aware"))
    first, second = data[a], data[b]
    present = ("observed" in first, "observed" in second, "sensitivity" in data["difference"])
    if not any(present):
        return ""
    if not all(present):
        raise ValueError("Incomplete individual sale evidence")
    one, two = _sales_column(first, archive), _sales_column(second, archive)
    gaps = _sensitivity(data, first["observed"], second["observed"], left, right)
    floors = first["observed"]["unknown"] or second["observed"]["unknown"]
    if not floors:
        del one["Missing net must exceed"]
    rows = "".join(f'<tr><th scope="row">{key}</th><td>{value}</td><td>{two[key]}</td></tr>'
                   for key, value in one.items())
    note = (" For a positive total, each list’s missing sales must together exceed its threshold. Equality breaks even."
            if floors else "")
    unit = "Cash in minor units." if archive else "Price rises exclude fees and income."
    return f"""<details class="sales"><summary>Individual sales and missing outcomes</summary>
<table><caption>Each completed sale counts once. The main table averages dates.</caption>
<thead><tr><th scope="col">Measure</th><th scope="col">{left}</th><th scope="col">{right}</th></tr></thead>
<tbody>{rows}</tbody></table>{gaps}
<p>Wins require positive net cash. Profit factor divides gains by absolute losses. {unit}{note}</p>
<p>Ranges cover possible outcomes for missing sales and exclude confirmed nonfills.
They do not predict future results. Only submitted selections count toward the 80% comparison.
These bounds cannot verify accuracy.</p></details>"""


def _result(value, covered, dates, *, rate=False, delta=False):
    _count(covered, dates)
    shown = _number(value, signed=delta or not rate, suffix=(" pp" if delta else "%") if rate else "")
    if value is not None and (covered != dates or rate and not (-100 if delta else 0) <= value <= 100):
        raise ValueError("Unsupported ranking estimate")
    return f'<td>{shown}<span>{covered:,}/{dates:,} dates</span></td>'


def _annual(years, n):
    if not years:
        return ""
    if not all(type(year) is str and re.fullmatch("[0-9]{4}", year) for year in years):
        raise ValueError("Invalid paired signal year")
    rows, total = [], 0
    for year, row in sorted(years.items()):
        dates = _count(row["dates"], n)
        total += dates
        amounts = []
        for key in ("order", "difference"):
            case = row[key]
            if not dates or _count(case["cash_dates"], dates) < dates and case["mean_net_cash"] is not None:
                raise ValueError("Incomplete annual cash coverage")
            amounts.append(_number(case["mean_net_cash"], signed=True))
        rows.append(f'<p><b>{year} · {_plural(dates, "date")}</b> · '
                    f'Order-aware {amounts[0]} · difference {amounts[1]}</p>')
    if total != n:
        raise ValueError("Annual dates differ from the full comparison")
    return f'<details><summary>By signal year · Net cash per date</summary>{"".join(rows)}</details>'


def _comparison(data, n, depth, caption):
    changed = _count(data["changed_dates"], n)
    members = _count(data["membership_changed_dates"], changed)
    order_only = changed - members
    if (depth == 1 and order_only or _count(data.get("reorder_only_dates", order_only)) != order_only
            or data["price"]["selected_places"] != data["order"]["selected_places"]
            or data["price"]["empty_dates"] != data["order"]["empty_dates"]):
        raise ValueError("Mismatched ranked lists")
    shared = _count(data["common_places"])
    paired = data["paired_sales"]
    both = _count(paired["dates"], n)
    rows, counts = [], []
    for key, label in (("price", "Price rank"), ("order", "Order-aware")):
        arm = data[key]
        selected = _count(arm["selected_places"], n * depth)
        sales, refused, unknown = (_count(arm[k]) for k in ("completed", "unfilled", "unresolved"))
        empty = _count(arm["empty_dates"], n)
        sale_dates = _count(arm["sale_dates"], min(sales, n - empty))
        known = _count(arm["return_dates"], min(sale_dates, _count(arm["cash_dates"], n)))
        if (sales + refused + unknown != selected or not n - empty <= selected <= depth * (n - empty)
                or shared > selected or both > known):
            raise ValueError("Inconsistent paired ranking coverage")
        cash = _result(arm["mean_net_cash"], arm["cash_dates"], n)
        wins = _result(arm["mean_win_pct"], known, n, rate=True)
        rows.append(f'<tr><th scope="row">{label}</th>{cash}{wins}</tr>')
        counts.append(f'<p><b>{label}</b> · {selected:,} selected · {sales:,} completed · {refused:,} unfilled · '
                      f'{unknown:,} unresolved · {_plural(empty, "empty date")} · {_plural(sale_dates, "date")} with sales</p>')
    diff = data["difference"]
    cash = _result(diff["mean_net_cash"], diff["cash_dates"], n, delta=True)
    wins = _result(diff["mean_win_pp"], both, n, rate=True, delta=True)
    subset = ""
    if 0 < both < n:
        gap = paired["difference"]["mean_win_pp"]
        value = _number(gap, suffix=" pp", signed=True)
        if gap is not None and not -100 <= gap <= 100:
            raise ValueError("Invalid paired win difference")
        subset = f'<p class="po-gap">Win difference on {both:,}/{n:,} dates with complete sales on both lists only · {value}</p>'
    note = ""
    if diff["cash_dates"] > min(data[k]["cash_dates"] for k in ("price", "order")):
        note = '<p class="po-gap">Shared unknown amounts cancel in the cash difference only.</p>'
    return f"""<div class="po-mix" aria-hidden="true">
<i class="po-change" style="width:{100 * members / n:.4f}%"></i>
<i class="po-sort" style="width:{100 * order_only / n:.4f}%"></i></div>
<p><i class="key po-change" aria-hidden="true"></i>{_plural(members, "membership change")} ·
<i class="key po-sort" aria-hidden="true"></i>{order_only:,} order only · {n - changed:,} unchanged</p>
<table><caption class="sr">{caption}</caption>
<thead><tr><th scope="col">Ranking</th><th scope="col">Net cash / date</th><th scope="col">Mean win %</th></tr></thead>
<tbody>{''.join(rows)}<tr><th scope="row">Difference</th>{cash}{wins}</tr></tbody></table>
{note}{subset}<details><summary>Sale coverage · {_plural(shared, "shared place")}</summary>{''.join(counts)}</details>
{sales_details(data)}"""


def _period(period, horizon, label, currency):
    mature = _count(period["mature_dates"])
    unscored = _count(period["unscored_dates"], mature)
    n = mature - unscored
    counts = [f'{mature:,} mature', f'{unscored:,} unscored']
    for key, name in (("missing", "missing"), ("pending", "pending"), ("open", "open"),
                      ("outside_calendar", "outside calendar")):
        counts.append(f'{_count(period[key + "_dates"]):,} {name}')
    cards = []
    for depth in (1, 3):
        for key, cost in (("normal", "Normal costs"), ("doubled", "Doubled costs")):
            score = period[key][f"top_{depth}"]
            data = score["overall"]
            if _count(data["dates"]) != n:
                raise ValueError("Expected matching dates in both rankings")
            if n:
                caption = f"{horizon} · {label} · Top {depth} · {cost} · {currency}"
                body = _comparison(data, n, depth, caption)
                body += _annual(score["by_signal_year"], n)
                cards.append(f'<div class="po-card"><h5 class="line"><span class="po-depth">Top {depth}</span>'
                             f'{cost}</h5>{body}</div>')
    content = ('<div class="po-grid">' + "".join(cards) + '</div>' if n else
               '<p class="warning">No compared dates. Results are unavailable.</p>')
    return f'<h4>{label} · {_plural(n, "compared date")}</h4><p class="po-coverage">{" · ".join(counts)}</p>{content}'


def render_paired_orders(review: dict) -> str:
    """Display only validated aggregates for the original horizons and cost schedules."""
    before, currency = review["before"], review["currency"]
    if (type(before) is not str or date.fromisoformat(before).isoformat() != before
            or type(currency) is not str or not re.fullmatch("[A-Z]{3}", currency)):
        raise ValueError("Expected a comparison date and currency")
    blocks = []
    for key, horizon in (("swing", "Swing · 15 sessions"), ("positional", "Positional · 90 sessions")):
        group = review[key]
        status = _STATUS.get(group["status"])
        if not status:
            raise ValueError("Unknown paired order status")
        withheld = _count(group["withheld_dates"])
        blocks.append(f'<div class="line po-horizon"><h3>{horizon}</h3>'
                      f'<span class="pill">{status} · {_plural(withheld, "withheld date")}</span></div>')
        blocks.extend(_period(group[k], horizon, label, currency) for k, label in
                      (("released", "Released"), ("later", "Later")))
    return f"""<section class="paired-orders" aria-labelledby="paired-heading">
<div class="line"><h2 id="paired-heading">Did the order-aware ranking change the result?</h2>
<span class="pill">Isolated orders · {escape(currency)}</span></div>
<p>Both lists rank the same eligible stocks at the close. <b>Difference</b> is order-aware minus price rank.
Fractions show covered dates. A gap withholds the full mean.</p>
<p>Released windows ended before {escape(before)}. Later signals start on or after that date.</p>
<details class="po-guide"><summary>How to read the comparison</summary>
<p>The order-aware estimate uses the original price forecast and earlier costs.
Each simulated order has its own budget. Signal dates have equal weight.
Net cash includes zero for empty lists and unfilled orders. A date contributes a win percentage
only if every pick in a nonempty list sold. Count positive net profits as wins. Differences use
percentage points (pp).</p>
<p>The status tests the top three under both costs across signal years. Overlapping windows cannot
establish independent accuracy or funded account performance.</p></details>
{''.join(blocks)}</section>"""
