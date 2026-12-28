"""WhatsApp Cloud API: one template message out, taps and delivery reports back.

Checked against Meta's documentation on 2026-12-28:
  sending     developers.facebook.com/documentation/business-messaging/whatsapp/templates/utility-templates/utility-templates
  events      .../whatsapp/webhooks/create-webhook-endpoint, .../webhooks/reference/messages/button and /status
  errors      .../whatsapp/support/error-codes
  prices      .../whatsapp/pricing (INR rate card of 1 October 2026)

A person may hide their number from businesses behind a username. Their taps then arrive without a number, so an
answer is matched by the message it belongs to and never by who sent it.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from ..config import settings
from .channels import base

log = logging.getLogger("ecommind.whatsapp")

VERSION = "v27.0"
TIMEOUT = httpx.Timeout(12.0, connect=6.0)
# Paise per delivered message to an Indian number, before tax, rounded up to whole paise (₹0.115 and ₹0.8631).
RATES = {"utility": 12, "marketing": 87}
RATE = RATES["utility"]
PRICES_CHECKED = "1 October 2026"

# The one template, in both languages. Meta must approve it before anything can be sent (README.md says how to submit
# it, and Meta doesn't allow a value at the very start or end). Change the wording here and at Meta together: this copy is only for the preview and the instructions.
TEMPLATE = "cod_order_check"
TEXTS = {
    "en": {"body": "Hello from {{shop}}. You ordered {{item}} and chose to pay {{amount}} in cash on delivery. "
                   "Please tell us if we should send it.",
           "footer": "Sent through EcomMind. Reply STOP to end messages.", "confirm": "Confirm", "cancel": "Cancel"},
    "hi": {"body": "नमस्ते, यह संदेश {{shop}} की ओर से है। आपने {{item}} ऑर्डर किया है और डिलीवरी पर {{amount}} नकद देना चुना है। "
                   "कृपया बताएं कि हम इसे भेजें या नहीं।",
           "footer": "EcomMind के ज़रिए भेजा गया। बंद करने के लिए STOP लिखें।", "confirm": "पुष्टि करें", "cancel": "रद्द करें"},
}
STOP = {"stop", "unsubscribe", "stop all", "बंद", "बंद करें", "रोकें"}
START = {"start"}

BAD_NUMBER = {131021, 131026, 131030}
NOT_NOW = {1, 2, 4, 80007, 130429, 131000, 131016, 131048, 131056, 133004}


class NotSent(Exception):
    """WhatsApp refused, so the customer got nothing. why: number | later | site"""

    def __init__(self, why: str, code: Optional[int] = None):
        super().__init__(why)
        self.why, self.code = why, code


class Unsure(Exception):
    """No clear answer, so the message may have gone out. Sending it again could reach the customer twice."""


def configured() -> bool:
    return bool(settings.whatsapp_token and settings.whatsapp_phone_id and settings.whatsapp_app_secret and settings.whatsapp_verify_token)


def why_not(code: Optional[int]) -> str:
    return "number" if code in BAD_NUMBER else "later" if code in NOT_NOW else "site"


def clean(text: str, limit: int) -> str:
    """A template value can't hold line breaks, tabs or long runs of spaces."""
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def preview(language: str, shop: str, item: str, amount: str) -> dict:
    t = TEXTS[language]
    body = t["body"].replace("{{shop}}", clean(shop, 60)).replace("{{item}}", clean(item, 120)).replace("{{amount}}", amount)
    return {**t, "body": body}


def send(to: str, *, language: str, shop: str, item: str, amount: str, message_id: str) -> str:
    """Send the template and return WhatsApp's id for the message. ``message_id`` comes back with every tap and report."""
    values = {"shop": clean(shop, 60), "item": clean(item, 120), "amount": amount}
    button = lambda i, answer: {"type": "button", "sub_type": "quick_reply", "index": str(i),  # noqa: E731
                                "parameters": [{"type": "payload", "payload": f"cod:{message_id}:{answer}"}]}
    body = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "template", "biz_opaque_callback_data": message_id,
            "template": {"name": TEMPLATE, "language": {"code": language}, "components": [
                {"type": "body", "parameters": [{"type": "text", "parameter_name": k, "text": v} for k, v in values.items()]},
                button(0, "confirm"), button(1, "cancel")]}}
    try:
        with httpx.Client(timeout=TIMEOUT, transport=base.transport, follow_redirects=False) as client:
            r = client.post(f"https://graph.facebook.com/{VERSION}/{settings.whatsapp_phone_id}/messages", json=body,
                            headers={"Authorization": f"Bearer {settings.whatsapp_token}"})
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise NotSent("later") from None
    except httpx.HTTPError:
        raise Unsure from None
    try:
        d = r.json()
    except ValueError:
        d = {}
    d = d if isinstance(d, dict) else {}
    if r.status_code == 200:
        try:
            return str(d["messages"][0]["id"])[:200]
        except (KeyError, IndexError, TypeError):
            raise Unsure from None
    code = (d.get("error") or {}).get("code") if isinstance(d.get("error"), dict) else None
    code = code if isinstance(code, int) else None
    if code is None and r.status_code >= 500:
        raise Unsure
    why = "later" if r.status_code == 429 else why_not(code)
    if why == "site":  # the code says what to fix. Meta's message can name the number, so it stays out of the log
        log.error("WhatsApp refused a message: HTTP %s, code %s", r.status_code, code)
    raise NotSent(why, code)


# ------------------------------------------------------------------ events

def genuine(signature: str, body: bytes) -> bool:
    if not settings.whatsapp_app_secret:
        return False
    ours = "sha256=" + hmac.new(settings.whatsapp_app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(ours.encode(), signature.encode())


@dataclass
class Report:
    """How a message is doing."""
    message_id: Optional[str]  # ours
    outside_id: str
    status: str  # sent | delivered | read | failed
    at: datetime
    code: Optional[int] = None
    category: Optional[str] = None
    person: Optional[str] = field(default=None, repr=False)


@dataclass
class Tap:
    message_id: str
    outside_id: Optional[str]
    answer: str  # confirm | cancel
    at: datetime


@dataclass
class Word:
    """STOP or START, typed by a customer. Nothing else they write is read or kept."""
    stop: bool
    phone: Optional[str] = field(default=None, repr=False)
    person: Optional[str] = field(default=None, repr=False)


PAYLOAD = re.compile(r"cod:([A-Z]+-[0-9A-F]+):(confirm|cancel)")


def _dicts(value: Any) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _at(value: Any) -> datetime:
    now = datetime.now(timezone.utc)
    try:
        return min(datetime.fromtimestamp(int(value), timezone.utc), now)
    except (TypeError, ValueError, OverflowError, OSError):
        return now


def read_events(payload: Any) -> list:
    """What this notification says about messages from our own number. Anything unknown is left out."""
    out: list = []
    for entry in _dicts((payload or {}).get("entry") if isinstance(payload, dict) else None):
        for change in _dicts(entry.get("changes")):
            v = change.get("value")
            if change.get("field") != "messages" or not isinstance(v, dict):
                continue
            if str((v.get("metadata") or {}).get("phone_number_id")) != settings.whatsapp_phone_id:
                continue
            for s in _dicts(v.get("statuses")):
                if s.get("status") not in ("sent", "delivered", "read", "failed") or not s.get("id"):
                    continue
                code = next((e.get("code") for e in _dicts(s.get("errors"))), None)
                out.append(Report(s.get("biz_opaque_callback_data"), str(s["id"])[:200], s["status"], _at(s.get("timestamp")),
                                  code if isinstance(code, int) else None, (s.get("pricing") or {}).get("category"), s.get("recipient_user_id")))
            for m in _dicts(v.get("messages")):
                if m.get("type") == "button":
                    hit = PAYLOAD.fullmatch(str((m.get("button") or {}).get("payload")))
                    if hit:
                        out.append(Tap(hit[1], (m.get("context") or {}).get("id"), hit[2], _at(m.get("timestamp"))))
                elif m.get("type") == "text":
                    word = str((m.get("text") or {}).get("body")).strip().strip(".!।").lower()
                    if word in STOP | START:
                        out.append(Word(word in STOP, m.get("from"), m.get("from_user_id")))
    return out
