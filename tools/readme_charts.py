"""Rebuild the two README figures and accessible results from the four fictional CSV demos."""

import argparse
from datetime import date
from html import escape
from math import ceil, floor, isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from stock_pick_lab.dashboard import _simulate
from stock_pick_lab.dashboard_chart import _plot
from stock_pick_lab.data import read_bars
from stock_pick_lab.demo import write_demo
from stock_pick_lab.research import Market

ROOT = Path(__file__).resolve().parents[1]
MARKETS = {"us": "United States", "uk": "United Kingdom", "japan": "Japan", "india": "India"}
COSTS = {"normal": 20, "doubled": 40}
MONTH = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
START = "<!-- demo-results:start -->"
END = "<!-- demo-results:end -->"


def signed(x):
    return f"{x:+.2f}".replace("-", "−")


def stamp(value):
    d = date.fromisoformat(value)
    return f"{d.day} {MONTH[d.month - 1]}"


def runs():
    data = {}
    with TemporaryDirectory() as folder:
        for name in MARKETS:
            path = Path(folder) / f"{name}.csv"
            demo = write_demo(path, name)
            market = Market(read_bars(path), date.fromisoformat(demo["last_date"]), demo["benchmark"])
            cases = _simulate(market, COSTS["normal"], None)
            for key, case in cases.items():
                dates, lines, _ = _plot(case)
                top = case["summary"]
                if (top["unresolved"] or top["complete_windows"] != len(dates) - 1
                        or top["matched_windows"] != len(dates) - 1 or any(None in v for v in lines.values())
                        or case["cost_label"] != f"{COSTS[key]} bp round trip"):
                    raise ValueError("Review the new coverage or cost assumptions before graphing")
                for policy, path_values in lines.items():
                    if not isclose(path_values[-1], case["books"][policy]["total_return_pct"], abs_tol=1e-5):
                        raise ValueError("Return path and final result disagree")
                case["dates"], case["lines"] = dates, lines
                case["edge"] = lines["top_3"][-1] - lines["eligible_pool"][-1]
            data[name] = cases
    if any(row["dates"] != data["us"]["normal"]["dates"] for cases in data.values() for row in cases.values()):
        raise ValueError("Demo windows no longer align")
    return data


def text(x, y, value, size=19, color="ink", weight=500, anchor="start"):
    return (f'<text x="{x}" y="{y}" class="{color}" font-size="{size}" '
            f'font-weight="{weight}" text-anchor="{anchor}">{escape(str(value))}</text>')


def canvas(title, desc, height):
    return [('<svg xmlns="http://www.w3.org/2000/svg" role="img" aria-labelledby="title desc" '
            f'viewBox="0 0 920 {height}" width="920" height="{height}" font-family="Segoe UI,Arial,sans-serif">'),
            f'<title id="title">{escape(title)}</title><desc id="desc">{escape(desc)}</desc>',
            """<style>
.bg{fill:#0c2036}.ink{fill:#f3f8ff}.muted{fill:#c0d0e1}.grid{stroke:#304961}.axis{stroke:#7188a0}
.a{fill:#47e1bf}.b{fill:#ffc276}.line-a{stroke:#47e1bf}.line-b{stroke:#ffc276}
text{font-variant-numeric:tabular-nums}
@media (prefers-color-scheme:light){
.bg{fill:#f1f6fb}.ink{fill:#102940}.muted{fill:#405b76}.grid{stroke:#d3e1ee}.axis{stroke:#8399ae}
.a{fill:#007765}.b{fill:#994700}.line-a{stroke:#007765}.line-b{stroke:#994700}}
</style>""",
            f'<rect class="bg" width="920" height="{height}" rx="20"/>',
            text(34, 42, "STOCKLAB     /     FICTIONAL PRICES", 16, "muted", 700),
            text(34, 89, title, 32, weight=700)]


def header(rows, dates):
    end = date.fromisoformat(dates[-1])
    rows.append(text(886, 42, f"{stamp(dates[0])} – {stamp(dates[-1])} {end.year}", 18, "muted", anchor="end"))


def curve(cases):
    dates = cases["normal"]["dates"]
    series = [case["lines"]["top_3"] for case in cases.values()]
    desc = " ".join(f"{COSTS[k]} basis points round trip. Net return {signed(c['lines']['top_3'][-1])}%. "
                    f"{c['summary']['wins']} of {c['summary']['completed']} fills profitable."
                    for k, c in cases.items())
    rows = canvas("US top three · Cumulative net return", desc, 492)
    header(rows, dates)
    lo, hi = floor(min(map(min, series)) / 5) * 5, ceil(max(map(max, series)) / 5) * 5
    step = 5 * max(1, ceil((hi - lo) / 25))

    def x(i):
        return 85 + 687 * i / (len(dates) - 1)

    def y(v):
        return 353 - 195 * (v - lo) / (hi - lo)

    for tick in range(lo, hi + 1, step):
        at = y(tick)
        color = "axis" if tick == 0 else "grid"
        rows.extend([f'<path d="M85 {at:.1f}H772" class="{color}"/>',
                     text(71, round(at + 6), f"{tick}%", 17, "muted", anchor="end")])
    for i in (0, round((len(dates) - 1) / 4), len(dates) // 2, round(3 * (len(dates) - 1) / 4), len(dates) - 1):
        rows.append(text(round(x(i)), 382, stamp(dates[i]), 17, "muted", anchor="middle"))
    for j, (key, case) in enumerate(cases.items()):
        name, offset = ("a", 34) if not j else ("b", 276)
        dash = ' stroke-dasharray="8 6"' if j else ""
        coords = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(series[j]))
        at = y(series[j][-1])
        rows.extend([f'<path d="M{offset} 121h32" class="line-{name}" stroke-width="4"{dash}/>',
                     text(offset + 44, 127, f"{COSTS[key]} bp round trip", 19, name, 650),
                     text(886, 127, f"{len(dates)-1} five-session windows", 18, "muted", anchor="end") if not j else "",
                     (f'<polyline points="{coords}" class="line-{name}" fill="none" stroke-width="3.6" '
                     f'stroke-linejoin="round"{dash}/>'), f'<circle cx="772" cy="{at:.1f}" r="5" class="{name}"/>',
                     text(891, round(at + 7), signed(series[j][-1]) + "%", 21, name, 700, "end")])
    rows.append('<path d="M34 405H886" class="grid"/>')
    normal, doubled = (c["summary"] for c in cases.values())
    values = (("Profitable fills", "wins", lambda v: str(v)),
              ("Win rate", "hit_rate_pct", lambda v: f"{v:.1f}%"),
              ("Max drawdown", "max_drawdown_pct", lambda v: f"{v:.2f}%"))
    for i, (label, key, fmt) in enumerate(values):
        start = 34 + 293 * i
        rows.append(text(start, 432, label, 17, "muted"))
        for j, row in enumerate((normal, doubled)):
            v = fmt(row[key]) + (f" / {row['completed']}" if key == "wins" else "")
            rows.append(text(start + 145 * j, 468, v, 23, "ab"[j], 700))
        rows.append(text(start + 111, 466, "→", 22, "muted"))
    return "\n".join([*rows, "</svg>", ""])


def comparison(data):
    desc = " ".join(f"{MARKETS[k]} {signed(v['normal']['edge'])} and {signed(v['doubled']['edge'])} "
                    "percentage points at 20 and 40 basis points." for k, v in data.items())
    rows = canvas("Top three minus the eligible pool", desc, 393)
    header(rows, data["us"]["normal"]["dates"])
    rows.append(text(34, 123, "Difference in cumulative return, percentage points", 19, "muted"))
    scale = ceil(max(abs(c["edge"]) for pair in data.values() for c in pair.values())) or 1
    for j, (key, fee) in enumerate(COSTS.items()):
        pivot = 370 + 339 * j
        rows.append(text(pivot, 164, f"{fee} bp round trip", 19, "ink", 650, "middle"))
        for multiplier in (-1, 0, 1):
            axis = pivot + 105 * multiplier
            color = "grid" if multiplier else "axis"
            rows.extend([f'<path d="M{axis} 182V350" class="{color}" stroke-width="1.4"/>',
                         text(axis, 375, str(scale * multiplier), 16, "muted", anchor="middle")])
        for i, (market, cases) in enumerate(data.items()):
            value = cases[key]["edge"]
            at = 202 + i * 43
            if not j:
                rows.append(text(34, at + 7, MARKETS[market], 19, weight=600))
            start = pivot + 105 * min(0, value) / scale
            width = 105 * abs(value) / scale
            color = "a" if value >= 0 else "b"
            end = start + width + 8 if value >= 0 else start - 8
            rows.extend([f'<rect x="{start:.1f}" y="{at-9}" width="{width:.1f}" height="18" rx="3" class="{color}"/>',
                         text(round(end), at + 7, signed(value), 19, color, 700, "start" if value >= 0 else "end")])
    return "\n".join([*rows, "</svg>", ""])


def results(data):
    lines = [START, "", "| Demo | Cost | Top three | Pool | Index | Profitable fills | Max drawdown |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for name, cases in data.items():
        for key, c in cases.items():
            values = " | ".join(signed(c["lines"][k][-1]) + "%" for k in ("top_3", "eligible_pool", "benchmark"))
            row = c["summary"]
            lines.append(f"| {MARKETS[name]} | {COSTS[key]} bp | {values} | {row['wins']} / {row['completed']} "
                         f"| {row['max_drawdown_pct']:.2f}% |")
    return "\n".join([*lines, "", END])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Fail on any stale chart or result table")
    mode.add_argument("--write", action="store_true", help="Update the two figures and the marked table")
    args = parser.parse_args()
    data = runs()
    readme = ROOT / "README.md"
    source = readme.read_text(encoding="utf-8")
    if source.count(START) != 1 or source.count(END) != 1 or source.index(START) > source.index(END):
        raise ValueError("Expected a single demo results block")
    assets = ROOT / "docs" / "assets"
    files = {assets / "trading-costs.svg": curve(data["us"]), assets / "market-comparison.svg": comparison(data),
             readme: source.split(START)[0] + results(data) + source.split(END)[1]}
    for path, content in files.items():
        if path.suffix == ".svg":
            ElementTree.fromstring(content)
        if path.exists() and path.read_text(encoding="utf-8") == content:
            continue
        if args.check:
            raise SystemExit(f"Stale results in {path.name}. Run python -m tools.readme_charts --write")
        path.write_text(content, encoding="utf-8", newline="\n")
    print(f"Verified {len(data)} fictional markets across {len(COSTS)} cost settings.")


if __name__ == "__main__":
    main()
