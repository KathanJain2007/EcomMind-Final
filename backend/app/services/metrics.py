"""Sales metrics: the one place revenue, orders, units, AOV and margin are computed.

Every page that shows these numbers (Overview, Sales Analytics, Selling, Business
reports) reads them through this module, so the same window always gives the
same value.

The window is defined once: the last N *full* days in India time, ending
yesterday. Today is left out because it is still in progress, and a partial
day would make "last 30 days" change every hour.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Iterator, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Product, SalesChannelDaily, SalesDaily

IST = timezone(timedelta(hours=5, minutes=30))
UNASSIGNED = "unassigned"
CHANNEL_IDS = ("amazon", "flipkart", "meesho", "shopify", "instagram")
WINDOW_NOTE = "Last {days} full days in India time, {start} to {end}. Today is not included until it ends."


def ist_today(now: Optional[datetime] = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(IST).date()


def midnight_utc(day: date) -> datetime:
    """The moment a day starts in India."""
    return datetime.combine(day, time(0), IST).astimezone(timezone.utc)


@dataclass(frozen=True)
class Window:
    start: date
    end: date

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def out(self) -> dict:
        return {"start": self.start.isoformat(), "end": self.end.isoformat(), "days": self.days,
                "label": WINDOW_NOTE.format(days=self.days, start=f"{self.start:%d %b %Y}", end=f"{self.end:%d %b %Y}")}


def window(days: int, offset_windows: int = 0, today: Optional[date] = None) -> Window:
    """The last ``days`` full IST days; ``offset_windows=1`` is the window before that (for deltas)."""
    end = (today or ist_today()) - timedelta(days=1 + offset_windows * days)
    return Window(end - timedelta(days=days - 1), end)


def _empty() -> dict:
    return {"units": 0, "orders": 0, "revenue": 0, "cogs": 0}


def _finish(t: dict) -> dict:
    """Add the derived figures. Money stays in paise."""
    t = dict(t)
    t["grossProfit"] = t["revenue"] - t["cogs"]
    t["avgOrderValue"] = round(t["revenue"] / t["orders"]) if t["orders"] else 0
    t["grossMarginPct"] = round(t["grossProfit"] / t["revenue"] * 100, 1) if t["revenue"] else None
    return t


def _catalogue(db: Session, business_id: int, category: Optional[str], skus: Optional[Iterable[str]]) -> dict[str, Product]:
    rows = db.scalars(select(Product).where(Product.business_id == business_id)).all()
    wanted = {s.upper() for s in skus} if skus else None
    return {p.sku: p for p in rows
            if (not category or category == "All" or p.category == category) and (wanted is None or p.sku in wanted)}


def totals(db: Session, business_id: int, w: Window, *, category: Optional[str] = None,
           skus: Optional[Iterable[str]] = None) -> dict:
    """Units, orders, revenue, COGS, gross profit, AOV and gross margin over a window.

    COGS uses each product's current unit cost (cost history isn't stored yet)."""
    cat = _catalogue(db, business_id, category, skus)
    rows = db.execute(select(SalesDaily.sku, func.sum(SalesDaily.units), func.sum(SalesDaily.orders), func.sum(SalesDaily.revenue))
                      .where(SalesDaily.business_id == business_id, SalesDaily.day >= w.start, SalesDaily.day <= w.end)
                      .group_by(SalesDaily.sku)).all()
    t = _empty()
    for sku, u, o, r in rows:
        p = cat.get(sku)
        if not p:
            continue
        t["units"] += int(u or 0)
        t["orders"] += int(o or 0)
        t["revenue"] += int(r or 0)
        t["cogs"] += int(u or 0) * p.cost
    return _finish(t)


def by_product(db: Session, business_id: int, w: Window, *, category: Optional[str] = None) -> list[dict]:
    cat = _catalogue(db, business_id, category, None)
    rows = db.execute(select(SalesDaily.sku, func.sum(SalesDaily.units), func.sum(SalesDaily.orders), func.sum(SalesDaily.revenue))
                      .where(SalesDaily.business_id == business_id, SalesDaily.day >= w.start, SalesDaily.day <= w.end)
                      .group_by(SalesDaily.sku)).all()
    agg = {sku: (int(u or 0), int(o or 0), int(r or 0)) for sku, u, o, r in rows}
    out = []
    for p in cat.values():
        u, o, r = agg.get(p.sku, (0, 0, 0))
        t = _finish({"units": u, "orders": o, "revenue": r, "cogs": u * p.cost})
        out.append({"sku": p.sku, "name": p.name, "category": p.category, "icon": p.icon, **t,
                    "marginPct": round((p.price - p.cost) / p.price * 100, 1) if p.price else None})
    return sorted(out, key=lambda x: -x["revenue"])


def daily(db: Session, business_id: int, w: Window, *, category: Optional[str] = None,
          skus: Optional[Iterable[str]] = None) -> list[dict]:
    cat = _catalogue(db, business_id, category, skus)
    rows = db.execute(select(SalesDaily.day, SalesDaily.sku, SalesDaily.units, SalesDaily.orders, SalesDaily.revenue)
                      .where(SalesDaily.business_id == business_id, SalesDaily.day >= w.start, SalesDaily.day <= w.end)).all()
    by_day = {w.start + timedelta(days=i): {"revenue": 0, "orders": 0, "units": 0} for i in range(w.days)}
    for d, sku, u, o, r in rows:
        if sku in cat:
            b = by_day[d]
            b["units"] += int(u)
            b["orders"] += int(o)
            b["revenue"] += int(r)
    return [{"date": d.isoformat(), **v} for d, v in sorted(by_day.items())]


def daily_by_sku(db: Session, business_id: int, w: Window, *, category: Optional[str] = None,
                 skus: Optional[Iterable[str]] = None) -> list[dict]:
    """One row per (day, SKU) with sales, oldest first; used by reports."""
    cat = _catalogue(db, business_id, category, skus)
    rows = db.execute(select(SalesDaily.day, SalesDaily.sku, SalesDaily.units, SalesDaily.orders, SalesDaily.revenue)
                      .where(SalesDaily.business_id == business_id, SalesDaily.day >= w.start, SalesDaily.day <= w.end)
                      .order_by(SalesDaily.day, SalesDaily.sku)).all()
    split = channel_split_by_day(db, business_id, w)
    return [{"date": d.isoformat(), "sku": sku, "units": int(u), "orders": int(o), "revenue": int(r),
             "channels": split.get((d, sku), {})}
            for d, sku, u, o, r in rows if sku in cat and (u or o or r)]


def channel_split_by_day(db: Session, business_id: int, w: Window) -> dict[tuple[date, str], dict[str, int]]:
    rows = db.execute(select(SalesChannelDaily.day, SalesChannelDaily.sku, SalesChannelDaily.channel, SalesChannelDaily.revenue)
                      .where(SalesChannelDaily.business_id == business_id, SalesChannelDaily.day >= w.start,
                             SalesChannelDaily.day <= w.end)).all()
    out: dict[tuple[date, str], dict[str, int]] = defaultdict(dict)
    for d, sku, ch, r in rows:
        out[(d, sku)][ch] = int(r)
    return out


def attributed(db: Session, business_id: int, w: Window, *, category: Optional[str] = None,
               skus: Optional[Iterable[str]] = None) -> Iterator[tuple[date, Product, str, int, int, int]]:
    """(day, product, channel, units, orders, revenue) for every stored sale. Whatever part of a day's total has
    no channel row is "Unassigned", so the parts always add up to the same total as ``totals``."""
    cat = _catalogue(db, business_id, category, skus)
    t_rows = db.execute(select(SalesDaily.day, SalesDaily.sku, SalesDaily.units, SalesDaily.orders, SalesDaily.revenue)
                        .where(SalesDaily.business_id == business_id, SalesDaily.day >= w.start, SalesDaily.day <= w.end,
                               SalesDaily.sku.in_(list(cat)))).all()
    c_rows = db.execute(select(SalesChannelDaily.day, SalesChannelDaily.sku, SalesChannelDaily.channel, SalesChannelDaily.units,
                               SalesChannelDaily.orders, SalesChannelDaily.revenue)
                        .where(SalesChannelDaily.business_id == business_id, SalesChannelDaily.day >= w.start,
                               SalesChannelDaily.day <= w.end, SalesChannelDaily.sku.in_(list(cat)))).all()
    per_day: dict[tuple[date, str], list] = defaultdict(list)
    for d, sku, ch, u, o, r in c_rows:
        per_day[(d, sku)].append((ch, int(u), int(o), int(r)))
    for d, sku, u, o, r in t_rows:
        p = cat[sku]
        left_u, left_o, left_r = int(u), int(o), int(r)
        for ch, cu, co, cr in per_day.get((d, sku), []):
            # Never attribute more than the day's total (a stale split after the total was lowered).
            cu, co, cr = min(cu, left_u), min(co, left_o), min(cr, left_r)
            left_u, left_o, left_r = left_u - cu, left_o - co, left_r - cr
            if cu or co or cr:
                yield d, p, ch, cu, co, cr
        if left_u or left_o or left_r:
            yield d, p, UNASSIGNED, left_u, left_o, left_r


def by_channel(db: Session, business_id: int, w: Window, *, category: Optional[str] = None,
               skus: Optional[Iterable[str]] = None) -> list[dict]:
    """Sales per channel, plus "Unassigned"; the channels always add up to ``totals``."""
    acc: dict[str, dict] = {ch: _empty() for ch in (*CHANNEL_IDS, UNASSIGNED)}
    for _, p, ch, u, o, r in attributed(db, business_id, w, category=category, skus=skus):
        b = acc.setdefault(ch, _empty())
        b["units"] += u
        b["orders"] += o
        b["revenue"] += r
        b["cogs"] += u * p.cost
    return [{"channel": ch, **_finish(v)} for ch, v in acc.items()]


def by_listing(db: Session, business_id: int, w: Window) -> dict[tuple[str, str], dict]:
    """The same sales as ``by_channel``, split by (channel, SKU)."""
    acc: dict[tuple[str, str], dict] = defaultdict(_empty)
    for _, p, ch, u, o, r in attributed(db, business_id, w):
        b = acc[(ch, p.sku)]
        b["units"] += u
        b["orders"] += o
        b["revenue"] += r
    return acc


def delta_pct(cur: float, prev: float) -> Optional[float]:
    return round((cur - prev) / abs(prev) * 100, 1) if prev else None  # abs: a smaller loss is an improvement


def summary(db: Session, business_id: int, days: int, *, category: Optional[str] = None) -> dict:
    """Totals for the window plus % change against the window before it."""
    w = window(days)
    cur = totals(db, business_id, w, category=category)
    prev = totals(db, business_id, window(days, 1), category=category)
    keys = ("revenue", "orders", "units", "grossProfit", "avgOrderValue")
    return {"window": w.out(), **cur, "deltas": {k: delta_pct(cur[k], prev[k]) for k in keys}}
