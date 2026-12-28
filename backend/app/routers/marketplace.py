"""Sales channels, listings, orders and stock movements."""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_business, idempotency_key
from ..errors import ApiError
from ..integrations import marketplaces as mk
from ..models import Business, ChannelConnection, MarketplaceListing, MarketplaceOrder, Product, StockMovement
from ..services import connections, intake, metrics, push_queue, shipping, stock, unit_economics as ue, whatsapp
from ..services import orders as svc
from ..services.ledger import log_activity

router = APIRouter(prefix="/api", tags=["marketplace"])

ChannelId = Literal["amazon", "flipkart", "meesho", "shopify", "instagram"]
ORDER_STATUSES = ("confirmed", "dispatched", "delivered", "cancelled", "returned", "rto")


@router.get("/marketplaces")
def marketplaces(days: int = Query(default=30, ge=1, le=365), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """Channels with their listings, open orders and sales over the shared metrics window
    (the same numbers as Sales Analytics). Sales with no channel are reported as Unassigned."""
    listings = db.execute(select(MarketplaceListing.channel, func.count()).where(MarketplaceListing.business_id == biz.id)
                          .group_by(MarketplaceListing.channel)).all()
    lc = dict(listings)
    pending = dict(db.execute(select(MarketplaceOrder.channel, func.count()).where(
        MarketplaceOrder.business_id == biz.id, MarketplaceOrder.status.in_(("confirmed", "dispatched")),
        MarketplaceOrder.origin != "import")
        .group_by(MarketplaceOrder.channel)).all())
    w = metrics.window(days)
    sales = {c["channel"]: c for c in metrics.by_channel(db, biz.id, w)}
    out = []
    for ch in ue.channels(db, biz.id).values():
        c = sales.get(ch.id, {"revenue": 0, "orders": 0, "units": 0})
        out.append({"id": ch.id, "name": ch.name, "commissionPct": ch.commission_pct, "zeroCommissionUpTo": ch.zero_commission_upto, "fixedFee": ch.fixed_fee,
                    "shippingPerUnit": ch.shipping_per_unit,
                    "connection": connections.view(db, biz.id, ch.id), "listings": int(lc.get(ch.id, 0)), "revenue": c["revenue"], "orders": c["orders"],
                    "units": c["units"], "pendingOrders": int(pending.get(ch.id, 0))})
    u = sales.get(metrics.UNASSIGNED, {"revenue": 0, "orders": 0, "units": 0})
    return {"marketplaces": out, "window": w.out(),
            "unassigned": {"revenue": u["revenue"], "orders": u["orders"], "units": u["units"]}}


@router.get("/listings")
def list_listings(channel: Optional[ChannelId] = None, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    stmt = select(MarketplaceListing).where(MarketplaceListing.business_id == biz.id)
    if channel:
        stmt = stmt.where(MarketplaceListing.channel == channel)
    rows = db.scalars(stmt.order_by(MarketplaceListing.sku, MarketplaceListing.channel)).all()
    products = {p.sku: p for p in db.scalars(select(Product).where(Product.business_id == biz.id)).all()}
    stats = svc.listing_stats(db, biz.id)
    available = stock.Availability(db, biz.id)
    channels = ue.channels(db, biz.id)
    return {"listings": [svc.listing_out(l, products.get(l.sku), stats, available, channels) for l in rows]}


class ListingIn(BaseModel):
    channel: ChannelId
    sku: str = Field(min_length=1, max_length=40)
    title: Optional[str] = Field(default=None, max_length=200)
    mrp: Optional[int] = Field(default=None, gt=0, le=10**12)


@router.post("/listings", status_code=201)
def create_listing(body: ListingIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    l = svc.create_listing(db, biz.id, body.channel, body.sku, body.title, body.mrp)
    db.commit()
    p = db.scalar(select(Product).where(Product.business_id == biz.id, Product.sku == l.sku))
    return svc.listing_out(l, p, {}, stock.Availability(db, biz.id), ue.channels(db, biz.id))


class ListingPatch(BaseModel):
    status: Optional[Literal["active", "paused"]] = None
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    mrp: Optional[int] = Field(default=None, gt=0, le=10**12)
    commissionPct: Optional[float] = Field(default=None, ge=0, le=60, description="this listing's own rate; null goes back to the channel's")


@router.patch("/listings/{listing_id}")
def update_listing(listing_id: str, body: ListingPatch, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    l = db.get(MarketplaceListing, listing_id)
    if not l or l.business_id != biz.id:
        raise ApiError(404, "listing_not_found", "Listing not found.")
    p = db.scalar(select(Product).where(Product.business_id == biz.id, Product.sku == l.sku))
    if body.mrp is not None and p and body.mrp < svc.price_on(l, p):
        raise ApiError(422, "invalid_mrp", "MRP can't be below the selling price.", field="mrp")
    if body.status and body.status != l.status:
        l.status = body.status
        push_queue.changed(db, biz.id, l.sku, "stock", l.channel)
        ch = mk.get(l.channel)
        log_activity(db, biz.id, agent="Seller", action=f"{ch.name if ch else l.channel} listing {body.status}: {p.name if p else l.sku}",
                     product=p.name if p else None, status="info", ref=l.id)
    if "commissionPct" in body.model_fields_set and body.commissionPct != l.commission_pct:
        l.commission_pct, l.commission_source = body.commissionPct, None
        name = p.name if p else l.sku
        log_activity(db, biz.id, agent="Seller", action=f"Commission updated: {name} on {mk.CHANNELS[l.channel].name}", product=p.name if p else None,
                     status="info", ref=l.id, detail="Uses the channel's rate" if l.commission_pct is None else f"{l.commission_pct:g}% at any price")
    if body.title:
        l.title = body.title.strip()
    if body.mrp is not None:
        l.mrp = body.mrp
    from datetime import datetime, timezone
    l.updated_at = datetime.now(timezone.utc)
    db.commit()
    return svc.listing_out(l, p, svc.listing_stats(db, biz.id), stock.Availability(db, biz.id), ue.channels(db, biz.id))


class OrderIn(BaseModel):
    channel: ChannelId
    sku: str = Field(min_length=1, max_length=40)
    quantity: int = Field(gt=0, le=10_000)
    customerCity: Optional[str] = Field(default=None, max_length=80)
    customerState: Optional[str] = Field(default=None, max_length=80)
    customerPincode: Optional[str] = Field(default=None, pattern=r"^[1-9][0-9]{5}$")
    externalOrderId: Optional[str] = Field(default=None, max_length=80)
    paymentMethod: Optional[Literal["prepaid", "cod"]] = None
    customerPhone: Optional[str] = Field(default=None, max_length=20, description="kept only if the order must be confirmed on WhatsApp")
    whatsappAgreed: bool = False
    agreedHow: Optional[Literal["checkout", "message", "phone", "in_person"]] = None


@router.post("/orders", status_code=201)
def place_order(body: OrderIn, key: str = Depends(idempotency_key), biz: Business = Depends(current_business),
                db: Session = Depends(get_db)):
    phone = whatsapp.check_contact(body.channel, body.customerPhone)
    if body.whatsappAgreed and not body.agreedHow:
        raise ApiError(422, "agreement_place_missing", "Say where the customer agreed to be messaged.", field="agreedHow")
    o, replayed = svc.place_order(db, biz.id, channel=body.channel, sku=body.sku, quantity=body.quantity, idempotency_key=key,
                                  customer_city=(body.customerCity or "").strip() or None,
                                  customer_state=(body.customerState or "").strip() or None,
                                  customer_pincode=body.customerPincode, external_order_id=body.externalOrderId,
                                  payment_method=body.paymentMethod)
    ask = not replayed and whatsapp.recorded(db, o, phone, body.whatsappAgreed, body.agreedHow)
    db.commit()
    if ask:
        whatsapp.wake()
    p = db.scalar(select(Product).where(Product.business_id == biz.id, Product.sku == o.sku))
    return {"order": svc.order_out(o), "stock": p.stock if p else None, "replayed": replayed}


@router.get("/orders")
def list_orders(channel: Optional[ChannelId] = None, status: Optional[str] = None, sku: Optional[str] = None,
                limit: int = Query(default=200, ge=1, le=500), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    stmt = select(MarketplaceOrder).where(MarketplaceOrder.business_id == biz.id)
    if channel:
        stmt = stmt.where(MarketplaceOrder.channel == channel)
    if status:
        if status not in ORDER_STATUSES:
            raise ApiError(422, "invalid_status", "Unknown order status.", field="status")
        stmt = stmt.where(MarketplaceOrder.status == status)
    if sku:
        stmt = stmt.where(MarketplaceOrder.sku == sku.upper())
    rows = db.scalars(stmt.order_by(MarketplaceOrder.created_at.desc()).limit(limit)).all()
    connected = {c.channel for c in db.scalars(select(ChannelConnection).where(ChannelConnection.business_id == biz.id,
                                                                               ChannelConnection.status != "disconnected"))}
    # "managed": the channel decides this order's status, so it can't be changed here.
    return {"orders": [{**svc.order_out(o), "managed": o.origin == "live" and o.channel in connected} for o in rows]}


@router.get("/orders/summary")
def orders_summary(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    rows = db.scalars(select(MarketplaceOrder).where(MarketplaceOrder.business_id == biz.id,
                                                     MarketplaceOrder.status != "cancelled")).all()
    gross = sum(o.gross_amount for o in rows)
    net = sum(o.net_profit for o in rows if o.status not in ("returned", "rto"))
    return {"orders": len(rows), "units": sum(o.quantity for o in rows), "grossRevenue": gross,
            "commission": sum(o.commission for o in rows),
            "unitsDelivered": sum(o.quantity for o in rows if o.status == "delivered"),
            "returned": sum(1 for o in rows if o.status in ("returned", "rto")),
            "netProfit": net, "netMarginPct": round(net / gross * 100, 1) if gross else None}


@router.post("/orders/{order_id}/{action}")
def order_action(order_id: str, action: Literal["dispatch", "deliver", "cancel", "return", "rto"],
                 biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    o = db.get(MarketplaceOrder, order_id)
    if not o or o.business_id != biz.id:
        raise ApiError(404, "order_not_found", "Order not found.")
    c = connections.of(db, biz.id, o.channel) if o.origin == "live" else None
    if c and c.status != "disconnected":
        name = mk.CHANNELS[o.channel].name
        raise ApiError(409, "managed_on_channel", f"This order's status comes from {name}. Change it there and EcomMind follows.")
    if action == "cancel":
        shipping.before_cancel(db, o)
    svc.transition(db, o, action)
    db.commit()
    return {"order": svc.order_out(o)}


@router.post("/orders/{order_id}/stock/take")
def take_stock(order_id: str, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """An oversold order: take its units now that there is stock again."""
    o = db.get(MarketplaceOrder, order_id)
    if not o or o.business_id != biz.id:
        raise ApiError(404, "order_not_found", "Order not found.")
    intake.take_now(db, o)
    db.commit()
    return {"order": svc.order_out(o)}


@router.get("/stock-movements")
def stock_movements(sku: Optional[str] = None, limit: int = Query(default=100, ge=1, le=500),
                    biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    stmt = select(StockMovement).where(StockMovement.business_id == biz.id)
    if sku:
        stmt = stmt.where(StockMovement.sku == sku.upper())
    rows = db.scalars(stmt.order_by(StockMovement.created_at.desc(), StockMovement.id.desc()).limit(limit)).all()
    names = {p.sku: p.name for p in db.scalars(select(Product).where(Product.business_id == biz.id)).all()}
    places = {l.id: l.name for l in stock.locations(db, biz.id)}
    return {"movements": [{**svc.movement_out(m, names), "location": places.get(m.location_id, "Main warehouse")} for m in rows]}


class AdjustIn(BaseModel):
    delta: int = Field(ge=-1_000_000, le=1_000_000)
    reason: str = Field(min_length=3, max_length=300)
    locationId: Optional[int] = Field(default=None, description="omitted = the main warehouse")


@router.post("/products/{sku}/stock-adjustments", status_code=201)
def adjust(sku: str, body: AdjustIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    if body.delta == 0:
        raise ApiError(422, "no_change", "Enter a non-zero quantity.", field="delta")
    p = db.scalar(select(Product).where(Product.business_id == biz.id, Product.sku == sku.upper()))
    if not p:
        raise ApiError(404, "product_not_found", f"{sku.upper()} isn't in your catalogue.")
    stock.adjust(db, p, body.delta, "adjustment", body.reason.strip(), location_id=body.locationId)
    log_activity(db, biz.id, agent="Seller", action=f"Stock adjusted: {p.name} {body.delta:+d}", product=p.name,
                 status="info", detail=f"{body.reason.strip()} · now {p.stock} units")
    db.commit()
    return {"sku": p.sku, "stock": p.stock}
