"""Keeping a connected channel and EcomMind in step.

One pass for one connection:
  1. events the channel sent since last time
  2. orders, then returns, changed since the last pass
  3. stock and price updates waiting to be sent, if the seller allows them
  4. about once a day (and on the first pass): every listing compared, plus the channel's own warehouse stock,
     settlement reports and fee estimates where it has them

A pass has a time budget, because the server stops a request after 60 seconds. Progress is saved after every
page, so the next pass carries on from there. No database transaction is ever open while a channel is being
called, and only one pass runs per connection at a time.

Nothing here cares who starts a pass: the "Sync now" button, a scheduler calling /api/cron/channel-sync, an event
from the channel, or a change to stock here (``wake``).
"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable, Iterator, Optional

import httpx
from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from .. import db as dbmod
from ..config import settings
from ..errors import ApiError
from ..integrations import channels, marketplaces as mk
from ..integrations.channels import base
from ..integrations.channels.base import AccessLost, Adapter, ChannelError, Link, Push, Refused, TryLater
from ..models import (
    ChannelAuthState, ChannelConnection, ChannelItem, ChannelPush, HeldOrder, MarketplaceListing, MarketplaceOrder, StockLevel, StockLocation, SyncRun,
    WebhookEvent, utcnow,
)
from ..security import new_id
from . import connections, imports, intake, push_queue, stock, token_box, unit_economics as ue
from .ledger import log_activity

log = logging.getLogger("ecommind.channels")

BUDGET = 45.0  # seconds, inside the server's 60
LEASE = timedelta(seconds=90)
OVERLAP = timedelta(minutes=10)  # read a little again: a channel's list can lag behind its orders
DAILY = timedelta(hours=20)
RETRY_MINUTES = (1, 5, 15, 60, 240, 720)
KEEP = timedelta(days=30)
GIVE_UP = timedelta(hours=6)  # on a report the channel never finishes

PRIVATE = ("uninstalled", "customer_request", "customer_erase", "shop_erase")  # events that matter even without access

Factory = Callable[[], Session]


class OutOfTime(Exception):
    pass


class Pass:
    def __init__(self, factory: Factory, connection_id: str, trigger: str, budget: float):
        self.factory, self.id, self.trigger = factory, connection_id, trigger
        self.deadline = time.monotonic() + budget
        self.counts: dict[str, int] = {}
        self.sent: list[str] = []
        self.pause = 0.0  # seconds until something the channel is preparing can be ready
        self.quantities: dict[str, Optional[int]] = {}  # what the channel showed before this pass read its orders
        self.adapter: Adapter
        self.link: Link

    # -------------------------------------------------------------- database steps

    @contextmanager
    def open(self) -> Iterator[tuple[Session, ChannelConnection]]:
        """A short transaction with this connection. Calls to the channel belong outside it."""
        with self.factory() as db:
            c = db.get(ChannelConnection, self.id)
            if c is None:
                raise Gone
            yield db, c
            db.commit()

    def add(self, counts: dict[str, int]) -> None:
        for k, n in counts.items():
            if n:
                self.counts[k] = self.counts.get(k, 0) + n

    def check_time(self, need: float = 6.0) -> None:
        if self.deadline - time.monotonic() < need:
            raise OutOfTime

    def progress(self, key: str) -> dict:
        with self.open() as (_db, c):
            return dict((c.progress or {}).get(key) or {})

    def save(self, c: ChannelConnection, key: str, value: Optional[dict]) -> None:
        p = {k: v for k, v in (c.progress or {}).items() if k != key}
        c.progress = {**p, key: value} if value is not None else p or None
        c.busy_until = utcnow() + LEASE

    # -------------------------------------------------------------- the pass

    def run(self) -> str:
        with self.open() as (db, c):
            self.adapter = channels.get(c.channel)
            active = c.status == "active" and self.adapter is not None
            waiting = db.scalar(select(WebhookEvent.id).where(WebhookEvent.connection_id == c.id, WebhookEvent.status == "waiting").limit(1))
        if waiting:
            self.private_events()
            with self.open() as (_db, c):
                active = active and c.status == "active"  # it may just have been removed
        if not active:
            with self.open() as (db, c):
                db.execute(delete(WebhookEvent).where(WebhookEvent.connection_id == c.id, WebhookEvent.status == "waiting"))
            return "completed"
        self.token()
        with self.open() as (_db, c):
            known = c.checked_at is not None
        if waiting and known:  # before the first look at the listings, no order can be matched to a product
            self.order_events()
        with self.open() as (db, c):
            first = c.checked_at is None
            begin_daily = (first or self.trigger == "manual" or utcnow() - c.checked_at > DAILY) and not (c.progress or {}).get("daily")
            if begin_daily:
                self.save(c, "daily", {"steps": ["products", *[s for s in ("follow", "warehouse", "settlements", "fees") if s in self.adapter.steps]],
                                       "page": None, "began": utcnow().isoformat()})
                if "returns_report" in self.adapter.steps and not (c.progress or {}).get("report"):
                    self.save(c, "report", {"page": None, "began": utcnow().isoformat()})
        if first:
            self.daily(only="products")  # orders can only be matched to listings EcomMind knows
        self.read_before_sending()
        self.orders()
        self.push("stock")
        self.push("price")
        self.daily()
        self.returns_report()
        return "completed"

    def token(self) -> None:
        """Make sure the access token works, and swap it early if it is about to end."""
        with self.open() as (_db, c):
            shop, early = c.shop_id, self.adapter.refresh_early()
            due = c.token_expires_at is not None and c.token_expires_at - utcnow() < early
            try:
                refresh = token_box.open_(c.refresh_token_enc) if due and c.refresh_token_enc else None
                for col in ("access_token_enc", "refresh_token_enc"):  # move to the newest encryption key
                    sealed = getattr(c, col)
                    if sealed and not token_box.is_current(sealed):
                        setattr(c, col, token_box.seal(token_box.open_(sealed)))
            except token_box.Unreadable:
                raise AccessLost("EcomMind can't read its saved access any more. Connect again.") from None
            over = due and refresh is None and c.token_expires_at <= utcnow()
        if over:
            raise AccessLost(f"{self.adapter.name}'s permission has ended. Connect again.")
        if refresh:
            grant = self.adapter.refresh(shop, refresh)
            with self.open() as (_db, c):
                connections.keep_tokens(c, grant)
        with self.open() as (_db, c):
            self.link = connections.link_to(c, self.deadline)

    # -------------------------------------------------------------- 1. events

    def _events(self, kinds: Iterable[str]) -> list[tuple[int, dict]]:
        with self.open() as (db, c):
            rows = db.scalars(select(WebhookEvent).where(WebhookEvent.connection_id == c.id, WebhookEvent.status == "waiting")
                              .order_by(WebhookEvent.id).limit(200)).all()
            return [(e.id, {**(e.data or {}), "kind": k}) for e in rows if (k := (e.data or {}).get("kind")) in kinds]

    @staticmethod
    def _done(db: Session, ids: Iterable[int], ok: bool = True) -> None:
        for e in db.scalars(select(WebhookEvent).where(WebhookEvent.id.in_(list(ids)))):
            e.attempts += 1
            if ok or e.attempts >= 5:  # the next read of the order list covers what an event missed
                e.status, e.done_at = "done" if ok else "failed", utcnow()

    def private_events(self) -> None:
        """Events that must be dealt with even when the store has removed EcomMind."""
        for eid, data in self._events(PRIVATE):
            with self.open() as (db, c):
                self._done(db, [eid])
                db.flush()  # the connection may be deleted below, and its events with it
                name = mk.CHANNELS[c.channel].name
                if data["kind"] == "uninstalled" and c.status != "disconnected":
                    connections.disconnect(db, c, f"EcomMind was removed in {name}, so it deleted its access.")
                elif data["kind"] == "customer_request":
                    log_activity(db, c.business_id, agent=name, action="A customer asked what is stored about them", status="warning", ref=c.id,
                                 detail=f"For the orders {name} named, EcomMind keeps the products, amounts, payment type, city, state and pincode. "
                                        f"It has no name, phone, email or street address. Orders: {', '.join(data.get('orders') or []) or 'none'}."[:1900])
                elif data["kind"] == "customer_erase":
                    n = connections.erase_customer(db, c, data.get("orders") or [])
                    log_activity(db, c.business_id, agent=name, action="Removed a customer's details", status="info", ref=c.id,
                                 detail=f"City, state and pincode deleted from {n} orders, as {name} asked.")
                elif data["kind"] == "shop_erase" and c.status == "disconnected":  # not if the store has come back since
                    connections.erase_shop(db, c)
                    db.commit()
                    raise Gone

    def order_events(self) -> None:
        events = self._events(("order", "stock", "other"))
        by_order: dict[str, list[int]] = {}
        for eid, d in events:
            if d["kind"] == "order" and d.get("order"):
                by_order.setdefault(d["order"], []).append(eid)
        for outside_id, ids in by_order.items():  # five events about one order need one read of it
            self.check_time()
            try:
                order = self.adapter.pull_order(self.link, outside_id)
            except Refused:
                order = None
            with self.open() as (db, c):
                if order:
                    self.add(intake.Intake(db, c).take_in([order]))
                self._done(db, ids, ok=order is not None)
        rest = [(eid, d) for eid, d in events if d["kind"] != "order" or not d.get("order")]
        if rest:
            with self.open() as (db, c):
                rows = {(i.data or {}).get("stockRef"): i for i in db.scalars(select(ChannelItem).where(ChannelItem.connection_id == c.id))}
                seen = []
                for _eid, d in rest:
                    row = rows.get(d.get("stockRef")) if d["kind"] == "stock" and d.get("stockRef") else None
                    if row is None or d.get("available") is None:
                        continue
                    levels = (row.data or {}).get("levels")
                    if levels and d.get("location") in levels:
                        levels = {**levels, d["location"]: d["available"]}
                        row.data, row.quantity = {**row.data, "levels": levels}, sum(levels.values())
                    elif not levels and d.get("location") is None:
                        row.quantity = d["available"]
                    seen.append(row)
                connections.compare(db, c, seen)
                self._done(db, [eid for eid, _d in rest])

    # -------------------------------------------------------------- 2. orders and returns

    def orders(self) -> None:
        saved = self.progress("orders")
        with self.open() as (db, c):
            if not saved:
                if c.orders_since and utcnow() - c.orders_since < self.adapter.orders_every and not self.quantities:
                    return  # read moments ago, and this channel allows few reads. Stock is never sent without reading them.
                since = c.orders_since - OVERLAP if c.orders_since else c.connected_at - self.adapter.first_orders
                saved = {"step": "orders", "page": None, "since": since.isoformat(), "began": utcnow().isoformat()}
                self.save(c, "orders", saved)
        since = datetime.fromisoformat(saved["since"])
        while saved:
            self.check_time()
            returns = saved["step"] == "returns"
            page = (self.adapter.pull_returns if returns else self.adapter.pull_orders)(self.link, since, saved["page"])
            with self.open() as (db, c):
                take = intake.Intake(db, c)
                self.add(take.take_returns(page.rows) if returns else take.take_in(page.rows))
                if page.next:
                    saved = {**saved, "page": page.next}
                elif not returns and "returns" in self.adapter.steps:
                    saved = {**saved, "step": "returns", "page": None}
                else:
                    c.orders_since, saved = datetime.fromisoformat(saved["began"]), None
                self.save(c, "orders", saved)

    # -------------------------------------------------------------- 3. sending stock and prices

    def _due(self, db: Session, c: ChannelConnection, kind: str) -> list[ChannelPush]:
        if not getattr(c, f"push_{kind}"):
            return []
        return list(db.scalars(select(ChannelPush).where(ChannelPush.connection_id == c.id, ChannelPush.kind == kind,
                                                         ChannelPush.next_try_at <= utcnow()).order_by(ChannelPush.next_try_at, ChannelPush.id).limit(250)))

    def _to_send(self, db: Session, c: ChannelConnection, kind: str) -> tuple[list[Push], dict[str, tuple[int, int]]]:
        """The updates due now, with the value each should have at this moment."""
        due = {p.sku: (p.id, p.revision) for p in self._due(db, c, kind)}
        if not due:
            return [], {}
        values = connections.Values(db, c)
        out = []
        for i in db.scalars(select(ChannelItem).where(ChannelItem.connection_id == c.id, ChannelItem.sku.in_(due))):
            if kind == "stock" and i.fulfilled_by:
                continue
            value = values.stock(i.sku) if kind == "stock" else values.price(i.sku)
            if value is not None:
                out.append(Push(i.item_id, i.outside_sku, value, dict(i.data or {}), title=i.title or i.outside_sku))
        return out, due

    def read_before_sending(self) -> None:
        """Note what the channel shows before reading its orders. If a sale slips in after this, the channel sees the
        quantity has moved and refuses ours, instead of the sale being overwritten."""
        if not self.adapter.guards_stock:
            return
        with self.open() as (db, c):
            items, _ = self._to_send(db, c, "stock")
        for k in range(0, len(items), 100):
            self.check_time()
            part = items[k:k + 100]
            self.quantities.update({**{p.item_id: None for p in part}, **self.adapter.read_stock(self.link, part)})

    def push(self, kind: str) -> None:
        with self.open() as (db, c):
            items, due = self._to_send(db, c, kind)
        by_sku_ok: dict[str, bool] = {}
        messages: dict[str, tuple[str, bool]] = {}
        our_sku: dict[str, str] = {}
        with self.open() as (db, c):
            for i in db.scalars(select(ChannelItem).where(ChannelItem.connection_id == c.id, ChannelItem.item_id.in_([p.item_id for p in items]))):
                our_sku[i.item_id] = i.sku or ""
        later, todo, same = False, [], []
        for p in items:
            if kind == "stock" and self.adapter.guards_stock:
                if p.item_id not in self.quantities:
                    continue  # queued after this pass read the quantities: the next pass sends it
                p.expected = self.quantities[p.item_id]
                if p.expected is None:
                    by_sku_ok[our_sku[p.item_id]] = False
                    messages[our_sku[p.item_id]] = (f"{self.adapter.name} isn't counting stock for {p.title}, or it was removed there.", False)
                    continue
                if p.expected == p.value:
                    by_sku_ok.setdefault(our_sku[p.item_id], True)
                    same.append(p)
                    continue
            todo.append(p)
        self._landed(kind, same)
        batches = [todo[k:k + self.adapter.push_batch] for k in range(0, len(todo), self.adapter.push_batch)]
        skipped = {our_sku[p.item_id] for p in items if kind == "stock" and self.adapter.guards_stock and p.item_id not in self.quantities}
        try:
            for batch in batches:
                self.check_time()
                results = {r.item_id: r for r in (self.adapter.push_stock if kind == "stock" else self.adapter.push_price)(self.link, batch)}
                landed = []
                for p in batch:
                    r, sku = results.get(p.item_id), our_sku[p.item_id]
                    if r and r.ok:
                        landed.append(p)
                        by_sku_ok.setdefault(sku, True)
                        self.sent.append(f"{p.title}: {p.value} units" if kind == "stock" else f"{p.title}: ₹{p.value / 100:,.2f}")
                        self.add({f"{kind}_sent": 1})
                    else:
                        by_sku_ok[sku] = False
                        messages[sku] = (r.message, r.retry) if r else (f"{self.adapter.name} gave no answer for this item.", True)
                        self.add({f"{kind}_failed": 1})
                self._landed(kind, landed)
        except (TryLater, OutOfTime) as e:
            later = True
            raise e
        finally:
            with self.open() as (db, c):
                for sku, (pid, revision) in due.items():
                    row = db.get(ChannelPush, pid)
                    if row is None:
                        continue
                    if by_sku_ok.get(sku) is False:
                        message, retry = messages[sku]
                        row.attempts += 1
                        row.last_error = message[:300]
                        wait = RETRY_MINUTES[min(row.attempts, len(RETRY_MINUTES)) - 1] if retry else 24 * 60
                        row.next_try_at = utcnow() + timedelta(minutes=wait)
                    elif row.revision == revision and (by_sku_ok.get(sku) or (not later and sku not in skipped)):
                        db.delete(row)  # sent, or nothing on the channel is linked to it any more

    def _landed(self, kind: str, items: list[Push]) -> None:
        if not items:
            return
        with self.open() as (db, c):
            for p in items:
                db.execute(update(ChannelItem).where(ChannelItem.connection_id == c.id, ChannelItem.item_id == p.item_id).values(
                    **({"quantity": p.value, "our_quantity": p.value} if kind == "stock" else {"price": p.value, "our_price": p.value})))

    # -------------------------------------------------------------- 4. once a day

    def daily(self, only: Optional[str] = None) -> None:
        while (saved := self.progress("daily")) and saved.get("steps"):
            step = saved["steps"][0]
            if only and step != only:
                return
            self.check_time(10.0)
            nxt = getattr(self, f"_{step}")(saved)
            with self.open() as (_db, c):
                saved = {**saved, "page": nxt} if nxt else {**saved, "page": None, "steps": saved["steps"][1:]}
                self.save(c, "daily", saved if saved["steps"] else None)

    def returns_report(self) -> None:
        """Returns the channel prepares as a report: one pass asks for it, and a later one reads it."""
        while saved := self.progress("report"):
            self.check_time(10.0)
            page = self.adapter.pull_returns(self.link, utcnow() - timedelta(days=59), saved["page"])
            late = utcnow() - datetime.fromisoformat(saved["began"]) > GIVE_UP
            with self.open() as (db, c):
                self.add(intake.Intake(db, c).take_returns(page.rows))
                self.save(c, "report", {**saved, "page": page.next} if page.next and not (page.wait and late) else None)
            if page.wait and not late:
                self.pause = page.wait
                return

    def _products(self, saved: dict) -> Optional[str]:
        page = self.adapter.pull_products(self.link, saved["page"])
        with self.open() as (db, c):
            linked = connections.absorb(db, c, page.rows)
            self.add({"listings": len(page.rows), "linked": linked})
            if not page.next:
                began = datetime.fromisoformat(saved["began"])
                gone = [i.id for i in db.scalars(select(ChannelItem).where(ChannelItem.connection_id == c.id, ChannelItem.checked_at < began,
                    ChannelItem.item_id.not_in(select(HeldOrder.item_id).where(HeldOrder.connection_id == c.id))))]
                if gone:  # no longer listed there
                    db.execute(delete(ChannelItem).where(ChannelItem.id.in_(gone)))
                c.checked_at = utcnow()
        return page.next

    def _follow(self, saved: dict) -> Optional[str]:
        """Ask how the orders still on their way are doing, on a channel that can't list what changed."""
        after = saved["page"] or ""
        with self.open() as (db, c):
            ids = list(db.scalars(select(MarketplaceOrder.outside_id).where(
                MarketplaceOrder.business_id == c.business_id, MarketplaceOrder.channel == c.channel, MarketplaceOrder.outside_id > after,
                MarketplaceOrder.status.in_(("confirmed", "dispatched")), MarketplaceOrder.created_at > utcnow() - timedelta(days=60))
                .distinct().order_by(MarketplaceOrder.outside_id).limit(60)))
        orders = self.adapter.pull_known(self.link, ids) if ids else []
        with self.open() as (db, c):
            self.add(intake.Intake(db, c).take_in(orders))
        return ids[-1] if len(ids) == 60 else None

    def _warehouse(self, saved: dict) -> Optional[str]:
        """Units in the marketplace's own warehouse, kept as their own stock location."""
        page = self.adapter.pull_warehouse(self.link, saved["page"])
        with self.open() as (db, c):
            kind = next(k for k, ch in stock.ONLY_FOR.items() if ch == c.channel)
            place = db.scalar(select(StockLocation).where(StockLocation.business_id == c.business_id, StockLocation.kind == kind).order_by(StockLocation.id))
            items = {i.outside_sku.upper(): i.sku for i in db.scalars(select(ChannelItem).where(
                ChannelItem.connection_id == c.id, ChannelItem.sku.is_not(None)))}
            units: dict[str, int] = {}
            for outside_sku, n in page.rows:
                if sku := items.get(outside_sku.upper()):
                    units[sku] = units.get(sku, 0) + n
            if place is None and any(units.values()):
                place = StockLocation(business_id=c.business_id, name=stock.KINDS[kind], kind=kind)
                db.add(place)
                db.flush()
            for sku, n in units.items() if place else ():
                p = stock.find(db, c.business_id, sku)
                have = db.scalar(select(StockLevel.quantity).where(StockLevel.location_id == place.id, StockLevel.sku == sku)) or 0
                if p and p.kind != "bundle" and n != have:
                    stock.adjust(db, p, n - have, "sync", f"{self.adapter.name}'s own count", channel=c.channel, ref=c.id, location_id=place.id)
                    self.add({"warehouse": 1})
        return page.next

    def _settlements(self, saved: dict) -> Optional[str]:
        """Settlement reports go through the same import as an uploaded file, so neither can count twice."""
        with self.open() as (_db, c):
            done = list((c.details or {}).get("settlements") or [])
        for ref in self.adapter.settlement_reports(self.link):
            if ref in done:
                continue
            self.check_time(12.0)
            content = self.adapter.settlement_report(self.link, ref)
            with self.open() as (db, c):
                try:
                    imports.import_file(db, c.business_id, None, self.adapter.name, file_name=f"{self.adapter.name} settlement {ref}.txt", content=content,
                                        dataset="settlements", source="channel_sync", channel=c.channel)
                    self.add({"settlements": 1})
                except ApiError as e:
                    db.rollback()
                    log.warning("settlement report not read for connection %s: %s", self.id, e.code)
                    c = db.get(ChannelConnection, self.id)
                done = [*done, ref][-100:]
                c.details = {**(c.details or {}), "settlements": done}
        return None

    def _fees(self, saved: dict) -> Optional[str]:
        """The marketplace's own commission estimate per listing, in place of our default. A rate the seller typed wins."""
        after = int(saved["page"] or 0)
        with self.open() as (db, c):
            values, fees = connections.Values(db, c), ue.channels(db, c.business_id)[c.channel]
            rows = db.scalars(select(ChannelItem).where(ChannelItem.connection_id == c.id, ChannelItem.sku.is_not(None), ChannelItem.id > after)
                              .order_by(ChannelItem.id).limit(20)).all()
            ask = [Push(i.item_id, i.outside_sku, price, {**(i.data or {}), "fulfilledBy": i.fulfilled_by}) for i in rows
                   if (price := values.price(i.sku)) and (l := values.listings.get(i.sku)) and (l.commission_pct is None or l.commission_source)]
            last = rows[-1].id if rows else None
        rates = self.adapter.fee_estimates(self.link, ask) if ask else {}
        with self.open() as (db, c):
            for i in db.scalars(select(ChannelItem).where(ChannelItem.connection_id == c.id, ChannelItem.item_id.in_(rates))):
                l = db.scalar(select(MarketplaceListing).where(MarketplaceListing.business_id == c.business_id, MarketplaceListing.channel == c.channel,
                                                               MarketplaceListing.sku == i.sku))
                if l is None or (l.commission_pct is not None and not l.commission_source):
                    continue
                price = next(p.value for p in ask if p.item_id == i.item_id)
                free = fees.zero_commission_upto is not None and price <= fees.zero_commission_upto
                # 0% below the marketplace's own free limit says nothing about a higher price, so the channel's rule stays.
                l.commission_pct, l.commission_source = (None, None) if free and not rates[i.item_id] else (rates[i.item_id], "channel")
                self.add({"fees": 1})
        return str(last) if last else None


class Gone(Exception):
    """The connection was deleted while it was syncing."""


# --------------------------------------------------------------------------- running passes

def run(factory: Factory, connection_id: str, trigger: str = "schedule", budget: float = BUDGET) -> Optional[str]:
    """One pass. Returns its status, or None when another pass is busy with this connection. An order from one channel
    changes the stock on the others, so those are woken at the end."""
    box: set = set()
    mark = push_queue.wanted.set(box)
    try:
        return _run(factory, connection_id, trigger, budget)
    finally:
        push_queue.wanted.reset(mark)
        if box - {connection_id}:
            wake(box - {connection_id})


def _run(factory: Factory, connection_id: str, trigger: str, budget: float) -> Optional[str]:
    now = utcnow()
    with factory() as db:
        got = db.execute(update(ChannelConnection).where(ChannelConnection.id == connection_id, or_(
            ChannelConnection.busy_until.is_(None), ChannelConnection.busy_until < now)).values(busy_until=now + LEASE)).rowcount
        c = db.get(ChannelConnection, connection_id)
        if not got or c is None:
            db.commit()
            return None
        run_id = new_id("SYN")
        db.add(SyncRun(id=run_id, business_id=c.business_id, connection_id=c.id, channel=c.channel, trigger=trigger, started_at=now))
        db.commit()
    end = time.monotonic() + budget
    p = Pass(factory, connection_id, trigger, budget)
    again = False
    status, message, wait, lost = "completed", None, connections.SYNC_EVERY, False
    try:
        status = p.run()
        if p.pause:
            wait = min(wait, timedelta(seconds=p.pause))
    except OutOfTime:
        status, wait = "partial", timedelta(0)
    except TryLater as e:
        status, message, wait = "partial", e.message, timedelta(seconds=min(max(e.seconds, 30), 3600))
    except AccessLost as e:
        status, message, lost = "failed", e.message, True
    except Gone:
        return "completed"
    except ChannelError as e:
        status, message, wait = "failed", e.message, timedelta(hours=1)
    except Exception:  # noqa: BLE001
        log.exception("sync failed for connection %s", connection_id)
        status, message, wait = "failed", "Something went wrong in EcomMind during this sync. It will try again.", timedelta(minutes=30)
    with factory() as db:
        c, r = db.get(ChannelConnection, connection_id), db.get(SyncRun, run_id)
        if c is None or r is None:
            return status
        r.status, r.error, r.counts, r.finished_at = status, message, p.counts, utcnow()
        c.busy_until = None
        if c.status == "active":
            c.last_error, c.next_sync_at = message, utcnow() + wait
            if status == "completed":
                c.last_sync_at = utcnow()
            if lost:
                connections.drop_tokens(c)
                c.status, c.next_sync_at = "reconnect", None
                log_activity(db, c.business_id, agent=mk.CHANNELS[c.channel].name, action=f"{mk.CHANNELS[c.channel].name} needs you to connect again",
                             status="warning", detail=message, ref=c.id)
            elif status == "completed" and _more(db, c):  # something came in after this pass had gone past it
                again, c.next_sync_at = end - time.monotonic() > 15, utcnow()
        if p.sent:
            log_activity(db, c.business_id, agent="EcomMind", action=f"Updated {len(p.sent)} listing{'s' if len(p.sent) > 1 else ''} on "
                         f"{mk.CHANNELS[c.channel].name}", status="success", ref=c.id,
                         detail=("; ".join(p.sent[:20]) + (f"; and {len(p.sent) - 20} more" if len(p.sent) > 20 else ""))[:1900])
        db.commit()
    if again:
        return _run(factory, connection_id, trigger, end - time.monotonic()) or status
    return status


def _more(db: Session, c: ChannelConnection) -> bool:
    kinds = [k for k in ("stock", "price") if getattr(c, f"push_{k}")]
    return bool(db.scalar(select(ChannelPush.id).where(ChannelPush.connection_id == c.id, ChannelPush.kind.in_(kinds),
                                                       ChannelPush.next_try_at <= utcnow()).limit(1))
                or db.scalar(select(WebhookEvent.id).where(WebhookEvent.connection_id == c.id, WebhookEvent.status == "waiting").limit(1)))


def run_due(factory: Factory, budget: float = BUDGET) -> dict:
    """A batch for a scheduler: the connections waiting longest go first, for as long as the budget lasts."""
    end = time.monotonic() + budget
    with factory() as db:
        old = utcnow() - KEEP
        db.execute(delete(SyncRun).where(SyncRun.started_at < old))
        db.execute(delete(WebhookEvent).where(WebhookEvent.status != "waiting", WebhookEvent.received_at < old))
        db.execute(delete(ChannelAuthState).where(ChannelAuthState.expires_at < utcnow()))
        db.commit()
    counts, tried = {"completed": 0, "partial": 0, "failed": 0}, set()
    while end - time.monotonic() > 12:
        with factory() as db:
            waiting = select(WebhookEvent.connection_id).where(WebhookEvent.status == "waiting")
            cid = db.scalar(select(ChannelConnection.id).where(
                or_((ChannelConnection.status == "active") & (ChannelConnection.next_sync_at <= utcnow()), ChannelConnection.id.in_(waiting)),
                or_(ChannelConnection.busy_until.is_(None), ChannelConnection.busy_until < utcnow()), ChannelConnection.id.not_in(tried))
                .order_by(ChannelConnection.next_sync_at).limit(1))
            db.commit()
        if cid is None:
            break
        tried.add(cid)
        status = run(factory, cid, "schedule", end - time.monotonic() - 3)
        if status:
            counts[status] += 1
    return {**counts, "outOfTime": end - time.monotonic() <= 12}


def wake(connection_ids: Iterable[str]) -> None:
    """Sync these soon, without making the person or channel that caused it wait.

    On Vercel nothing may run once a request is answered, so this asks our own protected address to do it as a
    request of its own, and doesn't wait for the answer. Elsewhere a thread does it. If either fails, the next
    scheduled sync, event or visit to the Selling page catches up."""
    ids = sorted(set(connection_ids))
    if not ids:
        return
    if settings.cron_secret and settings.public_url.startswith("https://"):
        for cid in ids:
            try:
                with httpx.Client(timeout=httpx.Timeout(5.0, read=0.5), transport=base.transport) as client:
                    client.post(f"{settings.public_url}/api/cron/channel-sync", params={"connection": cid},
                                headers={"Authorization": f"Bearer {settings.cron_secret}"})
            except httpx.ReadTimeout:
                pass  # it has started, which is all we need to know
            except httpx.HTTPError as e:
                log.warning("couldn't start a sync: %s", type(e).__name__)
        return
    threading.Thread(target=lambda: [run(dbmod.SessionLocal, cid, "change") for cid in ids], daemon=True).start()
