"""One-time codes that carry a Google sign-in from the browser to the desktop app.

Google refuses to sign people in inside app windows, so the app opens the normal browser. The app
first makes a random secret (the verifier) and gives the browser only its SHA-256 (the challenge).
After Google confirms who it is, the browser hands the app a code through an ecommind:// link. The
code is worthless without the verifier, which never left the app, so another program that catches
the link can't use it (this is PKCE, RFC 7636)."""
from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..models import EmailVerification, User
from ..security import token_hash

SIGN_IN = "app"
CONFIRM = "app_confirm"  # proves it's the owner for something sensitive; can't be used to sign in
MINUTES = 5


def challenge_for(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def _hash(code: str, challenge: str) -> str:
    return token_hash(f"{code}.{challenge}")


def issue(db: Session, user: User, challenge: str, purpose: str) -> str:
    """A fresh code tied to the app that asked. Replaces any earlier unused one. The caller commits."""
    code = secrets.token_urlsafe(32)
    db.execute(delete(EmailVerification).where(EmailVerification.user_id == user.id, EmailVerification.purpose == purpose))
    db.add(EmailVerification(user_id=user.id, code_hash=_hash(code, challenge), purpose=purpose,
                             expires_at=datetime.now(timezone.utc) + timedelta(minutes=MINUTES)))
    return code


def use(db: Session, code: str, verifier: str, purpose: str) -> User:
    """The account a code was issued for. Deleting the row is what makes it single-use."""
    match = (EmailVerification.code_hash == _hash(code, challenge_for(verifier)), EmailVerification.purpose == purpose,
             EmailVerification.expires_at > datetime.now(timezone.utc))
    user = db.scalar(select(User).join(EmailVerification, EmailVerification.user_id == User.id).where(*match))
    if not user or db.execute(delete(EmailVerification).where(*match)).rowcount != 1:
        raise ApiError(400, "app_code_invalid", "That sign-in has expired. Choose Continue with Google again.")
    return user
