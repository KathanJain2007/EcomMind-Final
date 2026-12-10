"""Locks out password guessing without letting a stranger lock out the owner.

Every password sign-in is recorded. Three limits apply, all inside a sliding
window (settings.login_window_minutes):

1. One address from one network (IP): after LOGIN_MAX_FAILURES wrong passwords,
   that network can't try that address again until the oldest failure ages
   out, even with the right password, so guessing gains nothing. Someone
   guessing from their own connection only locks themselves out.
2. One network, any addresses: a looser limit stops one machine trying many
   accounts.
3. One address, all networks: a much higher limit catches guessing spread over
   many machines. It does not apply on a network where the account has signed in
   successfully in the last KNOWN_NETWORK_DAYS days, so the owner's usual
   connection keeps working while it is under attack. Google sign-in and
   password reset stay open either way.

The records live in the database because serverless functions keep nothing in
memory between requests. Unknown and real addresses are counted the same way,
so the lockout doesn't reveal which email addresses have accounts.
"""
from __future__ import annotations

import math
import os
from datetime import datetime, timedelta, timezone

from fastapi import Request
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session

from ..config import settings
from ..errors import ApiError
from ..models import LoginAttempt

# A successful sign-in from a network is remembered this long, so that network is trusted under limit 3.
KNOWN_NETWORK_DAYS = 30
# Marks a password reset: it proves inbox access, so every earlier failure for the address stops counting.
RESET_IP = "reset"


def client_ip(request: Request) -> str:
    # On Vercel the platform sets these; elsewhere a client could forge them, so use the socket address.
    if os.environ.get("VERCEL"):
        forwarded = request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for", "").split(",")[0]
        if forwarded.strip():
            return forwarded.strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _wait_seconds(db: Session, where, limit: int, since: datetime) -> float:
    """Seconds until the limit frees up, given failures matching `where` after `since`, or 0."""
    fails = db.scalars(select(LoginAttempt.at).where(where, LoginAttempt.success.is_(False), LoginAttempt.at > since)
                       .order_by(LoginAttempt.at.desc()).limit(limit)).all()
    if len(fails) < limit:
        return 0
    unlock = _aware(fails[-1]) + timedelta(minutes=settings.login_window_minutes)
    return max(0.0, (unlock - datetime.now(timezone.utc)).total_seconds())


def _last_success(db: Session, where) -> datetime | None:
    last = db.scalar(select(func.max(LoginAttempt.at)).where(where, LoginAttempt.success.is_(True)))
    return _aware(last) if last else None


def ensure_allowed(db: Session, email_canonical: str, ip: str) -> None:
    now = datetime.now(timezone.utc)
    since = now - timedelta(minutes=settings.login_window_minutes)
    for_email = LoginAttempt.email_canonical == email_canonical
    reset = _last_success(db, and_(for_email, LoginAttempt.ip == RESET_IP))

    def after(*moments: datetime | None) -> datetime:
        return max([since, *[m for m in moments if m]])

    # 1. This address from this network. A success here (or a reset) starts the count again.
    pair = and_(for_email, LoginAttempt.ip == ip)
    wait = _wait_seconds(db, pair, settings.login_max_failures, after(_last_success(db, pair), reset))
    # 2. This network, any address. Every failure counts, so signing in to one's own account can't reset it.
    wait = max(wait, _wait_seconds(db, LoginAttempt.ip == ip, settings.login_max_failures_per_ip, since))
    # 3. This address, all networks, except on a network the owner has signed in from recently.
    known = _last_success(db, pair)
    if not (known and known > now - timedelta(days=KNOWN_NETWORK_DAYS)):
        last_ok = _last_success(db, for_email)
        wait = max(wait, _wait_seconds(db, for_email, settings.login_max_failures_per_account, after(last_ok)))
    if wait > 0:
        minutes = max(1, math.ceil(wait / 60))
        raise ApiError(429, "too_many_attempts",
                       f"Too many failed sign-in attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}, "
                       "or reset your password.", headers={"Retry-After": str(math.ceil(wait))})


def record(db: Session, email_canonical: str, ip: str, success: bool) -> None:
    now = datetime.now(timezone.utc)
    db.add(LoginAttempt(email_canonical=email_canonical, ip=ip, success=success, at=now))
    _prune(db, now)
    db.commit()


def _prune(db: Session, now: datetime) -> None:
    # Failures and rate-limit counters only matter for a day; successful sign-ins are kept longer to recognise
    # the owner's networks. Counter keys such as "signup:attempt" never contain "@", unlike a real address.
    day_ago = now - timedelta(days=1)
    db.execute(delete(LoginAttempt).where(or_(
        and_(LoginAttempt.success.is_(False), LoginAttempt.at < day_ago),
        and_(~LoginAttempt.email_canonical.contains("@"), LoginAttempt.at < day_ago),
        LoginAttempt.at < now - timedelta(days=KNOWN_NETWORK_DAYS),
    )))


def count_recent(db: Session, key: str, ip: str, within: timedelta) -> int:
    """How many times `key` was noted for this network recently (a per-network rate limit)."""
    since = datetime.now(timezone.utc) - within
    return db.scalar(select(func.count()).select_from(LoginAttempt).where(
        LoginAttempt.email_canonical == key, LoginAttempt.ip == ip, LoginAttempt.at > since)) or 0


def note(db: Session, key: str, ip: str) -> None:
    """Counts one use of `key` from this network. Stored as a success so it never adds to the sign-in lockouts."""
    now = datetime.now(timezone.utc)
    db.add(LoginAttempt(email_canonical=key, ip=ip, success=True, at=now))
    _prune(db, now)


def clear(db: Session, email_canonical: str) -> None:
    """A password reset proves inbox access, so earlier failures stop counting."""
    db.add(LoginAttempt(email_canonical=email_canonical, ip=RESET_IP, success=True, at=datetime.now(timezone.utc)))
