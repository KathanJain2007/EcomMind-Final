"""Per-unit net economics of selling on a channel: the fee model shared by the
Profit Calculator (src/lib/unitEconomics.ts), recorded orders and the pricing
guardrails.

net = price − GST (included in the price) − commission (% of price + fixed fee)
      − shipping − packaging − expected returns − unit cost

A returned unit loses its outbound shipping and packaging and pays shipping back,
so expected returns = return rate × (2 × shipping + packaging).
All money is in paise.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..integrations import marketplaces as mk
from ..models import MarketplaceListing, Product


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


def unit_economics(*, price: int, cost: int, commission_pct: float, fixed_fee: int, return_rate: float,
                   shipping: int = mk.SHIPPING_PER_UNIT, packaging: int = mk.PACKAGING_PER_UNIT,
                   gst_pct: float = mk.GST_PCT, channel: str = "") -> Economics:
    gst_share = gst_pct / (100 + gst_pct)
    gst = price * gst_share
    commission = price * commission_pct / 100 + fixed_fee
    returns = return_rate * (2 * shipping + packaging)
    net = price - gst - commission - shipping - packaging - returns - cost
    return Economics(channel, price, gst, commission, shipping, packaging, returns, cost, net,
                     net / price * 100 if price > 0 else -100.0)


def price_for_margin(*, cost: int, commission_pct: float, fixed_fee: int, return_rate: float, margin_pct: float,
                     shipping: int = mk.SHIPPING_PER_UNIT, packaging: int = mk.PACKAGING_PER_UNIT,
                     gst_pct: float = mk.GST_PCT) -> Optional[int]:
    """Lowest price (paise, rounded up) that earns ``margin_pct`` net on one channel; None if unreachable."""
    keep = 1 - gst_pct / (100 + gst_pct) - commission_pct / 100 - margin_pct / 100
    if keep <= 0:
        return None
    fixed = cost + fixed_fee + shipping + packaging + return_rate * (2 * shipping + packaging)
    return math.ceil(fixed / keep)


def selling_channels(db: Session, p: Product) -> list[mk.Channel]:
    """Channels the product is actively listed on; every known channel when it isn't listed anywhere yet."""
    ids = set(db.scalars(select(MarketplaceListing.channel).where(
        MarketplaceListing.business_id == p.business_id, MarketplaceListing.sku == p.sku,
        MarketplaceListing.status == "active")).all())
    chans = [c for c in mk.CHANNELS.values() if c.id in ids]
    return chans or list(mk.CHANNELS.values())


def by_channel(p: Product, price: int, channels: Iterable[mk.Channel]) -> list[Economics]:
    return [unit_economics(price=price, cost=p.cost, commission_pct=c.commission_pct, fixed_fee=c.fixed_fee,
                           return_rate=p.return_rate or 0.0, channel=c.id) for c in channels]


def worst(p: Product, price: int, channels: Iterable[mk.Channel]) -> Economics:
    """The channel with the lowest net margin at this price: the guardrail must hold there."""
    return min(by_channel(p, price, channels), key=lambda e: e.margin_pct)


def net_margin_floor_price(p: Product, channels: Iterable[mk.Channel], min_net_margin_pct: float) -> Optional[int]:
    """Lowest price that meets the net-margin floor on every channel the product sells on."""
    prices = [price_for_margin(cost=p.cost, commission_pct=c.commission_pct, fixed_fee=c.fixed_fee,
                               return_rate=p.return_rate or 0.0, margin_pct=min_net_margin_pct) for c in channels]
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
