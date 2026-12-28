"""A signed-in person's own account: download their data, or delete the account for good."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import SESSION_COOKIE, current_user
from ..errors import ApiError
from ..models import ChannelConnection, User
from ..security import verify_password
from ..services import account, app_codes, connections, google_auth, login_guard
from ..validation.password import MAX_LENGTH as PASSWORD_MAX
from .activity import _cell

log = logging.getLogger("ecommind.account")
router = APIRouter(prefix="/api/auth/account", tags=["account"])  # under /api/auth, so responses are never cached


class DeleteIn(BaseModel):
    email: str = Field(max_length=400)
    # One of these: a fresh proof that this is the owner, not someone at an unlocked computer.
    password: str | None = Field(default=None, max_length=PASSWORD_MAX)
    googleCredential: str | None = Field(default=None, max_length=4096)
    # The desktop app confirms with Google through the browser (services/app_codes.py).
    appCode: str | None = Field(default=None, max_length=100)
    appVerifier: str | None = Field(default=None, max_length=128)


def own_account(user: User = Depends(current_user)) -> User:
    if user.is_demo:
        raise ApiError(403, "demo_account", "This is a demo workspace. It is deleted automatically within 24 hours.")
    return user


@router.get("/export")
def export(user: User = Depends(own_account), db: Session = Depends(get_db)):
    return Response(account.export_zip(db, user, _cell), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="ecommind-my-data.zip"'})


@router.post("/delete", status_code=204)
def delete(body: DeleteIn, request: Request, user: User = Depends(own_account), db: Session = Depends(get_db)):
    """Erase the account and everything in it, at once and for good."""
    if body.email.strip().lower() != user.email.lower():
        raise ApiError(422, "email_mismatch", "That isn't this account's email address.", field="email")
    if body.googleCredential:
        if not user.google_sub or str(google_auth.verify_id_token(body.googleCredential)["sub"]) != user.google_sub:
            raise ApiError(403, "wrong_google_account", f"That's a different Google account. Choose {user.email}.", field="google")
    elif body.appCode and body.appVerifier:
        if app_codes.use(db, body.appCode, body.appVerifier, app_codes.CONFIRM).id != user.id:
            db.commit()  # the code is spent either way
            raise ApiError(403, "wrong_google_account", f"That's a different Google account. Choose {user.email}.", field="google")
    elif body.password:
        # The same guessing limits as sign-in, so a stolen session can't be used to work out the password.
        ip = login_guard.client_ip(request)
        login_guard.ensure_allowed(db, user.email_canonical, ip)
        ok = verify_password(body.password, user.password_hash)
        login_guard.record(db, user.email_canonical, ip, success=ok)
        if not ok:
            raise ApiError(403, "wrong_password", "That password isn't right.", field="password")
    else:
        raise ApiError(422, "proof_required", "Enter your password or confirm with Google to delete your account.")
    user_id = user.id
    if user.business:  # end EcomMind's access to connected stores too, while the tokens still exist
        for c in db.scalars(select(ChannelConnection).where(ChannelConnection.business_id == user.business.id)).all():
            connections.give_back(db, c)
    account.delete_account(db, user)
    db.commit()
    log.info("account deleted id=%s", user_id)
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response
