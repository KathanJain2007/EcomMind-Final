"""Supplier history derived from the ledger.

Purchase orders, supplier scores, negotiation savings and supplier
notifications are all computed from the stored negotiation, escrow and
wallet records, so the PO history always matches what escrow holds.

A purchase order is an escrow (one per agreed negotiation). "Quoted" is the
supplier's first offer in that negotiation; "final" is the agreed unit price.
Delivery is on time when the goods were delivered within the delivery days the
supplier offered, counted from the moment the money was locked.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import Escrow, Negotiation, NegotiationMessage, Supplier

PO_STATUS = {"pending": "Awaiting funds", "locked": "Paid into escrow", "dispatched": "Dispatched", "delivered": "Delivered", "disputed": "In dispute",
             "released": "Completed", "refunded": "Refunded", "cancelled": "Cancelled"}
# Weights of the supplier score (sum to 100).
WEIGHTS = {"delivery": 35, "fulfilment": 25, "price": 20, "negotiation": 20}
MIN_ORDERS_FOR_SCORE = 1


def _aware(d: Optional[datetime]) -> Optional[datetime]:
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


def purchase_orders(db: Session, business_id: int) -> list[dict]:
    rows = db.execute(select(Escrow, Negotiation).join(Negotiation, Negotiation.id == Escrow.negotiation_id)
                      .where(Escrow.business_id == business_id).order_by(Escrow.created_at.desc())).all()
    neg_ids = [n.id for _, n in rows]
    first_offer: dict[str, int] = {}
    if neg_ids:
        for m in db.scalars(select(NegotiationMessage).where(NegotiationMessage.negotiation_id.in_(neg_ids),
                                                              NegotiationMessage.sender == "supplier",
                                                              NegotiationMessage.unit_price.is_not(None))
                            .order_by(NegotiationMessage.id)).all():
            first_offer.setdefault(m.negotiation_id, m.unit_price)
    out = []
    for e, n in rows:
        quoted = first_offer.get(n.id, e.unit_price)
        promised = n.supplier_delivery_days
        accepted = e.quantity if e.passed_qty is None else e.passed_qty  # only units that passed are kept and paid for
        locked, delivered = _aware(e.locked_at), _aware(e.delivered_at)
        actual = round((delivered - locked).total_seconds() / 86400, 1) if locked and delivered else None
        on_time = (actual <= promised) if actual is not None and promised else None
        out.append({
            "id": e.id, "negotiationId": n.id, "rfqId": e.rfq_id, "orderDate": (locked or _aware(e.created_at)).isoformat(),
            "supplierId": e.supplier_id, "supplierName": e.supplier_name, "sku": e.sku, "productName": e.product_name,
            "quantity": e.quantity, "quotedPrice": quoted, "finalPrice": e.unit_price, "total": e.amount,
            "acceptedQty": accepted, "paid": e.paid_amount if e.paid_amount is not None else e.amount,
            "savings": max(0, (quoted - e.unit_price) * accepted), "status": e.status, "statusLabel": PO_STATUS.get(e.status, e.status),
            "promisedDays": promised, "actualDays": actual, "onTime": on_time, "rounds": n.rounds,
            "deliveredAt": delivered.isoformat() if delivered else None,
        })
    return out


def _score(rows: list[dict], best_price_ratio: Optional[float]) -> Optional[dict]:
    """Score one supplier from its purchase orders; None when there is no history to score."""
    live = [r for r in rows if r["status"] not in ("cancelled", "pending")]
    if len(live) < MIN_ORDERS_FOR_SCORE:
        return None
    timed = [r for r in live if r["onTime"] is not None]
    delivery = round(100 * sum(r["onTime"] for r in timed) / len(timed)) if timed else None
    finished = [r for r in live if r["status"] in ("released", "delivered", "disputed", "refunded")]
    fulfilment = round(100 * sum(r["acceptedQty"] / r["quantity"] for r in finished if r["status"] != "refunded") / len(finished)) if finished else None
    quoted = sum(r["quotedPrice"] * r["quantity"] for r in live)
    saved = sum(r["savings"] for r in live)
    negotiation = round(min(100, 100 * (saved / quoted) / 0.10)) if quoted else None  # 10% off the first offer = 100
    price = round(min(100, 100 * best_price_ratio)) if best_price_ratio else None
    parts = {"delivery": delivery, "fulfilment": fulfilment, "price": price, "negotiation": negotiation}
    known = {k: v for k, v in parts.items() if v is not None}
    overall = round(sum(v * WEIGHTS[k] for k, v in known.items()) / sum(WEIGHTS[k] for k in known), 1) if known else None
    return {**{f"{k}Score": v for k, v in parts.items()}, "overallScore": overall, "basedOn": len(live),
            "weights": WEIGHTS, "missing": [k for k, v in parts.items() if v is None]}


def performance(db: Session, business_id: int) -> dict:
    pos = purchase_orders(db, business_id)
    sups = db.scalars(select(Supplier).where(or_(Supplier.business_id.is_(None), Supplier.business_id == business_id))
                      .order_by(Supplier.id)).all()
    by_sup: dict[str, list[dict]] = defaultdict(list)
    for r in pos:
        by_sup[r["supplierId"]].append(r)
    # Price competitiveness: the lowest final price paid for a SKU across suppliers ÷ this supplier's average for it.
    best: dict[str, int] = {}
    for r in pos:
        if r["status"] not in ("cancelled", "pending"):
            best[r["sku"]] = min(best.get(r["sku"], r["finalPrice"]), r["finalPrice"])
    out = []
    for s in sups:
        rows = by_sup.get(s.id, [])
        ratios = [best[r["sku"]] / r["finalPrice"] for r in rows if r["finalPrice"] and r["sku"] in best]
        score = _score(rows, sum(ratios) / len(ratios) if ratios else None)
        completed = [r for r in rows if r["status"] == "released"]
        out.append({
            "supplierId": s.id, "name": s.name, "location": s.location, "verified": s.verified,
            "orders": len(rows), "completedOrders": len(completed), "openOrders": len([r for r in rows if r["status"] in ("pending", "locked", "dispatched", "delivered", "disputed")]),
            "spend": sum(r["paid"] for r in rows if r["status"] not in ("cancelled", "refunded")),
            "unitsBought": sum(r["acceptedQty"] for r in rows if r["status"] not in ("cancelled", "refunded")),
            "savings": sum(r["savings"] for r in rows), "lastOrderAt": rows[0]["orderDate"] if rows else None,
            "score": score,
        })
    notifications = []
    for r in pos:
        if r["status"] == "dispatched":
            notifications.append({"id": f"po-{r['id']}", "kind": "dispatched", "title": f"{r['productName']} dispatched",
                                  "body": f"{r['quantity']:,} units from {r['supplierName'].split('—')[0].strip()} are on the way. Confirm delivery when they arrive.",
                                  "ref": r["id"], "time": r["orderDate"]})
        elif r["status"] == "delivered":
            notifications.append({"id": f"po-{r['id']}", "kind": "delivered", "title": f"Release payment for {r['productName']}",
                                  "body": f"Delivery confirmed. Release escrow {r['id']}, or raise a dispute before it pays automatically.", "ref": r["id"], "time": r["orderDate"]})
        elif r["status"] == "disputed":
            notifications.append({"id": f"po-{r['id']}", "kind": "disputed", "title": f"Dispute open for {r['productName']}",
                                  "body": f"Payment for {r['id']} is on hold. Record what you agreed with the supplier to settle it.", "ref": r["id"], "time": r["orderDate"]})
        elif r["status"] == "pending":
            notifications.append({"id": f"po-{r['id']}", "kind": "pending", "title": f"Fund escrow for {r['productName']}",
                                  "body": f"Deal agreed, but {r['id']} has no funds locked yet.", "ref": r["id"], "time": r["orderDate"]})
    return {"purchaseOrders": pos, "suppliers": out, "notifications": notifications,
            "totals": {"spend": sum(s["spend"] for s in out), "savings": sum(s["savings"] for s in out),
                       "orders": len(pos), "units": sum(s["unitsBought"] for s in out)},
            "method": "Purchase orders are your escrow records; quoted = the supplier's first offer, final = the agreed price. "
                      f"Score weights: delivery on time {WEIGHTS['delivery']}%, units delivered and accepted {WEIGHTS['fulfilment']}%, "
                      f"price vs the best price you paid for the same SKU {WEIGHTS['price']}%, negotiated savings {WEIGHTS['negotiation']}%. "
                      "Parts without history are left out of the score."}
