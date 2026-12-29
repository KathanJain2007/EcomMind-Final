"""Connecting a seller's store, and what the Selling page does with the connection."""
from __future__ import annotations

import hmac
import logging
from typing import Literal, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import db as dbmod
from ..config import settings
from ..db import get_db
from ..deps import current_business, current_user
from ..errors import ApiError
from ..integrations import channels as registry
from ..integrations.channels.base import ChannelError
from ..models import Business, ChannelConnection, User, WebhookEvent
from ..services import channel_sync, connections

log = logging.getLogger("ecommind.channels")
router = APIRouter(prefix="/api", tags=["channels"])
LiveChannel = Literal["shopify", "amazon", "flipkart"]
MAX_EVENT_BYTES = 2_000_000


def _view(db: Session, biz: Business, channel: str) -> dict:
    return {"connection": connections.view(db, biz.id, channel)}


@router.get("/channels")
def open_channels():
    """Which channels any seller can connect today. The public pages say "Live sync" for these and "File import" for the rest."""
    return {"live": [c for c in registry.ADAPTERS if connections.open_to_all(c)]}


# --------------------------------------------------------------------------- connecting

class ConnectIn(BaseModel):
    shop: str = Field(default="", max_length=200)
    priceUpdates: bool = False


@router.post("/channels/{channel}/connect")
def connect(channel: LiveChannel, body: ConnectIn, user: User = Depends(current_user), biz: Business = Depends(current_business),
            db: Session = Depends(get_db)):
    """The address of the channel's own page, where the seller approves EcomMind."""
    try:
        url = connections.start(db, biz, user, channel, body.shop, body.priceUpdates)
    except ChannelError as e:
        raise ApiError(422, "invalid_shop", e.message, field="shop")
    db.commit()
    return {"url": url}


def _land(channel: str, **result: str) -> RedirectResponse:
    # The address this answers holds a one-time code, so it must not travel on as a referrer.
    return RedirectResponse(f"{settings.public_url}/selling?{urlencode({'tab': 'connections', 'channel': channel, **result})}", status_code=303,
                            headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


@router.get("/channels/{channel}/callback")
def callback(channel: LiveChannel, request: Request, db: Session = Depends(get_db)):
    """The seller comes back from the channel. Only the browser that is signed in to the business that started this
    may finish it: otherwise someone could be tricked into connecting their store to another person's account."""
    params = dict(request.query_params)
    try:
        user = current_user(request, db)
        biz = current_business(user, db)
    except ApiError:
        return _land(channel, problem="signed_out")
    try:
        a = connections.adapter_for(channel)
        state = connections.use_state(db, biz.id, channel, params.get("state", ""))
        shop, biz_id = state.shop_id, biz.id
        db.commit()  # used up, whatever happens next
        if params.get("error"):
            return _land(channel, problem="refused")
        grant = a.finish(params, request.url.query, shop, connections.back_to(channel))
        c = connections.save(db, biz_id, channel, grant)
        link = connections.link_to(c)
        db.commit()
    except ApiError as e:
        db.rollback()
        return _land(channel, problem=e.code)
    except ChannelError as e:
        db.rollback()
        log.warning("%s connection not finished: %s", channel, type(e).__name__)
        return _land(channel, problem="rupees_only" if "rupees" in e.message else "connection_failed")
    try:
        a.after_connect(link, connections.events_url(channel))
    except ChannelError as e:  # without events the scheduled sync still brings orders in
        log.warning("%s events not set up: %s", channel, type(e).__name__)
    return _land(channel, connected="1")


@router.delete("/channels/{channel}")
def disconnect(channel: LiveChannel, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    connections.disconnect(db, connections.owned(db, biz.id, channel))
    db.commit()
    return _view(db, biz, channel)


# --------------------------------------------------------------------------- using the connection

@router.get("/channels/{channel}")
def detail(channel: LiveChannel, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    c = connections.owned(db, biz.id, channel)
    return {**_view(db, biz, channel), "items": connections.items_out(db, c), "runs": connections.runs_out(db, c)}


@router.post("/channels/{channel}/sync")
def sync_now(channel: LiveChannel, light: bool = Query(default=False, description="only what is due, as when the page opens"),
             biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    c = connections.owned(db, biz.id, channel)
    if c.status != "active":
        raise ApiError(409, "reconnect_needed", c.last_error or "Connect this channel again first.")
    cid = c.id
    db.commit()
    status = channel_sync.run(dbmod.SessionLocal, cid, "change" if light else "manual")
    db.expire_all()
    return {**_view(db, biz, channel), "result": status or "busy"}


class UpdatesIn(BaseModel):
    pushStock: Optional[bool] = None
    pushPrice: Optional[bool] = None


@router.patch("/channels/{channel}")
def updates(channel: LiveChannel, body: UpdatesIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    connections.set_updates(db, connections.owned(db, biz.id, channel), body.pushStock, body.pushPrice)
    db.commit()
    return _view(db, biz, channel)


class ItemIn(BaseModel):
    sku: Optional[str] = Field(default=None, max_length=40)
    ignored: bool = False


@router.put("/channels/{channel}/items/{item_id}")
def link_item(channel: LiveChannel, item_id: int, body: ItemIn, biz: Business = Depends(current_business), db: Session = Depends(get_db)):
    result = connections.link(db, connections.owned(db, biz.id, channel), item_id, (body.sku or "").strip() or None, body.ignored)
    db.commit()
    return {**_view(db, biz, channel), **result}


class ResolveIn(BaseModel):
    use: Literal["ours", "theirs"]


@router.post("/channels/{channel}/items/{item_id}/resolve")
def resolve_item(channel: LiveChannel, item_id: int, body: ResolveIn, user: User = Depends(current_user), biz: Business = Depends(current_business),
                 db: Session = Depends(get_db)):
    connections.resolve(db, connections.owned(db, biz.id, channel), item_id, body.use, user)
    db.commit()
    return _view(db, biz, channel)


# --------------------------------------------------------------------------- events and scheduling

@router.post("/channels/{channel}/events")
async def events(channel: LiveChannel, request: Request):
    """A channel tells us something changed. The signature is checked on the exact bytes it sent."""
    body = await request.body()
    a = registry.get(channel)
    event = a.verify_event(request.headers, body) if a and len(body) <= MAX_EVENT_BYTES else None
    if event is None:
        return JSONResponse({"error": {"code": "bad_signature", "message": "Not accepted."}}, status_code=401)
    connection_id = await run_in_threadpool(_store_event, channel, event)
    if connection_id:
        await run_in_threadpool(channel_sync.wake, [connection_id])
    return Response(status_code=200)


def _store_event(channel: str, event) -> Optional[str]:
    with dbmod.SessionLocal() as db:
        c = db.scalar(select(ChannelConnection).where(ChannelConnection.channel == channel, ChannelConnection.shop_id == event.shop_id)
                      .order_by(ChannelConnection.status != "active", ChannelConnection.updated_at.desc()).limit(1))
        if c is None:
            return None  # nothing is kept about this shop, so there is nothing to do
        if c.status != "active" and event.kind not in channel_sync.PRIVATE:
            return None  # the next connection reads the orders themselves
        db.add(WebhookEvent(business_id=c.business_id, connection_id=c.id, channel=channel, event_id=event.event_id[:120], topic=event.topic[:60],
                            data={**event.data, "kind": event.kind}))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return None  # the same event again
        return c.id


@router.api_route("/cron/channel-sync", methods=["GET", "POST"])
def cron_channel_sync(request: Request, connection: Optional[str] = Query(default=None, max_length=40)):
    """Syncs what is due. Any scheduler may call this with "Authorization: Bearer <CRON_SECRET>"."""
    if not settings.cron_secret:
        raise ApiError(503, "cron_not_configured", "Set CRON_SECRET to enable scheduled syncs.")
    if not hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {settings.cron_secret}".encode()):
        raise ApiError(401, "unauthorized", "Invalid cron secret.")
    if connection:
        return {"status": channel_sync.run(dbmod.SessionLocal, connection, "change") or "busy"}
    return channel_sync.run_due(dbmod.SessionLocal)
