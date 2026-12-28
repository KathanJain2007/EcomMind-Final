"""A seller's own connection to a sales channel: starting it, ending it, and which outside item is which product.

EcomMind's app keys come from the environment. A seller never types a key here: they approve EcomMind on the
channel's own page, and what the channel gives back is stored encrypted for that seller only.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Iterable, Mapping, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..deps import is_admin
from ..errors import ApiError
from ..integrations import channels, marketplaces as mk
from ..integrations.channels.base import AccessLost, Adapter, ChannelError, Grant, Item, Link
from ..models import (
    Business, ChannelAuthState, ChannelConnection, ChannelItem, ChannelPush, CustomerAsk, HeldOrder, MarketplaceListing, MarketplaceOrder, Product, Shipment, SyncRun, User,
    WebhookEvent, WhatsAppMessage, utcnow,
)
from ..security import new_id, token_hash
from . import intake, orders, push_queue, shipping, stock, token_box, whatsapp
from .ledger import log_activity

STATE_MINUTES = 10
SYNC_EVERY = timedelta(minutes=15)


def adapter_for(channel: str) -> Adapter:
    a = channels.get(channel)
    if not a:
        name = mk.CHANNELS[channel].name if channel in mk.CHANNELS else "This channel"
        raise ApiError(404, "no_live_sync", f"{name} can't be connected yet. Import its order file instead.")
    return a


def back_to(channel: str) -> str:
    return f"{settings.public_url}/api/channels/{channel}/callback"


def events_url(channel: str) -> str:
    return f"{settings.public_url}/api/channels/{channel}/events"


def ready(channel: str) -> bool:
    """Whether this site can start a connection to the channel: EcomMind's own keys and the encryption key are set."""
    a = channels.get(channel)
    return bool(a and a.configured() and token_box.ready())


def open_to_all(channel: str) -> bool:
    return channel in settings.open_channels and ready(channel)


def available(channel: str, user: Optional[User]) -> bool:
    """Whether this person can connect it. The site's owner can before it is open to all, to test it."""
    return ready(channel) and (channel in settings.open_channels or bool(user and is_admin(user)))


def of(db: Session, business_id: int, channel: str) -> Optional[ChannelConnection]:
    return db.scalar(select(ChannelConnection).where(ChannelConnection.business_id == business_id, ChannelConnection.channel == channel))


def owned(db: Session, business_id: int, channel: str) -> ChannelConnection:
    c = of(db, business_id, channel)
    if not c or c.status == "disconnected":
        raise ApiError(404, "not_connected", "This channel isn't connected.")
    return c


# --------------------------------------------------------------------------- connecting

def start(db: Session, biz: Business, user: User, channel: str, shop: str, want_price: bool) -> str:
    """The channel's own page where the seller approves EcomMind."""
    if user.is_demo:
        raise ApiError(403, "demo_account", "This is a demo. Create a free account to connect a real store.")
    a = adapter_for(channel)
    if not available(channel, user):
        raise ApiError(503, "connections_not_configured", f"Connecting {a.name} isn't switched on yet on this site.")
    shop = a.clean_shop(shop) if a.needs_shop else ""
    db.execute(delete(ChannelAuthState).where((ChannelAuthState.expires_at < utcnow()) | (
        (ChannelAuthState.business_id == biz.id) & (ChannelAuthState.channel == channel))))
    state = secrets.token_urlsafe(32)
    db.add(ChannelAuthState(business_id=biz.id, channel=channel, shop_id=shop, state_hash=token_hash(state), want_price=want_price,
                            expires_at=utcnow() + timedelta(minutes=STATE_MINUTES)))
    return a.authorise_url(shop, state, back_to(channel), want_price)


def use_state(db: Session, business_id: int, channel: str, state: str) -> ChannelAuthState:
    """Take the one-time value back. It works once, in time, and only for the business that started it."""
    row = db.scalar(select(ChannelAuthState).where(ChannelAuthState.state_hash == token_hash(state or "")))
    if not row or row.business_id != business_id or row.channel != channel or row.expires_at < utcnow():
        raise ApiError(400, "connection_expired", "That connection attempt has expired. Start it again.")
    db.delete(row)
    return row


def save(db: Session, business_id: int, channel: str, g: Grant) -> ChannelConnection:
    a, now = adapter_for(channel), utcnow().replace(microsecond=0)  # channels date their orders to the second
    if not a.names_account:
        g.shop_id = _recognise(db, business_id, channel, g.items)
    if not g.shop_id:
        raise ApiError(502, "connection_failed", f"{a.name} didn't say which account this is. Try again.")
    taken = db.scalar(select(ChannelConnection.id).where(ChannelConnection.channel == channel, ChannelConnection.shop_id == g.shop_id,
                                                         ChannelConnection.business_id != business_id, ChannelConnection.status != "disconnected"))
    if taken:
        raise ApiError(409, "store_in_use", f"This {a.name} account is already connected to another EcomMind account. Disconnect it there first.")
    c = of(db, business_id, channel)
    if c and c.shop_id != g.shop_id:  # a different shop: nothing kept about the old one applies
        forget(db, c)
        c = None
    if c is None:
        c = ChannelConnection(id=new_id("CON"), business_id=business_id, channel=channel, shop_id=g.shop_id, connected_at=now)
        db.add(c)
    elif c.status == "disconnected":
        # Orders placed while it was disconnected are recorded without touching stock, like any from before.
        c.connected_at, c.checked_at, c.orders_since, c.push_stock, c.push_price = now, None, None, False, False
    c.shop_name, c.details = g.shop_name[:160], {**(c.details or {}), **g.details}
    keep_tokens(c, g)
    c.status, c.last_error, c.next_sync_at, c.busy_until, c.progress = "active", None, now, None, None
    if c.push_price and not a.can_push_price(c.scopes or ""):
        c.push_price = False
    db.flush()
    log_activity(db, business_id, agent="Seller", action=f"Connected {a.name}: {c.shop_name or c.shop_id}", status="success", ref=c.id,
                 detail="EcomMind reads your listings and orders. It changes nothing there until you turn on “Update my store”.")
    return c


def _recognise(db: Session, business_id: int, channel: str, items: list[str]) -> str:
    """Which account this is, for a channel that doesn't say: the one these listings were seen in before."""
    owner = db.scalar(select(ChannelConnection).join(ChannelItem, ChannelItem.connection_id == ChannelConnection.id).where(
        ChannelConnection.channel == channel, ChannelItem.item_id.in_(items[:500]))
        .order_by(ChannelConnection.business_id != business_id, ChannelConnection.status == "disconnected").limit(1))
    if owner:
        return owner.shop_id
    mine = of(db, business_id, channel)
    if mine and not db.scalar(select(ChannelItem.id).where(ChannelItem.connection_id == mine.id).limit(1)):
        return mine.shop_id  # nothing was listed there yet
    return f"account-{secrets.token_hex(8)}"


def keep_tokens(c: ChannelConnection, g: Grant) -> None:
    c.access_token_enc, c.token_expires_at = token_box.seal(g.access_token), g.expires_at
    if g.refresh_token:
        c.refresh_token_enc, c.refresh_expires_at = token_box.seal(g.refresh_token), g.refresh_expires_at
    if g.scopes:
        c.scopes = g.scopes
    c.updated_at = utcnow()


def drop_tokens(c: ChannelConnection) -> None:
    c.access_token_enc = c.refresh_token_enc = c.token_expires_at = c.refresh_expires_at = None


def link_to(c: ChannelConnection, deadline: float = 0.0) -> Link:
    try:
        return Link(c.shop_id, token_box.open_(c.access_token_enc), dict(c.details or {}), deadline)
    except token_box.Unreadable:
        raise AccessLost("EcomMind can't read its saved access any more. Connect again.") from None


def disconnect(db: Session, c: ChannelConnection, why: str = "") -> None:
    """Delete the tokens and stop. Orders already taken in stay, as the seller's own records."""
    name = mk.CHANNELS[c.channel].name
    drop_tokens(c)
    c.status, c.push_stock, c.push_price, c.progress, c.next_sync_at, c.busy_until, c.last_error = "disconnected", False, False, None, None, None, None
    db.execute(delete(ChannelPush).where(ChannelPush.connection_id == c.id))
    db.execute(delete(WebhookEvent).where(WebhookEvent.connection_id == c.id, WebhookEvent.status == "waiting", WebhookEvent.topic != "shop/redact"))
    db.execute(delete(ChannelAuthState).where(ChannelAuthState.business_id == c.business_id, ChannelAuthState.channel == c.channel))
    log_activity(db, c.business_id, agent=name if why else "Seller", action=f"Disconnected {name}", status="warning" if why else "info", ref=c.id,
                 detail=why or "EcomMind deleted its access. Orders already recorded stay here.")


def give_back(db: Session, c: ChannelConnection) -> None:
    """Ask the channel to end the access on its side too, for an account that is being deleted. Never stops the seller from
    leaving. Disconnecting doesn't do this: Shopify would then have us delete the store's past orders as well."""
    a = channels.get(c.channel)
    try:
        link = link_to(c)
    except ChannelError:
        return
    db.commit()  # nothing may stay locked while the channel answers
    try:
        if a:
            a.disconnect(link)
    except ChannelError:
        pass


def forget(db: Session, c: ChannelConnection) -> None:
    """Remove a connection with everything kept for it, except the orders."""
    for model in (ChannelPush, HeldOrder, ChannelItem, WebhookEvent, SyncRun):
        db.execute(delete(model).where(model.connection_id == c.id))
    db.delete(c)
    db.flush()


# --------------------------------------------------------------------------- items and products

def absorb(db: Session, c: ChannelConnection, items: Iterable[Item]) -> int:
    """Store what the channel lists. An item is linked by itself only when its SKU is exactly one of the seller's
    and nothing else there uses it. Products are never created or merged here."""
    items = list(items)
    now = utcnow()
    known = {i.item_id: i for i in db.scalars(select(ChannelItem).where(ChannelItem.connection_id == c.id, ChannelItem.item_id.in_(
        [i.item_id for i in items])))}
    skus = {(i.sku or "").strip().upper() for i in items} - {""}
    products = {p.sku: p for p in db.scalars(select(Product).where(Product.business_id == c.business_id, Product.sku.in_(skus)))}
    linked = 0
    for it in items:
        row = known.get(it.item_id)
        if row is None:
            row = known[it.item_id] = ChannelItem(business_id=c.business_id, connection_id=c.id, channel=c.channel, item_id=it.item_id)
            db.add(row)
        row.outside_sku, row.title, row.price, row.quantity = (it.sku or "")[:120], (it.title or "")[:200], it.price, it.quantity
        row.fulfilled_by, row.data, row.checked_at = "channel" if it.fulfilled_by == "channel" else None, {
            **(row.data or {}), **it.data, **({"mrp": it.mrp} if it.mrp else {})}, now
    db.flush()
    for it in items:
        row, sku = known[it.item_id], (it.sku or "").strip().upper()
        if row.sku or row.ignored or sku not in products:
            continue
        twins = db.scalars(select(ChannelItem.id).where(ChannelItem.connection_id == c.id, func.upper(ChannelItem.outside_sku) == sku,
                                                        ChannelItem.id != row.id)).all()
        if twins:
            continue  # two things there share this SKU, so the seller has to say which is which
        _link(db, c, row, products[sku])
        intake.release_held(db, c, row)
        linked += 1
    compare(db, c, list(known.values()))
    return linked


def compare(db: Session, c: ChannelConnection, rows: list[ChannelItem]) -> None:
    """Note our own stock and price next to the channel's, as they stand now."""
    values = Values(db, c)
    for r in rows:
        r.our_quantity = values.stock(r.sku) if r.sku and r.fulfilled_by is None else None
        r.our_price = values.price(r.sku) if r.sku else None


class Values:
    """What a channel should show for each product: the stock the seller can ship from, and the listing's price."""

    def __init__(self, db: Session, c: ChannelConnection):
        self.available = stock.Availability(db, c.business_id)
        self.products = {p.sku: p for p in db.scalars(select(Product).where(Product.business_id == c.business_id))}
        self.listings = {l.sku: l for l in db.scalars(select(MarketplaceListing).where(
            MarketplaceListing.business_id == c.business_id, MarketplaceListing.channel == c.channel))}

    def stock(self, sku: str) -> Optional[int]:
        p, l = self.products.get(sku), self.listings.get(sku)
        if not p:
            return None
        return 0 if p.paused or (l and l.status != "active") else self.available.on(sku, None)

    def price(self, sku: str) -> Optional[int]:
        p, l = self.products.get(sku), self.listings.get(sku)
        return orders.price_on(l, p) if p and l else p.price if p else None


def _link(db: Session, c: ChannelConnection, row: ChannelItem, p: Product) -> None:
    row.sku, row.ignored = p.sku, False
    listing = db.scalar(select(MarketplaceListing).where(MarketplaceListing.business_id == c.business_id, MarketplaceListing.channel == c.channel,
                                                         MarketplaceListing.sku == p.sku))
    if listing:
        listing.external_listing_id = listing.external_listing_id or row.item_id[-80:]
        return
    # Listed there already, so it is recorded here at the price it really sells at. That changes no price anywhere.
    own = row.price if row.price and row.price != p.price else None
    db.add(MarketplaceListing(id=new_id("LST"), business_id=c.business_id, channel=c.channel, sku=p.sku, title=(row.title or p.name)[:200],
                              price=own, mrp=(row.data or {}).get("mrp"), status="active", external_listing_id=row.item_id[-80:]))
    if own and p.channel_pricing == "single":
        p.channel_pricing = "custom"
    db.flush()


def link(db: Session, c: ChannelConnection, item_id: int, sku: Optional[str], ignored: bool) -> dict:
    """The seller says which product an item is, or that EcomMind should leave it alone."""
    row = db.get(ChannelItem, item_id)
    if not row or row.connection_id != c.id:
        raise ApiError(404, "item_not_found", "That item isn't in this store any more.")
    name = mk.CHANNELS[c.channel].name
    taken_in: dict = {}
    if sku:
        p = stock.find(db, c.business_id, sku)
        if not p:
            raise ApiError(404, "product_not_found", f"{sku.upper()} isn't in your catalogue.", field="sku")
        _link(db, c, row, p)
        taken_in = intake.release_held(db, c, row)
        if c.push_stock and row.fulfilled_by is None:
            push_queue.add(db, c, "stock", [p.sku])
        log_activity(db, c.business_id, agent="Seller", action=f"Linked {row.title or row.outside_sku} on {name} to {p.name}"[:200], product=p.name,
                     status="info", ref=c.id)
    else:
        row.sku, row.ignored = None, ignored
        if ignored:
            db.execute(delete(HeldOrder).where(HeldOrder.connection_id == c.id, HeldOrder.item_id == row.item_id))
        log_activity(db, c.business_id, agent="Seller", action=f"{'Ignoring' if ignored else 'Unlinked'} {row.title or row.outside_sku} on {name}"[:200],
                     status="info", ref=c.id)
    compare(db, c, [row])
    return {"ordersTakenIn": taken_in.get("created", 0)}


def set_updates(db: Session, c: ChannelConnection, push_stock: Optional[bool], push_price: Optional[bool]) -> None:
    """“Update my store”. Stock is sent for every linked product at once. Prices only when they change here from now on."""
    a, name = adapter_for(c.channel), mk.CHANNELS[c.channel].name
    if push_stock is not None and push_stock != c.push_stock:
        if push_stock and (c.status != "active" or c.checked_at is None):
            raise ApiError(409, "first_sync_waiting", f"Wait for the first sync with {name} to finish.")
        c.push_stock = push_stock
        if push_stock:
            push_queue.add(db, c, "stock", _linked(db, c, own_stock=True))
        else:
            db.execute(delete(ChannelPush).where(ChannelPush.connection_id == c.id, ChannelPush.kind == "stock"))
        log_activity(db, c.business_id, agent="Seller", action=f"Stock updates to {name} turned {'on' if push_stock else 'off'}",
                     status="success" if push_stock else "info", ref=c.id,
                     detail="EcomMind sets the quantity there after every stock change here." if push_stock else None)
    if push_price is not None and push_price != c.push_price:
        if push_price and not a.can_push_price(c.scopes or ""):
            raise ApiError(409, "price_access_needed", f"{name} hasn't allowed EcomMind to change prices. Connect again with price updates ticked.")
        c.push_price = push_price
        if not push_price:
            db.execute(delete(ChannelPush).where(ChannelPush.connection_id == c.id, ChannelPush.kind == "price"))
        log_activity(db, c.business_id, agent="Seller", action=f"Price updates to {name} turned {'on' if push_price else 'off'}",
                     status="success" if push_price else "info", ref=c.id,
                     detail="Only prices that passed your mandate, or that you approved, are sent." if push_price else None)


def _linked(db: Session, c: ChannelConnection, own_stock: bool) -> list[str]:
    q = select(ChannelItem.sku).where(ChannelItem.connection_id == c.id, ChannelItem.sku.is_not(None)).distinct()
    return list(db.scalars(q.where(ChannelItem.fulfilled_by.is_(None)) if own_stock else q))


def resolve(db: Session, c: ChannelConnection, item_id: int, use: str, user: User) -> None:
    """Settle one difference, by the seller's own choice: send ours, or take the store's count as right."""
    row = db.get(ChannelItem, item_id)
    if not row or row.connection_id != c.id or not row.sku:
        raise ApiError(404, "item_not_found", "That item isn't in this store any more.")
    p, name = stock.find(db, c.business_id, row.sku), mk.CHANNELS[c.channel].name
    if use == "ours":
        kinds = [k for k, on in (("stock", c.push_stock and row.fulfilled_by is None and row.quantity != row.our_quantity),
                                 ("price", c.push_price and row.price != row.our_price)) if on]
        if not kinds:
            raise ApiError(409, "updates_off", f"Turn on “Update my store” for {name} first.")
        for k in kinds:
            push_queue.add(db, c, k, [row.sku])
        log_activity(db, c.business_id, agent="Seller", action=f"Chose EcomMind's {' and '.join(kinds)} for {p.name if p else row.sku} on {name}",
                     product=p.name if p else None, status="info", ref=c.id)
        return
    if not p or row.quantity is None or row.our_quantity is None or row.fulfilled_by:
        raise ApiError(409, "no_quantity", f"{name} doesn't show a quantity for this item.")
    delta = row.quantity - row.our_quantity
    if delta:
        stock.adjust(db, p, delta, "adjustment", f"Count taken from {name}")
        log_activity(db, c.business_id, agent="Seller", action=f"Stock adjusted: {p.name} {delta:+d}", product=p.name, status="info",
                     detail=f"Count taken from {name} · now {p.stock} units", ref=c.id)
    compare(db, c, [row])


# --------------------------------------------------------------------------- what the seller sees

def view(db: Session, business_id: int, channel: str) -> dict:
    """One channel's connection, for the Selling page. Holds no token and no scope."""
    a, c = channels.get(channel), of(db, business_id, channel)
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    owner = db.get(User, db.scalar(select(Business.owner_id).where(Business.id == business_id)))
    can = available(channel, owner)
    live = can or bool(c and c.status != "disconnected")
    out = {"mode": "live" if live else "file", "label": "Live sync" if live else "File import", "canConnect": can,
           "needsShop": bool(a and a.needs_shop), "status": c.status if c else "none"}
    if not c or c.status == "disconnected":
        return {**out, "status": "none"}
    n = dict(db.execute(select(ChannelItem.sku.is_not(None), func.count()).where(ChannelItem.connection_id == c.id, ChannelItem.ignored.is_(False))
                        .group_by(ChannelItem.sku.is_not(None))).all())
    waiting = db.execute(select(func.count(), func.max(ChannelPush.last_error)).where(
        ChannelPush.connection_id == c.id)).one()
    held = db.scalar(select(func.count(func.distinct(HeldOrder.outside_id))).where(HeldOrder.connection_id == c.id))
    oversold = db.scalar(select(func.count()).where(MarketplaceOrder.business_id == business_id, MarketplaceOrder.channel == channel,
                                                    MarketplaceOrder.issue == intake.OVERSOLD))
    return {**out, "id": c.id, "shopName": c.shop_name or c.shop_id, "connectedAt": iso(c.connected_at), "lastSyncAt": iso(c.last_sync_at),
            "firstSyncDone": c.checked_at is not None, "comparedAt": iso(c.checked_at), "busy": bool(c.busy_until and c.busy_until > utcnow()),
            "error": c.last_error, "pushStock": c.push_stock, "pushPrice": c.push_price, "canPushPrice": a.can_push_price(c.scopes or "") if a else False,
            "accessEndsAt": iso(c.refresh_expires_at) if c.refresh_expires_at and c.refresh_expires_at - utcnow() < timedelta(days=21) else None,
            "linked": n.get(True, 0), "unlinked": n.get(False, 0),
            "heldOrders": held or 0, "oversold": oversold or 0, "waitingUpdates": waiting[0] or 0,
            "updateError": waiting[1], "due": bool(c.status == "active" and (not c.next_sync_at or c.next_sync_at <= utcnow()))}


def items_out(db: Session, c: ChannelConnection) -> dict:
    """Items to link, and where the two sides differ, as of the last comparison."""
    rows = db.scalars(select(ChannelItem).where(ChannelItem.connection_id == c.id).order_by(ChannelItem.title, ChannelItem.id)).all()
    names = dict(db.execute(select(Product.sku, Product.name).where(Product.business_id == c.business_id)).all())
    errors = {(p.sku, p.kind): p.last_error for p in db.scalars(select(ChannelPush).where(ChannelPush.connection_id == c.id)) if p.last_error}
    held = dict(db.execute(select(HeldOrder.item_id, func.count()).where(HeldOrder.connection_id == c.id).group_by(HeldOrder.item_id)).all())

    def one(r: ChannelItem) -> dict:
        return {"id": r.id, "title": r.title, "outsideSku": r.outside_sku, "sku": r.sku, "productName": names.get(r.sku or ""), "ignored": r.ignored,
                "fulfilledBy": r.fulfilled_by or "seller", "price": r.price, "quantity": r.quantity, "ourPrice": r.our_price,
                "ourQuantity": r.our_quantity, "heldOrders": held.get(r.item_id, 0),
                "error": errors.get((r.sku, "stock")) or errors.get((r.sku, "price")) if r.sku else None}

    def differs(r: ChannelItem) -> bool:
        return bool(r.sku) and ((r.our_quantity is not None and r.quantity is not None and r.quantity != r.our_quantity)
                                or (r.our_price is not None and r.price is not None and r.price != r.our_price))

    return {"unlinked": [one(r) for r in rows if not r.sku and not r.ignored], "ignored": [one(r) for r in rows if r.ignored],
            "linked": [one(r) for r in rows if r.sku], "differences": [one(r) for r in rows if differs(r)],
            "comparedAt": c.checked_at.isoformat() if c.checked_at else None}


def runs_out(db: Session, c: ChannelConnection, limit: int = 10) -> list[dict]:
    return [{"id": r.id, "trigger": r.trigger, "status": r.status, "counts": r.counts or {}, "error": r.error, "startedAt": r.started_at.isoformat(),
             "finishedAt": r.finished_at.isoformat() if r.finished_at else None}
            for r in db.scalars(select(SyncRun).where(SyncRun.connection_id == c.id).order_by(SyncRun.started_at.desc()).limit(limit))]


def erase_shop(db: Session, c: ChannelConnection) -> None:
    """The channel asks for everything about a shop that removed EcomMind to be deleted. Daily sales totals stay:
    they are the seller's own figures here and name no order or customer."""
    db.execute(delete(WhatsAppMessage).where(WhatsAppMessage.ask_id.in_(select(CustomerAsk.id).where(
        CustomerAsk.business_id == c.business_id, CustomerAsk.channel == c.channel, CustomerAsk.outside_id.is_not(None)))))
    db.execute(delete(CustomerAsk).where(CustomerAsk.business_id == c.business_id, CustomerAsk.channel == c.channel, CustomerAsk.outside_id.is_not(None)))
    db.execute(delete(Shipment).where(Shipment.business_id == c.business_id, Shipment.channel == c.channel, Shipment.order_id.in_(select(MarketplaceOrder.id).where(
        MarketplaceOrder.business_id == c.business_id, MarketplaceOrder.channel == c.channel, MarketplaceOrder.outside_id.is_not(None)))))
    db.execute(delete(MarketplaceOrder).where(MarketplaceOrder.business_id == c.business_id, MarketplaceOrder.channel == c.channel,
                                              MarketplaceOrder.outside_id.is_not(None)))
    log_activity(db, c.business_id, agent=mk.CHANNELS[c.channel].name, status="info", action=f"Deleted the data from {c.shop_name or c.shop_id}",
                 detail=f"{mk.CHANNELS[c.channel].name} requires this after an app is removed from a store.")
    forget(db, c)


def erase_customer(db: Session, c: ChannelConnection, outside_ids: list[str]) -> int:
    """Remove the place an order was sent to, the customer's number, and an address typed for a courier."""
    if not outside_ids:
        return 0
    rows = db.scalars(select(MarketplaceOrder).where(MarketplaceOrder.business_id == c.business_id, MarketplaceOrder.channel == c.channel,
                                                     MarketplaceOrder.outside_id.in_(outside_ids))).all()
    for o in rows:
        o.customer_city = o.customer_state = o.customer_pincode = None
        o.risk_reasons = None
    for a in db.scalars(select(CustomerAsk).where(CustomerAsk.business_id == c.business_id, CustomerAsk.channel == c.channel,
                                                  CustomerAsk.outside_id.in_(outside_ids))):
        whatsapp.erase_number(db, a)
    shipping.erase_customer(db, c.business_id, c.channel, outside_ids)
    for h in db.scalars(select(HeldOrder).where(HeldOrder.connection_id == c.id, HeldOrder.outside_id.in_(outside_ids))):
        h.data = {**h.data, "pincode": None, "city": None, "state": None}
    return len(rows)
