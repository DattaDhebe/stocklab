"""Separate the close-time proposal and chosen cost test from any later opening."""

from collections import Counter, deque
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256

from .economics import _GAP, _decimal, _reservation_cost
from .evidence import _require
from .lot_sensitivity import LotOutcomes
from .sale_labels import _plain
from .snapshot import _encode


def _charges(terms, buy, sale, total, flat_sale):
    """Split only unambiguous standalone fixed lines. Mixed invoices may round jointly."""
    schedule = terms.charges
    if schedule is None:
        debit = buy * (1 + terms.buy_cost)
        credit = flat_sale * (1 - terms.sell_cost)
        return "0", _plain(total), str(Fraction(debit) / Fraction(credit) - 1)
    rules = schedule.buy + schedule.sell + schedule.session
    if not any(line.rate for line in rules):
        # A zero projected sale has no invoice. Break-even still requires a
        # positive sale, so price that ticket independently from the projection.
        tickets = (schedule.assess("buy", buy, terms.multiple).total
                   + schedule.assess("sell", flat_sale, terms.multiple).total)
        return _plain(total), "0", str(Fraction(buy + tickets) / Fraction(flat_sale) - 1)
    if any(line.rate and (line.fixed or line.minimum or line.on) for line in rules):
        return None, None, None
    fixed = sum((line.amount(buy, {}) for line in schedule.buy + schedule.session if not line.rate), Decimal(0))
    if sale:
        fresh = schedule.assess("sell", sale, terms.multiple)
        combined = schedule.sale_after_buy(buy, sale, terms.multiple)
        lines = schedule.sell + (schedule.session if fresh.total >= combined.total else ())
        fixed += sum(line.amount(sale, {}) for line in lines if not line.rate)
    # As in the venue invoice, multiply after each standalone line has rounded.
    fixed *= terms.multiple
    # A rounded, variable invoice can jump across zero more than once.
    return _plain(fixed), _plain(total - fixed), None


def proposal(row, stage, quantity=None, ordinary=None):
    """Use the selected hurdle schedule for the chosen permutation at the close."""
    value = row.get("expected_gross")
    details = {"stage": stage, "proposed_quantity": quantity,
               "forecast": _plain(_decimal(value)) if value is not None else None,
               "raw_open": None, "gain": None, "charges": None, "fixed_charges": None,
               "other_charges": None, "slippage": None, "break_even": None}
    if not quantity:
        return details
    move = _decimal(value)
    opening = _decimal(row["close"]) * (1 - _GAP)
    details["raw_open"] = _plain(opening)
    if move < -1:
        # The unbounded correction is retained, but negative sale prices
        # cannot be invoiced or fed to a simulated settlement.
        return dict(details, unpriced="negative_sale_price", cost_cause="negative_price")
    entry, exit_price = opening * (1 + ordinary.slip), opening * (1 + move)
    _, loss = _reservation_cost(ordinary, entry, quantity, exit_price)
    units = quantity * ordinary.scale
    buy, flat_sale = entry * units, opening * (1 - ordinary.slip) * units
    sale = (1 + move) * flat_sale
    charges = sale - buy + loss
    fixed, other, threshold = _charges(ordinary, buy, sale, charges, flat_sale)
    if stage == "cost_hurdle":
        if sale <= buy:
            cause = "nonpositive_before_charges"
        elif fixed is None:
            cause = "inseparable"
        elif Decimal(fixed) > loss:
            cause = "fixed_charges_decisive"
        else:
            cause = "other_charges"
        details["cost_cause"] = cause
    return dict(details, gain=_plain(-loss), charges=_plain(charges), fixed_charges=fixed,
                other_charges=other, break_even=threshold,
                slippage=_plain(opening * units * ordinary.slip * (2 + move)))


class OrderReview:
    """Count one disposition per considered offer and one opening per reservation."""

    def __init__(self, limit):
        self.stages, self.reasons, self.openings, self.refusals = (Counter() for _ in range(4))
        self.causes = dict.fromkeys(("negative_price", "nonpositive_before_charges", "fixed_charges_decisive",
                                    "other_charges", "inseparable"), 0)
        self.sized = self.zero = self.shares = self.reserved = self.bought = 0
        self.details = deque(maxlen=limit)
        self.pending = {}
        self.lots = LotOutcomes()
        self.digest = sha256()

    def record(self, day, row, plan):
        detail = plan.get("order_review") or proposal(row, "screen")
        reason = plan["reason"]
        item = dict(detail, signal_date=str(day), ticker=row["ticker"], issuer=row["issuer"],
                    rank=row["rank"], allocation_rank=plan.get("allocation_rank"), reason=reason, opening=None)
        qty = item["proposed_quantity"]
        self.stages[item["stage"]] += 1
        if item["stage"] == "cost_hurdle":
            self.causes[item["cost_cause"]] += 1
        if qty is not None:
            self.zero += qty == 0
            self.sized += qty > 0
            self.shares += qty
        if plan.get("quantity"):
            key = day, row["ticker"], row["issuer"]
            _require(key not in self.pending and qty == plan["quantity"], "Inconsistent proposed reservation")
            self.reserved += qty
            self.pending[key] = item
            self.lots.reserve(day, row, item)
            item["opening"] = {"status": "pending"}
        else:
            self.reasons[reason] += 1
        self.details.append(item)
        self.digest.update(_encode(item) + b"\n")

    def opened(self, day, lot, result):
        key = lot.signal, lot.row["ticker"], lot.row["issuer"]
        item = self.pending.pop(key)
        filled = result["status"] != "unfilled"
        status = "filled" if filled else "unfilled"
        quantity = result["quantity"] if filled else 0
        reason = None if filled else result["reason"]
        self.openings[status] += 1
        self.bought += quantity
        if not filled:
            self.refusals[reason] += 1
            self.lots.refuse(lot)
        item["opening"] = {"date": str(day), "status": status, "quantity": quantity, "reason": reason}
        self.digest.update(_encode([str(key[0]), *key[1:], item["opening"]]) + b"\n")

    def report(self, book):
        stages, reasons = self.stages, self.reasons
        total, waiting = sum(stages.values()), len(self.pending)
        unsized = total - self.sized - self.zero
        open_lots = sum(lot.entered for lot in book.lots)
        _require(total == book.considered and stages["reserved"] == book.reserved
                 and stages["cost_hurdle"] == sum(self.causes.values()) == reasons["cost_hurdle"]
                 and reasons + self.refusals == book.reasons and book.unfilled == self.openings["unfilled"]
                 and self.sized == book.reserved + stages["cost_hurdle"] + stages["quantity"]
                 and self.openings["filled"] == len(book.sales) + open_lots
                 and book.reserved == sum(self.openings.values()) + waiting
                 and waiting == len(book.lots) - open_lots, "Inconsistent order or opening totals")
        opening = {"pending": 0 if book.halt else waiting, "unresolved": waiting if book.halt else 0,
                   "filled": self.openings["filled"], "unfilled": self.openings["unfilled"],
                   "filled_shares": self.bought, "reasons": dict(self.refusals)}
        details = deepcopy(list(self.details))
        digest = self.digest.copy()
        if book.halt:
            digest.update(_encode(book.halt) + b"\n")
            for item in details:
                if item["opening"] == {"status": "pending"}:
                    item["opening"] = {"status": "unresolved", "reason": book.halt["reason"]}
        return {
            "considered": total, "stages": dict(stages), "reasons": dict(reasons),
            "unsized": unsized, "zero_quantity": self.zero, "proposed": self.sized,
            "proposed_shares": self.shares, "cost_hurdle": stages["cost_hurdle"],
            "cost_causes": dict(self.causes),
            "quantity_veto": reasons["quantity_veto"], "quantity_unavailable": reasons["quantity_unavailable"],
            "reserved": book.reserved, "reserved_shares": self.reserved, "opening": opening,
            "lot_test": self.lots.report(book),
            "completed": len(book.sales), "details": details, "details_omitted": total - len(details),
            "reconciled": True, "digest": digest.hexdigest(),
        }
