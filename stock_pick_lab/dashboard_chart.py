"""Portable, script-free benchmark graphics for the dashboard and repository preview."""

from datetime import date
from html import escape
from math import ceil, floor, isfinite, log10

_SERIES = {
    "top_3": ("Top three", "#50e2bd", ""),
    "eligible_pool": ("Eligible pool", "#ffbe73", "8 5"),
    "benchmark": ("Benchmark", "#9baeff", "3 5"),
}
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def percent(value, *, signed=False):
    if value is None:
        return "—"
    if abs(value) >= 10000:
        return f"{value:.2e}%"
    return f"{value:+.2f}%" if signed and value else f"{value:.2f}%"


def _date(day):
    d = date.fromisoformat(day)
    return f"{d.day} {_MONTHS[d.month - 1]} {d.year}"


def _path(values):
    wealth = 1.
    path = [0.]
    for value in values:
        wealth *= max(0., 1 + value)
        path.append((wealth - 1) * 100)
    return path


def _plot(data):
    lines = {name: data["returns"][name] for name in _SERIES if data["returns"][name] is not None}
    dates = data["dates"]
    if any(len(v) != len(dates) for v in lines.values()):
        raise ValueError("Comparison dates and returns disagree")
    if not dates:
        return [], {}, "Insufficient history"
    if any(None in values for values in lines.values()):
        return dates, {k: [None if v is None else v * 100 for v in values] for k, values in lines.items()}, (
            "Five-session returns  /  gaps shown")
    return [data["start"], *dates], {k: _path(v) for k, v in lines.items()}, "Cumulative net return"


def _text(x, y, value, size=16, color="#c4d4e6", *, weight=400, anchor="start"):
    return (f'<text x="{x:g}" y="{y:g}" fill="{color}" font-size="{size}" font-weight="{weight}" '
            f'text-anchor="{anchor}">{escape(str(value))}</text>')


def _wide(parts, embedded):
    return ['<g class="wide">', *parts, "</g>"] if embedded else parts


def _chart(dates, lines, key, embedded):
    left, right, top, bottom = 106, 771, 219, 459
    all_values = [v for values in lines.values() for v in values if v is not None]
    if not all_values:
        message = _text(425, 343, "No complete observations", 19, anchor="middle")
        return f'<g class="plot">{message}</g>' if embedded else message
    high, low = max(0, max(all_values)), min(0, min(all_values))
    span = high - low
    if not isfinite(span) or not all(map(isfinite, all_values)):
        raise ValueError("Returns outside chart range")
    if span < .04:
        low, high = -.04, .04
    # Round the bounds outwards so a reader can see the full range including zero.
    unit = 10. ** floor(log10((high - low) / 4))
    step = next(s * unit for s in (1, 2, 2.5, 5, 10) if s * unit >= (high - low) / 4)
    lower, upper = floor(low / step), ceil(high / step)

    def x(i):
        return left + (right - left) * (i / (len(dates) - 1) if len(dates) > 1 else .5)

    def y(value):
        return top + (bottom - top) * ((upper - value / step) / (upper - lower))

    parts = ['<g class="plot">'] if embedded else []
    for i in range(lower, upper + 1):
        py = y(i * step)
        stroke = "#58728e" if i == 0 else "#284059"
        parts.append(f'<path d="M{left} {py:.2f}H{right}" stroke="{stroke}"/>')
        parts.append(_text(left - 13, py + 5, f"{i * step:.4g}%", 14, anchor="end"))
    labels = sorted({round(i * (len(dates) - 1) / 4) for i in range(5)})
    parts.extend(_wide([_text(x(i), bottom + 30, _date(dates[i]), 14, anchor="middle") for i in labels],
                       embedded))
    for k, values in reversed(list(lines.items())):
        name, color, dash = _SERIES[k]
        points = [None if v is None else f"{x(i):.2f},{y(v):.2f}" for i, v in enumerate(values)]
        path = "".join(("L" if i and points[i - 1] else "M") + p for i, p in enumerate(points) if p)
        if not path:
            continue
        if k == "top_3" and len(points) > 1 and all(None not in series for series in lines.values()):
            parts.append(f'<path d="{path}V{bottom}H{left}Z" fill="url(#{key}-glow)"/>')
        parts.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="{3.5 if not dash else 2.6}" '
                     f'stroke-dasharray="{dash or "none"}" stroke-linejoin="round" stroke-linecap="round">'
                     f'<title>{name}</title></path>')
        for i, v in enumerate(values):
            if v is not None and (i == len(points) - 1 or not points[i + 1] or (i and not points[i - 1])):
                parts.append(f'<circle cx="{x(i):.2f}" cy="{y(v):.2f}" r="4" fill="{color}"/>')
    if embedded:
        # Use just the endpoints at phone widths. The curves and grid are shared.
        parts.append('</g><g class="compact">')
        if len(dates) == 1:
            parts.append(_text(560, 548, _date(dates[0]), 42, anchor="middle"))
        else:
            parts.extend([_text(42, 548, _date(dates[0]), 42),
                          _text(1078, 548, _date(dates[-1]), 42, anchor="end")])
        parts.append("</g>")
    return "\n".join(parts)


def chart(data, context, key, *, embedded=False):
    """Keep the standalone SVG fixed. Inline graphics can reflow around a shared plot."""
    dates, lines, title = _plot(data)
    label = "SYNTHETIC DEMO" if context["data_kind"] == "synthetic_or_mixed" else "UNVERIFIED DATA"
    index = context["benchmark"] or "No index supplied"
    summary = data["summary"]
    n, wins = summary["completed"], summary["wins"]
    interval = summary["wilson_95_pct"]
    interval_text = f"95% Wilson  {interval[0]:.1f}–{interval[1]:.1f}%" if interval else "No resolved trades"
    end = "Window end " + data["dates"][-1] if data["dates"] else "No complete window"
    subtitle = f'{context["exchange"]}   /   {index}   /   {end}'
    description = (f'{label}. {subtitle}. {title}. {len(data["dates"])} five-session windows. '
                   f'{wins} profitable out of {n} completed. {summary["selected"]} selected, '
                   f'{summary["unfilled"]} unfilled, {summary["skipped"]} skipped, '
                   f'{summary["unresolved_before_entry"]} unresolved before entry, '
                   f'{summary["unresolved_after_entry"]} unresolved after entry. '
                   f'{summary["abstentions"]} dates without picks. Simulated results only.')
    parts = [
        ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1120 572" width="1120" height="572" '
         f'role="img" aria-labelledby="{key}-title {key}-desc" font-family="Segoe UI, Arial, sans-serif">'),
        f'<title id="{key}-title">StockLab · {escape(title)}</title>',
        f'<desc id="{key}-desc">{escape(description)}</desc>',
        (f'<defs><linearGradient id="{key}-glow" x1="0" x2="0" y1="0" y2="1">'
         '<stop stop-color="#3ad6b3" stop-opacity=".21"/><stop offset="1" stop-color="#3ad6b3" '
         'stop-opacity="0"/></linearGradient></defs>'),
    ]
    parts.extend(_wide([
        '<rect width="1120" height="572" rx="22" fill="#0e2036"/>',
        '<path d="M46 64V53M57 64V44M68 64V34" stroke="#50e2bd" stroke-width="7" stroke-linecap="round"/>',
        _text(86, 65, "StockLab", 30, "#ffffff", weight=700),
        _text(265, 62, subtitle, 18),
        '<rect x="892" y="29" width="194" height="43" rx="21" fill="#343541"/>',
        _text(989, 56, label, 15, "#ffd194", weight=700, anchor="middle"),
        '<path d="M36 99H1084M36 515H1084" stroke="#30455e"/>',
        _text(44, 147, title, 26, "#ffffff", weight=600),
        _text(773, 145, "Normal costs" if key == "normal" else "Doubled costs", 16, anchor="end"),
    ], embedded))
    parts.append(_chart(dates, lines, key, embedded))
    details = ['<rect x="827" y="121" width="257" height="370" rx="17" fill="#172e48"/>']
    legend = []
    for x, k in zip((45, 244, 466), _SERIES, strict=True):
        if data["returns"][k] is None:
            continue
        name, color, dash = _SERIES[k]
        details.append(f'<path d="M{x} 182h35" stroke="{color}" stroke-width="3" '
                       f'stroke-dasharray="{dash or "none"}"/>')
        details.append(_text(x + 44, 187, name, 16, "#e4edf8"))
        if embedded:
            legend.append(f'<span class="{k}">{name}</span>')
    net = percent(summary["total_return_pct"], signed=True)
    priced = f'{summary["complete_windows"]} of {len(data["dates"])} windows priced'
    drawdown = percent(summary["max_drawdown_pct"])
    for y, name, value, note in [
        (154, "Top three · net return", net, priced),
        (271, "Largest drawdown", drawdown, "At window closes"),
        (387, "Profitable trades", f"{wins} / {n}", interval_text),
    ]:
        details.extend([_text(849, y, name, 17), _text(847, y + 43, value, 34, "#ffffff", weight=600),
                        _text(849, y + 71, note, 15)])
    details.extend(['<path d="M849 239H1060M849 354H1060" stroke="#3a5068"/>',
                    _text(44, 550, f'{len(data["dates"])} five-session windows   /   {data["cost_label"]}', 16),
                    _text(1076, 550, "Historical simulation only", 16, anchor="end")])
    svg = "\n".join([*parts, *_wide(details, embedded), "</svg>"])
    if not embedded:
        return svg
    return f"""
<div class="compact" aria-hidden="true">
<div class="venue"><span>{escape(context["exchange"])} · {escape(index)}</span><b>{label}</b></div>
<h2>{escape(title)}</h2>
<div class="legend">{"".join(legend)}</div>
</div>
{svg}
<div class="compact">
<dl class="metrics">
<div><dt>Top three · net</dt><dd>{net}</dd></div>
<div><dt>Max drawdown</dt><dd>{drawdown}</dd></div>
<div class="wins"><dt>Profitable trades</dt><dd>{wins} / {n}</dd><dd>{interval_text}</dd></div>
</dl>
<div class="foot">{priced} · {escape(data["cost_label"])}</div>
</div>"""
