"""Asking customers about risky cash orders on WhatsApp: every answer, every limit, and what must never happen."""
import io
import logging
import zipfile
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select, update

import fake_shopify as fs
import fake_whatsapp as fw
from app import db as dbmod
from app.config import settings
from app.integrations import whatsapp as api
from app.models import ActivityEvent, CustomerAsk, MarketplaceOrder, WhatsAppMessage, WhatsAppOptOut, WhatsAppSettings, utcnow
from app.services import whatsapp as svc
from conftest import key, register
from fake_channel import background, sync
from fake_whatsapp import run

DEFAULTS = {"enabled": True, "language": "en", "autoCancel": False, "sendFrom": 9, "sendTo": 20, "dailyLimit": 50, "monthlyLimit": 5000}


@pytest.fixture()
def wa(monkeypatch):
    return fw.install(monkeypatch)


def turn_on(c, **change):
    c.put("/api/cod/settings", json={"confirmScore": 0})  # every cash order must be confirmed
    r = c.put("/api/cod/whatsapp", json={**DEFAULTS, **change})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture()
def shop(seller, wa):
    turn_on(seller)
    return seller


def order(c, *, status=201, channel="instagram", phone=fw.CUSTOMER, agreed=True, how="message", **more):
    c.post("/api/listings", json={"channel": channel, "sku": "PHN-003"})
    r = c.post("/api/orders", headers={"Idempotency-Key": key()}, json={
        "channel": channel, "sku": "PHN-003", "quantity": 1, "paymentMethod": "cod", "customerPincode": "302001", "customerPhone": phone,
        "whatsappAgreed": agreed, "agreedHow": how if agreed else None, **more})
    assert r.status_code == status, r.text
    return r.json()["order"]["id"] if status == 201 else r.json()["error"]


def look(c, oid):
    o = next(o for o in c.get("/api/orders").json()["orders"] if o["id"] == oid)
    return o["status"], o["confirmation"]


def ask(oid=None):
    with dbmod.SessionLocal() as s:
        return s.scalar(select(CustomerAsk).where(CustomerAsk.order_id == oid) if oid else select(CustomerAsk).order_by(CustomerAsk.created_at.desc()))


def pause(c):
    r = c.put("/api/mandate", json={**c.get("/api/mandate").json()["mandate"], "agentsPaused": True})
    assert r.status_code == 200, r.text


def activity():
    with dbmod.SessionLocal() as s:
        return [(e.action, e.detail or "") for e in s.scalars(select(ActivityEvent).order_by(ActivityEvent.id))]


def results(c): return c.get("/api/cod/whatsapp").json()["results"]
def stock(c): return next(p for p in c.get("/api/products").json()["products"] if p["sku"] == "PHN-003")["stock"]
def pending(c): return [a for a in c.get("/api/approvals?status=pending").json()["approvals"] if a["actionType"] == "cancel_order"]


# ------------------------------------------------------------------ the message

def test_the_question_names_the_shop_the_item_and_the_amount(shop, wa):
    oid = order(shop)
    run()
    m = wa.sent[0]
    assert (m["to"], m["template"]["name"], m["template"]["language"]["code"]) == ("919820012345", "cod_order_check", "en")
    values = {p["parameter_name"]: p["text"] for p in m["template"]["components"][0]["parameters"]}
    assert values == {"shop": shop.get("/api/auth/me").json()["business"]["name"], "item": "1 × Phone Case", "amount": "₹349"}
    assert look(shop, oid) == ("confirmed", "needed") and ask(oid).state == "asked"
    run()
    assert len(wa.sent) == 1  # and only once


def test_the_template_follows_metas_rules():
    for t in api.TEXTS.values():
        assert not t["body"].startswith("{{") and not t["body"].endswith("}}")  # a value may not come first or last
        assert all("{{%s}}" % k in t["body"] for k in ("shop", "item", "amount"))
        assert len(t["footer"]) <= 60 and len(t["confirm"]) <= 25 and len(t["cancel"]) <= 25 and "STOP" in t["footer"]
    assert api.clean("Red\n\tLamp     XL", 60) == "Red Lamp XL" and len(api.clean("x" * 90, 60)) == 60


def test_hindi(shop, wa):
    turn_on(shop, language="hi")
    order(shop)
    run()
    assert wa.sent[0]["template"]["language"]["code"] == "hi"


# ------------------------------------------------------------------ every answer

def test_confirm_releases_the_order(shop, wa):
    oid = order(shop)
    run()
    assert shop.post(f"/api/orders/{oid}/dispatch").status_code == 409
    assert wa.tap(shop, "confirm") == 200 and look(shop, oid) == ("confirmed", "confirmed")
    wa.clock.forward(days=2)
    run()
    assert len(wa.sent) == 1 and shop.post(f"/api/orders/{oid}/dispatch").status_code == 200
    assert results(shop)["confirmed"] == 1


def test_an_answer_without_a_phone_number_still_counts(shop, wa):
    oid = order(shop)
    run()
    wa.tap(shop, "confirm", hidden=True)
    assert look(shop, oid)[1] == "confirmed"


def test_cancel_asks_the_seller_who_approves(shop, wa):
    start = stock(shop)
    oid = order(shop)
    run()
    for _ in range(3):
        wa.tap(shop, "cancel")
    assert look(shop, oid) == ("confirmed", "needed") and stock(shop) == start - 1  # nothing happens without the seller
    [a] = pending(shop)
    assert shop.post(f"/api/approvals/{a['id']}/approve").status_code == 200
    assert look(shop, oid)[0] == "cancelled" and stock(shop) == start and ask(oid).state == "cancelled"


def test_the_seller_can_decline_or_settle_it_another_way(shop, wa):
    first, second = order(shop), order(shop, phone="9820099999")
    run()
    wa.tap(shop, "cancel", wa.sent[0])
    wa.tap(shop, "cancel", wa.sent[1])
    one = next(a for a in pending(shop) if a["payload"]["orderId"] == first)
    assert shop.post(f"/api/approvals/{one['id']}/reject", json={"reason": "Spoke to them"}).status_code == 200
    assert look(shop, first) == ("confirmed", "needed") and ask(first).reason == "kept"
    assert shop.post(f"/api/cod/orders/{second}/confirm").status_code == 200  # they called, and the customer wants it after all
    assert pending(shop) == [] and look(shop, second)[1] == "confirmed"


def test_automatic_cancelling_only_when_on_and_not_paused(shop, wa):
    turn_on(shop, autoCancel=True)
    start = stock(shop)
    oid = order(shop)
    run()
    wa.tap(shop, "cancel")
    assert look(shop, oid)[0] == "cancelled" and stock(shop) == start and pending(shop) == []
    other = order(shop)
    run()
    pause(shop)
    wa.tap(shop, "cancel")
    assert look(shop, other)[0] == "confirmed" and len(pending(shop)) == 1


def test_changing_their_mind_before_dispatch(shop, wa):
    oid = order(shop)
    run()
    wa.tap(shop, "confirm")
    wa.tap(shop, "cancel")
    assert look(shop, oid) == ("confirmed", "needed") and len(pending(shop)) == 1
    wa.tap(shop, "confirm")
    assert look(shop, oid) == ("confirmed", "confirmed") and pending(shop) == []


def test_an_older_or_repeated_answer_changes_nothing(shop, wa):
    oid = order(shop)
    run()
    wa.tap(shop, "cancel")
    wa.tap(shop, "confirm")
    wa.clock.forward(seconds=-15)  # the first tap is delivered again, late
    wa.tap(shop, "cancel")
    assert look(shop, oid)[1] == "confirmed" and pending(shop) == []


def test_an_answer_after_dispatch_is_ignored(shop, wa):
    oid = order(shop)
    run()
    shop.post(f"/api/cod/orders/{oid}/confirm")
    shop.post(f"/api/orders/{oid}/dispatch")
    for _ in range(2):
        assert wa.tap(shop, "cancel") == 200
    assert look(shop, oid)[0] == "dispatched" and pending(shop) == []
    with dbmod.SessionLocal() as s:
        assert s.scalar(select(func.count()).select_from(ActivityEvent).where(ActivityEvent.action.contains("too late"))) == 1


def test_silence_gets_one_reminder_and_never_cancels(shop, wa):
    oid = order(shop)
    run()
    wa.clock.forward(hours=11)
    run()
    assert len(wa.sent) == 1
    wa.clock.forward(hours=1, minutes=1)  # midnight: outside the seller's hours
    run()
    assert len(wa.sent) == 1
    wa.clock.at(9)
    run()
    assert len(wa.sent) == 2 and ask(oid).state == "reminded"
    wa.clock.forward(hours=12, minutes=1)
    run()
    a = ask(oid)
    assert (a.state, a.reason, look(shop, oid)) == ("back", "no_answer", ("confirmed", "needed"))
    wa.clock.forward(days=3)
    run()
    assert len(wa.sent) == 2 and results(shop)["unanswered"] == 1
    wa.tap(shop, "confirm")  # late, but the order hasn't left
    assert look(shop, oid)[1] == "confirmed" and results(shop)["unanswered"] == 0


def test_the_seller_answering_first_stops_the_messages(shop, wa):
    done, gone = order(shop), order(shop)
    shop.post(f"/api/cod/orders/{done}/confirm")
    shop.post(f"/api/orders/{gone}/cancel")
    run()
    assert wa.sent == [] and ask(done).state == ask(gone).state == "closed"


# ------------------------------------------------------------------ who may be messaged

def test_no_agreement_means_no_message_and_no_number(shop, wa):
    oid = order(shop, agreed=False)
    run()
    a = ask(oid)
    assert wa.sent == [] and (a.reason, a.phone_enc, a.phone_hash, a.phone_last4) == ("no_consent", None, None, None)
    assert order(shop, how=None, status=422)["field"] == "agreedHow"


def test_marketplace_customers_are_never_messaged(shop, wa):
    for channel in ("amazon", "flipkart", "meesho"):
        assert order(shop, channel=channel, status=422)["code"] == "contact_not_allowed"
        order(shop, channel=channel, phone=None, agreed=False)
    run()
    assert wa.sent == [] and ask() is None


def test_nothing_is_kept_for_orders_that_need_no_confirmation(shop, wa):
    shop.put("/api/cod/settings", json={"confirmScore": 100})
    order(shop)
    shop.put("/api/cod/settings", json={"confirmScore": 0})
    order(shop, paymentMethod="prepaid")
    turn_on(shop, enabled=False)
    order(shop)
    run()
    assert ask() is None and wa.sent == []


@pytest.mark.parametrize("typed,number", [
    ("98200 12345", "919820012345"), ("+91 98200-12345", "919820012345"), ("09820012345", "919820012345"), ("919820012345", "919820012345"),
    ("12345", None), ("5820012345", None), ("+1 650 555 1234", None), ("98200123456", None), ("", None), (None, None)])
def test_numbers(typed, number):
    assert svc.clean_phone(typed) == number


def test_a_wrong_number_is_refused_before_anything_is_saved(shop):
    start = stock(shop)
    e = order(shop, phone="98200 1234", status=422)
    assert e["field"] == "customerPhone" and "98200" not in e["message"] and stock(shop) == start


def test_stop_ends_messages_from_every_shop_until_start(shop, wa):
    first = order(shop)
    run()
    assert wa.says(shop, " Stop. ") == 200 and ask(first).reason == "opted_out"
    assert ask(order(shop)).reason == "opted_out"
    run()
    assert len(wa.sent) == 1
    wa.says(shop, "START")
    order(shop)
    run()
    assert len(wa.sent) == 2


def test_stop_from_someone_whose_number_is_hidden(shop, wa):
    oid = order(shop)
    run()
    wa.report(shop, "delivered")
    wa.says(shop, "बंद करें", hidden=True)
    assert ask(oid).reason == "opted_out"
    with dbmod.SessionLocal() as s:
        assert "9820012345" not in s.scalar(select(WhatsAppOptOut.person_hash))


def test_two_shops_and_one_customer(shop, wa):
    mine = order(shop)
    shop.cookies.clear()
    register(shop, "seller.two@outlook.com", name="Ravi", business="Ravi Lamps")
    shop.post("/api/demo/load")
    turn_on(shop)
    theirs = order(shop)
    run()
    assert {m["template"]["components"][0]["parameters"][0]["text"] for m in wa.sent} >= {"Ravi Lamps"} and len(wa.sent) == 2
    ravi = next(m for m in wa.sent if m["template"]["components"][0]["parameters"][0]["text"] == "Ravi Lamps")
    wa.tap(shop, "confirm", ravi)
    assert ask(theirs).state == "confirmed" and ask(mine).state == "asked"
    assert mine not in str(shop.get("/api/cod").json()) and results(shop)["asked"] == 1


# ------------------------------------------------------------------ limits and settings

def test_it_is_off_until_turned_on_and_closed_until_the_site_opens_it(seller, wa, monkeypatch):
    v = seller.get("/api/cod/whatsapp").json()
    assert v["available"] and not v["enabled"] and not v["autoCancel"]
    monkeypatch.setattr(settings, "whatsapp_open", False)
    assert seller.put("/api/cod/whatsapp", json=DEFAULTS).status_code == 403
    assert seller.post("/api/cod/whatsapp/test", json={"phone": fw.CUSTOMER}).status_code == 403
    monkeypatch.setattr(settings, "whatsapp_open", True)
    with monkeypatch.context() as m:
        m.setattr(settings, "secret_key", "dev-insecure-secret-change-me")
        assert not svc.ready()  # hashes of numbers could be undone
    monkeypatch.setattr(settings, "whatsapp_token", "")
    assert not seller.get("/api/cod/whatsapp").json()["available"]


def test_demo_workspaces_can_never_message_anyone(client, wa):
    client.post("/api/auth/demo")
    assert not client.get("/api/cod/whatsapp").json()["available"]
    assert client.put("/api/cod/whatsapp", json=DEFAULTS).status_code == 403


def test_settings_stay_within_bounds(seller, wa):
    for bad in ({"sendFrom": 7}, {"sendTo": 22}, {"sendFrom": 15, "sendTo": 12}, {"dailyLimit": 501}, {"dailyLimit": 0}, {"monthlyLimit": 50_001}, {"language": "fr"}):
        assert seller.put("/api/cod/whatsapp", json={**DEFAULTS, **bad}).status_code == 422, bad


@pytest.mark.parametrize("limit,reason", [({"dailyLimit": 1}, "limit_day"), ({"monthlyLimit": 100}, "limit_month")])
def test_a_reached_limit_hands_the_order_back_at_once(shop, wa, limit, reason):
    turn_on(shop, **limit)
    if reason == "limit_month":
        with dbmod.SessionLocal() as s:
            bid = s.scalar(select(WhatsAppSettings.business_id).where(WhatsAppSettings.enabled))
            s.add(WhatsAppMessage(id="WAM-0", business_id=bid, kind="test", language="en", status="delivered", cost=77))
            s.commit()
    a, b = order(shop), order(shop)
    run()
    assert len(wa.sent) == 1 and sorted([ask(a).reason or "", ask(b).reason or ""]) == ["", reason]


def test_outside_the_hours_it_waits_for_the_morning(shop, wa):
    wa.clock.at(23)
    order(shop)
    run()
    assert wa.sent == []
    wa.clock.forward(days=1)
    wa.clock.at(9)
    run()
    assert len(wa.sent) == 1


def test_paused_agents_send_nothing(shop, wa):
    pause(shop)
    oid = order(shop)
    run()
    assert wa.sent == [] and ask(oid).reason == "paused"


def test_the_test_message(shop, wa):
    assert shop.post("/api/cod/whatsapp/test", json={"phone": "123"}).status_code == 422
    assert shop.post("/api/cod/whatsapp/test", json={"phone": fw.CUSTOMER}).status_code == 200
    wa.report(shop, "read")
    wa.tap(shop, "cancel")
    v = shop.get("/api/cod/whatsapp").json()
    assert (v["test"]["status"], v["test"]["answer"], v["used"]["today"], v["results"]["messages"]) == ("read", "cancel", 1, 0)
    for _ in range(4):
        shop.post("/api/cod/whatsapp/test", json={"phone": fw.CUSTOMER})
    assert shop.post("/api/cod/whatsapp/test", json={"phone": fw.CUSTOMER}).status_code == 429
    wa.clock.forward(days=1)
    wa.queue = [131042]
    r = shop.post("/api/cod/whatsapp/test", json={"phone": fw.CUSTOMER})
    assert r.status_code == 502 and "98200" not in r.text


# ------------------------------------------------------------------ when WhatsApp can't deliver

def test_a_number_that_is_not_on_whatsapp(shop, wa):
    now, later = order(shop), None
    wa.queue = [131026]
    run()
    later = order(shop)
    run()
    wa.report(shop, "failed", code=131026)
    assert ask(now).reason == ask(later).reason == "bad_number"
    assert shop.get("/api/cod/whatsapp").json()["used"]["monthCost"] == 0  # only delivered messages cost anything


def test_a_busy_whatsapp_is_tried_again_and_then_given_up(shop, wa):
    oid = order(shop)
    wa.queue = [130429, httpx.ConnectError("down")]
    for _ in range(3):
        run()
        wa.clock.forward(minutes=16)
    assert len(wa.sent) == 1 and ask(oid).state == "asked"
    other = order(shop)
    wa.queue = [130429] * 9
    for _ in range(6):
        run()
        wa.clock.forward(minutes=16)
    assert len(wa.queue) == 5 and ask(other).reason == "site" and ask(other).asked_at is None


def test_a_problem_with_our_own_account_hands_it_back_and_logs_only_the_code(shop, wa, caplog):
    oid = order(shop)
    wa.queue = [190]
    with caplog.at_level(logging.DEBUG):
        run()
    assert ask(oid).reason == "site" and "190" in caplog.text and "9820012345" not in caplog.text and "wa-token" not in caplog.text


@pytest.mark.parametrize("lost", [httpx.ReadTimeout("slow"), httpx.Response(502, text="bad gateway")])
def test_when_unsure_it_never_sends_twice(shop, wa, lost):
    oid = order(shop)
    wa.queue = [lost]
    run()
    run()
    assert wa.sent == [] and ask(oid).state == "asked"
    with dbmod.SessionLocal() as s:
        mid = s.scalar(select(WhatsAppMessage.id))
    # it did arrive: the report names our own id, and the answer works
    m = {"wamid": "wamid.x", "to": "919820012345", "biz_opaque_callback_data": mid,
         "template": {"components": [{}, {"parameters": [{"payload": f"cod:{mid}:confirm"}]}]}}
    wa.report(shop, "delivered", m)
    wa.tap(shop, "confirm", m)
    assert look(shop, oid)[1] == "confirmed"


def test_reports_out_of_order_and_what_a_message_cost(shop, wa):
    order(shop)
    run()
    wa.report(shop, "read")
    wa.report(shop, "sent")
    wa.report(shop, "failed", code=131026)
    with dbmod.SessionLocal() as s:
        assert s.execute(select(WhatsAppMessage.status, WhatsAppMessage.cost)).one() == ("read", 12)
    wa.report(shop, "read", category="marketing")  # Meta moved the template to its dearer category
    assert results(shop)["cost"] == 87


# ------------------------------------------------------------------ the address Meta calls

def test_forged_foreign_and_broken_notifications(shop, wa):
    oid = order(shop)
    run()
    assert wa.tap(shop, "confirm", secret="guess") == 401
    assert shop.post("/api/whatsapp/events", content=b"{}").status_code == 401
    assert wa.tap(shop, "confirm", number_id="999") == 200  # another number's
    m = {**wa.sent[0], "wamid": "wamid.other"}  # an answer to some other message
    assert wa.tap(shop, "confirm", m) == 200
    assert wa.post(shop, {"messages": "x", "statuses": [1, {}, {"id": "a", "status": "delivered"}]}) == 200
    assert wa.says(shop, "please leave it with the neighbour") == 200
    assert look(shop, oid)[1] == "needed" and ask(oid).state == "asked"


def test_meta_checks_the_address(client, wa):
    q = "/api/whatsapp/events?hub.mode=subscribe&hub.challenge=42&hub.verify_token="
    assert client.get(q + "verify-me").text == "42" and client.get(q + "nope").status_code == 403


def test_the_schedule_is_protected(client, wa, monkeypatch):
    assert client.get("/api/cron/whatsapp").status_code == 503
    monkeypatch.setattr(settings, "cron_secret", "s3cret")
    assert client.get("/api/cron/whatsapp").status_code == 401
    assert client.get("/api/cron/whatsapp", headers={"Authorization": "Bearer s3cret"}).json()["steps"] == 0


# ------------------------------------------------------------------ privacy

def test_the_number_is_never_shown_or_exported(shop, wa):
    order(shop)
    run()
    wa.tap(shop, "cancel")
    pages = [shop.get(u).text for u in ("/api/cod", "/api/cod/whatsapp", "/api/orders", "/api/activity", "/api/approvals")]
    z = zipfile.ZipFile(io.BytesIO(shop.get("/api/auth/account/export").content))
    pages += [z.read(n).decode() for n in z.namelist()]
    assert not any("9820012345" in p for p in pages)
    row = z.read("customer_asks.csv").decode()
    assert "2345" in row and "phone_enc" not in row and "hash" not in row
    a = ask()
    assert "9820012345" not in f"{a.phone_enc}{a.phone_hash}" and shop.get("/api/cod").json()["orders"][0]["ask"]["last4"] == "2345"


def test_the_number_is_deleted_30_days_after_the_order_closes(shop, wa):
    done, recent, never = order(shop), order(shop), order(shop)
    for oid in (done, recent):
        shop.post(f"/api/cod/orders/{oid}/confirm")
        shop.post(f"/api/orders/{oid}/dispatch")
        shop.post(f"/api/orders/{oid}/deliver")
    now = utcnow()
    with dbmod.SessionLocal() as s:
        s.execute(update(CustomerAsk).values(created_at=now - timedelta(days=60), state="closed"))
        s.execute(update(MarketplaceOrder).where(MarketplaceOrder.id == done).values(delivered_at=now - timedelta(days=31)))
        s.execute(update(MarketplaceOrder).where(MarketplaceOrder.id == recent).values(delivered_at=now - timedelta(days=28)))
        s.commit()
    assert run()["numbersDeleted"] == 1
    a = ask(done)
    assert (a.phone_enc, a.phone_hash, a.phone_last4, a.person_hash) == (None,) * 4 and ask(recent).phone_enc and ask(never).phone_enc
    with dbmod.SessionLocal() as s:
        s.execute(update(CustomerAsk).values(created_at=now - timedelta(days=181)))
        s.commit()
    assert run()["numbersDeleted"] == 2  # an order nobody ever closes doesn't keep one either


# ------------------------------------------------------------------ figures

def test_return_rates_wait_for_enough_orders(shop, wa):
    oid = order(shop)
    run()
    wa.tap(shop, "confirm")
    with dbmod.SessionLocal() as s:
        o, a = s.get(MarketplaceOrder, oid), s.scalar(select(CustomerAsk))
        skip = {"id", "idempotency_key", "status", "confirmation"}
        base = {c.name: getattr(o, c.name) for c in MarketplaceOrder.__table__.columns if c.name not in skip}
        o.status = "delivered"
        for n in range(59):
            yes = n < 29
            s.add(MarketplaceOrder(**base, id=f"X-{n}", idempotency_key=f"x{n}", confirmation="confirmed", status="rto" if n % (10 if yes else 3) == 0 else "delivered"))
            s.flush()
            if yes:
                s.add(CustomerAsk(id=f"A-{n}", business_id=a.business_id, order_id=f"X-{n}", channel=o.channel, state="confirmed", answer="confirm"))
        s.commit()
    c = shop.get("/api/cod/whatsapp").json()["compare"]
    assert (c["confirmed"], c["unconfirmed"], c["confirmedPct"], c["unconfirmedPct"]) == (30, 30, 10.0, 33.3)
    with dbmod.SessionLocal() as s:
        s.execute(update(MarketplaceOrder).where(MarketplaceOrder.id == "X-0").values(status="cancelled"))
        s.commit()
    c = shop.get("/api/cod/whatsapp").json()["compare"]
    assert c["confirmedPct"] is None and c["unconfirmedPct"] is None


# ------------------------------------------------------------------ Shopify

@pytest.fixture()
def store(seller, monkeypatch):
    s = fs.install(monkeypatch)
    s.wa = fw.install(monkeypatch)
    monkeypatch.setattr(settings, "whatsapp_shopify_phones", True)
    levels = {p["sku"]: p["stock"] for p in seller.get("/api/products").json()["products"]}
    s.variants["11"][3], s.variants["12"][3] = {"1": levels["EAR-001"]}, {"1": levels["PHN-003"]}
    fs.connect(seller)
    sync(seller)
    turn_on(seller)
    return s


YES = {"phone": "+919820012345", "customAttributes": [{"key": "WhatsApp order updates", "value": "Yes"}]}


def test_a_shopify_order_with_two_products_is_one_question(seller, store):
    store.contacts["7"] = YES
    store.sell("7", [("11", 1), ("12", 2)])
    sync(seller)
    run()
    [m] = store.wa.sent
    assert [p["text"] for p in m["template"]["components"][0]["parameters"]][1:] == ["1 × Earbuds + 1", "₹2,247"]  # what is left to pay, delivery included
    store.wa.tap(seller, "confirm")
    rows = seller.get("/api/orders?channel=shopify").json()["orders"]
    assert len(rows) == 2 and {r["confirmation"] for r in rows} == {"confirmed"}
    assert all(o["ask"]["state"] == "confirmed" for o in seller.get("/api/cod").json()["orders"] if o["channel"] == "shopify")


def test_a_shopify_cancellation_is_the_sellers_to_make_there(seller, store):
    turn_on(seller, autoCancel=True)
    store.contacts["7"] = YES
    store.sell("7", [("11", 1)])
    sync(seller)
    run()
    store.wa.tap(seller, "cancel")
    assert pending(seller) == [] and ask().state == "cancel_asked"
    assert any("Cancel it on Shopify" in d for _a, d in activity())
    store.orders["7"].update(cancelledAt=fs.stamp(), updatedAt=fs.stamp())
    sync(seller)
    assert ask().state == "closed"


def test_shopify_customers_who_did_not_tick_the_box_or_gave_no_number(seller, store):
    store.contacts = {"1": {"phone": "+919820012345"}, "2": {**YES, "phone": None}, "3": {**YES, "phone": "+1 650 555 1234"},
                      "4": {**YES, "customAttributes": [{"key": "WhatsApp order updates", "value": "No"}]}}
    for n in "1234":
        store.sell(n, [("12", 1)])
    sync(seller)
    run()
    with dbmod.SessionLocal() as s:
        found = {a.outside_id: (a.reason, a.phone_enc) for a in s.scalars(select(CustomerAsk))}
    assert store.wa.sent == [] and found == {"1": ("no_consent", None), "2": ("no_phone", None), "3": ("bad_number", None), "4": ("no_consent", None)}


def test_shopify_numbers_are_read_only_when_needed(seller, store, monkeypatch):
    store.sell("1", [("12", 1)], cod=False)
    monkeypatch.setattr(settings, "whatsapp_shopify_phones", False)
    store.sell("2", [("12", 1)])
    sync(seller)
    monkeypatch.setattr(settings, "whatsapp_shopify_phones", True)
    turn_on(seller, enabled=False)
    store.sell("3", [("12", 1)])
    sync(seller)
    assert "customAttributes" not in store.seen and ask() is None


def test_shopify_asks_what_is_kept_and_to_erase_it(seller, store):
    store.contacts["7"] = YES
    store.sell("7", [("12", 1)])
    sync(seller)
    assert ask().phone_enc
    fs.event(seller, "customers/data_request", {"orders_requested": [7]}, "w1")
    background()
    detail = next(d for a, d in activity() if "asked what is stored" in a)
    assert "phone number, encrypted" in detail and "9820012345" not in detail
    fs.event(seller, "customers/redact", {"orders_to_redact": [7]}, "w2")
    background()
    assert (ask().phone_enc, ask().phone_last4) == (None, None)
    run()
    assert store.wa.sent == []
    fs.event(seller, "app/uninstalled", {"id": 1}, "w3")
    background()
    fs.event(seller, "shop/redact", {"shop_domain": fs.SHOP}, "w4")
    background()
    assert ask() is None
