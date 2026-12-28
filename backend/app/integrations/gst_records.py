"""Look a GSTIN up on GST records, through gstinapi.in (a paid service that asks a licensed GST Suvidha Provider).

Checked against https://www.gstinapi.in/docs on 2026-12-28. The GST portal's own search needs a captcha, so a program
can't use it. Only the GSTIN is sent: nothing about the seller's EcomMind account.

A result shows that the number exists and who holds it. It doesn't show that the person asking is that holder.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from ..config import settings
from .channels import base

log = logging.getLogger("ecommind.gst")

URL = "https://www.gstinapi.in/v1/gstin/"
TIMEOUT = httpx.Timeout(15.0, connect=6.0)


class LookupFailed(Exception):
    """No answer about the number. why: later (busy or down) | site (our key or credits)"""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


@dataclass(frozen=True)
class Record:
    status: str  # as GST records word it: Active, Cancelled, Suspended ...
    legal_name: str
    trade_name: Optional[str]
    taxpayer_type: Optional[str]


def configured() -> bool:
    return bool(settings.gst_check_key)


def _text(v: Any, limit: int) -> Optional[str]:
    return (" ".join(v.split())[:limit] or None) if isinstance(v, str) else None


def look_up(gstin: str) -> Optional[Record]:
    """The registration, or None when GST records have no such number."""
    try:
        with httpx.Client(timeout=TIMEOUT, transport=base.transport, follow_redirects=False) as client:
            r = client.get(URL + gstin, headers={"x-api-key": settings.gst_check_key})
    except httpx.HTTPError:
        raise LookupFailed("later") from None
    try:
        body = r.json()
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}
    # A 404 without the service's own error shape is a wrong address or a proxy, not an answer about the number.
    if r.status_code == 404 and body.get("success") is False:
        return None
    if r.status_code != 200:
        if r.status_code == 429 or r.status_code >= 500:
            raise LookupFailed("later")
        log.error("The GST lookup service refused a request: HTTP %s", r.status_code)  # 401 key, 402 credits, 403 account
        raise LookupFailed("site")
    d = body.get("data")
    d = d if body.get("success") is True and isinstance(d, dict) else {}
    status, legal = _text(d.get("status"), 40), _text(d.get("legal_name"), 200)
    if d.get("gstin") != gstin or not status or not legal:
        log.error("The GST lookup service sent an answer that can't be read")
        raise LookupFailed("later")
    return Record(status, legal, _text(d.get("trade_name"), 200), _text(d.get("taxpayer_type"), 60))
