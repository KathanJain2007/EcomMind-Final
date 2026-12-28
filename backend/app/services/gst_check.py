"""Checking a seller's GSTIN on GST records, and the seller's word that the registration is theirs.

Business.gstin_status:
  format_validated  well formed, never checked
  active            GST records say Active
  inactive          on GST records, but cancelled, suspended or anything else that isn't Active
  not_found         GST records have no such number
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..integrations import gst_records
from ..models import Business, LoginAttempt
from . import login_guard
from .ledger import log_activity

KEY = "gst:check"
# Each check costs EcomMind money.
PER_BUSINESS, PER_SITE = 5, 200
DAY = timedelta(days=1)

_FILLER = {"private", "pvt", "limited", "ltd", "llp", "opc", "company", "co", "the", "and", "of", "m", "s", "ms"}


def forget(biz: Business) -> None:
    """The number changed, so nothing known about the old one applies."""
    biz.gst_record_status = biz.gst_legal_name = biz.gst_trade_name = biz.gst_taxpayer_type = None
    biz.gst_checked_at = biz.gst_confirmed_at = None


def _words(name: str | None) -> set[str]:
    return set(re.findall(r"[^\W_]+", (name or "").lower())) - _FILLER


def same_name(ours: str, *theirs: str | None) -> bool:
    """A hint for the seller, never a decision: one name holds every meaningful word of the other."""
    mine = _words(ours)
    return any(mine and w and (mine <= w or w <= mine) for w in map(_words, theirs))


def _use_one(db: Session, biz: Business) -> None:
    who = f"business:{biz.id}"
    if login_guard.count_recent(db, KEY, who, DAY) >= PER_BUSINESS:
        raise ApiError(429, "too_many_gst_checks", f"You can check a GSTIN {PER_BUSINESS} times a day. Try again tomorrow.")
    everyone = db.scalar(select(func.count()).select_from(LoginAttempt).where(
        LoginAttempt.email_canonical == KEY, LoginAttempt.at > datetime.now(timezone.utc) - DAY)) or 0
    if everyone >= PER_SITE:
        raise ApiError(429, "gst_checks_busy", "EcomMind has reached its GST checks for today. Try again tomorrow.")
    login_guard.note(db, KEY, who)


def check(db: Session, biz: Business) -> Business:
    """Ask GST records about this business's number and keep the answer. Commits."""
    gstin = biz.gstin
    if not gstin:
        raise ApiError(409, "gstin_missing", "Add your GSTIN first.")
    if not gst_records.configured():
        raise ApiError(503, "gst_check_off", "GST record checks aren't turned on yet.")
    _use_one(db, biz)
    db.commit()  # counted before asking, and no transaction stays open while we wait
    try:
        found = gst_records.look_up(gstin)
    except gst_records.LookupFailed as e:
        raise ApiError(502, "gst_check_failed", "GST records aren't answering right now. Try again in a few minutes."
                       if e.why == "later" else "GST record checks aren't working right now. We need to fix this on our side.") from None
    biz = db.scalar(select(Business).where(Business.id == biz.id).execution_options(populate_existing=True))
    if biz is None or biz.gstin != gstin:
        raise ApiError(409, "gstin_changed", "The GSTIN changed while it was being checked. Check it again.")
    confirmed = biz.gst_confirmed_at if found and found.legal_name == biz.gst_legal_name else None
    forget(biz)
    biz.gst_checked_at = datetime.now(timezone.utc)
    if found is None:
        biz.gstin_status = "not_found"
    else:
        biz.gstin_status = "active" if found.status.lower() == "active" else "inactive"
        biz.gst_record_status, biz.gst_legal_name = found.status, found.legal_name
        biz.gst_trade_name, biz.gst_taxpayer_type = found.trade_name, found.taxpayer_type
        biz.gst_confirmed_at = confirmed  # the seller already said this holder is them
    db.commit()
    return biz


def confirm(db: Session, biz: Business, gstin: str) -> Business:
    """The seller says the registration they were shown is theirs. ``gstin`` is the one they were looking at."""
    if biz.gstin != gstin or biz.gstin_status != "active":
        raise ApiError(409, "gstin_not_active", "Check your GSTIN on GST records first. It has to be active.")
    if not biz.gst_confirmed_at:
        biz.gst_confirmed_at = datetime.now(timezone.utc)
        log_activity(db, biz.id, agent="GST check", action="You confirmed that the GST registration is yours", status="info")
        db.commit()
    return biz


def out(biz: Business) -> dict:
    """What the owner sees about the check."""
    checked = biz.gst_checked_at.isoformat() if biz.gst_checked_at else None
    return {
        "available": gst_records.configured(), "checkedAt": checked, "recordStatus": biz.gst_record_status,
        "legalName": biz.gst_legal_name, "tradeName": biz.gst_trade_name, "taxpayerType": biz.gst_taxpayer_type,
        "nameMatches": same_name(biz.name, biz.gst_legal_name, biz.gst_trade_name) if biz.gst_legal_name else None,
        "confirmedAt": biz.gst_confirmed_at.isoformat() if biz.gst_confirmed_at else None,
    }


def note_for(biz: Business) -> str | None:
    if not biz.gstin:
        return None
    return {
        "active": "Found active on GST records.",
        "inactive": f"GST records show this GSTIN as {biz.gst_record_status}, not Active.",
        "not_found": "GST records have no such GSTIN. Check the number for a typing mistake.",
    }.get(biz.gstin_status or "", "Format validated only. EcomMind hasn't checked this GSTIN on GST records.")
