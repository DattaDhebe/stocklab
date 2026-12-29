"""Match the original decision prefix and value an extended swing schedule on the same closes."""

from collections import Counter, defaultdict, deque

from .cash_reservations import _LENGTH, _LOOKBACK, _Path
from .evidence import _require
from .hold_accounts import _case, _review, _step
from .horizon_funding import _check_signals
from .qualification_accounts import _snapshot
from .validation import _digest

_RULES = ("original", "all", "weak", "distance", "distance_downside", "rolling", "reviewed")
_SCOPES = {"joint_swing": "swing", "full_swing": "swing", "joint_positional": "positional"}


def _extra(book, dates, limit):
    sales = [{**{k: item[k] for k in ("ticker", "signal_date", "entry_day", "day", "reason")},
              "net_pnl": float(item["net_pnl"]), "charges": float(item["charges"])}
             for item in book.sales if item["signal_date"] in dates]
    return {"completed": len(sales), "sales_id": _digest(sales),
            "sales": sales[-limit:] if limit else []}


def _check_prior(book, rows, previous, earlier):
    _require(book.ledger_id == previous.ledger_id and book.halt == previous.halt and rows == earlier,
             "Changed holding decisions or marks before the extra signals")


class WindowAccounts:
    def __init__(self, windows, schedule, initial, notices):
        self.windows, self.schedule = windows, schedule
        study = windows.original
        days = study.days
        self.start = min(schedule, default=len(days))
        end = min(max(schedule, default=len(days)) + _LOOKBACK, windows.elapsed - 1)
        joint = {i for i in schedule if i + _LOOKBACK <= end}
        full = {i for i in schedule if i + _LENGTH["swing"] <= end}
        self.extra = full - joint
        self.extra_dates = {str(days[i]) for i in self.extra}
        self.first_extra = min(schedule.keys() - joint, default=end + 1)
        due = days[end] if self.start <= end else None
        self.coverage = {"scheduled": len(schedule), "joint": len(joint), "extra_swing": len(self.extra),
                         "immature": len(schedule) - len(full), "missing": sum(schedule[i] is None for i in full),
                         "unscored": sum(self._choices(i) == {} for i in full),
                         "through": str(due) if due else None}
        self.paths = {}
        for window in ("continuous", "restart"):
            group = {i for i in full if window == "continuous" or days[i] >= study.split}
            for scope in _SCOPES:
                indexes = group if scope == "full_swing" else group & joint
                self.paths[window, scope] = _Path(min(group, default=None), due if group else None, indexes, (),
                                                  initial, study.terms, notices, 0, policies=_RULES)
        self.common, self.stats = {}, defaultdict(Counter)
        self.history, self.details = [], deque(maxlen=study.limit)
        self.checked = 0

    def _choices(self, i):
        joint = self.schedule[i]
        if i not in self.extra or joint is None:
            return joint
        _require(i in self.windows.swing, "Missing frozen swing selection")
        own = self.windows.swing[i]
        if joint:
            _require(own == joint["swing"], "Changed frozen swing selection")
        return {"swing": own} if own is not None else {}

    def _decision(self, i, view, h):
        choices = self._choices(i)
        if choices is None:
            state = "missing"
        elif i < self.start + _LOOKBACK:
            state = "warmup"
        else:
            state = "comparison" if choices else "unscored"
        offer = choices[h].get("challenger") if state == "comparison" else None
        if offer is not None:
            _require(offer.horizon == h, "Changed exit window horizon")
            _check_signals(view, [offer.row])
        detail = {"date": str(view.as_of), "status": state, "qualifiers": int(offer is not None),
                  "choice": [offer.row["ticker"], list(offer.quantities), list(map(str, offer.forecasts))]
                  if offer else None}
        return state, dict.fromkeys(_RULES, offer), detail

    def step(self, i, view, period, cache, boundary, prior, earlier):
        day = view.as_of
        study = self.windows.original
        matched = {}
        for (window, scope), path in self.paths.items():
            if path.first is None or i < path.first:
                continue
            h = _SCOPES[scope]
            decision = self._decision(i, view, h) if i in path.indexes else None
            _step(path, i, view, period, decision, cache, boundary, self.stats)
            for key, books in path.cases.items():
                group, cost = key
                for rule, book in books.items():
                    rows = list(_review(book, rule, study.fits[h][cost], day, self.stats[book],
                                        self.windows.by_signal[h][cost]))
                    for row in rows:
                        row.update(window=window, horizon=h, costs=cost, stop_mode=group)
                        self.details.append(dict(row, scope=scope))
                        self.history.append(_digest([scope, row]))
                    if i < self.first_extra:
                        if rule not in ("rolling", "reviewed"):
                            baseline = prior[window, h].cases[key][rule]
                            _check_prior(book, rows, baseline, earlier.get(baseline, []))
                        if scope == "full_swing":
                            peer = self.paths[window, "joint_swing"].cases[key][rule]
                            _check_prior(book, rows, peer, matched[peer])
                        matched[book] = rows
            if i < self.first_extra:
                self.checked += 1
        # Every cost, stop and rule under both swing schedules shares the same
        # last comparable closing date, even if one book later loses a price.
        for window in ("continuous", "restart"):
            for group in (("joint_swing", "full_swing"), ("joint_positional",)):
                marks = {scope: _snapshot(self.paths[window, scope], day, _RULES) for scope in group}
                if all(marks.values()):
                    for scope, (_, snapshot) in marks.items():
                        self.common[window, scope] = {k: (day, v) for k, v in snapshot.items()}

    def report(self):
        result = {}
        study = self.windows.original
        for item, path in self.paths.items():
            window, scope = item
            table = result.setdefault(window, {})[scope] = {}
            output = path.report(study.days, baseline="original")
            for key, books in path.cases.items():
                group, cost = key
                case = output[group][cost]
                row = _case(path, key, case, None, self.common.get(item, {}).get(key), self.stats)
                row.update({k: output[k] for k in ("decision_id", "scheduled_dates", "comparison_dates",
                                                   "missing_dates", "unscored_dates", "warmup_dates")})
                for name, book in books.items():
                    account = row["accounts"][name]
                    account.update(extra=_extra(book, self.extra_dates, study.limit),
                                   refusals=account["considered"] - account["reserved"],
                                   offers=sum(path.chosen[name].values()), reasons=dict(book.reasons))
                table.setdefault(group, {})[cost] = row
        return {"coverage": self.coverage, "accounts": result, "checked_path_days": self.checked,
                "history_id": _digest(self.history), "last_reviews": list(self.details)}
