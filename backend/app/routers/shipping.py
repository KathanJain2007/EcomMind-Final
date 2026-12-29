"""Couriers for orders the seller ships (services/shipping.py), the updates Shiprocket sends, and the scheduled run."""
from __future__ import annotations

import hmac
import json
import re
import secrets
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from .. import db as dbmod
from ..config import settings
from ..db import get_db
from ..deps import current_business, current_user
from ..errors import ApiError
from ..models import Business, User
from ..services import approvals
from ..services import shipping as svc

router = APIRouter(prefix="/api", tags=["shipping"])
PINCODE = r"^[1-9][0-9]{5}$"
MAX_BYTES = 1024 * 1024
IN_REQUEST = 45.0  # seconds a booking may use while the seller waits; the rest continues in the background


@router.get("/shipping")
def overview(user: User = Depends(current_user), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    due = svc.account(db, biz.id) is not None and svc.refresh(db, biz.id)
    view = svc.overview(db, biz, user)
    db.commit()
    if due:
        svc.wake()
    return view


# ------------------------------------------------------------------ the account

class AccountIn(BaseModel):
    email: str = Field(min_length=5, max_length=200, pattern=r"^[^@\s]+@[^@\s]+$")
    password: str = Field(min_length=1, max_length=200)


@router.post("/shipping/account", status_code=201)
def connect(body: AccountIn, user: User = Depends(current_user), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    svc.connect(db, biz, user, body.email.strip(), body.password)
    db.commit()
    return svc.overview(db, biz, user)


@router.get("/shipping/account")
def account(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    return svc.account_live(db, biz.id)


@router.delete("/shipping/account")
def disconnect(user: User = Depends(current_user), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    svc.disconnect(db, biz.id)
    db.commit()
    return svc.overview(db, biz, user)


class PickupIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


@router.put("/shipping/account/pickup")
def choose_pickup(body: PickupIn, user: User = Depends(current_user), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    svc.choose_pickup(db, biz.id, body.name)
    db.commit()
    return svc.overview(db, biz, user)


class UpdatesIn(BaseModel):
    on: bool
    replace: bool = Field(default=False, description="take over from another app that gets this account's updates now")


@router.put("/shipping/account/updates")
def set_updates(body: UpdatesIn, user: User = Depends(current_user), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    svc.set_updates(db, biz.id, body.on, body.replace, lambda: secrets.token_urlsafe(32))
    db.commit()
    return svc.overview(db, biz, user)


# ------------------------------------------------------------------ prices and booking

@router.get("/shipping/rates")
def rates(pincode: str = Query(pattern=PINCODE), weightG: int = Query(ge=1, le=100_000), cod: bool = False, value: int = Query(default=500_00, ge=100, le=10**10),
          biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    return {"couriers": svc.live_rates(db, biz.id, pincode, weightG, cod, value)}


@router.get("/shipping/orders/{order_id}")
def prepare(order_id: str, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    return svc.prepare(db, biz.id, order_id)


class ParcelIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    phone: Optional[str] = Field(default=None, max_length=20, description="left out: the number already saved for this parcel")
    line1: str = Field(min_length=5, max_length=120)
    line2: str = Field(default="", max_length=60)
    city: str = Field(min_length=2, max_length=30)
    state: str = Field(min_length=2, max_length=40)
    pincode: str = Field(pattern=PINCODE)
    weightG: int = Field(ge=1, le=100_000)
    lengthCm: int = Field(ge=1, le=300)
    widthCm: int = Field(ge=1, le=300)
    heightCm: int = Field(ge=1, le=300)
    payment: Literal["prepaid", "cod"]
    value: int = Field(ge=100, le=10**10, description="paise: what the goods are worth, and for a cash order what the courier collects")
    ewayBill: Optional[str] = Field(default=None, pattern=r"^(\d{12}|\d{14})$")
    remember: bool = Field(default=False, description="keep the weight and size on the product")

    @field_validator("name", "line1", "line2", "city", "state", mode="before")
    @classmethod
    def _tidy(cls, v):
        return re.sub(r"\s+", " ", v).strip() if isinstance(v, str) else v


@router.put("/shipping/orders/{order_id}")
def save(order_id: str, body: ParcelIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    svc.save(db, biz.id, order_id, address=body.model_dump(include={"name", "line1", "line2", "city", "state", "pincode"}), phone=body.phone,
             weight_g=body.weightG, size=(body.lengthCm, body.widthCm, body.heightCm), payment=body.payment, value=body.value,
             eway_bill=body.ewayBill, remember=body.remember)
    db.commit()
    return svc.prepare(db, biz.id, order_id)


class QuotesIn(BaseModel):
    orderIds: list[str] = Field(min_length=1, max_length=svc.MOST_AT_ONCE)


@router.post("/shipping/quotes")
def quotes(body: QuotesIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    return {"quotes": svc.quotes(db, biz.id, body.orderIds)}


class BookingIn(BaseModel):
    orderId: str = Field(min_length=1, max_length=40)
    courierId: int = Field(gt=0)
    courierName: str = Field(min_length=1, max_length=80)
    price: int = Field(gt=0, le=100_000_00, description="paise: the price shown to the seller. More than this is never accepted")
    override: bool = Field(default=False, description="send a cash order the customer hasn't confirmed")


class BookIn(BaseModel):
    items: list[BookingIn] = Field(min_length=1, max_length=svc.MOST_AT_ONCE)


@router.post("/shipping/book")
def book(body: BookIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    rows, approval = svc.book(db, biz.id, [i.model_dump() for i in body.items])
    ids, waiting = [s.id for s in rows], approvals.out(approval) if approval else None
    db.commit()
    if not approval and svc.run_due(dbmod.SessionLocal, IN_REQUEST, ids)["outOfTime"]:
        svc.wake()
    db.expire_all()
    done = [svc.out(svc.owned(db, biz.id, i)) for i in ids]
    db.commit()
    return {"shipments": done, "approval": waiting}


# ------------------------------------------------------------------ booked parcels

class LabelsIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=50)


@router.post("/shipping/labels")
def labels(body: LabelsIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    return svc.labels(db, biz.id, body.ids)


@router.post("/shipping/parcels/{shipment_id}/{action}")
def act(shipment_id: str, action: Literal["cancel", "check", "pickup"], biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    if action == "cancel":
        svc.cancel(db, biz.id, shipment_id)
    else:
        svc.again(db, biz.id, shipment_id, action)
    db.commit()
    svc.run_due(dbmod.SessionLocal, IN_REQUEST, [shipment_id])
    db.expire_all()
    view = svc.out(svc.owned(db, biz.id, shipment_id))
    db.commit()
    return {"shipment": view}


# ------------------------------------------------------------------ Shiprocket and the scheduler

@router.post("/courier/events")
async def events(request: Request):
    """Shiprocket says a parcel moved. It has to be answered within five seconds, so the looking happens afterwards."""
    body = await request.body()
    try:
        data = json.loads(body) if len(body) <= MAX_BYTES else {}
    except ValueError:
        data = {}
    awb = str(data.get("awb") or "")[:40] if isinstance(data, dict) else ""
    known, due = await run_in_threadpool(_moved, request.headers.get("x-api-key", "")[:200], awb)
    if not known:
        return JSONResponse({"error": {"code": "forbidden", "message": "Not accepted."}}, status_code=401)
    if due:
        await run_in_threadpool(svc.wake)
    return Response(status_code=200)


def _moved(key: str, awb: str) -> tuple[bool, bool]:
    with dbmod.SessionLocal() as db:
        known = svc.moved(db, key, awb)
        due = known and svc.anything_due(db)
        db.commit()
        return known, due


@router.api_route("/cron/courier", methods=["GET", "POST"])
def cron(request: Request):
    """Books, cancels and follows what is due. Any scheduler may call this with "Authorization: Bearer <CRON_SECRET>"."""
    if not settings.cron_secret:
        raise ApiError(503, "cron_not_configured", "Set CRON_SECRET to enable scheduled courier updates.")
    if not hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {settings.cron_secret}".encode()):
        raise ApiError(401, "unauthorized", "Invalid cron secret.")
    return svc.run_due(dbmod.SessionLocal)
