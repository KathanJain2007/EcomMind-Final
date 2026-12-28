"""Stock: where units are, and every way they move.

``products.stock`` is the total. Other locations keep their own count in ``stock_levels``; whatever isn't
there is in the main warehouse, so the total always equals the sum of its parts.

* Units in Amazon's warehouse (FBA) sell on Amazon only, and units in Flipkart's on Flipkart only.
  Main and other own warehouses serve every channel.
* An order is served from the marketplace's own warehouse first, then main, then other own warehouses.
* Units are taken with conditional UPDATEs, so two channels can never sell the same last unit.
* A bundle has no stock of its own. Its stock and cost are recalculated from its components after every
  change to them, and selling one takes the components.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable, Optional

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..models import BundleItem, Product, StockLevel, StockLocation, StockMovement
from . import push_queue

MAIN = {"id": None, "name": "Main warehouse", "kind": "main"}
KINDS = {"own": "Own warehouse", "fba": "Amazon warehouse (FBA)", "flipkart": "Flipkart warehouse"}
ONLY_FOR = {"fba": "amazon", "flipkart": "flipkart"}  # marketplace warehouses serve one channel


def find(db: Session, business_id: int, sku: str) -> Optional[Product]:
    return db.scalar(select(Product).where(Product.business_id == business_id, Product.sku == sku.upper()))


def locations(db: Session, business_id: int) -> list[StockLocation]:
    return list(db.scalars(select(StockLocation).where(StockLocation.business_id == business_id).order_by(StockLocation.id)).all())


def get_location(db: Session, business_id: int, location_id: Optional[int]) -> Optional[StockLocation]:
    if location_id is None:
        return None
    loc = db.get(StockLocation, location_id)
    if not loc or loc.business_id != business_id:
        raise ApiError(404, "location_not_found", "That stock location doesn't exist.", field="locationId")
    return loc


def levels(db: Session, business_id: int) -> dict[str, dict[int, int]]:
    """SKU -> location -> units, for every location except the main warehouse."""
    out: dict[str, dict[int, int]] = defaultdict(dict)
    for sku, loc, q in db.execute(select(StockLevel.sku, StockLevel.location_id, StockLevel.quantity).where(
            StockLevel.business_id == business_id)).all():
        out[sku][loc] = int(q)
    return out


def _elsewhere(p: Product):
    """SQL: units of this product outside the main warehouse."""
    return select(func.coalesce(func.sum(StockLevel.quantity), 0)).where(
        StockLevel.business_id == p.business_id, StockLevel.sku == p.sku).scalar_subquery()


def in_location(db: Session, p: Product, location_id: Optional[int]) -> int:
    if location_id is None:
        return p.stock - int(db.scalar(select(_elsewhere(p))) or 0)
    return int(db.scalar(select(StockLevel.quantity).where(StockLevel.location_id == location_id, StockLevel.sku == p.sku)) or 0)


def _serving(locs: list[StockLocation], channel: Optional[str]) -> list[Optional[int]]:
    """Locations that can serve a channel, in the order they are used (None = the main warehouse)."""
    own = [l.id for l in locs if l.kind == "own"]
    theirs = [l.id for l in locs if channel and ONLY_FOR.get(l.kind) == channel]
    return [*theirs, None, *own]


class Availability:
    """Units each channel can sell, for many products with one read of the locations."""

    def __init__(self, db: Session, business_id: int):
        self.locs = locations(db, business_id)
        self.levels = levels(db, business_id) if self.locs else {}
        self.stock = dict(db.execute(select(Product.sku, Product.stock).where(Product.business_id == business_id)).all())
        self.bundles: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for b, c, q in db.execute(select(BundleItem.bundle_sku, BundleItem.component_sku, BundleItem.quantity).where(
                BundleItem.business_id == business_id)).all():
            self.bundles[b].append((c, q))

    def on(self, sku: str, channel: Optional[str]) -> int:
        if sku in self.bundles:
            return min(self.on(c, channel) // q for c, q in self.bundles[sku])
        blocked = sum(self.levels.get(sku, {}).get(l.id, 0) for l in self.locs if l.kind in ONLY_FOR and ONLY_FOR[l.kind] != channel)
        return max(0, self.stock.get(sku, 0) - blocked)


def components(db: Session, business_id: int, bundle_sku: str) -> list[tuple[Product, int]]:
    rows = db.execute(select(Product, BundleItem.quantity).join(
        BundleItem, (BundleItem.business_id == Product.business_id) & (BundleItem.component_sku == Product.sku)).where(
        BundleItem.business_id == business_id, BundleItem.bundle_sku == bundle_sku).order_by(BundleItem.id)).all()
    return [(p, int(q)) for p, q in rows]


def refresh_bundles(db: Session, business_id: int, component_sku: Optional[str] = None) -> None:
    """Recalculate stock and cost of the bundles that use a component (or of every bundle)."""
    db.flush()
    stmt = select(BundleItem.bundle_sku).where(BundleItem.business_id == business_id).distinct()
    if component_sku:
        stmt = stmt.where(BundleItem.component_sku == component_sku)
    for sku in db.scalars(stmt).all():
        bundle = find(db, business_id, sku)
        parts = components(db, business_id, sku)
        if bundle and parts:
            bundle.stock = min(max(0, c.stock) // q for c, q in parts)
            push_queue.changed(db, business_id, sku, "stock")  # also when only the place of the parts changed
            bundle.cost = sum(c.cost * q for c, q in parts)
    db.flush()


def record(db: Session, p: Product, delta: int, kind: str, reason: str, *, channel: Optional[str] = None, ref: Optional[str] = None,
           location_id: Optional[int] = None) -> StockMovement:
    m = StockMovement(business_id=p.business_id, sku=p.sku, delta=delta, resulting_stock=p.stock, kind=kind, channel=channel,
                      reason=reason[:300], ref=ref, location_id=location_id)
    db.add(m)
    push_queue.changed(db, p.business_id, p.sku, "stock")
    return m


def _add(db: Session, p: Product, location_id: Optional[int], delta: int) -> bool:
    """Change one location's units. False (and no change) when it holds fewer than are being taken."""
    db.flush()
    if location_id is not None:
        level = [StockLevel.location_id == location_id, StockLevel.sku == p.sku]
        if delta < 0:
            if db.execute(update(StockLevel).where(*level, StockLevel.quantity >= -delta).values(quantity=StockLevel.quantity + delta)).rowcount != 1:
                return False
        elif db.execute(update(StockLevel).where(*level).values(quantity=StockLevel.quantity + delta)).rowcount != 1:
            db.add(StockLevel(business_id=p.business_id, location_id=location_id, sku=p.sku, quantity=delta))
            db.flush()
        db.execute(update(Product).where(Product.id == p.id).values(stock=Product.stock + delta))
    elif delta < 0:
        if db.execute(update(Product).where(Product.id == p.id, Product.stock - _elsewhere(p) >= -delta).values(stock=Product.stock + delta),
                      execution_options={"synchronize_session": False}).rowcount != 1:
            return False
    else:
        db.execute(update(Product).where(Product.id == p.id).values(stock=Product.stock + delta))
    db.refresh(p)
    return True


def _simple(p: Product) -> None:
    if p.kind == "bundle":
        raise ApiError(409, "bundle_stock", f"{p.name} is a bundle: its stock comes from its components. Change their stock instead.",
                       details={"sku": p.sku})


def adjust(db: Session, p: Product, delta: int, kind: str, reason: str, *, channel: Optional[str] = None, ref: Optional[str] = None,
           location_id: Optional[int] = None) -> None:
    """Add or remove units in one location; refuses to go below zero."""
    _simple(p)
    loc = get_location(db, p.business_id, location_id)
    if not _add(db, p, location_id, delta):
        db.refresh(p)
        have = in_location(db, p, location_id)
        where = f" in {loc.name}" if loc else " in the main warehouse" if have != p.stock else ""
        raise ApiError(409, "insufficient_stock", f"Only {have} units of {p.name} are in stock{where}.",
                       details={"sku": p.sku, "available": have})
    record(db, p, delta, kind, reason, channel=channel, ref=ref, location_id=location_id)
    refresh_bundles(db, p.business_id, p.sku)


def set_total(db: Session, p: Product, count: int, kind: str, reason: str) -> bool:
    """A stock count for the whole product. The main warehouse takes the difference; a count below what
    other locations hold can't be right, so it is refused."""
    delta = count - p.stock
    if not delta:
        return False
    elsewhere = p.stock - in_location(db, p, None)
    if count < elsewhere:
        raise ApiError(409, "below_other_locations", f"{elsewhere} units of {p.name} are recorded in other locations, so the total can't be {count}. "
                                                     "Adjust those locations first.")
    adjust(db, p, delta, kind, reason)
    return True


def take(db: Session, p: Product, quantity: int, channel: str, reason: str, ref: str, *, own_only: bool = False) -> list[dict]:
    """Take units for an order on a channel; returns where they came from so they can go back there.
    ``own_only``: the seller ships it, so units in the marketplace's warehouse can't serve it."""
    serves = None if own_only else channel
    locs = locations(db, p.business_id)
    parts = components(db, p.business_id, p.sku) if p.kind == "bundle" else [(p, 1)]
    taken = []
    for item, per in parts:
        left = quantity * per
        for loc in _serving(locs, serves) if locs else [None]:
            n = min(left, in_location(db, item, loc)) if locs else left
            if n > 0 and _add(db, item, loc, -n):
                record(db, item, -n, "sale", reason if item is p else f"{reason} (in {p.name})", channel=channel, ref=ref, location_id=loc)
                taken.append({"sku": item.sku, "locationId": loc, "quantity": n})
                left -= n
            if not left:
                break
        if left:
            db.refresh(item)
            have = Availability(db, p.business_id).on(p.sku, serves) if locs or p.kind == "bundle" else item.stock
            held = " Units in another marketplace's warehouse can't be sold here." if item.stock >= quantity * per else ""
            raise ApiError(409, "insufficient_stock", f"Only {have} units of {p.name} are in stock.{held}" if p.kind != "bundle" or have
                           else f"{p.name} can't be made up: there isn't enough {item.name}.", details={"sku": p.sku, "available": have})
        refresh_bundles(db, p.business_id, item.sku)
    return taken


def split(taken: list[dict], units: int, of: int) -> tuple[list[dict], list[dict]]:
    """Divide what an order took: the share of ``units`` out of ``of`` sold, and what stays with the order."""
    left: dict[str, int] = defaultdict(int)
    for t in taken:
        left[t["sku"]] += t["quantity"]
    left = {sku: n * units // of for sku, n in left.items()}
    share, rest = [], []
    for t in reversed(taken):  # the last place used gets its units back first
        n = min(t["quantity"], left[t["sku"]])
        left[t["sku"]] -= n
        if n:
            share.append({**t, "quantity": n})
        if t["quantity"] > n:
            rest.insert(0, {**t, "quantity": t["quantity"] - n})
    return share, rest


def put_back(db: Session, business_id: int, taken: Iterable[dict], kind: str, reason: str, *, channel: str, ref: str) -> None:
    """Return an order's units to where they were taken from (the main warehouse if that location is gone)."""
    known = {l.id for l in locations(db, business_id)}
    for t in taken:
        item = find(db, business_id, t["sku"])
        if item and item.kind != "bundle":
            adjust(db, item, t["quantity"], kind, reason, channel=channel, ref=ref,
                   location_id=t["locationId"] if t["locationId"] in known else None)


def transfer(db: Session, p: Product, quantity: int, source: Optional[int], target: Optional[int], note: str) -> None:
    _simple(p)
    if source == target:
        raise ApiError(422, "same_location", "Choose two different locations.", field="toLocationId")
    a, b = get_location(db, p.business_id, source), get_location(db, p.business_id, target)
    names = (a.name if a else MAIN["name"], b.name if b else MAIN["name"])
    if not _add(db, p, source, -quantity):
        raise ApiError(409, "insufficient_stock", f"{names[0]} holds only {in_location(db, p, source)} units of {p.name}.", field="quantity")
    reason = f"Moved {names[0]} → {names[1]}" + (f" · {note}" if note else "")
    record(db, p, -quantity, "transfer", reason, location_id=source)
    _add(db, p, target, quantity)
    record(db, p, quantity, "transfer", reason, location_id=target)


def by_location(db: Session, business_id: int) -> dict:
    """Every location with its units, and every product's split."""
    locs, lv = locations(db, business_id), levels(db, business_id)
    products = db.scalars(select(Product).where(Product.business_id == business_id, Product.kind != "bundle").order_by(Product.id)).all()
    rows = []
    for p in products:
        at = lv.get(p.sku, {})
        rows.append({"sku": p.sku, "name": p.name, "icon": p.icon, "total": p.stock,
                     "byLocation": [{"locationId": None, "quantity": p.stock - sum(at.values())}]
                     + [{"locationId": l.id, "quantity": at.get(l.id, 0)} for l in locs]})
    places = [{**MAIN, "kindLabel": "Your warehouse", "servesOnly": None}] + [
        {"id": l.id, "name": l.name, "kind": l.kind, "kindLabel": KINDS[l.kind], "servesOnly": ONLY_FOR.get(l.kind)} for l in locs]
    for i, place in enumerate(places):
        place["units"] = sum(r["byLocation"][i]["quantity"] for r in rows)
    return {"locations": places, "products": rows,
            "rule": "Units in Amazon's or Flipkart's warehouse sell only there. Orders use the marketplace's own warehouse first, then your "
                    "main warehouse, then your other warehouses."}
