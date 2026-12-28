"""Shiprocket, which books couriers. Checked against apidocs.shiprocket.in on 28 Dec 2026.

There is no test mode: assigning a tracking number (AWB) charges the seller's wallet, and asking for a pickup sends a real
courier. Reading is free. Three facts keep a booking from happening twice:

* creating an order again with the same ``order_id`` returns the first one
* a shipment that has an AWB refuses another, unless ``status: "reassign"`` is sent, which this file never does
* after an unclear answer the shipment itself can be read

An access token lasts ten days and can't be renewed, only replaced by signing in again. This file never touches the database.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from .channels import base
from .channels.base import AccessLost, ChannelError, Refused, TryLater, paise

NAME = "Shiprocket"
BASE = "https://apiv2.shiprocket.in/v1/external"
TOKEN_LIFE = timedelta(days=9)  # a day less than it really lasts
IST = timezone(timedelta(hours=5, minutes=30))
BATCH = 50  # tracking numbers in one request
TEST_AWB = "123456"  # in the test Shiprocket sends when a webhook is saved

# What each shipment status means for the parcel. An unknown one leaves the stage as it was.
STAGES = {
    **dict.fromkeys((1, 2, 3, 4, 5, 13, 15, 19, 20, 27), "waiting"),  # booked, not with the courier yet
    **dict.fromkeys((6, 18, 22, 23, 38, 39, 42), "moving"),
    17: "out", 21: "attempt",
    **dict.fromkeys((9, 14, 40, 41, 46, 74, 78), "coming_back"),
    7: "delivered", 10: "back",
    **dict.fromkeys((12, 24, 25, 44, 76), "lost"),
}
CANCELLED = (8, 45)


class Unsure(ChannelError):
    """The booking request was sent, but whether it worked isn't known."""


@dataclass
class Rate:
    courier_id: int
    name: str
    price: int  # paise, everything included
    days: Optional[int]
    by: Optional[str]
    rating: Optional[float]
    charged_g: Optional[int]  # the weight the price is for
    back: Optional[int]  # paise for the trip back if it can't be delivered
    recommended: bool = False


@dataclass
class Booked:
    awb: str
    courier: str
    charge: Optional[int]


@dataclass
class Seen:
    awb: Optional[str]
    courier: Optional[str]
    status: Optional[int]
    charge: Optional[int]


@dataclass
class Track:
    status: int
    label: str
    at: Optional[datetime]
    note: str = ""
    url: Optional[str] = None


@dataclass
class Place:
    name: str
    city: str
    pincode: str
    primary: bool = False


@dataclass
class Parcel:
    """Everything Shiprocket needs to create an order. Holds a customer's address, so it is never logged."""
    reference: str
    placed_at: datetime
    pickup: str
    cod: bool
    value: int  # paise
    customer: dict = field(repr=False)
    email: str = field(repr=False)  # the seller's own: customers' addresses aren't known here
    items: list[dict] = field(default_factory=list)
    weight_g: int = 0
    size: tuple[int, int, int] = (0, 0, 0)
    eway_bill: Optional[str] = None


def _say(body: Any) -> str:
    """Shiprocket's own reason, without long numbers: they can be a phone number."""
    text = ""
    if isinstance(body, dict):
        errors = body.get("errors")
        if isinstance(errors, dict) and errors:
            first = next(iter(errors.values()))
            text = str(first[0] if isinstance(first, list) and first else first)
        text = text or str(body.get("message") or body.get("error") or "")
    text = re.sub(r"\d{8,}", "…", re.sub(r"\s+", " ", text)).strip()[:180]
    return f"Shiprocket said: {text}" if text else "Shiprocket refused, without saying why."


def _ask(method: str, path: str, token: str, **kw) -> dict:
    r = base.call(NAME, method, f"{BASE}{path}", headers={"Authorization": f"Bearer {token}"}, **kw)
    if r.status_code == 401:
        raise AccessLost("Shiprocket no longer accepts the saved sign-in. Connect it again.")
    if r.status_code == 403:
        raise Refused("Shiprocket doesn't let this API user do that. Give it the Orders, Shipments, Courier and Settings modules there.")
    if r.status_code == 204:
        return {}
    body = base.answer(NAME, r)
    if r.status_code >= 400:
        raise Refused(_say(body))
    return body if isinstance(body, dict) else {}


def sign_in(email: str, password: str) -> str:
    r = base.call(NAME, "POST", f"{BASE}/auth/login", json={"email": email, "password": password})
    body = base.answer(NAME, r)
    token = body.get("token") if isinstance(body, dict) else None
    if r.status_code >= 400 or not token:
        raise AccessLost("Shiprocket didn't accept this email and password. Use the API user's, not your own sign-in.")
    return str(token)


def pickup_places(token: str) -> list[Place]:
    data = _ask("GET", "/settings/company/pickup", token).get("data") or {}
    rows = data.get("shipping_address") if isinstance(data, dict) else None
    return [Place(str(a["pickup_location"]), str(a.get("city") or ""), str(a.get("pin_code") or ""), bool(a.get("is_primary_location")))
            for a in rows or [] if a.get("pickup_location") and re.fullmatch(r"[1-9]\d{5}", str(a.get("pin_code") or ""))]


def balance(token: str) -> Optional[int]:
    data = _ask("GET", "/account/details/wallet-balance", token).get("data") or {}
    return paise(data.get("balance_amount")) if isinstance(data, dict) else None


def _whole(value: Any) -> Optional[int]:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def rates(token: str, *, origin: str, to: str, weight_g: int, cod: bool, value: int, size: Optional[tuple[int, int, int]] = None) -> list[Rate]:
    """Every courier that takes this parcel, cheapest first. Empty when none does."""
    params: dict[str, Any] = {"pickup_postcode": origin, "delivery_postcode": to, "weight": f"{weight_g / 1000:.3f}", "cod": int(cod),
                              "declared_value": base.rupees(value)}
    if size:
        params.update(length=size[0], breadth=size[1], height=size[2])
    body = _ask("GET", "/courier/serviceability/", token, params=params)
    if body.get("status") == 400:
        raise Refused(_say(body))
    data = body.get("data") or {}
    best, out = data.get("recommended_courier_company_id") if isinstance(data, dict) else None, []
    for c in (data.get("available_courier_companies") if isinstance(data, dict) else None) or []:
        price, cid = paise(c.get("rate")), _whole(c.get("courier_company_id"))
        if not price or price <= 0 or not cid or c.get("blocked"):
            continue
        weight = c.get("charge_weight")
        out.append(Rate(cid, str(c.get("courier_name") or f"Courier {cid}")[:80], price, _whole(c.get("estimated_delivery_days")), str(c.get("etd") or "") or None,
                        round(float(c["rating"]), 1) if isinstance(c.get("rating"), (int, float)) else None,
                        round(float(weight) * 1000) if isinstance(weight, (int, float)) and weight > 0 else None, paise(c.get("rto_charges")), cid == best))
    return sorted(out, key=lambda r: (r.price, r.days or 99))


def create(token: str, p: Parcel) -> tuple[str, str, Optional[str]]:
    """(order, shipment, AWB if the account assigns one by itself). Safe to repeat: the same reference gives the same order."""
    c = p.customer
    body = {
        "order_id": p.reference, "order_date": p.placed_at.astimezone(IST).strftime("%Y-%m-%d %H:%M"), "pickup_location": p.pickup,
        "billing_customer_name": c["name"], "billing_last_name": "", "billing_address": c["line1"], "billing_address_2": c.get("line2") or "",
        "billing_city": c["city"], "billing_pincode": c["pincode"], "billing_state": c["state"], "billing_country": "India",
        "billing_email": p.email, "billing_phone": c["phone"], "shipping_is_billing": 1, "order_items": p.items,
        "payment_method": "COD" if p.cod else "Prepaid", "sub_total": float(base.rupees(p.value)),
        "length": p.size[0], "breadth": p.size[1], "height": p.size[2], "weight": p.weight_g / 1000,
        **({"ewaybill_no": p.eway_bill} if p.eway_bill else {}),
    }
    a = _ask("POST", "/orders/create/adhoc", token, json=body)
    if not a.get("order_id") or not a.get("shipment_id"):
        raise Refused(_say(a))
    return str(a["order_id"]), str(a["shipment_id"]), str(a.get("awb_code") or "") or None


def assign(token: str, shipment: str, courier_id: int) -> Booked:
    """Book the courier. This is the call that costs money. ``Refused`` means nothing was booked."""
    try:
        a = _ask("POST", "/courier/assign/awb", token, json={"shipment_id": shipment, "courier_id": courier_id, "is_return": 0})
    except TryLater as e:
        raise Unsure(e.message) from None
    except Refused as e:
        if re.search(r"already assigned", e.message, re.I):
            raise Unsure(e.message) from None
        raise
    data = (a.get("response") or {}).get("data") if isinstance(a.get("response"), dict) else None
    data = data if isinstance(data, dict) else {}
    why = str(data.get("awb_assign_error") or a.get("message") or a.get("error") or "")
    if a.get("awb_assign_status") == 1 and data.get("awb_code"):
        return Booked(str(data["awb_code"]), str(data.get("courier_name") or ""), paise(data.get("freight_charges")) or None)
    if a.get("awb_assign_status") != 0 or re.search(r"already assigned", why, re.I):
        raise Unsure("Shiprocket's answer didn't say whether the courier was booked.")
    if a.get("status_code") == 350:
        raise Refused("Your Shiprocket wallet doesn't have enough money. Recharge it there, then book again.")
    raise Refused(_say({"message": why}))


def look(token: str, shipment: str) -> Seen:
    d = _ask("GET", f"/shipments/{shipment}", token).get("data") or {}
    if not isinstance(d, dict) or not d:
        raise TryLater("Shiprocket couldn't find this parcel just now.", 120)
    ch = d.get("charges") if isinstance(d.get("charges"), dict) else {}
    charge = next((v for k in ("charged_weight_amount", "applied_weight_amount", "freight_charges") if (v := paise(ch.get(k)))), None)
    return Seen(str(d.get("awb") or "") or None, str(d.get("courier") or "") or None, _whole(d.get("status")), charge)


def ask_pickup(token: str, shipment: str) -> Optional[str]:
    """The day the courier comes (YYYY-MM-DD), when Shiprocket says so."""
    try:
        a = _ask("POST", "/courier/generate/pickup", token, json={"shipment_id": [shipment]})
    except Refused as e:
        if re.search(r"already in pickup queue", e.message, re.I):
            return None
        raise
    if a.get("pickup_status") == 0:
        raise Refused(_say(a))
    day = str((a.get("response") or {}).get("pickup_scheduled_date") or "") if isinstance(a.get("response"), dict) else ""
    return day[:10] if re.match(r"\d{4}-\d\d-\d\d", day) else None


def label(token: str, shipments: list[str]) -> tuple[str, list[str]]:
    """(address of one PDF with every label, shipments left out)."""
    a = _ask("POST", "/courier/generate/label", token, json={"shipment_id": shipments})
    url = str(a.get("label_url") or "")
    if not url.startswith("https://"):
        raise Refused(_say({"message": a.get("response") or a.get("message")}))
    return url, [str(x) for x in a.get("not_created") or []]


def cancel(token: str, awb: str) -> None:
    """Ask for the booking to be cancelled. Read the shipment to see whether it was: this can take a while."""
    a = _ask("POST", "/orders/cancel/shipment/awbs", token, json={"awbs": [awb]})
    if re.search(r"cannot|can't|can not", str(a.get("message") or ""), re.I):
        raise Refused(_say(a))


def cancel_order(token: str, order: str) -> None:
    _ask("POST", "/orders/cancel", token, json={"ids": [int(order)]})


def _time(value: Any) -> Optional[datetime]:
    """Shiprocket writes India time without saying so."""
    try:
        return datetime.strptime(str(value).strip()[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST).astimezone(timezone.utc)
    except ValueError:
        return None


def track(token: str, awbs: list[str]) -> dict[str, Track]:
    a = _ask("POST", "/courier/track/awbs", token, json={"awbs": awbs})
    out = {}
    for awb in awbs:
        t = (a.get(awb) or {}).get("tracking_data") if isinstance(a.get(awb), dict) else None
        status = _whole(t.get("shipment_status")) if isinstance(t, dict) else None
        if not status:
            continue
        scans = sorted(((at, s) for s in t.get("shipment_track_activities") or [] if (at := _time(s.get("date")))), key=lambda x: x[0])
        last = scans[-1][1] if scans else {}
        words = str(last.get("sr-status-label") or "")
        if words in ("", "NA"):
            words = str((t.get("shipment_track") or [{}])[0].get("current_status") or "")
        url = str(t.get("track_url") or "")
        out[awb] = Track(status, words.replace("_", " ").strip().capitalize()[:60], scans[-1][0] if scans else None,
                         re.sub(r"\d{8,}", "…", str(last.get("activity") or ""))[:160], url[:300] if url.startswith("https://") else None)
    return out


def webhook(token: str) -> Optional[str]:
    """The address Shiprocket sends updates to now, if that is switched on. Its answer also holds a secret, which is dropped here."""
    d = _ask("GET", "/settings/webhook/getWebhookUrl", token).get("data")
    return str(d.get("url") or "") or None if isinstance(d, dict) and d.get("is_active") else None


def set_webhook(token: str, url: str, key: str) -> None:
    """Replaces whatever address was there, so ``webhook`` is asked first. Shiprocket calls the new one before it answers."""
    a = _ask("POST", "/settings/webhook/storeUrl", token, json={"url": url, "key": key})
    if a.get("status") is not True:
        raise Refused("Shiprocket couldn't reach EcomMind to test the updates. Try again in a few minutes.")


def stop_webhook(token: str) -> None:
    _ask("PUT", "/settings/webhook/switch/false", token)
