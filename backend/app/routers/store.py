"""Products, demo data, mandate, wallet, agent status and service-agent calls."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import SessionLocal, get_db
from ..deps import current_business, current_user, idempotency_key
from ..errors import ApiError
from ..models import AgentCall, Business, ChannelConnection, CourierAccount, Mandate, Product, ServiceAgent, User, WalletTxn
from ..security import new_id, sign
from ..seed import load_demo_business
from ..services import agent_calls, catalogue, intelligence, push_queue, replenishment, stock
from ..services.ledger import budget_consumed_today, escrow_held, get_mandate, log_activity, wallet_balance, wallet_spent_today

router = APIRouter(prefix="/api", tags=["store"])


# --------------------------------------------------------------------------- products

def product_out(p: Product, view: dict) -> dict:
    """``view``: its cover and status, from services/replenishment.stock_views."""
    return {"sku": p.sku, "name": p.name, "category": p.category, "price": p.price, "cost": p.cost, "stock": p.stock,
            "avgDailySales": p.avg_daily_sales, "returnRate": p.return_rate, "icon": p.icon, "paused": p.paused,
            **view,
            "marginPct": round((p.price - p.cost) / p.price * 100, 1) if p.price else None,
            "kind": p.kind, "variantGroup": p.variant_group, "variantOptions": p.variant_options, "hsnCode": p.hsn_code,
            "gstRate": p.gst_rate, "imageUrl": f"/api/files/{p.image_id}" if p.image_id else None,
            "weightG": p.weight_g, "lengthCm": p.length_cm, "widthCm": p.width_cm, "heightCm": p.height_cm}


class ProductIn(BaseModel):
    sku: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
    name: str = Field(min_length=1, max_length=160)
    category: str = Field(min_length=1, max_length=80)
    price: int = Field(gt=0, description="paise")
    cost: int = Field(ge=0, description="paise")
    stock: int = Field(ge=0)
    avgDailySales: float = Field(default=0, ge=0, description="0 or left out: the forecast starts from similar products")
    icon: str = Field(default="package", max_length=40)
    hsnCode: Optional[str] = Field(default=None, max_length=12)
    gstRate: float = 18
    variantGroup: Optional[str] = Field(default=None, max_length=80)
    variantOptions: Optional[dict[str, str]] = None


@router.get("/products")
def list_products(q: str | None = None, category: str | None = None, status: str | None = None,
                  biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    rows = db.scalars(select(Product).where(Product.business_id == biz.id).order_by(Product.id)).all()
    views = replenishment.stock_views(db, biz.id)
    out = [product_out(p, views[p.sku]) for p in rows]
    if q:
        ql = q.strip().lower()
        out = [p for p in out if ql in p["name"].lower() or ql in p["sku"].lower()]
    if category and category != "All":
        out = [p for p in out if p["category"] == category]
    if status and status != "All":
        out = [p for p in out if p["status"] == status]
    return {"products": out}


@router.post("/products", status_code=201)
def add_product(body: ProductIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    if body.cost >= body.price:
        raise ApiError(422, "invalid_cost", "Unit cost must be below the selling price.", field="cost")
    sku = body.sku.upper()
    if db.scalar(select(Product.id).where(Product.business_id == biz.id, func.upper(Product.sku) == sku)):
        raise ApiError(409, "sku_taken", "A product with this SKU already exists.", field="sku")
    p = Product(business_id=biz.id, sku=sku, name=body.name.strip(), category=body.category, price=body.price,
                cost=body.cost, stock=body.stock, avg_daily_sales=body.avgDailySales, icon=body.icon,
                hsn_code=catalogue.check_hsn(body.hsnCode), gst_rate=catalogue.check_gst(body.gstRate))
    db.add(p)
    db.flush()
    if body.variantGroup:
        catalogue.set_variant(db, p, body.variantGroup, body.variantOptions)
    stock.record(db, p, p.stock, "opening", "Opening stock (product added)")
    log_activity(db, biz.id, agent="Seller", action=f"Product added manually: {p.name}", product=p.name, status="success",
                 detail=f"SKU {sku} · {p.stock} units @ ₹{p.price / 100:,.0f}")
    db.commit()
    return product_out(p, replenishment.stock_view(db, p))


_PACKED = {"weightG": "weight_g", "lengthCm": "length_cm", "widthCm": "width_cm", "heightCm": "height_cm"}


class ProductPatch(BaseModel):
    """Catalogue details. Price changes go through /products/{sku}/price (margin
    and repricing safeguards) and stock through /stock-adjustments (ledgered)."""
    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    category: Optional[str] = Field(default=None, min_length=1, max_length=80)
    cost: Optional[int] = Field(default=None, ge=0, description="paise")
    avgDailySales: Optional[float] = Field(default=None, gt=0)
    paused: Optional[bool] = None
    hsnCode: Optional[str] = Field(default=None, max_length=12, description="empty text clears it")
    gstRate: Optional[float] = None
    variantGroup: Optional[str] = Field(default=None, max_length=80, description="empty text takes it out of its group")
    variantOptions: Optional[dict[str, str]] = None
    weightG: Optional[int] = Field(default=None, ge=0, le=100_000, description="one unit, packed; 0 clears it")
    lengthCm: Optional[int] = Field(default=None, ge=0, le=300)
    widthCm: Optional[int] = Field(default=None, ge=0, le=300)
    heightCm: Optional[int] = Field(default=None, ge=0, le=300)


@router.patch("/products/{sku}")
def edit_product(sku: str, body: ProductPatch, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    p = db.scalar(select(Product).where(Product.business_id == biz.id, Product.sku == sku.upper()))
    if not p:
        raise ApiError(404, "product_not_found", f"{sku.upper()} isn't in your catalogue.")
    if body.cost is not None and p.kind == "bundle" and body.cost != p.cost:
        raise ApiError(409, "bundle_cost", "A bundle's cost comes from its components. Change theirs instead.", field="cost")
    if body.cost is not None and body.cost >= p.price:
        raise ApiError(422, "invalid_cost", "Unit cost must be below the selling price.", field="cost")
    changes: list[str] = []
    if body.name is not None and body.name.strip() != p.name:
        changes.append(f"name “{p.name}” → “{body.name.strip()}”")
        p.name = body.name.strip()
    if body.category is not None and body.category.strip() != p.category:
        changes.append(f"category {p.category} → {body.category.strip()}")
        p.category = body.category.strip()
    if body.cost is not None and body.cost != p.cost:
        changes.append(f"unit cost ₹{p.cost / 100:,.2f} → ₹{body.cost / 100:,.2f}")
        p.cost = body.cost
        stock.refresh_bundles(db, biz.id, p.sku)
    if body.hsnCode is not None and catalogue.check_hsn(body.hsnCode) != p.hsn_code:
        p.hsn_code = catalogue.check_hsn(body.hsnCode)
        changes.append(f"HSN {p.hsn_code or 'cleared'}")
    if body.gstRate is not None and catalogue.check_gst(body.gstRate) != p.gst_rate:
        changes.append(f"GST {p.gst_rate:g}% → {body.gstRate:g}%")
        p.gst_rate = body.gstRate
    if body.variantGroup is not None or body.variantOptions is not None:
        before = (p.variant_group, p.variant_options)
        catalogue.set_variant(db, p, body.variantGroup if body.variantGroup is not None else p.variant_group,
                              body.variantOptions if body.variantOptions is not None else p.variant_options)
        if (p.variant_group, p.variant_options) != before:
            changes.append(f"variant of {p.variant_group}" if p.variant_group else "no longer a variant")
    if body.avgDailySales is not None and body.avgDailySales != p.avg_daily_sales:
        changes.append(f"avg daily sales {p.avg_daily_sales:g} → {body.avgDailySales:g}")
        p.avg_daily_sales = body.avgDailySales
    packed = {col: getattr(body, name) or None for name, col in _PACKED.items() if getattr(body, name) is not None and (getattr(body, name) or None) != getattr(p, col)}
    if packed:
        for col, v in packed.items():
            setattr(p, col, v)
        size = " × ".join(str(v or "?") for v in (p.length_cm, p.width_cm, p.height_cm))
        changes.append(f"packed: {p.weight_g or '?'} g, {size} cm")
    if body.paused is not None and body.paused != p.paused:
        changes.append("paused: no longer sold on any channel" if body.paused else "resumed selling")
        p.paused = body.paused
        push_queue.changed(db, biz.id, p.sku, "stock")  # a connected store shows 0 while it is paused
    if changes:
        log_activity(db, biz.id, agent="Seller", action=f"Product updated: {p.name}", product=p.name,
                     status="warning" if body.paused else "info", detail="; ".join(changes)[:500])
        db.commit()
    return product_out(p, replenishment.stock_view(db, p))


@router.post("/demo/load")
def demo_load(user: User = Depends(current_user), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    if db.scalar(select(ChannelConnection.id).where(ChannelConnection.business_id == biz.id, ChannelConnection.status != "disconnected").limit(1)):
        raise ApiError(409, "store_connected", "Disconnect your stores first. Sample products must never reach a real store.")
    if db.scalar(select(CourierAccount.business_id).where(CourierAccount.business_id == biz.id, CourierAccount.status != "disconnected")):
        raise ApiError(409, "courier_connected", "Disconnect Shiprocket first. A real courier must never be booked for a sample order.")
    load_demo_business(db, biz, user, with_deals=user.is_demo)
    return {"loaded": True}


# --------------------------------------------------------------------------- agent status + mandate

class AgentStatusIn(BaseModel):
    status: str = Field(pattern=r"^(active|paused)$")


@router.put("/agent/status")
def set_agent_status(body: AgentStatusIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    biz.agent_status = body.status
    log_activity(db, biz.id, agent="Seller", action="EcomMind paused" if body.status == "paused" else "EcomMind resumed",
                 status="warning" if body.status == "paused" else "success")
    db.commit()
    return {"status": biz.agent_status}


def mandate_out(m: Mandate) -> dict:
    return {"dailyBudget": m.daily_budget, "maxOrderValue": m.max_order_value, "maxPerCallCost": m.max_per_call_cost,
            "walletDailyLimit": m.wallet_daily_limit, "maxPriceChangePct": m.max_price_change_pct,
            "minGrossMarginPct": m.min_gross_margin_pct, "autoPauseReturnPct": m.auto_pause_return_pct,
            "autoPurchasing": m.auto_purchasing, "autoNegotiation": m.auto_negotiation, "autoRepricing": m.auto_repricing,
            "approvalAboveLimit": m.approval_above_limit, "agentsPaused": m.agents_paused,
            "maxDiscountPct": m.max_discount_pct, "pricingMode": m.pricing_mode, "autonomyLevel": m.autonomy_level,
            "minNetMarginPct": m.min_net_margin_pct, "serviceLevelPct": m.service_level_pct, "charmPricing": m.charm_pricing}


class MandateIn(BaseModel):
    dailyBudget: int = Field(ge=0, le=10**12)
    maxOrderValue: int = Field(ge=0, le=10**12)
    maxPerCallCost: int = Field(ge=0, le=10**9)
    walletDailyLimit: int = Field(ge=0, le=10**10)
    maxPriceChangePct: float = Field(ge=0, le=100)
    minGrossMarginPct: float = Field(ge=0, lt=100)
    autoPauseReturnPct: float = Field(ge=0, le=100)
    autoPurchasing: bool
    autoNegotiation: bool
    autoRepricing: bool
    approvalAboveLimit: bool
    agentsPaused: bool
    maxDiscountPct: Optional[float] = Field(default=None, ge=0, le=90)
    pricingMode: Optional[Literal["manual", "recommendation", "autonomous"]] = None
    autonomyLevel: Optional[int] = Field(default=None, ge=1, le=3)
    minNetMarginPct: Optional[float] = Field(default=None, ge=0, lt=90)
    serviceLevelPct: Optional[float] = Field(default=None, ge=50, le=99.9)
    charmPricing: Optional[bool] = None


class MandatePatch(BaseModel):
    """Partial update: only the fields sent are changed."""
    dailyBudget: Optional[int] = Field(default=None, ge=0, le=10**12)
    maxOrderValue: Optional[int] = Field(default=None, ge=0, le=10**12)
    maxPerCallCost: Optional[int] = Field(default=None, ge=0, le=10**9)
    walletDailyLimit: Optional[int] = Field(default=None, ge=0, le=10**10)
    maxPriceChangePct: Optional[float] = Field(default=None, ge=0, le=100)
    minGrossMarginPct: Optional[float] = Field(default=None, ge=0, lt=100)
    autoPauseReturnPct: Optional[float] = Field(default=None, ge=0, le=100)
    autoPurchasing: Optional[bool] = None
    autoNegotiation: Optional[bool] = None
    autoRepricing: Optional[bool] = None
    approvalAboveLimit: Optional[bool] = None
    agentsPaused: Optional[bool] = None
    maxDiscountPct: Optional[float] = Field(default=None, ge=0, le=90)
    pricingMode: Optional[Literal["manual", "recommendation", "autonomous"]] = None
    autonomyLevel: Optional[int] = Field(default=None, ge=1, le=3)
    minNetMarginPct: Optional[float] = Field(default=None, ge=0, lt=90)
    serviceLevelPct: Optional[float] = Field(default=None, ge=50, le=99.9)
    charmPricing: Optional[bool] = None


_FIELDS = {"dailyBudget": "daily_budget", "maxOrderValue": "max_order_value", "maxPerCallCost": "max_per_call_cost",
           "walletDailyLimit": "wallet_daily_limit", "maxPriceChangePct": "max_price_change_pct",
           "minGrossMarginPct": "min_gross_margin_pct", "autoPauseReturnPct": "auto_pause_return_pct",
           "autoPurchasing": "auto_purchasing", "autoNegotiation": "auto_negotiation", "autoRepricing": "auto_repricing",
           "approvalAboveLimit": "approval_above_limit", "agentsPaused": "agents_paused",
           "maxDiscountPct": "max_discount_pct", "pricingMode": "pricing_mode", "autonomyLevel": "autonomy_level",
           "minNetMarginPct": "min_net_margin_pct", "serviceLevelPct": "service_level_pct", "charmPricing": "charm_pricing"}


def _apply_mandate(m: Mandate, biz: Business, values: dict) -> list[str]:
    changed = []
    for k, v in values.items():
        if v is None or k not in _FIELDS:
            continue
        if getattr(m, _FIELDS[k]) != v:
            changed.append(k)
        setattr(m, _FIELDS[k], v)
    # auto_repricing and pricing_mode describe the same switch; keep them in step.
    if "pricingMode" in changed:
        m.auto_repricing = m.pricing_mode == "autonomous"
    elif "autoRepricing" in changed:
        m.pricing_mode = "autonomous" if m.auto_repricing else "recommendation"
    m.updated_at = datetime.now(timezone.utc)
    if values.get("agentsPaused"):
        biz.agent_status = "paused"
    return changed


@router.patch("/mandate")
def patch_mandate(body: MandatePatch, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    m = get_mandate(db, biz.id)
    changed = _apply_mandate(m, biz, body.model_dump())
    if changed:
        log_activity(db, biz.id, agent="Seller", action="Mandate updated", status="info", detail="Changed: " + ", ".join(changed))
    db.commit()
    return {"mandate": mandate_out(m)}


@router.get("/mandate")
def get_mandate_ep(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    m = get_mandate(db, biz.id)
    db.commit()
    return {"mandate": mandate_out(m), "today": {"consumed": budget_consumed_today(db, biz.id)}}


@router.put("/mandate")
def put_mandate(body: MandateIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    m = get_mandate(db, biz.id)
    _apply_mandate(m, biz, body.model_dump())
    log_activity(db, biz.id, agent="Seller", action="Mandate updated", status="info")
    db.commit()
    return {"mandate": mandate_out(m)}


# --------------------------------------------------------------------------- wallet

def txn_out(t: WalletTxn) -> dict:
    return {"id": t.id, "time": t.time.isoformat(), "counterparty": t.counterparty, "kind": t.kind, "amount": t.amount,
            "grossAmount": t.gross_amount, "status": t.status, "signature": t.signature, "memo": t.memo, "ref": t.ref}


@router.get("/wallet")
def wallet(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    m = get_mandate(db, biz.id)
    db.commit()
    return {"balance": wallet_balance(db, biz.id), "spentToday": wallet_spent_today(db, biz.id),
            "dailyLimit": m.wallet_daily_limit, "budgetConsumedToday": budget_consumed_today(db, biz.id),
            "dailyBudget": m.daily_budget, "inEscrow": escrow_held(db, biz.id)}


class TopUpIn(BaseModel):
    amount: int = Field(gt=0, le=1_000_000_00)


@router.post("/wallet/topups", status_code=201)
def top_up(body: TopUpIn, key: str = Depends(idempotency_key), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    existing = db.scalar(select(WalletTxn).where(WalletTxn.business_id == biz.id, WalletTxn.idempotency_key == key, WalletTxn.kind == "topup"))
    if existing:
        return {"txn": txn_out(existing), "balance": wallet_balance(db, biz.id), "replayed": True}
    tid = new_id("TXN")
    t = WalletTxn(id=tid, business_id=biz.id, counterparty="Wallet top-up (simulated)", kind="topup", amount=body.amount,
                  status="Completed", signature=sign(tid, body.amount), memo="UPI top-up · demo funds", idempotency_key=key)
    db.add(t)
    log_activity(db, biz.id, agent="Seller", action="Wallet topped up (simulated)", amount=body.amount, status="success", ref=tid)
    db.commit()
    return {"txn": txn_out(t), "balance": wallet_balance(db, biz.id), "replayed": False}


# --------------------------------------------------------------------------- service agents

@router.get("/service-agents")
def service_agents(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"agents": [agent_calls.agent_out(a) for a in db.scalars(select(ServiceAgent).order_by(ServiceAgent.id)).all()]}


class CallIn(BaseModel):
    sku: str = Field(min_length=1, max_length=40)


@router.post("/service-agents/{agent_id}/calls")
def call_agent(agent_id: str, body: CallIn, key: str = Depends(idempotency_key),
               user: User = Depends(current_user), biz: Business = Depends(current_business)):
    return agent_calls.call_agent(SessionLocal, user, biz, agent_id, body.sku.upper(), key)


@router.get("/service-agents/calls/{call_id}")
def get_call(call_id: str, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    c = db.get(AgentCall, call_id)
    if not c or c.business_id != biz.id:
        raise ApiError(404, "not_found", "Call not found.")
    return agent_calls.call_out(c, db.get(ServiceAgent, c.agent_id).name)


@router.get("/products/{sku}/intelligence")
def product_intelligence(sku: str, days: int = Query(default=14, ge=7, le=60), biz: Business = Depends(current_business),
                         db: Session = Depends(get_db)):
    p = db.scalar(select(Product).where(Product.business_id == biz.id, Product.sku == sku.upper()))
    if not p:
        raise ApiError(404, "product_not_found", "Product not found.")
    m = get_mandate(db, biz.id)
    plan = replenishment.plan_product(db, p, m)
    f = intelligence.chart_forecast(db, p, days)
    f["reorderQty"] = plan["reorderQty"]  # one engine decides how much to reorder
    out = {"product": product_out(p, replenishment.stock_view(db, p) if p.kind == "bundle" else {k: plan[k] for k in replenishment.VIEW}),
           "forecast": f, "pricing": intelligence.price_suggestion(db, p, m, plan), "replenishment": plan}
    db.commit()
    return out
