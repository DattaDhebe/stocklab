"""Score the frozen shortlist on either side of an exchange-local date boundary."""

from bisect import bisect_left
from collections import Counter, deque
from datetime import date

from .evidence import _require
from .release_scores import ReleaseScores
from .validation import _digest

_BUCKETS = ("released", "withheld", "later")
_SCOPES = ("all", "first_per_issuer")
_TOTALS = ("reservations", "mature", "pending", "outside_calendar")


class _Sample:
    def __init__(self, vintage):
        self.counts = Counter()
        self.vintage = vintage() if vintage else None
        self.scores = ReleaseScores() if vintage else None

    def reserve(self, state):
        self.counts["reservations"] += 1
        self.counts[state] += 1

    def include(self, entry, decision):
        if self.vintage is not None:
            self.scores.observe(decision, entry["original"])
            self.vintage.include(entry["forecast"], entry["original"], signal_date=decision.day.isoformat())

    def report(self):
        result = {k: self.counts[k] for k in _TOTALS}
        if self.vintage is not None:
            scores = self.scores.report()
            _require(sum(scores["mature_forecasts"].values()) == result["mature"], "Incomplete release scores")
            result.update(original=self.vintage.report(), walk_forward=scores)
        return result


class _Window:
    def __init__(self, calendar, schedule, length, stop, mature, limit, vintage):
        self.calendar = calendar
        self.length, self.stop, self.mature = length, stop, mature
        self.groups = {k: {s: _Sample(None if k == "withheld" else vintage) for s in _SCOPES} for k in _BUCKETS}
        self.signal_only = {s: _Sample(vintage) for s in _SCOPES}
        self.early_exits = {"normal": 0, "doubled": 0}
        self.planned = Counter(self._bucket(i) for i in schedule)
        self.last = {self._bucket(i): str(calendar[i]) for i in schedule}
        self.recorded = Counter()
        self.selection = []
        self.examples = deque(maxlen=limit)
        self._expected = deque()

    def _bucket(self, index):
        if index >= self.stop:
            return "later"
        return "released" if index + self.length < self.stop else "withheld"

    def reserve(self, i, ranked, selected):
        """Use the issuer decisions made in the original walk, including unknown releases."""
        _require(not self._expected, "Incomplete earlier release batch")
        key = self._bucket(i)
        self.recorded[key] += 1
        j = i + self.length
        terminal = str(self.calendar[j]) if j < len(self.calendar) else None
        state = "outside_calendar" if terminal is None else "mature" if j < self.mature else "pending"
        day = str(self.calendar[i])
        for rank, row, _, _ in ranked:
            first = rank in selected
            identity = (day, terminal, rank, row["ticker"], row["issuer"])
            for scope in _SCOPES:
                if first or scope == "all":
                    self.groups[key][scope].reserve(state)
                    if key != "later":
                        self.signal_only[scope].reserve(state)
            if key == "withheld":
                self.selection.append((*identity, first))
                self.examples.append({"signal_date": day, "end_date": terminal, "rank": rank,
                                      "ticker": row["ticker"], "issuer": row["issuer"], "first_per_issuer": first})
            if state == "mature":
                self._expected.append((identity, key, first))

    def include(self, entry, decision):
        _require(bool(self._expected), "Unexpected release outcome")
        identity, key, first = self._expected.popleft()
        _require(identity == tuple(entry[k] for k in ("signal_date", "end_date", "rank", "ticker", "issuer"))
                 and str(decision.day) == identity[0], "Changed release or original offer")
        # The overlapping control is retrospective. Crossing observations
        # never supply grades to either of the disjoint groups.
        for scope in _SCOPES if first else ("all",):
            if key != "later":
                self.signal_only[scope].include(entry, decision)
            if key != "withheld":
                self.groups[key][scope].include(entry, decision)
        if key == "withheld" and entry["original"]["coverage"]["complete"]:
            for cost in self.early_exits:
                sale = entry["original"][cost]
                if sale["status"] == "completed" and sale["day"] <= str(self.calendar[self.stop - 1]):
                    self.early_exits[cost] += 1

    def report(self, original):
        _require(not self._expected, "Missing release outcome")
        rows = {key: {"planned_dates": self.planned[key], "recorded_dates": self.recorded[key],
                      "last_planned_signal": self.last.get(key),
                      **{s: sample.report() for s, sample in samples.items()}} for key, samples in self.groups.items()}
        for scope in _SCOPES:
            base = original if scope == "all" else original[scope]
            _require(all(sum(group[scope][k] for group in rows.values()) == base[k] for k in _TOTALS),
                     "Release counts differ from the original replay")
        rows["signal_only"] = {s: sample.report() for s, sample in self.signal_only.items()}
        rows["withheld"].update(early_exits=dict(self.early_exits), details=list(self.examples),
                                details_omitted=len(self.selection) - len(self.examples),
                                detail_digest=_digest(self.selection))
        return {"horizon_sessions": self.length, "selection_digest": original["first_per_issuer"]["selection_digest"],
                **rows}


class ReleaseReview:
    def __init__(self, before, calendar, schedule, lengths, mature, limit, vintage):
        _require(type(before) is date and calendar[schedule[0]] < before <= calendar[-1],
                 "Choose a release boundary after the first signal and within the frozen calendar")
        self.before = before
        stop = bisect_left(calendar, before)
        self.through = calendar[stop - 1]
        self.windows = {name: _Window(calendar, schedule, length, stop, mature, limit, vintage)
                        for name, length in lengths.items()}

    def attach(self, replay, exits):
        result = {
            "method": "scheduled-release-before-v1", "before": str(self.before), "through": str(self.through),
            **{name: window.report(replay[name]) for name, window in self.windows.items()},
            "verified_accuracy": False, "verified_forward": False, "automatic_promotion": False,
            "trading_authority": False,
            "limitations": [
                "Only full windows ending strictly before the boundary enter released scores.",
                "Withheld offers retain their issuer reservations. Later signals start at the boundary.",
                "The signal_only comparison includes crossing outcomes and can use prices from the later period.",
                "Scores use the original terminal evidence. Exclusions and unresolved sales remain distinct.",
                "The date split cannot make previously studied history an independent test.",
            ],
        }
        if exits is not None:
            result["profit_review"] = exits.release_scores()
        funded_id = None
        if "funded" in replay:
            funded = replay["funded"].pop("release_review")
            _require(funded["before"] == result["before"] and funded["through"] == result["through"]
                     and all(funded["horizons"][k]["eligible_dates"] == result[k]["released"]["planned_dates"]
                             for k in self.windows), "Inconsistent funded release dates")
            result["funded"] = funded
            funded_id = [replay["funded"]["comparison_id"], funded["window_extension_id"]]
            if "stop_fill_id" in funded:
                funded_id.append(funded["stop_fill_id"])
            if "date_controls_id" in funded:
                funded_id.append(funded["date_controls_id"])
            result["limitations"].append(
                "Window extension compares two swing schedules with the same closing date. "
                "The longer schedule is a coverage diagnostic and cannot reverse a prior decision.")
        replay["release_review"] = result
        replay["evidence_id"] = _digest([replay["evidence_id"], result["method"], result["before"], funded_id,
                                         [result[k]["withheld"]["detail_digest"] for k in self.windows]])
        replay["limitations"].append(
            "Use release_review for the separate earlier cutoff. The ordinary reports still group by signal date.")
