"""Command line interface for Stock Pick Lab."""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import __version__
from .data import collect, read_bars
from .demo import DEMO_MARKETS, write_demo
from .replay import backtest
from .research import Market
from .server import serve
from .snapshot import capture, evaluate
from .setup import AGENTS, setup


def parser():
    root = argparse.ArgumentParser(prog="stock-pick-lab", description=__doc__)
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Generate synthetic daily bars")
    demo.add_argument("--output", type=Path, required=True)
    demo.add_argument("--market", choices=DEMO_MARKETS, default="india")
    importer = commands.add_parser("collect", help="Normalize local CSV exports")
    importer.add_argument("inputs", type=Path, nargs="+")
    importer.add_argument("--output", type=Path, required=True)
    importer.add_argument("--ticker", help="Assign EXCHANGE:SYMBOL to single-instrument files")
    install = commands.add_parser("setup", help="Preview or apply an agent project rule")
    install.add_argument("--agent", required=True, choices=AGENTS)
    install.add_argument("--project", type=Path, default=Path.cwd())
    install.add_argument("--apply", action="store_true")
    install.add_argument("--undo", action="store_true")
    for name, help_text in (
        ("overview", "Report coverage and market breadth"),
        ("screen", "Rank stocks and explain exclusions"),
        ("analyze", "Explain one listing in detail"),
        ("backtest", "Evaluate historical decisions"),
        ("capture", "Record the complete candidate set for a later comparison"),
        ("evaluate", "Score a recorded screen against subsequent bars"),
        ("serve", "Expose the configured data to an MCP client over stdio"),
    ):
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--data", required=True, type=Path, help="Local daily OHLCV CSV")
        sub.add_argument("--as-of", required=True, type=date.fromisoformat,
                         help="Completed session date YYYY-MM-DD in exchange time")
        sub.add_argument("--exchange", help="One venue, required for mixed files")
        sub.add_argument("--benchmark", help="Optional INDEX:SYMBOL in the same CSV")
        sub.add_argument("--min-turnover", type=float, default=0,
                         help="Minimum 20-day average close times volume in file units")
        if name == "capture":
            sub.add_argument("--output", required=True, type=Path)
        if name == "evaluate":
            sub.add_argument("--snapshot", required=True, type=Path)
        if name == "analyze":
            sub.add_argument("--ticker", required=True, help="EXCHANGE:SYMBOL")
        if name in {"screen", "backtest", "capture"}:
            sub.add_argument("--limit", type=int, default=5 if name == "screen" else 3)
        if name in {"backtest", "capture"}:
            sub.add_argument("--horizon", type=int, default=5)
            sub.add_argument("--cost-bps", type=float, default=20.0,
                             help="Total assumed round-trip cost in basis points")
    return root


def run(args):
    if args.command == "demo":
        return write_demo(args.output, args.market)
    if args.command == "collect":
        return collect(args.inputs, args.output, args.ticker)
    if args.command == "setup":
        return setup(args.project, args.agent, args.apply, args.undo)
    market = Market(read_bars(args.data), args.as_of, args.benchmark, args.exchange,
                    args.min_turnover)
    if args.command == "capture":
        return capture(market, args.output, args.limit, args.horizon, args.cost_bps)
    if args.command == "evaluate":
        return evaluate(market, args.snapshot)
    if args.command == "serve":
        return serve(market)
    if args.command == "overview":
        return market.overview()
    if args.command == "screen":
        return market.screen(args.limit)
    if args.command == "analyze":
        return market.analyze(args.ticker)
    if args.command == "backtest":
        return {"context": market.context(),
                **backtest(market, args.limit, args.horizon, args.cost_bps)}
    raise ValueError("Unknown command")


def main() -> int:
    args = parser().parse_args()
    try:
        result = run(args)
        if result is not None:
            print(json.dumps(result, indent=2, allow_nan=False))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
