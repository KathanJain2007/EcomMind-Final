"""What Meta calls about WhatsApp messages, and the scheduled run. Sellers use /api/cod/whatsapp."""
from __future__ import annotations

import hmac
import json

from fastapi import APIRouter, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from .. import db as dbmod
from ..config import settings
from ..errors import ApiError
from ..integrations import whatsapp as wa
from ..services import whatsapp as svc

router = APIRouter(prefix="/api", tags=["whatsapp"])
MAX_BYTES = 3 * 1024 * 1024  # far more than a batch of notifications needs


@router.get("/whatsapp/events")
def verify(mode: str = Query(default="", alias="hub.mode"), token: str = Query(default="", alias="hub.verify_token"),
           challenge: str = Query(default="", alias="hub.challenge", max_length=200)):
    """Meta checks the address when it is entered in the app's settings."""
    if mode == "subscribe" and settings.whatsapp_verify_token and hmac.compare_digest(token.encode(), settings.whatsapp_verify_token.encode()):
        return PlainTextResponse(challenge)
    return JSONResponse({"error": {"code": "forbidden", "message": "Not accepted."}}, status_code=403)


@router.post("/whatsapp/events")
async def events(request: Request):
    """Delivery reports and customers' answers. The signature is checked on the exact bytes Meta sent."""
    body = await request.body()
    if len(body) > MAX_BYTES or not wa.genuine(request.headers.get("x-hub-signature-256", ""), body):
        return JSONResponse({"error": {"code": "bad_signature", "message": "Not accepted."}}, status_code=401)
    try:
        payload = json.loads(body)
    except ValueError:
        return Response(status_code=200)
    if await run_in_threadpool(_take, payload):
        await run_in_threadpool(svc.wake)
    return Response(status_code=200)


def _take(payload: object) -> bool:
    with dbmod.SessionLocal() as db:
        svc.take(db, payload)
        db.commit()
        return svc.anything_due(db)


@router.api_route("/cron/whatsapp", methods=["GET", "POST"])
def cron(request: Request):
    """Sends what is due. Any scheduler may call this with "Authorization: Bearer <CRON_SECRET>"."""
    if not settings.cron_secret:
        raise ApiError(503, "cron_not_configured", "Set CRON_SECRET to enable scheduled messages.")
    if not hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {settings.cron_secret}".encode()):
        raise ApiError(401, "unauthorized", "Invalid cron secret.")
    return svc.run_due(dbmod.SessionLocal)
