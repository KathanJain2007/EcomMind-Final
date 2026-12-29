"""Marketplace listings, orders and stock.

Placing an order takes stock through services/stock.py, with conditional
UPDATEs inside a BEGIN IMMEDIATE transaction, so two channels can never sell
the same last unit. Every stock change writes a stock_movements row, and every order feeds sales_daily (and
return_stats when a pincode is known), which the analytics pages read.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..integrations import marketplaces as mk
from ..models import MarketplaceListing, MarketplaceOrder, Product, ReturnStat, SalesChannelDaily, SalesDaily, StockMovement
from ..security import new_id
from . import cod, metrics, replenishment, stock, unit_economics as ue
from .ledger import IST, log_activity



def inr(paise: int) -> str:
    r = paise / 100
    return f"₹{r:,.0f}" if r == int(r) else f"₹{r:,.2f}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sales(db: Session, business_id: int, day: date, sku: str, units: int, orders: int, revenue: int,
           channel: Optional[str] = None) -> None:
    """Add (or, with negative numbers, take back) a recorded order in the daily sales, total and per channel."""
    rows = [(SalesDaily, db.scalar(select(SalesDaily).where(SalesDaily.business_id == business_id, SalesDaily.day == day,
                                                          SalesDaily.sku == sku)), {})]
    if channel:
        rows.append((SalesChannelDaily, db.scalar(select(SalesChannelDaily).where(
            SalesChannelDaily.business_id == business_id, SalesChannelDaily.day == day, SalesChannelDaily.sku == sku,
            SalesChannelDaily.channel == channel)), {"channel": channel}))
    for model, row, extra in rows:
        if row:
            row.units = max(0, row.units + units)
            row.orders = max(0, row.orders + orders)
            row.revenue = max(0, row.revenue + revenue)
        elif units > 0:
            db.add(model(business_id=business_id, day=day, sku=sku, units=units, orders=orders, revenue=revenue, **extra))


def _return_stat(db: Session, business_id: int, pincode: str, city: Optional[str], sku: str, orders: int, returns: int) -> None:
    row = db.scalar(select(ReturnStat).where(ReturnStat.business_id == business_id, ReturnStat.pincode == pincode,
                                             ReturnStat.sku == sku))
    if row:
        row.orders = max(0, row.orders + orders)
        row.returns = max(0, row.returns + returns)
    elif orders > 0:
        db.add(ReturnStat(business_id=business_id, pincode=pincode, city=(city or "")[:80], sku=sku, orders=orders, returns=returns))


# --------------------------------------------------------------------------- listings

def price_on(l: MarketplaceListing, p: Product) -> int:
    """What a listing sells at: its channel's own price, otherwise the catalogue price."""
    return l.price or p.price


def listing_stats(db: Session, business_id: int, days: int = 30) -> dict[tuple[str, str], dict]:
    """Sales by (channel, SKU) over the last full days, so the rows add up to the channel cards."""
    return metrics.by_listing(db, business_id, metrics.window(days))


def listing_out(l: MarketplaceListing, p: Optional[Product], stats: dict, available: stock.Availability,
                channels: dict[str, mk.Channel]) -> dict:
    """``channels`` holds the seller's fee rates (unit_economics.channels)."""
    ch = channels.get(l.channel)
    st = stats.get((l.channel, l.sku), {"orders": 0, "units": 0, "revenue": 0})
    units = available.on(p.sku, l.channel) if p else 0  # what this channel can sell
    status = l.status
    if status == "active" and (not p or units == 0):
        status = "out_of_stock"
    if p and p.paused and status == "active":
        status = "paused"
    return {"id": l.id, "channel": l.channel, "channelName": ch.name if ch else l.channel, "sku": l.sku,
            "productName": p.name if p else l.sku, "title": l.title, "price": price_on(l, p) if p else 0,
            "ownPrice": l.price is not None, "cataloguePrice": p.price if p else 0, "mrp": l.mrp,
            "stock": units, "totalStock": p.stock if p else 0, "status": status, "listingStatus": l.status, "externalListingId": l.external_listing_id,
            "commissionPct": ue.rate_on(ue.for_listing(ch, l.commission_pct), price_on(l, p)) if ch and p else 0,
            "ownCommissionPct": l.commission_pct, "commissionSource": l.commission_source, "ordersCount": st["orders"], "unitsSold": st["units"],
            "revenue": st["revenue"], "createdAt": l.created_at.isoformat(), "updatedAt": l.updated_at.isoformat()}


def create_listing(db: Session, business_id: int, channel: str, sku: str, title: Optional[str], mrp: Optional[int]) -> MarketplaceListing:
    ch = mk.get(channel)
    if not ch:
        raise ApiError(422, "unknown_channel", "Unknown sales channel.", field="channel")
    p = db.scalar(select(Product).where(Product.business_id == business_id, Product.sku == sku.upper()))
    if not p:
        raise ApiError(404, "product_not_found", f"{sku.upper()} isn't in your catalogue.", field="sku")
    if db.scalar(select(MarketplaceListing.id).where(MarketplaceListing.business_id == business_id,
                                                     MarketplaceListing.channel == channel, MarketplaceListing.sku == p.sku)):
        raise ApiError(409, "already_listed", f"{p.name} is already listed on {ch.name}.", field="sku")
    if mrp is not None and mrp < p.price:
        raise ApiError(422, "invalid_mrp", "MRP can't be below the selling price.", field="mrp")
    l = MarketplaceListing(id=new_id("LST"), business_id=business_id, channel=channel, sku=p.sku,
                           title=(title or p.name).strip()[:200], mrp=mrp, status="active")
    db.add(l)
    log_activity(db, business_id, agent="Seller", action=f"Listed {p.name} on {ch.name}", product=p.name, status="success",
                 detail=f"{l.id} · sells at the catalogue price {inr(p.price)} from shared stock", ref=l.id)
    return l


# --------------------------------------------------------------------------- orders

def order_out(o: MarketplaceOrder) -> dict:
    ch = mk.get(o.channel)
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    return {"id": o.id, "parcelKey": o.outside_id or o.id, "channel": o.channel, "channelName": ch.name if ch else o.channel, "listingId": o.listing_id,
            "sku": o.sku, "productName": o.product_name, "quantity": o.quantity, "unitPrice": o.unit_price,
            "grossAmount": o.gross_amount, "commission": o.commission, "fixedFee": o.fixed_fee, "shippingCost": o.shipping_cost, "shippingIsReal": o.shipping_estimate is not None,
            "packagingCost": o.packaging_cost, "taxAmount": o.tax_amount, "netProfit": o.net_profit, "status": o.status,
            "customerCity": o.customer_city, "customerState": o.customer_state, "customerPincode": o.customer_pincode,
            "externalOrderId": o.external_order_id, "createdAt": iso(o.created_at), "dispatchedAt": iso(o.dispatched_at),
            "deliveredAt": iso(o.delivered_at), "cancelledAt": iso(o.cancelled_at), "returnedAt": iso(o.returned_at), "rtoAt": iso(o.rto_at),
            "paymentMethod": o.payment_method, "riskScore": o.risk_score, "riskLevel": cod.level(o.risk_score), "riskReasons": o.risk_reasons or [],
            "confirmation": o.confirmation, "origin": o.origin, "issue": o.issue, "fulfilledBy": o.fulfilled_by or "seller",
            "returnedUnits": o.returned_units or 0, "refundedAmount": o.refunded_amount or 0}


def order_money(p: Product, ch: mk.Channel, unit_price: int, quantity: int, gross: Optional[int] = None) -> dict:
    """The amounts stored on an order when it is recorded. ``ch`` holds the fees this product pays there
    (unit_economics.product_channels). Commission goes by what one unit sold for."""
    gross = unit_price * quantity if gross is None else gross
    commission = round(gross * ue.rate_on(ch, gross / quantity) / 100) + ch.fixed_fee
    shipping, packaging = ch.shipping_per_unit * quantity, mk.PACKAGING_PER_UNIT * quantity
    tax = round(gross * p.gst_rate / (100 + p.gst_rate))
    return {"quantity": quantity, "unit_price": unit_price, "unit_cost": p.cost, "gross_amount": gross, "commission": commission,
            "fixed_fee": ch.fixed_fee, "shipping_cost": shipping, "packaging_cost": packaging, "tax_amount": tax,
            "net_profit": gross - tax - p.cost * quantity - commission - shipping - packaging}


def set_money(o: MarketplaceOrder, money: dict) -> None:
    """New amounts for an order that changed. What a booked courier really charged stays."""
    paid = o.shipping_cost if o.shipping_estimate is not None else None
    for k, v in money.items():
        setattr(o, k, v)
    if paid is not None:
        o.net_profit += o.shipping_cost - paid
        o.shipping_estimate, o.shipping_cost = o.shipping_cost, paid


def place_order(db: Session, business_id: int, *, channel: str, sku: str, quantity: int, idempotency_key: str,
                customer_city: Optional[str] = None, customer_state: Optional[str] = None,
                customer_pincode: Optional[str] = None, external_order_id: Optional[str] = None,
                payment_method: Optional[str] = None) -> tuple[MarketplaceOrder, bool]:
    existing = db.scalar(select(MarketplaceOrder).where(MarketplaceOrder.business_id == business_id,
                                                        MarketplaceOrder.idempotency_key == idempotency_key))
    if existing:
        return existing, True
    ch = ue.channels(db, business_id).get(channel)
    if not ch:
        raise ApiError(422, "unknown_channel", "Unknown sales channel.", field="channel")
    p = db.scalar(select(Product).where(Product.business_id == business_id, Product.sku == sku.upper()))
    if not p:
        raise ApiError(404, "product_not_found", f"{sku.upper()} isn't in your catalogue.", field="sku")
    listing = db.scalar(select(MarketplaceListing).where(MarketplaceListing.business_id == business_id,
                                                         MarketplaceListing.channel == channel, MarketplaceListing.sku == p.sku))
    if not listing:
        raise ApiError(422, "not_listed", f"{p.name} isn't listed on {ch.name}. List it first.", field="sku")
    if listing.status != "active" or p.paused:
        raise ApiError(409, "listing_paused", f"The {ch.name} listing for {p.name} is paused.")

    money = order_money(p, ue.for_listing(ch, listing.commission_pct), price_on(listing, p), quantity)
    risk = cod.assess(db, p, pincode=customer_pincode, payment=payment_method, quantity=quantity, gross=money["gross_amount"])
    if risk["blocked"]:
        raise ApiError(422, "prepaid_only", f"Your rule for pincodes starting {risk['rule']['prefix']} allows prepaid orders only.",
                       field="paymentMethod")

    order_id = new_id("ORD")
    taken = stock.take(db, p, quantity, channel, f"{ch.name} order {order_id}", order_id)

    gross, net = money["gross_amount"], money["net_profit"]
    today = datetime.now(IST).date()
    o = MarketplaceOrder(id=order_id, business_id=business_id, channel=channel, listing_id=listing.id, sku=p.sku,
                         product_name=p.name, **money, status="confirmed", sale_day=today, customer_city=customer_city,
                         customer_state=customer_state, customer_pincode=customer_pincode,
                         external_order_id=external_order_id, idempotency_key=idempotency_key, payment_method=payment_method,
                         risk_score=risk["score"], risk_reasons=risk["reasons"], confirmation="needed" if risk["confirm"] else None,
                         stock_taken=taken)
    db.add(o)
    _sales(db, business_id, today, p.sku, quantity, 1, gross, channel=channel)
    if customer_pincode:
        _return_stat(db, business_id, customer_pincode, customer_city, p.sku, 1, 0)
    log_activity(db, business_id, agent=f"{ch.name} order", action=f"Order {order_id}: {quantity} × {p.name}",
                 product=p.name, amount=gross, status="success",
                 detail=f"{inr(gross)} · est. net {inr(net)} after commission, GST, shipping and packaging · stock now {p.stock}",
                 ref=order_id)
    if risk["confirm"]:
        log_activity(db, business_id, agent="EcomMind", action=f"Confirm COD order {order_id} before dispatch", product=p.name, status="warning",
                     detail=risk["confirmReason"], ref=order_id)
    view = replenishment.stock_view(db, p)
    days = view["onHandCoverDays"]
    if p.stock == 0 or (days is not None and days <= replenishment.LOW_STOCK_DAYS):
        log_activity(db, business_id, agent="EcomMind", action=f"Low stock: {p.name}", product=p.name, status="warning",
                     detail=f"{p.stock} units left" + (f" · {days} days on hand" if days is not None else "")
                     + (f" · {view['coverDays']} days including {view['inbound']:,} on the way" if view["inbound"] and view["coverDays"] is not None else ""), ref=p.sku)
    return o, False


TRANSITIONS = {
    "dispatch": (("confirmed",), "dispatched", "dispatched_at"),
    "deliver": (("dispatched",), "delivered", "delivered_at"),
    "cancel": (("confirmed", "dispatched"), "cancelled", "cancelled_at"),
    "return": (("delivered",), "returned", "returned_at"),
    "rto": (("dispatched",), "rto", "rto_at"),  # couldn't be delivered: on its way back
}


STATUS_WORDS = {"rto": "returned to origin"}
WORDS = {"cancel": lambda oid: ("cancellation", f"Order {oid} cancelled"), "return": lambda oid: ("return", f"Order {oid} returned by the customer"),
         "rto": lambda oid: ("rto", f"Order {oid} came back undelivered")}


def transition(db: Session, o: MarketplaceOrder, action: str, sent: bool = False) -> None:
    """``sent``: the courier says it already happened, so a missing confirmation can't stop it any more."""
    allowed, target, stamp = TRANSITIONS[action]
    if o.status == target:
        return  # idempotent
    if action == "dispatch" and o.confirmation == "needed" and not sent:
        raise ApiError(409, "confirmation_needed", "Confirm this cash-on-delivery order with the customer before sending it.")
    res = db.execute(update(MarketplaceOrder).where(MarketplaceOrder.id == o.id, MarketplaceOrder.status.in_(allowed))
                     .values(status=target, **{stamp: _now()}))
    if res.rowcount != 1:
        raise ApiError(409, "invalid_transition", f"An order that is {STATUS_WORDS.get(o.status, o.status)} can't be marked "
                                                          f"{STATUS_WORDS.get(target, target)}.")
    db.refresh(o)
    from . import shipping, whatsapp
    whatsapp.settled(db, o)
    shipping.settled(db, o)
    ch = mk.get(o.channel)
    if action in WORDS and o.origin != "import":  # imported orders never took stock here
        taken = o.stock_taken if o.stock_taken is not None else [{"sku": o.sku, "locationId": None, "quantity": o.quantity}]
        stock.put_back(db, o.business_id, taken, *WORDS[action](o.id), channel=o.channel, ref=o.id)
    if action in ("cancel", "deliver", "rto"):
        cod.close_issues(db, o, target)
    if action == "cancel":
        _sales(db, o.business_id, o.sale_day, o.sku, -o.quantity, -1, -o.gross_amount, channel=o.channel)
        if o.customer_pincode:
            _return_stat(db, o.business_id, o.customer_pincode, o.customer_city, o.sku, -1, 0)
    elif action in ("return", "rto"):  # the sale stays: the P&L already expects returns from the product's return rate
        if o.customer_pincode:
            _return_stat(db, o.business_id, o.customer_pincode, o.customer_city, o.sku, 0, 1)
    log_activity(db, o.business_id, agent=f"{ch.name if ch else o.channel} order", action=f"Order {o.id} {STATUS_WORDS.get(target, target)}",
                 product=o.product_name, status="warning" if action in WORDS else "info",
                 detail=f"{o.quantity} × {o.product_name}" + (" · stock restored" if action in WORDS and o.origin != "import" else ""), ref=o.id)


def movement_out(m: StockMovement, names: dict[str, str]) -> dict:
    return {"id": m.id, "sku": m.sku, "productName": names.get(m.sku, m.sku), "delta": m.delta,
            "resultingStock": m.resulting_stock, "kind": m.kind, "channel": m.channel, "reason": m.reason, "ref": m.ref,
            "createdAt": m.created_at.isoformat()}
