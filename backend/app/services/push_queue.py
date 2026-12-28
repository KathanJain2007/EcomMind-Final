"""What still has to be sent to connected channels.

services/stock.py and services/pricing.py call this on every change, in the same transaction, so a change and the
need to send it are saved together or not at all. services/channel_sync.py does the sending.
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Iterable, Optional

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from ..models import ChannelConnection, ChannelItem, ChannelPush, utcnow

# Connections with something new to send, collected while a request runs. main.py wakes the sync when it ends.
wanted: ContextVar[Optional[set]] = ContextVar("wanted", default=None)


def _open(db: Session, business_id: int) -> list[ChannelConnection]:
    """Connections that may be updated. Looked up once per transaction, as an import changes thousands of rows."""
    key = (id(db.get_transaction()), business_id)
    cached = db.info.get("push_connections")
    if not cached or cached[0] != key:
        rows = db.scalars(select(ChannelConnection).where(ChannelConnection.business_id == business_id, ChannelConnection.status == "active",
                                                          ChannelConnection.push_stock | ChannelConnection.push_price)).all()
        cached = db.info["push_connections"] = (key, list(rows))
    return cached[1]


def add(db: Session, c: ChannelConnection, kind: str, skus: Iterable[str]) -> int:
    """Queue these products for one connection. A product waits once: only its latest value matters."""
    skus = set(skus)
    if not skus:
        return 0
    waiting = {p.sku: p for p in db.scalars(select(ChannelPush).where(ChannelPush.connection_id == c.id, ChannelPush.kind == kind,
                                                                      ChannelPush.sku.in_(skus)))}
    for sku in skus:
        p = waiting.get(sku)
        if p:
            p.revision, p.attempts, p.next_try_at, p.last_error = p.revision + 1, 0, utcnow(), None
        else:
            db.add(ChannelPush(business_id=c.business_id, connection_id=c.id, kind=kind, sku=sku, next_try_at=utcnow()))
    db.flush()
    db.info.setdefault("push_wanted", set()).add(c.id)
    return len(skus)


def changed(db: Session, business_id: int, sku: str, kind: str, channel: Optional[str] = None) -> None:
    """A product's stock or price changed here. ``channel``: only that channel's price did."""
    for c in _open(db, business_id):
        if getattr(c, f"push_{kind}") and channel in (None, c.channel) and db.scalar(select(ChannelItem.id).where(
                ChannelItem.connection_id == c.id, ChannelItem.sku == sku).limit(1)):
            add(db, c, kind, [sku])


@event.listens_for(Session, "after_commit")
def _after_commit(db: Session) -> None:
    ids, box = db.info.pop("push_wanted", None), wanted.get()
    if ids and box is not None:
        box |= ids


@event.listens_for(Session, "after_rollback")
def _after_rollback(db: Session) -> None:
    db.info.pop("push_wanted", None)
    db.info.pop("push_connections", None)
