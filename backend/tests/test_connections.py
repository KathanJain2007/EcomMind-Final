"""The shared connection layer, proved with a pretend channel: access, isolation, orders, stock, retries and clean-up."""
import io
import logging
import zipfile
from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import func, select, update

from app import db as dbmod
from app.config import settings
from app.integrations.channels.base import AccessLost, Line, Order, Return, TryLater
from app.models import (
    ActivityEvent, ChannelConnection, ChannelItem, ChannelPush, HeldOrder, MarketplaceOrder, SalesDaily, StockLocation, StockLevel, SyncRun, WebhookEvent,
)
from app.services import channel_sync, intake, stock, token_box
from app.services.channel_sync import wake as real_wake  # conftest replaces it for every other test
from conftest import key, register
from fake_channel import NOW, background, connect, install, sync


@pytest.fixture()
def shop(monkeypatch):
    return install(monkeypatch)


@pytest.fixture()
def live(seller, shop):
    """Connected and through its first sync. The pretend shop's quantities start equal to EcomMind's."""
    for i in shop.items.values():
        i[3] = {p["sku"]: p["stock"] for p in seller.get("/api/products").json()["products"]}.get(i[0], i[3])
    connect(seller)
    assert sync(seller)["result"] == "completed"
    return seller


def units(c, sku="EAR-001"):
    return next(p for p in c.get("/api/products").json()["products"] if p["sku"] == sku)["stock"]


def orders(c, ref=None):
    rows = [o for o in c.get("/api/orders?channel=shopify").json()["orders"]]
    return [o for o in rows if o["externalOrderId"] == f"#{ref}"] if ref else rows


def one(model, *where):
    with dbmod.SessionLocal() as s:
        return s.scalar(select(model).where(*where))


def view(c, channel="shopify"):
    return next(m for m in c.get("/api/marketplaces").json()["marketplaces"] if m["id"] == channel)["connection"]


# ------------------------------------------------------------------ access

def test_no_connection_without_an_encryption_key(seller, shop, monkeypatch):
    for bad in ("", "not-a-key"):
        monkeypatch.setattr(settings, "connection_keys", bad)
        r = seller.post("/api/channels/shopify/connect", json={"shop": "x"})
        assert r.status_code == 503 and r.json()["error"]["code"] == "connections_not_configured"
        assert view(seller)["canConnect"] is False


def test_tokens_are_encrypted_and_never_leave(live, caplog):
    c = one(ChannelConnection)
    assert "secret-access" not in c.access_token_enc and token_box.open_(c.access_token_enc) == "secret-access"
    caplog.set_level(logging.DEBUG)
    sync(live)
    pages = "".join(live.get(u).text for u in ("/api/marketplaces", "/api/channels/shopify", "/api/activity"))
    z = zipfile.ZipFile(io.BytesIO(live.get("/api/auth/account/export").content))
    assert "channel_connections.csv" in z.namelist()
    everything = pages + caplog.text + "".join(z.read(n).decode("utf-8-sig") for n in z.namelist())
    for secret in ("secret-access", "secret-refresh", c.access_token_enc, c.refresh_token_enc, "_enc", "state_hash"):
        assert secret not in everything


def test_the_encryption_key_can_be_changed(live, monkeypatch):
    old, new = settings.connection_keys, Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "connection_keys", f"{new},{old}")
    assert sync(live)["result"] == "completed"
    monkeypatch.setattr(settings, "connection_keys", new)  # the old one is gone
    assert token_box.open_(one(ChannelConnection).refresh_token_enc) == "secret-refresh"
    assert sync(live)["result"] == "completed"
    monkeypatch.setattr(settings, "connection_keys", Fernet.generate_key().decode())
    assert sync(live)["result"] == "failed" and view(live)["status"] == "reconnect"


def test_the_way_back_works_once_and_only_for_who_started_it(client, shop):
    from urllib.parse import parse_qs, urlparse
    register(client)
    url = client.post("/api/channels/shopify/connect", json={"shop": "asha-shop"}).json()["url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    back = lambda **p: client.get("/api/channels/shopify/callback", params=p, follow_redirects=False).headers["location"]  # noqa: E731
    assert "problem=connection_expired" in back(state="made-up", code="x")
    mine = client.cookies.get("ecommind_session")
    client.cookies.clear()
    assert "problem=signed_out" in back(state=state, code="x")
    register(client, "seller.two@outlook.com", business="Other")
    assert "problem=connection_expired" in back(state=state, code="x")  # someone else's browser
    client.cookies.clear()
    client.cookies.set("ecommind_session", mine)
    assert "connected=1" in back(state=state, code="x")
    assert "problem=connection_expired" in back(state=state, code="x")  # and never twice


def test_a_demo_cannot_connect_and_a_connected_store_cannot_load_samples(client, shop, live):
    assert live.post("/api/demo/load").json()["error"]["code"] == "store_connected"
    client.cookies.clear()
    client.post("/api/auth/demo")
    assert client.post("/api/channels/shopify/connect", json={"shop": "x"}).json()["error"]["code"] == "demo_account"


def test_one_seller_can_never_reach_anothers_connection(live, shop):
    item = one(ChannelItem).id
    mine = live.cookies.get("ecommind_session")
    live.cookies.clear()
    register(live, "seller.two@outlook.com", business="Other")
    calls = len(shop.calls)
    for method, path, body in (("get", "", None), ("delete", "", None), ("post", "/sync", None), ("patch", "", {"pushStock": True}),
                               ("put", f"/items/{item}", {"sku": "EAR-001"}), ("post", f"/items/{item}/resolve", {"use": "ours"})):
        r = live.request(method.upper(), f"/api/channels/shopify{path}", json=body)
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_connected"
    assert view(live)["status"] == "none" and len(shop.calls) == calls
    url = live.post("/api/channels/shopify/connect", json={"shop": "asha-shop"}).json()["url"]  # nor take over the same shop
    r = live.get("/api/channels/shopify/callback", params={"state": url.split("state=")[1].split("&")[0]}, follow_redirects=False)
    assert "problem=store_in_use" in r.headers["location"]
    live.cookies.clear()
    live.cookies.set("ecommind_session", mine)
    assert view(live)["status"] == "active"


def test_an_expiring_token_is_swapped_and_a_dead_one_asks_the_seller(live, shop):
    with dbmod.SessionLocal() as s:
        s.execute(update(ChannelConnection).values(token_expires_at=NOW() + timedelta(minutes=1)))
        s.commit()
    assert sync(live)["result"] == "completed" and "refresh" in shop.calls
    assert token_box.open_(one(ChannelConnection).access_token_enc) == "secret-access-2"
    shop.fail["orders"] = AccessLost("Shopify Storefront's permission has ended. Connect again.")
    r = sync(live)
    assert r["result"] == "failed" and r["connection"]["status"] == "reconnect" and "Connect again" in r["connection"]["error"]
    assert one(ChannelConnection).access_token_enc is None
    assert live.post("/api/channels/shopify/sync").status_code == 409
    shop.fail.clear()
    since = one(ChannelConnection).connected_at
    connect(live)
    c = one(ChannelConnection)
    assert c.status == "active" and c.connected_at == since  # the gap still counts: those orders take stock


# ------------------------------------------------------------------ orders and stock

def test_an_order_with_several_products_takes_stock_once(live, shop):
    a, b = units(live), units(live, "PHN-003")
    shop.sell("1001", [("v1", 2), ("v2", 1)], payment="cod", pincode="302001", city="Jaipur")
    for _ in range(3):  # seen again and again
        sync(live)
    assert (units(live), units(live, "PHN-003")) == (a - 2, b - 1)
    rows = orders(live, "1001")
    assert {(o["sku"], o["quantity"], o["status"], o["origin"]) for o in rows} == {("EAR-001", 2, "confirmed", "live"), ("PHN-003", 1, "confirmed", "live")}
    assert all(o["riskScore"] for o in rows)  # payment and pincode reach the COD check


def test_cancelled_and_returned_units_come_back_once(live, shop):
    start = units(live)
    o = shop.sell("1", [("v1", 3)])
    sync(live)
    o.lines[0].cancelled, o.lines[0].amount, o.updated_at = 1, 2 * 149900, NOW()
    sync(live), sync(live)
    assert units(live) == start - 2 and orders(live, "1")[0]["quantity"] == 2 and orders(live, "1")[0]["grossAmount"] == 299800
    o.status, o.updated_at = "delivered", NOW()
    o.lines[0].returned = o.lines[0].restocked = 1
    sync(live), sync(live)
    row = orders(live, "1")[0]
    assert units(live) == start - 1 and row["status"] == "delivered" and row["returnedUnits"] == 1
    o.lines[0].returned, o.lines[0].restocked, o.updated_at = 2, 1, NOW()  # the second one came back broken
    sync(live)
    assert units(live) == start - 1 and orders(live, "1")[0]["status"] == "returned"

    c = shop.sell("2", [("v1", 4)])
    sync(live)
    assert units(live) == start - 5
    c.status, c.updated_at = "cancelled", NOW()
    c.lines[0].cancelled = 4
    sync(live), sync(live)
    assert units(live) == start - 1 and orders(live, "2")[0]["status"] == "cancelled"


def test_an_older_copy_arriving_late_changes_nothing(live, shop):
    start = units(live)
    o = shop.sell("1", [("v1", 1)])
    older = Order.from_json(o.as_json())
    o.status, o.updated_at = "cancelled", NOW() + timedelta(seconds=5)
    o.lines[0].cancelled = 1
    with dbmod.SessionLocal() as s:
        c = s.scalar(select(ChannelConnection))
        first = Order.from_json({**older.as_json()})
        intake.Intake(s, c).take_in([first])
        intake.Intake(s, c).take_in([o])
        intake.Intake(s, c).take_in([older])
        s.commit()
    assert units(live) == start and orders(live, "1")[0]["status"] == "cancelled"


def test_orders_from_before_the_connection_never_touch_stock(live, shop):
    start = units(live)
    old = shop.sell("old", [("v1", 5)], at=NOW() - timedelta(days=3), updated=NOW(), here=False)
    sync(live)
    row = orders(live, "old")[0]
    assert units(live) == start and row["origin"] == "import" and row["quantity"] == 5
    old.status, old.updated_at = "cancelled", NOW()
    old.lines[0].cancelled = 5
    sync(live)
    assert units(live) == start and orders(live, "old")[0]["status"] == "cancelled"


def test_an_order_already_imported_or_typed_in_is_not_added_twice(live, shop):
    start, today = units(live), NOW()
    live.post("/api/orders", json={"channel": "shopify", "sku": "EAR-001", "quantity": 2, "externalOrderId": "#77"}, headers={"Idempotency-Key": key()})
    csv = f"order_id,sku,units,date,revenue,channel\n#78,EAR-001,1,{(today - timedelta(days=2)).date()},1499,shopify\n#79,EAR-001,1,{today.isoformat()},1499,shopify\n"
    r = live.post("/api/imports", files={"file": ("orders.csv", csv)}, data={"dataset": "orders"})
    assert r.status_code in (200, 201), r.text
    assert units(live) == start - 2
    before = one(SalesDaily, SalesDaily.sku == "EAR-001", SalesDaily.day == today.astimezone(intake.IST).date())
    shop.sell("77", [("v1", 2)])
    shop.sell("78", [("v1", 1)], at=today - timedelta(days=2), updated=today, here=False)
    shop.sell("79", [("v1", 1)])  # sold after connecting, but the file got here first
    sync(live), sync(live)
    assert [len(orders(live, r)) for r in ("77", "78", "79")] == [1, 1, 1]
    assert units(live) == start - 3  # 77 took its stock when typed in; 78 is old; only 79 still had to
    after = one(SalesDaily, SalesDaily.sku == "EAR-001", SalesDaily.day == today.astimezone(intake.IST).date())
    assert (after.units, after.orders) == (before.units, before.orders)


def test_two_orders_for_the_last_unit(live, shop):
    p = units(live)
    live.post("/api/products/EAR-001/stock-adjustments", json={"delta": 1 - p, "reason": "Count"})
    shop.sell("a", [("v1", 1)])
    shop.sell("b", [("v1", 1)], at=NOW() + timedelta(seconds=1))
    sync(live)
    a, b = orders(live, "a")[0], orders(live, "b")[0]
    assert units(live) == 0 and (a["issue"], b["issue"]) == (None, "oversold")
    act = one(ActivityEvent, ActivityEvent.action.like("Oversold%"))
    assert act.status == "warning" and "cancel it on Shopify" in act.detail
    assert view(live)["oversold"] == 1
    assert live.post(f"/api/orders/{b['id']}/stock/take").status_code == 409  # still none
    live.post("/api/products/EAR-001/stock-adjustments", json={"delta": 3, "reason": "Restocked"})
    assert live.post(f"/api/orders/{b['id']}/stock/take").json()["order"]["issue"] is None
    assert units(live) == 2 and live.post(f"/api/orders/{b['id']}/stock/take").status_code == 409


def test_an_oversold_order_that_is_cancelled_gives_nothing_back(live, shop):
    live.post("/api/products/EAR-001/stock-adjustments", json={"delta": -units(live), "reason": "Count"})
    o = shop.sell("a", [("v1", 1)])
    sync(live)
    o.status, o.updated_at, o.lines[0].cancelled = "cancelled", NOW(), 1
    sync(live)
    assert units(live) == 0 and orders(live, "a")[0]["issue"] is None


def test_unknown_items_wait_until_the_seller_links_them(live, shop):
    start = units(live, "PHN-003")
    shop.sell("5", [("v9", 2), ("v1", 1)])
    sync(live)
    assert [o["sku"] for o in orders(live, "5")] == ["EAR-001"]
    d = live.get("/api/channels/shopify").json()
    odd = d["items"]["unlinked"][0]
    assert odd["outsideSku"] == "ODD-9" and odd["heldOrders"] == 1 and d["connection"]["heldOrders"] == 1
    n = len(live.get("/api/products").json()["products"])
    assert live.put(f"/api/channels/shopify/items/{odd['id']}", json={"sku": "NOPE"}).status_code == 404
    r = live.put(f"/api/channels/shopify/items/{odd['id']}", json={"sku": "phn-003"})
    assert r.json()["ordersTakenIn"] == 1 and units(live, "PHN-003") == start - 2
    assert len(live.get("/api/products").json()["products"]) == n and one(HeldOrder) is None
    live.put(f"/api/channels/shopify/items/{odd['id']}", json={"sku": "EAR-001"})  # linked differently later: past sales stay put
    ear = units(live)
    sync(live)
    assert units(live) == ear and len(orders(live, "5")) == 2


def test_two_items_with_one_sku_are_left_to_the_seller(seller, shop):
    shop.items["v3"] = ["EAR-001", "Earbuds copy", 149900, 1]
    connect(seller), sync(seller)
    assert {i["title"] for i in seller.get("/api/channels/shopify").json()["items"]["unlinked"]} == {"Earbuds", "Earbuds copy", "Unknown thing"}


def test_a_bundle_takes_and_gives_back_its_parts(live, shop):
    r = live.post("/api/bundles", json={"name": "Duo", "sku": "DUO-1", "category": "Electronics", "price": 160000, "items": [{"sku": "EAR-001", "quantity": 2}, {"sku": "PHN-003", "quantity": 1}]})
    assert r.status_code in (200, 201), r.text
    shop.items["v4"] = ["DUO-1", "Duo", 160000, 0]
    sync(live)
    a, b = units(live), units(live, "PHN-003")
    o = shop.sell("7", [("v4", 3)])
    sync(live)
    assert (units(live), units(live, "PHN-003")) == (a - 6, b - 3)
    o.lines[0].cancelled, o.lines[0].amount, o.updated_at = 1, 320000, NOW()
    sync(live)
    assert (units(live), units(live, "PHN-003")) == (a - 4, b - 2)


def test_returns_reported_on_their_own_count_once(live, shop):
    start = units(live)
    o = shop.sell("1", [("v1", 2)], status="delivered")
    shop.returns = [Return("1", "v1", 1, 1, at=NOW(), line_id="r1", refunded=149900), Return("nope", "v1", 1, 1)]
    sync(live), sync(live)
    row = orders(live, "1")[0]
    assert units(live) == start - 1 and row["returnedUnits"] == 1 and row["refundedAmount"] == 149900 and row["status"] == "delivered"
    o.updated_at = NOW()  # a new copy of the order knows nothing of the return
    sync(live)
    assert units(live) == start - 1
    shop.returns.append(Return("1", "v1", 1, 0, at=NOW(), line_id="r2"))
    sync(live), sync(live)
    assert units(live) == start - 1 and orders(live, "1")[0]["status"] == "returned"


# ------------------------------------------------------------------ sending

def test_nothing_is_sent_until_the_seller_turns_it_on(live, shop):
    live.post("/api/products/EAR-001/stock-adjustments", json={"delta": -10, "reason": "Damaged"})
    live.post("/api/products/EAR-001/price", json={"newPrice": 145000, "reason": "Match"})
    sync(live)
    assert shop.pushes == [] and one(ChannelPush) is None
    diff = live.get("/api/channels/shopify").json()["items"]["differences"]
    assert [(d["sku"], d["quantity"] - d["ourQuantity"], d["price"], d["ourPrice"]) for d in diff] == [("EAR-001", 10, 149900, 145000)]
    r = live.patch("/api/channels/shopify", json={"pushStock": True})
    assert r.json()["connection"]["pushStock"] is True
    background()
    assert ("stock", "v1", units(live)) in shop.pushes and shop.items["v1"][2] == 149900  # stock only
    live.patch("/api/channels/shopify", json={"pushPrice": True})
    background()
    assert not [p for p in shop.pushes if p[0] == "price"]  # prices that differed before stay as they are
    live.post("/api/products/EAR-001/price", json={"newPrice": 144000, "reason": "Match"})
    background()
    assert shop.items["v1"][2] == 144000
    assert one(ActivityEvent, ActivityEvent.action.like("Updated 1 listing on Shopify%")) is not None


def test_a_price_outside_the_mandate_waits_for_approval(live, shop):
    live.patch("/api/channels/shopify", json={"pushPrice": True})
    r = live.post("/api/products/EAR-001/price", json={"newPrice": 90000, "reason": "Clearance"})
    background()
    assert shop.items["v1"][2] == 149900, r.text
    a = live.get("/api/approvals?status=pending").json()["approvals"][0]
    assert live.post(f"/api/approvals/{a['id']}/approve").status_code == 200
    background()
    assert shop.items["v1"][2] == 90000


def test_a_change_here_wakes_the_sync(live, shop, monkeypatch):
    woken = []
    monkeypatch.setattr(channel_sync, "wake", lambda ids: woken.extend(ids))
    live.post("/api/products/EAR-001/stock-adjustments", json={"delta": -1, "reason": "Damaged"})
    assert woken == []  # updates are off
    live.patch("/api/channels/shopify", json={"pushStock": True})
    live.post("/api/products/EAR-001/stock-adjustments", json={"delta": -1, "reason": "Damaged"})
    live.post("/api/products/EAR-001/stock-adjustments", json={"delta": -10**5, "reason": "Too many"})  # refused
    assert len(woken) == 2 and set(woken) == {one(ChannelConnection).id}


def test_a_sale_between_reading_and_sending_is_not_overwritten(live, shop):
    live.patch("/api/channels/shopify", json={"pushStock": True})
    background()
    live.post("/api/products/EAR-001/stock-adjustments", json={"delta": 5, "reason": "Found"})
    here = units(live)

    def sale():
        shop.on_push = None
        shop.sell("mid", [("v1", 1)])
    shop.on_push = sale
    background()
    push = one(ChannelPush)
    assert push.attempts == 1 and push.last_error and push.next_try_at > NOW()
    with dbmod.SessionLocal() as s:
        s.execute(update(ChannelPush).values(next_try_at=NOW()))
        s.commit()
    background()
    assert units(live) == here - 1 == shop.items["v1"][3] and one(ChannelPush) is None


def test_retries_wait_longer_each_time(live, shop):
    live.patch("/api/channels/shopify", json={"pushStock": True})
    background()
    live.post("/api/products/EAR-001/stock-adjustments", json={"delta": -1, "reason": "Damaged"})
    waits = []
    for _ in range(3):
        shop.on_push = lambda: shop.items["v1"].__setitem__(3, shop.items["v1"][3] + 1)
        background()
        p = one(ChannelPush)
        waits.append(round((p.next_try_at - NOW()).total_seconds() / 60))
        with dbmod.SessionLocal() as s:
            s.execute(update(ChannelPush).values(next_try_at=NOW()))
            s.commit()
    assert waits == [1, 5, 15]


def test_stock_in_a_marketplace_warehouse_is_never_offered_elsewhere(live, shop):
    live.patch("/api/channels/shopify", json={"pushStock": True})
    loc = live.post("/api/stock-locations", json={"name": "FBA Mumbai", "kind": "fba"})
    assert loc.status_code in (200, 201), loc.text
    with dbmod.SessionLocal() as s:
        p = stock.find(s, s.scalar(select(ChannelConnection.business_id)), "EAR-001")
        place = s.scalar(select(StockLocation.id))
        stock.transfer(s, p, 30, None, place, "")
        s.commit()
    background()
    assert shop.items["v1"][3] == units(live) - 30
    shop.sell("9", [("v1", 1)])
    sync(live)
    assert one(StockLevel).quantity == 30


def test_the_seller_can_settle_a_difference_either_way(live, shop):
    shop.items["v1"][3] += 7
    sync(live)
    d = live.get("/api/channels/shopify").json()["items"]["differences"][0]
    here = units(live)
    assert live.post(f"/api/channels/shopify/items/{d['id']}/resolve", json={"use": "ours"}).json()["error"]["code"] == "updates_off"
    live.post(f"/api/channels/shopify/items/{d['id']}/resolve", json={"use": "theirs"})
    assert units(live) == here + 7 and live.get("/api/channels/shopify").json()["items"]["differences"] == []


# ------------------------------------------------------------------ passes, events and scheduling

def test_an_unfinished_sync_picks_up_where_it_stopped(seller, shop):
    shop.per_page = 1
    connect(seller)
    shop.fail["orders"] = TryLater("Shopify Storefront asked EcomMind to slow down.", 40)
    for n in range(5):
        shop.sell(f"o{n}", [("v1", 1)], at=NOW() + timedelta(milliseconds=n))
    r = sync(seller)
    assert r["result"] == "partial" and r["connection"]["error"]
    assert shop.calls.count("products") == 3
    shop.fail.clear()
    real, seen = shop.pull_orders, []

    def two_pages(link, since, page):
        if len(seen) == 2:
            seen.append("stop")
            raise TryLater("busy", 30)
        seen.append(page)
        return real(link, since, page)
    shop.pull_orders = two_pages
    assert sync(seller)["result"] == "partial" and len(orders(seller)) == 2
    assert sync(seller)["result"] == "completed" and len(orders(seller)) == 5
    assert seen[:2] == [None, "1"] and seen[3] == "2"  # not from the start again
    assert view(seller)["error"] is None


def test_the_same_event_twice_does_nothing(live, shop):
    start = units(live)
    shop.sell("1", [("v1", 1)])
    send = lambda sign="good", **e: live.post("/api/channels/shopify/events", json=e, headers={"x-sign": sign}).status_code  # noqa: E731
    assert send("bad", id="e1", kind="order", data={"order": "1"}) == 401 and one(WebhookEvent) is None
    for _ in range(3):
        assert send(id="e1", kind="order", data={"order": "1"}) == 200
    with dbmod.SessionLocal() as s:
        assert s.scalar(select(func.count()).select_from(WebhookEvent)) == 1
    background()
    assert units(live) == start - 1 and shop.calls.count("order") == 1
    assert send(id="e2", kind="order", shop="somebody-else", data={"order": "1"}) == 200  # not a shop we know: nothing kept
    with dbmod.SessionLocal() as s:
        assert s.scalar(select(func.count()).select_from(WebhookEvent)) == 1


def test_removal_and_privacy_events(live, shop):
    shop.sell("1", [("v1", 1)], pincode="302001", city="Jaipur", payment="cod")
    sync(live)
    send = lambda **e: live.post("/api/channels/shopify/events", json=e, headers={"x-sign": "good"})  # noqa: E731
    send(id="p1", kind="customer_request", data={"orders": ["1"]})
    send(id="p2", kind="customer_erase", data={"orders": ["1"]})
    background()
    assert orders(live, "1")[0]["customerPincode"] is None and one(ActivityEvent, ActivityEvent.action.like("A customer asked%"))
    send(id="p3", kind="uninstalled")
    background()
    c = one(ChannelConnection)
    assert c.status == "disconnected" and c.access_token_enc is None and view(live)["status"] == "none" and orders(live, "1")
    send(id="p4", kind="shop_erase")
    background()
    assert one(ChannelConnection) is None and not orders(live) and one(ChannelItem) is None


def test_the_scheduled_batch_is_protected_and_takes_turns(live, shop, monkeypatch):
    url = "/api/cron/channel-sync"
    assert live.get(url).status_code == 503
    monkeypatch.setattr(settings, "cron_secret", "s3cret")
    assert live.get(url).status_code == 401 and live.post(url, headers={"Authorization": "Bearer nope"}).status_code == 401
    ok = {"Authorization": "Bearer s3cret"}
    n = len(shop.calls)
    assert live.get(url, headers=ok).json()["completed"] == 0 and len(shop.calls) == n  # nothing is due yet
    with dbmod.SessionLocal() as s:
        s.execute(update(ChannelConnection).values(next_sync_at=NOW() - timedelta(minutes=1)))
        s.commit()
    assert live.get(url, headers=ok).json()["completed"] == 1
    with dbmod.SessionLocal() as s:
        s.execute(update(ChannelConnection).values(busy_until=NOW() + timedelta(minutes=1), next_sync_at=NOW()))
        s.commit()
    assert live.get(url, headers=ok).json()["completed"] == 0  # another pass has it
    assert live.post(url, params={"connection": one(ChannelConnection).id}, headers=ok).json() == {"status": "busy"}


def test_disconnecting_deletes_the_access_and_reconnecting_starts_fresh(live, shop):
    shop.sell("1", [("v1", 1)])
    sync(live)
    live.patch("/api/channels/shopify", json={"pushStock": True})
    here = units(live)
    r = live.delete("/api/channels/shopify")
    c = one(ChannelConnection)
    assert r.json()["connection"]["status"] == "none" and not c.access_token_enc and not c.refresh_token_enc and not c.push_stock
    assert one(ChannelPush) is None and len(orders(live)) == 1
    assert live.post(f"/api/orders/{orders(live)[0]['id']}/dispatch").status_code == 200  # the seller runs it by hand again
    shop.sell("2", [("v1", 1)], at=NOW() - timedelta(seconds=2))
    connect(live), sync(live)
    assert units(live) == here and len(orders(live, "1")) == len(orders(live, "2")) == 1  # sold while disconnected: recorded only


def test_a_connected_orders_status_is_not_changed_by_hand(live, shop):
    shop.sell("1", [("v1", 1)])
    sync(live)
    assert live.post(f"/api/orders/{orders(live)[0]['id']}/cancel").json()["error"]["code"] == "managed_on_channel"


def test_deleting_the_account_removes_the_connection_and_gives_access_back(live, shop):
    shop.sell("1", [("v9", 1)])
    sync(live)
    assert live.post("/api/auth/account/delete", json={"email": "seller.one@gmail.com", "password": "Tr4de-Desk-Mumbai"}).status_code == 204
    assert "disconnect" in shop.calls
    for model in (ChannelConnection, ChannelItem, HeldOrder, SyncRun, WebhookEvent, MarketplaceOrder):
        assert one(model) is None


def test_meesho_and_instagram_stay_on_file_import(seller):
    assert {i: view(seller, i)["label"] for i in ("meesho", "instagram")} == {"meesho": "File import", "instagram": "File import"}
    assert seller.post("/api/channels/meesho/connect", json={}).status_code == 422


def test_a_paused_product_or_listing_shows_none_on_the_store(live, shop):
    live.patch("/api/channels/shopify", json={"pushStock": True})
    background()
    assert live.patch("/api/products/EAR-001", json={"paused": True}).status_code == 200
    background()
    assert shop.items["v1"][3] == 0
    live.patch("/api/products/EAR-001", json={"paused": False})
    background()
    assert shop.items["v1"][3] == units(live)
    listing = next(l for l in live.get("/api/listings").json()["listings"] if l["channel"] == "shopify" and l["sku"] == "EAR-001")["id"]
    live.patch(f"/api/listings/{listing}", json={"status": "paused"})
    background()
    assert shop.items["v1"][3] == 0


def test_a_file_that_repeats_a_live_order_adds_nothing(live, shop):
    shop.sell("90", [("v1", 1)])
    sync(live)
    here = units(live)
    csv = f"order_id,sku,units,date,revenue,channel\n#90,EAR-001,1,{NOW().date()},1499,shopify\n"
    live.post("/api/imports", files={"file": ("orders.csv", csv)}, data={"dataset": "orders"})
    assert len(orders(live, "90")) == 1 and orders(live, "90")[0]["origin"] == "live" and units(live) == here


def test_after_disconnecting_the_seller_can_cancel_by_hand(live, shop):
    o = shop.sell("1", [("v1", 3)])
    o.lines[0].cancelled, o.lines[0].amount = 1, 2 * 149900
    start = units(live)
    sync(live)
    live.delete("/api/channels/shopify")
    assert live.post(f"/api/orders/{orders(live)[0]['id']}/cancel").status_code == 200 and units(live) == start


def test_waking_a_sync_asks_our_own_protected_address(live, monkeypatch, caplog):
    import httpx
    from app.integrations.channels import base
    asked = []

    def answer(r):
        asked.append((str(r.url), r.headers["authorization"]))
        raise httpx.ReadTimeout("still working")
    monkeypatch.setattr(base, "transport", httpx.MockTransport(answer))
    monkeypatch.setattr(settings, "public_url", "https://ecommind.test")
    monkeypatch.setattr(settings, "cron_secret", "s3cret")
    real_wake({"CON-1"})
    assert asked == [("https://ecommind.test/api/cron/channel-sync?connection=CON-1", "Bearer s3cret")] and "s3cret" not in caplog.text


def test_addresses_channels_are_called_at_are_not_logged(client, monkeypatch, caplog):
    import httpx
    from app.integrations.channels import base
    monkeypatch.setattr(base, "transport", httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    with caplog.at_level(logging.INFO):  # the level of the server's own log
        base.call("X", "GET", "https://x.test/token?code=one-time-code")
    assert "one-time-code" not in caplog.text and logging.getLogger("httpx").level == logging.WARNING


def test_a_database_from_before_connections_is_upgraded(tmp_path):
    from sqlalchemy import create_engine, inspect, text
    from app import migrations
    from app.models import Base
    eng = create_engine(f"sqlite:///{tmp_path}/old.db")
    migrations.migrate(eng)
    added = {"outside_id", "outside_items", "outside_updated_at", "fulfilled_by", "issue", "stock_units", "returned_units", "refunded_amount", "outside_returns"}
    with eng.begin() as c:
        c.execute(text("DROP INDEX ix_marketplace_orders_outside_id"))
        for col in added:
            c.execute(text(f"ALTER TABLE marketplace_orders DROP COLUMN {col}"))
        c.execute(text("ALTER TABLE marketplace_listings DROP COLUMN commission_source"))
        for t in ("held_orders", "channel_pushes", "channel_items", "webhook_events", "sync_runs", "channel_auth_states", "channel_connections"):
            c.execute(text(f"DROP TABLE {t}"))
        c.execute(text("DELETE FROM schema_version WHERE version >= 15"))
    migrations.migrate(eng)
    migrations.migrate(eng)  # and again without harm
    look = inspect(eng)
    for t in Base.metadata.sorted_tables:
        assert {c.name for c in t.columns} <= {c["name"] for c in look.get_columns(t.name)}, t.name


def test_a_channel_is_open_to_sellers_only_once_the_owner_says_so(seller, shop, monkeypatch):
    monkeypatch.setattr(settings, "open_channels", ())
    assert seller.get("/api/channels").json() == {"live": []}
    assert (view(seller)["label"], view(seller)["canConnect"]) == ("File import", False)
    assert seller.post("/api/channels/shopify/connect", json={"shop": "x"}).status_code == 503
    monkeypatch.setattr("app.services.connections.is_admin", lambda user: True)
    assert (view(seller)["label"], view(seller)["canConnect"]) == ("Live sync", True)
    connect(seller)
    monkeypatch.setattr(settings, "open_channels", ("shopify",))
    assert seller.get("/api/channels").json() == {"live": ["shopify"]} and view(seller, "meesho")["label"] == "File import"
