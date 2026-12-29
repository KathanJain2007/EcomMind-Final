"""Booking couriers for orders the seller ships, on the seller's own Shiprocket account.

A parcel (models.Shipment) goes through these states:

  draft       address, weight and size are saved; the seller compares live prices
  approval    the booking is above the seller's mandate and waits in the approval queue
  ready       the seller agreed to a courier and a highest price; nothing has been spent yet
  booking     the courier has been asked for. Only this step costs money
  booked      there is a tracking number. ``stage`` follows the parcel until it is delivered or back
  cancelling  the seller changed their mind before pickup; the courier has to confirm
  cancelled   nothing stands any more, and the order can be booked again

Why an order can't be charged twice: it has at most one parcel that stands (a unique key in the database), a second
click finds that parcel already on its way, "booking" is saved before the request leaves, and after an unclear answer
the parcel is read at Shiprocket before anything is sent again. Shiprocket itself refuses a second tracking number.

No agent books anything here: the seller confirms the courier and the price of every parcel, so "pause all agents"
doesn't stop it. The mandate's order limit and daily budget do apply.

No transaction is open while Shiprocket is asked. Each step is one short task that can be repeated, so if the server
stops, the next run carries on.
"""
from __future__ import annotations

import json
import logging
import re
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, Iterator, Optional, TypeVar

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from .. import db as dbmod
from ..config import settings
from ..deps import is_admin
from ..errors import ApiError
from ..integrations import marketplaces as mk, shiprocket as sr
from ..integrations.channels.base import AccessLost, ChannelError, Refused, TryLater, rupees
from ..models import Approval, Business, CourierAccount, MarketplaceOrder, Product, Shipment, User, utcnow
from ..security import new_id, token_hash
from . import background, cod, ledger, orders, token_box
from .ledger import get_mandate, log_activity
from .orders import inr

log = logging.getLogger("ecommind.shipping")
T = TypeVar("T")

AGENT = "Courier"
OWN_LABELS = ("amazon", "flipkart", "meesho")  # marketplaces that give the seller a label of their own
EWAY_FROM = 50_000_00  # goods above this need an e-way bill in most states
MOST_AT_ONCE = 20  # parcels in one booking
KEEP_DRAFT = timedelta(days=30)  # an address that was typed and never used
FOLLOW = timedelta(days=60)  # how long a parcel is followed
CHECK_CHARGE = timedelta(days=3)  # couriers weigh parcels again, and the charge can change after delivery
SIGN_INS, SIGN_IN_WINDOW = 5, timedelta(minutes=15)
TRIES = 5
WAITS = (0, 20, 60, 180, 600, 1800, 3600)  # seconds before each new try
STEP = 26.0  # seconds one step can take when Shiprocket is slow
EVERY = {"waiting": 3, "moving": 4, "out": 1, "attempt": 3, "coming_back": 12, "lost": 24}  # hours between looks
WORK = ("ready", "booking", "booked", "cancelling")
RANK = {"waiting": 0, "moving": 1, "out": 2, "attempt": 2, "coming_back": 3, "lost": 3, "delivered": 4, "back": 4}
ORDER_GONE = "The order was cancelled. Cancel the courier too, or the parcel is still charged."
STUCK = "Shiprocket hasn't said whether this courier was booked. Look in your Shiprocket account, then check again."


class NotConnected(AccessLost):
    """There is no account to use, so signing in again won't help."""


class Gone(Exception):
    """The parcel changed or was deleted while Shiprocket was being asked."""


# ------------------------------------------------------------------ the seller's account

def ready() -> bool:
    return token_box.ready()


def available(user: User) -> bool:
    """Until the site opens it to everyone only its owner can use it, to test. Never a demo: a booking is real."""
    return ready() and not user.is_demo and (settings.courier_open or is_admin(user))


def account(db: Session, business_id: int) -> Optional[CourierAccount]:
    a = db.get(CourierAccount, business_id)
    return a if a and a.status != "disconnected" else None


def _active(db: Session, business_id: int) -> CourierAccount:
    a = account(db, business_id)
    if not a:
        raise ApiError(409, "courier_not_connected", "Connect your Shiprocket account first.")
    if a.status != "active":
        raise ApiError(409, "courier_reconnect", a.last_error or "Connect your Shiprocket account again.")
    return a


def said(e: ChannelError) -> ApiError:
    """What Shiprocket answered, as an answer to the seller."""
    if isinstance(e, AccessLost):
        return ApiError(409, "courier_reconnect", e.message)
    if isinstance(e, Refused):
        return ApiError(422, "courier_refused", e.message)
    return ApiError(503, "courier_busy", e.message.replace("EcomMind will try again.", "Try again in a few minutes."))


def _hint(email: str) -> str:
    name, _, host = email.partition("@")
    return f"{name[:1]}***@{host}"[:80]


def connect(db: Session, biz: Business, user: User, email: str, password: str) -> None:
    if user.is_demo:
        raise ApiError(403, "demo_account", "This is a demo. Create a free account to connect a real courier.")
    if not available(user):
        raise ApiError(503, "courier_not_available", "Booking couriers isn't switched on yet on this site.")
    now = utcnow()
    a = db.get(CourierAccount, biz.id)
    if a is None:
        a = CourierAccount(business_id=biz.id, status="disconnected", tries=0)
        db.add(a)
    if not a.tried_at or a.tried_at < now - SIGN_IN_WINDOW:
        a.tries, a.tried_at = 0, now
    if a.tries >= SIGN_INS:
        raise ApiError(429, "too_many_attempts", "Too many sign-ins that didn't work. Try again in 15 minutes.")
    a.tries += 1
    db.commit()
    try:
        token = sr.sign_in(email, password)
        places = sr.pickup_places(token)
    except AccessLost as e:
        raise ApiError(422, "courier_sign_in", e.message, field="password") from None
    except ChannelError as e:
        raise said(e) from None
    a = db.get(CourierAccount, biz.id, populate_existing=True)
    if a is None:
        raise ApiError(409, "account_changed", "Your account changed in the meantime. Try again.")
    a.login_enc, a.login_hint = token_box.seal(json.dumps({"email": email, "password": password})), _hint(email)
    a.token_enc, a.token_expires_at = token_box.seal(token), utcnow() + sr.TOKEN_LIFE
    a.status, a.last_error, a.tries, a.connected_at = "active", None, 0, utcnow()
    kept = next((p for p in places if p.name == a.pickup_name), None)
    _use_place(a, kept or next((p for p in places if p.primary), places[0] if places else None))
    db.execute(update(Shipment).where(Shipment.business_id == biz.id, Shipment.state.in_(WORK), Shipment.closed_at.is_(None))
               .values(next_at=utcnow(), tries=0))
    log_activity(db, biz.id, agent="Seller", action="Connected Shiprocket", status="success",
                 detail="Couriers are booked only when you confirm one, and Shiprocket charges your own wallet there.")


def _use_place(a: CourierAccount, p: Optional[sr.Place]) -> None:
    a.pickup_name, a.pickup_pincode, a.pickup_city = (p.name[:80], p.pincode, p.city[:80]) if p else (None, None, None)


def account_live(db: Session, business_id: int) -> dict:
    """What only Shiprocket knows: the wallet and the pickup addresses."""
    a = _active(db, business_id)
    chosen = a.pickup_name
    db.commit()
    places = _asked(business_id, sr.pickup_places)
    return {"balance": _asked(business_id, sr.balance), "pickups": [{"name": p.name, "city": p.city, "pincode": p.pincode, "chosen": p.name == chosen} for p in places]}


def choose_pickup(db: Session, business_id: int, name: str) -> None:
    _active(db, business_id)
    db.commit()
    place = next((p for p in _asked(business_id, sr.pickup_places) if p.name == name), None)
    if not place:
        raise ApiError(404, "pickup_not_found", "Shiprocket doesn't have this pickup address any more.")
    _use_place(_active(db, business_id), place)


def disconnect(db: Session, business_id: int) -> None:
    a = account(db, business_id)
    if not a:
        raise ApiError(404, "not_connected", "No courier account is connected.")
    if db.scalar(select(Shipment.id).where(Shipment.business_id == business_id, Shipment.state.in_(("ready", "booking", "cancelling"))).limit(1)):
        raise ApiError(409, "booking_in_progress", "A courier is being booked or cancelled right now. Wait until that is done.")
    if a.hook_hash:
        db.commit()
        try:
            _with(dbmod.SessionLocal, business_id, sr.stop_webhook)
        except ChannelError:
            pass  # updates that still arrive are refused, because the token is gone
        a = db.get(CourierAccount, business_id, populate_existing=True)
    a.login_enc = a.token_enc = a.token_expires_at = a.login_hint = a.hook_hash = a.last_error = None
    a.status = "disconnected"
    db.execute(update(Shipment).where(Shipment.business_id == business_id).values(next_at=None))
    log_activity(db, business_id, agent="Seller", action="Disconnected Shiprocket", status="info",
                 detail="EcomMind deleted the sign-in. Parcels already booked carry on, but EcomMind no longer follows them.")


def set_updates(db: Session, business_id: int, on: bool, replace: bool, make_token: Callable[[], str]) -> None:
    """Have Shiprocket tell EcomMind as soon as a parcel moves. An account has room for one address, so another app's is
    replaced only when the seller says so."""
    a = _active(db, business_id)
    if not on:
        a.hook_hash = None
        db.commit()
        _asked(business_id, sr.stop_webhook)
        return
    if not settings.public_url.startswith("https://"):
        raise ApiError(503, "updates_not_available", "Live updates need the site's public address.")
    address = f"{settings.public_url}/api/courier/events"
    db.commit()
    now = _asked(business_id, sr.webhook)
    if now and now != address and not replace:
        raise ApiError(409, "updates_in_use", "Your Shiprocket account already sends its updates to another app. Turning this on stops them going there.")
    key = make_token()
    a = _active(db, business_id)
    before, a.hook_hash = a.hook_hash, token_hash(key)  # Shiprocket tries the address before it answers
    db.commit()
    try:
        _asked(business_id, lambda t: sr.set_webhook(t, address, key))
    except ApiError:
        _active(db, business_id).hook_hash = before
        db.commit()
        raise


def _token(factory: Callable[[], Session], business_id: int, fresh: bool = False) -> str:
    with factory() as db:
        a = account(db, business_id)
        if not a or a.status != "active":
            raise NotConnected((a and a.last_error) or "Connect your Shiprocket account first.")
        try:
            if not fresh and a.token_enc and a.token_expires_at and a.token_expires_at > utcnow():
                return token_box.open_(a.token_enc)
            login = json.loads(token_box.open_(a.login_enc))
        except token_box.Unreadable:
            raise AccessLost("EcomMind can't read the saved Shiprocket sign-in any more. Connect it again.") from None
    token = sr.sign_in(login["email"], login["password"])
    with factory() as db:
        a = account(db, business_id)
        if a:
            a.token_enc, a.token_expires_at = token_box.seal(token), utcnow() + sr.TOKEN_LIFE
            if not token_box.is_current(a.login_enc):
                a.login_enc = token_box.seal(json.dumps(login))
            db.commit()
    return token


def _with(factory: Callable[[], Session], business_id: int, ask: Callable[[str], T]) -> T:
    """One request to Shiprocket, signing in again once if the access has ended."""
    try:
        try:
            return ask(_token(factory, business_id))
        except NotConnected:
            raise
        except AccessLost:
            return ask(_token(factory, business_id, fresh=True))
    except NotConnected:
        raise
    except AccessLost as e:
        with factory() as db:
            a = account(db, business_id)
            if a and a.status == "active":
                a.status, a.last_error = "reconnect", e.message[:300]
                log_activity(db, business_id, agent=AGENT, action="Shiprocket needs you to sign in again", status="warning", detail=e.message)
                db.commit()
        raise


def _asked(business_id: int, ask: Callable[[str], T]) -> T:
    """The same, inside a seller's own request."""
    try:
        return _with(dbmod.SessionLocal, business_id, ask)
    except ChannelError as e:
        raise said(e) from None


# ------------------------------------------------------------------ one order's parcel

def _order(db: Session, business_id: int, order_id: str) -> MarketplaceOrder:
    o = db.get(MarketplaceOrder, order_id)
    if not o or o.business_id != business_id:
        raise ApiError(404, "order_not_found", "Order not found.")
    return o


def rows_of(db: Session, o: MarketplaceOrder) -> list[MarketplaceOrder]:
    """The rows of one customer order that still have to be sent."""
    if not o.outside_id:
        return [o]
    return list(db.scalars(select(MarketplaceOrder).where(
        MarketplaceOrder.business_id == o.business_id, MarketplaceOrder.channel == o.channel, MarketplaceOrder.outside_id == o.outside_id,
        MarketplaceOrder.status != "cancelled").order_by(MarketplaceOrder.id))) or [o]


def _key(o: MarketplaceOrder) -> str:
    return f"{o.channel}:{o.outside_id}" if o.outside_id else o.id


def standing(db: Session, o: MarketplaceOrder) -> Optional[Shipment]:
    return db.scalar(select(Shipment).where(Shipment.business_id == o.business_id, Shipment.open_key == _key(o)))


def blocked(rows: list[MarketplaceOrder]) -> Optional[str]:
    """Why this order can't be sent from here."""
    o = rows[0]
    if o.channel in OWN_LABELS:
        return f"{mk.CHANNELS[o.channel].name} gives you its own shipping label. Print it there."
    if any(r.fulfilled_by == "channel" for r in rows):
        return f"{mk.CHANNELS[o.channel].name} ships this order from its own warehouse."
    if any(r.status != "confirmed" for r in rows):
        return "This order has already been sent or closed."
    if any(r.issue == "oversold" for r in rows):
        return "No stock was taken for this order yet. Restock it first."
    return None


def suggested(db: Session, rows: list[MarketplaceOrder]) -> dict:
    """The parcel worked out from the products' own weight and size, where every product has them."""
    products = {p.sku: p for p in db.scalars(select(Product).where(Product.business_id == rows[0].business_id, Product.sku.in_([r.sku for r in rows])))}
    packed = [(products.get(r.sku), r.quantity) for r in rows]
    weight = sum(p.weight_g * n for p, n in packed) if all(p and p.weight_g for p, _ in packed) else None
    size = None
    if all(p and p.length_cm and p.width_cm and p.height_cm for p, _ in packed):  # one on top of the other
        size = (max(p.length_cm for p, _ in packed), max(p.width_cm for p, _ in packed), min(300, sum(p.height_cm * n for p, n in packed)))
    return {"weightG": weight, "lengthCm": size and size[0], "widthCm": size and size[1], "heightCm": size and size[2],
            "missing": [r.product_name for r, (p, _) in zip(rows, packed) if not (p and p.weight_g and p.length_cm and p.width_cm and p.height_cm)]}


def _address(s: Optional[Shipment]) -> Optional[dict]:
    try:
        return json.loads(token_box.open_(s.address_enc)) if s and s.address_enc else None
    except token_box.Unreadable:
        return None


def prepare(db: Session, business_id: int, order_id: str) -> dict:
    """What the seller sees before booking. The customer's number is never sent back, only its last digits."""
    o = _order(db, business_id, order_id)
    rows = rows_of(db, o)
    s = standing(db, o)
    address = _address(s) if s and s.state == "draft" else None
    parcel = suggested(db, rows)
    if s and s.weight_g:
        parcel.update(weightG=s.weight_g, lengthCm=s.length_cm, widthCm=s.width_cm, heightCm=s.height_cm)
    value = s.parcel_value if s and s.parcel_value else sum(r.gross_amount for r in rows)
    return {"orderId": o.id, "externalOrderId": o.external_order_id, "channelName": mk.CHANNELS[o.channel].name,
            "items": [{"name": r.product_name, "sku": r.sku, "quantity": r.quantity} for r in rows],
            "blocked": blocked(rows), "parcel": parcel, "payment": (s.payment if s else None) or o.payment_method, "value": value,
            "waitingForCustomer": any(r.confirmation == "needed" for r in rows), "ewayBill": s.eway_bill if s else None, "ewayFrom": EWAY_FROM,
            "address": {"name": (address or {}).get("name", ""), "line1": (address or {}).get("line1", ""), "line2": (address or {}).get("line2", ""),
                        "city": (address or {}).get("city") or o.customer_city or "", "state": (address or {}).get("state") or o.customer_state or "",
                        "pincode": (address or {}).get("pincode") or o.customer_pincode or "", "phoneLast4": s.phone_last4 if address else None},
            "shipment": out(s) if s else None}


def save(db: Session, business_id: int, order_id: str, *, address: dict, phone: Optional[str], weight_g: int, size: tuple[int, int, int],
         payment: str, value: int, eway_bill: Optional[str], remember: bool) -> Shipment:
    """Keep the address and the packed parcel, encrypted, until the courier is booked."""
    from .whatsapp import clean_phone
    a = _active(db, business_id)
    if not a.pickup_name:
        raise ApiError(409, "no_pickup", "Add a pickup address in Shiprocket, then choose it here.")
    o = _order(db, business_id, order_id)
    rows = rows_of(db, o)
    why = blocked(rows)
    if why:
        raise ApiError(409, "cannot_ship", why)
    s = standing(db, o)
    if s and s.state != "draft":
        raise ApiError(409, "already_booked", "This order already has a courier booking.")
    number = clean_phone(phone) if (phone or "").strip() else None
    if (phone or "").strip() and not number:
        raise ApiError(422, "invalid_phone", "Enter a 10-digit Indian mobile number.", field="phone")
    number = number[2:] if number else (_address(s) or {}).get("phone")
    if not number:
        raise ApiError(422, "invalid_phone", "The courier needs the customer's mobile number.", field="phone")
    if value >= EWAY_FROM and not eway_bill:
        raise ApiError(422, "eway_bill_needed", "Goods worth ₹50,000 or more need an e-way bill. Make one on ewaybillgst.gov.in and enter its number.", field="ewayBill")
    if s is None:
        s = Shipment(id=new_id("SHP"), business_id=business_id, open_key=_key(o), channel=o.channel, order_id=o.id, order_ids=[], state="draft")
        db.add(s)
    s.address_enc = token_box.seal(json.dumps({**address, "phone": number}))
    s.phone_last4, s.city, s.pincode = number[-4:], address["city"][:80], address["pincode"]
    s.order_ids, s.payment, s.parcel_value, s.eway_bill, s.error = [r.id for r in rows], payment, value, eway_bill, None
    s.weight_g, (s.length_cm, s.width_cm, s.height_cm) = weight_g, size
    if remember and len(rows) == 1 and rows[0].quantity == 1:
        p = db.scalar(select(Product).where(Product.business_id == business_id, Product.sku == rows[0].sku))
        if p and (p.weight_g, p.length_cm, p.width_cm, p.height_cm) != (weight_g, *size):
            p.weight_g, (p.length_cm, p.width_cm, p.height_cm) = weight_g, size
            log_activity(db, business_id, agent="Seller", action=f"Packed size saved: {p.name}", product=p.name, status="info",
                         detail=f"{weight_g:,} g · {size[0]} × {size[1]} × {size[2]} cm")
    db.flush()
    return s


# ------------------------------------------------------------------ prices

def rate_out(r: sr.Rate) -> dict:
    return {"courierId": r.courier_id, "name": r.name, "price": r.price, "days": r.days, "by": r.by, "rating": r.rating, "chargedG": r.charged_g,
            "returnPrice": r.back, "recommended": r.recommended}


def live_rates(db: Session, business_id: int, pincode: str, weight_g: int, is_cod: bool, value: int) -> list[dict]:
    origin = _active(db, business_id).pickup_pincode
    if not origin:
        raise ApiError(409, "no_pickup", "Add a pickup address in Shiprocket, then choose it here.")
    db.commit()
    return [rate_out(r) for r in _asked(business_id, lambda t: sr.rates(t, origin=origin, to=pincode, weight_g=weight_g, cod=is_cod, value=value))]


def quotes(db: Session, business_id: int, order_ids: list[str]) -> list[dict]:
    """Live prices for each order that is packed and addressed. One that isn't says what is missing."""
    a = _active(db, business_id)
    origin, todo, done = a.pickup_pincode, [], {}
    for oid in dict.fromkeys(order_ids):
        o = _order(db, business_id, oid)
        rows, s = rows_of(db, o), standing(db, o)
        q: dict[str, Any] = {"orderId": oid, "couriers": [], "problem": blocked(rows), "waitingForCustomer": any(r.confirmation == "needed" for r in rows),
                             "city": s.city if s else o.customer_city, "pincode": s.pincode if s else o.customer_pincode,
                             "productName": rows[0].product_name + (f" + {len(rows) - 1}" if len(rows) > 1 else "")}
        done[oid] = q
        if q["problem"]:
            q["code"] = "blocked"
        elif s and s.state != "draft":
            q.update(code="booked", problem="This order already has a courier booking.")
        elif not (s and s.address_enc and s.weight_g and origin):
            q.update(code="details", problem="Add the address and parcel size first.")
        else:
            todo.append((q, dict(origin=origin, to=s.pincode, weight_g=s.weight_g, cod=s.payment == "cod", value=s.parcel_value,
                                 size=(s.length_cm, s.width_cm, s.height_cm))))
    db.commit()
    end = time.monotonic() + 30
    for q, parcel in todo:
        if time.monotonic() > end:
            q.update(code="busy", problem="Shiprocket is slow right now. Ask for this price again.")
            continue
        try:
            q["couriers"] = [rate_out(r) for r in _with(dbmod.SessionLocal, business_id, lambda t: sr.rates(t, **parcel))]
            if not q["couriers"]:
                q.update(code="none", problem="No courier takes this parcel to that pincode.")
        except AccessLost as e:
            raise said(e) from None
        except ChannelError as e:
            q.update(code="busy" if isinstance(e, TryLater) else "refused", problem=said(e).message)
    return list(done.values())


# ------------------------------------------------------------------ agreeing to a booking

def book(db: Session, business_id: int, items: list[dict]) -> tuple[list[Shipment], Optional[Approval]]:
    """The seller agreed to these couriers and prices. Either every one of them is accepted or none is. A parcel that is
    already on its way through is returned as it is, so a second click books nothing."""
    a = _active(db, business_id)
    if not a.pickup_name:
        raise ApiError(409, "no_pickup", "Add a pickup address in Shiprocket, then choose it here.")
    found, new = [], []
    for it in items:
        o = _order(db, business_id, it["orderId"])
        s = standing(db, o)
        if s is None or (s.state == "draft" and not s.address_enc):
            raise ApiError(409, "not_prepared", f"Add the address and parcel size for order {o.id} first.")
        if s in found:
            continue
        found.append(s)
        if s.state != "draft":
            continue
        rows = rows_of(db, o)
        why = blocked(rows)
        if why:
            raise ApiError(409, "cannot_ship", f"Order {o.id}: {why}")
        waiting = any(r.confirmation == "needed" for r in rows)
        if waiting and not it.get("override"):
            raise ApiError(409, "confirmation_needed", f"Order {o.id} waits for the customer to confirm they want it. Confirm it first, or choose to send it anyway.",
                           details={"orderId": o.id})
        s.order_ids, s.unconfirmed = [r.id for r in rows], waiting
        s.courier_id, s.courier_name, s.quoted_price = it["courierId"], it["courierName"][:80], it["price"]
        new.append(s)
    if not new:
        return found, None
    total = sum(s.quoted_price for s in new)
    over = _over(db, business_id, max(s.quoted_price for s in new), total)
    now = utcnow()
    for s in new:
        s.state, s.next_at, s.agreed_at = ("approval", None, None) if over else ("ready", now, now)
        s.attempt, s.tries, s.error, s.charge_amount, s.outside_order, s.outside_shipment = s.attempt + 1, 0, None, None, None, None
        if s.unconfirmed:
            log_activity(db, business_id, agent="Seller", action=f"Sending COD order {s.order_id} without the customer's confirmation", status="warning", ref=s.order_id)
    db.flush()
    if not over:
        return found, None
    from . import approvals
    if not get_mandate(db, business_id).approval_above_limit:
        raise ApiError(403, "mandate_limit", f"{over} Raise the limit in Settings first.")
    what = f"{len(new)} parcels" if len(new) > 1 else f"order {new[0].order_id}"
    return found, approvals.queue(db, business_id, action_type="book_courier", title=f"Book couriers for {what}: {inr(total)}", agent_name=AGENT,
                                  description="; ".join(f"{s.order_id} with {s.courier_name} at {inr(s.quoted_price)}" for s in new)
                                  + ". Shiprocket charges your wallet there when you approve.",
                                  payload={"shipmentIds": [s.id for s in new]}, reasons=[over], financial_impact=-total)


def _over(db: Session, business_id: int, dearest: int, total: int) -> Optional[str]:
    m = get_mandate(db, business_id)
    left = max(0, m.daily_budget - ledger.budget_consumed_today(db, business_id))
    if dearest > m.max_order_value:
        return f"{inr(dearest)} is above your mandate's {inr(m.max_order_value)} per-order limit."
    return f"{inr(total)} is above the {inr(left)} left of today's mandate budget." if total > left else None


def approved(db: Session, business_id: int, ids: list[str]) -> dict:
    """The seller approved this spending in the queue. ``wake`` starts it once that is saved."""
    now, rows = utcnow(), _waiting(db, business_id, ids)
    if not rows:
        raise ApiError(409, "nothing_to_book", "These parcels no longer wait for approval.")
    for s in rows:
        s.state, s.next_at, s.agreed_at = "ready", now, now
    return {"shipmentIds": [s.id for s in rows]}


def declined(db: Session, business_id: int, ids: list[str]) -> None:
    for s in _waiting(db, business_id, ids):
        _to_draft(s, "You declined this booking.")


def _waiting(db: Session, business_id: int, ids: list[str]) -> list[Shipment]:
    return list(db.scalars(select(Shipment).where(Shipment.business_id == business_id, Shipment.id.in_(ids), Shipment.state == "approval")))


def _to_draft(s: Shipment, why: Optional[str]) -> None:
    s.state, s.error, s.next_at, s.tries = "draft", (why or "")[:300] or None, None, 0
    s.quoted_price = s.agreed_at = s.outside_order = s.outside_shipment = None


# ------------------------------------------------------------------ the steps

def run_due(factory: Callable[[], Session], budget: float = 50.0, only: Optional[Iterable[str]] = None) -> dict:
    """Do whatever is due, for every seller or for these parcels, until nothing is left or the time is up."""
    end, steps, ids = time.monotonic() + budget, 0, list(only) if only is not None else None
    if ids is None:
        with factory() as db:
            tidy(db)
            db.commit()
    while end - time.monotonic() > STEP:
        job = _claim(factory, ids)
        if job is None:
            break
        steps += 1
        sid, business_id, state = job
        try:
            _step(factory, sid, business_id, state)
        except Gone:
            pass
        except AccessLost:
            _later(factory, sid, None)  # connecting again starts it
        except ChannelError as e:
            _later(factory, sid, getattr(e, "seconds", 300))
        with factory() as db:
            db.execute(update(Shipment).where(Shipment.id == sid).values(busy_until=None))
            db.commit()
    return {"steps": steps, "outOfTime": end - time.monotonic() <= STEP}


def wake() -> None:
    background.start("/api/cron/courier", None, lambda: run_due(dbmod.SessionLocal))


def anything_due(db: Session, business_id: Optional[int] = None) -> bool:
    q = select(Shipment.id).where(Shipment.state.in_(WORK), Shipment.next_at <= utcnow())
    return db.scalar((q.where(Shipment.business_id == business_id) if business_id else q).limit(1)) is not None


def _claim(factory: Callable[[], Session], ids: Optional[list[str]]) -> Optional[tuple[str, int, str]]:
    now = utcnow()
    with factory() as db:
        q = select(Shipment).where(Shipment.state.in_(WORK), Shipment.next_at <= now, or_(Shipment.busy_until.is_(None), Shipment.busy_until < now))
        s = db.scalar((q if ids is None else q.where(Shipment.id.in_(ids))).order_by(Shipment.next_at).limit(1))
        if s is None:
            return None
        s.busy_until = now + timedelta(seconds=90)
        db.commit()
        return s.id, s.business_id, s.state


@contextmanager
def _open(factory: Callable[[], Session], sid: str, *states: str) -> Iterator[tuple[Session, Shipment]]:
    with factory() as db:
        s = db.get(Shipment, sid)
        if s is None or s.state not in states:
            raise Gone
        yield db, s
        db.commit()


def _later(factory: Callable[[], Session], sid: str, seconds: Optional[float]) -> None:
    with factory() as db:
        s = db.get(Shipment, sid)
        if s is None:
            return
        s.tries += 1
        s.next_at = utcnow() + timedelta(seconds=max(seconds, WAITS[min(s.tries, len(WAITS) - 1)])) if seconds is not None else None
        if seconds is None and s.state == "ready":  # nothing was spent: let the seller start again once the account works
            _to_draft(s, "Connect Shiprocket again, then book this parcel.")
        elif seconds is None:
            s.error = "Connect Shiprocket again, so EcomMind can finish this."
        elif s.state == "ready" and s.tries > TRIES:
            _to_draft(s, "Shiprocket didn't answer, so nothing was booked. Try again later.")
        elif s.state == "booking" and s.tries > TRIES + 3:
            s.next_at, s.error = None, STUCK
        elif s.state == "cancelling" and s.tries > TRIES + 3:
            s.state, s.error = "booked", "Shiprocket hasn't cancelled it yet. Check in your Shiprocket account."
        elif s.state == "booked" and s.booked_at < utcnow() - FOLLOW:
            s.closed_at, s.next_at = s.closed_at or utcnow(), None
        db.commit()


def _step(factory: Callable[[], Session], sid: str, business_id: int, state: str) -> None:
    ask = lambda fn: _with(factory, business_id, fn)  # noqa: E731
    if state == "ready":
        _start(factory, sid, ask)
    elif state == "booking":
        _find_out(factory, sid, ask)
    elif state == "cancelling":
        _finish_cancel(factory, sid, ask)
    else:
        with _open(factory, sid, "booked") as (_db, s):
            closed, pickup, shipment = s.closed_at, s.pickup, s.outside_shipment
        if closed:
            _last_charge(factory, sid, ask(lambda t: sr.look(t, shipment)))
        elif pickup == "wanted":
            _pickup(factory, sid, shipment, ask)
        else:
            _follow(factory, sid, business_id, ask)


def _start(factory: Callable[[], Session], sid: str, ask: Callable) -> None:
    """Check the price once more and create the order at Shiprocket. Then, as a step of its own, book the courier."""
    with _open(factory, sid, "ready") as (db, s):
        rows = [o for i in s.order_ids if (o := db.get(MarketplaceOrder, i))]
        address, acct, created = _address(s), account(db, s.business_id), s.outside_shipment
        why = None
        if not rows or any(o.status != "confirmed" for o in rows):
            why = "The order changed before the courier was booked, so nothing was booked."
        elif any(o.confirmation == "needed" for o in rows) and not s.unconfirmed:
            why = "The customer still has to confirm this order, so nothing was booked."
        elif not address or not acct or not acct.pickup_name:
            why = "The address or the pickup address is missing. Add it and book again."
        if why:
            _failed(db, s, why)
            db.commit()
            return
        try:
            email = json.loads(token_box.open_(acct.login_enc))["email"]
        except token_box.Unreadable:
            raise AccessLost("EcomMind can't read the saved Shiprocket sign-in any more. Connect it again.") from None
        size = (s.length_cm, s.width_cm, s.height_cm)
        origin, courier, most, name, is_cod = acct.pickup_pincode, s.courier_id, s.quoted_price, s.courier_name, s.payment == "cod"
        parcel = sr.Parcel(f"{s.id}-{s.attempt}", rows[0].created_at, acct.pickup_name, is_cod, s.parcel_value, address, email,
                           [{"name": o.product_name, "sku": o.sku, "units": o.quantity, "selling_price": float(rupees(o.gross_amount // o.quantity))} for o in rows],
                           s.weight_g, size, s.eway_bill)
        if created:
            s.state, s.tries, s.next_at = "booking", 0, utcnow() + timedelta(minutes=2)  # saved before it is sent
    if created:
        _assign(factory, sid, created, courier, ask)
        return
    now = next((r for r in ask(lambda t: sr.rates(t, origin=origin, to=address["pincode"], weight_g=parcel.weight_g, cod=is_cod, value=parcel.value, size=size))
                if r.courier_id == courier), None)
    if now is None or now.price > most:
        why = f"{name} doesn't take this parcel any more." if now is None else f"{name}'s price went up from {inr(most)} to {inr(now.price)}."
        with _open(factory, sid, "ready") as (db, s):
            _failed(db, s, f"{why} Nothing was booked. Compare the prices again.")
        return
    try:
        order, shipment, awb = ask(lambda t: sr.create(t, parcel))
    except Refused as e:
        with _open(factory, sid, "ready") as (db, s):
            _failed(db, s, f"{e.message} Nothing was booked.")
        return
    with _open(factory, sid, "ready") as (_db, s):
        s.outside_order, s.outside_shipment, s.next_at, s.tries = order, shipment, utcnow(), 0
        if awb:  # the seller's account books a courier for every new order by itself
            s.state = "booking"


def _assign(factory: Callable[[], Session], sid: str, shipment: str, courier: int, ask: Callable) -> None:
    try:
        b = ask(lambda t: sr.assign(t, shipment, courier))
    except sr.Unsure:
        with _open(factory, sid, "booking") as (_db, s):
            s.tries += 1
            s.next_at = utcnow() + timedelta(seconds=WAITS[min(s.tries, len(WAITS) - 1)])
            s.error = "Shiprocket's answer didn't arrive. EcomMind is checking whether the courier was booked."
        return
    except (Refused, AccessLost) as e:  # a clear no: nothing was spent
        with _open(factory, sid, "booking") as (db, s):
            order = s.outside_order
            _failed(db, s, f"{e.message} Nothing was booked.")
        _drop_order(ask, order)
        return
    with _open(factory, sid, "booking") as (db, s):
        _booked(db, s, b.awb, b.courier, b.charge)


def _find_out(factory: Callable[[], Session], sid: str, ask: Callable) -> None:
    """The answer to a booking is missing. Look before asking again."""
    with _open(factory, sid, "booking") as (_db, s):
        shipment, courier, tries = s.outside_shipment, s.courier_id, s.tries
    seen = ask(lambda t: sr.look(t, shipment))
    if seen.awb:
        with _open(factory, sid, "booking") as (db, s):
            _booked(db, s, seen.awb, seen.courier or "", seen.charge)
    elif tries >= TRIES:
        with _open(factory, sid, "booking") as (db, s):
            s.next_at, s.error = None, STUCK
            log_activity(db, s.business_id, agent=AGENT, action=f"Check the courier for order {s.order_id}", status="warning", detail=STUCK, ref=s.order_id)
    else:
        _assign(factory, sid, shipment, courier, ask)


def _failed(db: Session, s: Shipment, why: str) -> None:
    _to_draft(s, why)
    log_activity(db, s.business_id, agent=AGENT, action=f"No courier booked for order {s.order_id}", status="warning", detail=why, ref=s.order_id)


def _drop_order(ask: Callable, order: Optional[str]) -> None:
    """Don't leave an order without a courier behind in the seller's Shiprocket account."""
    try:
        if order:
            ask(lambda t: sr.cancel_order(t, order))
    except ChannelError:
        pass


def _booked(db: Session, s: Shipment, awb: str, courier: str, charge: Optional[int]) -> None:
    now = utcnow()
    agreed, s.charge_amount = s.quoted_price or 0, charge if charge is not None else s.quoted_price
    s.state, s.stage, s.label, s.awb, s.courier_name = "booked", "waiting", "Courier booked", awb[:40], (courier or s.courier_name or "Courier")[:80]
    s.booked_at, s.next_at, s.tries, s.error, s.pickup = now, now, 0, None, "wanted"
    s.address_enc = s.phone_last4 = None  # Shiprocket has them now
    charge_orders(db, s, s.charge_amount)
    more = f" That is {inr(s.charge_amount - agreed)} more than the price shown." if s.charge_amount > agreed else ""
    log_activity(db, s.business_id, agent=AGENT, action=f"Booked {s.courier_name} for order {s.order_id}", status="warning" if more else "success",
                 amount=s.charge_amount, detail=f"Tracking number {awb}. Shiprocket charged your wallet there.{more}", ref=s.order_id)
    if any(o.status == "cancelled" for o in _rows(db, s)):
        s.error = ORDER_GONE


def _pickup(factory: Callable[[], Session], sid: str, shipment: str, ask: Callable) -> None:
    try:
        day = ask(lambda t: sr.ask_pickup(t, shipment))
        done, why = "asked", None
    except Refused as e:
        day, done, why = None, "failed", f"The courier is booked, but no pickup was arranged. {e.message}"
    except TryLater:
        with _open(factory, sid, "booked") as (_db, s):
            if s.tries < TRIES:
                raise
        day, done, why = None, "failed", "The courier is booked, but Shiprocket didn't answer about the pickup. Ask for it again."
    with _open(factory, sid, "booked") as (db, s):
        s.pickup, s.pickup_on, s.tries, s.next_at = done, day, 0, utcnow() + timedelta(minutes=30)
        s.error = why[:300] if why else s.error
        if why:
            log_activity(db, s.business_id, agent=AGENT, action=f"Arrange the pickup for order {s.order_id}", status="warning", detail=why, ref=s.order_id)


# ------------------------------------------------------------------ the real charge

def _rows(db: Session, s: Shipment) -> list[MarketplaceOrder]:
    return [o for i in s.order_ids or [] if (o := db.get(MarketplaceOrder, i)) and o.business_id == s.business_id]


def charge_orders(db: Session, s: Shipment, amount: Optional[int]) -> None:
    """Put the real charge on the order in place of the estimate, shared by units over its rows to the last paisa.
    ``None`` puts the estimates back."""
    rows = _rows(db, s)
    units, seen, given = sum(o.quantity for o in rows), 0, 0
    for o in rows:
        if amount is None:
            if o.shipping_estimate is None:
                continue
            new, o.shipping_estimate = o.shipping_estimate, None
        else:
            if o.shipping_estimate is None:
                o.shipping_estimate = o.shipping_cost
            seen += o.quantity
            new = amount * seen // units - given
            given += new
        o.net_profit += o.shipping_cost - new
        o.shipping_cost = new


def _last_charge(factory: Callable[[], Session], sid: str, seen: sr.Seen) -> None:
    with _open(factory, sid, "booked") as (db, s):
        s.next_at = None
        if seen.charge and seen.charge != s.charge_amount:
            before, s.charge_amount = s.charge_amount or 0, seen.charge
            charge_orders(db, s, seen.charge)
            log_activity(db, s.business_id, agent=AGENT, action=f"Courier charge changed for order {s.order_id}", status="warning", amount=seen.charge, ref=s.order_id,
                         detail=f"{inr(before)} became {inr(seen.charge)}, usually because the courier weighed the parcel again. Your profit uses the new amount.")


# ------------------------------------------------------------------ following a parcel

def _follow(factory: Callable[[], Session], sid: str, business_id: int, ask: Callable) -> None:
    now = utcnow()
    with factory() as db:
        due = db.scalars(select(Shipment).where(Shipment.business_id == business_id, Shipment.state == "booked", Shipment.closed_at.is_(None), Shipment.awb.is_not(None),
                                                Shipment.pickup != "wanted", or_(Shipment.next_at <= now, Shipment.id == sid)).order_by(Shipment.next_at).limit(sr.BATCH)).all()
        awbs = {s.awb: s.id for s in due}
    found = ask(lambda t: sr.track(t, list(awbs)))
    for awb, one in awbs.items():
        try:
            with _open(factory, one, "booked") as (db, s):
                s.checked_at, s.tries = now, 0
                if awb in found:
                    apply(db, s, found[awb])
                if s.state == "booked" and not s.closed_at:
                    if s.booked_at < now - FOLLOW:
                        s.closed_at, s.next_at = now, None
                    else:
                        s.next_at = now + timedelta(hours=EVERY.get(s.stage or "waiting", 4))
        except Gone:
            continue


def apply(db: Session, s: Shipment, t: sr.Track) -> bool:
    """One update from the courier. Updates can come late, twice or out of order, so one that is older than what is
    known changes nothing, and nothing changes once the parcel has arrived."""
    if s.closed_at or s.state not in ("booked", "cancelling"):
        return False
    if t.status in sr.CANCELLED:
        _cancelled(db, s, "Shiprocket cancelled this booking.")
        return True
    stage = sr.STAGES.get(t.status)
    later = t.at and (s.last_event_at is None or t.at > s.last_event_at or (t.at == s.last_event_at and RANK.get(stage, 0) > RANK.get(s.stage, 0)))
    if not later:
        return False
    s.last_event_at, s.label, s.track_url = t.at, t.label or s.label, t.url or s.track_url
    if stage is None or stage == "waiting":
        return True
    s.stage = stage
    if s.state == "cancelling":
        s.state, s.error = "booked", "The courier already has the parcel, so it can't be cancelled."
    _move(db, s, "dispatch", t.at)
    if stage == "attempt":
        for o in _rows(db, s):
            try:
                cod.report_failure(db, o, reason_of(t.note), t.note)
            except ApiError:
                pass  # not sent, or the last failed attempt is still waiting for a decision
    elif stage == "coming_back":
        for o in _rows(db, s):
            cod.close_issues(db, o, "rto")
    elif stage == "delivered":
        _move(db, s, "deliver", t.at)
    elif stage == "back":  # stock returns now, not when the parcel turned round
        _move(db, s, "rto", t.at)
    elif stage == "lost":
        log_activity(db, s.business_id, agent=AGENT, action=f"The parcel for order {s.order_id} may be lost or damaged", status="warning", ref=s.order_id,
                     detail=f"{s.courier_name}: {s.label}. Raise a claim in Shiprocket.")
    if stage in ("delivered", "back"):
        s.closed_at, s.next_at, s.error = utcnow(), utcnow() + CHECK_CHARGE, None
    return True


def _move(db: Session, s: Shipment, action: str, at: datetime) -> None:
    allowed, _target, stamp = orders.TRANSITIONS[action]
    for o in _rows(db, s):
        if o.status in allowed:
            orders.transition(db, o, action, sent=True)
            setattr(o, stamp, at)
            if action == "rto" and o.stock_units:
                o.stock_units = 0  # a store's order: the units are back on the shelf


def reason_of(text: str) -> str:
    """The courier's own words, as one of the reasons COD & Returns knows."""
    for reason, words in (("refused", r"refus|reject|denied"), ("cash_not_ready", r"cash|cod amount|payment|money"), ("wrong_address", r"address|landmark|pincode|location"),
                          ("phone_unreachable", r"phone|call|contact|switched off|unreachable"), ("rescheduled", r"reschedul|future|another day|later|postpone"),
                          ("customer_unavailable", r"unavailable|not available|door|closed|absent|out of station")):
        if re.search(words, text, re.I):
            return reason
    return "other"


# ------------------------------------------------------------------ cancelling

def cancel(db: Session, business_id: int, sid: str) -> Shipment:
    s = owned(db, business_id, sid)
    if s.state in ("cancelled", "cancelling"):
        return s
    now = utcnow()
    if s.state == "booking" or (s.state == "ready" and s.busy_until and s.busy_until > now):
        raise ApiError(409, "booking_in_progress", "The courier is being booked right now. Wait a moment, then cancel.")
    if s.state != "booked":
        _close(s)
        return s
    if s.closed_at or s.stage != "waiting":
        raise ApiError(409, "too_late", "The courier already has this parcel, so it can't be cancelled.")
    _active(db, business_id)
    s.state, s.next_at, s.tries, s.error = "cancelling", now, 0, None
    log_activity(db, business_id, agent="Seller", action=f"Cancelling the courier for order {s.order_id}", status="info", ref=s.order_id)
    return s


def _finish_cancel(factory: Callable[[], Session], sid: str, ask: Callable) -> None:
    with _open(factory, sid, "cancelling") as (_db, s):
        shipment, awb, tries, order = s.outside_shipment, s.awb, s.tries, s.outside_order
    seen = ask(lambda t: sr.look(t, shipment))
    if seen.status in sr.CANCELLED or not seen.awb:
        with _open(factory, sid, "cancelling") as (db, s):
            _cancelled(db, s, "You cancelled it before pickup.")
        _drop_order(ask, order)
        return
    why = "The courier already has the parcel, so it can't be cancelled." if sr.STAGES.get(seen.status) not in (None, "waiting") else None
    if not why and tries % 3 == 0:
        try:
            ask(lambda t: sr.cancel(t, awb))
        except Refused as e:
            why = e.message
    if not why and tries >= 12:
        why = "Shiprocket hasn't cancelled it yet. Check in your Shiprocket account."
    with _open(factory, sid, "cancelling") as (_db, s):
        if why:
            s.state, s.error, s.next_at, s.tries = "booked", why[:300], utcnow(), 0
        else:
            s.tries += 1
            s.next_at = utcnow() + timedelta(seconds=0 if s.tries == 1 else WAITS[min(s.tries, len(WAITS) - 1)])


def _close(s: Shipment) -> None:
    s.state, s.stage, s.open_key, s.next_at, s.address_enc, s.phone_last4, s.error, s.closed_at = "cancelled", None, None, None, None, None, None, utcnow()


def _cancelled(db: Session, s: Shipment, why: str) -> None:
    charge_orders(db, s, None)
    _close(s)
    log_activity(db, s.business_id, agent=AGENT, action=f"Courier cancelled for order {s.order_id}", status="info", amount=s.charge_amount, ref=s.order_id,
                 detail=f"{why} Shiprocket puts the charge back into your wallet there.")


def settled(db: Session, o: MarketplaceOrder) -> None:
    """The order was cancelled somewhere else. A courier that isn't booked yet is dropped; for one that is, the seller is told."""
    if o.status != "cancelled":
        return
    s = standing(db, o)
    if s is None or s.closed_at or any(r.id != o.id and r.status == "confirmed" for r in rows_of(db, o)):
        return
    if s.state in ("draft", "approval", "ready"):  # a step that is busy with it notices before it spends anything
        _close(s)
    elif s.state in ("booking", "booked"):
        s.error = ORDER_GONE
        log_activity(db, o.business_id, agent=AGENT, action=f"Order {o.id} was cancelled, but its courier is booked", status="warning", detail=ORDER_GONE, ref=o.id)


def before_cancel(db: Session, o: MarketplaceOrder) -> None:
    """A seller cancelling an order here has to cancel its courier first, or they pay for a parcel nobody wants."""
    s = standing(db, o)
    if s and s.state in ("ready", "booking", "booked", "cancelling") and not s.closed_at:
        raise ApiError(409, "courier_booked", "A courier is booked for this order. Cancel the courier first, then the order.")


# ------------------------------------------------------------------ labels, updates and lists

def owned(db: Session, business_id: int, sid: str) -> Shipment:
    s = db.get(Shipment, sid)
    if not s or s.business_id != business_id:
        raise ApiError(404, "shipment_not_found", "Parcel not found.")
    return s


def labels(db: Session, business_id: int, ids: list[str]) -> dict:
    rows = [owned(db, business_id, i) for i in dict.fromkeys(ids)]
    if any(s.state != "booked" for s in rows):
        raise ApiError(409, "not_booked", "Only parcels with a booked courier have a label.")
    _active(db, business_id)
    outside = {s.outside_shipment: s.order_id for s in rows}
    db.commit()
    url, missing = _asked(business_id, lambda t: sr.label(t, list(outside)))
    return {"url": url, "missing": [outside[m] for m in missing if m in outside]}


def again(db: Session, business_id: int, sid: str, what: str) -> Shipment:
    """Look at an unclear booking again, or ask for the pickup again."""
    s = owned(db, business_id, sid)
    _active(db, business_id)
    if what == "pickup" and s.state == "booked" and s.pickup == "failed" and not s.closed_at:
        s.pickup = "wanted"
    elif not (what == "check" and s.state in ("booking", "booked") and not s.closed_at):
        raise ApiError(409, "nothing_to_do", "There is nothing to do for this parcel.")
    s.next_at, s.tries, s.error = utcnow(), 0, None
    return s


def moved(db: Session, key: str, awb: str) -> bool:
    """Shiprocket says a parcel moved. The message only makes EcomMind look: what is recorded always comes from Shiprocket's
    own answer, so a forged or old message can't change an order. False when the token isn't one we gave out."""
    a = db.scalar(select(CourierAccount).where(CourierAccount.hook_hash == token_hash(key))) if key else None
    if a is None:
        return False
    if awb and awb != sr.TEST_AWB:
        db.execute(update(Shipment).where(Shipment.business_id == a.business_id, Shipment.awb == awb, Shipment.state == "booked", Shipment.closed_at.is_(None),
                                          Shipment.pickup != "wanted").values(next_at=utcnow()))
    return True


def refresh(db: Session, business_id: int) -> bool:
    """The seller opened the page: look at parcels that weren't looked at for a while."""
    now = utcnow()
    db.execute(update(Shipment).where(Shipment.business_id == business_id, Shipment.state == "booked", Shipment.closed_at.is_(None), Shipment.next_at.is_not(None),
                                      Shipment.checked_at < now - timedelta(minutes=20)).values(next_at=now))
    return anything_due(db, business_id)


def out(s: Shipment) -> dict:
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    working = s.state in ("ready", "cancelling") or (s.state == "booking" and s.next_at is not None) or (s.state == "booked" and s.pickup == "wanted")
    return {"id": s.id, "orderId": s.order_id, "orderIds": s.order_ids, "channelName": mk.CHANNELS[s.channel].name, "state": s.state, "stage": s.stage, "label": s.label,
            "courier": s.courier_name if s.state != "draft" else None, "awb": s.awb, "trackUrl": s.track_url, "price": s.quoted_price, "charge": s.charge_amount,
            "city": s.city, "pincode": s.pincode, "phoneLast4": s.phone_last4, "weightG": s.weight_g, "payment": s.payment, "value": s.parcel_value,
            "pickup": s.pickup, "pickupOn": s.pickup_on, "error": s.error, "working": working, "closed": s.closed_at is not None,
            "canCancel": s.state in ("draft", "approval") or (s.state == "booked" and s.stage == "waiting" and not s.closed_at),
            "bookedAt": iso(s.booked_at), "lastEventAt": iso(s.last_event_at), "checkedAt": iso(s.checked_at), "createdAt": iso(s.created_at)}


def overview(db: Session, biz: Business, user: User) -> dict:
    a = account(db, biz.id)
    rows = db.scalars(select(Shipment).where(Shipment.business_id == biz.id, or_(Shipment.open_key.is_not(None), Shipment.created_at > utcnow() - timedelta(days=30)))
                      .order_by(Shipment.created_at.desc()).limit(300)).all()
    since = utcnow() - timedelta(days=30)
    paid = [s for s in rows if s.state == "booked" and s.booked_at and s.booked_at > since]
    m = get_mandate(db, biz.id)
    return {"available": available(user), "openToAll": settings.courier_open and ready(), "shipments": [out(s) for s in rows], "mostAtOnce": MOST_AT_ONCE,
            "account": {"status": a.status, "login": a.login_hint, "pickupName": a.pickup_name, "pickupPincode": a.pickup_pincode, "pickupCity": a.pickup_city,
                        "updates": a.hook_hash is not None, "error": a.last_error} if a else None,
            "canUpdate": settings.public_url.startswith("https://"),
            "totals": {"parcels": len(paid), "charged": sum(s.charge_amount or 0 for s in paid)},
            "budgetLeft": max(0, m.daily_budget - ledger.budget_consumed_today(db, biz.id)), "maxOrderValue": m.max_order_value}


def tidy(db: Session) -> None:
    """Delete addresses that were typed and never used."""
    for s in db.scalars(select(Shipment).where(Shipment.state == "draft", Shipment.updated_at < utcnow() - KEEP_DRAFT)):
        _close(s)


def erase_customer(db: Session, business_id: int, channel: str, outside_ids: list[str]) -> None:
    for s in db.scalars(select(Shipment).where(Shipment.business_id == business_id, Shipment.channel == channel)):
        if any(o.outside_id in outside_ids for o in _rows(db, s)):
            s.address_enc = s.phone_last4 = s.city = s.pincode = None


def kept_address(db: Session, business_id: int, channel: str, outside_ids: list[str]) -> str:
    keys = [f"{channel}:{i}" for i in outside_ids]
    n = db.scalar(select(func.count()).select_from(Shipment).where(Shipment.business_id == business_id, Shipment.open_key.in_(keys),
                                                                   Shipment.address_enc.is_not(None))) if keys else 0
    return ("It also keeps their name, address and phone number, encrypted, because the seller is about to book a courier. They are deleted once it is booked. "
            "It has no email address." if n else "It has no name, email or street address.")
