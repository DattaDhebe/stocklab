"""Closed sales in one funded account or a caller-selected common observation period."""

from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from math import isfinite
from sys import float_info
from typing import NamedTuple

from .data import _identity
from .economics import _SKIPS
from .evidence import _day, _label, _require
from .horizon_metrics import _check_exit
from .replay import _wilson
from .sale_integrity import _INCOMPLETE, check_fixed_sale, check_price_direction

_DATES = ("signal_date", "entry_day", "day")
_CHANGES = ("quantity", "entry_day", "day", "reason", "entry", "exit", "sale_rise", "net_pnl", "charges")
_SKIPPED = {*_SKIPS, "duplicate_ticker", "held_sector_unavailable", "issuer_changed", "costs_unknown",
            "market_refused", "market_unavailable",
            "cost_hurdle", "quantity_unavailable", "quantity_veto", "omitted_issuer", "omitted_quarter"}


def _value(amount):
    try:
        value = float(amount)
    except OverflowError:
        raise ValueError("Account value outside numeric range") from None
    _require(isfinite(value) and (not amount or value != 0), "Account value outside numeric range")
    return value


def _amount(value):
    _require(type(value) is Decimal and value.is_finite(), "Supply finite Decimal amounts")
    _value(value)
    # Keep every supplied digit, including cash differences below the
    # precision of either account total when converted to a JSON number.
    return Fraction(value)


class _Sale(NamedTuple):
    row: dict
    net: Fraction
    charges: Fraction
    net_return: Fraction


class _Cash(NamedTuple):
    net: Fraction = Fraction()
    charges: Fraction = Fraction()

    def __sub__(self, other):
        return _Cash(self.net - other.net, self.charges - other.charges)

    def as_change(self):
        return {"net_change": _value(self.net), "charges_change": _value(self.charges),
                "gross_change": _value(self.net + self.charges)}


def _read(sales, venues, issuers):
    _require(isinstance(sales, (list, tuple)), "Expected an account's completed sales")
    indexed = {}
    for row in sales:
        _require(isinstance(row, dict) and row.get("status", "completed") == "completed"
                 and all(type(row.get(name)) is str for name in _DATES), "Expected a dated completed sale")
        _check_exit(row, funded=True)
        signal, entry, exit_day = (_day(row[field]) for field in _DATES)
        _require(signal < entry <= exit_day and (entry < exit_day or row["reason"] in ("stop", "target")),
                 "Invalid signal, entry or exit date")
        ticker, issuer = row.get("ticker"), row.get("issuer")
        _require(type(ticker) is str and ticker.count(":") == 1 and type(issuer) is str,
                 "Expected EXCHANGE:SYMBOL and issuer")
        venue, symbol = _identity(*ticker.split(":"))
        venues.add(venue)
        _require(ticker == f"{venue}:{symbol}" and venue != "INDEX" and len(venues) == 1,
                 "Use canonical stock tickers on one venue")
        _label(issuer)
        key = signal, ticker, issuer
        _require(key not in indexed and issuers.setdefault((signal, ticker), issuer) == issuer,
                 "Duplicate or conflicting original offer")
        _require(type(row.get("quantity")) is int and row["quantity"] > 0
                 and ("rank" not in row or type(row["rank"]) is int and row["rank"] > 0)
                 and type(row.get("sale_rise")) is bool
                 and all(type(row.get(k)) in (float, int) and 0 < row[k] <= float_info.max for k in ("entry", "exit")),
                 "Invalid completed sale details")
        if "exit_quantity" in row:
            check_price_direction(row)
        net, gross, charges, net_return = (_amount(row.get(k)) for k in
                                           ("net_pnl", "gross_pnl", "charges", "net_return"))
        _require(charges >= 0 and gross - charges == net and (net > 0) == (net_return > 0)
                 and (net < 0) == (net_return < 0), "Inconsistent sale amounts")
        if "exit_quantity" in row:
            check_fixed_sale(row, gross, net, net_return)
        if "repriced" in row:
            # This optional comparison prices the same fills. It cannot carry
            # an alternative order disposition or stand in for a second sale.
            changed = row["repriced"]
            _require(type(changed) is tuple and len(changed) == 4
                     and all(type(x) is Fraction for x in changed[:3]) and type(changed[3]) is bool
                     and changed[1] >= 0 and gross + changed[0] - changed[1] == changed[2],
                     "Inconsistent fixed-fill comparison")
        indexed[key] = _Sale(row, net, charges, net_return)
    return indexed


def _book_sales(book):
    """Read the same validated sales for each funded forecast comparison, in booking order."""
    indexed = {(str(day), ticker, issuer): sale.row
               for (day, ticker, issuer), sale in _read(book.sales, set(), {}).items()}
    trail = getattr(book, "trail", None)
    if trail is not None:
        _require(isinstance(trail, dict), "Invalid funded dispositions")
        allowed_skips = _SKIPPED | {getattr(book, "selection", "original") + "_rejection"}
        confirmation = getattr(book, "confirmation", None)
        if confirmation:
            allowed_skips.add("confirmation_veto" if confirmation == "score" else confirmation + "_veto")
        for key, event in trail.items():
            _require(type(event) is tuple and len(event) == 3
                     and type(event[1]) is str and type(event[2]) is int and event[2] > 0
                     and (event[0] == "completed") == (key in indexed), "Conflicting funded disposition")
            state, reason, _ = event
            if state == "unfilled":
                _require(reason in _INCOMPLETE["unfilled"] or reason == "opening_gap",
                         "Invalid funded opening refusal")
            elif state == "skipped":
                _require(reason in allowed_skips, "Invalid funded selection refusal")
            elif state != "completed":
                _require(state in ("reservation", "entry") and reason == state, "Invalid open position")
        for key, sale in indexed.items():
            event = trail.get(key)
            _require(event and type(event[2]) is int and event[2] == sale.get("rank")
                     and event[1] == sale["reason"], "Missing or disputed funded sale")
    return indexed


def _summary(rows):
    """Keep separate fixed-fill contributions for each listing and for each issuer across symbols."""
    contributions = defaultdict(Fraction)
    listings, exits = Counter(), Counter()
    n = wins = losses = rises = 0
    gains = lost = fees = returns = Fraction()
    for sale in rows:
        row = sale.row
        listing = row["ticker"], row["issuer"]
        contributions[listing] += sale.net
        listings[listing] += 1
        exits[row["reason"]] += 1
        n += 1
        if sale.net > 0:
            wins += 1
            gains += sale.net
        elif sale.net < 0:
            losses += 1
            lost -= sale.net
        rises += row["sale_rise"]
        fees += sale.charges
        returns += sale.net_return
    net = gains - lost
    best = min(contributions, key=lambda key: (-contributions[key], key), default=None)
    issuer_net, issuer_counts = defaultdict(Fraction), Counter()
    for listing, amount in contributions.items():
        issuer = listing[1]
        issuer_net[issuer] += amount
        issuer_counts[issuer] += listings[listing]
    best_issuer = min(issuer_net, key=lambda key: (-issuer_net[key], key), default=None)
    return {
        "completed": n, "wins": wins, "losses": losses, "breakeven": n - wins - losses,
        "net_win_rate_pct": 100 * wins / n if n else None, "wilson_95_pct": _wilson(wins, n),
        "sale_rises": rises, "sale_rise_fraction": rises / n if n else None,
        "net_pnl": _value(net), "gross_pnl": _value(net + fees), "charges": _value(fees),
        "mean_net_pnl": _value(net / n) if n else None,
        "mean_net_return_pct": _value(100 * returns / n) if n else None,
        "mean_win_pnl": _value(gains / wins) if wins else None,
        "mean_loss_pnl": _value(-lost / losses) if losses else None,
        "profit_factor": _value(gains / lost) if losses else None,
        "best_listing": ({"ticker": best[0], "issuer": best[1], "completed": listings[best],
                          "net_pnl": _value(contributions[best])} if best else None),
        "net_without_best_listing": _value(net - contributions[best]) if best else None,
        "best_issuer": ({"issuer": best_issuer, "completed": issuer_counts[best_issuer],
                         "net_pnl": _value(issuer_net[best_issuer])} if best_issuer else None),
        "net_without_best_issuer": _value(net - issuer_net[best_issuer]) if best_issuer else None,
        "completed_without_best_issuer": n - issuer_counts[best_issuer] if best_issuer else 0,
        "exit_counts": dict(sorted(exits.items())),
    }, _Cash(net, fees)


def sales_summary(sales) -> dict:
    """Summarize completed sales only. The mean return weights each sale equally."""
    return _summary(_read(sales, set(), {}).values())[0]


def concentration(summary):
    """Compare a settled account with and without its largest positive contribution."""
    best = summary["best_listing"]
    # The group total and the difference were computed before display rounding.
    # Subtracting JSON values here can wipe out a smaller residual balance.
    remainder = summary["net_without_best_listing"]
    return {
        "net_without_largest_contributor": remainder,
        "net_without_largest_profit": (remainder if best and best["net_pnl"] > 0 else summary["net_pnl"]),
    }


def compare_sales(original, confirmed) -> dict:
    """Attribute confirmed minus original closed cash on a common period selected by the caller."""
    venues, issuers = set(), {}
    before, after = _read(original, venues, issuers), _read(confirmed, venues, issuers)
    shared = before.keys() & after.keys()
    changes = dict.fromkeys((*_CHANGES, "win"), 0)
    for key in shared:
        old, new = before[key], after[key]
        _require("rank" not in old.row or "rank" not in new.row or old.row["rank"] == new.row["rank"],
                 "A shared sale must retain its original rank")
        for field in _CHANGES:
            changes[field] += old.row[field] != new.row[field]
        changes["win"] += (old.net > 0) != (new.net > 0)

    groups = {
        "original": before.values(), "confirmed": after.values(),
        "shared_before": (before[key] for key in shared), "shared_after": (after[key] for key in shared),
        "removed": (before[key] for key in before.keys() - shared),
        "added": (after[key] for key in after.keys() - shared),
    }
    reports, cash = {}, {}
    for name, rows in groups.items():
        reports[name], cash[name] = _summary(rows)
    change = cash["confirmed"] - cash["original"]
    bridge = {
        "removed": _Cash() - cash["removed"],
        "shared": cash["shared_after"] - cash["shared_before"],
        "added": cash["added"],
    }
    _require(sum(v.net for v in bridge.values()) == change.net
             and sum(v.charges for v in bridge.values()) == change.charges, "Account cash failed to reconcile")
    return {**reports, "shared_changes": changes, **change.as_change(),
            "bridge": {name: effect.as_change() for name, effect in bridge.items()}}
