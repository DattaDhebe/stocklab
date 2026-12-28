"""A static, local view of one completed affordability review."""

from collections import Counter
from datetime import date
from html import escape
from math import isfinite
from pathlib import Path

from .calendar_receipts import canonical, parse_receipt

_CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f3f6fb;color:#14253e;font:15px/1.45 system-ui,sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1140px;margin:auto;padding:30px 24px;overflow-wrap:anywhere}
header,.line,.row{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
h1,h2,h3,p,ul,dl,dd{margin:0}
h1,h2,h3{line-height:1.2;letter-spacing:-.024em}
h1{font-size:clamp(26px,4vw,36px);margin:6px 0}
h2{font-size:20px}h3{font-size:18px}
p,footer{color:#485e77;font-size:14px;margin-top:7px}
small,dt,.brand{color:#415a78;font-size:12px;font-weight:650}
.brand{color:#2552ba;letter-spacing:.09em;text-transform:uppercase}
.brand:before{content:"";display:inline-block;width:20px;height:13px;border-left:6px solid #375ee6;
border-right:6px solid #007c70;border-bottom:5px solid #375ee6;margin-right:8px}
.tag{background:#fff0d4;color:#744405;border-radius:16px;font-weight:650;padding:5px 10px;font-size:13px}
.kept{background:#d8f6ed;color:#006151}
dl,.overview,.analysis{display:grid;gap:14px}
dl{grid-template-columns:repeat(3,minmax(0,1fr))}
dd{font-weight:675;font-size:17px}
.stats{margin:19px 0 14px;grid-template-columns:repeat(4,minmax(0,1fr));background:#10243d;color:white;
border-radius:16px;padding:17px 22px}
.stats dt{color:#cfddf2;letter-spacing:.06em;text-transform:uppercase}
.stats dd{font-size:26px}
.stats div:last-child dd{color:#68e4c4}
.overview{grid-template-columns:minmax(0,1.22fr) minmax(0,1fr);margin-bottom:22px}
section,article{min-width:0;background:white;border:1px solid #d8e2ee;padding:19px 21px;border-radius:16px}
ul{padding:0;list-style:none;margin-top:9px}
.row{font-size:14px;padding:8px 0;border-top:1px solid #e2eaf4}
.row:first-child{border:0}.row b{font-weight:650}.row span{color:#465c76}
.row .slot{font-weight:700;color:#006458}
summary{cursor:pointer;color:#204cb8;font-weight:650;padding:6px 0}
summary:focus-visible{outline:3px solid #365ee6}
.cash{font-size:27px;color:#214aa9;display:block;margin:10px 0 5px}
.budget{grid-template-columns:repeat(2,minmax(0,1fr));margin:8px 0}
article{margin:12px 0}
.analysis{grid-template-columns:1fr 1.3fr 1fr;align-items:center;margin-top:15px}
.analysis>div{min-width:0}.direction{font-size:18px;font-weight:700}
.scale{background:#f3f6fb;border-radius:12px;padding:14px}
.scale dl{gap:6px}.scale div:last-child{text-align:right}.scale div:nth-child(2){text-align:center}
.rail{height:7px;background:#007c70;margin:12px 4px;border-radius:4px}
.rail i{display:block;height:100%;position:relative;background:#bf5d28;border-radius:4px 0 0 4px}
.rail i:after{content:"";position:absolute;right:-7px;top:-4px;background:#173d97;width:11px;height:11px;
border-radius:50%;border:2px solid white}
.facts{display:block}.facts div{display:flex;justify-content:space-between;gap:9px;padding:4px 0}
.facts dd{font-size:14px;text-align:right}
.check{margin-bottom:20px}
footer{max-width:100ch;margin-top:16px}
@media(max-width:900px){.analysis{grid-template-columns:1fr 1.2fr}.analysis>div:first-child{grid-column:1/-1}}
@media(max-width:760px){main{padding:17px 12px}section,article{padding:16px 14px}
.overview,.analysis{grid-template-columns:minmax(0,1fr)}.stats{padding:15px;grid-template-columns:1fr 1fr}
.scale{padding:12px 9px}.scale dd{font-size:15px}.row{gap:5px}}
@media print{body{background:white}main{padding:0}article,section{break-inside:avoid}*{print-color-adjust:exact}}
"""

_REASONS = {
    "reference_feasible": "Fits the reference limits", "slot_limit": "Outside display limit",
    "size_below_lot": "Below one lot", "not_rise": "No rise signal",
    "screen_rejected": "Screen excluded", "nonpositive_at_target": "No net gain at target",
    "invalid_lot": "Invalid lot size", "size_limit": "Above independent size limit",
    "not_matched": "No match", "entry_risk": "Entry risk too high",
    "action_announced": "Corporate action announced", "review_missing": "Missing review",
    "session_missing": "Next session unknown", "dated_evidence_required": "Dated evidence required",
    "no_quote_window": "No time for a quote before the deadline",
}

_ENTRY_CSS = """
.coverage{margin-bottom:14px}
.coverage strong{font-size:17px;color:#214aa9}
.neutral{color:#415a78;background:#eaf0f8}
.reviews{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));
gap:10px;margin-top:14px;border-top:1px solid #d8e2ee;padding-top:12px}
.reviews>div{background:#f3f6fb;border-radius:12px;padding:11px 14px}
.reviews p{margin-top:4px}
"""


def _label(key):
    return escape(_REASONS.get(key, key.replace("_", " ").capitalize()))


def _number(n, *, price=False):
    if n is None:
        return "Unavailable"
    if type(n) not in (int, float) or not isfinite(n):
        raise ValueError("Invalid dashboard value")
    if 0 < abs(n) < .005:
        return f"{n:.6g}"
    if price and round(n, 2) != n:
        return f"{n:,.6f}".rstrip("0").rstrip(".")
    return f"{n:,.2f}"


def _facts(rows, style=""):
    return f'<dl class="{style}">' + "".join(
        f"<div><dt>{label}</dt><dd>{value}</dd></div>" for label, value in rows
    ) + "</dl>"


def _row(row, *, recheck=False):
    rank, slot = row["original_rank"], row["slot"]
    label = f"Rank {rank:,}" if rank is not None else "Unranked"
    result = _label(row["reason"]) if recheck or not slot else ""
    if slot:
        result = f"Slot {slot:,}" + (f" · {result}" if result else "")
    return (f'<li class="row"><span>{label}</span><b>{escape(row["ticker"])}</b>'
            f'<span class="{"slot" if slot else ""}">{result}</span></li>')


def _ranks(audit, matches):
    reviews = audit["reviews"]
    rows = [*reviews, *(m["affordability"] for m in matches
                        if m["affordability"]["original_rank"] > len(reviews))]
    # Always expose selected slots, even beyond the bounded review sample.
    leading = [r for i, r in enumerate(rows) if i < 5 or r["slot"]]
    remaining = [r for r in rows[5:] if not r["slot"]]
    listing = "<ul>" + "".join(map(_row, leading)) + "</ul>" if leading else "<p>No matches.</p>"
    if remaining:
        listing += (f'<details><summary>{len(remaining)} more reviewed names</summary><ul>'
                    + "".join(map(_row, remaining)) + "</ul></details>")
    if audit["reviews_omitted"]:
        listing += "<p>First 50 reviews plus any displayed names beyond rank 50.</p>"
    if reviews and not audit["feasible"]:
        listing += "<p>No feasible names. Original rows remain visible for review.</p>"
    return f"""<section><h2>Rank to slot</h2>
<p>Rank follows the filtered list. A slot marks a feasible name on display.</p>{listing}</section>"""


def _decisions(item):
    old, now = item["previous"], item["current"]

    def direction(view):
        return f'{_label(view["direction"])} · {_number(view["close"], price=True)}'

    before = direction(old) if old else "No earlier decision"
    changes = []
    for label, key in (("Changed", "changed_signals"), ("Added", "added_signals"), ("Lost", "lost_signals")):
        if item[key]:
            changes.append(label + " " + ", ".join(map(_label, item[key])))
    updates = [name for name in ("filing", "news") if item[name + "_updated"]]
    if updates:
        changes.append("Updated " + " and ".join(updates))
    detail = f'<p>{" · ".join(changes)}</p>' if changes else ""
    return f"""<div><small>Previous direction and close</small><div>{before}</div>
<p>Current · {_label(item['change'])}</p><div class="direction">{direction(now)}</div>{detail}</div>"""


def _levels(levels):
    if not levels or levels["entry_reference"] is None:
        return '<div class="scale">No entry, stop or target available.</div>'
    stop, close, target = (levels[k] for k in ("stop_loss", "entry_reference", "target"))
    if not 0 < stop < close < target:
        raise ValueError("Invalid price levels")
    labels = _facts([(name, _number(value, price=True))
                     for name, value in (("Stop", stop), ("Entry ref.", close), ("Target", target))])
    point = 100 * (close - stop) / (target - stop)
    return f"""<div class="scale">{labels}
<div class="rail" aria-hidden="true"><i style="width:{point:.5f}%"></i></div>
<p>Entry band {_number(levels['entry_low'], price=True)} to {_number(levels['entry_high'], price=True)}</p>
<p>Risk per share {_number(levels['risk_per_share_local'], price=True)} in local currency</p></div>"""


def _coverage(checks, matches, matched):
    required, examined, covered = checks["required"], checks["examined"], checks["covered"]
    reasons, excluded, examples = checks["reasons"], checks["excluded"], checks["examples"]
    visible = Counter((m["current"]["entry_review"] or {}).get("reason", "dated_evidence_required")
                      for m in matches)
    if (checks["trading_authority"] is not False or type(required) is not bool
            or any(type(n) is not int or n < 0 for n in (examined, covered, excluded))
            or any(type(n) is not int or n <= 0 for n in reasons.values())
            or sum(reasons.values()) + covered != examined or "covered" in reasons
            or examined != matched + excluded or excluded != (examined - covered if required else 0)
            or len(examples) > 5 or Counter(e["reason"] for e in examples) - Counter(reasons)
            or visible - Counter(covered=covered, **reasons) or required and visible["covered"] != len(matches)):
        raise ValueError("Inconsistent next-session review")
    mode = "Coverage required" if required else "Informational"
    count = f"{covered:,} of {examined:,} covered" if examined else "No stocks examined"
    policy = (f"{excluded:,} excluded before the display limit." if required
              else "Coverage does not filter this list.")
    breakdown = " · ".join(f"{_label(reason)} ({n:,})" for reason, n in sorted(reasons.items()))
    details = f"<p>{breakdown}</p>" if breakdown else ""
    if examples:
        rows = "".join(f'<li class="row"><b>{escape(e["ticker"])}</b><span>{_label(e["reason"])}</span></li>'
                       for e in examples)
        details += f"<details><summary>Examples without coverage</summary><ul>{rows}</ul></details>"
    return f"""<section class="coverage"><div class="line"><h2>Next-session review</h2>
<span class="tag neutral">{mode}</span></div><p><strong>{count}</strong> · {policy}</p>
<p>Calendar and corporate action checks are separate from the price forecast.</p>{details}</section>"""


def _extension_review(checks, remaining, matches):
    examined, excluded = checks["examined"], checks["excluded"]
    reasons, examples = checks["reasons"], checks["examples"]
    if (checks["trading_authority"] is not False
            or any(type(n) is not int or n < 0 for n in (examined, excluded))
            or examined != excluded + remaining or sum(reasons.values()) != excluded
            or len(examples) != min(5, excluded)
            or any(m["current"]["extension"]["within_limit"] is not True
                   or m["current"]["screen_status"] != "WATCH" for m in matches)):
        raise ValueError("Inconsistent extension review")
    rows = []
    for item in examples:
        label = _label(item["reason"])
        if item["reason"] == "above_limit":
            label += f' · {escape(str(item["close"]))} &gt; {escape(str(item["maximum_close"]))}'
        rows.append(f'<li class="row"><b>{escape(item["ticker"])}</b><span>{label}</span></li>')
    details = f'<ul>{"".join(rows)}</ul>' if rows else ""
    return f"""<section class="coverage"><h2>Daily price ceiling</h2>
<p><strong>{excluded:,} of {examined:,} excluded</strong> before next-session review.
The limit is the mean of the previous 20 closes plus three times the 14-session average true range.</p>
{details}</section>"""


def _instant(value):
    # Compare normalized UTC timestamps at full precision, including fractional seconds.
    return canonical(parse_receipt(value)).removesuffix("+00:00")


def _utc(value):
    clock = _instant(value).replace("T", " ")
    return clock.removesuffix(":00") + " UTC"


def _entry_note(review):
    expiry, deadline = review["expires_at"], review.get("coverage_expires_at")
    if expiry is not None:
        if deadline is not None and _instant(expiry) > _instant(deadline):
            raise ValueError("Quote window exceeds review coverage")
        end = f"Expires {_utc(expiry)} (exclusive)"
        if "opens_at" not in review:  # Older reports only supplied the expiry.
            return end
        opening = review["opens_at"]
        if _instant(opening) >= _instant(expiry):
            raise ValueError("Expected a positive quote window")
        return f"Opens {_utc(opening)}<br>{end}"
    if review.get("opens_at") is not None:
        raise ValueError("Unexpected quote opening without coverage")
    reason = _label(review["reason"])
    if review["reason"] == "no_quote_window":
        return f"{reason}<br>Evidence deadline {_utc(deadline)}"
    return reason


def _entry(label, view):
    title = f"<small>{label} entry review</small>"
    if not view:
        return f"<div>{title}<p>No earlier decision</p></div>"
    review = view["entry_review"]
    if review is None:
        return f"<div>{title}<p>Review unavailable · Dated evidence required</p></div>"
    status, reason, session = review["status"], review["reason"], review["session"]
    expiry, actions = review["expires_at"], review["actions"]
    style = {"covered": "kept", "blocked": "", "unavailable": "neutral"}[status]
    if ((status == "covered") != (reason == "covered") or (status == "covered") != (expiry is not None)
            or (status == "blocked") != (reason == "action_announced") or (status == "blocked") != bool(actions)
            or status != "unavailable" and not session or any(a["ex_date"] != session for a in actions)):
        raise ValueError("Inconsistent next-session status")
    day = date.fromisoformat(session).isoformat() if session else "Next session unknown"
    note = _entry_note(review)
    details = "".join(f'<p><b>{_label(a["kind"])}</b> · Ex-date {day}'
                      f' · Known {_utc(a["known_at"])}</p>' for a in actions)
    return f"""<div><div class="line">{title}<span class="tag {style}">{status.capitalize()}</span></div>
<p>{day}{' · ' + note if day != note else ''}</p>{details}</div>"""


def _card(item, retained):
    review = item["affordability"]
    levels = item["current"]["levels"] or {}
    slot, qty = review["slot"], review["quantity"]
    badge = f"Slot {slot:,}" if slot else "No trade"
    if slot and retained is not None:
        badge += " · Retained" if item["ticker"] in retained else " · Fresh choice"
    reason = _label(review["reason"])
    if review["reason"] == "screen_rejected":
        reason += " · " + ", ".join(map(_label, item["current"]["reasons"]))
    # Orders at a smaller explicit size have their own cash and stop amounts.
    budget = (item.get("order_analysis") or {}).get("current")
    cash = (budget["normal"].get("required_cash") if budget else levels.get("reserved_capital"))
    risk = (budget["normal"].get("planned_stop_loss") if budget else levels.get("planned_stop_loss"))
    facts = _facts([("Shares tested", f"{qty:,}" if qty is not None else "Unavailable"),
                    ("Cash needed", _number(cash if qty else None)),
                    ("Planned stop loss", _number(risk if qty else None)),
                    ("Net at target", _number(review["net_at_target"]))], "facts")
    reviews = ""
    if "entry_review" in item["current"]:
        reviews = (f'<div class="reviews">{_entry("Previous", item["previous"])}'
                   f'{_entry("Current", item["current"])}</div>')
    return f"""<article><div class="line"><h3>{escape(item['ticker'])} · Rank {review['original_rank']:,}</h3>
<span class="tag{' kept' if slot else ''}">{badge} · {reason}</span></div>
<div class="analysis">{_decisions(item)}{_levels(levels)}<div>{facts}</div></div>{reviews}</article>"""


def _validate(audit, matches, total):
    slots = [m["affordability"]["slot"] for m in matches if m["affordability"]["slot"] is not None]
    if (audit["trading_authority"] is not False or audit["shared_capital"] is not False
            or not len(slots) == audit["selected"] <= audit["feasible"] <= audit["eligible"] <= audit["reviewed"]
            or audit["reviewed"] != total or slots != list(range(1, len(slots) + 1))
            or len(audit["reviews"]) + audit["reviews_omitted"] != total):
        raise ValueError("Expected a reconciled independent pick review")
    for item in matches:
        row = item["affordability"]
        rank = row["original_rank"]
        if (item["ticker"] != row["ticker"] or row["shown"] is not True or not 1 <= rank <= total
                or rank <= len(audit["reviews"]) and audit["reviews"][rank - 1] != row
                or row["slot"] is not None and (row["feasible"] is not True or row["status"] != "WATCH"
                                                or row["reason"] != "reference_feasible")):
            raise ValueError("Inconsistent displayed pick")


def _page(report):
    audit, context, matches = report["affordability"], report["context"], report["matches"]
    _validate(audit, matches, report["matched"])
    coverage = _coverage(report["entry_checks"], matches, report["matched"]) if "entry_checks" in report else ""
    if "extension_checks" in report:
        coverage = _extension_review(report["extension_checks"], report["entry_checks"]["examined"], matches) + coverage
    kind = "Synthetic or mixed inputs" if context["data_kind"] == "synthetic_or_mixed" else "Unverified local inputs"
    prior = escape(report["previous_date"] or "No earlier decision")
    currency = escape(context.get("currency") or "local units")
    scale = _number(context.get("unit_scale", 1), price=True)
    capital = report["scenario_inputs"]["capital"]
    stats = _facts([(label, f"{audit[key]:,}") for label, key in (
        ("Reviewed", "reviewed"), ("Eligible", "eligible"), ("Feasible", "feasible"), ("Slots", "selected"))], "stats")
    limits = _facts([("Cash cap · 10%", _number(capital / 10)), ("Risk cap · 0.5%", _number(capital / 200))], "budget")
    checked = ""
    retained = None
    if audit.get("slot_checks"):
        rows = "".join(_row(r, recheck=True) for r in audit["slot_checks"])
        retained = {r["ticker"] for r in audit["slot_checks"] if r["reason"] == "retained"}
        checked = f"""<section class="check"><h2>Same-decision slot checks</h2>
<p>Only unchanged references keep priority. Changed names can still qualify on rank.</p><ul>{rows}</ul></section>"""
    cards = "".join(_card(item, retained) for item in matches)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>StockLab | Pick review</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';
base-uri 'none'; form-action 'none'"><style>{_CSS}{_ENTRY_CSS if coverage else ''}</style></head><body>
<main><header><div><div class="brand">StockLab · {escape(context['exchange'])}</div><h1>Ranked stock review</h1>
<p>Previous · {prior} &nbsp; Current · {escape(report['signal_date'])} &nbsp; {_label(report['basis'])} signals</p>
</div><span class="tag">{kind}</span></header>{stats}{coverage}
<div class="overview">{_ranks(audit, matches)}<section><h2>Independent budget</h2>
<strong class="cash">{_number(capital)} {currency}</strong>{limits}
<p>Each name uses the same unreserved capital. Sizes respect lot rules and 1% of prior volume.</p>
<p>Prices use quote units. One unit equals {scale} {currency}. Cash, planned loss and net gain use {currency}.</p>
</section></div>{checked}
{'<h2>Decision changes</h2>' if cards else ''}{cards}
<footer>Research only. This comparison does not establish accuracy or authorize trades. Entry uses the decision
close. Net at target assumes an illustrative sale after costs and slippage. The five-session simulation has
no target exit. Gaps can exceed the planned loss.</footer></main></body></html>
"""


def write_pick_dashboard(report, path: Path) -> None:
    """Create one new offline HTML file from an existing affordable-first report."""
    from .study import _outside_forecast_book

    _outside_forecast_book(path)
    path = Path(path)
    if path.suffix.lower() != ".html":
        raise ValueError("Choose a new .html file for the pick dashboard")
    if path.exists():
        raise FileExistsError("Choose a new pick dashboard file")
    try:
        page = _page(report)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError):
        raise ValueError("Supply a complete affordable-first pick review") from None
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(page)
