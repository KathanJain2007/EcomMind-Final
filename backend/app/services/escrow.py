"""Escrow: funds held for an agreed deal until the goods arrive.

Every state change is a compare-and-set UPDATE (``WHERE status = <expected>``)
inside a BEGIN IMMEDIATE transaction, so two concurrent clicks can't both
release or refund. A unique index on (ref, kind) in wallet_txns backs this up
at the database level.

Ledger effects (WalletTxn.amount is the effect on the seller's available balance):
  lock     -amount  kind=escrow_lock     funds leave the wallet into escrow
  release        0  kind=escrow_release  escrow pays the supplier (gross_amount = amount)
  refund   +amount  kind=refund          escrow returns funds to the wallet

After delivery the seller records a goods receipt. Settling pays the supplier for the units
that passed and refunds the rest, so release and refund can both appear once for one escrow
and always add up to the locked amount. All money is simulated.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..models import RFQ, Escrow, EscrowDispute, Negotiation, StoredFile, Supplier, WalletTxn
from ..security import new_id, sign
from . import files, stock
from .ledger import budget_consumed_today, get_mandate, log_activity, wallet_balance

ACTIVE = ("locked", "dispatched", "delivered", "disputed")
LABELS = {
    "pending": "Awaiting funds", "locked": "Money locked", "dispatched": "Goods dispatched",
    "delivered": "Delivery confirmed", "disputed": "In dispute", "released": "Payment released", "refunded": "Refunded", "cancelled": "Cancelled",
}


def inr(paise: int) -> str:
    r = paise / 100
    return f"₹{r:,.0f}" if r == int(r) else f"₹{r:,.2f}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def out(e: Escrow, txns: Optional[list[WalletTxn]] = None) -> dict:
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    o = {
        "id": e.id, "negotiationId": e.negotiation_id, "rfqId": e.rfq_id, "buyerUserId": e.buyer_user_id,
        "supplierId": e.supplier_id, "supplierName": e.supplier_name, "sku": e.sku, "productName": e.product_name,
        "quantity": e.quantity, "unitPrice": e.unit_price, "amount": e.amount,
        "status": e.status, "statusLabel": LABELS.get(e.status, e.status), "statusNote": e.status_note,
        "courier": e.courier, "trackingId": e.tracking_id, "refundReason": e.refund_reason,
        "createdAt": iso(e.created_at), "lockedAt": iso(e.locked_at), "dispatchedAt": iso(e.dispatched_at),
        "deliveredAt": iso(e.delivered_at), "releasedAt": iso(e.released_at), "refundedAt": iso(e.refunded_at),
        "cancelledAt": iso(e.cancelled_at),
        "receivedQty": e.received_qty, "passedQty": e.passed_qty, "receiptNote": e.receipt_note, "autoReleaseAt": iso(e.auto_release_at),
        "paidAmount": e.paid_amount, "refundedAmount": e.refunded_amount,
    }
    if e.status in ("delivered", "disputed"):
        o["dueToSupplier"], o["dueToWallet"] = split(e)
    if e.status == "released" and e.refunded_amount:
        o["statusLabel"] = "Part paid, part refunded"
    if txns is not None:
        o["ledger"] = [{"id": t.id, "time": iso(t.time), "kind": t.kind, "amount": t.amount,
                        "grossAmount": t.gross_amount, "status": t.status, "memo": t.memo, "signature": t.signature}
                       for t in txns]
    return o


def get_owned(db: Session, business_id: int, escrow_id: str) -> Escrow:
    e = db.get(Escrow, escrow_id)
    if not e or e.business_id != business_id:
        raise ApiError(404, "escrow_not_found", "Escrow not found.")
    return e


def _cas(db: Session, e: Escrow, expected: tuple, **values) -> bool:
    """Move the escrow only if it is still in an expected status."""
    res = db.execute(update(Escrow).where(Escrow.id == e.id, Escrow.status.in_(expected)).values(**values))
    if res.rowcount != 1:
        return False
    db.refresh(e)
    return True


def create_for_negotiation(db: Session, neg: Negotiation, user_id: int) -> Escrow:
    """One escrow per agreed negotiation (unique negotiation_id)."""
    existing = db.scalar(select(Escrow).where(Escrow.negotiation_id == neg.id))
    if existing:
        return existing
    rfq = db.get(RFQ, neg.rfq_id)
    supplier = db.get(Supplier, neg.supplier_id)
    e = Escrow(id=new_id("ESC"), business_id=neg.business_id, negotiation_id=neg.id, rfq_id=rfq.id,
               buyer_user_id=user_id, supplier_id=supplier.id, supplier_name=supplier.name, sku=neg.sku,
               product_name=rfq.product_name, quantity=neg.quantity, unit_price=neg.agreed_unit_price,
               amount=neg.agreed_unit_price * neg.quantity, status="pending")
    db.add(e)
    db.flush()
    return e


MANDATE_CODES = ("mandate_max_order_value", "mandate_daily_budget")


def check_lock_allowed(db: Session, e: Escrow, approved: bool = False) -> Optional[tuple[int, str, str]]:
    """Return (http status, code, message) if funds can't be locked now.

    ``approved``: the seller approved this lock from the approval queue, so the
    mandate's order and daily limits don't apply (the wallet must still cover it)."""
    m = get_mandate(db, e.business_id)
    if m.agents_paused:
        return 403, "agents_paused", "All agents are paused. Resume EcomMind before locking funds."
    if approved:
        pass
    elif e.amount > m.max_order_value:
        return 403, "mandate_max_order_value", f"{inr(e.amount)} is above your mandate's {inr(m.max_order_value)} per-order limit."
    remaining = m.daily_budget - budget_consumed_today(db, e.business_id)
    if e.amount > remaining:
        return 403, "mandate_daily_budget", f"{inr(e.amount)} is above today's remaining mandate budget of {inr(max(0, remaining))}."
    balance = wallet_balance(db, e.business_id)
    if balance < e.amount:
        return 402, "insufficient_balance", f"Wallet balance {inr(balance)} is short of {inr(e.amount)}. Top up {inr(e.amount - balance)} to lock funds."
    return None


def lock(db: Session, e: Escrow, *, raise_on_block: bool = True, approved: bool = False) -> bool:
    if e.status in ACTIVE or e.status == "released":
        return True  # already locked or beyond: idempotent
    if e.status != "pending":
        raise ApiError(409, "escrow_closed", f"This escrow is {LABELS[e.status].lower()}.")
    blocked = check_lock_allowed(db, e, approved)
    if blocked:
        e.status_note = blocked[2]
        if not raise_on_block and blocked[1] in MANDATE_CODES and get_mandate(db, e.business_id).approval_above_limit:
            a = queue_lock_approval(db, e, blocked[2])
            e.status_note = f"{blocked[2]} Waiting for your approval ({a.id})."
            return False
        if raise_on_block:
            raise ApiError(*blocked, details={"escrowId": e.id})
        return False
    txn_id, now = new_id("TXN"), _now()
    if not _cas(db, e, ("pending",), status="locked", locked_at=now, lock_txn_id=txn_id, status_note=None):
        db.refresh(e)
        return e.status != "pending"
    db.add(WalletTxn(id=txn_id, business_id=e.business_id, time=now, counterparty=f"Escrow — {e.supplier_name.split('—')[0].strip()}",
                     kind="escrow_lock", amount=-e.amount, gross_amount=e.amount, status="Locked",
                     signature=sign(txn_id, e.id, -e.amount, now.isoformat()),
                     memo=f"{e.quantity} × {e.product_name} @ {inr(e.unit_price)} · {e.id}", ref=e.id))
    log_activity(db, e.business_id, agent="EcomMind", action=f"{inr(e.amount)} locked in escrow",
                 product=e.product_name, amount=e.amount, status="pending",
                 detail=f"{e.id} · {e.quantity} units from {e.supplier_name} · released only after delivery", ref=e.id)
    return True


def dispatch(db: Session, e: Escrow, courier: Optional[str], tracking_id: Optional[str]) -> None:
    if e.status == "dispatched":
        return
    if not _cas(db, e, ("locked",), status="dispatched", dispatched_at=_now(), courier=courier, tracking_id=tracking_id):
        raise ApiError(409, "invalid_transition", f"Only escrows with money locked can be dispatched (this one is {LABELS[e.status].lower()}).")
    log_activity(db, e.business_id, agent=e.supplier_name.split("—")[0].strip(), action="Goods dispatched",
                 product=e.product_name, status="info",
                 detail=f"{e.id} · {courier or 'courier not given'}{f' · tracking {tracking_id}' if tracking_id else ''}", ref=e.id)


def confirm_delivery(db: Session, e: Escrow) -> None:
    """Everything arrived and passed: a goods receipt with nothing missing."""
    if e.status == "delivered":
        return
    receive(db, e, e.quantity, e.quantity)


def receive(db: Session, e: Escrow, received: int, passed: int, note: Optional[str] = None) -> None:
    """Goods receipt. Units that pass the quality check go into stock and are paid for; the rest is refunded
    when the escrow settles, on release or automatically once the dispute window ends."""
    if not 0 < received <= e.quantity:
        raise ApiError(422, "invalid_quantity", f"Received units must be between 1 and the {e.quantity:,} ordered. "
                                                "If nothing arrived, refund the escrow instead.", field="received")
    if not 0 <= passed <= received:
        raise ApiError(422, "invalid_quantity", f"Units that passed can't be more than the {received:,} received.", field="passed")
    days = get_mandate(db, e.business_id).escrow_auto_release_days
    now = _now()
    if not _cas(db, e, ("dispatched",), status="delivered", delivered_at=now, received_qty=received, passed_qty=passed,
                receipt_note=(note or "").strip()[:300] or None, auto_release_at=now + timedelta(days=days)):
        raise ApiError(409, "invalid_transition", f"Delivery can only be confirmed after dispatch (this escrow is {LABELS[e.status].lower()}).")
    product = stock.find(db, e.business_id, e.sku)
    if product and passed:
        stock.adjust(db, product, passed, "restock_receipt", f"Delivery received from {e.supplier_name}", channel="supplier", ref=e.id)
    short, failed = e.quantity - received, received - passed
    problems = ", ".join(x for x in (f"{short:,} missing" if short else "", f"{failed:,} failed the quality check" if failed else "") if x)
    log_activity(db, e.business_id, agent="Seller", action="Delivery confirmed" if not problems else f"Delivery received: {problems}",
                 product=e.product_name, status="warning" if problems else "success",
                 detail=f"{e.id} · {passed:,} units added to stock" + (f" · {inr(split(e)[1])} will be refunded" if problems else ""), ref=e.id)


def split(e: Escrow, agreed: int = 0) -> tuple[int, int]:
    """(to the supplier, back to the wallet) for a received order; ``agreed`` is an extra refund from a dispute."""
    pay = (e.quantity if e.passed_qty is None else e.passed_qty) * e.unit_price - agreed
    return pay, e.amount - pay


def _settle(db: Session, e: Escrow, expected: str, pay: int, back: int, *, by: str, why: str) -> None:
    now = _now()
    pay_id, back_id = new_id("TXN"), new_id("TXN")
    status = "released" if pay else "refunded"
    if not _cas(db, e, (expected,), status=status, settle_txn_id=pay_id if pay else back_id, paid_amount=pay, refunded_amount=back,
                auto_release_at=None, **({"released_at": now} if pay else {"refunded_at": now, "refund_reason": why[:300]})):
        raise ApiError(409, "invalid_transition", f"Payment can only be released after delivery is confirmed (this escrow is {LABELS[e.status].lower()}).")
    supplier = e.supplier_name.split("—")[0].strip()
    if pay:
        db.add(WalletTxn(id=pay_id, business_id=e.business_id, time=now, counterparty=e.supplier_name, kind="escrow_release",
                         amount=0, gross_amount=pay, status="Released", signature=sign(pay_id, e.id, pay, now.isoformat()),
                         memo=f"{inr(pay)} paid from escrow {e.id} to the supplier", ref=e.id))
    if back:
        db.add(WalletTxn(id=back_id, business_id=e.business_id, time=now, counterparty=f"Escrow — {supplier}", kind="refund", amount=back,
                         gross_amount=back, status="Refunded", signature=sign(back_id, e.id, back, now.isoformat()),
                         memo=f"Escrow {e.id}: {inr(back)} returned · {why}"[:300], ref=e.id))
    db.execute(update(WalletTxn).where(WalletTxn.id == e.lock_txn_id).values(status="Released" if pay else "Refunded"))
    action = f"{inr(pay)} released to {supplier}" if pay else f"{inr(back)} refunded from escrow"
    log_activity(db, e.business_id, agent=by, action=action, product=e.product_name, amount=pay or back, status="success" if pay else "warning",
                 detail=f"{e.id} · {why}" + (f" · {inr(back)} refunded to your wallet" if pay and back else ""), ref=e.id)


def _shortfall(e: Escrow) -> str:
    received = e.quantity if e.received_qty is None else e.received_qty
    passed = received if e.passed_qty is None else e.passed_qty
    parts = [f"{e.quantity - received:,} units missing" if received < e.quantity else "", f"{received - passed:,} failed the quality check" if passed < received else ""]
    return ", ".join(x for x in parts if x) or "delivery confirmed"


def release(db: Session, e: Escrow) -> None:
    """Pay for the units that passed and refund the rest."""
    if e.status == "released":
        return
    if e.status == "disputed":
        raise ApiError(409, "dispute_open", "Settle the dispute first: that decides how much the supplier is paid.")
    pay, back = split(e)
    _settle(db, e, "delivered", pay, back, by="EcomMind", why=_shortfall(e))


# --------------------------------------------------------------------------- disputes

DISPUTE_REASONS = {"damaged": "Damaged goods", "wrong_item": "Wrong item", "poor_quality": "Below the agreed quality", "wrong_quantity": "Quantity is wrong",
                   "other": "Something else"}
MAX_EVIDENCE_FILES = 6


def get_dispute(db: Session, e: Escrow) -> Optional[EscrowDispute]:
    return db.get(EscrowDispute, e.id)


def open_dispute(db: Session, e: Escrow, reason: str, detail: str, claim: int) -> EscrowDispute:
    if e.status != "delivered" or get_dispute(db, e):
        raise ApiError(409, "invalid_transition", "A dispute can be raised once, after delivery and before the payment is released.")
    if e.auto_release_at and e.auto_release_at <= _now():
        raise ApiError(409, "window_closed", "The dispute window has ended.")
    pay, _ = split(e)
    if not 0 < claim <= pay:
        raise ApiError(422, "invalid_claim", f"Claim between ₹1 and the {inr(pay)} still due to the supplier. Missing and failed units are already refunded.",
                       field="claimAmount")
    if not _cas(db, e, ("delivered",), status="disputed", auto_release_at=None):
        raise ApiError(409, "invalid_transition", "This escrow has just been settled.")
    d = EscrowDispute(escrow_id=e.id, business_id=e.business_id, reason=reason, detail=detail, claim_amount=claim)
    db.add(d)
    db.flush()
    log_activity(db, e.business_id, agent="Seller", action=f"Dispute raised: {DISPUTE_REASONS[reason].lower()}", product=e.product_name,
                 amount=claim, status="warning", detail=f"{e.id} · claims {inr(claim)} · payment is on hold", ref=e.id)
    return d


def resolve_dispute(db: Session, e: Escrow, agreed: int, note: str) -> None:
    """Record what the seller and the supplier agreed, and settle the escrow with it."""
    d = get_dispute(db, e)
    if e.status != "disputed" or not d:
        raise ApiError(409, "no_open_dispute", "This escrow has no open dispute.")
    pay, _ = split(e)
    if not 0 <= agreed <= pay:
        raise ApiError(422, "invalid_amount", f"The refund can be at most the {inr(pay)} still held for the supplier.", field="refundAmount")
    d.agreed_amount, d.resolution_note, d.resolved_at = agreed, note, _now()
    pay, back = split(e, agreed)
    _settle(db, e, "disputed", pay, back, by="Seller", why=f"dispute settled: {inr(agreed)} refund agreed")


def evidence(db: Session, e: Escrow) -> list[StoredFile]:
    return list(db.scalars(select(StoredFile).where(StoredFile.business_id == e.business_id, StoredFile.kind == "evidence", StoredFile.ref == e.id)
                           .order_by(StoredFile.created_at)).all())


def add_evidence(db: Session, e: Escrow, file_name: str, data: bytes) -> StoredFile:
    if e.status not in ("delivered", "disputed"):
        raise ApiError(409, "invalid_transition", "Evidence can be added between delivery and settlement.")
    if len(evidence(db, e)) >= MAX_EVIDENCE_FILES:
        raise ApiError(409, "too_many_files", f"You can add up to {MAX_EVIDENCE_FILES} files.", field="file")
    return files.save(db, e.business_id, kind="evidence", ref=e.id, file_name=file_name, data=data)


def release_due(db: Session, business_id: int) -> int:
    """Settle deliveries whose dispute window ended. Runs on the daily check and whenever escrows are opened.
    Does nothing while all agents are paused: no money moves on its own then."""
    due = db.scalars(select(Escrow).where(Escrow.business_id == business_id, Escrow.status == "delivered", Escrow.auto_release_at.is_not(None),
                                          Escrow.auto_release_at <= _now())).all()
    if not due or get_mandate(db, business_id).agents_paused:
        return 0
    n = 0
    for e in due:
        pay, back = split(e)
        try:
            with db.begin_nested():
                _settle(db, e, "delivered", pay, back, by="EcomMind", why=f"dispute window ended · {_shortfall(e)}")
            n += 1
        except ApiError:
            pass  # settled by another request a moment ago
    return n


def refund(db: Session, e: Escrow, reason: str) -> None:
    if e.status == "refunded":
        return
    txn_id, now = new_id("TXN"), _now()
    if not _cas(db, e, ("locked", "dispatched"), status="refunded", refunded_at=now, settle_txn_id=txn_id, refund_reason=reason,
                paid_amount=0, refunded_amount=e.amount):
        raise ApiError(409, "invalid_transition",
                       "Only escrows with money locked or goods in transit can be refunded "
                       f"(this one is {LABELS[e.status].lower()}).")
    db.add(WalletTxn(id=txn_id, business_id=e.business_id, time=now, counterparty=f"Escrow — {e.supplier_name.split('—')[0].strip()}",
                     kind="refund", amount=e.amount, gross_amount=e.amount, status="Refunded",
                     signature=sign(txn_id, e.id, e.amount, now.isoformat()), memo=f"Escrow {e.id} refunded · {reason}", ref=e.id))
    db.execute(update(WalletTxn).where(WalletTxn.id == e.lock_txn_id).values(status="Refunded"))
    log_activity(db, e.business_id, agent="EcomMind", action=f"{inr(e.amount)} refunded from escrow",
                 product=e.product_name, amount=e.amount, status="warning", detail=f"{e.id} · {reason}", ref=e.id)


def cancel(db: Session, e: Escrow) -> None:
    if e.status == "cancelled":
        return
    if not _cas(db, e, ("pending",), status="cancelled", cancelled_at=_now()):
        raise ApiError(409, "invalid_transition", "Only escrows still awaiting funds can be cancelled; refund a locked escrow instead.")
    log_activity(db, e.business_id, agent="Seller", action="Escrow cancelled before funding", product=e.product_name,
                 status="info", detail=e.id, ref=e.id)


def queue_lock_approval(db: Session, e: Escrow, why: str):
    from . import approvals
    return approvals.queue(db, e.business_id, action_type="escrow_lock", agent_name="EcomMind",
                           title=f"Lock {inr(e.amount)} in escrow for {e.quantity} × {e.product_name}",
                           description=f"{why} Approving locks the funds from your wallet for {e.supplier_name} ({e.id}).",
                           reasons=["mandate_limit"], financial_impact=-e.amount,
                           payload={"escrowId": e.id, "amount": e.amount}, dedupe_key=f"lock:{e.id}")


def request_lock(db: Session, e: Escrow):
    """Lock within the mandate, or send the lock to the approval queue.

    Returns ("locked", None) or ("queued", Approval)."""
    try:
        lock(db, e)
        return "locked", None
    except ApiError as ex:
        if ex.code not in MANDATE_CODES or not get_mandate(db, e.business_id).approval_above_limit:
            raise
        a = queue_lock_approval(db, e, ex.message)
        e.status_note = f"{ex.message} Waiting for your approval ({a.id})."
        return "queued", a
