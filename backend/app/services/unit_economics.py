"""Per-unit net economics of selling on a channel: the fee model shared by the
Profit Calculator (src/lib/unitEconomics.ts), recorded orders and the pricing
guardrails.

net = price − GST (included in the price) − commission (% of price + fixed fee)
      − shipping − packaging − expected returns − unit cost

A returned unit is refunded: the seller loses what the sale would have earned
(price − GST − commission % − cost; the goods go back into stock) and pays shipping
back. The fixed fee, outbound shipping and packaging were already spent. So
expected returns = return rate × (price − GST − commission % − cost + return shipping).

Fee rates are the seller's own when they have set them (``channels``), otherwise
the published estimates. All money is in paise.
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

    def out(self) -> dict:
        return {"channel": self.channel, "price": self.price, "gst": round(self.gst), "commission": round(self.commission),
                "shipping": self.shipping, "packaging": self.packaging, "returns": round(self.returns), "cost": self.cost,
                "net": round(self.net), "netMarginPct": round(self.margin_pct, 1)}


def return_cost(earned_before_shipping: float, return_rate: float, shipping: float) -> float:
    """Expected cost of returns: the refunded margin plus the trip back. A loss-making sale that comes
    back doesn't count as a gain."""
    return return_rate * (max(0.0, earned_before_shipping) + shipping)


def channels(db: Session, business_id: int) -> dict[str, mk.Channel]:
    """Every sales channel with this seller's own fee rates where they have set them."""
    own = {f.channel: f for f in db.scalars(select(ChannelFee).where(ChannelFee.business_id == business_id)).all()}
    return {cid: replace(c, commission_pct=own[cid].commission_pct, fixed_fee=own[cid].fixed_fee,
                         shipping_per_unit=own[cid].shipping_per_unit) if cid in own else c
            for cid, c in mk.CHANNELS.items()}


def unit_economics(*, price: int, cost: int, commission_pct: float, fixed_fee: int, return_rate: float,
                   shipping: int = mk.SHIPPING_PER_UNIT, packaging: int = mk.PACKAGING_PER_UNIT,
                   gst_pct: float = mk.GST_PCT, channel: str = "") -> Economics:
    gst_share = gst_pct / (100 + gst_pct)
    gst = price * gst_share
    commission = price * commission_pct / 100 + fixed_fee
    returns = return_cost(price - gst - price * commission_pct / 100 - cost, return_rate, shipping)
    net = price - gst - commission - shipping - packaging - returns - cost
    return Economics(channel, price, gst, commission, shipping, packaging, returns, cost, net,
                     net / price * 100 if price > 0 else -100.0)


def price_for_margin(*, cost: int, commission_pct: float, fixed_fee: int, return_rate: float, margin_pct: float,
                     shipping: int = mk.SHIPPING_PER_UNIT, packaging: int = mk.PACKAGING_PER_UNIT,
                     gst_pct: float = mk.GST_PCT) -> Optional[int]:
    """Lowest price (paise, rounded up) that earns ``margin_pct`` net on one channel; None if unreachable."""
    sold = 1 - return_rate
    keep = sold * (1 - gst_pct / (100 + gst_pct) - commission_pct / 100) - margin_pct / 100
    if keep <= 0:
        return None
    fixed = sold * cost + fixed_fee + shipping + packaging + return_rate * shipping
    return math.ceil(fixed / keep)


def selling_channels(db: Session, p: Product) -> list[mk.Channel]:
    """Channels that sell this product at the catalogue price: actively listed, without a price of their own.

    When every active listing has its own price, all of them are returned; when it isn't listed anywhere, every known channel."""
    rows = db.execute(select(MarketplaceListing.channel, MarketplaceListing.price).where(
        MarketplaceListing.business_id == p.business_id, MarketplaceListing.sku == p.sku,
        MarketplaceListing.status == "active")).all()
    ids = {c for c, price in rows if price is None} or {c for c, _ in rows}
    known = channels(db, p.business_id)
    return [c for c in known.values() if c.id in ids] or list(known.values())


def on_channel(p: Product, price: int, c: mk.Channel) -> Economics:
    return unit_economics(price=price, cost=p.cost, commission_pct=c.commission_pct, fixed_fee=c.fixed_fee,
                          return_rate=p.return_rate or 0.0, shipping=c.shipping_per_unit, gst_pct=p.gst_rate, channel=c.id)


def by_channel(p: Product, price: int, channels: Iterable[mk.Channel]) -> list[Economics]:
    return [on_channel(p, price, c) for c in channels]


def channel_price_for_margin(p: Product, c: mk.Channel, margin_pct: float) -> Optional[int]:
    return price_for_margin(cost=p.cost, commission_pct=c.commission_pct, fixed_fee=c.fixed_fee, shipping=c.shipping_per_unit,
                            return_rate=p.return_rate or 0.0, margin_pct=margin_pct, gst_pct=p.gst_rate)


def worst(p: Product, price: int, channels: Iterable[mk.Channel]) -> Economics:
    """The channel with the lowest net margin at this price: the guardrail must hold there."""
    return min(by_channel(p, price, channels), key=lambda e: e.margin_pct)


def net_margin_floor_price(p: Product, channels: Iterable[mk.Channel], min_net_margin_pct: float) -> Optional[int]:
    """Lowest price that meets the net-margin floor on every channel the product sells on."""
    prices = [channel_price_for_margin(p, c, min_net_margin_pct) for c in channels]
    if any(x is None for x in prices):
        return None
    return max(prices) if prices else None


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
