"""Historical top-three comparisons use only the original decision and local costs."""

import unittest
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal, localcontext

from stock_pick_lab.choice_screen import freeze_choices
from stock_pick_lab.economics import _size, _terms
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.horizons import fictional_models, freeze_horizons
from stock_pick_lab.research import protection_levels
from tests.test_evidence import fixture


def _symbols(letters):
    return tuple("XNAS:" + letter for letter in letters)


class ChoiceScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = fixture(count=255)
        original = data["bars"][::2]
        for letter in "ABCDEF":
            ticker = "XNAS:" + letter
            data["listings"].append(dict(data["listings"][0], ticker=ticker, issuer=letter,
                                         lot_size=100 if letter == "F" else 1))
            data["bars"].extend(dict(b, ticker=ticker, issuer=letter) for b in original)
        day = date.fromisoformat(data["sessions"][-1]["date"])
        cls.view = view = Evidence(_Manifest(data), day, None).market(selector="full")
        candidates = {r["ticker"]: r for r in view.candidates(254)}
        models = fictional_models(view.sessions[-2])
        cls.source = []
        for rank, (ticker, profit) in enumerate(zip((*_symbols("FDECBA"), "XNAS:007.A"),
                                                  (.92, .2, .63, .67, .65, .65, .98), strict=True), 1):
            row = candidates[ticker]
            model = models["models"]["swing"]
            model.update(profit=[profit] + [0] * 6, sale_rise=[.99] + [0] * 6, profit_weight=1, sale_rise_weight=1)
            estimate = freeze_horizons(models, [row], [ticker])[0]
            bars = [view.series[ticker][d] for d in view.sessions[-15:]]
            cls.source.append(dict(row, levels=protection_levels(bars, 3), screen_rank=rank,
                                   direction_probability=(6 - rank) / 10 if rank <= 6 else None,
                                   horizons={k: estimate[k] for k in ("swing", "positional")}))

    def setUp(self):
        self.rows = deepcopy(self.source)
        self.terms = {k: _terms(self.view, None, 100000, n) for n, k in enumerate(("normal", "doubled"), 1)}

    def choose(self, name="swing", capital=100000):
        return freeze_choices(self.view, self.rows, name, self.terms, capital)

    def test_filtering_before_or_after_the_cut_and_reranking_both_populations(self):
        result = self.choose()
        self.assertEqual(self.rows, self.source)
        self.assertEqual(result["ranking"], {"pool": _symbols("FDECBA"), "reference": _symbols("FDE"),
                                             "chosen": _symbols("FCA")})
        self.assertEqual(result["purchase"], {"pool": _symbols("ECBA"), "reference": _symbols("ECB"),
                                              "chosen": _symbols("CAB")})
        self.assertEqual(result["after_cut"], _symbols("E"))
        self.assertEqual(result["excluded"], {"missing_direction": 1, "size_below_lot": 1, "below_prior": 1})
        for cost, schedule in self.terms.items():
            plans = result["plans"][cost]
            self.assertEqual(tuple(plans), result["ranking"]["pool"])
            for row in self.rows[:-1]:
                self.assertEqual(plans[row["ticker"]], _size(self.view, row, self.view.as_of, schedule,
                                                             Decimal(10000), Decimal(500)))

    def test_doubled_cost_refusals_do_not_change_the_ordinary_list(self):
        result = self.choose(capital=1262)
        self.assertEqual(result["purchase"]["chosen"], _symbols("CAB"))
        for ticker in result["purchase"]["pool"]:
            self.assertEqual(result["plans"]["normal"][ticker]["quantity"], 1)
            self.assertEqual(result["plans"]["doubled"][ticker]["quantity"], 0)

    def test_exact_probabilities_beat_ticker_ties_even_under_low_precision(self):
        self.rows[4]["horizons"]["swing"]["profit_probability_exact"] = "0.65" + "0" * 100 + "1"
        with localcontext(prec=3):
            result = self.choose()
        self.assertEqual(result["ranking"]["chosen"], _symbols("FCB"))
        self.assertEqual(result["purchase"]["chosen"], _symbols("CBA"))

    def test_exact_profit_and_sale_rise_determine_purchase_eligibility(self):
        # The displayed probabilities round to the prior and to one half.
        self.rows[1]["horizons"]["swing"].update(
            profit_probability=.32, profit_probability_exact="0.32000000000000001",
            sale_rise_probability=.5, sale_rise_probability_exact="0.5", judgment="kept")
        self.rows[2]["horizons"]["swing"].update(
            profit_probability=.4, profit_probability_exact="0.4",
            sale_rise_probability=.5, sale_rise_probability_exact="0.49999999999999999", judgment="below_half")
        self.rows[3]["horizons"]["swing"].update(sale_rise_probability=.6, sale_rise_probability_exact="0.6",
                                                judgment="profit_above_sale_rise")
        result = self.choose()
        self.assertEqual(result["after_cut"], _symbols("D"))
        self.assertEqual(result["purchase"]["pool"], _symbols("DBA"))
        self.assertEqual(result["excluded"]["profit_above_sale_rise"], 1)
        self.assertEqual(result["excluded"]["below_half"], 1)

    def test_missing_profit_sorts_after_zero_and_never_passes_the_purchase_filter(self):
        for row in self.rows[:5]:
            forecast = row["horizons"]["swing"]
            forecast.update(profit_probability=None, sale_rise_probability=None, expected_gross=None,
                            feature_id=None, judgment="abstained")
            del forecast["profit_probability_exact"], forecast["sale_rise_probability_exact"]
        self.rows[5]["horizons"]["swing"].update(profit_probability=0, profit_probability_exact="0",
                                                judgment="below_prior")
        result = self.choose()
        self.assertEqual(result["ranking"]["chosen"], _symbols("ABC"))
        self.assertEqual(result["purchase"]["pool"], ())
        self.assertEqual(result["excluded"]["abstained"], 5)

    def test_positional_judgments_and_empty_screens_are_separate(self):
        self.assertEqual(self.choose("positional")["purchase"]["chosen"], ())
        self.rows.sort(key=lambda row: row["ticker"])
        for rank, row in enumerate(self.rows, 1):
            row.update(screen_rank=rank, direction_probability=None)
        abstained = self.choose()
        self.assertEqual(abstained["excluded"], {"missing_direction": len(self.rows)})
        self.assertEqual(abstained["ranking"]["chosen"], ())
        self.assertEqual(abstained["plans"], {"normal": {}, "doubled": {}})
        self.rows.clear()
        result = self.choose()
        self.assertEqual(result["excluded"], {})
        self.assertEqual(result["ranking"]["pool"], ())
        self.assertEqual(result["after_cut"], ())
        self.assertEqual(result["plans"], {"normal": {}, "doubled": {}})

    def test_reject_duplicate_owners_changed_signals_and_disordered_screens(self):
        for change in ({"ticker": "XNAS:F"}, {"issuer": "F"}, {"screen_rank": 1}, {"screen_rank": True},
                       {"status": "EXCLUDED"}, {"direction_probability": .6}, {"direction_probability": .5},
                       {"direction_probability": None}, {"lot_size": 5}, {"volume": 123}):
            self.rows = deepcopy(self.source)
            self.rows[1].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.choose()

    def test_duplicate_listing_is_rejected_even_if_the_bars_and_ranks_agree(self):
        self.rows[1] = dict(self.rows[0], screen_rank=2, direction_probability=.4)
        with self.assertRaisesRegex(ValueError, "Repeated screen"):
            self.choose()

    def test_reject_changed_horizon_forecasts_or_clock_and_swapped_costs(self):
        for change in ({"horizon_sessions": 90}, {"released_on": str(self.view.as_of)},
                       {"trained_through": str(self.view.as_of)}, {"judgment": "kept"},
                       {"profit_probability_exact": "0.1"}, {"sale_rise_probability": None}):
            self.rows = deepcopy(self.source)
            self.rows[1]["horizons"]["swing"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.choose()
        self.rows = deepcopy(self.source)
        self.terms["normal"] = self.terms["doubled"]
        with self.assertRaises(ValueError):
            self.choose()

    def test_custom_cutoff_cannot_replace_the_scheduled_signal(self):
        view = self.view
        self.view = Evidence(view.evidence._source, view.as_of, view.evidence.cutoff + timedelta(seconds=1)).market()
        with self.assertRaises(ValueError):
            self.choose()
