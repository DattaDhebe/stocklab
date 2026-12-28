"""Aggregate historical purchase comparisons for the offline order dashboard."""

import re
from datetime import date
from math import isfinite

_ARMS = (("chosen", "Profit rank"), ("reference", "Direction rank"), ("uniform", "Uniform draw"))
_COSTS = (("normal", "Normal costs"), ("doubled", "Doubled costs"))
_STYLE = """
<style>
.purchase-choices{margin:18px 0;break-inside:auto}
.purchase-choices .pc-head{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.purchase-choices .pc-unit{background:#e7efff;color:#2549ae;border-radius:20px;padding:4px 12px;font-weight:650}
.purchase-choices .pc-period{border-top:1px solid #d8e2ee;margin-top:20px;padding-top:16px}
.purchase-choices .pc-period p{margin:4px 0 0;font-size:13px}
.purchase-choices .pc-group{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin-top:12px}
.purchase-choices .pc-case{background:#f1f5fc;padding:15px;border-radius:13px;min-width:0}
.purchase-choices h4{font-size:16px;margin:0}
.purchase-choices .pc-head span{font-size:13px}
.purchase-choices .pc-gap{color:#844300;font-weight:650}
.purchase-choices table{width:100%;table-layout:fixed;border-collapse:collapse;margin-top:10px;font-size:14px}
.purchase-choices td,.purchase-choices th{padding:7px 0;text-align:right;vertical-align:middle}
.purchase-choices th:first-child{text-align:left;width:30%}
.purchase-choices th:last-child{width:23%}
.purchase-choices thead th{font-size:12px;color:#465b75}
.purchase-choices tbody tr{border-top:1px solid #d4deed}
.purchase-choices tbody th{font-weight:550}
.purchase-choices tbody tr:first-child th{color:#2549ae;font-weight:700}
.purchase-choices .pc-bar{display:block;position:relative;background:#d8e2ee;height:8px;border-radius:4px;margin:5px 0}
.purchase-choices .pc-bar:after{content:"";position:absolute;top:-2px;bottom:-2px;left:50%;border-left:1px solid #314864}
.purchase-choices .pc-bar i{position:absolute;top:0;height:100%;background:#007c70;border-radius:3px}
.purchase-choices .pc-bar i.pc-loss{background:#b4402c}
.purchase-choices .pc-case dl{font-size:13px;margin-top:6px}
.purchase-choices .pc-case dd{margin:0;text-align:right}
.purchase-choices .pc-case p.pc-range{border-top:1px solid #c6d4e7;padding-top:10px;font-weight:650}
.purchase-choices .pc-caption{position:absolute;width:1px;height:1px;clip-path:inset(50%);overflow:hidden}
@media(max-width:800px){.purchase-choices .pc-group{grid-template-columns:minmax(0,1fr)}}
@media(max-width:430px){.purchase-choices .pc-case{padding:12px}.purchase-choices table{font-size:13px}}
@media print{.purchase-choices .pc-period{break-inside:avoid;print-color-adjust:exact;-webkit-print-color-adjust:exact}}
</style>
"""


def _value(x, low=None, high=None):
    if (type(x) not in (int, float) or not isfinite(x)
            or low is not None and x < low or high is not None and x > high):
        raise ValueError("Invalid purchase comparison value")
    return x


def _validate(data):
    fields = ("dates", "listings", "choice_dates", "changed_dates", "complete_dates", "incomplete_dates")
    if any(type(data[key]) is not int or data[key] < 0 for key in fields):
        raise ValueError("Invalid purchase comparison count")
    n, complete = data["choice_dates"], data["complete_dates"]
    if (not data["changed_dates"] <= n <= data["dates"] or data["listings"] < 4 * n
            or complete + data["incomplete_dates"] != n or (data["winner_bounds"] is None) != (n == 0)):
        raise ValueError("Inconsistent purchase comparison counts")
    for key in ("mean_cash", "winner_frequency"):
        values = data[key]
        if values["cash"] != (0 if complete else None) or isinstance(values["cash"], bool):
            raise ValueError("Unexpected cash baseline")
        limits = (0, 1) if key == "winner_frequency" else (None, None)
        for name, _ in _ARMS:
            if complete:
                _value(values[name], *limits)
            elif values[name] is not None:
                raise ValueError("Purchase estimates require a complete choice date")


def _signed(x, places):
    if not x:
        return f"{0:.{places}f}"
    if abs(x) < .5 * 10 ** -places or abs(x) >= 1e10:
        return f"{x:+.3g}"
    return f"{x:+,.{places}f}"


def _row(label, amount, frequency, scale):
    width = abs(amount) / scale * 50 if scale else 0
    left = 50 - width if amount < 0 else 50
    tone = "pc-loss" if amount < 0 else "pc-gain"
    return f"""<tr><th scope="row">{label}</th><td><b>{_signed(amount, 2)}</b>
<span class="pc-bar" aria-hidden="true"><i class="{tone}" style="left:{left:.4f}%;width:{width:.4f}%"></i></span>
</td><td>{frequency * 100:.1f}%</td></tr>"""


def _bounds(values):
    parts = []
    for key, label in (("reference", "vs direction"), ("uniform", "vs uniform")):
        low, high = values["chosen_minus_" + key]
        if _value(low, -1, 1) > _value(high, -1, 1):
            raise ValueError("Reversed winner frequency bounds")
        parts.append(f'<div class="pc-head"><dt>{label}</dt>'
                     f'<dd>{_signed(low * 100, 1)} to {_signed(high * 100, 1)} pp</dd></div>')
    return '<p class="pc-range">Win frequency difference · All choice dates</p><dl>' + "".join(parts) + "</dl>"


def _count(number, singular):
    return f"{number:,} {singular}{'' if number == 1 else 's'}"


def _overlap(info, sales, dates):
    if info is None:
        return ""
    groups = info.get("profit_first") if isinstance(info, dict) else None
    if not isinstance(groups, dict) or not {"first", "repeat"} <= groups.keys():
        raise ValueError("Missing profit rank overlap counts")
    n, windows = info.get("qualifying_dates"), info.get("disjoint_windows")
    if (type(n) is not int or type(windows) is not int or not 0 <= windows <= n <= dates
            or bool(n) != bool(windows)):
        raise ValueError("Inconsistent purchase window counts")
    first, repeat = groups["first"], groups["repeat"]
    fields = ("offers", "wins", "completed", "unknown", "no_fill")
    for group in (sales, first, repeat):
        if (not isinstance(group, dict) or any(type(group.get(k)) is not int or group[k] < 0 for k in fields)
                or group["wins"] > group["completed"]
                or group["offers"] != group["completed"] + group["unknown"] + group["no_fill"]):
            raise ValueError("Inconsistent issuer offer counts")
    if (not n <= sales["offers"] <= 3 * n
            or any(first[k] + repeat[k] != sales[k] for k in fields)):
        raise ValueError("Issuer groups disagree with profit rank sales")
    if not n:
        return ""
    rows = []
    for label, group in (("First", first), ("Repeat", repeat)):
        completed = group["completed"]
        result = (f'{_count(group["wins"], "win")} in {_count(completed, "sale")}' if completed
                  else "No completed sales")
        rows.append(f'<div class="pc-head"><dt>{label} offers ({group["offers"]:,})</dt><dd>{result}</dd></div>')
    period = f'{_count(windows, "disjoint window")} across {_count(n, "qualifying date")}'
    return f'<dl>{"".join(rows)}</dl><p>{period}</p>'


def _card(title, cost, case, scale, currency):
    data, sales = case["purchase"], (case.get("sales") or {}).get("profit_first")
    overlap = _overlap(case.get("overlap"), sales, data["dates"])
    n, complete = data["choice_dates"], data["complete_dates"]
    missing = data["incomplete_dates"]
    color = "pc-gap" if missing else ""
    if not n:
        result = "<p>No choice dates. At least four eligible listings are needed.</p>"
    elif not complete:
        result = "<p>No complete choice dates. Cash and winner frequency are unavailable.</p>"
    else:
        rows = "".join(_row(label, data["mean_cash"][key], data["winner_frequency"][key], scale)
                       for key, label in _ARMS)
        result = f"""<table><caption class="pc-caption">{title} · {cost} · Complete choice dates</caption>
<thead><tr><th scope="col">Selection</th><th scope="col">{currency} / slot</th>
<th scope="col">With a win</th></tr></thead><tbody>{rows}</tbody></table>"""
    if n:
        result += _bounds(data["winner_bounds"])
    if sales is not None and data["dates"]:
        wins, completed, unknown = (sales[k] for k in ("wins", "completed", "unknown"))
        if (not all(type(k) is int for k in (wins, completed, unknown))
                or not 0 <= wins <= completed or unknown < 0 or completed + unknown > 3 * data["dates"]):
            raise ValueError("Inconsistent sale counts")
        result += (f'<p class="pc-range"><b>Profit rank across all mature dates</b></p>'
                   f'<p>{_count(wins, "win")} in {_count(completed, "completed sale")} · {unknown:,} unresolved</p>'
                   f'{overlap}')
    return f"""<div class="pc-case"><div class="pc-head"><h4>{cost}</h4>
<span class="{color}">{complete:,} complete · {missing:,} incomplete</span></div>
<p>{_count(data['dates'], 'date')} · {_count(data['listings'], 'listing')} · {_count(n, 'choice date')} · {data['changed_dates']:,} changed</p>
{result}</div>"""


def _period(title, cases, currency):
    scores = [cases[key]["purchase"] for key, _ in _COSTS]
    for data in scores:
        _validate(data)
    scale = max((abs(data["mean_cash"][key]) for data in scores if data["complete_dates"]
                 for key, _ in _ARMS), default=0)
    cards = "".join(_card(title, label, cases[key], scale, currency) for key, label in _COSTS)
    return f'<div class="pc-period"><h3>{title}</h3><div class="pc-group">{cards}</div></div>'


def render_choices(review: dict) -> str:
    """Show the aggregates alone, independent of the dashboard's account selector."""
    before, currency = review["before"], review["currency"]
    if (type(before) is not str or date.fromisoformat(before).isoformat() != before
            or type(currency) is not str or not re.fullmatch("[A-Z]{3}", currency)):
        raise ValueError("Expected a review date and currency")
    groups = [
        (f"{name} · {label}", review[horizon][period])
        for horizon, name in (("swing", "Swing · 15 sessions"), ("positional", "Positional · 90 sessions"))
        for period, label in (("released", "Released"), ("later", "Later"))
    ]
    panels = "".join(_period(title, cases, currency) for title, cases in groups)
    timing = ""
    if any(cases[key].get("overlap") is not None for _, cases in groups for key, _ in _COSTS):
        timing = ("<p>Each first offer reserves its issuer through the scheduled end, even after a refusal or early sale. "
                  "Further offers for that issuer count as repeats during the window, even across periods. "
                  "Windows for different issuers can still overlap.</p>")
    return f"""{_STYLE}<section class="purchase-choices" aria-label="Historical purchase comparison">
<div class="pc-head"><h2>Top three by profit probability</h2><span class="pc-unit">Net cash per slot · {currency}</span></div>
<p>Each order has a separate budget. On dates with four or more eligible stocks, compare the three
highest profit estimates with the direction ranking and a uniform draw without replacement.</p>
<p><b>With a win</b> counts complete dates with at least one profitable sale. Even a list with
a winner can lose money. The uniform row shows the expected result.</p>
<p>Released windows ended before {before}. Later signals start on or after that date.
Changed counts dates when the lists differed. Complete dates carry equal weight.</p>
<p>Ranges include incomplete dates and show possible differences in win frequency
in percentage points (pp). Sales counts cover all mature dates in each period.</p>{timing}{panels}</section>"""
