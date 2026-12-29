"""Net profit: the one place the P&L lines are computed.

Overview, Sales Analytics, the P&L page, the financial report and the agent ROI
ledger all read net profit through this module, so the same window always gives
the same value.

Each line starts from a stored daily sale (day, SKU, channel) from
metrics.attributed and is rounded to whole paise there. Every total and every
breakdown (channel, product, month) is a sum of those same lines, so they always
add up to each other exactly.

  net contribution = revenue − GST − commission − fixed fees − shipping
                     − packaging − returns − product cost

Fee rates are the seller's own where they have set them, otherwise the published
estimates (integrations/marketplaces.py). Sales without a channel use the average
rates across the seller's channels. Unit cost, GST rate, return rate and fee rates
are the current ones: their history isn't stored yet.
"""
from __future__ import annotations

from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from typing import Callable, Iterable, Iterator, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..integrations import marketplaces as mk
from ..models import MarketplaceOrder, Product, SalesDaily
from . import metrics, unit_economics as ue

COSTS = ("gst", "commission", "fixedFees", "shipping", "packaging", "returns", "cogs")
CHANNEL_NAMES = {c.id: c.name for c in mk.CHANNELS.values()} | {metrics.UNASSIGNED: "Unassigned"}


def _empty() -> dict:
    return {"units": 0, "orders": 0, "revenue": 0, **{k: 0 for k in COSTS}}


def _add(t: dict, line: dict) -> None:
    for k in ("units", "orders", "revenue", *COSTS):
        t[k] += line[k]


def finish(t: dict) -> dict:
    """Add the derived figures. Money stays in paise."""
    gross = t["revenue"] - t["cogs"]
    net = t["revenue"] - sum(t[k] for k in COSTS)
    pct = lambda x: round(x / t["revenue"] * 100, 1) if t["revenue"] else None  # noqa: E731
    return {**t, "grossProfit": gross, "netProfit": net, "grossMarginPct": pct(gross), "netMarginPct": pct(net)}


def average_channel(channels: dict[str, mk.Channel], price: float) -> mk.Channel:
    """The rates used for sales at ``price`` that aren't assigned to a channel."""
    cs = list(channels.values())
    return mk.Channel(metrics.UNASSIGNED, "Unassigned", sum(ue.rate_on(c, price) for c in cs) / len(cs),
                      round(sum(c.fixed_fee for c in cs) / len(cs)),
                      shipping_per_unit=round(sum(c.shipping_per_unit for c in cs) / len(cs)))


def unit_price(units: int, revenue: int) -> float:
    return revenue / units if units else revenue


def real_shipping(db: Session, business_id: int, w: metrics.Window) -> dict[tuple[date, str, str], tuple[int, int]]:
    """(units, paise) by (day, SKU, channel) for orders whose courier was booked here, so the charge is known."""
    rows = db.execute(select(MarketplaceOrder.sale_day, MarketplaceOrder.sku, MarketplaceOrder.channel, func.sum(MarketplaceOrder.quantity),
                             func.sum(MarketplaceOrder.shipping_cost)).where(
        MarketplaceOrder.business_id == business_id, MarketplaceOrder.shipping_estimate.is_not(None), MarketplaceOrder.status != "cancelled",
        MarketplaceOrder.sale_day >= w.start, MarketplaceOrder.sale_day <= w.end)
        .group_by(MarketplaceOrder.sale_day, MarketplaceOrder.sku, MarketplaceOrder.channel)).all()
    return {(d, sku, ch): (int(u), int(a)) for d, sku, ch, u, a in rows}


def line(p: Product, c: mk.Channel, units: int, orders: int, revenue: int, real: tuple[int, int] = (0, 0)) -> dict:
    """P&L lines for some units of one product sold on one channel. Commission goes by their average price. ``real``: the
    units among them whose courier charge is known, and that charge. The cost of returns still expects the usual rate."""
    gst = revenue * p.gst_rate / (100 + p.gst_rate)
    commission = revenue * ue.rate_on(c, unit_price(units, revenue)) / 100
    cogs, shipping = units * p.cost, units * c.shipping_per_unit
    returns = ue.return_cost(revenue - gst - commission - cogs, p.return_rate or 0.0, shipping)
    return {"units": units, "orders": orders, "revenue": revenue, "gst": round(gst), "commission": round(commission),
            "fixedFees": c.fixed_fee * orders, "shipping": max(0, units - real[0]) * c.shipping_per_unit + real[1], "packaging": mk.PACKAGING_PER_UNIT * units,
            "returns": round(returns), "cogs": cogs}


def lines(db: Session, business_id: int, w: metrics.Window, *, category: Optional[str] = None,
          skus: Optional[Iterable[str]] = None, channel: Optional[str] = None) -> Iterator[tuple[date, Product, str, dict]]:
    """(day, product, channel, P&L lines) for every stored sale in the window."""
    channels, rates, real = ue.channels(db, business_id), ue.listing_rates(db, business_id), real_shipping(db, business_id, w)
    for day, p, ch, units, orders, revenue in metrics.attributed(db, business_id, w, category=category, skus=skus):
        if channel and ch != channel:
            continue
        c = ue.for_listing(channels[ch], rates.get((ch, p.sku))) if ch in channels else average_channel(channels, unit_price(units, revenue))
        yield day, p, ch, line(p, c, units, orders, revenue, real.get((day, p.sku, ch), (0, 0)))


def totals(db: Session, business_id: int, w: metrics.Window, *, category: Optional[str] = None,
           skus: Optional[Iterable[str]] = None, channel: Optional[str] = None, without: Iterable[str] = ()) -> dict:
    """P&L totals; ``without`` leaves out those channels."""
    t = _empty()
    for _, _, ch, ln in lines(db, business_id, w, category=category, skus=skus, channel=channel):
        if ch not in without:
            _add(t, ln)
    return finish(t)


def _group(rows: list[tuple], key: Callable[[tuple], object]) -> dict:
    out: dict = defaultdict(_empty)
    for r in rows:
        _add(out[key(r)], r[3])
    return {k: finish(v) for k, v in out.items()}


def by_product(db: Session, business_id: int, w: metrics.Window, *, category: Optional[str] = None) -> dict[str, dict]:
    return _group(list(lines(db, business_id, w, category=category)), lambda r: r[1].sku)


def by_channel(db: Session, business_id: int, w: metrics.Window, *, category: Optional[str] = None) -> dict[str, dict]:
    return _group(list(lines(db, business_id, w, category=category)), lambda r: r[2])


def month_window(month: str) -> metrics.Window:
    """The full days of one calendar month (YYYY-MM) that have ended."""
    try:
        year, mon = (int(x) for x in month.split("-"))
        start = date(year, mon, 1)
    except ValueError:
        raise ApiError(422, "invalid_month", "Use a month like 2026-11.", field="month") from None
    end = min(date(year, mon, monthrange(year, mon)[1]), metrics.ist_today() - timedelta(days=1))
    if end < start:
        raise ApiError(422, "invalid_month", "That month has no full days yet.", field="month")
    return metrics.Window(start, end)


def _previous(w: metrics.Window, month: Optional[str]) -> metrics.Window:
    if month:
        end = w.start - timedelta(days=1)
        start = end.replace(day=1)
        # Part-way through a month: compare with the same days of the month before.
        return metrics.Window(start, min(end, start + timedelta(days=w.days - 1)) if w.end.day != monthrange(w.end.year, w.end.month)[1] else end)
    return metrics.Window(w.start - timedelta(days=w.days), w.start - timedelta(days=1))


def months_with_sales(db: Session, business_id: int) -> list[str]:
    first = db.scalar(select(func.min(SalesDaily.day)).where(SalesDaily.business_id == business_id, SalesDaily.units > 0))
    last = metrics.ist_today() - timedelta(days=1)
    out = []
    while first and first <= last:
        out.append(f"{last:%Y-%m}")
        last = last.replace(day=1) - timedelta(days=1)
    return out[:36]


def fee_rates(db: Session, business_id: int) -> list[dict]:
    default = mk.CHANNELS
    rates = lambda c: {"commissionPct": c.commission_pct, "zeroCommissionUpTo": c.zero_commission_upto, "fixedFee": c.fixed_fee,  # noqa: E731
                       "shippingPerUnit": c.shipping_per_unit}
    return [{"channel": cid, "name": c.name, **rates(c), "custom": c != default[cid], "estimate": rates(default[cid]),
             "reviewedOn": c.reviewed.isoformat() if c.reviewed else None}
            for cid, c in ue.channels(db, business_id).items()]


METHOD = ("Revenue comes from your sales records. GST is inside the selling price, at each product's own rate. Commission, fixed fees and shipping use "
          "your channel fee rates; commission goes by the average price of each day's sales, because some channels charge none at lower "
          "prices. Where you booked a courier through EcomMind, its real charge replaces the shipping rate. Sales with no channel use the average of your channels. Packaging is ₹15 per unit. Returns are "
          "expected from each product's return rate: the refunded margin plus shipping back. Product cost, GST rates, return rates and fee "
          "rates are today's, applied to the whole period. Agent spend, ads and overheads are not included.")


def report(db: Session, business_id: int, w: metrics.Window, *, month: Optional[str] = None, channel: Optional[str] = None,
           sku: Optional[str] = None) -> dict:
    """The P&L page: totals with the change against the period before, by channel, product and month."""
    skus = [sku] if sku else None
    rows = list(lines(db, business_id, w, skus=skus, channel=channel))
    t = _empty()
    for r in rows:
        _add(t, r[3])
    cur = finish(t)
    prev = totals(db, business_id, _previous(w, month), skus=skus, channel=channel)
    products = {r[1].sku: r[1] for r in rows}
    chans = _group(rows, lambda r: r[2])
    months = _group(rows, lambda r: f"{r[0]:%Y-%m}")
    by_month = []
    for m, v in sorted(months.items()):
        first = date(int(m[:4]), int(m[5:]), 1)
        last = first.replace(day=monthrange(first.year, first.month)[1])
        by_month.append({"month": m, "partial": not (w.start <= first and w.end >= last), **v})
    return {"window": w.out(), "month": month, "totals": cur,
            "deltas": {k: metrics.delta_pct(cur[k], prev[k]) for k in ("revenue", "grossProfit", "netProfit")},
            "byChannel": sorted(({"channel": k, "name": CHANNEL_NAMES.get(k, k), **v} for k, v in chans.items()), key=lambda x: -x["netProfit"]),
            "byProduct": sorted(({"sku": k, "name": products[k].name, "icon": products[k].icon, **v}
                                 for k, v in _group(rows, lambda r: r[1].sku).items()), key=lambda x: -x["netProfit"]),
            "byMonth": by_month, "months": months_with_sales(db, business_id), "fees": fee_rates(db, business_id), "method": METHOD}
