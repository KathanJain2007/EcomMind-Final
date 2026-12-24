"""The site owner's list of registered users. Read-only, and open to one account only (see deps.is_admin)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_admin
from ..models import Business, User

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(current_admin)])


@router.get("/users")
def list_users(q: str = Query(default="", max_length=200), page: int = Query(default=1, ge=1, le=100_000),
               pageSize: int = Query(default=25, ge=1, le=100), db: Session = Depends(get_db)):
    """Real accounts, newest first. Demo workspaces are left out: they share one sample address and expire."""
    real = User.is_demo.is_(False)
    count = lambda *where: db.scalar(select(func.count(User.id)).where(real, *where)) or 0  # noqa: E731
    match = [real]
    if term := q.strip():
        match.append(or_(User.email.icontains(term, autoescape=True), User.name.icontains(term, autoescape=True),
                         Business.name.icontains(term, autoescape=True)))
    base = select(User, Business).outerjoin(Business, Business.owner_id == User.id).where(*match)
    rows = db.execute(base.order_by(User.created_at.desc(), User.id.desc()).offset((page - 1) * pageSize).limit(pageSize)).all()
    return {
        "summary": {"total": count(), "google": count(User.google_sub.is_not(None)), "verified": count(User.email_verified.is_(True)),
                    "last7Days": count(User.created_at >= datetime.now(timezone.utc) - timedelta(days=7))},
        "total": db.scalar(select(func.count()).select_from(base.with_only_columns(User.id).subquery())) or 0,
        "page": page, "pageSize": pageSize,
        # Named fields only: password hashes, Google IDs and GSTINs never leave the server.
        "users": [{"id": u.id, "name": u.name, "email": u.email, "emailVerified": u.email_verified, "googleLinked": bool(u.google_sub),
                   "business": b.name if b else None, "onboarded": bool(b and b.onboarded), "createdAt": u.created_at.isoformat()}
                  for u, b in rows],
    }
