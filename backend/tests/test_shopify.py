"""Shopify, against recorded shapes from its documentation. Nothing here reaches Shopify."""
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import select, update

import fake_shopify as fs
from app import db as dbmod
from app.integrations.channels.base import ChannelError, Link
from app.integrations.channels.shopify import Shopify
from app.models import ChannelConnection, ChannelItem, ChannelPush, WebhookEvent, utcnow
from fake_channel import background, sync
from test_connections import one, orders, units, view


@pytest.fixture()
def store(monkeypatch):
    return fs.install(monkeypatch)


@pytest.fixture()
def live(seller, store):
    store.variants["11"][3] = {"1": units(seller) - 40, "2": 40}
    store.variants["12"][3] = {"1": units(seller, "PHN-003")}
    assert "connected=1" in fs.connect(seller)[1]
    r = sync(seller)
    assert r["result"] == "completed", r
    return seller


@pytest.mark.parametrize("typed,shop", [
    ("My-Shop", "my-shop.myshopify.com"), ("https://my-shop.myshopify.com/admin", "my-shop.myshopify.com"),
    ("https://admin.shopify.com/store/my-shop/products", "my-shop.myshopify.com"),
    ("evil.com", None), ("my-shop.myshopify.com.evil.com", None), ("evil.com/my-shop.myshopify.com", None), ("a@evil.com#.myshopify.com", None), ("", None),
    ("-x.myshopify.com", None), ("x.myshopify.com:444", None)])
def test_only_real_shopify_addresses(typed, shop):
    if shop:
        assert Shopify().clean_shop(typed) == shop
    else:
        with pytest.raises(ChannelError):
            Shopify().clean_shop(typed)


def test_connecting_asks_for_little_and_checks_what_comes_back(seller, store):
    assert seller.post("/api/channels/shopify/connect", json={"shop": "evil.com"}).json()["error"]["field"] == "shop"
    url, landed = fs.connect(seller, hmac_break="1", shop="other.myshopify.com")
    assert "problem=connection_failed" in landed
    q = parse_qs(urlparse(url).query)
    assert urlparse(url).netloc == fs.SHOP and q["scope"] == ["read_products,write_inventory,read_orders"]
    assert q["redirect_uri"] == ["https://ecommind.test/api/channels/shopify/callback"]
    state = parse_qs(urlparse(seller.post("/api/channels/shopify/connect", json={"shop": "asha-crafts"}).json()["url"]).query)["state"][0]
    r = seller.get("/api/channels/shopify/callback?" + fs.signed(state=state).replace("one-time", "swapped"), follow_redirects=False)
    assert "problem=connection_failed" in r.headers["location"] and one(ChannelConnection) is None  # the signature no longer fits
    store.shop["currencyCode"] = "USD"
    assert "problem=rupees_only" in fs.connect(seller)[1]
    store.shop["currencyCode"], store.scope = "INR", "read_products,read_orders"
    assert "problem=connection_failed" in fs.connect(seller)[1]
    store.scope = "write_products,write_inventory,read_orders"
    url, landed = fs.connect(seller, price=True)
    assert "connected=1" in landed and "write_products" in url and view(seller)["canPushPrice"]
    assert {t for t, _ in store.subs} == {"ORDERS_CREATE", "ORDERS_UPDATED", "ORDERS_CANCELLED", "REFUNDS_CREATE", "INVENTORY_LEVELS_UPDATE", "APP_UNINSTALLED"}
    assert {u for _, u in store.subs} == {"https://ecommind.test/api/channels/shopify/events"}


def test_listings_and_stock_per_location(live, store):
    d = live.get("/api/channels/shopify").json()
    assert [(i["sku"], i["quantity"] == i["ourQuantity"]) for i in d["items"]["linked"]] == [("EAR-001", True), ("PHN-003", True)]
    assert [(i["title"], i["quantity"]) for i in d["items"]["unlinked"]] == [("Gift wrap", None)]
    assert one(ChannelItem, ChannelItem.item_id == "11").data["levels"] == store.variants["11"][3]  # not the courier's 500


def test_an_order_brings_payment_and_pincode_and_takes_stock_once(live, store):
    a, b = units(live), units(live, "PHN-003")
    store.sell("1001", [("11", 2), ("12", 1)], unit="1000.555")
    store.sell("1002", [("12", 1)], cod=False)
    sync(live), sync(live)
    assert (units(live), units(live, "PHN-003")) == (a - 2, b - 2)
    ear = next(o for o in orders(live, "1001") if o["sku"] == "EAR-001")
    assert (ear["grossAmount"], ear["paymentMethod"], ear["customerPincode"], ear["customerCity"]) == (200111, "cod", "302001", "Jaipur")
    assert ear["riskScore"] is not None and orders(live, "1002")[0]["paymentMethod"] == "prepaid"
    assert "fake" not in str(view(live)) and view(live)["lastSyncAt"]


def test_gst_is_added_when_the_store_leaves_it_out(live, store):
    o = store.sell("1", [("11", 3)], unit="100")
    o["taxesIncluded"], o["lineItems"]["nodes"][0]["taxLines"] = False, [{"rate": 0.09}, {"rate": 0.09}]
    sync(live)
    assert orders(live, "1")[0]["grossAmount"] == 35400


def test_part_cancelled_then_returned_then_written_off(live, store):
    start = units(live)
    o = store.sell("1", [("11", 5)])
    sync(live)
    store.refund("1", 0, 1, "CANCEL")
    sync(live)
    assert units(live) == start - 4 and orders(live, "1")[0]["quantity"] == 4
    o["displayFulfillmentStatus"], o["fulfillments"] = "FULFILLED", [{"displayStatus": "IN_TRANSIT"}, {"displayStatus": "CANCELED"}]
    o["updatedAt"] = fs.stamp()
    sync(live)
    assert orders(live, "1")[0]["status"] == "dispatched"
    o["fulfillments"][0]["displayStatus"] = "DELIVERED"
    store.refund("1", 0, 1, "RETURN", "1499.00")
    store.refund("1", 0, 1, "NO_RESTOCK", "1499.00")
    sync(live), sync(live)
    row = orders(live, "1")[0]
    assert units(live) == start - 3 and (row["status"], row["returnedUnits"], row["refundedAmount"]) == ("delivered", 2, 299800)


def test_a_cancelled_order_puts_back_all_but_what_was_written_off(live, store):
    start = units(live)
    o = store.sell("1", [("11", 4)])
    sync(live)
    store.refund("1", 0, 1, "NO_RESTOCK")
    store.refund("1", 0, 3, "CANCEL")
    o["cancelledAt"], o["updatedAt"] = fs.stamp(), fs.stamp()
    sync(live), sync(live)
    assert units(live) == start - 1 and orders(live, "1")[0]["status"] == "cancelled"


def test_long_orders_long_refunds_and_many_pages_are_read_to_the_end(live, store):
    store.per_page = 2
    for n in range(5):
        store.sell(f"{n}", [("12", 1)], at=utcnow() + timedelta(seconds=n))
    a = Shopify()
    c = one(ChannelConnection)
    link = Link(fs.SHOP, store.token, {})
    got, page = [], None
    while True:
        p = a.pull_orders(link, c.connected_at - timedelta(minutes=1), page)
        got, page = got + p.rows, p.next
        if not page:
            break
    assert [o.outside_id for o in got] == list("01234")
    store.sell("77", [("11", 11)])
    for _ in range(11):
        store.refund("77", 0, 1, "RETURN", "1")
    store.refunds = {"77": store.refunds["77"]}
    o = a.pull_order(link, "77")
    assert (o.lines[0].returned, o.lines[0].restocked, o.lines[0].refunded) == (11, 11, 1100)
    assert a.pull_order(link, "404") is None


def test_stock_is_sent_over_all_locations(live, store):
    live.patch("/api/channels/shopify", json={"pushStock": True})
    here = units(live)
    live.post("/api/products/EAR-001/stock-adjustments", json={"delta": 7 - here, "reason": "Count"})  # below what the second location holds
    background()
    assert store.variants["11"][3] == {"1": 0, "2": 7} and one(ChannelPush) is None
    live.post("/api/products/EAR-001/stock-adjustments", json={"delta": 13, "reason": "Restocked"})
    background()
    assert store.variants["11"][3] == {"1": 13, "2": 7}
    assert Shopify.spread({"1": 1, "2": 2, "10": 3}, 2) == {"1": 0, "2": 0, "10": 2}


def test_one_stale_item_does_not_hold_back_the_rest(live, store):
    live.patch("/api/channels/shopify", json={"pushStock": True})
    background()
    for sku in ("EAR-001", "PHN-003"):
        live.post(f"/api/products/{sku}/stock-adjustments", json={"delta": 3, "reason": "Found"})
    store.before_set = lambda: store.sell("mid", [("11", 1)])
    background()
    assert store.variants["12"][3]["1"] == units(live, "PHN-003") and one(ChannelPush).sku == "EAR-001"
    with dbmod.SessionLocal() as s:
        s.execute(update(ChannelPush).values(next_try_at=utcnow()))
        s.commit()
    background()
    assert sum(store.variants["11"][3].values()) == units(live) and one(ChannelPush) is None


def test_an_item_shopify_does_not_count_says_so(live, store):
    live.patch("/api/channels/shopify", json={"pushStock": True})
    background()
    store.variants["12"][3] = None
    live.post("/api/products/PHN-003/stock-adjustments", json={"delta": 1, "reason": "Found"})
    background()
    assert "isn't counting stock" in view(live)["updateError"]


def test_prices_need_permission_and_the_same_gst_treatment(live, store):
    assert live.patch("/api/channels/shopify", json={"pushPrice": True}).json()["error"]["code"] == "price_access_needed"
    store.scope = "write_products,write_inventory,read_orders"
    fs.connect(live, price=True)
    sync(live)
    assert live.patch("/api/channels/shopify", json={"pushPrice": True}).status_code == 200
    live.post("/api/products/EAR-001/price", json={"newPrice": 145050, "reason": "Match"})
    background()
    assert store.variants["11"][2] == "1450.50"
    with dbmod.SessionLocal() as s:
        s.execute(update(ChannelConnection).values(details={"taxesIncluded": False}))
        s.commit()
    live.post("/api/products/EAR-001/price", json={"newPrice": 144000, "reason": "Match"})
    background()
    assert store.variants["11"][2] == "1450.50" and "don't include GST" in view(live)["updateError"]


def test_events_are_verified_and_nothing_about_the_customer_is_kept(live, store):
    start = units(live)
    o = store.sell("5", [("11", 1)])
    assert fs.event(live, "orders/create", {"id": 5}, "w1", secret="wrong") == 401
    assert [fs.event(live, "orders/create", {"id": 5}, "w1") for _ in range(2)] == [200, 200]
    assert fs.event(live, "orders/updated", {"id": 5}, "w2") == 200
    store.seen.clear()
    background()
    assert units(live) == start - 1 and store.seen.count("order(id") == 1
    store.refund("5", 0, 1, "CANCEL")
    fs.event(live, "refunds/create", {"id": 1, "order_id": 5}, "w3")
    background()
    assert units(live) == start and orders(live, "5")[0]["status"] == "cancelled"
    fs.event(live, "inventory_levels/update", {"inventory_item_id": 115, "location_id": 2, "available": 1}, "w4")
    fs.event(live, "inventory_levels/update", {"inventory_item_id": 115, "location_id": 9, "available": 900}, "w5")  # the courier's place
    background()
    row = one(ChannelItem, ChannelItem.item_id == "11")
    assert row.data["levels"]["2"] == 1 and row.quantity == sum(row.data["levels"].values()) < 900
    fs.event(live, "customers/data_request", {"shop_domain": fs.SHOP, "orders_requested": [5], "customer": {"email": "asha@x.in", "phone": "98200"}}, "w6")
    with dbmod.SessionLocal() as s:
        assert all("asha" not in str(e.data) and "98200" not in str(e.data) for e in s.scalars(select(WebhookEvent)))
    fs.event(live, "customers/redact", {"orders_to_redact": [5]}, "w7")
    background()
    assert orders(live, "5")[0]["customerPincode"] is None
    assert o["name"] == "#5"


def test_removing_the_app_in_shopify_and_the_clean_up_after(live, store):
    store.sell("5", [("11", 1)])
    sync(live)
    fs.event(live, "app/uninstalled", {"id": 1}, "w1")
    store.token = "gone"
    background()
    assert view(live)["status"] == "none" and len(orders(live)) == 1
    fs.event(live, "shop/redact", {"shop_domain": fs.SHOP}, "w2")
    background()
    assert one(ChannelConnection) is None and orders(live) == []


def test_slowing_down_and_losing_access(live, store, monkeypatch):
    slept = []
    monkeypatch.setattr("app.integrations.channels.shopify.time.sleep", slept.append)
    busy = httpx.Response(200, json={"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}], "extensions": {"cost": {
        "requestedQueryCost": 890, "throttleStatus": {"currentlyAvailable": 390, "restoreRate": 100}}}})
    store.queue = [busy]
    assert sync(live)["result"] == "completed" and slept == [5.0]
    store.queue = [busy] * 4
    r = sync(live)
    assert r["result"] == "partial" and "slow down" in r["connection"]["error"]
    store.queue = [httpx.Response(503)]
    assert sync(live)["result"] == "partial"
    with dbmod.SessionLocal() as s:
        s.execute(update(ChannelConnection).values(token_expires_at=utcnow()))
        s.commit()
    assert sync(live)["result"] == "completed" and store.token == "shpat_3"
    store.refresh = "revoked"
    with dbmod.SessionLocal() as s:
        s.execute(update(ChannelConnection).values(token_expires_at=utcnow()))
        s.commit()
    assert sync(live)["connection"]["status"] == "reconnect"


def test_an_address_shopify_has_not_approved_does_not_stop_the_order(live, store):
    o = store.sell("1", [("11", 1)])
    o["shippingAddress"] = None
    body = {"data": {"orders": {"pageInfo": {"hasNextPage": False}, "nodes": [o]}}, "errors": [{"message": "not approved", "extensions": {"code": "ACCESS_DENIED"}}]}
    store.queue = [httpx.Response(200, json=body)]
    background("schedule")
    assert orders(live, "1")[0]["customerPincode"] is None
