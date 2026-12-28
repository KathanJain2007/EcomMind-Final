"""Closing an account: erase everything kept about one person, and the copy of it they can take first."""
from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import datetime

from sqlalchemy import LargeBinary, delete, select
from sqlalchemy.orm import Session

from ..models import AgentRun, AuthSession, Base, Business, EmailVerification, LoginAttempt, Mandate, Negotiation, NegotiationMessage, User, WhatsAppSettings
from ..seed import clear_store

README = """Your EcomMind data

Each CSV file is one kind of record and opens in Excel or Google Sheets.
- Amounts are whole paise: 125000 means Rs 1,250.00.
- Times are in UTC. India is 5 hours 30 minutes ahead.
- Product photos and dispute evidence are listed in stored_files.csv, but the files themselves aren't included.
- Customers' phone numbers are kept encrypted and aren't included. customer_asks.csv has their last four digits,
  and where each customer agreed to be messaged.
- A customer's address typed for a courier is kept encrypted until the courier is booked, and isn't included either.
"""


def delete_account(db: Session, user: User) -> None:
    """Remove a user, their business and every record belonging to either. Does not commit.

    Rows are deleted table by table rather than left to ON DELETE CASCADE, because some of them point at each
    other without one (a deal at its supplier). tests/test_account.py fails if a new table is forgotten."""
    for biz_id in db.scalars(select(Business.id).where(Business.owner_id == user.id)).all():
        clear_store(db, biz_id)
        for model in (Mandate, AgentRun, WhatsAppSettings):
            db.execute(delete(model).where(model.business_id == biz_id))
        db.execute(delete(Business).where(Business.id == biz_id))
    for model in (AuthSession, EmailVerification):
        db.execute(delete(model).where(model.user_id == user.id))
    # Sign-in attempts hold the email address and network, and aren't linked to the account.
    db.execute(delete(LoginAttempt).where(LoginAttempt.email_canonical == user.email_canonical))
    db.execute(delete(User).where(User.id == user.id))


def _value(v):
    if isinstance(v, datetime):
        return v.isoformat()
    return json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v


def export_zip(db: Session, user: User, cell) -> bytes:
    """Every record of this user's business as one CSV per table. ``cell`` makes text safe for spreadsheets."""
    biz_id = db.scalar(select(Business.id).where(Business.owner_id == user.id))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        def add(name: str, headers: list[str], rows) -> None:
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(headers)
            w.writerows([cell(_value(v)) for v in r] for r in rows)
            z.writestr(f"{name}.csv", "\ufeff" + buf.getvalue())  # the BOM makes Excel read Hindi text and the rupee sign correctly

        z.writestr("README.txt", README)
        add("account", ["name", "email", "email_verified", "signs_in_with_google", "created_at"],
            [[user.name, user.email, user.email_verified, bool(user.google_sub), user.created_at]])
        for table in Base.metadata.sorted_tables:
            if table.name == Business.__tablename__:
                where = table.c.id == biz_id
            elif table.name == NegotiationMessage.__tablename__:
                where = table.c.negotiation_id.in_(select(Negotiation.id).where(Negotiation.business_id == biz_id))
            elif "business_id" in table.c:
                where = table.c.business_id == biz_id
            else:
                continue
            cols = [c for c in table.c if c.name not in ("business_id", "user_id", "owner_id") and not isinstance(c.type, LargeBinary)
                    and not c.name.endswith(("_enc", "_hash"))]  # sealed access to a store, and one-time values
            rows = db.execute(select(*cols).where(where)).all()
            if rows:
                add(table.name, [c.name for c in cols], rows)
    return out.getvalue()
