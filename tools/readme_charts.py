"""Rebuild the README table and offline replay from the four fictional CSV demos."""

import argparse
import json
from datetime import date
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.dashboard import _simulate
from stock_pick_lab.dashboard_chart import _plot
from stock_pick_lab.data import read_bars
from stock_pick_lab.demo import write_demo
from stock_pick_lab.research import Market

ROOT = Path(__file__).resolve().parents[1]
MARKETS = {"us": "United States", "uk": "United Kingdom", "japan": "Japan", "india": "India"}
COSTS = {"normal": 20, "doubled": 40}
SERIES = {"top": "top_3", "pool": "eligible_pool", "index": "benchmark"}
START = "<!-- demo-results:start -->"
END = "<!-- demo-results:end -->"
SCRIPT = '<script id="replay-data" type="application/json">'


def _scenario(case, fee):
    dates, lines, _ = _plot(case)
    top = case["summary"]
    windows = len(dates) - 1
    if (windows < 1 or set(lines) != set(SERIES.values()) or top["unresolved"]
            or top["complete_windows"] != windows or top["matched_windows"] != windows
            or case["pairs"]["eligible_pool"]["matched_windows"] != windows
            or case["cost_label"] != f"{fee} bp round trip"):
        raise ValueError("Review the new coverage or cost assumptions before graphing")
    result = {}
    for name, policy in SERIES.items():
        if any(x is None or not isfinite(x) for x in case["returns"][policy]):
            raise ValueError("Expected a complete series of finite returns")
        # Use the same precision as the replay engine, after compounding.
        path = [round(x, 6) for x in lines[policy]]
        if path[-1] != case["books"][policy]["total_return_pct"]:
            raise ValueError("Return path and final result disagree")
        result[name] = path
    result.update(wins=top["wins"], fills=top["completed"], drawdown=top["max_drawdown_pct"])
    return dates, result


def runs():
    dates = None
    markets = {}
    with TemporaryDirectory() as folder:
        for key, name in MARKETS.items():
            path = Path(folder) / f"{key}.csv"
            demo = write_demo(path, key)
            market = Market(read_bars(path), date.fromisoformat(demo["last_date"]), demo["benchmark"])
            cases = _simulate(market, COSTS["normal"], None)
            if cases.keys() != COSTS.keys():
                raise ValueError("Expected normal and doubled costs")
            markets[key] = {"name": name}
            for setting, fee in COSTS.items():
                current, markets[key][setting] = _scenario(cases[setting], fee)
                if dates is None:
                    dates = current
                    if dates != sorted(set(dates)) or any(date.fromisoformat(d).isoformat() != d for d in dates):
                        raise ValueError("Expected increasing ISO dates")
                elif current != dates:
                    raise ValueError("Demo windows no longer align")
    return {"dates": dates, "markets": markets}


def results(data):
    lines = [START, "", "| Demo | Cost | Top three | Pool | Index | Profitable fills | Max drawdown |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for market in data["markets"].values():
        for setting, fee in COSTS.items():
            case = market[setting]
            values = " | ".join(f"{case[key][-1]:+.2f}%" for key in SERIES).replace("-", "−")
            lines.append(f"| {market['name']} | {fee} bp | {values} | {case['wins']} / {case['fills']} "
                         f"| {case['drawdown']:.2f}% |")
    return "\n".join([*lines, "", END])


def _table(source, data):
    if source.count(START) != 1 or source.count(END) != 1 or source.index(START) > source.index(END):
        raise ValueError("Expected a single demo results block")
    newline = "\r\n" if "\r\n" in source else "\n"
    return source.split(START)[0] + results(data).replace("\n", newline) + source.split(END)[1]


def _embed(source, data):
    before, marker, tail = source.partition(SCRIPT)
    old, end, after = tail.partition("</script>")
    if not marker or not end or "<" in old or SCRIPT in after:
        raise ValueError("Expected a single replay data script")
    payload = json.dumps(data, separators=(",", ":"), allow_nan=False)
    return before + marker + payload.replace("<", r"\u003c").replace(">", r"\u003e") + end + after


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Fail if the embedded replay or results table is stale")
    mode.add_argument("--write", action="store_true", help="Refresh the embedded replay and marked table")
    args = parser.parse_args()
    data = runs()
    changes = {}
    for path, render in ((ROOT / "README.md", _table), (ROOT / "docs" / "replay.html", _embed)):
        source = path.read_bytes().decode("utf-8")
        updated = render(source, data)
        if source != updated:
            changes[path] = updated
    if args.check and changes:
        names = ", ".join(path.name for path in changes)
        raise SystemExit(f"Stale results in {names}. Run python -m tools.readme_charts --write")
    for path, content in changes.items():
        path.write_bytes(content.encode("utf-8"))
    print(f"Verified {len(data['markets'])} fictional markets across {len(COSTS)} cost settings.")


if __name__ == "__main__":
    main()
