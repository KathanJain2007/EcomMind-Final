"""Catalogue rules: GST rates and HSN codes, variant groups and bundles."""
from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..models import BundleItem, Product
from . import stock
from .ledger import log_activity

GST_RATES = (0, 0.25, 1.5, 3, 5, 12, 18, 28, 40)  # 12 and 28 are kept for stock and sales from before the Sept 2025 change
HSN_RE = re.compile(r"^(\d{4}|\d{6}|\d{8})$")


def check_hsn(value: Optional[str]) -> Optional[str]:
    v = re.sub(r"[\s.]", "", value or "")
    if v and not HSN_RE.match(v):
        raise ApiError(422, "invalid_hsn", "An HSN code has 4, 6 or 8 digits.", field="hsnCode")
    return v or None


def check_gst(value: float) -> float:
    if value not in GST_RATES:
        raise ApiError(422, "invalid_gst_rate", f"Choose one of the GST rates: {', '.join(f'{r:g}%' for r in GST_RATES)}.", field="gstRate")
    return float(value)


def check_options(options: Optional[dict]) -> Optional[dict]:
    """How a variant differs, e.g. {"Size": "L", "Colour": "Black"}: up to three."""
    out = {str(k).strip()[:30]: str(v).strip()[:40] for k, v in (options or {}).items() if str(k).strip() and str(v).strip()}
    if len(out) > 3:
        raise ApiError(422, "too_many_options", "A variant can have up to three options, such as size, colour and material.", field="variantOptions")
    return out or None


def set_variant(db: Session, p: Product, group: Optional[str], options: Optional[dict]) -> None:
    group = (group or "").strip()[:80] or None
    options = check_options(options) if group else None
    if group:
        if not options:
            raise ApiError(422, "options_required", "Say how this variant differs, for example Size: L.", field="variantOptions")
        for other in db.scalars(select(Product).where(Product.business_id == p.business_id, Product.sku != p.sku,
                                                      func.lower(Product.variant_group) == group.lower())).all():
            group = other.variant_group  # keep one spelling
            if {k.lower(): v.lower() for k, v in (other.variant_options or {}).items()} == {k.lower(): v.lower() for k, v in options.items()}:
                raise ApiError(409, "variant_exists", f"{other.sku} already has these options in “{group}”.", field="variantOptions")
    p.variant_group, p.variant_options = group, options


def _check_items(db: Session, business_id: int, bundle_sku: str, items: list[tuple[str, int]]) -> list[tuple[Product, int]]:
    if len({s for s, _ in items}) != len(items):
        raise ApiError(422, "duplicate_component", "Each product can be in the bundle once: raise its quantity instead.", field="items")
    if len(items) == 1 and items[0][1] == 1:
        raise ApiError(422, "bundle_too_small", "A bundle needs at least two units.", field="items")
    out = []
    for sku, qty in items:
        p = stock.find(db, business_id, sku)
        if not p or sku == bundle_sku:
            raise ApiError(422, "unknown_component", f"{sku} isn't in your catalogue.", field="items")
        if p.kind == "bundle":
            raise ApiError(422, "nested_bundle", f"{p.name} is a bundle itself. Add its products instead.", field="items")
        out.append((p, qty))
    return out


def set_items(db: Session, bundle: Product, items: list[tuple[str, int]], kind: str = "bundle") -> None:
    parts = _check_items(db, bundle.business_id, bundle.sku, items)
    cost = sum(p.cost * q for p, q in parts)
    if cost >= bundle.price:
        raise ApiError(422, "invalid_cost", f"These products cost ₹{cost / 100:,.2f}, which isn't below the bundle's price.", field="items")
    db.execute(delete(BundleItem).where(BundleItem.business_id == bundle.business_id, BundleItem.bundle_sku == bundle.sku))
    for p, q in parts:
        db.add(BundleItem(business_id=bundle.business_id, bundle_sku=bundle.sku, component_sku=p.sku, quantity=q))
    before = bundle.stock
    stock.refresh_bundles(db, bundle.business_id, parts[0][0].sku)
    if bundle.stock != before or kind == "opening":
        stock.record(db, bundle, bundle.stock - before, kind, "Worked out from its components")


def create_bundle(db: Session, business_id: int, *, sku: str, name: str, category: str, price: int, items: list[tuple[str, int]],
                  hsn_code: Optional[str], gst_rate: Optional[float]) -> Product:
    if db.scalar(select(Product.id).where(Product.business_id == business_id, func.upper(Product.sku) == sku)):
        raise ApiError(409, "sku_taken", "A product with this SKU already exists.", field="sku")
    parts = _check_items(db, business_id, sku, items)
    # Without a rate of its own, a bundle takes its components' highest rate (mixed supply under GST law).
    rate = check_gst(gst_rate) if gst_rate is not None else max(p.gst_rate for p, _ in parts)
    p = Product(business_id=business_id, sku=sku, name=name, category=category, price=price, cost=0, stock=0, avg_daily_sales=0.0,
                return_rate=max(c.return_rate or 0.0 for c, _ in parts), icon="package", kind="bundle", hsn_code=check_hsn(hsn_code), gst_rate=rate)
    db.add(p)
    db.flush()
    set_items(db, p, items, "opening")
    log_activity(db, business_id, agent="Seller", action=f"Bundle created: {name}", product=name, status="success", detail=describe(db, p))
    return p


def items_out(db: Session, bundle: Product) -> list[dict]:
    return [{"sku": c.sku, "name": c.name, "icon": c.icon, "quantity": q, "stock": c.stock, "cost": c.cost, "makes": max(0, c.stock) // q}
            for c, q in stock.components(db, bundle.business_id, bundle.sku)]


def describe(db: Session, bundle: Product) -> str:
    return " + ".join(f"{q} × {c.name}" for c, q in stock.components(db, bundle.business_id, bundle.sku))[:500]


def in_bundles(db: Session, business_id: int, sku: str) -> list[str]:
    return list(db.scalars(select(BundleItem.bundle_sku).where(BundleItem.business_id == business_id, BundleItem.component_sku == sku)).all())
