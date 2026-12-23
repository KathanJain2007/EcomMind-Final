"""Escrow: list, inspect and move funds held for agreed deals."""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_business
from ..errors import ApiError
from ..models import Business, Escrow, WalletTxn
from fastapi.responses import JSONResponse

from ..services import approvals, files
from ..services import escrow as svc
from ..services.ledger import get_mandate, log_activity

router = APIRouter(prefix="/api/escrows", tags=["escrow"])

STATUSES = ("pending", "locked", "dispatched", "delivered", "disputed", "released", "refunded", "cancelled")


def _detail(db: Session, e: Escrow) -> dict:
    txns = db.scalars(select(WalletTxn).where(WalletTxn.business_id == e.business_id, WalletTxn.ref == e.id)
                      .order_by(WalletTxn.time)).all()
    d = svc.get_dispute(db, e)
    iso = lambda t: t.isoformat() if t else None  # noqa: E731
    return {**svc.out(e, list(txns)), "evidence": [files.out(f) for f in svc.evidence(db, e)],
            "dispute": {"reason": d.reason, "reasonLabel": svc.DISPUTE_REASONS.get(d.reason, d.reason), "detail": d.detail, "claimAmount": d.claim_amount,
                        "agreedAmount": d.agreed_amount, "resolutionNote": d.resolution_note, "openedAt": iso(d.opened_at),
                        "resolvedAt": iso(d.resolved_at)} if d else None}


@router.get("")
def list_escrows(status: Optional[str] = Query(default=None), biz: Business = Depends(current_business),
                 db: Session = Depends(get_db)):
    if svc.release_due(db, biz.id):
        db.commit()
    stmt = select(Escrow).where(Escrow.business_id == biz.id)
    if status:
        wanted = [s for s in status.split(",") if s]
        bad = [s for s in wanted if s not in STATUSES]
        if bad:
            raise ApiError(422, "invalid_status", f"Unknown escrow status: {', '.join(bad)}.", field="status")
        stmt = stmt.where(Escrow.status.in_(wanted))
    rows = db.scalars(stmt.order_by(Escrow.created_at.desc())).all()
    return {"escrows": [svc.out(e) for e in rows]}


@router.get("/summary")
def summary(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    if svc.release_due(db, biz.id):
        db.commit()
    paid, back = db.execute(select(func.coalesce(func.sum(Escrow.paid_amount), 0), func.coalesce(func.sum(Escrow.refunded_amount), 0))
                            .where(Escrow.business_id == biz.id)).one()
    rows = db.execute(select(Escrow.status, func.count(), func.coalesce(func.sum(Escrow.amount), 0))
                      .where(Escrow.business_id == biz.id).group_by(Escrow.status)).all()
    by = {s: {"count": 0, "amount": 0} for s in STATUSES}
    for s, c, a in rows:
        by[s] = {"count": int(c), "amount": int(a)}
    held = sum(by[s]["amount"] for s in svc.ACTIVE)
    return {"byStatus": by, "held": held, "heldCount": sum(by[s]["count"] for s in svc.ACTIVE),
            "awaitingFunds": by["pending"]["amount"], "released": int(paid), "refunded": int(back),
            "autoReleaseDays": get_mandate(db, biz.id).escrow_auto_release_days, "total": sum(v["count"] for v in by.values())}


@router.get("/{escrow_id}")
def get_escrow(escrow_id: str, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    return _detail(db, svc.get_owned(db, biz.id, escrow_id))


@router.post("/{escrow_id}/lock")
def lock(escrow_id: str, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    e = svc.get_owned(db, biz.id, escrow_id)
    result, approval = svc.request_lock(db, e)
    db.commit()
    if result == "queued":
        return JSONResponse(status_code=202, content={**_detail(db, e), "approval": approvals.out(approval)})
    return _detail(db, e)


class DispatchIn(BaseModel):
    courier: Optional[str] = Field(default=None, max_length=80)
    trackingId: Optional[str] = Field(default=None, max_length=80)


@router.post("/{escrow_id}/dispatch")
def dispatch(escrow_id: str, body: DispatchIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    e = svc.get_owned(db, biz.id, escrow_id)
    svc.dispatch(db, e, (body.courier or "").strip() or None, (body.trackingId or "").strip() or None)
    db.commit()
    return _detail(db, e)


@router.post("/{escrow_id}/confirm-delivery")
def confirm_delivery(escrow_id: str, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    e = svc.get_owned(db, biz.id, escrow_id)
    svc.confirm_delivery(db, e)
    db.commit()
    return _detail(db, e)


class ReceiptIn(BaseModel):
    received: int = Field(ge=0, le=10**9)
    passed: int = Field(ge=0, le=10**9)
    note: Optional[str] = Field(default=None, max_length=300)


@router.post("/{escrow_id}/receipt")
def goods_receipt(escrow_id: str, body: ReceiptIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """What arrived and how much of it passed the quality check."""
    e = svc.get_owned(db, biz.id, escrow_id)
    svc.receive(db, e, body.received, body.passed, body.note)
    db.commit()
    return _detail(db, e)


class DisputeIn(BaseModel):
    reason: Literal["damaged", "wrong_item", "poor_quality", "wrong_quantity", "other"]
    detail: str = Field(min_length=10, max_length=1000)
    claimAmount: int = Field(gt=0, le=10**14, description="paise")


@router.post("/{escrow_id}/dispute", status_code=201)
def dispute(escrow_id: str, body: DisputeIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    e = svc.get_owned(db, biz.id, escrow_id)
    svc.open_dispute(db, e, body.reason, body.detail.strip(), body.claimAmount)
    db.commit()
    return _detail(db, e)


@router.post("/{escrow_id}/evidence", status_code=201)
async def add_evidence(escrow_id: str, file: UploadFile = File(...), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    e = svc.get_owned(db, biz.id, escrow_id)
    svc.add_evidence(db, e, file.filename or "evidence", await file.read(files.MAX_EVIDENCE + 1))
    db.commit()
    return _detail(db, e)


class ResolveIn(BaseModel):
    refundAmount: int = Field(ge=0, le=10**14, description="paise; 0 = the supplier is paid in full for the units that passed")
    note: str = Field(min_length=3, max_length=500)


@router.post("/{escrow_id}/dispute/resolve")
def resolve(escrow_id: str, body: ResolveIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    e = svc.get_owned(db, biz.id, escrow_id)
    svc.resolve_dispute(db, e, body.refundAmount, body.note.strip())
    db.commit()
    return _detail(db, e)


class WindowIn(BaseModel):
    days: int = Field(ge=1, le=30)


@router.put("/settings/auto-release")
def auto_release(body: WindowIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """How long after a goods receipt the supplier is paid automatically. Applies to receipts from now on."""
    get_mandate(db, biz.id).escrow_auto_release_days = body.days
    log_activity(db, biz.id, agent="Seller", action=f"Escrow now pays automatically {body.days} day{'' if body.days == 1 else 's'} after a goods receipt",
                 status="info")
    db.commit()
    return {"autoReleaseDays": body.days}


@router.post("/{escrow_id}/release")
def release(escrow_id: str, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    e = svc.get_owned(db, biz.id, escrow_id)
    svc.release(db, e)
    db.commit()
    return _detail(db, e)


class RefundIn(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


@router.post("/{escrow_id}/refund")
def refund(escrow_id: str, body: RefundIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    e = svc.get_owned(db, biz.id, escrow_id)
    svc.refund(db, e, body.reason.strip())
    db.commit()
    return _detail(db, e)


@router.post("/{escrow_id}/cancel")
def cancel(escrow_id: str, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    e = svc.get_owned(db, biz.id, escrow_id)
    svc.cancel(db, e)
    db.commit()
    return _detail(db, e)
