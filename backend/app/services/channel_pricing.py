"""Per-channel listing prices.

A listing sells at the catalogue price unless the channel has a price of its own.
Each product is in one of three modes:

  single        every channel follows the catalogue price
  custom        the seller sets a price per channel
  equal_margin  each channel's price is worked out from its own fees so that it earns
                the same target net margin

Every price goes through pricing.request_change for that one channel, so the
mandate's safeguards (net margin floor, price band, discount cap) are checked with
that channel's fees and its own current price. One channel needing approval doesn't
hold up the others.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..integrations import marketplaces as mk
from ..models import FestivalEvent, Mandate, MarketplaceListing, PriceChange, Product
from . import metrics, pricing, unit_economics as ue
from .ledger import get_mandate

MODES = ("single", "custom", "equal_margin")
MARGIN_TOLERANCE = 1.0  # percentage points a channel may drift before its price counts as off target
MAX_TARGET_PCT = 60


def listings_for(db: Session, p: Product) -> list[MarketplaceListing]:
    order = {c: i for i, c in enumerate(mk.CHANNELS)}
    rows = db.scalars(select(MarketplaceListing).where(MarketplaceListing.business_id == p.business_id,
                                                       MarketplaceListing.sku == p.sku)).all()
    return sorted(rows, key=lambda l: order.get(l.channel, 99))


def target_price(p: Product, c: mk.Channel, target_pct: float, m: Mandate) -> Optional[int]:
    """Whole-rupee price that earns at least ``target_pct`` net on this channel; None if no price can."""
    exact = ue.channel_price_for_margin(p, c, target_pct)
    return None if exact is None else ue.whole_rupees(exact, charm=m.charm_pricing, at_least=exact)


def off_target(p: Product, c: mk.Channel, price: int, target_pct: float, m: Mandate) -> Optional[int]:
    """The price this channel should have, when its current one has drifted from the target margin."""
    want = target_price(p, c, target_pct, m)
    if want is None or want == price or abs(ue.on_channel(p, price, c).margin_pct - target_pct) <= MARGIN_TOLERANCE:
        return None
    return want


def on_campaign(db: Session, p: Product, channel: str) -> bool:
    """Whether the price this channel sells at now was set by a festival campaign that hasn't ended."""
    listing = pricing.get_listing(db, p, channel)
    last = db.scalar(select(PriceChange.ref).where(
        PriceChange.business_id == p.business_id, PriceChange.sku == p.sku,
        PriceChange.channel.is_(None) if listing.price is None else PriceChange.channel == channel)
        .order_by(PriceChange.created_at.desc()).limit(1))
    return last is not None and db.scalar(select(FestivalEvent.id).where(
        FestivalEvent.business_id == p.business_id, FestivalEvent.key == last, FestivalEvent.end_date >= metrics.ist_today())) is not None


def view(db: Session, p: Product, target_pct: Optional[float] = None) -> dict:
    m = get_mandate(db, p.business_id)
    channels = ue.channels(db, p.business_id)
    target = target_pct if target_pct is not None else p.target_net_margin_pct
    rows = []
    for l in listings_for(db, p):
        c = channels[l.channel]
        price = l.price or p.price
        want = target_price(p, c, target, m) if target is not None else None
        rows.append({"listingId": l.id, "channel": c.id, "name": c.name, "status": l.status, "price": price,
                     "ownPrice": l.price is not None, "mrp": l.mrp, "economics": ue.on_channel(p, price, c).out(),
                     "floorPrice": ue.channel_price_for_margin(p, c, m.min_net_margin_pct),
                     "targetPrice": want, "targetEconomics": ue.on_channel(p, want, c).out() if want else None,
                     "onTarget": off_target(p, c, price, target, m) is None if target is not None and want else None})
    return {"sku": p.sku, "productName": p.name, "mode": p.channel_pricing, "targetNetMarginPct": target,
            "cataloguePrice": p.price, "cost": p.cost, "minNetMarginPct": m.min_net_margin_pct,
            "maxPriceChangePct": m.max_price_change_pct, "channels": rows}


def _request(db: Session, p: Product, l: MarketplaceListing, new_price: Optional[int], **kw) -> dict:
    """One channel's change. ``new_price`` None goes back to the catalogue price."""
    row = {"channel": l.channel, "oldPrice": l.price or p.price, "newPrice": new_price or p.price}
    if row["oldPrice"] == row["newPrice"]:
        l.price = new_price  # same price, but it may start or stop following the catalogue
        db.flush()
        return {**row, "status": "unchanged", "message": None, "approvalId": None}
    try:
        with db.begin_nested():
            result, obj = pricing.request_change(db, p.business_id, p.sku, new_price or p.price, channel=l.channel,
                                                 follow_catalogue=new_price is None, **kw)
        return {**row, "status": result, "message": None, "approvalId": obj.id if result == "queued" else None}
    except ApiError as e:
        return {**row, "status": "blocked", "message": e.message, "approvalId": None}


def save(db: Session, p: Product, *, mode: str, target_pct: Optional[float], prices: dict[str, int],
         expected: dict[str, int], reason: str, actor: str, user_id: int) -> list[dict]:
    """Switch the product's pricing mode and request each channel's price. Returns one result per listing."""
    m = get_mandate(db, p.business_id)
    listings = listings_for(db, p)
    if not listings:
        raise ApiError(422, "not_listed", f"{p.name} isn't listed on any channel yet. List it first.")
    if mode == "equal_margin":
        if target_pct is None:
            raise ApiError(422, "invalid_target", "Enter a target net margin.", field="targetNetMarginPct")
        if not m.min_net_margin_pct <= target_pct <= MAX_TARGET_PCT:
            raise ApiError(422, "invalid_target", f"Choose a target between your {m.min_net_margin_pct:g}% net margin floor and "
                           f"{MAX_TARGET_PCT}%.", field="targetNetMarginPct")
    unknown = set(prices) - {l.channel for l in listings}
    if unknown:
        raise ApiError(422, "not_listed", f"{p.name} isn't listed on {', '.join(sorted(unknown))}.", field="prices")
    kw = {"reason": reason, "source": "seller", "actor": actor, "user_id": user_id}
    channels = ue.channels(db, p.business_id)
    p.channel_pricing = mode
    p.target_net_margin_pct = target_pct if mode == "equal_margin" else None
    db.flush()
    out = []
    for l in listings:
        if mode == "single":
            if l.price is not None:
                out.append(_request(db, p, l, None, **kw))
        elif mode == "custom":
            if l.channel in prices:
                out.append(_request(db, p, l, prices[l.channel], expected_price=expected.get(l.channel), **kw))
        else:
            want = target_price(p, channels[l.channel], target_pct, m)
            if want is None:
                out.append({"channel": l.channel, "oldPrice": l.price or p.price, "newPrice": None, "status": "blocked", "approvalId": None,
                            "message": f"No price earns {target_pct:g}% net after this channel's fees."})
            else:
                out.append(_request(db, p, l, want, **kw))
    return out


def scale_with_catalogue(db: Session, p: Product, new_price: int) -> list[tuple[MarketplaceListing, int]]:
    """Channel prices that move with a festival markdown, so a sale reaches channels with their own price too."""
    m = get_mandate(db, p.business_id)
    out = []
    for l in listings_for(db, p):
        if l.price and l.status == "active":
            price = ue.whole_rupees(l.price * new_price / p.price, charm=m.charm_pricing)
            if price != l.price:
                out.append((l, price))
    return out
