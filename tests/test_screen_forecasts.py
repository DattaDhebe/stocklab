"""Reconstruct a fictional full screen without changing any recorded shortlist."""

import json
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from stock_pick_lab.choice_replay import _freeze
from stock_pick_lab.economics import _terms
from stock_pick_lab.evidence import Evidence, _Manifest
from stock_pick_lab.forecasts import prepare_forecasts, reserve_forecast
from stock_pick_lab.history import _stamp, load_forecast_history
from stock_pick_lab.horizons import fictional_models, freeze_horizons
from stock_pick_lab.screen_forecasts import _screen_at, screen_forecasts
from stock_pick_lab.snapshot import _record
from stock_pick_lab.validation import _digest
from tests.test_evidence import fixture


class ScreenForecastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = data = fixture(count=270)
        cls.days = [date.fromisoformat(s["date"]) for s in data["sessions"]]
        listing = data["listings"][0]
        bars = data["bars"][::2]
        for code in ("Z", "D", "B", "A", "G", "EXCLUDED"):
            ticker = "XNAS:" + code
            data["listings"].append(dict(listing, issuer=code, ticker=ticker, eligible=code != "EXCLUDED"))
            data["bars"].extend(dict(b, ticker=ticker, issuer=code) for b in bars)
        tape = Evidence(_Manifest(data), cls.days[-1], None).market(selector="full")
        cls.i = 253
        cls.models = fictional_models(cls.days[252])
        cls.scores = {"XNAS:007.A": .15, "XNAS:D": .62, "XNAS:B": .62, "XNAS:A": None,
                      "XNAS:Z": .91, "XNAS:G": 0}
        with TemporaryDirectory() as folder:
            root = Path(folder)
            book, model = root / "book", root / "models.json"
            model.write_text(json.dumps(cls.models), encoding="utf8")
            plan = prepare_forecasts(tape.at(252).market(selector="full"), book, 3, "f1" * 32, cls.days[240],
                                     .45, horizon_models=model, compress=True)
            for index in (253, 258):
                view = tape.at(index).market(selector="full")
                cutoff = view.evidence.cutoff
                record = _record(view, view.as_of, cutoff.isoformat(), 3, 5, None, economic=True)
                forecasts = [{"ticker": r["ticker"], "issuer": r["issuer"],
                              "probability": cls.scores.get(r["ticker"]) if index == 253 else None}
                             for r in reversed(record["candidates"])]
                request = {"format": 1, "date": record["cutoff"], "record_sha256": record["record_sha256"],
                           "model_id": "f1" * 32, "forecasts": forecasts}
                snapshot, predictions = root / "snapshot.json", root / "predictions.json"
                snapshot.write_text(json.dumps(record), encoding="utf8")
                predictions.write_text(json.dumps(request), encoding="utf8")
                with patch("stock_pick_lab.forecasts._now", return_value=cutoff + timedelta(seconds=3)):
                    reserve_forecast(view, book, plan["study_id"], snapshot, predictions)
            cls.history = load_forecast_history(tape, book, plan["study_id"])
            cls.tape = tape

    def view(self, data=None, index=253):
        return Evidence(_Manifest(data or self.data), self.days[index], None).market(selector="full")

    def test_choice_freeze_rebuilds_signal_once_per_independent_pass(self):
        terms = {name: _terms(self.tape, None, self.history.study_capital, n)
                 for n, name in enumerate(("normal", "doubled"), 1)}
        args = (self.tape, self.history, self.i, terms, ("swing", "positional"))
        resolved = []
        resolve = Evidence._resolve

        def count(evidence, indices):
            if evidence.as_of == self.days[self.i]:
                resolved.append(evidence)
            return resolve(evidence, indices)

        with patch.object(Evidence, "_resolve", count):
            rows, _, pin = _freeze(*args)
            rows["XNAS:Z"]["horizons"]["swing"].clear()
            rebuilt, _, checked = _freeze(*args)
        self.assertEqual(checked, pin)
        self.assertTrue(rebuilt["XNAS:Z"]["horizons"]["swing"])
        self.assertEqual(len(resolved), 2)
        self.assertIsNot(resolved[0], resolved[1])

    def test_public_screen_reprojects_the_caller_and_checks_both_stamps_once(self):
        view = self.view()
        expected = screen_forecasts(view, self.history, self.i)
        view.series.clear()
        with (patch.object(view, "reproject", wraps=view.reproject) as refresh,
              patch("stock_pick_lab.screen_forecasts._stamp", wraps=_stamp) as stamps):
            self.assertEqual(screen_forecasts(view, self.history, self.i), expected)
        refresh.assert_called_once_with()
        self.assertEqual(stamps.call_count, 2)
        checked = [call.args[0] for call in stamps.call_args_list]
        self.assertIn(view, checked)
        self.assertIsNot(checked[0], checked[1])

    def test_internal_screen_restores_standard_clock_and_observes_source_changes(self):
        original = self.view()
        expected = screen_forecasts(original, self.history, self.i)
        source = original.evidence._source
        late = Evidence(source, original.as_of, original.evidence.cutoff + timedelta(seconds=1)).market(selector="full")
        late.series.clear()
        view, rows = _screen_at(late, self.history, self.i)
        self.assertIsNot(view, late)
        self.assertEqual(view.evidence.cutoff, original.evidence.standard_decision)
        self.assertEqual(rows, expected)
        received, revision, (bar, *details) = source.observations[0]
        source.observations[0] = received, revision, (replace(bar, volume=bar.volume + 1), *details)
        with self.assertRaisesRegex(ValueError, "Changed signal inputs"):
            _screen_at(late, self.history, self.i)
        with self.assertRaisesRegex(ValueError, "Changed screen"):
            screen_forecasts(original, self.history, self.i)

    def test_full_order_and_all_fields_survive_without_files_or_model_disclosure(self):
        view = self.view()
        rows = view.candidates(self.i)
        controls = self.history.at(self.tape, self.i)
        result = screen_forecasts(view, self.history, self.i)
        expected = ["XNAS:Z", "XNAS:B", "XNAS:D", "XNAS:007.A", "XNAS:G", "XNAS:A"]
        self.assertEqual([r["ticker"] for r in result], expected)
        for n, row in enumerate(result, 1):
            ticker = row["ticker"]
            candidate = next(x for x in rows if x["ticker"] == ticker)
            self.assertEqual({key: row[key] for key in candidate}, candidate)
            self.assertEqual(row["screen_rank"], n)
            self.assertEqual(row["direction_probability"], self.scores[ticker])
            self.assertTrue(all(isinstance(level, Fraction) for level in row["levels"]))
            self.assertEqual(tuple(map(float, row["levels"])), (row["stop"], row["target"]))
            single = freeze_horizons(self.models, [candidate], [ticker])[0]
            self.assertEqual(row["horizons"], {k: single[k] for k in ("swing", "positional")})
            if n <= 3:
                self.assertEqual(row["horizons"], controls[ticker]["horizons"])
            else:
                self.assertIsNone(controls[ticker]["horizons"])
        self.assertNotIn("gross_weight", str(result) + repr(self.history))
        result[0]["horizons"]["swing"].clear()
        result[-1]["features"].clear()
        self.assertEqual(self.history.at(self.tape, self.i), controls)
        self.assertNotEqual(screen_forecasts(view, self.history, self.i), result)

    def test_complete_abstention_differs_from_unrecorded_and_unplanned_dates(self):
        rows = screen_forecasts(self.view(index=258), self.history, 258)
        self.assertEqual([r["ticker"] for r in rows], sorted(self.scores))
        self.assertTrue(all(r["direction_probability"] is None for r in rows))
        for i in (254, 263):
            with self.assertRaises(ValueError):
                screen_forecasts(self.view(index=i), self.history, i)

    def test_require_exact_session_cutoff_selector_and_input_vintage(self):
        view = self.view()
        for bad, index in ((view, True), (view, 252), (self.tape, self.i), (view.evidence.market(), self.i),
                           (view.evidence.market(1, selector="full"), self.i),
                           (Evidence(_Manifest(self.data), view.as_of, view.evidence.cutoff + timedelta(seconds=1))
                            .market(selector="full"), self.i)):
            with self.subTest(index=index), self.assertRaises(ValueError):
                screen_forecasts(bad, self.history, index)
        changed = deepcopy(self.data)
        changed["bars"][2 * 260]["volume"] += 1
        self.assertEqual(screen_forecasts(self.view(changed), self.history, self.i),
                         screen_forecasts(view, self.history, self.i))
        changed["bars"][2 * 252]["volume"] += 1
        with self.assertRaises(ValueError):
            screen_forecasts(self.view(changed), self.history, self.i)
        changed = deepcopy(self.data)
        changed["sessions"][-1]["decision"] = changed["sessions"][-1]["decision"].replace(":05:", ":06:")
        with self.assertRaises(ValueError):
            screen_forecasts(self.view(changed), self.history, self.i)

    def test_missing_or_changed_model_or_calendar_fails_even_if_all_abstained(self):
        damaged = deepcopy(self.models)
        damaged["models"]["positional"]["gross"][0] += .001
        for changes in ({"horizon_models_id": "a1" * 32}, {"_horizon_models": None},
                        {"_horizon_models": json.dumps(damaged)}, {"horizon_calendar_id": "a2" * 32},
                        {"_horizon_models": '{"format":0,' + self.history._horizon_models[1:]},
                        {"model_id": "a3" * 32},
                        {"horizon_models_id": _digest(damaged), "_horizon_models": json.dumps(damaged)}):
            with self.subTest(keys=list(changes)), self.assertRaises(ValueError):
                screen_forecasts(self.view(index=258), replace(self.history, **changes), 258)

    def test_lower_ranks_exclusions_and_frozen_forecasts_cannot_be_changed(self):
        digest, rows = self.history._records[self.i]
        first, fourth = rows["XNAS:Z"], rows["XNAS:007.A"]
        horizons = {key: dict(value) for key, value in first.horizons.items()}
        horizons["positional"]["expected_gross"] += .01
        for ticker, replacement in (
            ("XNAS:G", None), ("XNAS:EXCLUDED", None), ("XNAS:A", rows["XNAS:A"]._replace(status="scored")),
            ("XNAS:G", rows["XNAS:G"]._replace(issuer="OTHER")),
            ("XNAS:007.A", fourth._replace(probability=.14)),
            ("XNAS:007.A", fourth._replace(sizing=(1, .9, 100, 1))),
            ("XNAS:007.A", fourth._replace(original_rank=2)),
            ("XNAS:Z", first._replace(model_rank=2)), ("XNAS:Z", first._replace(horizons=horizons)),
        ):
            records = dict(rows)
            if replacement is None:
                del records[ticker]
            else:
                records[ticker] = replacement
            history = replace(self.history, _records={**self.history._records, self.i: (digest, records)})
            with self.subTest(ticker=ticker), self.assertRaises(ValueError):
                screen_forecasts(self.view(), history, self.i)
