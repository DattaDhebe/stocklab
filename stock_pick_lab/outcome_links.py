"""Reconcile declared observations before counting non-overlapping holdings."""

import re
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .calendar_receipts import PreciseReceipt, parse_receipt
from .data import _identity
from .evidence import _label, _require
from .validation import _digest, _read

_HEADER = {"format", "synthetic", "currency", "issuer_scope", "as_of", "outcomes", "receipts"}
_EVENTS = ("signal_at", "opened_at")
_COMMON = {"trade_id", "strategy", "ticker", "issuer", *_EVENTS}
_SALE = _COMMON | {"ended_at", "known_at", "net_minor"}
_RECEIPT = _COMMON | {"trained_at"}
_COSTS = {"normal", "doubled"}
_ALIAS = {"strategy", "issuer", "alias", "canonical", "known_at", "valid_from", "valid_until"}


def _instant(value):
    _require(type(value) is str and len(value) <= 64 and not value.endswith("-00:00"),
             "Expected a dated instant with a known offset")
    stamp = parse_receipt(value)
    return (stamp.floor, stamp.remainder) if isinstance(stamp, PreciseReceipt) else (stamp, "")


def _ticker(value):
    _require(type(value) is str and value.count(":") == 1 and ":".join(_identity(*value.split(":"))) == value,
             "Use a canonical exchange-qualified ticker")
    return value


def _apply_aliases(declarations, rows, cutoff):
    """Resolve only explicitly declared spellings in the submitting strategy."""
    mappings, issuers = {}, {}
    for entry in declarations:
        _require(isinstance(entry, dict) and entry.keys() == _ALIAS, "Invalid ticker alias fields")
        for field in ("strategy", "issuer"):
            _require(type(entry[field]) is str, "Expected an alias identifier")
            _label(entry[field])
        alias, target = _ticker(entry["alias"]), _ticker(entry["canonical"])
        _require(alias != target and alias.partition(":")[0] == target.partition(":")[0],
                 "Ticker aliases require distinct spellings on one exchange")
        source = entry["strategy"], alias
        listing = entry["strategy"], target
        _require(source not in mappings and source not in issuers and listing not in mappings,
                 "Repeated or chained ticker alias")
        _require(issuers.setdefault(listing, entry["issuer"]) == entry["issuer"], "Conflicting alias issuer")
        known, start, end = (_instant(entry[field]) for field in ("known_at", "valid_from", "valid_until"))
        _require(known <= cutoff and start < end, "Invalid ticker alias interval")
        mappings[source] = target, max(start, known), end
    unused = set(mappings)
    for row in rows:
        key = row["strategy"], row["ticker"]
        if key in mappings:
            unused.discard(key)
            row["source_ticker"] = row["ticker"]
            row["ticker"] = mappings[key][0]
    _require(not unused, "Unused ticker alias")
    return mappings, issuers


def _check_aliases(group, facts, issuer, aliases):
    # Check the whole position after joining. A partial receipt may omit the
    # earlier signal or the later opening supplied by another linked record.
    mappings, issuers = aliases
    first, last = min(facts.values()), max(facts.values())
    for row in group:
        expected = issuers.get((row["strategy"], row["ticker"]))
        if expected is not None:
            _require(issuer is None or issuer == expected, "Conflicting linked alias issuer")
            # A declaration constrains other claims, but is never an issuer anchor.
            issuer = expected
        if "source_ticker" in row:
            _, start, end = mappings[row["strategy"], row["source_ticker"]]
            _require(start <= first and last < end, "Ticker alias unavailable at the linked execution clocks")


def _paired_times(row, cutoff):
    """Delay reuse until the execution and both cost decisions have arrived."""
    costs = row["cost_evidence"]
    if row["ended_at"] is None:
        _require(costs is None, "Unknown positions require null cost evidence")
        return ()
    _require(isinstance(costs, dict) and costs.keys() == _COSTS, "Expected both cost decisions")
    arrivals = [row["known_at"]]
    for name, record in costs.items():
        _require(isinstance(record, dict) and record.keys() == {"state", "ended_at", "received_at"},
                 "Invalid cost decision fields")
        refused = name == "doubled" and record["state"] == "unfilled"
        _require(refused or record["state"] == "completed", "Unexpected cost decision")
        end, received = _instant(record["ended_at"]), _instant(record["received_at"])
        # A refusal can be observed at the opening, before the normal sale.
        _require(row["opened_at"] <= end <= received <= cutoff
                 and (name != "normal" or row["ended_at"] <= end),
                 "Invalid cost decision or receipt time")
        arrivals.append(received)
    return tuple(arrivals)


def _observation(item, cutoff, *, sale, paired):
    fields = _SALE if sale else _RECEIPT
    if paired:
        fields = fields | {"cost_evidence" if sale else "ranking_zone"}
    _require(isinstance(item, dict) and item.keys() == fields, "Invalid outcome or receipt fields")
    for field in ("trade_id", "strategy", "issuer"):
        if field != "issuer" or item[field] is not None:
            _require(type(item[field]) is str, "Expected an identifier")
            _label(item[field])
    _ticker(item["ticker"])
    row = item.copy()
    for field in (*_EVENTS, "ended_at", "known_at", "trained_at"):
        if item.get(field) is not None:
            row[field] = _instant(item[field])
            _require(row[field] <= cutoff, "Observation after the review cutoff")
    signal, opened = (row[k] for k in _EVENTS)
    if signal and opened:
        _require(signal < opened, "The signal must precede the opening")
    if sale:
        _require(signal and opened, "Each position requires its signal and opening")
        end, known, net = row["ended_at"], row["known_at"], row["net_minor"]
        if not (end is None and known is None and net is None):
            _require(end and known and opened < end <= known and type(net) is int and abs(net) <= 10**24,
                     "Expected a positive holding period, receipt and integer net amount")
        if paired:
            row["arrivals"] = _paired_times(row, cutoff)
            row["usable_at"] = max(row["arrivals"], default=None)
        else:
            row["usable_at"] = known
    else:
        _require(signal or opened, "A receipt needs a signal or opening instant")
        if paired and row["ranking_zone"] is not None:
            zone = row["ranking_zone"]
            _require(row["trained_at"] and type(zone) is str and 0 < len(zone) <= 128,
                     "A ranking time zone requires a dated use")
    return row


def _components(rows):
    # An explicit ID crosses strategies. The other edges stay within one
    # strategy and require the same listing, event type and exact UTC instant.
    # A partial copy can use the original position's other clock for matching.
    # Leave the receipt itself intact so only reported times anchor an issuer.
    # Preserve exact spellings across strategies even when one side has a
    # local mapping. Adding a declaration must never remove an existing edge.
    originals = {(row["trade_id"], ticker): row for row in rows if "net_minor" in row
                 for ticker in {row["ticker"], row.get("source_ticker", row["ticker"])}}
    references = defaultdict(list)
    edges = []
    for i, row in enumerate(rows):
        keys = [row["trade_id"]]
        original = originals.get((row["trade_id"], row["ticker"]))
        if original is None:
            original = originals.get((row["trade_id"], row.get("source_ticker")), row)
        for event in _EVENTS:
            instant = row[event] or original[event]
            if instant is not None:
                keys.append((row["strategy"], row["ticker"], event, instant))
        edges.append(keys)
        for key in keys:
            references[key].append(i)
    seen = set()
    for i in range(len(rows)):
        if i in seen:
            continue
        stack, group = [i], []
        while stack:
            index = stack.pop()
            if index not in seen:
                seen.add(index)
                group.append(rows[index])
                for key in edges[index]:
                    stack.extend(references.pop(key, ()))
        yield group


def _issuers(groups):
    # A ticker mapping learned at a different time can suggest an issuer.
    # Applying it requires explicit evidence for that issuer at the exact
    # receiving strategy clock. Inferred identities never create new clocks.
    waiting = defaultdict(list)
    anchors, pending = set(), []
    for i, group in enumerate(groups):
        for row in group:
            waiting[row["strategy"], row["ticker"]].append((i, row))
            if row["issuer"]:
                pending.append((i, row["issuer"]))
                anchors.update((row["strategy"], row["issuer"], k, row[k]) for k in _EVENTS if row[k])
    aliases, assigned = {}, {}
    while pending:
        i, issuer = pending.pop()
        if i in assigned:
            _require(assigned[i] == issuer, "Conflicting linked issuer")
            continue
        assigned[i] = issuer
        for row in groups[i]:
            alias = row["strategy"], row["ticker"]
            _require(aliases.setdefault(alias, issuer) == issuer, "Conflicting ticker assignments in a strategy")
            for j, candidate in waiting.pop(alias, ()):
                if any((alias[0], issuer, k, candidate[k]) in anchors for k in _EVENTS):
                    pending.append((j, issuer))
    return assigned


def _prior_day(arrivals, trained, zone):
    try:
        clock = ZoneInfo(zone)
        # A midnight clock rollback can move a later receipt onto the prior date.
        day = trained[0].astimezone(clock).date()
        return all(instant.astimezone(clock).date() < day for instant, _ in arrivals)
    except (ZoneInfoNotFoundError, OverflowError) as exc:
        raise ValueError("Invalid ranking time zone or local date") from exc


def _resolve(rows, aliases=None):
    groups = list(_components(rows))
    issuers = _issuers(groups)
    positions = []
    training, reviews, zones = set(), {}, {}
    for i, group in enumerate(groups):
        facts = {}
        for row in group:
            for key in _EVENTS:
                value = row[key]
                if value is not None:
                    _require(facts.setdefault(key, value) == value, "Conflicting linked execution clock")
        if all(k in facts for k in _EVENTS):
            _require(facts["signal_at"] < facts["opened_at"], "Conflicting linked execution clocks")
        if aliases:
            _check_aliases(group, facts, issuers.get(i), aliases)
        sales = [row for row in group if "net_minor" in row]
        _require(len(sales) <= 1, "Duplicate outcome for a linked position")
        for row in group:
            if row.get("trained_at"):
                _require(sales and sales[0]["usable_at"] and sales[0]["usable_at"] < row["trained_at"],
                         "Training reuse requires an outcome already known before training")
                strategy, trained, zone = row["strategy"], row["trained_at"], row.get("ranking_zone")
                # Apply one review clock to every linked position at this use,
                # even when the submitting records arrive under different IDs.
                _require(reviews.setdefault((strategy, trained), zone) == zone,
                         "Different ranking clocks for the same review")
                training.add((i, strategy, trained))
                if zone is not None:
                    _require(zones.setdefault(strategy, zone) == zone, "Conflicting ranking zones for one strategy")
                    _require(_prior_day(sales[0]["arrivals"], trained, zone),
                             "Ranking requires all receipts before the local review date")
        if sales:
            positions.append({**sales[0], "issuer": issuers.get(i)})
    ranking_uses = sum(reviews[strategy, trained] is not None for _, strategy, trained in training)
    return positions, len(training), ranking_uses


def _summary(rows):
    completed = [row for row in rows if row["net_minor"] is not None]
    amounts = [row["net_minor"] for row in completed]
    # Earliest finishing interval first maximizes the disjoint count for each
    # issuer. No individual return is selected for a performance calculation.
    eligible = [row for row in completed if row["issuer"]]
    through, count = {}, 0
    for row in sorted(eligible, key=lambda item: item["ended_at"]):
        issuer = row["issuer"]
        if issuer not in through or row["opened_at"] >= through[issuer]:
            through[issuer] = row["ended_at"]
            count += 1
    return {"positions": len(rows), "completed": len(amounts), "unknown": len(rows) - len(amounts),
            "wins": sum(x > 0 for x in amounts), "losses": sum(x < 0 for x in amounts),
            "breakeven": amounts.count(0), "net_minor": sum(amounts) if amounts else None,
            "unresolved_issuer": len(completed) - len(eligible), "non_overlapping": count,
            "overlap": len(eligible) - count}


def review_outcomes(path: Path) -> dict:
    """Check one local historical bundle. Never infer identity from a bare ticker."""
    path = Path(path)
    _require(not path.is_symlink() and path.is_file(), "Use a regular local outcome file")
    data = _read(path)
    _require(isinstance(data, dict) and type(data.get("format")) is int and data["format"] in (1, 2, 3),
             "Invalid outcome file")
    declared = data["format"] == 3
    fields = _HEADER | {"ticker_aliases"} if declared else _HEADER
    _require(data.keys() == fields and type(data["synthetic"]) is bool, "Invalid outcome file")
    _require(type(data["currency"]) is str and re.fullmatch("[A-Z]{3}", data["currency"]),
             "Use one uppercase settlement currency")
    _require(type(data["issuer_scope"]) is str, "Declare a common issuer namespace")
    _label(data["issuer_scope"])
    cutoff = _instant(data["as_of"])
    outcomes, receipts, declarations = data["outcomes"], data["receipts"], data.get("ticker_aliases", [])
    if declared:
        _require(type(declarations) is list and declarations, "Expected one or more ticker aliases")
    _require(type(outcomes) is list and type(receipts) is list and outcomes
             and len(outcomes) + len(receipts) + len(declarations) <= 50_000,
             "Expected outcomes and up to 50000 combined records")
    paired = data["format"] >= 2
    sales = [_observation(row, cutoff, sale=True, paired=paired) for row in outcomes]
    links = [_observation(row, cutoff, sale=False, paired=paired) for row in receipts]
    rows = sales + links
    aliases = _apply_aliases(declarations, rows, cutoff) if declared else None
    _require(len({tuple(sorted((k, v) for k, v in row.items() if k != "source_ticker")) for row in links})
             == len(links), "Duplicate receipt")
    positions, uses, ranking_uses = _resolve(rows, aliases)
    strategies = defaultdict(list)
    for row in positions:
        strategies[row["strategy"]].append(row)
    report = {
        **{key: data[key] for key in ("format", "synthetic", "currency", "issuer_scope", "as_of")},
        "kind": "outcome_review", "input_id": _digest(data), "historical_only": True,
        "verified_accuracy": False, "automatic_promotion": False, "trading_authority": False,
        "source_verified": False, "receipts": len(links),
        "training_uses": uses,
        "overall": _summary(positions),
        "by_strategy": {name: _summary(strategies[name]) for name in sorted(strategies)},
        "limitations": [
            "Counts use the supplied clocks, identities, training receipts and after-cost amounts.",
            ("Non-overlapping holdings can still be correlated. Unknown outcomes and unidentified issuers "
             "cannot contribute to the non-overlapping count."),
        ],
    }
    if paired:
        closed = [row for row in positions if row["usable_at"]]
        report["timing"] = {
            "paired_outcomes": len(closed),
            "doubled_unfilled": sum(row["cost_evidence"]["doubled"]["state"] == "unfilled" for row in closed),
            "delayed_by_costs": sum(row["usable_at"] > row["known_at"] for row in closed),
            "ranking_uses": ranking_uses,
        }
        report["limitations"].append(
            "Cost receipts and ranking zones are declared. Timing checks cannot verify costs or missing records.")
    if declared:
        report["aliases"] = {
            "declared": len(declarations),
            "outcomes": sum("source_ticker" in row for row in sales),
            "receipts": sum("source_ticker" in row for row in links),
        }
        report["limitations"].append(
            "Ticker aliases are declared. They cannot establish an issuer or verify that listings are equivalent.")
    return report
