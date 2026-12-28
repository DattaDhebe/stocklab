"""Compare recorded selections before grading their prices or fills."""

from collections import Counter
from datetime import date

from .data import _identity
from .evidence import _label, _require

_DEPTHS = {"top_1": 1, "top_3": 3}


def _fraction(added, places):
    return added / places if places else None


class _Membership:
    def __init__(self):
        self.previous = None
        self.seen = set()
        self.counts = Counter()

    def add(self, current, gap, places):
        self.seen.update(current)
        self.counts["recorded_dates"] += 1
        self.counts["selected_places"] += places
        self.counts["known_places"] += len(current)
        # An incomplete set contributes coverage only. Never compare across it.
        previous, self.previous = self.previous, current if len(current) == places else None
        if previous is None or self.previous is None:
            return None
        retained = len(previous & current)
        changes = {"retained": retained, "added": len(current) - retained, "departed": len(previous) - retained}
        self.counts.update(changes)
        self.counts.update(compared_dates=1, compared_places=len(current),
                           changed_dates=int(previous != current), gap_comparisons=int(gap > 0))
        return {**changes, "new_fraction": _fraction(changes["added"], len(current))}

    def report(self, *, assignments=False):
        c = self.counts
        result = {
            **{k: c[k] for k in ("recorded_dates", "selected_places", "compared_dates", "compared_places",
                                 "changed_dates", "gap_comparisons", "added", "retained", "departed")},
            "new_fraction": _fraction(c["added"], c["compared_places"]),
        }
        if assignments:
            return {**result, "known_places": c["known_places"],
                    "unknown_places": c["selected_places"] - c["known_places"],
                    "distinct_assignments": len(self.seen)}
        return {**result, "distinct_listings": len(self.seen),
                "distinct_issuers": len({issuer for _, issuer in self.seen})}


class ListingContinuity:
    """Stream one schedule. A listing is a qualified ticker with its issuer at the decision."""

    def __init__(self, arms):
        self._books = {arm: {name: _Membership() for name in _DEPTHS} for arm in arms}
        self._assignments = {arm: {name: _Membership() for name in _DEPTHS} for arm in self._books}
        self._observed = False
        self.assignment_change = None
        self._last = self._previous = self._venue = None
        self._gap = 0

    def add(self, day, shortlists, watch, *, starts=None):
        _require(type(day) is date and (self._last is None or day > self._last),
                 "Expected increasing decision dates")
        if shortlists is None:
            self.assignment_change = None
            self._last = day
            self._gap += 1
            return None
        _require(type(shortlists) is dict and shortlists.keys() == self._books.keys(),
                 "Missing or unexpected ranking")
        venue = self._venue
        owners, issuers = {}, set()
        for row in watch:
            key, issuer = row.get("ticker"), row.get("issuer")
            _require(type(key) is str and key.count(":") == 1 and type(issuer) is str,
                     "Missing listing or issuer identity")
            exchange, symbol = _identity(*key.split(":"))
            _label(issuer)
            _require(venue in (None, exchange) and exchange != "INDEX" and key == f"{exchange}:{symbol}"
                     and key not in owners and issuer not in issuers, "Inconsistent or duplicate listing identity")
            venue = exchange
            owners[key] = issuer
            issuers.add(issuer)
        # Check every ranking against the original dated screen before mutating any counts.
        for names in shortlists.values():
            _require(type(names) is list and len(names) <= 3 and all(type(k) is str and k in owners for k in names)
                     and len(set(names)) == len(names), "Expected distinct selections from the original screen")
        starts = starts or {}
        self._observed |= bool(starts)
        changes, assignments = {}, {}
        for arm, books in self._books.items():
            changes[arm], assignments[arm] = {}, {}
            for name, n in _DEPTHS.items():
                selected = {(ticker, owners[ticker]) for ticker in shortlists[arm][:n]}
                known = {(identity, starts[identity]) for identity in selected if identity in starts}
                changes[arm][name] = books[name].add(selected, self._gap, len(selected))
                assignments[arm][name] = self._assignments[arm][name].add(known, self._gap, len(selected))
        previous, gap = self._previous, self._gap
        self._last = self._previous = day
        self._venue, self._gap = venue, 0
        if previous is None:
            return None
        dates = {"previous_signal_date": str(previous), "missed_between": gap}
        self.assignment_change = {**dates, "changes": assignments} if self._observed else None
        return {**dates, "changes": changes}

    def assignment_report(self):
        if not self._observed:
            return None
        return {arm: {name: book.report(assignments=True) for name, book in books.items()}
                for arm, books in self._assignments.items()}

    def report(self):
        if self._previous is None:
            return None
        return {arm: {name: book.report() for name, book in books.items()} for arm, books in self._books.items()}
