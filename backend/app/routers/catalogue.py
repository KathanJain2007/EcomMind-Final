"""Catalogue details: GST and HSN, variants, bundles, images and stock locations."""
from __future__ import annotations

from typing import Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_business
from ..errors import ApiError
from ..models import Business, Product, StockLevel, StockLocation, StoredFile
from ..services import catalogue as svc
from ..services import files, replenishment, stock
from ..services.ledger import log_activity
from .store import product_out

router = APIRouter(prefix="/api", tags=["catalogue"])


def _product(db: Session, biz: Business, sku: str) -> Product:
    p = stock.find(db, biz.id, sku)
    if not p:
        raise ApiError(404, "product_not_found", f"{sku.upper()} isn't in your catalogue.")
    return p


@router.get("/files/{file_id}")
def get_file(file_id: str, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    f = files.get_owned(db, biz.id, file_id)
    # An id never gets new content, so the browser may keep it. Private: only this seller's browser.
    return Response(content=f.data, media_type=f.content_type, headers={
        "Cache-Control": "private, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(f.file_name)}"})


@router.put("/products/{sku}/image")
async def set_image(sku: str, file: UploadFile = File(...), biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    p = _product(db, biz, sku)
    f = files.save(db, biz.id, kind="product_image", ref=p.sku, file_name=file.filename or "image", data=await file.read(files.MAX_IMAGE + 1))
    db.execute(delete(StoredFile).where(StoredFile.business_id == biz.id, StoredFile.kind == "product_image", StoredFile.ref == p.sku,
                                        StoredFile.id != f.id))
    p.image_id = f.id
    db.commit()
    return product_out(p, replenishment.stock_view(db, p))


@router.delete("/products/{sku}/image")
def remove_image(sku: str, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    p = _product(db, biz, sku)
    db.execute(delete(StoredFile).where(StoredFile.business_id == biz.id, StoredFile.kind == "product_image", StoredFile.ref == p.sku))
    p.image_id = None
    db.commit()
    return product_out(p, replenishment.stock_view(db, p))


# --------------------------------------------------------------------------- bundles

class BundleItemIn(BaseModel):
    sku: str = Field(min_length=1, max_length=40)
    quantity: int = Field(ge=1, le=1000)


class BundleIn(BaseModel):
    sku: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
    name: str = Field(min_length=1, max_length=160)
    category: str = Field(min_length=1, max_length=80)
    price: int = Field(gt=0, le=10**12, description="paise")
    items: list[BundleItemIn] = Field(min_length=1, max_length=20)
    hsnCode: Optional[str] = None
    gstRate: Optional[float] = None


@router.get("/bundles")
def list_bundles(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    rows = db.scalars(select(Product).where(Product.business_id == biz.id, Product.kind == "bundle").order_by(Product.id)).all()
    views = replenishment.stock_views(db, biz.id, rows)
    return {"bundles": [{**product_out(p, views[p.sku]), "items": svc.items_out(db, p)} for p in rows]}


@router.post("/bundles", status_code=201)
def create_bundle(body: BundleIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    p = svc.create_bundle(db, biz.id, sku=body.sku.upper(), name=body.name.strip(), category=body.category.strip(), price=body.price,
                          items=[(i.sku.upper(), i.quantity) for i in body.items], hsn_code=body.hsnCode, gst_rate=body.gstRate)
    db.commit()
    return {**product_out(p, replenishment.stock_view(db, p)), "items": svc.items_out(db, p)}


class BundleItemsIn(BaseModel):
    items: list[BundleItemIn] = Field(min_length=1, max_length=20)


@router.put("/bundles/{sku}/items")
def change_bundle(sku: str, body: BundleItemsIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    p = _product(db, biz, sku)
    if p.kind != "bundle":
        raise ApiError(409, "not_a_bundle", f"{p.name} isn't a bundle.")
    svc.set_items(db, p, [(i.sku.upper(), i.quantity) for i in body.items])
    log_activity(db, biz.id, agent="Seller", action=f"Bundle contents changed: {p.name}", product=p.name, status="info",
                 detail=svc.describe(db, p))
    db.commit()
    return {**product_out(p, replenishment.stock_view(db, p)), "items": svc.items_out(db, p)}


# --------------------------------------------------------------------------- locations

class LocationIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["own", "fba", "flipkart"]


class TransferIn(BaseModel):
    sku: str = Field(min_length=1, max_length=40)
    quantity: int = Field(gt=0, le=1_000_000)
    fromLocationId: Optional[int] = None
    toLocationId: Optional[int] = None
    note: str = Field(default="", max_length=200)


@router.get("/stock-locations")
def list_locations(biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    return stock.by_location(db, biz.id)


@router.post("/stock-locations", status_code=201)
def add_location(body: LocationIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    name = body.name.strip()
    taken = db.scalar(select(StockLocation.id).where(StockLocation.business_id == biz.id, func.lower(StockLocation.name) == name.lower()))
    if not name or taken or name.lower() == stock.MAIN["name"].lower():
        raise ApiError(409, "name_taken", "You already have a location with this name.", field="name")
    loc = StockLocation(business_id=biz.id, name=name, kind=body.kind)
    db.add(loc)
    log_activity(db, biz.id, agent="Seller", action=f"Stock location added: {name}", status="info", detail=stock.KINDS[body.kind])
    db.commit()
    return stock.by_location(db, biz.id)


@router.delete("/stock-locations/{location_id}")
def remove_location(location_id: int, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    loc = stock.get_location(db, biz.id, location_id)
    units = int(db.scalar(select(func.coalesce(func.sum(StockLevel.quantity), 0)).where(StockLevel.location_id == location_id)) or 0)
    if units:
        raise ApiError(409, "location_not_empty", f"{loc.name} still holds {units} units. Move them to another location first.")
    db.execute(delete(StockLevel).where(StockLevel.location_id == location_id))
    db.delete(loc)
    log_activity(db, biz.id, agent="Seller", action=f"Stock location removed: {loc.name}", status="info")
    db.commit()
    return stock.by_location(db, biz.id)


@router.post("/stock-transfers", status_code=201)
def transfer(body: TransferIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    p = _product(db, biz, body.sku)
    stock.transfer(db, p, body.quantity, body.fromLocationId, body.toLocationId, body.note.strip())
    db.commit()
    return stock.by_location(db, biz.id)
