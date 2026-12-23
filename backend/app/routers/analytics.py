"""Analytics endpoints. Every figure is computed from stored rows; nothing is
randomised or hard-coded. The frontend uses these for KPI cards and charts."""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_business
from ..models import Business, Product, Supplier
from ..services import intelligence, metrics, profit, registry
from ..services.ledger import limits_out
from ..services.ledger import budget_consumed_today, get_mandate, wallet_balance

router = APIRouter(prefix="/api/analytics", tags=["analytics"])

Days = Query(default=30, ge=1, le=365)


@router.get("/summary")
def summary(days: int = Days, category: str | None = None, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    products = [p for p in db.scalars(select(Product).where(Product.business_id == biz.id)).all()
                if not category or category == "All" or p.category == category]
    m = metrics.summary(db, biz.id, days, category=category)
    pl = profit.totals(db, biz.id, metrics.window(days), category=category)
    pl_before = profit.totals(db, biz.id, metrics.window(days, 1), category=category)
    statuses = [intelligence.stock_status(p) for p in products]
    mandate = get_mandate(db, biz.id)
    online = len(registry.service_agents())
    suppliers = db.scalar(select(func.count()).select_from(Supplier).where(
        or_(Supplier.business_id.is_(None), Supplier.business_id == biz.id))) or 0
    agents_running = biz.agent_status == "active" and not mandate.agents_paused
    db.commit()
    return {
        "days": days, "category": category or "All", "window": m["window"],
        "revenue": m["revenue"], "orders": m["orders"], "units": m["units"], "cogs": m["cogs"],
        "netProfit": pl["netProfit"], "netMarginPct": pl["netMarginPct"], "grossProfit": m["grossProfit"],
        "avgOrderValue": m["avgOrderValue"], "grossMarginPct": m["grossMarginPct"],
        "deltas": {"revenue": m["deltas"]["revenue"], "orders": m["deltas"]["orders"], "units": m["deltas"]["units"],
                   "netProfit": metrics.delta_pct(pl["netProfit"], pl_before["netProfit"]),
                   "grossProfit": m["deltas"]["grossProfit"], "avgOrderValue": m["deltas"]["avgOrderValue"]},
        "productCount": len(products),
        "needsAttention": sum(s in ("Critical", "Low Stock", "Out of Stock") for s in statuses),
        "inventoryValue": sum(p.stock * p.cost for p in products if p.kind != "bundle"),  # a bundle's units are its components'
        # The EcomMind core agent + the specialist agents in the registry, when not paused.
        "activeAgents": (online + 1) if agents_running else 0,
        "agentsDiscovered": online + suppliers,
        "walletBalance": wallet_balance(db, biz.id),
        "budget": {"daily": mandate.daily_budget, "consumedToday": budget_consumed_today(db, biz.id)},
        "limits": limits_out(db, biz.id, mandate),
    }


@router.get("/daily")
def daily(days: int = Days, category: str | None = None, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    w = metrics.window(days)
    series = metrics.daily(db, biz.id, w, category=category)
    return {"days": days, "window": w.out(), "series": series if any(d["units"] for d in series) else []}


@router.get("/products")
def by_product(days: int = Days, category: str | None = None, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    w = metrics.window(days)
    net = profit.by_product(db, biz.id, w, category=category)
    out = [{**r, **{k: net[r["sku"]][k] if r["sku"] in net else d for k, d in (("netProfit", 0), ("netMarginPct", None))}}
           for r in metrics.by_product(db, biz.id, w, category=category)]
    by_cat: dict[str, int] = defaultdict(int)
    for row in out:
        by_cat[row["category"]] += row["revenue"]
    return {"days": days, "window": w.out(), "products": out,
            "categories": [{"name": k, "revenue": v} for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1])]}


@router.get("/channels")
def by_channel(days: int = Days, category: str | None = None, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    w = metrics.window(days)
    net = profit.by_channel(db, biz.id, w, category=category)
    return {"days": days, "window": w.out(),
            "channels": [{**c, **{k: net[c["channel"]][k] if c["channel"] in net else d for k, d in (("netProfit", 0), ("netMarginPct", None))}}
                         for c in metrics.by_channel(db, biz.id, w, category=category)],
            "total": metrics.totals(db, biz.id, w, category=category)}


@router.get("/inventory")
def inventory(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    rows = db.scalars(select(Product).where(Product.business_id == biz.id).order_by(Product.id)).all()
    return {"products": [{"sku": p.sku, "name": p.name, "stock": p.stock, "coverageDays": intelligence.coverage_days(p),
                          "status": intelligence.stock_status(p)} for p in rows]}


@router.get("/forecast/{sku}")
def forecast(sku: str, days: int = Query(default=14, ge=7, le=60), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    p = db.scalar(select(Product).where(Product.business_id == biz.id, Product.sku == sku.upper()))
    if not p:
        from ..errors import ApiError
        raise ApiError(404, "product_not_found", "Product not found.")
    return intelligence.chart_forecast(db, p, days)


@router.get("/forecast-accuracy")
def forecast_accuracy(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """How well the forecast predicted the last 14 days, for every product."""
    from ..services import forecasting
    ctx = forecasting.context(db, biz.id)
    rows = []
    for p in db.scalars(select(Product).where(Product.business_id == biz.id).order_by(Product.id)).all():
        f = forecasting.forecast(ctx, p)
        rows.append({"sku": p.sku, "name": p.name, "icon": p.icon, "basis": f["basis"], "basisNote": f["basisNote"],
                     "demand30": f["demand30"], "range30": f["range30"], "backtest": f["backtest"]})
    tested = [r["backtest"] for r in rows if r["backtest"]]
    avg = lambda k: round(sum(t[k] for t in tested) / len(tested)) if tested else None  # noqa: E731
    return {"products": rows, "tested": len(tested), "accuracyPct": avg("accuracyPct"), "totalAccuracyPct": avg("totalAccuracyPct"),
            "inRangePct": avg("inRangePct"), "days": forecasting.TEST_DAYS, "method": forecasting.METHOD}


@router.get("/returns")
def returns(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    rows = db.scalars(select(Product).where(Product.business_id == biz.id).order_by(Product.id)).all()
    risk = intelligence.return_risk(db, biz.id)
    names = {p.sku: p.name for p in rows}
    for r in risk["pincodes"] + risk["highRisk"]:
        r["productName"] = names.get(r["sku"], r["sku"])
    return {**risk, "byProduct": [{"sku": p.sku, "name": p.name, "returnRate": p.return_rate} for p in rows]}


@router.get("/logistics")
def logistics(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    return intelligence.logistics_ranking(db, biz.id)


@router.get("/recommendations")
def recommendations(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """Restock recommendations from the replenishment engine, plus high-return pincodes."""
    from ..services import replenishment
    from ..services.agent_runner import restock_in_progress

    out = []
    rows = db.scalars(select(Product).where(Product.business_id == biz.id).order_by(Product.id)).all()
    for item in replenishment.plan(db, biz.id):
        soon = item["urgency"] == "soon" and item["bestQuote"] and item["plannedQty"] > 0
        if not soon and (item["urgency"] != "now" or item["reorderQty"] <= 0):
            continue
        q = item["quote"] or item["bestQuote"]
        busy = restock_in_progress(db, biz.id, item["sku"])
        if soon and busy:  # a restock is already under way; planning another now would double-order
            continue
        cover = item["coverDays"]
        lost = 0
        if q and cover is not None and q["deliveryDays"] > cover:
            lost = q["stockoutCost"]
        out.append({
            "id": f"restock-{item['sku']}",
            "priority": "Medium" if soon else "High" if cover is not None and cover <= item["leadTimeDays"] + 2 else "Medium",
            "sku": item["sku"], "title": f"Restock {item['name']}",
            "reason": item["why"]["decision"],
            "impactValue": lost or None,
            "impact": "Margin at risk from selling out before the delivery arrives." if lost else "Keeps stock above the safety level until the next delivery.",
            "action": (f"{'Plan' if soon else 'Order'} {(item['plannedQty'] if soon else item['reorderQty']):,} units from {q['supplierName'].split('—')[0].strip()} at {_inr(q['unitPrice'])}/unit"
                       if q else f"Request quotes for {item['reorderQty']:,} units") + (f" · already in progress ({busy})" if busy else ""),
            "why": item["why"], "unverifiedSupplier": item["unverifiedSupplier"],
        })
    risk = intelligence.return_risk(db, biz.id)
    names = {p.sku: p.name for p in rows}
    for r in risk["highRisk"][:2]:
        out.append({
            "id": f"returns-{r['pincode']}-{r['sku']}", "priority": "High" if r["returnRate"] >= 0.25 else "Medium", "sku": r["sku"],
            "title": f"Review {names.get(r['sku'], r['sku'])} returns in {r['city']}",
            "reason": f"Return rate {r['returnRate'] * 100:.0f}% in pincode {r['pincode']} ({r['returns']} of {r['orders']} orders).",
            "impactValue": None, "impact": "Cuts reverse-logistics cost on high-risk orders.",
            "action": "Require prepaid or confirmation calls for this pincode.",
            "why": {"inputs": [{"label": "Orders to this pincode", "value": f"{r['orders']:,}"},
                               {"label": "Returns", "value": f"{r['returns']:,}"},
                               {"label": "Return rate", "value": f"{r['returnRate'] * 100:.1f}%"},
                               {"label": "High-risk threshold", "value": f"{risk['threshold'] * 100:.0f}%"}],
                    "rule": "Pincodes whose return rate is at or above the high-risk threshold are flagged.",
                    "decision": "Flagged for prepaid-only or confirmation calls."},
        })
    return {"recommendations": out}


def _inr(paise: int) -> str:
    r = paise / 100
    return f"₹{r:,.0f}" if r == int(r) else f"₹{r:,.2f}"


@router.get("/reorder-plan")
def reorder_plan(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """What to reorder now, from the replenishment engine, with the total against the seller's limits."""
    from ..services import replenishment
    from ..services.agent_runner import restock_in_progress

    items = replenishment.plan(db, biz.id)
    for i in items:
        i["inProgress"] = restock_in_progress(db, biz.id, i["sku"])
    planned = [i for i in items if i["quote"] and not i["inProgress"]]
    m = get_mandate(db, biz.id)
    db.commit()
    return {
        "items": items,
        "totals": {"products": len([i for i in items if i["reorderQty"] > 0]), "units": sum(i["quote"]["quantity"] for i in planned),
                   "cost": sum(i["quote"]["total"] for i in planned), "dailyBudget": m.daily_budget,
                   "maxOrderValue": m.max_order_value},
        "serviceLevelPct": m.service_level_pct,
        "method": replenishment.RULE.format(review=replenishment.REVIEW_DAYS),
    }


@router.get("/replenishment/{sku}")
def replenishment_for(sku: str, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """The engine's decision for one product: every supplier quote, scored, with the reasons."""
    from ..errors import ApiError
    from ..services import replenishment

    p = db.scalar(select(Product).where(Product.business_id == biz.id, Product.sku == sku.upper()))
    if not p:
        raise ApiError(404, "product_not_found", "Product not found.")
    out = replenishment.plan_product(db, p)
    db.commit()
    return out


@router.get("/notifications")
def notifications(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """Alerts derived from stored records: purchase orders that need a step, reorders due now,
    approvals waiting and high-return pincodes. Nothing here is written by hand."""
    from ..models import Approval
    from ..services import replenishment, settlements, supplier_ledger

    out = []
    for n in supplier_ledger.performance(db, biz.id)["notifications"]:
        out.append({"id": n["id"], "title": n["title"], "body": n["body"], "time": n["time"], "route": "/escrow",
                    "tone": "success" if n["kind"] == "delivered" else "info"})
    for i in replenishment.plan(db, biz.id):
        if i["urgency"] == "now":
            out.append({"id": f"reorder-{i['sku']}", "title": f"Reorder point reached: {i['name']}",
                        "body": i["why"]["decision"], "time": None, "route": f"/inventory?q={i['sku']}", "tone": "warning"})
    pending = db.scalars(select(Approval).where(Approval.business_id == biz.id, Approval.status == "pending")
                         .order_by(Approval.created_at.desc())).all()
    for a in pending[:5]:
        out.append({"id": f"approval-{a.id}", "title": "Waiting for your approval", "body": a.title,
                    "time": a.created_at.isoformat(), "route": "/activity", "tone": "warning"})
    owed = settlements.reconcile(db, biz.id, 90)["totals"]
    if owed["claim"]:
        n = owed["reviewOrders"] + owed["missingOrders"]
        out.append({"id": f"payouts-{owed['claim']}", "title": f"{_inr(owed['claim'])} to claim from marketplaces",
                    "body": f"{n} order{'' if n == 1 else 's'} paid short or not paid on time. Check them on the Payouts page.",
                    "time": None, "route": "/payouts", "tone": "warning"})
    for r in intelligence.return_risk(db, biz.id)["highRisk"][:2]:
        out.append({"id": f"returns-{r['pincode']}-{r['sku']}", "title": "High return risk detected",
                    "body": f"{r['sku']} returns at {r['returnRate'] * 100:.0f}% in pincode {r['pincode']}.", "time": None,
                    "route": "/insights", "tone": "warning"})
    db.commit()
    return {"notifications": out}


@router.get("/wallet-daily")
def wallet_daily(days: int = Query(default=7, ge=1, le=90), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    """Wallet debits per day (India time) for the spending chart."""
    from datetime import datetime, time as dtime, timezone as tz

    from ..models import WalletTxn
    from ..services.ledger import IST

    today = datetime.now(IST).date()
    start = datetime.combine(today - timedelta(days=days - 1), dtime(0), IST).astimezone(tz.utc)
    rows = db.execute(select(WalletTxn.time, WalletTxn.amount).where(
        WalletTxn.business_id == biz.id, WalletTxn.amount < 0, WalletTxn.time >= start,
        WalletTxn.kind.in_(["service_call", "logistics"]))).all()
    buckets = {today - timedelta(days=i): 0 for i in range(days)}
    for t, amt in rows:
        d = (t if t.tzinfo else t.replace(tzinfo=tz.utc)).astimezone(IST).date()
        if d in buckets:
            buckets[d] += -amt
    return {"series": [{"date": d.isoformat(), "amount": v} for d, v in sorted(buckets.items())]}
