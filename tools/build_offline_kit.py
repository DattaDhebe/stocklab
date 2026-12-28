"""Build the StockLab 0.2.0 offline kit from a trusted public checkout and installed wheel."""

import argparse
import csv
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import os
import re
import stat
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

VERSION = "0.2.0"
STEM = f"stock_pick_lab-{VERSION}"
WHEEL = f"{STEM}-py3-none-any.whl"
NAME = f"StockLab-{VERSION}-offline"
SKILL = "skills/stock-pick-lab/SKILL.md"
PAGES = ("index.html", "es/index.html")
ASSETS = ("challenge/style.css", "challenge/replays.js", "challenge/card.js", "challenge/app.js")
PUBLIC = ("LICENSE", SKILL, "README.md", *("docs/" + name for name in PAGES + ASSETS))
MARKETS = {
    "us": ("XNAS", "INDEX:DEMO_US"),
    "india": ("NSE", "INDEX:NIFTY50"),
    "uk": ("XLON", "INDEX:DEMO_UK"),
    "japan": ("XTKS", "INDEX:DEMO_JP"),
}
DAY = "2025-12-31"
ROOT = Path.cwd()


def require(ok, why):
    if not ok:
        raise ValueError(why)


def local(value, staging=False):
    path = Path(value)
    require(not str(value).replace("\\", "/").startswith("//"), "Local paths only")
    if path.is_absolute():
        require(path.is_relative_to(ROOT), "Path outside the project")
        path = path.relative_to(ROOT)
    require(path.parts and not path.anchor and ".." not in path.parts, "Invalid project path")
    if staging:
        require(path.parts[0] in {".venv", "dist"}, "Stage inside .venv or dist")
    current = ROOT
    for part in path.parts:
        require(":" not in part and not part.endswith((".", " ")), "Invalid path component")
        current /= part
        mode = current.lstat()
        require(not stat.S_ISLNK(mode.st_mode) and not (
            getattr(mode, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ), "Links and reparse points are not allowed")
    require(current.resolve(strict=True) == current, "Path alias")
    return current


def public_text(data):
    text = data.decode("utf-8")
    require(not re.search(
        r"(?i)\x00|sourceMappingURL|file://|(?<![\w\\])[a-z]:[\\/]|/(?:Users|home|tmp|mnt)/"
        r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|github[_]pat_|gh[pousr]_[a-z0-9]{30,}|AKIA[A-Z0-9]{16}",
        text,
    ), "Unexpected path, source map, key or binary content")
    require(ROOT.as_posix().casefold() not in text.replace("\\", "/").casefold(), "Project path detected")
    return data.replace(b"\r\n", b"\n")


def sources():
    # Only tracked public files are eligible. Never collect a whole staging directory.
    tracked = subprocess.check_output(
        ["git", "ls-files", "-z", "--", *PUBLIC, "stock_pick_lab/*.py"],
        stderr=subprocess.DEVNULL, timeout=30,
    ).decode("utf-8").rstrip("\0").split("\0")
    require(set(PUBLIC) <= set(tracked), "Run from the public StockLab checkout root")
    sources = {}
    for name in tracked:
        require(name in PUBLIC or re.fullmatch(r"stock_pick_lab/[a-zA-Z_]\w*\.py", name),
                "Unexpected package file")
        path = local(name)
        require(path.is_file() and 0 < path.stat().st_size <= 2_000_000, "Invalid public source")
        sources[name] = public_text(path.read_bytes())
    return sources


def check_wheel(path, source):
    require(path.name == WHEEL and path.is_file() and 0 < path.stat().st_size <= 12_000_000,
            "Expected the public 0.2.0 pure Python wheel")
    require(importlib.metadata.version("stock-pick-lab") == VERSION, "Install the release wheel first")
    package = Path(importlib.util.find_spec("stock_pick_lab").origin).parent
    require(package.resolve() != ROOT / "stock_pick_lab", "Use an installed wheel, not an editable checkout")
    modules = {key for key in source if key.startswith("stock_pick_lab/")}
    require({f"stock_pick_lab/{p.name}" for p in package.glob("*.py")} == modules, "Installed module list differs")
    for name in modules:
        require(public_text((package.parent / name).read_bytes()) == source[name], "Installed source differs")

    # The release verifier checks the wheel directory, allowed paths, local headers,
    # size limits, RECORD, checksums and module pin without executing the archive.
    from stock_pick_lab import provenance, release

    raw = path.read_bytes()
    pin = provenance.implementation_pin()
    require(pin["release"] == VERSION and release._sources(raw, VERSION) == pin["sha256"],
            "Wheel implementation does not match this installation")
    info = STEM + ".dist-info/"
    with ZipFile(io.BytesIO(raw)) as wheel:
        files = {name: public_text(wheel.read(name)) for name in wheel.namelist()}
    require({key for key in files if key.startswith("stock_pick_lab/")} == modules and
            all(files[key] == source[key] for key in modules), "Wheel module mismatch")
    require(files[STEM + ".data/data/share/stock-pick-lab/" + SKILL] == source[SKILL], "Skill mismatch")
    require(source["LICENSE"].startswith(b"MIT License\n") and
            files[info + "licenses/LICENSE"] == source["LICENSE"], "MIT license mismatch")
    require(files[info + "METADATA"].partition(b"\n\n")[2].strip() == source["README.md"].strip(),
            "Wheel description differs from the public README")
    return raw


def challenge(source):
    files = {key: source["docs/" + key] for key in PAGES + ASSETS}
    for page, link in zip(PAGES, (b"es/", b"../"), strict=True):
        before = b'href="' + link + b'"'
        require(files[page].count(before) == 1, "Challenge language link changed")
        files[page] = files[page].replace(before, b'href="' + link + b'index.html"')
        prefix = "../" if page.startswith("es/") else ""
        for asset in ASSETS:
            require(f'"{prefix}{asset}"'.encode() in files[page], "Challenge asset missing")
    data = files["challenge/replays.js"].decode().split("const replays = ", 1)[1]
    return files, json.loads(data.strip().removesuffix(";"))


def cli(work, *args):
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-m", "stock_pick_lab", *args],
        cwd=work, stdin=subprocess.DEVNULL, capture_output=True, timeout=120, check=True,
    )
    return json.loads(result.stdout)


def encode(data):
    return (json.dumps(data, indent=2, allow_nan=False) + "\n").encode()


def examples(work, recorded):
    (work / "examples").mkdir()
    files, benchmarks = {}, {}
    for market, (venue, symbol) in MARKETS.items():
        name = f"examples/{market}.csv"
        demo = cli(work, "demo", "--market", market, "--output", name)
        require(demo["synthetic"] is True and demo["market"] == market and demo["exchange"] == venue and
                demo["benchmark"] == symbol and demo["sessions"] == 450 and demo["listings"] == 8 and
                demo["last_date"] == DAY, "Unexpected fictional market")
        data = public_text((work / name).read_bytes())
        rows = list(csv.DictReader(io.StringIO(data.decode("ascii"))))
        sessions = {row["date"] for row in rows}
        index = [row for row in rows if row["exchange"] == "INDEX"]
        require(len(rows) == 4050 and len(index) == len(sessions) == 450 and
                {row["date"] for row in index} == sessions and
                {row["symbol"] for row in index} == {symbol.split(":")[1]}, "Incomplete benchmark")
        files[name] = data
        benchmarks[market] = {"csv": name, "venue": venue, "benchmark": symbol, "sessions": 450}
    files["examples/benchmarks.json"] = encode({"synthetic": True, "as_of": DAY, "markets": benchmarks})
    context = None
    for bps, label in ((20, "baseline"), (40, "doubled")):
        result = cli(work, "backtest", "--data", "examples/us.csv", "--as-of", DAY,
                     "--benchmark", MARKETS["us"][1], "--limit", "3", "--horizon", "5",
                     "--cost-bps", str(bps))
        current = result["context"]
        require(current["data_kind"] == "synthetic_or_mixed" and current["as_of"] == DAY and
                current["exchange"] == "XNAS" and (context is None or context == current) and
                result["benchmark"]["ticker"] == MARKETS["us"][1] and
                result["benchmark"]["complete_windows"] == result["windows"] == 50 and
                result["round_trip_cost_bps"] == bps and result["horizon_sessions"] == 5 and
                result["limit"] == 3, "Unexpected replay conditions")
        context = current
        for key in ("picks", "watch_pool"):
            expected = recorded[str(bps)][key]
            actual = result[key]
            require(actual["wins"] == expected["wins"] and actual["resolved_trades"] == expected["trades"]
                    and actual["unresolved"] == 0 and len(expected["returns"]) == 51
                    and actual["total_return_pct"] == expected["returns"][-1], "Challenge replay mismatch")
        files[f"reports/us-{label}-{bps}bps.json"] = public_text(encode(result))
    return files


def guide():
    return f"""StockLab {VERSION}   |   Start here

Extract the whole folder first. Open index.html in a browser with JavaScript
enabled. Choose the round-trip cost, make your prediction and compare the
top three picks with the full watchlist. No installation or account required.
The challenge works offline. Links to the project and guides need internet.

En español
Extrae la carpeta completa y abre es/index.html en un navegador con JavaScript.
El reto funciona sin conexión. Cambia el coste de la operación y compara las
tres primeras acciones con el grupo completo. Todos los datos son ficticios.
Los ejemplos no predicen resultados futuros.

Explore the results
  reports/us-baseline-20bps.json    0.20% round trip
  reports/us-doubled-40bps.json     0.40% round trip

Both use the same 50 five-session periods. Only the cost changes. Read picks,
watch_pool and benchmark together. Compare wins over resolved_trades, net
total_return_pct and max_drawdown_pct. A high win rate can hide large losses.
Read the warnings before interpreting uncertainty or comparing performance.

Repeat it locally
Use a Python 3.11+ virtual environment. Run these commands in this folder.
Windows needs tzdata 2024.1 or newer installed in the environment beforehand.
Python, tzdata and optional MCP dependencies are not bundled.

python -m pip install --no-index ./{WHEEL}
python -I -m stock_pick_lab backtest --data examples/us.csv --as-of {DAY} --benchmark INDEX:DEMO_US --limit 3 --horizon 5 --cost-bps 20
python -I -m stock_pick_lab backtest --data examples/us.csv --as-of {DAY} --benchmark INDEX:DEMO_US --limit 3 --horizon 5 --cost-bps 40

Try another market
Each CSV includes eight fictional stocks and a fictional index. Match the
CSV to its benchmark in examples/benchmarks.json. Keep markets separate.
Regenerate a fresh file with one of us, india, uk or japan, for example

python -I -m stock_pick_lab demo --market japan --output fresh-japan.csv
python -I -m stock_pick_lab backtest --data fresh-japan.csv --as-of {DAY} --benchmark INDEX:DEMO_JP --limit 3 --horizon 5 --cost-bps 20

For an AI assistant, review {SKILL}. The instructions
do not install or connect tools. Try asking your assistant to read both
reports and explain whether win rate and total return rank the groups alike.

All prices, index levels and fills are fictional. Weekdays ignore exchange
holidays. These examples provide no evidence of real-world accuracy.
Research only. No orders are placed. See LICENSE for the MIT terms.
SHA256SUMS.txt lists file checksums for detecting accidental changes.
""".encode()


def build(wheel, output):
    require(sys.flags.isolated and sys.dont_write_bytecode, "Run Python with -I -B")
    folder = local(output, staging=True)
    target = folder / (NAME + ".zip")
    require(folder.is_dir() and not os.path.lexists(target), "Use an existing directory with no prior kit")
    path = local(wheel, staging=True)
    source = sources()
    files, recorded = challenge(source)
    files[WHEEL] = check_wheel(path, source)
    files["LICENSE"], files[SKILL] = source["LICENSE"], source[SKILL]
    files["GETTING-STARTED.txt"] = guide()
    with TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp)
        files.update(examples(work, recorded))
        files["SHA256SUMS.txt"] = "".join(
            f"{hashlib.sha256(data).hexdigest()}  {key}\n" for key, data in sorted(files.items())
        ).encode()
        stage = work / "kit.zip"
        with ZipFile(stage, "x") as archive:
            for key, data in sorted(files.items()):
                info = ZipInfo(f"{NAME}/{key}")
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
        with ZipFile(stage) as archive:
            require(archive.testzip() is None and len(archive.namelist()) == len(files), "Damaged kit")
        digest = hashlib.sha256(stage.read_bytes()).hexdigest()
        os.link(stage, target)  # Publish only the verified file, atomically refusing any existing name.
    print(f"{digest}  {target.name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", help=f"Installed {WHEEL} under .venv or dist")
    parser.add_argument("output", help="Existing output directory under .venv or dist")
    args = parser.parse_args()
    try:
        build(args.wheel, args.output)
    except ValueError as exc:
        parser.exit(1, f"Kit refused. {exc}\n")
    except (OSError, ImportError, AttributeError, KeyError, IndexError, TypeError,
            csv.Error, struct.error, zlib.error, BadZipFile, subprocess.SubprocessError):
        parser.exit(1, "Kit refused. Check the installed wheel, public sources and staging directories.\n")
