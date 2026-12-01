"""Locks out password guessing.

Every password sign-in is recorded. After LOGIN_MAX_FAILURES wrong passwords
for one Gmail address within the window, that address can't sign in with a
password until the oldest failure ages out, even with the right password, so
guessing gains nothing. A looser per-IP limit stops one machine trying many
addresses. The records live in the database because serverless functions keep
nothing in memory between requests.

Unknown and real addresses are counted the same way, so the lockout doesn't
reveal which Gmail addresses have accounts.
"""
from __future__ import annotations

import math
import os
from datetime import datetime, timedelta, timezone

from fastapi import Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..errors import ApiError
from ..models import LoginAttempt


def client_ip(request: Request) -> str:
    # On Vercel the platform sets these; elsewhere a client could forge them, so use the socket address.
    if os.environ.get("VERCEL"):
        forwarded = request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for", "").split(",")[0]
        if forwarded.strip():
            return forwarded.strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _blocked_for(db: Session, column, value: str, limit: int, since: datetime, reset_on_success: bool) -> float:
    """Seconds until a new attempt is allowed, or 0. For an address, only failures after its last success count;
    for an IP every failure counts, so signing in to one's own account can't reset it."""
    last_ok = db.scalar(select(func.max(LoginAttempt.at)).where(column == value, LoginAttempt.success.is_(True))) if reset_on_success else None
    start = max(since, _aware(last_ok)) if last_ok else since
    fails = db.scalars(select(LoginAttempt.at).where(column == value, LoginAttempt.success.is_(False), LoginAttempt.at > start)
                       .order_by(LoginAttempt.at.desc()).limit(limit)).all()
    if len(fails) < limit:
        return 0
    unlock = _aware(fails[-1]) + timedelta(minutes=settings.login_window_minutes)
    return max(0.0, (unlock - datetime.now(timezone.utc)).total_seconds())


def ensure_allowed(db: Session, email_canonical: str, ip: str) -> None:
    since = datetime.now(timezone.utc) - timedelta(minutes=settings.login_window_minutes)
    wait = max(_blocked_for(db, LoginAttempt.email_canonical, email_canonical, settings.login_max_failures, since, True),
               _blocked_for(db, LoginAttempt.ip, ip, settings.login_max_failures_per_ip, since, False))
    if wait > 0:
        minutes = max(1, math.ceil(wait / 60))
        raise ApiError(429, "too_many_attempts",
                       f"Too many failed sign-in attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}, "
                       "or reset your password.", headers={"Retry-After": str(math.ceil(wait))})


def record(db: Session, email_canonical: str, ip: str, success: bool) -> None:
    now = datetime.now(timezone.utc)
    db.add(LoginAttempt(email_canonical=email_canonical, ip=ip, success=success, at=now))
    db.execute(delete(LoginAttempt).where(LoginAttempt.at < now - timedelta(days=1)))
    db.commit()


def clear(db: Session, email_canonical: str) -> None:
    """A password reset proves inbox access, so earlier failures stop counting."""
    db.add(LoginAttempt(email_canonical=email_canonical, ip="reset", success=True, at=datetime.now(timezone.utc)))
