"""Taking in orders from a connected channel.

``take_in`` gets whole orders as they stand on the channel now, and brings EcomMind in line with them. Getting the
same order again, or an older copy of it, changes nothing.

* An order placed before the store was connected is recorded but never changes stock: the seller's own count
  already includes it. The same goes for one the marketplace ships from its own warehouse.
* An order that is already here, from a file or recorded by hand, is matched by its number and not added twice.
* EcomMind can't refuse an order the channel has accepted. When no unit is left it is recorded without taking
  stock, marked "oversold", and the seller is told what to do.
* A line for something that isn't linked to a product is held until the seller links it.

One row here is one product in an order, so an order with several products becomes several rows.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import datetime, timezone
from typing import Iterable, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..integrations import channels, marketplaces as mk
from ..integrations.channels.base import Item, Line, Order, Return
from ..models import ChannelConnection, ChannelItem, HeldOrder, MarketplaceListing, MarketplaceOrder, Product, utcnow
from ..security import new_id
from . import cod, import_orders, orders, shipping, stock, unit_economics as ue, whatsapp
from .ledger import IST, log_activity

RANK = {"confirmed": 0, "dispatched": 1, "delivered": 2}
STAMP = {"dispatched": "dispatched_at", "delivered": "delivered_at", "cancelled": "cancelled_at", "returned": "returned_at", "rto": "rto_at"}
OVERSOLD = "oversold"


def _key(c: ChannelConnection, outside_id: str, sku: str) -> str:
    return "live:" + hashlib.sha256(f"{c.channel}|{c.shop_id}|{outside_id}|{sku}".encode()).hexdigest()[:60]


class Intake:
    def __init__(self, db: Session, c: ChannelConnection):
        self.db, self.c, self.bid = db, c, c.business_id
        self.name = mk.CHANNELS[c.channel].name
        adapter = channels.get(c.channel)
        self.gives_place = adapter is None or adapter.gives_place
        self.fees = ue.channels(db, self.bid)[c.channel]
        self.counts: dict[str, int] = defaultdict(int)
        self.items = {i.item_id: i for i in db.scalars(select(ChannelItem).where(ChannelItem.connection_id == c.id))}

    # -------------------------------------------------------------- orders

    def take_in(self, batch: Iterable[Order]) -> dict[str, int]:
        batch = list(batch)
        db = self.db
        sold_as = {(r.outside_id, item_id): r.sku for r in db.scalars(select(MarketplaceOrder).where(
            MarketplaceOrder.business_id == self.bid, MarketplaceOrder.channel == self.c.channel,
            MarketplaceOrder.outside_id.in_({o.outside_id for o in batch}))) for item_id in r.outside_items or []}
        self._meet(l for o in batch for l in o.lines)
        skus = {i.sku for i in self.items.values() if i.sku} | set(sold_as.values())
        before = import_orders._order_sums(db, self.bid, skus)
        for o in batch:
            by_sku: dict[str, list[Line]] = defaultdict(list)
            for line in o.lines:
                item = self.items.get(line.item_id)
                if (o.outside_id, line.item_id) in sold_as:  # already here: it stays with the product it was sold as
                    by_sku[sold_as[o.outside_id, line.item_id]].append(line)
                elif item is not None and item.ignored:
                    continue
                elif item is None or not item.sku:
                    self._hold(o, line)
                else:
                    by_sku[item.sku].append(line)
            for sku, lines in by_sku.items():
                p = stock.find(db, self.bid, sku)
                if p:
                    self._one(o, p, lines)
            db.flush()
        import_orders.sync_sales(db, self.bid, before, import_orders._order_sums(db, self.bid, skus))
        return self.counts

    def _meet(self, lines: Iterable[Line]) -> None:
        """Something was sold that wasn't there at the last look at the listings. Note it, so it can be linked."""
        from . import connections  # which uses this module
        new = {l.item_id: Item(l.item_id, l.sku, l.title, None, None) for l in lines if l.item_id not in self.items}
        if new:
            connections.absorb(self.db, self.c, new.values())
            self.items = {i.item_id: i for i in self.db.scalars(select(ChannelItem).where(ChannelItem.connection_id == self.c.id))}

    def _hold(self, o: Order, line: Line) -> None:
        """Keep the line for later. Every copy of the order replaces the one before it."""
        same = [x for x in o.lines if x.item_id == line.item_id]
        if same[0] is not line:
            return
        data = Order(**{**o.__dict__, "lines": same}).as_json()
        held = self.db.scalar(select(HeldOrder).where(HeldOrder.connection_id == self.c.id, HeldOrder.outside_id == o.outside_id,
                                                      HeldOrder.item_id == line.item_id))
        if held:
            if Order.from_json(held.data).updated_at <= o.updated_at:
                held.data = data
            return
        self.db.add(HeldOrder(business_id=self.bid, connection_id=self.c.id, channel=self.c.channel, outside_id=o.outside_id, order_ref=o.ref[:80],
                              item_id=line.item_id, title=(line.title or line.sku)[:200], data=data, placed_at=o.placed_at))
        self.counts["held"] += 1

    def _find(self, o: Order, sku: str) -> Optional[MarketplaceOrder]:
        mine = [MarketplaceOrder.business_id == self.bid, MarketplaceOrder.channel == self.c.channel, MarketplaceOrder.sku == sku]
        return self.db.scalar(select(MarketplaceOrder).where(*mine, MarketplaceOrder.idempotency_key == _key(self.c, o.outside_id, sku))) or \
            self.db.scalar(select(MarketplaceOrder).where(*mine, MarketplaceOrder.outside_id.is_(None),
                                                          func.upper(MarketplaceOrder.external_order_id) == o.ref.strip().upper()).limit(1))

    def _one(self, o: Order, p: Product, lines: list[Line]) -> None:
        total = lambda f: sum(getattr(l, f) for l in lines)  # noqa: E731
        units, amount = max(0, total("quantity") - total("cancelled")), total("amount")
        if o.status == "cancelled":
            units = 0
        row = self._find(o, p.sku)
        new = row is None
        if new:
            if units <= 0:
                return  # cancelled before EcomMind ever saw it: nothing was sold and no stock was taken
            row = self._add(o, p, units, amount)
        elif row.outside_updated_at and o.updated_at < row.outside_updated_at:
            self.counts["unchanged"] += 1
            return
        elif row.outside_id is None:
            self._adopt(row, o)
        was = (row.status, row.quantity, row.gross_amount, row.returned_units, row.refunded_amount, row.issue)
        returned = min(units, total("returned"))
        restocked = min(returned, total("restocked"))
        if o.status in ("returned", "rto") and not returned:
            returned = restocked = units
        if units:
            self._resize(row, units, amount)
        # Units the order should hold: what was sold, less what is back on the shelf, plus what was cancelled but lost.
        shelf = max(restocked, (row.outside_returns or {}).get("restocked", 0))
        self._settle(row, p, max(0, units - shelf) + total("lost"), units, o)
        if new:
            self._announce(row, p, o)
        if not units:
            self._cancel(row, lost=total("lost"))
        else:
            self._forward(row, o.status, o.updated_at)
            if returned:
                self._returned(row, returned, "rto" if o.status == "rto" else "returned", o.updated_at)
        row.refunded_amount = total("refunded") or row.refunded_amount
        row.outside_updated_at = o.updated_at
        row.outside_items = sorted({l.item_id for l in lines} | set(row.outside_items or []))
        row.payment_method = row.payment_method or o.payment
        if not new and was != (row.status, row.quantity, row.gross_amount, row.returned_units, row.refunded_amount, row.issue):
            self.counts["updated"] += 1

    def _add(self, o: Order, p: Product, units: int, amount: int) -> MarketplaceOrder:
        db, c = self.db, self.c
        listing = db.scalar(select(MarketplaceListing).where(MarketplaceListing.business_id == self.bid, MarketplaceListing.channel == c.channel,
                                                             MarketplaceListing.sku == p.sku))
        fees = ue.for_listing(self.fees, listing.commission_pct if listing else None)
        row = MarketplaceOrder(
            id=new_id("ORD"), business_id=self.bid, channel=c.channel, listing_id=listing.id if listing else "", sku=p.sku, product_name=p.name,
            **orders.order_money(p, fees, round(amount / units), units, gross=amount), status="confirmed",
            sale_day=o.placed_at.astimezone(IST).date(), customer_city=o.city, customer_state=o.state, customer_pincode=o.pincode,
            external_order_id=o.ref[:80], idempotency_key=_key(c, o.outside_id, p.sku), created_at=o.placed_at, payment_method=o.payment,
            origin="import" if o.placed_at < c.connected_at else "live", outside_id=o.outside_id,
            fulfilled_by="channel" if o.fulfilled_by == "channel" else None, stock_taken=[], stock_units=0)
        db.add(row)
        db.flush()
        self.counts["created"] += 1
        if o.pincode:
            orders._return_stat(db, self.bid, o.pincode, o.city, p.sku, 1, 0)
        return row

    def _adopt(self, row: MarketplaceOrder, o: Order) -> None:
        """An order that is already here from a file, or that the seller recorded by hand, turns out to be this one."""
        row.outside_id = o.outside_id
        row.fulfilled_by = "channel" if o.fulfilled_by == "channel" else None
        row.idempotency_key = _key(self.c, o.outside_id, row.sku)
        self.counts["matched"] += 1
        if row.origin == "import":
            if o.placed_at >= self.c.connected_at:  # a file never takes stock, so _settle takes it now
                row.origin, row.stock_taken, row.stock_units = "live", [], 0
        else:
            if row.stock_taken is None:
                row.stock_taken = [{"sku": row.sku, "locationId": None, "quantity": row.quantity}]
            row.stock_units = row.quantity if row.status in RANK else 0
            row.origin = "live"

    def _resize(self, row: MarketplaceOrder, units: int, amount: int) -> None:
        """The order was edited, or part of it cancelled."""
        if row.status not in RANK or (units == row.quantity and amount == row.gross_amount):
            return
        p = stock.find(self.db, self.bid, row.sku)
        fees = ue.for_listing(self.fees, self.db.scalar(select(MarketplaceListing.commission_pct).where(MarketplaceListing.id == row.listing_id)))
        cost = row.unit_cost  # keep the cost from the day it was sold
        orders.set_money(row, orders.order_money(p, fees, round(amount / units), units, gross=amount))
        row.net_profit += (row.unit_cost - cost) * units
        row.unit_cost = cost

    def _settle(self, row: MarketplaceOrder, p: Product, target: int, units: int, o: Order) -> None:
        """Bring the stock this order holds to ``target`` units, whatever it holds now."""
        if row.origin != "live" or row.fulfilled_by == "channel" or row.status not in RANK:
            return
        have = row.stock_units or 0
        if have > target:
            share, row.stock_taken = stock.split(row.stock_taken or [], have - target, have)
            kind = "cancellation" if not units or o.status == "cancelled" or row.quantity <= target else "rto" if o.status == "rto" else "return"
            stock.put_back(self.db, self.bid, share, kind, f"{have - target} back from {self.name} order {row.external_order_id}",
                           channel=row.channel, ref=row.id)
            row.stock_units, row.issue = target, None
        elif have < target and units:
            try:
                with self.db.begin_nested():
                    got = stock.take(self.db, p, target - have, self.c.channel, f"{self.name} order {row.external_order_id}", row.id, own_only=True)
            except ApiError as e:
                if e.code != "insufficient_stock":
                    raise
                self.db.refresh(p)
                if not row.issue:
                    self.counts["oversold"] += 1
                row.issue = OVERSOLD
                return
            row.stock_taken, row.stock_units, row.issue = [*(row.stock_taken or []), *got], target, None
        else:
            row.issue = None

    def _announce(self, row: MarketplaceOrder, p: Product, o: Order) -> None:
        if row.origin != "live":
            return
        what = f"Order {o.ref}: {row.quantity} × {p.name}"
        if row.issue:
            have = stock.Availability(self.db, self.bid).on(p.sku, None)
            detail = (f"Sold on {self.name}, but only {have} of {row.quantity} were left, so no stock was taken. Restock {p.name} and choose "
                      f"“Take from stock” on the order, or cancel it on {self.name} so the customer hears early.")
            what = f"Oversold: {what}"
        elif row.fulfilled_by:
            detail = f"{orders.inr(row.gross_amount)} · shipped from {self.name}'s warehouse, so your own stock didn't change"
        else:
            detail = f"{orders.inr(row.gross_amount)} · est. net {orders.inr(row.net_profit)} after fees · stock now {p.stock}"
        log_activity(self.db, self.bid, agent=f"{self.name} order", action=what[:200], product=p.name, amount=row.gross_amount,
                     status="warning" if row.issue else "success", ref=row.id, detail=detail)
        if o.status != "confirmed" or row.fulfilled_by or not self.gives_place:
            return
        risk = cod.assess(self.db, p, pincode=row.customer_pincode, payment=row.payment_method, quantity=row.quantity, gross=row.gross_amount)
        row.risk_score, row.risk_reasons = risk["score"], risk["reasons"]
        if risk["confirm"] or risk["blocked"]:
            row.confirmation = "needed"
            whatsapp.expect(self.db, row)
            log_activity(self.db, self.bid, agent="EcomMind", action=f"Confirm COD order {row.external_order_id} before dispatch", product=p.name,
                         status="warning", ref=row.id, detail=risk["confirmReason"] or
                         f"Your rule for pincodes starting {risk['rule']['prefix']} allows prepaid orders only, but {self.name} has already accepted "
                         f"this one. Confirm it with the customer, or cancel it on {self.name}.")

    def _forward(self, row: MarketplaceOrder, status: str, at: datetime) -> None:
        if status in RANK and row.status in RANK and RANK[status] > RANK[row.status]:
            row.status = status
            setattr(row, STAMP[status], at)
            whatsapp.settled(self.db, row)
            if status == "delivered":
                cod.close_issues(self.db, row, "delivered")

    def _cancel(self, row: MarketplaceOrder, lost: int) -> None:
        if row.status not in RANK:
            return
        row.issue, row.status, row.cancelled_at = None, "cancelled", utcnow()
        cod.close_issues(self.db, row, "cancelled")
        whatsapp.settled(self.db, row)
        shipping.settled(self.db, row)
        if row.customer_pincode:
            orders._return_stat(self.db, self.bid, row.customer_pincode, row.customer_city, row.sku, -1, 0)
        if row.origin == "live":
            log_activity(self.db, self.bid, agent=f"{self.name} order", action=f"Order {row.external_order_id} cancelled", product=row.product_name,
                         status="warning", ref=row.id, detail=f"{row.quantity} × {row.product_name}" + (
                             "" if row.fulfilled_by else f" · {self.name} says {lost} didn't go back into stock" if lost else " · stock restored"))

    def _returned(self, row: MarketplaceOrder, units: int, kind: str, at: datetime) -> None:
        """``units`` is the total so far, so the same return reported twice adds nothing."""
        done = row.returned_units or 0
        if row.status not in RANK or units <= done:
            return
        row.returned_units = units
        if row.customer_pincode and not done:
            orders._return_stat(self.db, self.bid, row.customer_pincode, row.customer_city, row.sku, 0, 1)
        if units >= row.quantity:
            row.status, row.issue = kind, None
            setattr(row, STAMP[kind], at)
            cod.close_issues(self.db, row, kind)
        if row.origin == "live":
            log_activity(self.db, self.bid, agent=f"{self.name} order", action=f"{units} of {row.quantity} back from order {row.external_order_id}",
                         product=row.product_name, status="warning", ref=row.id,
                         detail=f"Handled by {self.name}'s warehouse" if row.fulfilled_by else
                         f"{row.quantity - (row.stock_units or 0)} back in stock so far")
        self.counts["returned"] += 1

    # -------------------------------------------------------------- returns

    def take_returns(self, batch: Iterable[Return]) -> dict[str, int]:
        """Returns reported apart from the order. One that names an order or item that isn't here is left out."""
        for r in batch:
            item = self.items.get(r.item_id)
            q = select(MarketplaceOrder).where(MarketplaceOrder.business_id == self.bid, MarketplaceOrder.channel == self.c.channel,
                                               MarketplaceOrder.outside_id == r.outside_id)
            row = self.db.scalar(q.where(MarketplaceOrder.sku == item.sku)) if item is not None and item.sku else None
            if row is None:
                self.counts["returns_unknown"] += 1
                continue
            if row.status not in RANK or r.units <= 0:
                continue
            # Each return is kept by its own id, so reading it again replaces it instead of adding to it.
            seen = {**(row.outside_returns or {}).get("by", {}), r.line_id or r.item_id: [r.units, r.restocked, r.refunded]}
            units, restocked, refunded = (min(row.quantity, sum(v[i] for v in seen.values())) if i < 2 else sum(v[i] for v in seen.values())
                                          for i in range(3))
            row.outside_returns = {"by": seen, "restocked": restocked}
            row.refunded_amount = refunded or row.refunded_amount
            p = stock.find(self.db, self.bid, row.sku)
            if p:
                now = Order(row.outside_id or "", row.external_order_id or "", row.created_at, r.at or utcnow(), r.kind, [])
                self._settle(row, p, row.quantity - restocked, row.quantity, now)
            self._returned(row, units, r.kind, r.at or datetime.now(timezone.utc))
            self.db.flush()
        return self.counts


def release_held(db: Session, c: ChannelConnection, item: ChannelItem) -> dict[str, int]:
    """The seller linked an item: take in the orders that were waiting for it."""
    waiting = db.scalars(select(HeldOrder).where(HeldOrder.connection_id == c.id, HeldOrder.item_id == item.item_id)
                         .order_by(HeldOrder.placed_at)).all()
    batch = [Order.from_json(h.data) for h in waiting]
    for h in waiting:
        db.delete(h)
    db.flush()
    return Intake(db, c).take_in(batch) if batch and not item.ignored else {}


def take_now(db: Session, o: MarketplaceOrder) -> None:
    """The seller has units again for an order that was oversold."""
    if o.issue != OVERSOLD or o.status not in RANK:
        raise ApiError(409, "nothing_to_take", "This order isn't waiting for stock.")
    p = stock.find(db, o.business_id, o.sku)
    if not p:
        raise ApiError(404, "product_not_found", "That product no longer exists.")
    missing = o.quantity - ((o.outside_returns or {}).get("restocked", 0)) - (o.stock_units or 0)
    got = stock.take(db, p, missing, o.channel, f"{mk.CHANNELS[o.channel].name} order {o.external_order_id or o.id}", o.id, own_only=True)
    o.stock_taken, o.stock_units, o.issue = [*(o.stock_taken or []), *got], (o.stock_units or 0) + missing, None
    log_activity(db, o.business_id, agent="Seller", action=f"Took stock for oversold order {o.external_order_id or o.id}", product=o.product_name,
                 status="success", detail=f"{missing} × {o.product_name} · stock now {p.stock}", ref=o.id)
