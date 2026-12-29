"""EcomMind API — run with:  uvicorn app.main:app --reload --port 8000  (from backend/)."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, Response

from . import db as dbmod
from . import errors
from .config import settings
from .migrations import migrate
from .routers import account, activity, admin, agent, analytics, approvals, auth, business, catalogue, channels, cod, desktop, escrow, festivals, finance, imports, marketplace, places, pricing, reports, rfq, shipping, store, whatsapp
from .seed import seed_network
from .services import channel_sync, push_queue

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
# httpx logs every address it calls at INFO, and some channels take a one-time code in the address.
logging.getLogger("httpx").setLevel(logging.WARNING)
# Request bodies and cookies are never logged; uvicorn's access log only prints method, path and status.


def init_db() -> None:
    migrate(dbmod.engine)
    with dbmod.SessionLocal() as s:
        seed_network(s)


def _add_security_headers(request: Request, response: Response) -> Response:
    h = response.headers
    h.setdefault("X-Content-Type-Options", "nosniff")  # stops browsers MIME-sniffing a response into another type
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
    if request.url.path.startswith(("/api/auth", "/api/admin", "/api/channels", "/api/shipping")):
        h["Cache-Control"] = "no-store"  # session and account data must never sit in a shared cache
    if settings.cookie_secure:
        h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="EcomMind API", version="0.1.0", lifespan=lifespan)
    errors.install(app)
    app.add_middleware(CORSMiddleware, allow_origins=[settings.frontend_origin], allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])

    @app.middleware("http")
    async def security_headers(request, call_next):
        return _add_security_headers(request, await call_next(request))

    @app.middleware("http")
    async def send_updates(request, call_next):
        """Stock or a price changed in this request: update connected stores now, not at the next scheduled sync."""
        box: set = set()
        mark = push_queue.wanted.set(box)
        try:
            response = await call_next(request)
        finally:
            push_queue.wanted.reset(mark)
        if box:
            await run_in_threadpool(channel_sync.wake, box)
        return response

    # Unexpected crashes are answered by Starlette's outermost error layer, which sits outside
    # the middleware above. This handler builds that 500 so it carries the same headers.
    # Starlette still re-raises the error afterwards, so it is logged as before.
    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, _exc: Exception):
        return _add_security_headers(request, PlainTextResponse("Internal Server Error", status_code=500))

    for r in (auth.router, account.router, desktop.router, business.router, places.router, store.router, rfq.router, escrow.router, pricing.router, marketplace.router, channels.router, approvals.router, imports.router, analytics.router, activity.router, agent.router, festivals.router, finance.router, reports.router, catalogue.router, cod.router, whatsapp.router, shipping.router, admin.router):
        app.include_router(r)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    return app


app = create_app()
