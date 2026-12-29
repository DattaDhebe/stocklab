# Bring your own daily bars

Start with completed sessions from a source you can use for research. The importer works offline. It reads local CSVs and writes a new file, leaving the originals in place. Keep licensed data outside the repository.

Preserve the decimal values and quote units supplied by the source. CSV
prices and decimal numbers in evidence, forecast and review files must
round-trip through Python's float representation. For example, `100.0100`
is accepted as `100.01`. A price of `100.000000000000001` would become
`100` and is rejected. Numeric tokens converted to floats have a
128-character limit. If a file fails, check the original quote
precision and the exporter before using it in a replay.

Use `collect --reuse` to repeat a normalization job safely. An identical existing output returns zero added rows and a count of matching rows. Changed output, duplicate source keys or conflicting listing identities stop the import. Keep each revision separately. The return object reconciles source rows with additions, skipped rows, existing duplicates and unresolved rows. A failed import writes no replacement.

CSV drops listing lineage, revision and receipt times, trading rules, cost schedules and action evidence. For time-sensitive claims use the [evidence format](evidence.md). Provider integrations can produce this format from authorized local exports. The agent server never loads provider code or fetches a file named by a client.

## Try one exchange first

Generate a fictional US dataset and screen its eight stocks.

```sh
stock-pick-lab demo --market us --output us.csv
stock-pick-lab screen --data us.csv --as-of 2025-12-31 --exchange XNAS --benchmark INDEX:DEMO_US
```

| Demo option | Exchange | Benchmark |
| --- | --- | --- |
| `india` (default) | `NSE` | `INDEX:NIFTY50` |
| `us` | `XNAS` | `INDEX:DEMO_US` |
| `uk` | `XLON` | `INDEX:DEMO_UK` |
| `japan` | `XTKS` | `INDEX:DEMO_JP` |

Every price and volume in these files is generated, including the index values. The calendar uses 450 weekdays ending on 2025-12-31 and ignores exchange holidays. The demo detector looks for distinctive sample stock symbols and exact rows from the first five sessions. Changing symbols or trimming history can remove those clues. Keep demo files separate from market history.

## Canonical CSV

Use UTF-8, a comma separator and these eight columns. Here are three fictional records for one trading day.

```csv
date,exchange,symbol,open,high,low,close,volume
2025-01-02,XNAS,EXAMPLE,100,104,99,103,125000
2025-01-02,XNAS,SAMPLE-B,101,104,100,102,42000
2025-01-02,INDEX,DEMO50,1000,1015,995,1011,0
```

- Each row represents one exchange, symbol and session date in `YYYY-MM-DD` format. Use the exchange session date, even when your system clock uses a different time zone.
- Supply an exchange identifier such as `XNAS`, `XNYS`, `XLON`, `XTKS`, `XHKG`, `NSE` or `BSE`. The code must start with an ASCII letter. It accepts up to 20 ASCII letters, digits, underscores and hyphens. The importer validates the format only. Reserve `INDEX` for benchmarks.
- A listing on two exchanges yields two separate histories. The importer does not identify common issuers. Use unique names for each benchmark.
- Symbols start with a letter or digit and have up to 32 ASCII characters. Letters, digits, periods, hyphens, underscores and ampersands are accepted. Exchange and symbol are uppercased.
- Prices must be finite and between `1e-8` and `1e12`. Open and close must fall within the day's range. Use one consistent currency and adjustment method throughout.
- Volume is a non-negative whole number of shares up to 18 digits. Use zero for an index with no volume. Missing volume is an error.

## Import a single stock or index

For a CSV containing one instrument, use `--ticker` to assign its identity. The importer accepts the following format, with `Adj Close` optional.

```csv
Date,Open,High,Low,Close,Adj Close,Volume
2025-01-02,100,104,99,103,98.7,125000
```

```sh
stock-pick-lab collect msft-export.csv --ticker XNAS:MSFT --output msft.csv
stock-pick-lab collect local-index.csv --ticker INDEX:US_BROAD --output benchmark.csv
stock-pick-lab collect msft.csv benchmark.csv --output prices.csv
```

The six required headers are case-insensitive. Column order may vary. Other columns are ignored, including `Adj Close`. The importer uses `Close` directly with `Open`, `High` and `Low` to avoid mixing adjustment bases. If your source provides only adjusted close, obtain a consistent OHLC series before proceeding. Supply `--ticker` only for files without an existing symbol or exchange column. If you pass several files with that flag, every row gets the same identifier.

## Merge multiple sessions

```sh
stock-pick-lab collect day1.csv day2.csv benchmark.csv --output daily.csv
stock-pick-lab collect daily.csv day3.csv --output daily-v2.csv
```

Shell-expanded file lists also work. The importer sorts by session, exchange and symbol. A duplicate key on the same day, even with identical values, stops the import. Validate the reported row count, skipped rows, venues and date range before screening. The listing count excludes indices.

### Fix a duplicate bar

Save these fictional exports as `early.csv` and `late.csv` in the repository root.

`early.csv`

```csv
date,exchange,symbol,open,high,low,close,volume
2025-01-02,XNAS,EXAMPLE,100,104,99,103,125000
2025-01-03,XNAS,EXAMPLE,103,105,101,102,98000
```

`late.csv`

```csv
date,exchange,symbol,open,high,low,close,volume
2025-01-03,XNAS,EXAMPLE,103,105,101,102,98000
2025-01-06,XNAS,EXAMPLE,102,107,102,106,112000
```

Try merging them with a new output filename.

```sh
python -m stock_pick_lab collect early.csv late.csv --output merged.csv
```

The import stops before creating `merged.csv`.

```json
{"error": "duplicate bar for XNAS:EXAMPLE on 2025-01-03"}
```

Look up `2025-01-03,XNAS,EXAMPLE` in both files. Compare all four prices and the volume. If any values differ, check the original data source to determine which bar to keep.

Here the rows match exactly. Copy `late.csv` to `late-clean.csv`. In the copy, remove only the January 3 row, keeping the header and the January 6 row. Leave both originals intact.

```sh
python -m stock_pick_lab collect early.csv late-clean.csv --output merged.csv
```

Check for `"rows": 3` in the summary. The merged file has one bar each for January 2, 3 and 6.

If you repeat the corrected command, choose a fresh output name such as `merged-v2.csv`. StockLab leaves an existing `merged.csv` untouched. Both a duplicate input row and an existing output file return exit code `2`, so check the JSON message on standard error before editing any rows.

### Check conflicting prices

Copy `late.csv` to `late-revised.csv` and change only the January 3 close from `102` to `104`. Keep both original exports.

```sh
python -m stock_pick_lab collect early.csv late-revised.csv --output revised.csv
```

```json
{"error": "duplicate bar for XNAS:EXAMPLE on 2025-01-03 (different values for close)"}
```

StockLab lists the fields that differ across all copies of the first duplicate bar. It stops before writing output, even with `--reuse`. Check the provider's record for that session and confirm both exports use the same adjustment basis. Keep the verified row in a working copy and retry. If you cannot verify the close, leave the conflict unresolved.

## Working across exchanges

For files with multiple stock venues, run one screen per market. Select the matching benchmark explicitly.

```sh
stock-pick-lab demo --market uk --output uk.csv
stock-pick-lab collect us.csv uk.csv --output combined.csv
stock-pick-lab screen --data combined.csv --as-of 2025-12-31 --exchange XNAS --benchmark INDEX:DEMO_US
stock-pick-lab screen --data combined.csv --as-of 2025-12-31 --exchange XLON --benchmark INDEX:DEMO_UK
```

Each run uses only the selected exchange's observed session dates. Match the local trading calendar, time zone and price basis of your benchmark to those of your stocks. The software does no currency or quote-unit conversion. Set any turnover floor in the file's quote units times shares. For example, a numeric floor expressed in pence is 100 times the equivalent floor in pounds. Keep each run consistent even if a single exchange quotes instruments in several currencies.

## India adapter for NSE and BSE bhavcopies

For cash-market UDiFF **final** files, extract the CSVs first. Pass them to `collect` alongside any canonical files. Check the exchange's data terms and the session date inside each file. The importer reads the contents and does not infer dates, source or final status from filenames.

| Canonical field | UDiFF column |
| --- | --- |
| Session and exchange | `TradDt`, `Src` |
| Symbol | `TckrSymb` |
| Open, high, low and close | `OpnPric`, `HghPric`, `LwPric`, `ClsPric` |
| Volume | `TtlTradgVol` |

The filter keeps rows with `Sgmt=CM`, `FinInstrmTp=STK` and `SctySrs=EQ` on NSE or `A` or `B` on BSE. It skips tickers ending in `#` to keep alternate lines separate. These are deliberately narrow filters. A series change may produce a gap. A matching row can still represent a fund or a different security type. Check the security master before building an ordinary-share universe.

An unsupported source or a file with no matching rows stops the import. If a nonempty `ISIN` changes for the same listing across UDiFF rows in a single run, review the change before combining the history. Canonical CSVs do not retain ISIN, series or company identifiers. Keep the original exports for later checks.

## Before measuring performance

Check price and volume adjustments for splits, bonuses, dividends and other actions. Verify the trading calendar, missing bars, delistings, ticker changes and the benchmark's price basis. Include the full eligible universe available on each historical date. Selecting only today's survivors can distort historical results. The importer never fills gaps or adjusts prices.

## Format references

- [NSE daily and historical reports](https://www.nseindia.com/all-reports)
- [BSE bhavcopy downloads](https://www.bseindia.com/markets/MarketInfo/BhavCopy.aspx)
- [UDiFF guidance hosted by NSE](https://nsearchives.nseindia.com/web/sites/default/files/inline-files/UDiFF%20guidance%20document_Ver1.0.pdf)
- [BSE group A and B classification](https://www.bseindia.com/downloads/About/file/Criteria_for_Group_A.pdf)
