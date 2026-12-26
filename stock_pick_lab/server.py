"""Small, fixed-snapshot MCP surface. No file or network tools."""

from typing import Any

from .replay import backtest
from .research import Market


def serve(market: Market) -> None:
    try:
        from mcp.server.fastmcp import FastMCP
        from mcp.types import ToolAnnotations
    except ImportError as error:
        raise ValueError('Install the server extra with python -m pip install ".[mcp]"') from error

    server = FastMCP("Stock Pick Lab", log_level="WARNING", instructions=(
        "Use market_overview first. Quote the data date, scope and limitations. "
        "Ranks are not probabilities. Only report historical simulated results. "
        "Never place orders or treat synthetic data as market history."
    ))
    readonly = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                               idempotentHint=True, openWorldHint=False)

    @server.tool(annotations=readonly)
    def market_overview() -> dict[str, Any]:
        """Describe the configured exchange, data quality and market breadth at the last close."""
        return market.overview()

    @server.tool(annotations=readonly)
    def screen_stocks(limit: int = 5) -> dict[str, Any]:
        """Rank eligible listings, show up to 1–50 WATCH rows and summarize exclusions."""
        return market.screen(limit)

    @server.tool(annotations=readonly)
    def analyze_stock(ticker: str) -> dict[str, Any]:
        """Explain an EXCHANGE:SYMBOL, including rejection reasons or hypothetical stop and target."""
        return market.analyze(ticker)

    @server.tool(annotations=readonly)
    def backtest_picks(limit: int = 3, horizon: int = 5, cost_bps: float = 20.0) -> dict[str, Any]:
        """Replay 1–50 picks over 1–252 sessions with round-trip costs in basis points."""
        return {"context": market.context(), **backtest(market, limit, horizon, cost_bps)}

    server.run(transport="stdio")
