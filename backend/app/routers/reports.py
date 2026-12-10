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
from ..integrations import marketplaces as mk
from ..models import Business, Product
from ..services import intelligence, metrics, replenishment, supplier_ledger, unit_economics as ue

router = APIRouter(prefix="/api/reports", tags=["reports"])

CHANNEL_NAMES = {c.id: c.name for c in mk.CHANNELS.values()} | {metrics.UNASSIGNED: "Unassigned"}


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
    """Contribution estimate per channel with the Profit Calculator's fee model. Fees are estimates until
    settlement reports are imported (Phase 3)."""
    w = metrics.window(days)
    products = {p.sku: p for p in db.scalars(select(Product).where(Product.business_id == biz.id)).all()}
    lines = {"revenue": 0, "gst": 0, "commission": 0, "shipping": 0, "packaging": 0, "returns": 0, "cogs": 0}
    chans = list(mk.CHANNELS.values())
    avg = mk.Channel("unassigned", "Unassigned", sum(c.commission_pct for c in chans) / len(chans),
                     round(sum(c.fixed_fee for c in chans) / len(chans)))
    for p in products.values():
        for ch in metrics.by_channel(db, biz.id, w, skus=[p.sku]):
            if not ch["units"]:
                continue
            c = mk.get(ch["channel"]) or avg
            unit_price = ch["revenue"] / ch["units"]
            e = ue.unit_economics(price=round(unit_price), cost=p.cost, commission_pct=c.commission_pct, fixed_fee=0,
                                  return_rate=p.return_rate or 0.0)
            lines["revenue"] += ch["revenue"]
            lines["gst"] += round(e.gst * ch["units"])
            lines["commission"] += round(ch["revenue"] * c.commission_pct / 100 + c.fixed_fee * ch["orders"])
            lines["shipping"] += e.shipping * ch["units"]
            lines["packaging"] += e.packaging * ch["units"]
            lines["returns"] += round(e.returns * ch["units"])
            lines["cogs"] += p.cost * ch["units"]
    net = lines["revenue"] - sum(v for k, v in lines.items() if k != "revenue")
    lines["grossProfit"] = lines["revenue"] - lines["cogs"]
    lines["netContribution"] = net
    return {"window": w.out(), "lines": lines, "netMarginPct": _pct(net, lines["revenue"]),
            "grossMarginPct": _pct(lines["grossProfit"], lines["revenue"]),
            "method": "Revenue from your sales records. GST is taken out of the price (18%); commission and fixed fees per channel "
                      "(unassigned sales use the average across channels); ₹45 shipping and ₹15 packaging per unit; expected returns "
                      "from each product's return rate; COGS at current unit cost. Fees are estimates until you import settlement reports."}


@router.get("/inventory")
def inventory(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    items = replenishment.plan(db, biz.id, include_paused=True)
    products = {p.sku: p for p in db.scalars(select(Product).where(Product.business_id == biz.id)).all()}
    rows = []
    for i in items:
        p = products[i["sku"]]
        rows.append({"sku": i["sku"], "name": i["name"], "category": i["category"], "stock": i["stock"], "inbound": i["inbound"],
                     "unitCost": p.cost, "price": p.price, "valuation": p.stock * p.cost, "coverDays": i["coverDays"],
                     "status": intelligence.stock_status(p), "reorderPoint": i["reorderPoint"],
                     "recommendation": i["why"]["decision"]})
    return {"rows": rows, "totals": {"valuation": sum(r["valuation"] for r in rows), "units": sum(r["stock"] for r in rows),
                                     "skus": len(rows), "belowReorderPoint": sum(1 for i in items if i["urgency"] == "now")}}


@router.get("/supplier")
def supplier(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    return supplier_ledger.performance(db, biz.id)


@router.get("/{category}")
def unknown(category: str):
    raise ApiError(404, "unknown_report", f"There is no {category} report.")
