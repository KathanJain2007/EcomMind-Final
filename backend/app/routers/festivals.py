"""Festival calendar: dated events per seller, editable."""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_business
from ..errors import ApiError
from ..models import Business, FestivalEvent, Product
from ..services import festivals as svc
from ..services.ledger import get_mandate, log_activity
from ..services.metrics import ist_today

router = APIRouter(prefix="/api/festivals", tags=["festivals"])


@router.get("")
def list_events(includePast: bool = False, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    m = get_mandate(db, biz.id)
    events = svc.listing(db, biz.id, m.max_discount_pct, include_past=includePast)
    db.commit()
    return {"events": events, "today": ist_today().isoformat(),
            "note": "Confirmed = fixed or published dates. Estimated = marketplace sale windows and moon-dependent dates; edit them when the dates are announced."}


class EventPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    startDate: Optional[date] = None
    endDate: Optional[date] = None
    demandMultiplier: Optional[float] = Field(default=None, ge=0.5, le=5)
    confirmed: Optional[bool] = None


@router.patch("/{key}")
def update_event(key: str, body: EventPatch, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    svc.ensure_calendar(db, biz.id)
    e = db.scalar(select(FestivalEvent).where(FestivalEvent.business_id == biz.id, FestivalEvent.key == key))
    if not e:
        raise ApiError(404, "event_not_found", "That event isn't in your calendar.")
    svc.update(db, e, start=body.startDate, end=body.endDate, multiplier=body.demandMultiplier, confirmed=body.confirmed, name=body.name)
    log_activity(db, biz.id, agent="Seller", action=f"Festival calendar updated: {e.name}", status="info",
                 detail=f"{e.start_date:%d %b %Y} – {e.end_date:%d %b %Y} · {e.demand_multiplier:g}× demand · "
                        f"{'confirmed' if e.confirmed else 'estimated'}")
    products = db.scalars(select(Product).where(Product.business_id == biz.id)).all()
    out = svc.event_out(e, products, ist_today(), get_mandate(db, biz.id).max_discount_pct,
                        svc.normal_rates(db, biz.id, products))
    db.commit()
    return {"event": out}
