"""The desktop app: Google sign-in through the browser, and which installers are published."""
from __future__ import annotations

import logging
import re

import httpx
from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..errors import ApiError
from ..models import User
from ..services import app_codes, google_auth
from .auth import _start_session, google_account, user_out

log = logging.getLogger("ecommind.desktop")
router = APIRouter(tags=["desktop"])

RELEASES = "https://github.com/KathanJain2007/EcomMind-Final/releases/latest/download"
# The update feed each build publishes, and the installer people download.
INSTALLERS = {"mac": ("latest-mac.yml", "EcomMind-mac.dmg"), "windows": ("latest.yml", "EcomMind-windows.exe")}
transport: httpx.BaseTransport | None = None  # tests replace this


class CodeIn(BaseModel):
    credential: str = Field(min_length=20, max_length=4096)
    challenge: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    confirm: bool = False


class SessionIn(BaseModel):
    code: str = Field(min_length=20, max_length=100)
    verifier: str = Field(min_length=43, max_length=128)
    remember: bool = True


@router.post("/api/auth/desktop/code")
def code(body: CodeIn, db: Session = Depends(get_db)):
    """In the browser, after Google: a one-time code for the app that opened this page."""
    if body.confirm:  # proving who you are must never create or link an account
        user = db.scalar(select(User).where(User.google_sub == str(google_auth.verify_id_token(body.credential)["sub"])))
        if not user:
            raise ApiError(403, "wrong_google_account", "That Google account isn't linked to an EcomMind account.")
    else:
        user, _created = google_account(db, body.credential)
    value = app_codes.issue(db, user, body.challenge, app_codes.CONFIRM if body.confirm else app_codes.SIGN_IN)
    db.commit()
    return {"code": value}


@router.post("/api/auth/desktop/session")
def session(body: SessionIn, response: Response, db: Session = Depends(get_db)):
    """In the app: swap the code for a signed-in session."""
    user = app_codes.use(db, body.code, body.verifier, app_codes.SIGN_IN)
    _start_session(db, response, user, body.remember)
    log.info("desktop sign-in user id=%s", user.id)
    return user_out(user, user.business)


def _published(client: httpx.Client, feed: str, installer: str) -> dict | None:
    try:
        r = client.get(f"{RELEASES}/{feed}")
    except httpx.HTTPError:
        return None
    version = re.search(r"^version: ['\"]?([\w.-]+)", r.text, re.M) if r.status_code == 200 else None
    return {"version": version.group(1), "url": f"{RELEASES}/{installer}"} if version else None


@router.get("/api/desktop/release")
def release(response: Response):
    """The published installers, or null for a platform that has none yet."""
    with httpx.Client(timeout=4, follow_redirects=True, transport=transport) as client:
        found = {name: _published(client, *files) for name, files in INSTALLERS.items()}
    # Shared by every visitor, so GitHub is asked at most once every few minutes.
    response.headers["Cache-Control"] = f"public, max-age=0, s-maxage={600 if all(found.values()) else 60}"
    return found
