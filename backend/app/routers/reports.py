"""Business reports built from stored records with the shared metrics module.

The Sales report's totals are metrics.totals over the same window Overview and
Sales Analytics use, so the three always agree. Money is paise.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_business
from ..errors import ApiError
from ..models import Business, Product
from ..services import metrics, profit, replenishment, supplier_ledger

router = APIRouter(prefix="/api/reports", tags=["reports"])

CHANNEL_NAMES = profit.CHANNEL_NAMES


def _pct(part: float, whole: float) -> Optional[float]:
    return round(part / whole * 100, 1) if whole else None


@router.get("/sales")
def sales(days: int = Query(default=30, ge=1, le=365), sku: Optional[str] = None,
          biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    w = metrics.window(days)
    skus = [sku] if sku and sku != "All" else None
    t = metrics.totals(db, biz.id, w, skus=skus)
    names = {p.sku: p for p in db.scalars(select(Product).where(Product.business_id == biz.id)).all()}
    rows = []
    for r in metrics.daily_by_sku(db, biz.id, w, skus=skus):
        p = names.get(r["sku"])
        split = r["channels"]
        attributed = sum(split.values())
        parts = [f"{CHANNEL_NAMES.get(c, c)} {_pct(v, r['revenue']):g}%" for c, v in sorted(split.items(), key=lambda kv: -kv[1]) if r["revenue"]]
        if r["revenue"] and attributed < r["revenue"]:
            parts.append(f"Unassigned {_pct(r['revenue'] - attributed, r['revenue']):g}%")
        rows.append({"date": r["date"], "sku": r["sku"], "name": p.name if p else r["sku"], "category": p.category if p else "",
                     "units": r["units"], "orders": r["orders"], "revenue": r["revenue"], "channelSplit": " · ".join(parts) or "Unassigned"})
    return {"window": w.out(), "totals": t, "channels": metrics.by_channel(db, biz.id, w, skus=skus), "rows": rows}


@router.get("/financial")
def financial(days: int = Query(default=30, ge=1, le=365), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """The P&L totals (services/profit.py) as a report: the same figures as the P&L page and Overview."""
    w = metrics.window(days)
    t = profit.totals(db, biz.id, w)
    return {"window": w.out(), "lines": t, "netMarginPct": t["netMarginPct"], "grossMarginPct": t["grossMarginPct"],
            "method": profit.METHOD}


@router.get("/inventory")
def inventory(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    items = replenishment.plan(db, biz.id, include_paused=True)
    products = {p.sku: p for p in db.scalars(select(Product).where(Product.business_id == biz.id)).all()}
    rows = []
    for i in items:
        p = products[i["sku"]]
        rows.append({"sku": i["sku"], "name": i["name"], "category": i["category"], "stock": i["stock"], "inbound": i["inbound"],
                     "unitCost": p.cost, "price": p.price, "valuation": p.stock * p.cost, "onHandCoverDays": i["onHandCoverDays"], "coverDays": i["coverDays"],
                     "status": i["status"], "urgency": i["urgency"], "reorderPoint": i["reorderPoint"],
                     "recommendation": i["why"]["decision"]})
    return {"rows": rows, "totals": {"valuation": sum(r["valuation"] for r in rows), "units": sum(r["stock"] for r in rows),
                                     "skus": len(rows), "belowReorderPoint": sum(1 for i in items if i["urgency"] == "now")}}


@router.get("/supplier")
def supplier(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    return supplier_ledger.performance(db, biz.id)


@router.get("/{category}")
def unknown(category: str):
    raise ApiError(404, "unknown_report", f"There is no {category} report.")
