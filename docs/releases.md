# StockLab v0.2.0

StockLab now lets you follow a stock from its first forecast through a simulated sale. You can see when repeated calls make a result look better, how much of a projected gain fees consume and which stocks a model kept or rejected.

## Try it in three steps

1. **Explore the benchmark.** Download [StockLab-0.2.0-offline.zip](https://github.com/DattaDhebe/stocklab/releases/download/v0.2.0/StockLab-0.2.0-offline.zip), extract the entire folder and open `index.html`. Switch between English and Spanish. Predict whether the top three still beat the watchlist when costs double. No Python installation is needed for the browser challenge.
2. **Reproduce the example.** Activate a fresh Python 3.11+ virtual environment and run the commands below. Open `stocklab.html` and compare return, drawdown, the benchmark and completed trades. Use `uk`, `india` or `japan` for another fictional market in a fresh directory.
3. **Check a prediction.** Follow the [forecast walkthrough](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/picks.md) or [connect an agent](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/agents.md). Ask which stocks changed direction after a new report, what would invalidate the entry and how often earlier calls made money after costs.

```sh
python -m pip install "https://github.com/DattaDhebe/stocklab/releases/download/v0.2.0/stock_pick_lab-0.2.0-py3-none-any.whl"
stocklab dashboard --demo us
```

For agent support, download the wheel, then run `python -m pip install "./stock_pick_lab-0.2.0-py3-none-any.whl[mcp]"` in its folder. The browser challenge works offline. Windows CLI installations require time zone data. Optional Python dependencies are separate downloads.

## What changed since v0.1.0

- [Compare original and revised calls](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/horizons.md#check-the-stocks-each-model-kept). Inspect first calls per issuer alongside repeated signals, separate price direction from profit and compare probability errors on the same completed sales. Check equally weighted dates and unresolved cases before drawing conclusions.
- [Inspect the shortlist](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/order_review.md). Trace changes in rank, lot size, projected costs and available cash across simulated portfolios. Compare the accounts at a shared close.
- [Check the evidence](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/sales.md). Follow a purchase back to the forecast, review corporate actions and inspect incomplete price or exit records. An unresolved sale remains visible.
- [Review risk](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/portfolio_risk.md). See how a proposed holding moved with existing positions and whether enough prior returns were available to compare them.

## Upgrading

Keep each existing study with its original wheel, dependencies, inputs and receipts. Start a separate book for the new version. Use [verify-release](https://github.com/DattaDhebe/stocklab/blob/v0.2.0/docs/snapshots.md) to match a saved record to the implementation used to produce it. Both `stocklab` and `stock-pick-lab` remain available.

All bundled prices and fills are fictional. The examples test software behavior. **Real-world stock-picking accuracy remains unverified.** StockLab places no orders and makes no return guarantees. Free under the MIT license.
