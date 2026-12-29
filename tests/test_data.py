import datetime as dt
import json
import unittest
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory

from stock_pick_lab.data import Bar, collect, read_bars
from stock_pick_lab.research import Market

HEADER = "date,exchange,symbol,open,high,low,close,volume\n"
ROW = "2025-01-02,NSE,TEST,12,15,11,14,100\n"
UDIFF = (
    "TradDt,Sgmt,Src,FinInstrmTp,ISIN,TckrSymb,SctySrs,OpnPric,HghPric,"
    "LwPric,ClsPric,TtlTradgVol,FinInstrmNm\n"
)
SAMPLE = '2025-01-03,CM,NSE,STK,TEST1,TEST,EQ,14,15,11,12,90,"Test, Inc."\n'


class DailyCsvTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.output = self.folder / "daily.csv"

    def write(self, contents, name="test.csv"):
        path = self.folder / name
        path.write_text(contents, encoding="utf-8-sig")
        return path

    def test_sorted_normalized_and_venue_qualified(self):
        path = self.write(HEADER + ROW + ROW.replace("NSE", " bse ") +
                          "2025-01-01,INDEX,test-50,1,1,1,1,0\n")
        bars = read_bars(str(path))
        self.assertEqual([bar.key for bar in bars], ["INDEX:TEST-50", "BSE:TEST", "NSE:TEST"])
        self.assertEqual(bars[-1], Bar(dt.date(2025, 1, 2), "NSE", "TEST", 12, 15, 11, 14, 100))

    def test_invalid_csv_rejected_with_location(self):
        for bad in ("", HEADER, HEADER.replace("high", "Low") + ROW,
                    HEADER + ROW.rstrip() + ",10\n", HEADER + '"bad\n',
                    HEADER + ROW.replace("2025-01-02", "2025-02-29"),
                    HEADER + ROW.replace("2025-01-02", "20250102"),
                    HEADER + ROW.replace("NSE", "1LSE"), HEADER + ROW.replace("TEST", "=CMD"),
                    HEADER + ROW.replace("TEST", ""), HEADER + ROW.replace("12,", "nan,"),
                    HEADER + ROW.replace("15,", "inf,"), HEADER + ROW.replace("11,", "0,"),
                    HEADER + ROW.replace("11,", "13,"), HEADER + ROW.replace("14,", "16,"),
                    HEADER + ROW.replace(",100", ",-1"), HEADER + ROW.replace(",100", ",2.7")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "test.csv line"):
                read_bars(self.write(bad))

    def test_global_keys_preserve_exchange_and_leading_zeros(self):
        keys = ["XNAS:TEST", "XNYS:TEST", "XLON:A.B", "XTKS:9001", "XHKG:00003",
                "ALT_1-2:CLASS-A", "X:9", "Z" * 20 + ":TEST"]
        rows = "".join(ROW.replace("NSE,TEST", key.lower().replace(":", ",")) for key in keys)
        summary = collect([self.write(HEADER + rows)], self.output)
        self.assertEqual(summary["listings"], len(keys))
        self.assertEqual({b.key for b in read_bars(self.output)}, set(keys))

    def test_cross_market_csv_requires_a_selected_exchange(self):
        bars = read_bars(self.write(HEADER + ROW.replace("NSE", "XNAS") +
                                    ROW.replace("NSE", "XLON").replace("01-02", "01-03")))
        cutoff = dt.date(2025, 1, 3)
        with self.assertRaisesRegex(ValueError, "exchange"):
            Market(bars, cutoff)
        market = Market(bars, cutoff, exchange="XNAS")
        self.assertEqual(market.sessions, (dt.date(2025, 1, 2),))
        self.assertEqual(set(market.series), {"XNAS:TEST"})

    def test_invalid_exchange(self):
        for name in ("", "0", "X N", "_X", "N:Q", "A" * 21, "ß", "=CMD"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "invalid exchange"):
                read_bars(self.write(HEADER + ROW.replace("NSE", name)))

    def test_single_ticker_import_uses_raw_ohlc(self):
        header = "Date,Open,High,Low,Close,Adj Close,Volume\n"
        day = "2025-01-02,12,15,11,14,7,100\n"
        files = [self.write(header + day), self.write(header + day.replace("01-02", "01-03"), "d2.csv")]
        summary = collect(files, self.output, ticker="xnas:msft")
        self.assertEqual(summary["venues"], ["XNAS"])
        self.assertEqual(summary["listings"], 1)
        self.assertEqual([b.close for b in read_bars(self.output)], [14, 14])
        self.assertEqual([b.key for b in read_bars(self.output)], ["XNAS:MSFT", "XNAS:MSFT"])

    def test_single_ticker_cannot_relabel_or_use_adjusted_only(self):
        simple = "Date,Open,High,Low,Close,Volume\n2025-01-02,12,15,11,14,100\n"
        for ticker in ("XNAS", "XNAS:", "XNAS:XYZ:X", "XNAS:=ABC", "10:X", ""):
            with self.subTest(ticker=ticker), self.assertRaises(ValueError):
                collect([self.write(simple)], self.output, ticker=ticker)
        with self.assertRaises(ValueError):
            collect([self.write(simple)], self.output)
        for bad in (HEADER + ROW, UDIFF + SAMPLE, simple.replace("Close", "Adj Close"),
                    simple.replace("Volume", "Volume,Ticker").replace(",100", ",100,ABC")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                collect([self.write(bad)], self.output, ticker="XNAS:TEST")
        self.assertFalse(self.output.exists())
        collect([self.write(simple)], self.output, ticker="INDEX:DEMO_US")
        self.assertEqual(read_bars(self.output)[0].key, "INDEX:DEMO_US")

    def test_normalized_duplicates_keep_the_same_error(self):
        equivalent = "2025-01-02,nse,test,12.0,15,11,14.00,100.0\n"
        with self.assertRaises(ValueError) as error:
            read_bars(self.write(HEADER + ROW + equivalent))
        self.assertEqual(str(error.exception), "duplicate bar for NSE:TEST on 2025-01-02")

    def test_duplicate_reports_all_conflicting_fields_in_column_order(self):
        first = self.write(HEADER + ROW, "first.csv")
        second = self.write(HEADER + "2025-01-02,NSE,TEST,12,15,11,13,101\n", "second.csv")
        third = self.write(HEADER + "2025-01-02,NSE,TEST,13,16,10,14,100\n", "third.csv")
        expected = ("duplicate bar for NSE:TEST on 2025-01-02 "
                    "(different values for open, high, low, close, volume)")
        for paths in permutations((first, second, third)):
            with self.subTest(paths=paths):
                with self.assertRaises(ValueError) as error:
                    collect(list(paths), self.output)
                self.assertEqual(str(error.exception), expected)
                self.assertFalse(self.output.exists())

    def test_conflict_after_matching_rows_leaves_files_untouched(self):
        early = "2025-01-03,XNAS,EXAMPLE,103,105,101,102,98000\n"
        late = "2025-01-03,XNAS,EXAMPLE,103,105,101,104,98000\n"
        first = self.write(HEADER + early, "early.csv")
        second = self.write(HEADER + early, "copy.csv")
        third = self.write(HEADER + late, "late.csv")
        collect([first], self.output)
        original = {p: p.read_bytes() for p in (first, second, third, self.output)}
        with self.assertRaises(ValueError) as error:
            collect([first, second, third], self.output, reuse=True)
        self.assertEqual(str(error.exception), "duplicate bar for XNAS:EXAMPLE on 2025-01-03 "
                         "(different values for close)")
        for path, contents in original.items():
            self.assertEqual(path.read_bytes(), contents)

    def test_mixed_import(self):
        raw = self.write(UDIFF + SAMPLE + SAMPLE.replace("NSE", "BSE").replace(",EQ,", ",A,")
                         + SAMPLE.replace("NSE", "BSE").replace(",EQ,", ",B,").replace(",TEST,", ",A&B,")
                         + SAMPLE.replace(",EQ,", ",BE,") + SAMPLE.replace(",CM,", ",FO,")
                         + SAMPLE.replace(",STK,", ",OPT,") + SAMPLE.replace(",TEST,", ",TEST#,"))
        with self.assertRaises(ValueError):
            read_bars(raw)
        historical = self.write(HEADER + ROW, "prior.csv")
        summary = collect([raw, historical], self.output)
        json.dumps(summary)
        self.assertEqual(summary["rows"], 4)
        self.assertEqual(summary["skipped_rows"], 4)
        self.assertEqual(summary["venues"], ["BSE", "NSE"])
        self.assertEqual(summary["listings"], 3)
        self.assertEqual(summary["first_date"], "2025-01-02")
        self.assertEqual(summary["last_date"], "2025-01-03")
        self.assertEqual([b.key for b in read_bars(self.output)],
                         ["NSE:TEST", "BSE:A&B", "BSE:TEST", "NSE:TEST"])

    def test_import_failure_leaves_no_output(self):
        prior = self.write(HEADER + ROW, "prior.csv")
        for bad in (HEADER + ROW, UDIFF + SAMPLE.replace(",EQ,", ",BE,"),
                    UDIFF + SAMPLE + SAMPLE.replace("TEST1", "TEST2").replace("01-03", "01-04"),
                    UDIFF + SAMPLE.replace(",NSE,", ",XYZ,")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                collect([prior, self.write(bad)], self.output)
            self.assertFalse(self.output.exists())
        with self.assertRaises(ValueError):
            collect([], self.output)

    def test_never_overwrites_an_existing_file(self):
        path = self.write(HEADER + ROW)
        original = path.read_bytes()
        with self.assertRaises(FileExistsError):
            collect([path], path)
        self.assertEqual(path.read_bytes(), original)
        self.output.write_text("untouched", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            collect([path], self.output)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "untouched")
