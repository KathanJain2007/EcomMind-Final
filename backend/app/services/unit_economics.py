"""Per-unit net economics of selling on a channel: the fee model shared by the
Profit Calculator (src/lib/unitEconomics.ts), recorded orders and the pricing
guardrails.

net = price − GST (included in the price) − commission (% of price + fixed fee)
      − shipping − packaging − expected returns − unit cost

A returned unit is refunded: the seller loses what the sale would have earned
(price − GST − commission % − cost; the goods go back into stock) and pays shipping
back. The fixed fee, outbound shipping and packaging were already spent. So
expected returns = return rate × (price − GST − commission % − cost + return shipping).

Commission depends on the selling price: some channels charge none up to a price limit
(₹1,000 on Amazon). ``commission_rate`` is the only place that rule is written; everything
that needs a commission asks it. The rate used is, in order: the listing's own rate, the
seller's own rates for the channel, then the published estimates.

Because the rate jumps at the limit, a price just above it can earn less than one just
below. So the prices that reach a margin are one or two separate ranges (``margin_ranges``),
not everything above a floor.

All money is in paise.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..integrations import marketplaces as mk
from ..models import ChannelFee, MarketplaceListing, Product


@dataclass(frozen=True)
class Economics:
    channel: str
    price: int
    gst: float
    commission: float
    shipping: int
    packaging: int
    returns: float
    cost: int
    net: float
    margin_pct: float
    commission_pct: float = 0.0  # the rate that applied at this price

    def out(self) -> dict:
        return {"channel": self.channel, "price": self.price, "gst": round(self.gst), "commission": round(self.commission),
                "shipping": self.shipping, "packaging": self.packaging, "returns": round(self.returns), "cost": self.cost,
                "net": round(self.net), "netMarginPct": round(self.margin_pct, 1), "commissionPct": self.commission_pct}


def commission_rate(price: float, commission_pct: float, zero_commission_upto: Optional[int]) -> float:
    """The commission % on one unit sold at ``price``: none up to and including the channel's limit, if it has one."""
    return 0.0 if zero_commission_upto is not None and price <= zero_commission_upto else commission_pct


def rate_on(c: mk.Channel, price: float) -> float:
    return commission_rate(price, c.commission_pct, c.zero_commission_upto)


def return_cost(earned_before_shipping: float, return_rate: float, shipping: float) -> float:
    """Expected cost of returns: the refunded margin plus the trip back. A loss-making sale that comes
    back doesn't count as a gain."""
    return return_rate * (max(0.0, earned_before_shipping) + shipping)


def channels(db: Session, business_id: int) -> dict[str, mk.Channel]:
    """Every sales channel with this seller's own fee rates where they have set them."""
    own = {f.channel: f for f in db.scalars(select(ChannelFee).where(ChannelFee.business_id == business_id)).all()}
    return {cid: replace(c, commission_pct=own[cid].commission_pct, fixed_fee=own[cid].fixed_fee,
                         shipping_per_unit=own[cid].shipping_per_unit, zero_commission_upto=_limit(own[cid], c)) if cid in own else c
            for cid, c in mk.CHANNELS.items()}


def _limit(own: ChannelFee, default: mk.Channel) -> Optional[int]:
    """The seller's zero-commission limit: NULL keeps the channel's default, 0 switches it off."""
    return default.zero_commission_upto if own.zero_commission_upto is None else own.zero_commission_upto or None


def for_listing(c: mk.Channel, commission_pct: Optional[float]) -> mk.Channel:
    """The channel as one listing sees it: a rate of its own applies at every price."""
    return c if commission_pct is None else replace(c, commission_pct=commission_pct, zero_commission_upto=None)


def listing_rates(db: Session, business_id: int) -> dict[tuple[str, str], float]:
    """(channel, SKU) → the commission set on that listing."""
    return {(ch, sku): pct for ch, sku, pct in db.execute(select(
        MarketplaceListing.channel, MarketplaceListing.sku, MarketplaceListing.commission_pct).where(
        MarketplaceListing.business_id == business_id, MarketplaceListing.commission_pct.is_not(None))).all()}


def product_channels(db: Session, p: Product) -> dict[str, mk.Channel]:
    """Every sales channel with the fees this product pays there."""
    rates = listing_rates(db, p.business_id)
    return {cid: for_listing(c, rates.get((cid, p.sku))) for cid, c in channels(db, p.business_id).items()}


def unit_economics(*, price: int, cost: int, commission_pct: float, fixed_fee: int, return_rate: float,
                   zero_commission_upto: Optional[int] = None,
                   shipping: int = mk.SHIPPING_PER_UNIT, packaging: int = mk.PACKAGING_PER_UNIT,
                   gst_pct: float = mk.GST_PCT, channel: str = "") -> Economics:
    gst_share = gst_pct / (100 + gst_pct)
    gst = price * gst_share
    rate = commission_rate(price, commission_pct, zero_commission_upto)
    commission = price * rate / 100 + fixed_fee
    returns = return_cost(price - gst - price * rate / 100 - cost, return_rate, shipping)
    net = price - gst - commission - shipping - packaging - returns - cost
    return Economics(channel, price, gst, commission, shipping, packaging, returns, cost, net,
                     net / price * 100 if price > 0 else -100.0, rate)


Range = tuple[int, Optional[int]]  # lowest and highest price in paise; None = no upper end


def margin_ranges(*, cost: int, commission_pct: float, fixed_fee: int, return_rate: float, margin_pct: float,
                  zero_commission_upto: Optional[int] = None, shipping: int = mk.SHIPPING_PER_UNIT,
                  packaging: int = mk.PACKAGING_PER_UNIT, gst_pct: float = mk.GST_PCT) -> list[Range]:
    """The prices that earn at least ``margin_pct`` net on one channel, lowest first.

    The commission is constant on each side of the zero-commission limit, so each side is solved on its own."""
    sold = 1 - return_rate
    fixed = sold * cost + fixed_fee + shipping + packaging + return_rate * shipping

    def lowest(price: float) -> Optional[int]:
        """The lowest price that reaches the margin if every price paid the commission charged at ``price``."""
        rate = commission_rate(price, commission_pct, zero_commission_upto)
        keep = sold * (1 - gst_pct / (100 + gst_pct) - rate / 100) - margin_pct / 100
        return math.ceil(fixed / keep) if keep > 0 else None

    out: list[Range] = []
    if zero_commission_upto is not None:
        below = lowest(zero_commission_upto)
        if below is not None and below <= zero_commission_upto:
            out.append((below, zero_commission_upto))
    above = lowest(math.inf)
    if above is not None and out and above <= zero_commission_upto + 1:
        return [(out[0][0], None)]  # no gap at the limit: one range
    if above is not None:
        out.append((above if zero_commission_upto is None else max(above, zero_commission_upto + 1), None))
    return out


def price_for_margin(**kw) -> Optional[int]:
    """Lowest price (paise, rounded up) that earns the margin on one channel; None if unreachable. Same inputs as ``margin_ranges``."""
    ranges = margin_ranges(**kw)
    return ranges[0][0] if ranges else None


def within(price: int, ranges: Iterable[Range]) -> bool:
    return any(lo <= price and (hi is None or price <= hi) for lo, hi in ranges)


def selling_channels(db: Session, p: Product) -> list[mk.Channel]:
    """Channels that sell this product at the catalogue price: actively listed, without a price of their own.

    When every active listing has its own price, all of them are returned; when it isn't listed anywhere, every known channel."""
    rows = db.execute(select(MarketplaceListing.channel, MarketplaceListing.price).where(
        MarketplaceListing.business_id == p.business_id, MarketplaceListing.sku == p.sku,
        MarketplaceListing.status == "active")).all()
    ids = {c for c, price in rows if price is None} or {c for c, _ in rows}
    known = product_channels(db, p)
    return [c for c in known.values() if c.id in ids] or list(known.values())


def on_channel(p: Product, price: int, c: mk.Channel) -> Economics:
    return unit_economics(price=price, cost=p.cost, commission_pct=c.commission_pct, fixed_fee=c.fixed_fee,
                          zero_commission_upto=c.zero_commission_upto, return_rate=p.return_rate or 0.0,
                          shipping=c.shipping_per_unit, gst_pct=p.gst_rate, channel=c.id)


def by_channel(p: Product, price: int, channels: Iterable[mk.Channel]) -> list[Economics]:
    return [on_channel(p, price, c) for c in channels]


def channel_ranges(p: Product, c: mk.Channel, margin_pct: float) -> list[Range]:
    return margin_ranges(cost=p.cost, commission_pct=c.commission_pct, fixed_fee=c.fixed_fee, shipping=c.shipping_per_unit,
                         zero_commission_upto=c.zero_commission_upto, return_rate=p.return_rate or 0.0, margin_pct=margin_pct,
                         gst_pct=p.gst_rate)


def shared_ranges(p: Product, channels: Iterable[mk.Channel], margin_pct: float) -> list[Range]:
    """The prices that earn the margin on every one of these channels at once, lowest first."""
    shared: Optional[list[Range]] = None
    for c in channels:
        mine = channel_ranges(p, c, margin_pct)
        if shared is None:
            shared = mine
            continue
        both = [(max(a, x), min((h for h in (b, y) if h is not None), default=None)) for a, b in shared for x, y in mine]
        shared = sorted(r for r in both if r[1] is None or r[0] <= r[1])
    return shared or []


def worst(p: Product, price: int, channels: Iterable[mk.Channel]) -> Economics:
    """The channel with the lowest net margin at this price: the guardrail must hold there."""
    return min(by_channel(p, price, channels), key=lambda e: e.margin_pct)


def whole_rupees(paise: float, *, charm: bool, at_least: Optional[int] = None, at_most: Optional[int] = None) -> int:
    """Round a price to whole rupees, optionally ending in 9 (₹1,249), staying within [at_least, at_most]."""
    rupees = round(paise / 100)
    if charm:
        rupees = rupees - (rupees % 10) + 9 if rupees % 10 != 9 else rupees
        if rupees * 100 > paise + 500:  # rounding up to the next …9 moved it more than ₹5: take the …9 below
            rupees -= 10
    price = max(rupees, 1) * 100
    if at_least is not None and price < at_least:
        price = math.ceil(at_least / 100) * 100
        if charm and (price // 100) % 10 != 9:
            price = ((price // 100) - (price // 100) % 10 + 9) * 100
    if at_most is not None and price > at_most:
        price = math.floor(at_most / 100) * 100
        if charm and (price // 100) % 10 != 9:
            cand = ((price // 100) - (price // 100) % 10 - 1) * 100
            if at_least is None or cand >= at_least:
                price = cand
    return price


def price_in(ranges: Iterable[Range], *, charm: bool) -> Optional[int]:
    """The lowest whole-rupee price inside the ranges. Rounding up never carries it past the end of a range:
    it drops the …9 ending first, then moves to the next range."""
    for lo, hi in ranges:
        for ending in ((True, False) if charm else (False,)):
            price = whole_rupees(lo, charm=ending, at_least=lo)
            if hi is None or price <= hi:
                return price
    return None
