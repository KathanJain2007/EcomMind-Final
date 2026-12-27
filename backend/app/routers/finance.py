"""Profit and loss, channel fee rates, payout reconciliation and agent ROI."""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_business
from ..models import Business, ChannelFee, utcnow
from ..services import metrics, outcomes, profit, settlements, unit_economics as ue
from ..services.ledger import log_activity
from ..services.pricing import channel_name, get_product, inr

router = APIRouter(prefix="/api", tags=["finance"])

ChannelId = Literal["amazon", "flipkart", "meesho", "shopify", "instagram"]


@router.get("/profit")
def profit_and_loss(days: int = Query(default=30, ge=1, le=365), month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
                    channel: Optional[Literal["amazon", "flipkart", "meesho", "shopify", "instagram", "unassigned"]] = None,
                    sku: Optional[str] = Query(default=None, max_length=40),
                    biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """Net P&L over the last ``days`` full days, or one calendar month, split by channel, product and month."""
    if sku:
        sku = get_product(db, biz.id, sku).sku
    w = profit.month_window(month) if month else metrics.window(days)
    return profit.report(db, biz.id, w, month=month, channel=channel, sku=sku)


class FeeIn(BaseModel):
    commissionPct: float = Field(ge=0, le=60)
    zeroCommissionUpTo: Optional[int] = Field(default=None, ge=0, le=100_000_00, description="paise; 0 switches it off, null is the channel's default")
    fixedFee: int = Field(ge=0, le=10_000_00, description="paise per order")
    shippingPerUnit: int = Field(ge=0, le=100_000_00, description="paise")


@router.put("/channel-fees/{channel}")
def set_fee(channel: ChannelId, body: FeeIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """The seller's own rates for one channel, used everywhere fees are worked out."""
    row = db.scalar(select(ChannelFee).where(ChannelFee.business_id == biz.id, ChannelFee.channel == channel))
    if row is None:
        row = ChannelFee(business_id=biz.id, channel=channel)
        db.add(row)
    row.commission_pct, row.fixed_fee, row.shipping_per_unit, row.updated_at = body.commissionPct, body.fixedFee, body.shippingPerUnit, utcnow()
    if "zeroCommissionUpTo" in body.model_fields_set:  # left out: keep what is saved
        row.zero_commission_upto = body.zeroCommissionUpTo
    db.flush()
    limit = ue.channels(db, biz.id)[channel].zero_commission_upto
    log_activity(db, biz.id, agent="Seller", action=f"Fee rates updated: {channel_name(channel)}", status="info",
                 detail=f"{body.commissionPct:g}% commission{f' (none up to {inr(limit)})' if limit else ''} + {inr(body.fixedFee)} per order · {inr(body.shippingPerUnit)} shipping per unit")
    db.commit()
    return {"fees": profit.fee_rates(db, biz.id)}


@router.delete("/channel-fees/{channel}")
def reset_fee(channel: ChannelId, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    row = db.scalar(select(ChannelFee).where(ChannelFee.business_id == biz.id, ChannelFee.channel == channel))
    if row:
        db.delete(row)
        log_activity(db, biz.id, agent="Seller", action=f"Fee rates back to the estimate: {channel_name(channel)}", status="info")
        db.commit()
    return {"fees": profit.fee_rates(db, biz.id)}


@router.get("/settlements")
def payouts(days: int = Query(default=90, ge=1, le=365), channel: Optional[ChannelId] = None,
            biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    return settlements.reconcile(db, biz.id, days, channel)


@router.get("/agent-roi")
def agent_roi(days: int = Query(default=30, ge=1, le=365), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    data = outcomes.report(db, biz.id, days)
    db.commit()
    return data
