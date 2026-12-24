"""Cash on delivery and RTO (return to origin): order risk, pincode rules and the failed-delivery queue.

The risk score is a transparent points total, not a prediction: every point comes from a stored
record and is listed with the order.

  cash on delivery              25
  returns from the pincode      up to 40 (full points at a 30% return rate; small samples are pulled
                                towards the product's own rate)
  the product's return rate     up to 15 (full points at 25%)
  order value (COD only)        10 from ₹2,000
  several units (COD only)      5 from 3 units
  no pincode on the order       10

A COD order waits for the customer's confirmation when its score reaches the seller's limit or a
pincode rule asks for it; a "prepaid only" rule refuses it. The longest matching prefix wins.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..models import DeliveryIssue, MarketplaceOrder, PincodeRule, Product, ReturnStat
from .ledger import get_mandate, log_activity
from .metrics import ist_today

HIGH, MEDIUM = 60, 35
SMALL_SAMPLE = 10  # orders' worth of the product's own return rate mixed into a pincode's rate
MAX_ATTEMPTS = 3
REASONS = {"customer_unavailable": "Customer not available", "phone_unreachable": "Phone not reachable", "cash_not_ready": "Cash not ready",
           "wrong_address": "Wrong or incomplete address", "rescheduled": "Customer asked for another day", "refused": "Customer refused the parcel",
           "other": "Other"}
SUGGEST_MIN_ORDERS = 30
SUGGEST_PREPAID, SUGGEST_CONFIRM = 0.25, 0.15
METHOD = ("Points: cash on delivery 25 · pincode return history up to 40 · product return rate up to 15 · order value from ₹2,000 10 · "
          "3 or more units 5 · no pincode 10. 60 or more is high, 35 to 59 medium. It ranks orders by risk; it is not a probability.")


def level(score: Optional[int]) -> Optional[str]:
    return None if score is None else "high" if score >= HIGH else "medium" if score >= MEDIUM else "low"


def rule_for(db: Session, business_id: int, pincode: Optional[str]) -> Optional[PincodeRule]:
    if not pincode:
        return None
    rows = db.scalars(select(PincodeRule).where(PincodeRule.business_id == business_id,
                                                PincodeRule.prefix.in_([pincode[:n] for n in range(1, 7)]))).all()
    return max(rows, key=lambda r: len(r.prefix), default=None)


def assess(db: Session, p: Product, *, pincode: Optional[str], payment: Optional[str], quantity: int, gross: int) -> dict:
    """Risk points for an order, and what the seller's rules say about it."""
    cod = payment == "cod"
    reasons: list[dict] = []

    def add(points: float, text: str) -> None:
        if round(points) > 0:
            reasons.append({"points": round(points), "text": text})

    if cod:
        add(25, "Cash on delivery")
    own = p.return_rate or 0.0
    if pincode:
        orders, returns = db.execute(select(func.coalesce(func.sum(ReturnStat.orders), 0), func.coalesce(func.sum(ReturnStat.returns), 0)).where(
            ReturnStat.business_id == p.business_id, ReturnStat.pincode == pincode)).one()
        if orders:
            rate = (int(returns) + own * SMALL_SAMPLE) / (int(orders) + SMALL_SAMPLE)
            add(40 * min(rate / 0.30, 1), f"{int(returns)} of {int(orders)} orders to {pincode} came back")
    else:
        add(10, "No pincode on the order")
    add(15 * min(own / 0.25, 1), f"{p.name} is returned {own * 100:g}% of the time")
    if cod and gross >= 2_000_00:
        add(10, "Cash order of ₹2,000 or more")
    if cod and quantity >= 3:
        add(5, f"{quantity} units on one cash order")
    score = min(100, sum(r["points"] for r in reasons))
    rule = rule_for(db, p.business_id, pincode) if cod else None
    limit = get_mandate(db, p.business_id).cod_confirm_score
    why = None
    if rule and rule.action == "confirm":
        why = f"Your rule for pincodes starting {rule.prefix} asks for confirmation."
    elif cod and score >= limit:
        why = f"The risk score {score} is at or above your limit of {limit}."
    return {"score": score, "level": level(score), "reasons": reasons, "confirm": why is not None, "confirmReason": why,
            "blocked": bool(rule and rule.action == "prepaid_only"),
            "rule": {"id": rule.id, "prefix": rule.prefix, "action": rule.action} if rule else None}


def overview(db: Session, business_id: int) -> dict:
    """COD and RTO figures over the orders stored for the last 90 days."""
    since = ist_today() - timedelta(days=89)
    rows = db.scalars(select(MarketplaceOrder).where(MarketplaceOrder.business_id == business_id, MarketplaceOrder.sale_day >= since,
                                                     MarketplaceOrder.status != "cancelled")).all()
    cod = [o for o in rows if o.payment_method == "cod"]
    done = [o for o in cod if o.status in ("delivered", "returned", "rto")]
    waiting = [o for o in rows if o.confirmation == "needed" and o.status == "confirmed"]
    open_risky = [o for o in rows if o.status in ("confirmed", "dispatched") and level(o.risk_score) == "high"]
    pct = lambda n, d: round(n / d * 100, 1) if d else None  # noqa: E731
    return {"since": since.isoformat(), "orders": len(rows), "codOrders": len(cod),
            "paymentKnown": sum(o.payment_method is not None for o in rows), "codSharePct": pct(len(cod), sum(o.payment_method is not None for o in rows)),
            "codFinished": len(done), "rtoOrders": sum(o.status == "rto" for o in rows), "codRtoPct": pct(sum(o.status == "rto" for o in done), len(done)),
            "waitingConfirmation": len(waiting), "highRiskOpen": len(open_risky),
            "openIssues": int(db.scalar(select(func.count()).select_from(DeliveryIssue).where(
                DeliveryIssue.business_id == business_id, DeliveryIssue.status == "open")) or 0),
            "confirmScore": get_mandate(db, business_id).cod_confirm_score, "method": METHOD}


# --------------------------------------------------------------------------- pincode rules

def rule_out(r: PincodeRule) -> dict:
    return {"id": r.id, "prefix": r.prefix, "action": r.action, "note": r.note, "createdAt": r.created_at.isoformat()}


def suggestions(db: Session, business_id: int) -> list[dict]:
    """Pincodes whose own history argues for a rule and that no rule covers yet."""
    rows = db.execute(select(ReturnStat.pincode, func.max(ReturnStat.city), func.sum(ReturnStat.orders), func.sum(ReturnStat.returns)).where(
        ReturnStat.business_id == business_id).group_by(ReturnStat.pincode)).all()
    out = []
    for pin, city, orders, returns in rows:
        orders, returns = int(orders or 0), int(returns or 0)
        rate = returns / orders if orders else 0
        if orders < SUGGEST_MIN_ORDERS or rate < SUGGEST_CONFIRM or rule_for(db, business_id, pin):
            continue
        out.append({"prefix": pin, "city": city, "orders": orders, "returns": returns, "returnRatePct": round(rate * 100, 1),
                    "action": "prepaid_only" if rate >= SUGGEST_PREPAID else "confirm"})
    return sorted(out, key=lambda r: -r["returnRatePct"])


def save_rule(db: Session, business_id: int, prefix: str, action: str, note: Optional[str]) -> PincodeRule:
    r = db.scalar(select(PincodeRule).where(PincodeRule.business_id == business_id, PincodeRule.prefix == prefix))
    if not r:
        r = PincodeRule(business_id=business_id, prefix=prefix, action=action)
        db.add(r)
    r.action, r.note = action, (note or "").strip()[:200] or None
    log_activity(db, business_id, agent="Seller", status="info", action=f"COD rule for pincode{'s starting' if len(prefix) < 6 else ''} {prefix}: "
                 + ("prepaid only" if action == "prepaid_only" else "confirm first"))
    db.flush()
    return r


# --------------------------------------------------------------------------- failed deliveries (NDR)

def attempts(db: Session, order_id: str) -> int:
    return int(db.scalar(select(func.count()).select_from(DeliveryIssue).where(DeliveryIssue.order_id == order_id)) or 0)


def report_failure(db: Session, o: MarketplaceOrder, reason: str, note: Optional[str]) -> DeliveryIssue:
    if o.status != "dispatched":
        raise ApiError(409, "invalid_transition", f"Only an order in transit can have a failed delivery (this one is {o.status}).")
    current = db.scalar(select(DeliveryIssue).where(DeliveryIssue.order_id == o.id, DeliveryIssue.status == "open"))
    if current:
        raise ApiError(409, "issue_open", "The last failed attempt is still waiting for a decision.")
    for earlier in db.scalars(select(DeliveryIssue).where(DeliveryIssue.order_id == o.id, DeliveryIssue.status == "reattempt")).all():
        earlier.status, earlier.resolved_at = "failed", datetime.now(timezone.utc)
    i = DeliveryIssue(business_id=o.business_id, order_id=o.id, attempt=attempts(db, o.id) + 1, reason=reason, note=(note or "").strip()[:300] or None)
    db.add(i)
    db.flush()
    log_activity(db, o.business_id, agent="Delivery", action=f"Delivery attempt {i.attempt} failed: order {o.id}", product=o.product_name,
                 status="warning", detail=REASONS[reason] + (f" · {i.note}" if i.note else ""), ref=o.id)
    return i


def close_issues(db: Session, o: MarketplaceOrder, status: str) -> None:
    """The order reached its end, so any attempt still open is settled with it."""
    for i in db.scalars(select(DeliveryIssue).where(DeliveryIssue.order_id == o.id, DeliveryIssue.status.in_(("open", "reattempt")))).all():
        i.status, i.resolved_at = status, datetime.now(timezone.utc)


def reattempt(db: Session, i: DeliveryIssue, o: MarketplaceOrder, on: date) -> None:
    if i.status != "open":
        raise ApiError(409, "issue_closed", "This failed attempt already has a decision.")
    if not ist_today() <= on <= ist_today() + timedelta(days=14):
        raise ApiError(422, "invalid_date", "Choose a day in the next two weeks.", field="on")
    i.status, i.next_attempt_on = "reattempt", on
    log_activity(db, o.business_id, agent="Seller", action=f"New delivery attempt for order {o.id} on {on:%d %b}", product=o.product_name,
                 status="info", ref=o.id)


def advice(i: DeliveryIssue, o: MarketplaceOrder) -> dict:
    if i.reason == "refused":
        return {"action": "rto", "text": "The customer refused it. Bring it back."}
    if i.attempt >= MAX_ATTEMPTS:
        return {"action": "rto", "text": f"{i.attempt} attempts have failed. Another trip is unlikely to work."}
    text = {"wrong_address": "Get the full address from the customer, then try again.", "phone_unreachable": "Message the customer for a working number, then try again.",
            "cash_not_ready": "Offer the customer a prepaid link or agree on a day, then try again.",
            "rescheduled": "Try again on the day the customer asked for."}.get(i.reason, "Call the customer to agree on a day, then try again.")
    return {"action": "reattempt", "text": text}


def queue(db: Session, business_id: int) -> list[dict]:
    from .orders import order_out
    rows = db.execute(select(DeliveryIssue, MarketplaceOrder).join(MarketplaceOrder, MarketplaceOrder.id == DeliveryIssue.order_id).where(
        DeliveryIssue.business_id == business_id, DeliveryIssue.status.in_(("open", "reattempt")))
        .order_by(DeliveryIssue.created_at)).all()
    today = ist_today()
    out = [{"id": i.id, "attempt": i.attempt, "maxAttempts": MAX_ATTEMPTS, "reason": i.reason, "reasonLabel": REASONS.get(i.reason, i.reason),
            "note": i.note, "status": i.status, "nextAttemptOn": i.next_attempt_on.isoformat() if i.next_attempt_on else None,
            "due": bool(i.next_attempt_on and i.next_attempt_on <= today), "createdAt": i.created_at.isoformat(),
            "advice": advice(i, o), "order": order_out(o)} for i, o in rows]
    return sorted(out, key=lambda x: (x["status"] != "open", x["nextAttemptOn"] or "", x["createdAt"]))
