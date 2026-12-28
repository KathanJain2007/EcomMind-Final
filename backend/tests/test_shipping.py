"""Couriers on the seller's own Shiprocket account. Most of this is about money: nothing may be booked twice, silently, or above the agreed price."""
import io
import logging
import zipfile
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, update

import fake_shiprocket as fake
from app import db as dbmod
from app.config import settings
from app.integrations import shiprocket as api
from app.integrations.channels import base
from app.models import ActivityEvent, CourierAccount, DeliveryIssue, MarketplaceOrder, Shipment, utcnow
from app.services import intake, shipping as svc
from conftest import key, register

PARCEL = {"name": "Meera Joshi", "phone": "98200 12345", "line1": "12 Lake View Road", "line2": "Near the temple", "city": "Jaipur", "state": "Rajasthan", "pincode": "302001",
          "weightG": 400, "lengthCm": 20, "widthCm": 15, "heightCm": 5, "payment": "prepaid", "value": 34900}
PRICE = 6230


@pytest.fixture()
def sr(monkeypatch):
    f = fake.FakeShiprocket()
    monkeypatch.setattr(base, "transport", httpx.MockTransport(f))
    monkeypatch.setattr(settings, "courier_open", True)
    return f


def connect(c, password=fake.PASSWORD):
    return c.post("/api/shipping/account", json={"email": fake.EMAIL, "password": password})


@pytest.fixture()
def shop(seller, sr):
    r = connect(seller)
    assert r.status_code == 201, r.text
    return seller


def order(c, channel="instagram", payment="prepaid", quantity=1):
    c.post("/api/listings", json={"channel": channel, "sku": "PHN-003"})
    r = c.post("/api/orders", headers={"Idempotency-Key": key()}, json={"channel": channel, "sku": "PHN-003", "quantity": quantity, "paymentMethod": payment, "customerPincode": "302001"})
    assert r.status_code == 201, r.text
    return r.json()["order"]["id"]


def pack(c, oid=None, **change):
    oid = oid or order(c, payment=change.get("payment", "prepaid"))
    r = c.put(f"/api/shipping/orders/{oid}", json={**PARCEL, **change})
    assert r.status_code == 200, r.text
    return oid


def item(oid, price=PRICE, courier=10, **more):
    return {"orderId": oid, "courierId": courier, "courierName": "Delhivery Surface", "price": price, **more}


def book(c, *items):
    return c.post("/api/shipping/book", json={"items": list(items)})


def booked(c, oid=None):
    oid = oid or pack(c)
    s = book(c, item(oid)).json()["shipments"][0]
    assert s["state"] == "booked", s
    return s


def error(r):
    return r.status_code, r.json()["error"]["code"]


def row(oid):
    with dbmod.SessionLocal() as db:
        return db.scalar(select(Shipment).where(Shipment.order_id == oid).order_by(Shipment.created_at.desc()))


def the_order(oid):
    with dbmod.SessionLocal() as db:
        return db.get(MarketplaceOrder, oid)


def run():
    """Everything that is waiting is due now."""
    with dbmod.SessionLocal() as db:
        db.execute(update(Shipment).where(Shipment.next_at.is_not(None)).values(next_at=utcnow()))
        db.commit()
    return svc.run_due(dbmod.SessionLocal)


def activity():
    with dbmod.SessionLocal() as db:
        return " | ".join(f"{e.action}: {e.detail}" for e in db.scalars(select(ActivityEvent).order_by(ActivityEvent.id)))


# ------------------------------------------------------------------ the account

def test_connecting_keeps_the_sign_in_sealed_and_never_returns_it(shop, sr, caplog):
    caplog.set_level(logging.DEBUG)
    view = shop.get("/api/shipping")
    assert view.json()["account"] == {"status": "active", "login": "a***@shop.in", "pickupName": "Primary", "pickupPincode": "400001", "pickupCity": "Mumbai", "updates": False, "error": None}
    with dbmod.SessionLocal() as db:
        a = db.scalar(select(CourierAccount))
        assert fake.PASSWORD not in a.login_enc and "sr-token" not in a.token_enc
    live = shop.get("/api/shipping/account")
    assert live.json()["balance"] == 100000 and [p["name"] for p in live.json()["pickups"]] == ["Godown", "Primary"]
    pack(shop)
    z = zipfile.ZipFile(io.BytesIO(shop.get("/api/auth/account/export").content))
    files = {n: z.read(n).decode() for n in z.namelist()}
    assert any("shipments" in n for n in files) and any("courier" in n for n in files)
    secrets = (fake.PASSWORD, "sr-token", "9820012345", "Lake View", "_enc", "hook_hash")
    assert not [(n, x) for n, t in {**files, "view": view.text, "live": live.text, "log": caplog.text, "activity": activity()}.items() for x in secrets if x in t]
    assert view.headers["cache-control"] == "no-store"


def test_a_wrong_password_saves_nothing_and_guessing_stops(seller, sr):
    for _ in range(5):
        assert error(connect(seller, "wrong")) == (422, "courier_sign_in")
    assert error(connect(seller)) == (429, "too_many_attempts")
    assert seller.get("/api/shipping").json()["account"] is None


def test_only_the_site_owner_until_it_opens_and_never_a_demo(seller, sr, monkeypatch):
    monkeypatch.setattr(settings, "courier_open", False)
    assert error(connect(seller)) == (503, "courier_not_available") and seller.get("/api/shipping").json()["available"] is False
    monkeypatch.setattr(settings, "courier_open", True)
    assert seller.post("/api/auth/demo").status_code == 200
    assert error(connect(seller)) == (403, "demo_account")
    assert sr.log == []


def test_sample_products_never_meet_a_real_courier(shop):
    assert error(shop.post("/api/demo/load")) == (409, "courier_connected")


def test_an_ended_token_signs_in_again_and_a_changed_password_asks_the_seller(shop, sr):
    sr.tokens.clear()
    assert shop.get("/api/shipping/account").status_code == 200 and sr.signins == 2
    sr.tokens.clear()
    sr.password = "changed"
    assert error(shop.get("/api/shipping/account")) == (409, "courier_reconnect")
    assert shop.get("/api/shipping").json()["account"]["status"] == "reconnect"
    assert connect(shop, "changed").json()["account"]["status"] == "active"


def test_choosing_a_pickup_address_and_disconnecting(shop, sr):
    assert shop.put("/api/shipping/account/pickup", json={"name": "Godown"}).json()["account"]["pickupPincode"] == "411001"
    assert error(shop.put("/api/shipping/account/pickup", json={"name": "Elsewhere"})) == (404, "pickup_not_found")
    assert shop.delete("/api/shipping/account").json()["account"] is None
    with dbmod.SessionLocal() as db:
        a = db.scalar(select(CourierAccount))
        assert (a.login_enc, a.token_enc, a.login_hint) == (None, None, None)
    assert error(shop.get("/api/shipping/account")) == (409, "courier_not_connected")


# ------------------------------------------------------------------ address, size and prices

def test_what_is_missing_is_asked_for_and_can_be_remembered(shop):
    oid = order(shop)
    p = shop.get(f"/api/shipping/orders/{oid}").json()
    assert p["blocked"] is None and p["parcel"]["missing"] == ["Phone Case"] and p["address"]["pincode"] == "302001"
    assert shop.post("/api/shipping/quotes", json={"orderIds": [oid]}).json()["quotes"][0]["code"] == "details"
    pack(shop, oid, remember=True)
    product = next(p for p in shop.get("/api/products").json()["products"] if p["sku"] == "PHN-003")
    assert (product["weightG"], product["lengthCm"], product["widthCm"], product["heightCm"]) == (400, 20, 15, 5)
    two = shop.get(f"/api/shipping/orders/{order(shop, quantity=2)}").json()["parcel"]
    assert (two["weightG"], two["lengthCm"], two["heightCm"], two["missing"]) == (800, 20, 10, [])


def test_the_phone_is_checked_kept_and_shown_only_as_its_last_digits(shop):
    oid = order(shop)
    assert error(shop.put(f"/api/shipping/orders/{oid}", json={**PARCEL, "phone": "12345"})) == (422, "invalid_phone")
    assert error(shop.put(f"/api/shipping/orders/{oid}", json={**PARCEL, "phone": None})) == (422, "invalid_phone")
    pack(shop, oid)
    r = shop.put(f"/api/shipping/orders/{oid}", json={**PARCEL, "phone": None, "city": "Ajmer"})
    assert r.json()["address"]["phoneLast4"] == "2345" and r.json()["address"]["city"] == "Ajmer" and "9820012345" not in r.text
    assert "Lake View" not in row(oid).address_enc


def test_live_prices_use_the_real_places_weight_and_cash(shop, sr):
    oid = pack(shop, order(shop, payment="cod"), payment="cod")
    q = shop.post("/api/shipping/quotes", json={"orderIds": [oid]}).json()["quotes"][0]
    assert [(c["name"], c["price"], c["days"], c["recommended"]) for c in q["couriers"]] == [("Delhivery Surface", 6230, 4, False), ("Xpressbees Air", 8800, 2, True)]
    sent = sr.asked("/courier/serviceability")[-1][3]
    assert (sent["pickup_postcode"], sent["delivery_postcode"], sent["weight"], sent["cod"], sent["length"]) == ("400001", "302001", "0.400", "1", "20")
    assert shop.get("/api/shipping/rates?pincode=302001&weightG=500").json()["couriers"][0]["price"] == 6230
    pack(shop, oid, pincode="799999", payment="cod")
    assert shop.post("/api/shipping/quotes", json={"orderIds": [oid]}).json()["quotes"][0]["code"] == "none"


@pytest.mark.parametrize("channel, words", [("amazon", "its own shipping label"), ("meesho", "its own shipping label")])
def test_marketplaces_that_print_their_own_labels_are_left_out(shop, channel, words):
    oid = order(shop, channel)
    assert words in shop.get(f"/api/shipping/orders/{oid}").json()["blocked"]
    assert error(shop.put(f"/api/shipping/orders/{oid}", json=PARCEL)) == (409, "cannot_ship")


def test_dear_goods_need_an_eway_bill(shop):
    oid = order(shop)
    assert error(shop.put(f"/api/shipping/orders/{oid}", json={**PARCEL, "value": 50_000_00})) == (422, "eway_bill_needed")
    pack(shop, oid, value=50_000_00, ewayBill="123456789012")


# ------------------------------------------------------------------ booking

def test_booking_charges_once_and_the_real_charge_replaces_the_estimate(shop, sr):
    oid = pack(shop)
    before = the_order(oid)
    s = book(shop, item(oid)).json()["shipments"][0]
    assert (s["state"], s["stage"], s["awb"], s["charge"], s["pickup"], s["pickupOn"]) == ("booked", "waiting", "AWB9000", PRICE, "asked", "2026-12-29")
    assert sr.wallet == 937.7
    o = the_order(oid)
    assert (o.shipping_estimate, o.shipping_cost, o.net_profit, o.status) == (4500, PRICE, before.net_profit - PRICE + 4500, "confirmed")
    sent = sr.asked("/orders/create/adhoc")[0][2]
    assert (sent["billing_phone"], sent["payment_method"], sent["sub_total"], sent["weight"], sent["pickup_location"]) == ("9820012345", "Prepaid", 349.0, 0.4, "Primary")
    kept = row(oid)
    assert (kept.address_enc, kept.phone_last4) == (None, None)  # Shiprocket has them now
    assert "Booked Delhivery Surface" in activity() and "Meera" not in activity()


def test_a_double_click_books_once(shop, sr):
    oid = pack(shop)
    first, second = book(shop, item(oid)).json(), book(shop, item(oid)).json()
    assert first["shipments"][0]["awb"] == second["shipments"][0]["awb"]
    assert len(sr.asked("/courier/assign/awb")) == 1 and len(sr.orders) == 1 and sr.wallet == 937.7


def test_two_clicks_at_the_same_moment_book_once(shop, sr, monkeypatch):
    """The second click arrives while the first is still talking to Shiprocket."""
    oid, inner, other = pack(shop), [], sr._assign
    def slow(*a):
        if not inner:
            inner.append(None)
            inner[0] = book(shop, item(oid)).json()["shipments"][0]["state"]
        return other(*a)
    monkeypatch.setattr(sr, "_assign", slow)
    assert book(shop, item(oid)).json()["shipments"][0]["state"] == "booked"
    assert inner == ["booking"] and len(sr.asked("/courier/assign/awb")) == 1 and sr.wallet == 937.7


@pytest.mark.parametrize("lost", ["after", httpx.ReadTimeout("slow"), httpx.Response(502), httpx.Response(200, text="<html>")])
def test_an_answer_that_never_came_is_looked_up_before_anything_is_sent_again(shop, sr, lost):
    oid = pack(shop)
    sr.fail["/courier/assign/awb"] = [lost]
    s = book(shop, item(oid)).json()["shipments"][0]
    assert s["state"] == "booking" and s["working"] and s["canCancel"] is False and "checking" in s["error"]
    assert error(shop.post(f"/api/shipping/parcels/{s['id']}/cancel")) == (409, "booking_in_progress")
    run()
    assert row(oid).state == "booked" and row(oid).charge_amount == PRICE and sr.wallet == 937.7
    assert len(sr.asked("/courier/assign/awb")) == (1 if lost == "after" else 2)


def test_the_server_stopping_after_the_courier_accepted(shop, sr, monkeypatch):
    oid, real = pack(shop), svc._booked
    with dbmod.SessionLocal() as db:
        svc.book(db, db.get(MarketplaceOrder, oid).business_id, [item(oid)])
        db.commit()
    monkeypatch.setattr(svc, "_booked", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        svc.run_due(dbmod.SessionLocal)
    monkeypatch.setattr(svc, "_booked", real)
    assert row(oid).state == "booking" and sr.wallet == 937.7
    with dbmod.SessionLocal() as db:
        db.execute(update(Shipment).values(busy_until=None))
        db.commit()
    run()
    assert row(oid).state == "booked" and sr.wallet == 937.7 and len(sr.asked("/courier/assign/awb")) == 1


def test_it_stops_asking_and_tells_the_seller_when_shiprocket_never_answers(shop, sr):
    oid = pack(shop)
    sr.fail["/courier/assign/awb"] = [httpx.ReadTimeout("slow")] * 9
    s = book(shop, item(oid)).json()["shipments"][0]
    for _ in range(8):
        run()
    assert row(oid).state == "booking" and row(oid).next_at is None and "Look in your Shiprocket account" in row(oid).error
    sr.fail.clear()
    assert shop.post(f"/api/shipping/parcels/{s['id']}/check").json()["shipment"]["state"] == "booked"


def test_a_parcel_shiprocket_does_not_know_is_not_asked_about_for_ever(shop, sr):
    unclear, moving = pack(shop), booked(shop)["orderId"]
    sr.fail["/courier/assign/awb"] = [httpx.ReadTimeout("slow")]
    book(shop, item(unclear))
    sr.fail["/shipments/9001"] = sr.fail["/courier/track/awbs"] = [httpx.Response(404, json={"message": "Not found"})] * 99
    for _ in range(12):
        run()
    assert row(unclear).state == "booking" and row(unclear).next_at is None and "Look in your Shiprocket account" in row(unclear).error
    assert row(moving).next_at is not None
    with dbmod.SessionLocal() as db:
        db.execute(update(Shipment).where(Shipment.order_id == moving).values(booked_at=utcnow() - timedelta(days=61)))
        db.commit()
    run()
    assert row(moving).closed_at and row(moving).next_at is None


@pytest.mark.parametrize("change, words", [("price", "price went up"), ("gone", "doesn't take this parcel"), ("wallet", "Recharge")])
def test_a_booking_that_cannot_be_made_costs_nothing_and_can_be_tried_again(shop, sr, change, words):
    oid = pack(shop)
    if change == "price":
        sr.couriers[0]["rate"] = 70
    elif change == "gone":
        sr.couriers.pop(0)
    else:
        sr.wallet = 10
    s = book(shop, item(oid)).json()["shipments"][0]
    assert s["state"] == "draft" and words in s["error"] and "othing was booked" in s["error"] and sr.wallet in (1000, 10)
    assert all(o["cancelled"] for o in sr.orders.values()) and the_order(oid).shipping_estimate is None
    assert shop.get(f"/api/shipping/orders/{oid}").json()["address"]["name"] == "Meera Joshi"  # nothing to type again
    if change == "wallet":
        sr.wallet = 500
        assert book(shop, item(oid)).json()["shipments"][0]["state"] == "booked"
        assert len({o["order_id"] for o in sr.orders.values()}) == 2  # a cancelled order there is never reused


def test_an_account_that_books_by_itself_is_noticed(shop, sr):
    sr.auto_assign = True
    s = book(shop, item(pack(shop), courier=24, price=9000)).json()["shipments"][0]
    assert (s["state"], s["courier"], s["charge"]) == ("booked", "Delhivery Surface", 6230) and len(sr.asked("/courier/assign/awb")) == 0


def test_a_cash_order_waits_for_the_customer_unless_the_seller_overrides(shop, sr):
    shop.put("/api/cod/settings", json={"confirmScore": 0})
    oid = pack(shop, order(shop, payment="cod"), payment="cod")
    other = pack(shop)
    r = book(shop, item(oid), item(other))
    assert error(r) == (409, "confirmation_needed") and r.json()["error"]["details"] == {"orderId": oid}
    assert row(other).state == "draft" and sr.orders == {}  # all or nothing
    s = book(shop, item(oid, override=True)).json()["shipments"][0]
    assert s["state"] == "booked" and "without the customer's confirmation" in activity()
    sr.scan(s["awb"], 6, utcnow())
    run()
    assert the_order(oid).status == "dispatched"  # the courier has it, confirmed or not


def test_a_customer_who_cancels_while_the_booking_waits_stops_it(shop, sr):
    oid = pack(shop)
    with dbmod.SessionLocal() as db:
        svc.book(db, db.get(MarketplaceOrder, oid).business_id, [{**item(oid), "override": False}])
        db.commit()
        db.execute(update(MarketplaceOrder).where(MarketplaceOrder.id == oid).values(confirmation="needed"))
        db.commit()
    run()
    assert row(oid).state == "draft" and "still has to confirm" in row(oid).error and sr.orders == {}


# ------------------------------------------------------------------ the mandate

def limits(c, **change):
    r = c.put("/api/mandate", json={**c.get("/api/mandate").json()["mandate"], **change})
    assert r.status_code == 200, r.text


def test_above_the_mandate_it_goes_to_the_approval_queue(shop, sr):
    limits(shop, dailyBudget=100_00, maxOrderValue=100_00, approvalAboveLimit=True)
    a, b = pack(shop), pack(shop)
    r = book(shop, item(a), item(b)).json()
    if r["approval"] is None:
        pytest.fail("two parcels at ₹62.30 are above ₹100")
    assert [s["state"] for s in r["shipments"]] == ["approval"] * 2 and sr.orders == {} and "above the" in r["approval"]["reasons"][0]
    assert r["approval"]["financialImpact"] == -2 * PRICE
    assert shop.post(f"/api/approvals/{r['approval']['id']}/approve").status_code == 200
    run()
    assert row(a).state == row(b).state == "booked" and sr.wallet == 875.4
    assert shop.post(f"/api/approvals/{r['approval']['id']}/approve").status_code == 200  # again changes nothing
    run()
    assert sr.wallet == 875.4


def test_a_declined_or_refused_booking_goes_back_to_the_seller(shop, sr):
    limits(shop, dailyBudget=50_00, maxOrderValue=50_00, approvalAboveLimit=True)
    oid = pack(shop)
    aid = book(shop, item(oid)).json()["approval"]["id"]
    assert shop.post(f"/api/approvals/{aid}/reject", json={"reason": "Too dear"}).status_code == 200
    assert row(oid).state == "draft"
    limits(shop, dailyBudget=50_00, maxOrderValue=50_00, approvalAboveLimit=False)
    assert error(book(shop, item(oid))) == (403, "mandate_limit") and row(oid).state == "draft" and sr.orders == {}


def test_couriers_count_towards_todays_budget_until_cancelled(shop):
    used = lambda: shop.get("/api/wallet").json()["budgetConsumedToday"]  # noqa: E731
    start = used()
    s = booked(shop)
    assert used() - start == PRICE
    shop.post(f"/api/shipping/parcels/{s['id']}/cancel")
    assert used() == start


# ------------------------------------------------------------------ cancelling

def test_cancelling_gives_the_money_back_and_the_order_can_be_booked_again(shop, sr):
    oid = pack(shop)
    before = the_order(oid)
    s = booked(shop, oid)
    done = shop.post(f"/api/shipping/parcels/{s['id']}/cancel").json()["shipment"]
    assert done["state"] == "cancelled" and sr.wallet == 1000 and all(o["cancelled"] for o in sr.orders.values())
    o = the_order(oid)
    assert (o.shipping_cost, o.shipping_estimate, o.net_profit, o.status) == (before.shipping_cost, None, before.net_profit, "confirmed")
    assert shop.post(f"/api/shipping/parcels/{s['id']}/cancel").json()["shipment"]["state"] == "cancelled"
    assert booked(shop, pack(shop, oid))["awb"] != s["awb"] and sr.wallet == 937.7


def test_a_parcel_the_courier_has_cannot_be_cancelled(shop, sr):
    s = booked(shop)
    sr.refuse_cancel = "AWB cannot be cancelled"
    r = shop.post(f"/api/shipping/parcels/{s['id']}/cancel").json()["shipment"]
    assert r["state"] == "booked" and "cannot be cancelled" in r["error"]
    sr.scan(s["awb"], 18, utcnow())
    run()
    assert error(shop.post(f"/api/shipping/parcels/{s['id']}/cancel")) == (409, "too_late")


def test_an_order_is_not_cancelled_under_a_booked_courier(shop, sr):
    s = booked(shop)
    assert error(shop.post(f"/api/orders/{s['orderId']}/cancel")) == (409, "courier_booked")
    shop.post(f"/api/shipping/parcels/{s['id']}/cancel")
    assert shop.post(f"/api/orders/{s['orderId']}/cancel").status_code == 200


def test_an_order_cancelled_on_its_store_warns_about_the_courier(shop):
    s = booked(shop)
    draft = pack(shop)
    with dbmod.SessionLocal() as db:
        from app.services import orders
        for oid in (s["orderId"], draft):
            orders.transition(db, db.get(MarketplaceOrder, oid), "cancel")
        db.commit()
    assert "Cancel the courier too" in row(s["orderId"]).error and "its courier is booked" in activity()
    assert (row(draft).state, row(draft).address_enc) == ("cancelled", None)


def test_cancelled_in_shiprocket_itself(shop, sr):
    s = booked(shop)
    sr._cancel({"awbs": [s["awb"]]})
    run()
    assert row(s["orderId"]).state == "cancelled" and the_order(s["orderId"]).shipping_estimate is None


# ------------------------------------------------------------------ tracking

def test_a_parcel_is_followed_to_the_door(shop, sr):
    s, t = booked(shop), utcnow()
    oid = s["orderId"]
    for status, at, want in ((19, 1, "confirmed"), (42, 2, "dispatched"), (17, 3, "dispatched"), (7, 4, "delivered")):
        sr.scan(s["awb"], status, t + timedelta(hours=at))
        run()
        assert the_order(oid).status == want, status
    assert row(oid).closed_at and abs(the_order(oid).delivered_at - (t + timedelta(hours=4))) < timedelta(seconds=2)
    calls = len(sr.asked("/courier/track"))
    run()
    assert len(sr.asked("/courier/track")) == calls


def test_late_and_repeated_updates_change_nothing(shop, sr):
    s, t = booked(shop), utcnow()
    def tell(status, hours, note=""):
        with dbmod.SessionLocal() as db:
            changed = svc.apply(db, db.get(Shipment, s["id"]), api.Track(status, f"S{status}", t + timedelta(hours=hours), note))
            db.commit()
            return changed
    assert tell(17, 5) and the_order(s["orderId"]).status == "dispatched"
    assert not tell(6, 2) and not tell(17, 5) and row(s["orderId"]).stage == "out"
    assert tell(7, 6) and the_order(s["orderId"]).status == "delivered"
    assert not tell(21, 5.5) and not tell(9, 9) and the_order(s["orderId"]).status == "delivered"
    with dbmod.SessionLocal() as db:
        assert db.scalar(select(DeliveryIssue).where(DeliveryIssue.order_id == s["orderId"])) is None


def test_a_failed_delivery_reaches_cod_and_returns_then_comes_back(shop, sr):
    before = next(p for p in shop.get("/api/products").json()["products"] if p["sku"] == "PHN-003")["stock"]
    s, t = booked(shop), utcnow()
    oid = s["orderId"]
    sr.scan(s["awb"], 21, t + timedelta(hours=1), "Consignee refused, call 9820012345")
    run()
    run()
    issues = [i for i in shop.get("/api/cod").json()["issues"] if i["order"]["id"] == oid]
    assert len(issues) == 1 and issues[0]["reason"] == "refused" and "9820012345" not in issues[0]["note"]
    sr.scan(s["awb"], 9, t + timedelta(hours=2))
    run()
    assert the_order(oid).status == "dispatched" and row(oid).stage == "coming_back"
    assert not [i for i in shop.get("/api/cod").json()["issues"] if i["order"]["id"] == oid]
    stock = lambda: next(p for p in shop.get("/api/products").json()["products"] if p["sku"] == "PHN-003")["stock"]  # noqa: E731
    assert stock() == before - 1  # it isn't on the shelf until it is back
    sr.scan(s["awb"], 10, t + timedelta(hours=3))
    run()
    assert the_order(oid).status == "rto" and stock() == before


def test_reweighing_changes_the_charge(shop, sr):
    s = booked(shop)
    sr.scan(s["awb"], 7, utcnow())
    run()
    sr.shipments["9000"].update(charge=95.0, weighed=True)
    run()
    assert the_order(s["orderId"]).shipping_cost == 9500 and "₹62.30 became ₹95" in activity()


def test_live_updates_only_make_us_look(shop, sr, client, monkeypatch):
    monkeypatch.setattr(settings, "public_url", "https://ecommind.test")
    tell = lambda k, awb: client.post("/api/courier/events", json={"awb": awb, "shipment_status_id": 7}, headers={"x-api-key": k}).status_code  # noqa: E731
    sr.on_save = lambda k: tell(k, api.TEST_AWB)
    s = booked(shop)
    assert shop.put("/api/shipping/account/updates", json={"on": True}).json()["account"]["updates"] is True
    assert sr.hook["url"] == "https://ecommind.test/api/courier/events"
    assert tell("wrong", s["awb"]) == 401 and tell("", s["awb"]) == 401
    assert tell(sr.hook["x-api-key"], s["awb"]) == 200
    assert the_order(s["orderId"]).status == "confirmed"  # what a message claims is never believed
    svc.run_due(dbmod.SessionLocal)
    assert row(s["orderId"]).checked_at and the_order(s["orderId"]).status == "confirmed"
    key_then = sr.hook["x-api-key"]
    assert shop.put("/api/shipping/account/updates", json={"on": False}).json()["account"]["updates"] is False
    assert tell(key_then, s["awb"]) == 401 and sr.hook["is_active"] is False


def test_another_apps_updates_are_not_taken_over_silently(shop, sr, monkeypatch):
    monkeypatch.setattr(settings, "public_url", "https://ecommind.test")
    sr.hook = {"is_active": True, "url": "https://other.app/hook", "x-api-key": "theirs"}
    assert error(shop.put("/api/shipping/account/updates", json={"on": True})) == (409, "updates_in_use") and sr.hook["url"] == "https://other.app/hook"
    assert shop.put("/api/shipping/account/updates", json={"on": True, "replace": True}).status_code == 200


# ------------------------------------------------------------------ pickup and labels

def test_a_pickup_that_fails_leaves_the_booking_and_can_be_asked_again(shop, sr):
    sr.fail["/courier/generate/pickup"] = [httpx.Response(400, json={"message": "Pickup address not serviceable"})]
    s = booked(shop)
    assert s["pickup"] == "failed" and "no pickup was arranged" in s["error"]
    again = shop.post(f"/api/shipping/parcels/{s['id']}/pickup").json()["shipment"]
    assert again["pickup"] == "asked" and again["error"] is None


def test_labels_print_together_and_only_for_booked_parcels(shop, sr):
    a, b = booked(shop), booked(shop)
    r = shop.post("/api/shipping/labels", json={"ids": [a["id"], b["id"]]})
    assert r.json() == {"url": "https://bucket.s3.amazonaws.com/labels.pdf", "missing": []} and len(sr.asked("/courier/generate/label")) == 1
    draft = row(pack(shop)).id
    assert error(shop.post("/api/shipping/labels", json={"ids": [draft]})) == (409, "not_booked")


# ------------------------------------------------------------------ one parcel, several rows · profit · privacy

def store_order(oid, outside="900", n=2):
    """Make a recorded order look like a store's order with several products."""
    with dbmod.SessionLocal() as db:
        o = db.get(MarketplaceOrder, oid)
        o.outside_id, o.origin, o.stock_units = outside, "live", o.quantity
        copy = {c.name: getattr(o, c.name) for c in MarketplaceOrder.__table__.columns}
        for i in range(1, n):
            db.add(MarketplaceOrder(**{**copy, "id": f"{oid}-{i}", "sku": "EAR-001", "product_name": "Earbuds", "idempotency_key": f"{oid}-{i}", "quantity": 2, "stock_taken": [], "stock_units": 0}))
        db.commit()


def test_an_order_with_two_products_is_one_parcel_and_its_charge_adds_up(shop, sr):
    oid = order(shop)
    store_order(oid)
    pack(shop, oid)
    assert shop.get(f"/api/shipping/orders/{oid}-1").json()["shipment"]["id"] == row(oid).id  # either row leads to the same parcel
    s = booked(shop, oid)
    assert set(s["orderIds"]) == {oid, f"{oid}-1"} and len(sr.orders) == 1 and len(sr.orders[5000]["order_items"]) == 2
    parts = [the_order(i).shipping_cost for i in (oid, f"{oid}-1")]
    assert sum(parts) == PRICE and parts == [2076, 4154]
    assert book(shop, item(f"{oid}-1")).json()["shipments"][0]["awb"] == s["awb"]
    with dbmod.SessionLocal() as db:  # the store edits the order: the real charge stays
        from app.services import orders
        o = db.get(MarketplaceOrder, oid)
        orders.set_money(o, {"shipping_cost": 9000, "net_profit": 10000})
        assert (o.shipping_cost, o.shipping_estimate, o.net_profit) == (2076, 9000, 10000 + 9000 - 2076)


def test_profit_and_loss_uses_the_real_charge(shop):
    total = lambda: shop.get("/api/profit?days=7").json()  # noqa: E731
    oid = pack(shop)
    with dbmod.SessionLocal() as db:  # P&L counts full days
        from app.models import SalesChannelDaily, SalesDaily
        o = db.get(MarketplaceOrder, oid)
        day = o.sale_day
        o.sale_day = day - timedelta(days=1)
        for m, extra in ((SalesDaily, {}), (SalesChannelDaily, {"channel": "instagram"})):
            r = db.scalar(select(m).where(m.business_id == o.business_id, m.day == o.sale_day, m.sku == "PHN-003", *([m.channel == "instagram"] if extra else [])))
            if r:
                r.units, r.orders, r.revenue = r.units + 1, r.orders + 1, r.revenue + 34900
            else:
                db.add(m(business_id=o.business_id, day=o.sale_day, sku="PHN-003", units=1, orders=1, revenue=34900, **extra))
        db.commit()
    before = total()
    booked(shop, oid)
    after = total()
    assert after["totals"]["shipping"] - before["totals"]["shipping"] == PRICE - 4500
    assert before["totals"]["netProfit"] - after["totals"]["netProfit"] == PRICE - 4500
    for part in ("byChannel", "byProduct", "byMonth"):
        assert sum(x["shipping"] for x in after[part]) == after["totals"]["shipping"]


def test_another_seller_sees_and_changes_nothing(shop, sr):
    s = booked(shop)
    oid = pack(shop)
    shop.post("/api/auth/logout")
    register(shop, "other.seller@gmail.com", business="Other")
    shop.post("/api/business/onboarding/skip")
    for r in (shop.get(f"/api/shipping/orders/{oid}"), shop.put(f"/api/shipping/orders/{oid}", json=PARCEL), shop.post(f"/api/shipping/parcels/{s['id']}/cancel"),
              shop.post("/api/shipping/labels", json={"ids": [s["id"]]}), book(shop, item(oid))):
        assert r.status_code in (404, 409) and "Meera" not in r.text, r.text
    assert shop.get("/api/shipping").json()["shipments"] == [] and row(s["orderId"]).state == "booked"


def test_addresses_do_not_outlive_their_use(shop):
    oid = order(shop)
    store_order(oid, n=1)
    pack(shop, oid)
    with dbmod.SessionLocal() as db:
        bid = db.get(MarketplaceOrder, oid).business_id
        assert "name, address and phone" in svc.kept_address(db, bid, "instagram", ["900"])
        svc.erase_customer(db, bid, "instagram", ["900"])
        db.commit()
    assert (row(oid).address_enc, row(oid).phone_last4, row(oid).pincode) == (None, None, None)
    old = pack(shop)
    with dbmod.SessionLocal() as db:
        db.execute(update(Shipment).where(Shipment.order_id == old).values(updated_at=utcnow() - timedelta(days=31)))
        db.commit()
    run()
    assert (row(old).state, row(old).address_enc) == ("cancelled", None)


def test_the_schedule_needs_its_secret(client, monkeypatch):
    assert client.get("/api/cron/courier").status_code == 503
    monkeypatch.setattr(settings, "cron_secret", "s3cret")
    assert client.get("/api/cron/courier").status_code == 401
    assert client.get("/api/cron/courier", headers={"Authorization": "Bearer s3cret"}).json()["steps"] == 0
