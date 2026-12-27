# StockLab

**Screen stocks from local CSV files and replay a strategy with different trading costs.** Use Python or connect an AI agent through MCP.

[**Try the challenge in English →**](https://dattadhebe.github.io/stocklab/) · [**Probar el reto en español →**](https://dattadhebe.github.io/stocklab/es/)

Do the three highest-ranked stocks still beat the full group when trading costs double? Compare two simulations using fictional prices. Solve three questions to download a result card or copy a summary with a link. Everything runs in your browser, with no sign-in or installation.

[Connect an agent](docs/agents.md) · [Import prices](docs/data.md) · [Screening rules](docs/method.md) · [Replay a strategy](docs/replay.md) · [MIT license](LICENSE)

Ask a question like this after connecting a local data file.

> Which stocks passed the screen at the last close? Explain why the top two ranked differently. Compare the top three with the full eligible group over five sessions. Then double the costs and tell me what changed.

StockLab reads daily prices and volume from local files. It works with exchange-qualified listings worldwide. Run one exchange at a time to keep dates, quote units and costs consistent. The Python CLI runs offline with the standard library. The optional [Model Context Protocol server](docs/agents.md) lets agents use the same calculations.

## Try a fictional market

Use Python 3.11 or newer in a virtual environment. The repository is named `stocklab`. The CLI is `stock-pick-lab` and the Python module is `stock_pick_lab`.

```sh
git clone https://github.com/DattaDhebe/stocklab.git
cd stocklab
python -m pip install ".[mcp]"
stock-pick-lab demo --market us --output demo.csv
stock-pick-lab overview --data demo.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US
stock-pick-lab screen --data demo.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US --limit 3
stock-pick-lab analyze --ticker XNAS:ALPHA --data demo.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US
stock-pick-lab backtest --data demo.csv --as-of 2025-12-31 --benchmark INDEX:DEMO_US --limit 3 --horizon 5 --cost-bps 20
```

For the CLI alone, install with `python -m pip install .`. Analysis commands return JSON. The demo generates eight fictional stocks, one benchmark and 450 weekdays. The example screen above has four eligible and four excluded listings. The replay has 50 complete five-session windows. These numbers help you verify the installation. All prices in the demo are synthetic.

## Choose a market

| Example | Demo option | Listing | Benchmark |
| --- | --- | --- | --- |
| United States | `--market us` | `XNAS:ALPHA` | `INDEX:DEMO_US` |
| United Kingdom | `--market uk` | `XLON:ALPHA` | `INDEX:DEMO_UK` |
| Japan | `--market japan` | `XTKS:ALPHA` | `INDEX:DEMO_JP` |
| India | `--market india` | `NSE:ALPHA` | `INDEX:NIFTY50` |

These are examples. Bring your own exchange code and authorized data using the [CSV guide](docs/data.md). It covers single-symbol exports, multi-exchange files and Indian UDiFF bhavcopies. A screen needs at least 200 sessions. If multiple exchanges are present, choose one with `--exchange`. Use a consistent currency and price basis within that venue.

## Connect Codex, Claude Code or another MCP client

Follow the [connection instructions](docs/agents.md) to register the local server. The client launches the command below using absolute executable and file paths.

```sh
stock-pick-lab serve --data demo.csv --exchange XNAS --as-of 2025-12-31 --benchmark INDEX:DEMO_US
```

| Agent tool | What it returns |
| --- | --- |
| `market_overview` | Data cutoff, exchange, coverage and breadth above the 50- and 200-session averages |
| `screen_stocks` | Ranked watchlist, component scores and reasons for exclusion |
| `analyze_stock` | Trend, momentum, volatility, volume, benchmark strength and hypothetical risk levels |
| `backtest_picks` | After-cost hit rate, sample size, drawdown, uncertainty and comparisons with the eligible pool and benchmark |

The agent can query only the snapshot chosen at startup. Its tools cannot submit orders or change the source files. Tool output may be sent to the client's model provider. Check your data permissions first.

For reusable instructions, install the [agent skill](skills/stock-pick-lab/SKILL.md) or preview a project rule with `stock-pick-lab setup --agent codex`. Add `--apply` to write the rule. See [setup and undo](docs/agents.md#optional-project-instructions) for other clients.

## Check whether the ranking helped

1. Review the [screening rules](docs/method.md). A relative rank is meaningful only within the eligible group. An empty watchlist is a valid result.
2. Compare the picks with all eligible stocks at the same dates, then repeat with higher costs. Look at unresolved outcomes and spare cash alongside hit rate. See [how to read a replay](docs/replay.md).
3. [Save a dated screen](docs/snapshots.md) before the next session. Evaluate it later with additional observations. Preserve failed and unselected listings.

This is a research tool. It has no bundled live feeds, certified exchange calendars, automatic FX or corporate-action adjustments, trained prediction model or broker connection. Verify data quality and market-specific costs. A historical simulation cannot establish a future return.

## Develop

[Help a first-time user troubleshoot overlapping CSV files](https://github.com/DattaDhebe/stocklab/issues/2) · [Project roadmap](https://github.com/DattaDhebe/DattaDhebe/blob/main/ROADMAP.md)

```sh
python -m pip install ".[mcp]"
python -m unittest discover -s tests -v
```

Keep local prices and account information out of contributions. Include a small fictional example and a regression test for each change to a calculation. Document any change to the screening or replay rules.

Created by [Datta Dhebe](https://github.com/DattaDhebe). Released under the [MIT license](LICENSE).

**Sponsor StockLab** · [Monthly](https://github.com/sponsors/DattaDhebe) · [One-time](https://github.com/sponsors/DattaDhebe?frequency=one-time) · [Brave Rewards (BAT)](https://github.com/DattaDhebe#brave-rewards)
