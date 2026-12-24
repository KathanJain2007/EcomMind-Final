"""The replenishment engine: when to reorder, how much, and from whom.

One engine feeds every place that talks about restocking: Overview
recommendations, Inventory → Reorder plan, Suppliers → AI procurement selector,
the Demand Forecast Agent's reorder quantity and the scheduled agent check.

Rules
-----
* Stock position = stock on hand + inbound. Inbound is every escrow order not
  yet delivered (pending, locked or dispatched), so goods already on their way
  are never ordered twice.
* Safety stock = z × σ(daily demand) × √(lead time), where z comes from the
  seller's service level (default 95%) and σ from how far the last 28 days of
  sales landed from the forecast (a festival peak isn't random demand).
* Units used by bundles count as demand for their components. Bundles are never
  ordered themselves.
* Reorder point = forecast demand over the supplier's lead time + safety stock.
  Reorder when the stock position is at or below it.
* Order quantity tops the position up to: demand over (lead time + 30-day
  review period) + safety stock, rounded up to the supplier's minimum order and
  capped at what the supplier has available.
* Supplier choice: lowest expected cost = unit price × the same reference
  quantity + expected stockout cost (lost gross margin on units that sell out
  before the delivery arrives). A quote that arrives after the stock runs out
  never beats a valid quote that arrives in time.
* Expired quotes are listed but never chosen. Quotes whose available stock is
  below their MOQ can't be used. Unverified suppliers are flagged, and the
  agent never buys from one without the seller's approval.

All money is in paise.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import NormalDist
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..models import BundleItem, Escrow, Mandate, Product, Supplier, SupplierQuote
from . import forecasting, intelligence
from .ledger import get_mandate
from .metrics import ist_today

REVIEW_DAYS = 30
DEFAULT_LEAD_DAYS = 7  # used for the reorder point when no supplier has quoted
INBOUND_STATUSES = ("pending", "locked", "dispatched")

RULE = ("Reorder when stock on hand + inbound ≤ reorder point (forecast demand over the supplier's lead time + safety stock). "
        "Order enough to cover lead time + {review} days + safety stock, rounded up to the minimum order. "
        "Supplier = lowest price × quantity + expected stockout cost; a quote arriving after stock runs out loses to a valid "
        "quote that arrives in time. Expired quotes are skipped.")


def z_score(service_level_pct: float) -> float:
    p = min(max(service_level_pct, 50.0), 99.9) / 100
    return NormalDist().inv_cdf(p)


def demand_over(predicted: list[float], days: float) -> float:
    """Forecast units over the next ``days`` days (fractional days pro-rated)."""
    whole = int(days)
    total = sum(predicted[:whole])
    if days > whole and whole < len(predicted):
        total += predicted[whole] * (days - whole)
    if days > len(predicted) and predicted:
        total += (days - len(predicted)) * predicted[-1]
    return total


def cover_days(position: float, predicted: list[float]) -> Optional[float]:
    """Days until a stock position runs out at forecast demand; None when demand is zero."""
    if not predicted or not any(predicted):
        return None
    left = position
    for i, d in enumerate(predicted):
        if d <= 0:
            continue
        if left < d:
            return round(i + max(left, 0) / d, 1)
        left -= d
    avg = sum(predicted) / len(predicted)
    return round(len(predicted) + left / avg, 1) if avg > 0 else None


@dataclass
class Inputs:
    stock: int
    inbound: int
    predicted: list[float]
    sigma: float
    service_level_pct: float
    unit_margin: int  # paise per unit (price - cost)

    @property
    def position(self) -> int:
        return self.stock + self.inbound


def safety_stock(z: float, sigma: float, lead_days: float) -> float:
    return max(0.0, z * sigma * math.sqrt(max(lead_days, 0)))


def evaluate_quote(inp: Inputs, z: float, unit_price: int, lead_days: int, moq: int, available: Optional[int],
                   ref_qty: int) -> dict:
    """Quantity, reorder point and expected cost for one quote."""
    ss = safety_stock(z, inp.sigma, lead_days)
    rop = demand_over(inp.predicted, lead_days) + ss
    order_up_to = demand_over(inp.predicted, lead_days + REVIEW_DAYS) + ss
    need = max(0, math.ceil(order_up_to - inp.position))
    qty = max(need, moq) if need > 0 else 0
    capped = False
    if available is not None and qty > available:
        qty, capped = available, True
    cover = cover_days(inp.position, inp.predicted)
    short_days = max(0.0, lead_days - cover) if cover is not None else 0.0
    # Units that would sell during the gap between running out and the delivery arriving.
    lost_units = demand_over(inp.predicted[int(cover):] if cover is not None else [], short_days) if short_days else 0.0
    stockout_cost = round(lost_units * max(inp.unit_margin, 0))
    return {
        "safetyStock": round(ss), "reorderPoint": round(rop), "orderUpTo": round(order_up_to), "need": need,
        "quantity": qty, "cappedByAvailability": capped, "arrivesInTime": cover is None or lead_days <= cover,
        "shortfallDays": round(short_days, 1), "stockoutUnits": round(lost_units), "stockoutCost": stockout_cost,
        "landedCost": unit_price * qty, "expectedCost": unit_price * ref_qty + stockout_cost,
    }


def with_bundles(db: Session, p: Product, f: dict, ctx: forecasting.Context) -> tuple[list[float], float, float]:
    """Daily demand and σ including the bundles that use this product, and how much of the first 30 days they add."""
    predicted, variance, extra = list(f["predictedDaily"]), f["sigma"] ** 2, 0.0
    rows = db.execute(select(BundleItem.quantity, Product).join(
        Product, (Product.business_id == BundleItem.business_id) & (Product.sku == BundleItem.bundle_sku)).where(
        BundleItem.business_id == p.business_id, BundleItem.component_sku == p.sku, Product.paused.is_(False))).all()
    for qty, bundle in rows:
        b = forecasting.forecast(ctx, bundle)
        predicted = [x + qty * y for x, y in zip(predicted, b["predictedDaily"])]
        variance += (qty * b["sigma"]) ** 2
        extra += qty * sum(b["predictedDaily"][:30])
    return predicted, math.sqrt(variance), extra


def inbound_for(db: Session, business_id: int, sku: str) -> tuple[int, list[dict]]:
    rows = db.scalars(select(Escrow).where(Escrow.business_id == business_id, Escrow.sku == sku,
                                           Escrow.status.in_(INBOUND_STATUSES)).order_by(Escrow.created_at)).all()
    return sum(e.quantity for e in rows), [{"escrowId": e.id, "quantity": e.quantity, "status": e.status,
                                            "supplierName": e.supplier_name} for e in rows]


def _quotes(db: Session, business_id: int, sku: str) -> list[tuple[SupplierQuote, Supplier]]:
    return list(db.execute(select(SupplierQuote, Supplier).join(Supplier, Supplier.id == SupplierQuote.supplier_id).where(
        SupplierQuote.sku == sku,
        or_(SupplierQuote.business_id.is_(None), SupplierQuote.business_id == business_id),
        or_(Supplier.business_id.is_(None), Supplier.business_id == business_id),
    ).order_by(SupplierQuote.unit_price, SupplierQuote.delivery_days)).all())


def _short(name: str) -> str:
    return name.split("—")[0].strip()


def plan_product(db: Session, p: Product, m: Optional[Mandate] = None, today: Optional[date] = None,
                 ctx: Optional[forecasting.Context] = None) -> dict:
    """The full replenishment decision for one product, with its reasons."""
    m = m or get_mandate(db, p.business_id)
    today = today or ist_today()
    ctx = ctx or forecasting.context(db, p.business_id, today)
    f = forecasting.forecast(ctx, p)
    predicted, sigma, in_bundles = with_bundles(db, p, f, ctx)
    demand30 = f["demand30"] + round(in_bundles)
    level = sum(predicted[:7]) / 7 if predicted else 0.0
    inbound, inbound_rows = inbound_for(db, p.business_id, p.sku)
    inp = Inputs(stock=p.stock, inbound=inbound, predicted=predicted, sigma=sigma,
                 service_level_pct=m.service_level_pct or 95, unit_margin=p.price - p.cost)
    z = z_score(inp.service_level_pct)
    cover = cover_days(inp.position, predicted)

    rows = _quotes(db, p.business_id, p.sku)
    valid = [(q, s) for q, s in rows if q.valid_till >= today]
    fastest = min((q.delivery_days for q, _ in valid), default=DEFAULT_LEAD_DAYS)
    ref = evaluate_quote(inp, z, 0, fastest, 0, None, 0)["need"]
    ref_qty = max(ref, 1)

    alternatives = []
    for q, s in rows:
        stated = q.available if (q.available or q.business_id is None) else None  # imported 0 = "not stated"
        a = {"quoteId": q.id, "supplierId": s.id, "supplierName": s.name, "supplierShort": _short(s.name), "verified": bool(s.verified),
             "unitPrice": q.unit_price, "deliveryDays": q.delivery_days, "moq": q.moq, "available": stated,
             "validTill": q.valid_till.isoformat(), "expired": q.valid_till < today, "source": q.source}
        a.update(evaluate_quote(inp, z, q.unit_price, q.delivery_days, q.moq, stated, ref_qty))
        reasons = []
        if a["expired"]:
            reasons.append(f"Expired on {q.valid_till:%d %b}")
        if stated is not None and stated < q.moq:
            reasons.append(f"Only {stated:,} available, below its minimum order of {q.moq:,}")
        a["eligible"] = not reasons
        a["rejectedBecause"] = reasons
        alternatives.append(a)

    eligible = [a for a in alternatives if a["eligible"]]
    in_time = [a for a in eligible if a["arrivesInTime"]]
    pool = in_time or eligible
    # Tie-break: verified suppliers, then faster delivery, then lower unit price.
    pool.sort(key=lambda a: (a["expectedCost"], not a["verified"], a["deliveryDays"], a["unitPrice"]))
    chosen = pool[0] if pool else None
    for a in alternatives:
        a["chosen"] = a is chosen
        if a["eligible"] and not a["chosen"] and chosen:
            if in_time and not a["arrivesInTime"]:
                a["rejectedBecause"] = [f"Arrives in {a['deliveryDays']} days, after stock runs out in ~{cover} days"]
            else:
                diff = a["expectedCost"] - chosen["expectedCost"]
                a["rejectedBecause"] = [f"Expected cost {_inr(diff)} higher on {ref_qty:,} units" if diff > 0
                                        else "Slower delivery or unverified at the same expected cost"]

    lead = chosen["deliveryDays"] if chosen else fastest
    basis = chosen or evaluate_quote(inp, z, 0, lead, 0, None, ref_qty)
    rop = basis["reorderPoint"]
    below = inp.position <= rop
    week = demand_over(predicted, 7)
    urgency = "now" if below and basis["need"] > 0 else "soon" if inp.position <= rop + week else "ok"
    qty = chosen["quantity"] if (chosen and urgency == "now") else 0
    stockout = (today + timedelta(days=int(cover))).isoformat() if cover is not None else None
    days_to_rop = None if urgency == "now" else _days_until(inp.position - rop, predicted)

    inputs = [
        {"label": "Stock on hand", "value": f"{p.stock:,} units"},
        {"label": "Inbound (undelivered escrow orders)", "value": f"{inbound:,} units" + (f" · {', '.join(r['escrowId'] for r in inbound_rows)}" if inbound_rows else "")},
        {"label": "Stock position", "value": f"{inp.position:,} units"},
        {"label": "Forecast demand", "value": f"{level:.1f} units/day · {demand30:,} over 30 days"
                                               + (f" · {round(in_bundles):,} of them in bundles" if in_bundles else "")
                                               + (f" · includes {f['festival']['extraUnits']:,} for festivals" if f["festival"] and f["festival"]["extraUnits"] > 0 else "")},
        {"label": "Demand variability (σ, 28 days)", "value": f"{inp.sigma:.1f} units/day"},
        {"label": "Service level", "value": f"{inp.service_level_pct:g}% (z = {z:.2f})"},
        {"label": "Lead time", "value": f"{lead} days" + (f" ({chosen['supplierShort']})" if chosen else " (no valid quote; default)")},
        {"label": "Safety stock", "value": f"{basis['safetyStock']:,} units"},
        {"label": "Reorder point", "value": f"{rop:,} units"},
        {"label": "Days of cover", "value": f"{cover} days" if cover is not None else "No recent demand"},
    ]
    if chosen:
        inputs.append({"label": "Chosen quote", "value": f"{chosen['supplierShort']} · {_inr(chosen['unitPrice'])}/unit · "
                                                         f"{chosen['deliveryDays']}-day delivery · MOQ {chosen['moq']:,}"})
    if urgency == "now":
        decision = (f"Position {inp.position:,} ≤ reorder point {rop:,}: order {qty:,} units"
                    + (f" from {chosen['supplierShort']} for {_inr(chosen['landedCost'])}." if chosen else "."))
        if chosen and qty > basis["need"]:
            decision += f" Rounded up from {basis['need']:,} to the minimum order."
        if chosen and chosen["cappedByAvailability"]:
            decision += f" Capped at the {chosen['available']:,} units the supplier has."
    elif urgency == "soon":
        when = f"in about {days_to_rop:g} day{'s' if days_to_rop != 1 else ''}" if days_to_rop is not None else "within a week"
        decision = (f"Position {inp.position:,} is above the reorder point {rop:,} and reaches it {when}"
                    + (f": plan about {chosen['need']:,} units from {chosen['supplierShort']}." if chosen and chosen["need"] else "."))
    else:
        decision = f"Position {inp.position:,} is above the reorder point {rop:,}. No order needed."
    if chosen and not chosen["verified"]:
        decision += " The chosen supplier is not verified: EcomMind will ask before buying."
    if not chosen and urgency == "now":
        decision += " No valid supplier quote: request or import quotes."

    return {
        "sku": p.sku, "name": p.name, "category": p.category, "icon": p.icon, "status": intelligence.stock_status(p),
        "stock": p.stock, "inbound": inbound, "inboundOrders": inbound_rows, "position": inp.position,
        "forecastDaily": round(level, 1), "demand30": demand30, "coverDays": cover, "onHandCoverDays": cover_days(p.stock, predicted), "stockoutDate": stockout,
        "leadTimeDays": lead, "safetyStock": basis["safetyStock"], "reorderPoint": rop, "orderUpTo": basis["orderUpTo"],
        "serviceLevelPct": inp.service_level_pct, "reorderQty": qty, "urgency": urgency, "paused": p.paused,
        "daysToReorderPoint": days_to_rop, "plannedQty": chosen["quantity"] if chosen else basis["need"],
        "quote": _quote_out(chosen) if chosen and qty else None,
        "bestQuote": _quote_out(chosen) if chosen else None,
        "unverifiedSupplier": bool(chosen and not chosen["verified"]),
        "alternatives": alternatives, "referenceQuantity": ref_qty,
        "why": {"inputs": inputs, "rule": RULE.format(review=REVIEW_DAYS), "decision": decision},
    }


def _days_until(excess: float, predicted: list[float]) -> Optional[float]:
    """Days until forecast demand uses up ``excess`` units."""
    c = cover_days(excess, predicted)
    return None if c is None else max(0.0, c)


def _quote_out(a: dict) -> dict:
    return {"quoteId": a["quoteId"], "supplierId": a["supplierId"], "supplierName": a["supplierName"], "verified": a["verified"],
            "unitPrice": a["unitPrice"], "quantity": a["quantity"], "moq": a["moq"], "deliveryDays": a["deliveryDays"],
            "total": a["landedCost"], "validTill": a["validTill"], "stockoutCost": a["stockoutCost"]}


def plan(db: Session, business_id: int, *, include_paused: bool = False) -> list[dict]:
    m = get_mandate(db, business_id)
    today = ist_today()
    ctx = forecasting.context(db, business_id, today)
    stmt = select(Product).where(Product.business_id == business_id, Product.kind != "bundle").order_by(Product.id)
    items = [plan_product(db, p, m, today, ctx) for p in db.scalars(stmt).all() if include_paused or not p.paused]
    order = {"now": 0, "soon": 1, "ok": 2}
    items.sort(key=lambda i: (order[i["urgency"]], i["coverDays"] if i["coverDays"] is not None else 10**6))
    return items


def _inr(paise: int) -> str:
    r = paise / 100
    return f"₹{r:,.0f}" if r == int(r) else f"₹{r:,.2f}"


def open_quote_count(db: Session, business_id: int) -> int:
    return int(db.scalar(select(func.count()).select_from(SupplierQuote).where(
        SupplierQuote.valid_till >= ist_today(),
        or_(SupplierQuote.business_id.is_(None), SupplierQuote.business_id == business_id))) or 0)
