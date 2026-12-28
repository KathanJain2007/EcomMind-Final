"""COD and RTO: risk check, pincode rules and the failed-delivery queue."""
from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_business, current_user
from ..errors import ApiError
from ..models import Business, DeliveryIssue, MarketplaceListing, MarketplaceOrder, PincodeRule, User, utcnow
from ..services import cod as svc
from ..services import orders, stock, whatsapp
from ..services.ledger import get_mandate, log_activity

router = APIRouter(prefix="/api/cod", tags=["cod"])


@router.get("")
def overview(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """Everything the COD & returns page shows: figures, orders to look at, open delivery problems and rules."""
    rows = db.scalars(select(MarketplaceOrder).where(
        MarketplaceOrder.business_id == biz.id, MarketplaceOrder.status.in_(("confirmed", "dispatched")),
        or_(MarketplaceOrder.confirmation == "needed", MarketplaceOrder.payment_method == "cod", MarketplaceOrder.risk_score >= svc.MEDIUM))
        .order_by(MarketplaceOrder.created_at.desc()).limit(200)).all()
    rows = sorted(rows, key=lambda o: (o.confirmation != "needed", -(o.risk_score or 0)))
    asks = whatsapp.asks_for(db, biz.id, rows)
    if whatsapp.anything_due(db):  # a scheduler does this too, but the free hosting plan runs one only once a day
        db.commit()
        whatsapp.wake()
    return {"summary": svc.overview(db, biz.id), "orders": [{**orders.order_out(o), "ask": asks.get(o.id)} for o in rows], "issues": svc.queue(db, biz.id),
            "rules": [svc.rule_out(r) for r in db.scalars(select(PincodeRule).where(PincodeRule.business_id == biz.id).order_by(PincodeRule.prefix)).all()],
            "suggestions": svc.suggestions(db, biz.id), "reasons": svc.REASONS}


@router.get("/check")
def check(sku: str, channel: str, quantity: int = Query(default=1, ge=1, le=10_000), payment: Literal["prepaid", "cod"] = "cod",
          pincode: Optional[str] = Query(default=None, pattern=r"^[1-9][0-9]{5}$"),
          biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """The risk of an order before it is recorded."""
    p = stock.find(db, biz.id, sku)
    if not p:
        raise ApiError(404, "product_not_found", f"{sku.upper()} isn't in your catalogue.")
    listing = db.scalar(select(MarketplaceListing).where(MarketplaceListing.business_id == biz.id, MarketplaceListing.channel == channel,
                                                         MarketplaceListing.sku == p.sku))
    price = orders.price_on(listing, p) if listing else p.price
    out = svc.assess(db, p, pincode=pincode, payment=payment, quantity=quantity, gross=price * quantity)
    db.commit()
    return out


class RuleIn(BaseModel):
    prefix: str = Field(pattern=r"^[1-9][0-9]{1,5}$", description="a full pincode or its first 2 to 5 digits")
    action: Literal["prepaid_only", "confirm"]
    note: Optional[str] = Field(default=None, max_length=200)


@router.put("/rules")
def save_rule(body: RuleIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    r = svc.save_rule(db, biz.id, body.prefix, body.action, body.note)
    db.commit()
    return svc.rule_out(r)


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: int, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    r = db.get(PincodeRule, rule_id)
    if not r or r.business_id != biz.id:
        raise ApiError(404, "rule_not_found", "Rule not found.")
    log_activity(db, biz.id, agent="Seller", action=f"COD rule removed for {r.prefix}", status="info")
    db.delete(r)
    db.commit()
    return {"deleted": True}


class SettingsIn(BaseModel):
    confirmScore: int = Field(ge=0, le=100)


@router.put("/settings")
def settings(body: SettingsIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    get_mandate(db, biz.id).cod_confirm_score = body.confirmScore
    log_activity(db, biz.id, agent="Seller", action=f"COD orders scoring {body.confirmScore} or more now need confirmation", status="info")
    db.commit()
    return {"confirmScore": body.confirmScore}


# --------------------------------------------------------------------------- asking customers on WhatsApp

@router.get("/whatsapp")
def whatsapp_view(user: User = Depends(current_user), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    out = whatsapp.view(db, biz, user)
    db.commit()
    return out


class WhatsAppIn(BaseModel):
    enabled: bool
    language: Literal["en", "hi"]
    autoCancel: bool
    sendFrom: int = Field(ge=whatsapp.HOURS[0], le=whatsapp.HOURS[1] - 1)
    sendTo: int = Field(ge=whatsapp.HOURS[0] + 1, le=whatsapp.HOURS[1])
    dailyLimit: int = Field(ge=1, le=whatsapp.MOST_A_DAY)
    monthlyLimit: int = Field(ge=1_00, le=whatsapp.MOST_A_MONTH, description="paise")


def _allowed(user: User) -> None:
    if not whatsapp.available(user):
        raise ApiError(403, "whatsapp_not_open", "Asking customers on WhatsApp isn't open on this site yet.")


@router.put("/whatsapp")
def whatsapp_save(body: WhatsAppIn, user: User = Depends(current_user), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    if body.enabled:
        _allowed(user)
    if body.sendTo <= body.sendFrom:
        raise ApiError(422, "invalid_hours", "The end must be later than the start.", field="sendTo")
    s = whatsapp.settings_of(db, biz.id)
    was = (s.enabled, s.auto_cancel)
    s.enabled, s.language, s.auto_cancel, s.send_from, s.send_to = body.enabled, body.language, body.autoCancel, body.sendFrom, body.sendTo
    s.daily_messages, s.monthly_limit, s.updated_at = body.dailyLimit, body.monthlyLimit, utcnow()
    if was != (s.enabled, s.auto_cancel):
        log_activity(db, biz.id, agent="Seller", status="info", action=f"WhatsApp confirmation turned {'on' if s.enabled else 'off'}",
                     detail=f"Automatic cancelling is {'on' if s.auto_cancel else 'off'}. Up to {s.daily_messages} messages a day and "
                            f"{orders.inr(s.monthly_limit)} a month.")
    out = whatsapp.view(db, biz, user)
    db.commit()
    return out


class TestIn(BaseModel):
    phone: str = Field(max_length=20)


@router.post("/whatsapp/test")
def whatsapp_test(body: TestIn, user: User = Depends(current_user), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """Send the message to the seller's own number."""
    _allowed(user)
    return whatsapp.send_test(db, biz, body.phone)


def _order(db: Session, biz: Business, order_id: str) -> MarketplaceOrder:
    o = db.get(MarketplaceOrder, order_id)
    if not o or o.business_id != biz.id:
        raise ApiError(404, "order_not_found", "Order not found.")
    return o


@router.post("/orders/{order_id}/confirm")
def confirm(order_id: str, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """The customer confirmed they want this cash order."""
    o = _order(db, biz, order_id)
    if o.status != "confirmed" or not o.confirmation:
        raise ApiError(409, "not_waiting", "This order isn't waiting for confirmation.")
    if o.confirmation == "needed":
        o.confirmation = "confirmed"
        whatsapp.settled(db, o)
        log_activity(db, biz.id, agent="Seller", action=f"Customer confirmed COD order {o.id}", product=o.product_name, status="success", ref=o.id)
    db.commit()
    return {"order": orders.order_out(o)}


class FailureIn(BaseModel):
    reason: Literal["customer_unavailable", "phone_unreachable", "cash_not_ready", "wrong_address", "rescheduled", "refused", "other"]
    note: Optional[str] = Field(default=None, max_length=300)


@router.post("/orders/{order_id}/failed-delivery", status_code=201)
def failed_delivery(order_id: str, body: FailureIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    svc.report_failure(db, _order(db, biz, order_id), body.reason, body.note)
    db.commit()
    return {"issues": svc.queue(db, biz.id)}


class DecisionIn(BaseModel):
    on: Optional[date] = None


@router.post("/issues/{issue_id}/{action}")
def decide(issue_id: int, action: Literal["reattempt", "delivered", "rto"], body: DecisionIn, biz: Business = Depends(current_business),
           db: Session = Depends(get_db)):
    i = db.get(DeliveryIssue, issue_id)
    if not i or i.business_id != biz.id:
        raise ApiError(404, "issue_not_found", "Delivery problem not found.")
    o = _order(db, biz, i.order_id)
    if action == "reattempt":
        if not body.on:
            raise ApiError(422, "invalid_date", "Choose the day of the next attempt.", field="on")
        svc.reattempt(db, i, o, body.on)
    else:
        orders.transition(db, o, "deliver" if action == "delivered" else "rto")
    db.commit()
    return {"issues": svc.queue(db, biz.id)}
