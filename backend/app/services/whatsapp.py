"""Asking customers on WhatsApp whether they want a risky cash order.

services/cod.py decides which orders must be confirmed. For those, and only for customers who agreed to be messaged:

  waiting   the message leaves inside the seller's hours
  asked     Confirm or Cancel ends it. After 12 hours without an answer one reminder goes out
  reminded  after another 12 hours the order goes back to the seller. Silence never cancels an order

Confirm releases the order for shipping. Cancel asks the seller through the approval queue, unless they turned on
automatic cancelling and agents aren't paused; that switch is their standing approval for exactly this. An order on a
connected store can only be cancelled there, so the seller is told to. When a limit is reached or WhatsApp refuses,
the order goes back to the seller at once instead of waiting unseen.

Only Shopify orders and orders sellers record from their own channels are asked about: Amazon, Flipkart and Meesho
decide who may contact their customers. All messages leave from EcomMind's one number and name the shop.

Everything about a message is saved before it is sent and no transaction is open while WhatsApp is called. If the
server stops in between, the message counts as sent: a customer may miss one, but never gets it twice.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import time
from datetime import datetime, timedelta
from typing import Callable, NamedTuple, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import db as dbmod
from ..config import DEFAULT_SECRET, settings
from ..deps import is_admin
from ..errors import ApiError
from ..integrations import marketplaces as mk, whatsapp as wa
from ..integrations.channels.base import Contact
from ..models import (
    Approval, Business, ChannelConnection, CustomerAsk, MarketplaceOrder, User, WhatsAppMessage, WhatsAppOptOut, WhatsAppSettings, utcnow,
)
from ..security import new_id
from . import background, token_box
from .ledger import IST, get_mandate, log_activity

log = logging.getLogger("ecommind.whatsapp")

NOT_OURS = ("amazon", "flipkart", "meesho")  # marketplaces that control who contacts their customers
WAIT = timedelta(hours=12)
KEEP_NUMBER = timedelta(days=30)  # after the order closes
KEEP_AT_MOST = timedelta(days=180)  # for an order nobody ever closes
RETRY = timedelta(minutes=15)
TRIES = 4
TESTS_A_DAY = 5
ENOUGH = 30  # finished orders on each side before return rates are compared
HOURS = (8, 21)  # the earliest and latest a seller may choose
MOST_A_DAY, MOST_A_MONTH = 500, 500_00
AGENT = "WhatsApp"

DUE = ("looking", "waiting", "asked", "reminded")
CLOSED = {"delivered": "delivered_at", "cancelled": "cancelled_at", "returned": "returned_at", "rto": "rto_at"}
HOW = {"checkout": "Box ticked at checkout", "message": "In a chat or message", "phone": "On a call", "in_person": "In person or on paper"}
BACK = {
    "no_consent": "The customer hasn't agreed to WhatsApp messages, so none was sent.",
    "no_phone": "There is no number for this customer, so no message was sent.",
    "bad_number": "This number can't be reached on WhatsApp.",
    "opted_out": "This customer asked not to get messages on WhatsApp.",
    "no_answer": "The customer hasn't answered on WhatsApp.",
    "limit_day": "Your daily message limit was reached, so no message was sent.",
    "limit_month": "Your monthly cost limit was reached, so no message was sent.",
    "paused": "Agents were paused, so no message was sent.",
    "off": "WhatsApp confirmation was turned off before the message was sent.",
    "site": "EcomMind couldn't send WhatsApp messages just then.",
    "kept": "The customer asked to cancel and you declined. Agree on it with them before shipping.",
}
NOT_LOGGED = ("no_consent", "no_phone", "kept")  # already in the activity log as "Confirm COD order"


def ready() -> bool:
    """With the default SECRET_KEY, which is public, a number could be worked out from its hash."""
    return wa.configured() and token_box.ready() and settings.secret_key != DEFAULT_SECRET


def available(user: User) -> bool:
    """May this person use it? Until the site opens it to everyone only its owner can, to test. Never a demo."""
    return ready() and not user.is_demo and (settings.whatsapp_open or is_admin(user))


def on(db: Session, business_id: int) -> Optional[WhatsAppSettings]:
    s = db.get(WhatsAppSettings, business_id)
    return s if s and s.enabled and ready() else None


def _paused(db: Session, business_id: int) -> bool:
    return bool(get_mandate(db, business_id).agents_paused)


# ------------------------------------------------------------------ numbers

def clean_phone(text: Optional[str]) -> Optional[str]:
    """An Indian mobile number as WhatsApp wants it (919876543210), or None."""
    digits = re.sub(r"[\s().\-]", "", text or "")
    hit = re.fullmatch(r"(?:\+91|0091|91|0)?([6-9][0-9]{9})", digits)
    return "91" + hit[1] if hit else None


def _hash(value: str) -> str:
    return hmac.new(settings.secret_key.encode(), b"whatsapp:" + value.encode(), hashlib.sha256).hexdigest()


def erase_number(_db: Session, a: CustomerAsk) -> None:
    a.phone_enc = a.phone_hash = a.phone_last4 = a.person_hash = None


def kept_numbers(db: Session, c: ChannelConnection, outside_ids: list[str]) -> str:
    n = db.scalar(select(func.count()).select_from(CustomerAsk).where(
        CustomerAsk.business_id == c.business_id, CustomerAsk.channel == c.channel, CustomerAsk.outside_id.in_(outside_ids),
        CustomerAsk.phone_enc.is_not(None))) if outside_ids else 0
    return ("It also keeps the phone number, encrypted, and whether they agreed to WhatsApp messages, because it was used to confirm the order. "
            "The number is deleted 30 days after the order closes." if n else "It has no phone number.")


# ------------------------------------------------------------------ an order that must be confirmed

def orders_of(db: Session, a: CustomerAsk) -> list[MarketplaceOrder]:
    q = select(MarketplaceOrder).where(MarketplaceOrder.business_id == a.business_id)
    return list(db.scalars(q.where(MarketplaceOrder.channel == a.channel, MarketplaceOrder.outside_id == a.outside_id) if a.outside_id
                           else q.where(MarketplaceOrder.id == a.order_id)))


def ask_of(db: Session, o: MarketplaceOrder) -> Optional[CustomerAsk]:
    same = CustomerAsk.order_id == o.id
    if o.outside_id:
        same = or_(same, (CustomerAsk.channel == o.channel) & (CustomerAsk.outside_id == o.outside_id))
    return db.scalar(select(CustomerAsk).where(CustomerAsk.business_id == o.business_id, same).limit(1))


def check_contact(channel: str, phone: Optional[str]) -> Optional[str]:
    """The number typed with a recorded order, checked before anything is saved."""
    if not (phone or "").strip():
        return None
    if channel in NOT_OURS:
        raise ApiError(422, "contact_not_allowed", f"{mk.CHANNELS[channel].name} decides who may contact its customers, so EcomMind doesn't take their numbers.",
                       field="customerPhone")
    number = clean_phone(phone)
    if not number:
        raise ApiError(422, "invalid_phone", "Enter a 10-digit Indian mobile number.", field="customerPhone")
    return number


def recorded(db: Session, o: MarketplaceOrder, phone: Optional[str], agreed: bool, how: Optional[str]) -> bool:
    """A seller recorded an order. True when a message is now waiting. Nothing about the customer is kept unless the order
    must be confirmed, and no number is kept without their agreement."""
    if o.confirmation != "needed" or o.channel in NOT_OURS or not on(db, o.business_id):
        return False
    a = CustomerAsk(id=new_id("ASK"), business_id=o.business_id, order_id=o.id, channel=o.channel, state="back",
                    item=wa.clean(f"{o.quantity} × {o.product_name}", 160), amount=o.gross_amount, agreed=agreed, agreed_how=how if agreed else None)
    db.add(a)
    _start(db, a, phone)
    db.flush()
    return a.state == "waiting"


def expect(db: Session, o: MarketplaceOrder) -> None:
    """A Shopify order must be confirmed. The next step of the sync reads whom to ask."""
    if o.channel != "shopify" or not o.outside_id or not settings.whatsapp_shopify_phones or not on(db, o.business_id) or ask_of(db, o):
        return
    db.add(CustomerAsk(id=new_id("ASK"), business_id=o.business_id, order_id=o.id, channel=o.channel, outside_id=o.outside_id, state="looking",
                       next_at=utcnow() + timedelta(days=1)))
    db.flush()


def next_unknown(db: Session, c: ChannelConnection) -> Optional[CustomerAsk]:
    if c.channel != "shopify":
        return None
    return db.scalar(select(CustomerAsk).where(CustomerAsk.business_id == c.business_id, CustomerAsk.channel == c.channel,
                                               CustomerAsk.state == "looking").order_by(CustomerAsk.created_at).limit(1))


def found(db: Session, ask_id: str, contact: Optional[Contact]) -> None:
    a = db.get(CustomerAsk, ask_id)
    if a is None or a.state != "looking":
        return
    if contact is None or contact.amount is None or not contact.item:
        return _back(db, a, "no_phone")
    a.item, a.amount, a.agreed, a.agreed_how = wa.clean(contact.item, 160), contact.amount, contact.agreed, "checkout" if contact.agreed else None
    number = clean_phone(contact.phone)
    if contact.phone and not number and contact.agreed:
        return _back(db, a, "bad_number")
    _start(db, a, number)


def _start(db: Session, a: CustomerAsk, phone: Optional[str]) -> None:
    if not a.agreed:
        return _back(db, a, "no_consent")
    if not phone:
        return _back(db, a, "no_phone")
    if db.get(WhatsAppOptOut, _hash(phone)):
        return _back(db, a, "opted_out")
    a.phone_enc, a.phone_hash, a.phone_last4 = token_box.seal(phone), _hash(phone), phone[-4:]
    a.state, a.reason, a.next_at = "waiting", None, utcnow()


def _back(db: Session, a: CustomerAsk, reason: str) -> None:
    a.state, a.reason, a.next_at = "back", reason, None
    if reason not in NOT_LOGGED:
        log_activity(db, a.business_id, agent=AGENT, action=f"Order {a.order_id} is back with you to confirm", status="warning", ref=a.order_id,
                     detail=f"{BACK[reason]} Call the customer or cancel the order.")


# ------------------------------------------------------------------ sending

class Job(NamedTuple):
    message_id: str
    ask_id: Optional[str]
    before: str  # the state to return to if WhatsApp says to try later
    to: str
    language: str
    shop: str
    item: str
    amount: str


def _inr(paise: int) -> str:
    return f"₹{paise // 100:,}" + (f".{paise % 100:02d}" if paise % 100 else "")


def _midnight(now: datetime, first_of_month: bool = False) -> datetime:
    t = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    return t.replace(day=1) if first_of_month else t


def used(db: Session, business_id: int) -> dict:
    now = utcnow()
    mine = select(func.count(), func.coalesce(func.sum(WhatsAppMessage.cost), 0)).where(
        WhatsAppMessage.business_id == business_id, WhatsAppMessage.status != "failed")
    today = db.execute(mine.where(WhatsAppMessage.created_at >= _midnight(now))).one()
    month = db.execute(mine.where(WhatsAppMessage.created_at >= _midnight(now, True))).one()
    return {"today": int(today[0]), "month": int(month[0]), "monthCost": int(month[1])}


def _over(db: Session, s: WhatsAppSettings) -> Optional[str]:
    u = used(db, s.business_id)
    return "limit_day" if u["today"] >= s.daily_messages else "limit_month" if u["monthCost"] + wa.RATE > s.monthly_limit else None


def _open_at(s: WhatsAppSettings, now: datetime) -> Optional[datetime]:
    """None inside the seller's hours, else when they next begin."""
    local = now.astimezone(IST)
    if s.send_from <= local.hour < s.send_to:
        return None
    opening = local.replace(hour=s.send_from, minute=0, second=0, microsecond=0)
    return opening if local.hour < s.send_from else opening + timedelta(days=1)


def _step(db: Session, a: CustomerAsk) -> Optional[Job]:
    """What is due for one order. Returns the message to send, already saved as sent."""
    if not any(o.status == "confirmed" and o.confirmation == "needed" for o in orders_of(db, a)):
        a.state, a.next_at = "closed", None
        return None
    silent = a.state in ("asked", "reminded")
    if a.state == "looking":
        _back(db, a, "no_phone")
        return None
    if a.state == "reminded":
        _back(db, a, "no_answer")
        return None
    s, now = on(db, a.business_id), utcnow()
    stop = "off" if s is None else "paused" if _paused(db, a.business_id) else None
    if stop is None and (later := _open_at(s, now)):
        a.next_at = later
        return None
    phone = None
    if stop is None:
        try:
            phone = token_box.open_(a.phone_enc)
            stop = "opted_out" if a.phone_hash and db.get(WhatsAppOptOut, a.phone_hash) else _over(db, s)
        except token_box.Unreadable:
            stop = "no_phone"
    if stop:
        _back(db, a, "no_answer" if silent and stop != "opted_out" else stop)
        return None
    m = WhatsAppMessage(id=new_id("WAM"), business_id=a.business_id, ask_id=a.id, kind="reminder" if silent else "ask", language=s.language,
                        status="sending", cost=wa.RATE)
    db.add(m)
    before, a.state, a.next_at = a.state, "reminded" if silent else "asked", now + WAIT
    a.asked_at = a.asked_at or now
    log_activity(db, a.business_id, agent=AGENT, status="info", ref=a.order_id,
                 action=f"{'Reminded' if silent else 'Asked'} the customer about order {a.order_id}",
                 detail=f"{a.item} · {_inr(a.amount)} on delivery · to the number ending {a.phone_last4}")
    return Job(m.id, a.id, before, phone, s.language, db.get(Business, a.business_id).name, a.item, _inr(a.amount))


def _send(factory: Callable[[], Session], job: Job) -> Optional[str]:
    """Returns why it failed, or None."""
    why, code, outside_id = None, None, None
    try:
        outside_id = wa.send(job.to, language=job.language, shop=job.shop, item=job.item, amount=job.amount, message_id=job.message_id)
    except wa.NotSent as e:
        why, code = e.why, e.code
    except wa.Unsure:
        return None  # it may be on its way: a delivery report or the customer's answer will tell
    with factory() as db:
        m = db.get(WhatsAppMessage, job.message_id)
        if m is None:
            return why
        if why is None:
            m.outside_id = m.outside_id or outside_id
            m.status = "sent" if m.status == "sending" else m.status
        else:
            m.status, m.cost, m.error_code = "failed", 0, code
            a = db.get(CustomerAsk, job.ask_id) if job.ask_id else None
            if a and a.state in ("asked", "reminded"):
                a.tries += 1
                if why == "later" and a.tries < TRIES:
                    a.state, a.next_at = job.before, utcnow() + RETRY
                else:
                    _back(db, a, "bad_number" if why == "number" else "site")
                if job.before == "waiting":
                    a.asked_at = None  # nothing reached them
        db.commit()
    return why


def run_due(factory: Callable[[], Session], budget: float = 40.0) -> dict:
    """Send and settle whatever is due, for every seller, until nothing is left or the time is up."""
    end, steps = time.monotonic() + budget, 0
    with factory() as db:
        numbers = tidy(db)
        db.commit()
    while end - time.monotonic() > 15:
        with factory() as db:
            a = db.scalar(select(CustomerAsk).where(CustomerAsk.state.in_(DUE), CustomerAsk.next_at <= utcnow()).order_by(CustomerAsk.next_at).limit(1))
            job = _step(db, a) if a else None
            db.commit()
        if a is None:
            break
        steps += 1
        if job:
            _send(factory, job)
    return {"steps": steps, "numbersDeleted": numbers, "outOfTime": end - time.monotonic() <= 15}


def wake() -> None:
    background.start("/api/cron/whatsapp", None, lambda: run_due(dbmod.SessionLocal))


def anything_due(db: Session) -> bool:
    return bool(db.scalar(select(CustomerAsk.id).where(CustomerAsk.state.in_(DUE), CustomerAsk.next_at <= utcnow()).limit(1)))


def tidy(db: Session) -> int:
    """Delete the numbers of orders that closed 30 days ago."""
    n, now = 0, utcnow()
    for a in db.scalars(select(CustomerAsk).where(CustomerAsk.phone_enc.is_not(None), CustomerAsk.created_at < now - KEEP_NUMBER)):
        rows = orders_of(db, a)
        ended = [getattr(o, CLOSED[o.status]) or o.created_at for o in rows if o.status in CLOSED]
        if a.created_at < now - KEEP_AT_MOST or (len(ended) == len(rows) and max(ended, default=now) < now - KEEP_NUMBER):
            erase_number(db, a)
            n += 1
    return n


def send_test(db: Session, biz: Business, phone: str) -> dict:
    """One message to the seller's own number, which isn't kept. It counts towards the limits like any other."""
    number = clean_phone(phone)
    if not number:
        raise ApiError(422, "invalid_phone", "Enter a 10-digit Indian mobile number.", field="phone")
    s = settings_of(db, biz.id)
    tests = db.scalar(select(func.count()).select_from(WhatsAppMessage).where(
        WhatsAppMessage.business_id == biz.id, WhatsAppMessage.kind == "test", WhatsAppMessage.created_at >= _midnight(utcnow())))
    if tests >= TESTS_A_DAY:
        raise ApiError(429, "too_many_tests", f"You can send {TESTS_A_DAY} test messages a day. Try again tomorrow.")
    if db.get(WhatsAppOptOut, _hash(number)):
        raise ApiError(409, "opted_out", "This number asked EcomMind to stop. Send START to EcomMind's number from it first.")
    if why := _over(db, s):
        raise ApiError(409, "limit_reached", BACK[why])
    m = WhatsAppMessage(id=new_id("WAM"), business_id=biz.id, kind="test", language=s.language, status="sending", cost=wa.RATE)
    db.add(m)
    log_activity(db, biz.id, agent=AGENT, action="Sent a test message to your own number", status="info")
    db.commit()
    why = _send(dbmod.SessionLocal, Job(m.id, None, "", number, s.language, biz.name, "a test item (not a real order)", _inr(1_00)))
    if why:
        raise ApiError(502, "not_sent", {"number": BACK["bad_number"], "later": "WhatsApp is busy. Try again in a few minutes."}.get(why, BACK["site"]))
    return {"id": m.id}


# ------------------------------------------------------------------ what comes back

def take(db: Session, payload: object) -> None:
    """Apply one signed notification. The same one again, or an older one, changes nothing."""
    for e in wa.read_events(payload):
        if isinstance(e, wa.Report):
            _report(db, e)
        elif isinstance(e, wa.Tap):
            _tap(db, e)
        else:
            _word(db, e)
        db.flush()


def _report(db: Session, r: wa.Report) -> None:
    m = db.get(WhatsAppMessage, r.message_id) if r.message_id else None
    m = m or db.scalar(select(WhatsAppMessage).where(WhatsAppMessage.outside_id == r.outside_id))
    if m is None or (m.outside_id and m.outside_id != r.outside_id):
        return
    m.outside_id = r.outside_id
    a = db.get(CustomerAsk, m.ask_id) if m.ask_id else None
    if a and r.person and a.phone_enc:
        a.person_hash = _hash(r.person)
    if r.category in wa.RATES and m.status != "failed":
        m.cost = wa.RATES[r.category]
    if r.status == "failed":
        if m.status in ("delivered", "read", "failed"):
            return
        m.status, m.cost, m.error_code = "failed", 0, r.code
        if a and a.state == ("reminded" if m.kind == "reminder" else "asked"):
            _back(db, a, "no_answer" if m.kind == "reminder" else "bad_number" if wa.why_not(r.code) == "number" else "site")
            if m.kind == "ask":
                a.asked_at = None  # nothing reached them
        return
    order = ("failed", "sending", "sent", "delivered", "read")
    if order.index(r.status) > order.index(m.status):
        m.status = r.status
        if r.status in ("delivered", "read"):
            m.delivered_at = m.delivered_at or r.at


def _tap(db: Session, t: wa.Tap) -> None:
    m = db.get(WhatsAppMessage, t.message_id)
    if m is None or (m.outside_id and t.outside_id and m.outside_id != t.outside_id):
        return
    m.answer = t.answer
    a = db.get(CustomerAsk, m.ask_id) if m.ask_id else None
    if a is None or (a.answered_at and t.at <= a.answered_at):
        return
    rows = [o for o in orders_of(db, a) if o.status == "confirmed"]
    if not rows:  # already shipped or cancelled
        if t.answer != a.answer and not a.late_answer:
            a.late_answer = True
            log_activity(db, a.business_id, agent=AGENT, status="warning", ref=a.order_id,
                         action=f"The customer chose {t.answer.capitalize()} too late for order {a.order_id}", detail="Nothing was changed.")
        return
    a.answer, a.answered_at, a.reason, a.next_at = t.answer, t.at, None, None
    if t.answer == "confirm":
        for o in rows:
            if o.confirmation == "needed":
                o.confirmation = "confirmed"
        a.state = "confirmed"
        _drop_request(db, a, "The customer changed their mind and confirmed.")
        log_activity(db, a.business_id, agent=AGENT, action=f"Customer confirmed COD order {a.order_id}", status="success", ref=a.order_id, detail=a.item)
        return
    for o in rows:
        o.confirmation = "needed"  # they may have confirmed before: don't ship until this is settled
    db.flush()
    s = on(db, a.business_id)
    name = _store(db, a)
    if s and s.auto_cancel and not name and not _paused(db, a.business_id):
        log_activity(db, a.business_id, agent=AGENT, action=f"Cancelling order {a.order_id} for the customer", status="warning", ref=a.order_id,
                     detail="They chose Cancel, and automatic cancelling is on.")
        _cancel(db, a, rows)
        return
    a.state = "cancel_asked"
    if name:
        log_activity(db, a.business_id, agent=AGENT, action=f"The customer wants to cancel order {rows[0].external_order_id or a.order_id}", status="warning",
                     ref=a.order_id, detail=f"{a.item}. Cancel it on {name}, and EcomMind follows.")
        return
    from . import approvals
    approvals.queue(db, a.business_id, action_type="cancel_order", title=f"Cancel order {a.order_id}: the customer asked to",
                    description=f"{a.item}, {_inr(a.amount)} on delivery. The customer chose Cancel on WhatsApp. Approving cancels the order and puts the stock back.",
                    agent_name=AGENT, payload={"askId": a.id, "orderId": a.order_id}, dedupe_key=_key(a),
                    reasons=["Automatic cancelling is off." if not (s and s.auto_cancel) else "Agents are paused."])


def _store(db: Session, a: CustomerAsk) -> Optional[str]:
    """The connected store that decides this order's status, if one does."""
    c = db.scalar(select(ChannelConnection.id).where(ChannelConnection.business_id == a.business_id, ChannelConnection.channel == a.channel,
                                                     ChannelConnection.status != "disconnected"))
    return mk.CHANNELS[a.channel].name if c and any(o.origin == "live" for o in orders_of(db, a)) else None


def _word(db: Session, w: wa.Word) -> None:
    person = _hash(w.person) if w.person else None
    phone = _hash(w.phone.lstrip("+")) if w.phone else None
    if not phone and person:  # the number is hidden: it is the one we last reached this person on
        phone = db.scalar(select(CustomerAsk.phone_hash).where(CustomerAsk.person_hash == person, CustomerAsk.phone_hash.is_not(None))
                          .order_by(CustomerAsk.created_at.desc()).limit(1))
    if not phone:
        return
    row = db.get(WhatsAppOptOut, phone)
    if not w.stop:
        if row:
            db.delete(row)
        return
    if row is None:
        db.add(WhatsAppOptOut(person_hash=phone))
    for a in db.scalars(select(CustomerAsk).where(CustomerAsk.phone_hash == phone, CustomerAsk.state.in_(DUE))).all():
        _back(db, a, "opted_out")


# ------------------------------------------------------------------ the order's end

def _key(a: CustomerAsk) -> str:
    return f"cancel-{a.id}"


def _drop_request(db: Session, a: CustomerAsk, why: str) -> None:
    for p in db.scalars(select(Approval).where(Approval.business_id == a.business_id, Approval.dedupe_key == _key(a), Approval.status == "pending")):
        p.status, p.decided_at, p.decided_by_name, p.rejection_reason = "rejected", utcnow(), "EcomMind", why


def _cancel(db: Session, a: CustomerAsk, rows: list[MarketplaceOrder]) -> None:
    from . import orders
    a.state = "cancelled"
    db.flush()
    for o in rows:
        orders.transition(db, o, "cancel")


def cancel_for_customer(db: Session, business_id: int, ask_id: str) -> dict:
    """The seller approved the customer's wish to cancel."""
    a = db.get(CustomerAsk, ask_id)
    if a is None or a.business_id != business_id:
        raise ApiError(404, "order_not_found", "This order no longer exists.")
    if name := _store(db, a):
        raise ApiError(409, "managed_on_channel", f"This order's status comes from {name}. Cancel it there and EcomMind follows.")
    rows = [o for o in orders_of(db, a) if o.status == "confirmed"]
    if not rows:
        raise ApiError(409, "invalid_transition", "This order has already been shipped or cancelled.")
    _cancel(db, a, rows)
    return {"orderId": a.order_id, "orderStatus": "cancelled"}


def cancel_declined(db: Session, business_id: int, ask_id: Optional[str]) -> None:
    a = db.get(CustomerAsk, ask_id) if ask_id else None
    if a and a.business_id == business_id and a.state == "cancel_asked":
        _back(db, a, "kept")


def settled(db: Session, o: MarketplaceOrder) -> None:
    """The order was confirmed by the seller, shipped or cancelled, so there is nothing left to ask."""
    a = ask_of(db, o)
    if a is None or a.state in ("confirmed", "cancelled", "closed"):
        return
    db.flush()
    if any(x.status == "confirmed" and x.confirmation == "needed" for x in orders_of(db, a)):
        return  # another product of the same order is still open
    a.state, a.next_at = "closed", None
    _drop_request(db, a, "The order was settled another way.")


# ------------------------------------------------------------------ settings and figures

def settings_of(db: Session, business_id: int) -> WhatsAppSettings:
    s = db.get(WhatsAppSettings, business_id)
    if s is None:
        s = WhatsAppSettings(business_id=business_id)
        db.add(s)
        db.flush()
    return s


def ask_out(a: CustomerAsk) -> dict:
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    return {"state": a.state, "why": BACK.get(a.reason or ""), "answer": a.answer, "agreed": a.agreed, "agreedHow": HOW.get(a.agreed_how or ""),
            "last4": a.phone_last4, "askedAt": iso(a.asked_at), "nextAt": iso(a.next_at), "answeredAt": iso(a.answered_at)}


def asks_for(db: Session, business_id: int, rows: list[MarketplaceOrder]) -> dict[str, dict]:
    ids, outside = [o.id for o in rows], {o.outside_id for o in rows if o.outside_id}
    found_ = db.scalars(select(CustomerAsk).where(CustomerAsk.business_id == business_id,
                                                  or_(CustomerAsk.order_id.in_(ids), CustomerAsk.outside_id.in_(outside)))).all() if rows else []
    by_id, by_outside = {a.order_id: a for a in found_}, {(a.channel, a.outside_id): a for a in found_ if a.outside_id}
    return {o.id: ask_out(a) for o in rows if (a := by_id.get(o.id) or by_outside.get((o.channel, o.outside_id)))}


def view(db: Session, biz: Business, user: User) -> dict:
    s, u = settings_of(db, biz.id), used(db, biz.id)
    asks = db.scalars(select(CustomerAsk).where(CustomerAsk.business_id == biz.id, CustomerAsk.created_at >= utcnow() - timedelta(days=90))).all()
    messages = db.scalars(select(WhatsAppMessage).where(WhatsAppMessage.business_id == biz.id, WhatsAppMessage.kind != "test",
                                                        WhatsAppMessage.status != "failed", WhatsAppMessage.created_at >= utcnow() - timedelta(days=90))).all()
    asked = [a for a in asks if a.asked_at]
    last = db.scalar(select(WhatsAppMessage).where(WhatsAppMessage.business_id == biz.id, WhatsAppMessage.kind == "test")
                     .order_by(WhatsAppMessage.created_at.desc()).limit(1))
    shop = db.scalar(select(ChannelConnection.id).where(ChannelConnection.business_id == biz.id, ChannelConnection.channel == "shopify",
                                                        ChannelConnection.status != "disconnected"))
    return {
        "available": available(user), "openToAll": settings.whatsapp_open, "enabled": s.enabled, "language": s.language, "autoCancel": s.auto_cancel,
        "sendFrom": s.send_from, "sendTo": s.send_to, "dailyLimit": s.daily_messages, "monthlyLimit": s.monthly_limit,
        "paused": _paused(db, biz.id), "bounds": {"from": HOURS[0], "to": HOURS[1], "daily": MOST_A_DAY, "monthly": MOST_A_MONTH},
        "shopifyConnected": bool(shop), "shopifyReady": settings.whatsapp_shopify_phones, "notOurs": [mk.CHANNELS[c].name for c in NOT_OURS],
        "rate": wa.RATE, "ratesChecked": wa.PRICES_CHECKED, "used": u, "how": HOW,
        "preview": {k: wa.preview(k, biz.name, "1 × Phone Case", "₹349") for k in wa.TEXTS},
        "test": {"status": last.status, "answer": last.answer, "at": last.created_at.isoformat()} if last else None,
        "results": {"asked": len(asked), "messages": len(messages), "cost": sum(m.cost for m in messages), "confirmed": sum(a.answer == "confirm" for a in asked),
                    "cancelled": sum(a.answer == "cancel" for a in asked), "unanswered": sum(a.reason == "no_answer" and not a.answer for a in asked),
                    "waiting": sum(a.state in ("asked", "reminded") for a in asked), "notAsked": sum(not a.asked_at and a.state in ("back", "closed") for a in asks)},
        "compare": compare(db, biz.id)}


def compare(db: Session, business_id: int) -> dict:
    """How often risky cash orders came back, with and without the customer's own confirmation here. Both sides are orders
    that needed confirming; safer orders would make the unconfirmed side look better than it is."""
    rows = db.scalars(select(MarketplaceOrder).where(
        MarketplaceOrder.business_id == business_id, MarketplaceOrder.payment_method == "cod", MarketplaceOrder.confirmation.is_not(None),
        MarketplaceOrder.status.in_(("delivered", "returned", "rto")), MarketplaceOrder.created_at >= utcnow() - timedelta(days=365))).all()
    said_yes = {(a.channel, a.outside_id or a.order_id) for a in db.scalars(select(CustomerAsk).where(
        CustomerAsk.business_id == business_id, CustomerAsk.answer == "confirm"))}
    sides: dict[bool, list[bool]] = {True: [], False: []}
    for o in rows:
        yes = (o.channel, o.id) in said_yes or bool(o.outside_id and (o.channel, o.outside_id) in said_yes)
        sides[yes].append(o.status != "delivered")
    enough = all(len(v) >= ENOUGH for v in sides.values())
    pct = lambda v: round(sum(v) / len(v) * 100, 1) if enough else None  # noqa: E731
    return {"needed": ENOUGH, "confirmed": len(sides[True]), "unconfirmed": len(sides[False]), "confirmedPct": pct(sides[True]), "unconfirmedPct": pct(sides[False])}
