"""Writing imported marketplace orders and returns.

Imported orders are a record of what a marketplace already sold: they never change stock. Daily sales are
raised to at least what the stored orders add up to, per channel, so importing orders for days whose sales
were already imported doesn't count them twice.
"""
from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..models import MarketplaceListing, MarketplaceOrder, Product, ReturnStat, SalesChannelDaily, SalesDaily
from ..security import new_id
from . import cod, orders, shipping, unit_economics as ue
from .ledger import IST

STATUSES = [  # first match wins, so the endings come before the steps that lead to them
    ("rto", ("rto", "return_to_origin", "returned_to_origin", "undelivered", "courier_return", "returning_to_seller")),
    ("cancelled", ("cancel",)),
    ("returned", ("return", "refunded")),
    ("delivered", ("delivered", "completed")),
    ("confirmed", ("unshipped", "unfulfilled", "pending", "ready_to_ship", "approved", "packed", "processing", "new", "confirmed", "hold", "placed", "created")),
    ("dispatched", ("shipped", "dispatch", "transit", "fulfilled", "out_for_delivery", "picked")),
]
DONE = ("returned", "rto")


def slug(v: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", v.lower()).strip("_")


def status_of(raw: Optional[str]) -> Optional[str]:
    s = slug(raw or "")
    return next((ours for ours, words in STATUSES if any(w in s for w in words)), None) if s else None


def payment_of(raw: Optional[str]) -> Optional[str]:
    s = slug(raw or "")
    if not s:
        return None
    return "cod" if "cod" in s.split("_") or "cash" in s or "postpaid" in s else "prepaid"


def moment(raw: str) -> Optional[datetime]:
    """A timestamp in the file, as UTC. Times without an offset are India time."""
    raw = raw.strip().replace("Z", "+00:00")
    raw = re.sub(r"\s*([+-]\d{2}):?(\d{2})$", r"\1:\2", raw) if re.search(r"\d{2}:\d{2}.*[+-]\d{2}:?\d{2}$", raw) else raw
    try:
        t = datetime.fromisoformat(raw)
    except ValueError:
        for fmt in ("%b %d, %Y %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d/%m/%Y %H:%M"):
            try:
                t = datetime.strptime(raw, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if len(raw) <= 10:
        return None  # a date only
    return (t if t.tzinfo else t.replace(tzinfo=IST)).astimezone(timezone.utc)


def _key(channel: str, ref: str, sku: str) -> tuple[str, str, str]:
    return channel, ref.strip().upper(), sku


def _order_sums(db: Session, business_id: int, skus: set[str]) -> dict[tuple, tuple[int, int, int]]:
    rows = db.execute(select(MarketplaceOrder.sale_day, MarketplaceOrder.sku, MarketplaceOrder.channel, func.sum(MarketplaceOrder.quantity),
                             func.count(), func.sum(MarketplaceOrder.gross_amount)).where(
        MarketplaceOrder.business_id == business_id, MarketplaceOrder.status != "cancelled")
        .group_by(MarketplaceOrder.sale_day, MarketplaceOrder.sku, MarketplaceOrder.channel)).all()
    return {(d, s, c): (int(u), int(n), int(r)) for d, s, c, u, n, r in rows if s in skus}


def sync_sales(db: Session, business_id: int, before: dict, after: dict) -> None:
    """Carry changed order sums into the daily sales. A day's sales with no channel may be these same orders,
    so they are used up before the day's total grows."""
    changed: dict[tuple[date, str], list[str]] = defaultdict(list)
    for k in set(before) | set(after):
        if before.get(k) != after.get(k):
            changed[k[:2]].append(k[2])
    if not changed:
        return
    channels: dict[tuple, dict[str, SalesChannelDaily]] = defaultdict(dict)
    for c in db.scalars(select(SalesChannelDaily).where(SalesChannelDaily.business_id == business_id)).all():
        channels[(c.day, c.sku)][c.channel] = c
    days = {(s.day, s.sku): s for s in db.scalars(select(SalesDaily).where(SalesDaily.business_id == business_id)).all()}
    fields = ("units", "orders", "revenue")
    for key, chs in changed.items():
        split = channels[key]
        old_sum = [sum(getattr(c, f) for c in split.values()) for f in fields]
        for ch in chs:
            was, now = before.get((*key, ch), (0, 0, 0)), after.get((*key, ch), (0, 0, 0))
            row = split.get(ch)
            if row is None:
                row = split[ch] = SalesChannelDaily(business_id=business_id, day=key[0], sku=key[1], channel=ch, units=0, orders=0, revenue=0)
                db.add(row)
            for i, f in enumerate(fields):
                have = getattr(row, f)
                setattr(row, f, now[i] if have <= was[i] else max(have, now[i]))
        new_sum = [sum(getattr(c, f) for c in split.values()) for f in fields]
        day = days.get(key)
        if day is None:
            day = SalesDaily(business_id=business_id, day=key[0], sku=key[1], units=0, orders=0, revenue=0)
            db.add(day)
        for f, old, new in zip(fields, old_sum, new_sum):
            total = getattr(day, f)
            setattr(day, f, max(total, new) if new >= old else new + max(0, total - old))
    db.flush()


def _add_history(db: Session, business_id: int, stats: dict[tuple[str, str], list]) -> None:
    """Orders and returns per pincode: [orders, returns, city]."""
    rows = {(r.pincode, r.sku): r for r in db.scalars(select(ReturnStat).where(ReturnStat.business_id == business_id)).all()}
    for (pin, sku), (n, back, city) in stats.items():
        r = rows.get((pin, sku))
        if r:
            r.orders, r.returns = max(0, r.orders + n), max(0, r.returns + back)
        elif n > 0:
            db.add(ReturnStat(business_id=business_id, pincode=pin, city=(city or "")[:80], sku=sku, orders=n, returns=max(0, back)))
    db.flush()


def write_orders(ctx, rows: list[dict], fail: Callable[[int, str], None], h) -> None:
    """``h`` is services/imports.py, for its value readers."""
    db, bid = ctx.db, ctx.business_id
    cat, channels, now = ctx.catalogue(), ue.channels(db, bid), datetime.now(timezone.utc)
    found: dict[tuple, dict] = {}
    for i, row in enumerate(rows, start=2):
        try:
            ref = h._text(row, "order_id", 80)
            channel = h._channel(row) or ctx.channel
            if not channel:
                raise h.RowError(f"can't tell which marketplace order {ref} is from; choose the channel or add a channel column")
            raw_status = row.get("status")
            status = status_of(raw_status)
            if raw_status and not status:
                raise h.RowError(f'order status "{raw_status[:40]}" isn\'t known')
            units = int(h._num(row, "units", minimum=0, integer=True, required=status != "cancelled") or 0)
            p = h._sku(row, cat)
            at = moment(row.get("date") or "")
            day = at.astimezone(IST).date() if at else h._date(row, "date")
            at = at or datetime.combine(day, time(12, 0), IST).astimezone(timezone.utc)
            if day > now.astimezone(IST).date():
                raise h.RowError(f"date {day.isoformat()} is in the future")
            if day < now.date() - timedelta(days=3650):
                raise h.RowError(f"date {day.isoformat()} is more than 10 years ago")
            if units == 0 and status != "cancelled":
                raise h.RowError('"units" must be greater than 0')
            revenue = h._paise(row, "revenue", required=False, minimum=0)
            price = h._paise(row, "price", required=False, minimum=0)
            if revenue is None and price is not None:
                revenue = max(0, price * units - (h._paise(row, "discount", required=False, minimum=0) or 0))
            pin = re.sub(r"\D", "", row.get("pincode") or "")
        except h.RowError as e:
            fail(i, str(e))
            continue
        f = found.setdefault(_key(channel, ref, p.sku), {"ref": ref, "p": p, "channel": channel, "units": 0, "revenue": None, "at": at, "day": day,
                                                         "status": status, "payment": payment_of(row.get("payment_method")),
                                                         "pin": pin if h.PIN_RE.match(pin) else None,
                                                         "city": (row.get("city") or "")[:80] or None, "state": (row.get("state") or "")[:80] or None})
        f["units"] += units
        if revenue is not None:
            f["revenue"] = (f["revenue"] or 0) + revenue

    skus = {f["p"].sku for f in found.values()}
    before = _order_sums(db, bid, skus)
    stored = {_key(o.channel, o.external_order_id or o.id, o.sku): o for o in db.scalars(
        select(MarketplaceOrder).where(MarketplaceOrder.business_id == bid)).all()}
    listings = {(l.channel, l.sku): l for l in db.scalars(select(MarketplaceListing).where(MarketplaceListing.business_id == bid)).all()}
    history: dict[tuple[str, str], list] = defaultdict(lambda: [0, 0, None])

    def count(o: MarketplaceOrder, n: int, back: int) -> None:
        if o.customer_pincode:
            s = history[(o.customer_pincode, o.sku)]
            s[0] += n
            s[1] += back
            s[2] = s[2] or o.customer_city

    for key, f in found.items():
        o, p, ch = stored.get(key), f["p"], channels[f["channel"]]
        if o is None and not f["units"]:
            ctx.unchanged += 1  # a cancelled line that never had units
            continue
        listing = listings.get((f["channel"], p.sku))
        if o is None:
            status = f["status"] or "confirmed"
            o = MarketplaceOrder(
                id=new_id("ORD"), business_id=bid, channel=f["channel"], listing_id=listing.id if listing else "", sku=p.sku, product_name=p.name,
                **_money(p, ch, listing, f), status=status, sale_day=f["day"], customer_city=f["city"], customer_state=f["state"],
                customer_pincode=f["pin"], external_order_id=f["ref"], created_at=f["at"], payment_method=f["payment"], origin="import",
                idempotency_key="import:" + hashlib.sha256("|".join(key).encode()).hexdigest()[:60])
            if status == "confirmed":
                risk = cod.assess(db, p, pincode=f["pin"], payment=f["payment"], quantity=f["units"], gross=o.gross_amount)
                o.risk_score, o.risk_reasons = risk["score"], risk["reasons"]
            db.add(o)
            if status != "cancelled":
                count(o, 1, 1 if status in DONE else 0)
            ctx.created += 1
            ctx.touched_skus.add(p.sku)
            continue
        if o.origin != "import":
            ctx.unchanged += 1  # recorded here, with its own stock and status
            continue
        changed = False
        status = f["status"]
        if status and status != o.status and o.status not in DONE:  # an order file doesn't undo a return
            count(o, (status != "cancelled") - (o.status != "cancelled"), 1 if status in DONE else 0)
            o.status, changed = status, True
            shipping.settled(db, o)
        if f["units"] and (f["units"] != o.quantity or (f["revenue"] is not None and f["revenue"] != o.gross_amount)):
            orders.set_money(o, _money(p, ch, listing, f))
            changed = True
        if changed:
            ctx.updated += 1
            ctx.touched_skus.add(p.sku)
        else:
            ctx.unchanged += 1
    db.flush()
    _add_history(db, bid, history)
    sync_sales(db, bid, before, _order_sums(db, bid, skus))


def _money(p: Product, ch, listing: Optional[MarketplaceListing], f: dict) -> dict:
    """The order's amounts at the seller's fee rates; the sale value comes from the file when it has one."""
    if listing:
        ch = ue.for_listing(ch, listing.commission_pct)
    if f["revenue"] is None:
        return orders.order_money(p, ch, orders.price_on(listing, p) if listing else p.price, f["units"])
    return orders.order_money(p, ch, round(f["revenue"] / f["units"]), f["units"], gross=f["revenue"])


def write_returns(ctx, rows: list[dict], fail: Callable[[int, str], None], h) -> None:
    db, bid = ctx.db, ctx.business_id
    by_ref: dict[str, list[MarketplaceOrder]] = defaultdict(list)
    for o in db.scalars(select(MarketplaceOrder).where(MarketplaceOrder.business_id == bid)).all():
        for ref in {o.id.upper(), (o.external_order_id or o.id).strip().upper()}:
            by_ref[ref].append(o)
    history: dict[tuple[str, str], list] = defaultdict(lambda: [0, 0, None])
    now = datetime.now(timezone.utc)
    for i, row in enumerate(rows, start=2):
        try:
            ref = h._text(row, "order_id", 80)
            channel, sku = h._channel(row) or ctx.channel, (row.get("sku") or "").strip().upper()
            matches = [o for o in by_ref.get(ref.upper(), []) if (not channel or o.channel == channel) and (not sku or o.sku == sku)]
            if not matches:
                raise h.RowError(f"order {ref}{f' with {sku}' if sku else ''} isn't stored here; import the orders first")
            if len({o.channel for o in matches}) > 1:
                raise h.RowError(f"order {ref} exists on more than one channel; add a channel column")
            raw = row.get("return_date") or ""
            at = moment(raw)
            if not at and raw:
                at = datetime.combine(h._date(row, "return_date"), time(12, 0), IST).astimezone(timezone.utc)
            at = min(at or now, now)
            target = "rto" if status_of(row.get("return_type")) == "rto" or "courier" in (row.get("return_type") or "").lower() else "returned"
        except h.RowError as e:
            fail(i, str(e))
            continue
        for o in matches:
            if o.status in DONE:
                ctx.unchanged += 1
                continue
            if o.origin != "import":
                try:
                    orders.transition(db, o, "rto" if target == "rto" else "return")  # puts its stock back too
                    db.flush()
                except ApiError as e:
                    fail(i, f"order {ref}: {e.message}")
                    continue
            elif o.status == "cancelled":
                fail(i, f"order {ref} was cancelled, so it can't be returned")
                continue
            else:
                o.status = target
                if o.customer_pincode:
                    s = history[(o.customer_pincode, o.sku)]
                    s[1] += 1
            setattr(o, "rto_at" if target == "rto" else "returned_at", at)
            ctx.updated += 1
    db.flush()
    _add_history(db, bid, history)
