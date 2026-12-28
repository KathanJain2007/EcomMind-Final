"""Amazon and Flipkart, against the shapes in their documentation, and all three channels at once. Nothing here reaches them."""
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select, update

import fake_marketplaces as fm
import fake_shopify as fs
from app import db as dbmod
from app.models import ActivityEvent, ChannelConnection, ChannelItem, ChannelPush, MarketplaceListing, StockLevel, StockLocation, utcnow
from app.services import token_box
from conftest import register
from fake_channel import background, sync
from fake_marketplaces import now
from test_connections import one, units, view


def orders(c, channel, ref=None):
    return [o for o in c.get(f"/api/orders?channel={channel}").json()["orders"] if ref in (None, o["externalOrderId"])]


def later(channel, **values):
    """Move a connection's clocks, as if time had passed."""
    with dbmod.SessionLocal() as s:
        s.execute(update(ChannelConnection).where(ChannelConnection.channel == channel).values(**values))
        s.commit()


@pytest.fixture()
def amazon(monkeypatch):
    f = fm.FakeAmazon()
    fm.install(monkeypatch, f)
    return f


@pytest.fixture()
def flipkart(monkeypatch):
    f = fm.FakeFlipkart()
    fm.install(monkeypatch, f)
    return f


@pytest.fixture()
def az(seller, amazon):
    amazon.items["EAR-001"][2] = units(seller)
    assert "connected=1" in fm.connect(seller, "amazon")[1]
    r = sync(seller, "amazon")
    assert r["result"] == "completed", r
    return seller


@pytest.fixture()
def fk(seller, flipkart):
    flipkart.items["EAR-001"][4] = {"loc-a": units(seller) - 4, "loc-b": 4}
    assert "connected=1" in fm.connect(seller, "flipkart")[1]
    r = sync(seller, "flipkart")
    assert r["result"] == "completed", r
    return seller


# ------------------------------------------------------------------ Amazon

def test_amazon_connects_only_the_account_that_approved(seller, amazon):
    assert "problem=connection_failed" in fm.connect(seller, "amazon", selling_partner_id="SOMEONE-ELSE")[1]
    url, landed = fm.connect(seller, "amazon")
    q = parse_qs(urlparse(url).query)
    assert url.startswith("https://sellercentral.amazon.in/apps/authorize/consent?") and q["application_id"] == ["amzn1.sp.app"] and "version" not in q
    c = one(ChannelConnection)
    assert "connected=1" in landed and c.shop_id == "A1SELLER" and "Atz" not in c.access_token_enc + c.refresh_token_enc
    assert c.refresh_expires_at - utcnow() > timedelta(days=360)


def test_amazon_listings(az, amazon):
    d = az.get("/api/channels/amazon").json()["items"]
    assert {(i["outsideSku"], i["fulfilledBy"], i["price"]) for i in d["linked"]} == {("EAR-001", "seller", 149900), ("PHN-003", "channel", 34900)}
    assert [i["outsideSku"] for i in d["unlinked"]] == ["ODD,9"] and not [i for i in d["differences"] if i["quantity"] != i["ourQuantity"] and i["ourQuantity"]]


def test_amazon_long_catalogue_is_read_in_parts(seller, amazon):
    amazon.per_page = 1
    fm.connect(seller, "amazon"), sync(seller, "amazon")
    assert one(ChannelConnection).checked_at and len(seller.get("/api/channels/amazon").json()["items"]["linked"]) == 2


def test_orders_shipped_by_the_seller_and_by_amazon(az, amazon):
    a, b = units(az), units(az, "PHN-003")
    amazon.sell("407-1", [("EAR-001", 2)])
    amazon.sell("407-2", [("PHN-003", 3)], by="AMAZON", state="SHIPPED", pay="CreditCard")
    o = amazon.sell("407-3", [("EAR-001", 1)])
    o["salesChannel"]["channelName"] = "NON_AMAZON"  # sold elsewhere, only shipped by Amazon
    later("amazon", orders_since=utcnow() - timedelta(minutes=5))
    sync(az, "amazon")
    assert (units(az), units(az, "PHN-003")) == (a - 2, b)  # Amazon's own warehouse shipped the second one
    x, y = orders(az, "amazon", "407-1")[0], orders(az, "amazon", "407-2")[0]
    assert x["riskScore"] is None and x["confirmation"] is None  # no pincode, and the seller can't phone an Amazon customer
    assert (x["grossAmount"], x["paymentMethod"], x["status"], x["customerPincode"]) == (299800, "cod", "confirmed", None)
    assert (y["fulfilledBy"], y["status"], y["paymentMethod"]) == ("channel", "dispatched", "prepaid")
    assert not orders(az, "amazon", "407-3")


def test_amazons_own_stock_is_kept_apart(az, amazon):
    place = one(StockLocation, StockLocation.kind == "fba")
    assert place and one(StockLevel, StockLevel.location_id == place.id, StockLevel.sku == "PHN-003").quantity == 25
    amazon.warehouse["PHN-003"] = 20
    sync(az, "amazon")
    assert one(StockLevel, StockLevel.location_id == place.id, StockLevel.sku == "PHN-003").quantity == 20


def test_amazon_part_cancelled_shipped_delivered_and_partly_refunded(az, amazon):
    start = units(az)
    o = amazon.sell("408-1", [("EAR-001", 3)])
    go = lambda: (o.update(lastUpdatedTime=fm.iso()), later("amazon", orders_since=utcnow() - timedelta(minutes=5)), sync(az, "amazon"))  # noqa: E731
    go()
    o["orderItems"][0]["fulfillment"] = {"quantityFulfilled": 0, "quantityUnfulfilled": 2}
    go()
    assert units(az) == start - 2 and orders(az, "amazon", "408-1")[0]["quantity"] == 2
    o["fulfillment"]["fulfillmentStatus"], o["packages"] = "SHIPPED", [{"packageStatus": {"status": "DELIVERED"}}, {"packageStatus": {"status": "CANCELLED"}}]
    amazon.returns = ("Order ID\tMerchant SKU\tReturn quantity\tReturn delivery date\tRefunded Amount\tAmazon RMA ID\n"
                      "408-1\tEAR-001\t1\t20-Dec-2026\t1499.00\tR1\n408-1\tEAR-001\t1\t\t\tR2\n")
    amazon.pending = 1
    go()
    assert orders(az, "amazon", "408-1")[0]["status"] == "delivered" and units(az) == start - 2  # Amazon is still preparing the report
    assert view(az, "amazon")["error"] is None
    background(channel="amazon"), background(channel="amazon")
    row = orders(az, "amazon", "408-1")[0]
    assert units(az) == start - 1 and (row["returnedUnits"], row["refundedAmount"], row["status"]) == (1, 149900, "delivered")
    sync(az, "amazon")
    assert units(az) == start - 1


def test_a_pending_amazon_order_sets_stock_aside_and_cancelling_frees_it(az, amazon):
    start = units(az)
    o = amazon.sell("409-1", [("EAR-001", 1)], state="PENDING")
    del o["orderItems"][0]["proceeds"]  # not priced yet
    later("amazon", orders_since=utcnow() - timedelta(minutes=5))
    sync(az, "amazon")
    assert units(az) == start - 1
    o["fulfillment"]["fulfillmentStatus"], o["lastUpdatedTime"] = "CANCELLED", fm.iso()
    later("amazon", orders_since=utcnow() - timedelta(minutes=5))
    sync(az, "amazon")
    assert units(az) == start and orders(az, "amazon", "409-1")[0]["status"] == "cancelled"


def _rows(oid, sale, refund=0):
    fee = round(sale * 0.08, 2)
    out = [("Order", oid, "ItemPrice", "Principal", sale), ("Order", oid, "ItemFees", "Commission", -fee)]
    return out + ([("Refund", oid, "ItemPrice", "Principal", -refund)] if refund else [])


def test_settlements_arrive_once_however_they_come(az, amazon):
    amazon.sell("410-1", [("EAR-001", 1)]), amazon.sell("410-2", [("EAR-001", 2)])
    later("amazon", orders_since=utcnow() - timedelta(minutes=5))
    text = amazon.settle("R1", "S-77", [*_rows("410-1", 1499), *_rows("410-2", 2998, refund=1499)])
    sync(az, "amazon")
    d = az.get("/api/settlements").json()
    got = {r["externalOrderId"]: r for r in d["rows"]}
    assert set(got) == {"410-1", "410-2"} and got["410-1"]["actual"]["sale"] == 149900
    assert got["410-2"]["expected"]["sale"] == 149900  # half was refunded, which isn't money Amazon owes
    assert not [f for f in got["410-2"]["flags"] if f["kind"] == "short"], got["410-2"]["flags"]
    # The same settlement again as a new report, and as the seller's own upload.
    amazon.settle("R2", "S-77", [*_rows("410-1", 1499), *_rows("410-2", 2998, refund=1499)])
    sync(az, "amazon")
    r = az.post("/api/imports?dataset=settlements", files={"file": ("amazon settlement.txt", text.replace("\t1\t\t", "\t2\t\t", 1).encode())})
    assert r.status_code in (200, 201), r.text
    again = az.get("/api/settlements").json()
    assert again["totals"]["received"] == d["totals"]["received"] and again["totals"]["settledOrders"] == 2
    n = len([s for s in amazon.seen if "/documents/doc-" in s[1]])
    sync(az, "amazon")
    assert len([s for s in amazon.seen if "/documents/doc-" in s[1]]) == n  # not even downloaded again


def test_amazons_fee_estimate_replaces_our_default_but_not_the_sellers_own(az, amazon):
    l = one(MarketplaceListing, MarketplaceListing.channel == "amazon", MarketplaceListing.sku == "EAR-001")
    assert (l.commission_pct, l.commission_source) == (8.0, "channel")
    with dbmod.SessionLocal() as s:
        s.execute(update(MarketplaceListing).where(MarketplaceListing.id == l.id).values(commission_pct=11.0, commission_source=None))
        s.commit()
    amazon.referral = 0.1
    sync(az, "amazon")
    assert one(MarketplaceListing, MarketplaceListing.id == l.id).commission_pct == 11.0


def test_amazon_stock_is_sent_only_for_what_the_seller_ships(az, amazon):
    assert az.patch("/api/channels/amazon", json={"pushStock": True, "pushPrice": True}).status_code == 200
    n = units(az)
    az.post("/api/products/EAR-001/stock-adjustments", json={"delta": -3, "reason": "Count"})
    az.post("/api/products/PHN-003/stock-adjustments", json={"delta": 3, "reason": "Count"})
    sync(az, "amazon")
    assert [(s, v.get("quantity")) for s, p, v in amazon.patches if "availability" in p] == [("EAR-001", n - 3)]
    assert amazon.items["EAR-001"][2] == n - 3
    # A sale nobody has read yet moved the number, so ours isn't written over it.
    az.post("/api/products/EAR-001/stock-adjustments", json={"delta": 5, "reason": "Count"})
    amazon.sell("411-1", [("EAR-001", 1)])
    sync(az, "amazon")
    assert units(az) == n + 1 and amazon.items["EAR-001"][2] == n + 1


def test_amazon_price_refusal_is_shown_in_plain_words(az, amazon):
    az.patch("/api/channels/amazon", json={"pushPrice": True})
    from app.services import push_queue
    with dbmod.SessionLocal() as s:
        c = s.scalar(select(ChannelConnection))
        l = s.scalar(select(MarketplaceListing).where(MarketplaceListing.channel == "amazon", MarketplaceListing.sku == "EAR-001"))
        l.price = 600000
        push_queue.add(s, c, "price", ["EAR-001"])
        s.commit()
    background(channel="amazon")
    p = one(ChannelPush)
    assert p and "maximum retail price" in p.last_error and view(az, "amazon")["updateError"]


def test_amazon_says_slow_down_and_carries_on(az, amazon):
    amazon.sell("412-1", [("EAR-001", 1)])
    later("amazon", orders_since=utcnow() - timedelta(minutes=5))
    amazon.queue = [("/orders/", fm.reply({"errors": [{"code": "QuotaExceeded", "message": "x"}]}, 429, **{"x-amzn-RateLimit-Limit": "0.0056"}))]
    r = sync(az, "amazon")
    c = one(ChannelConnection)
    assert r["result"] == "partial" and "slow down" in c.last_error and timedelta(seconds=120) < c.next_sync_at - utcnow() < timedelta(seconds=200)
    background(channel="amazon")
    assert orders(az, "amazon", "412-1") and one(ChannelConnection).last_error is None
    n = len([s for s in amazon.seen if s[1].startswith("/orders/")])
    background(channel="amazon")
    assert len([s for s in amazon.seen if s[1].startswith("/orders/")]) == n  # read a moment ago


def test_amazon_lost_permission_asks_the_seller_to_connect_again(az, amazon):
    amazon.refresh = "revoked"
    later("amazon", token_expires_at=utcnow())
    sync(az, "amazon")
    c = one(ChannelConnection)
    assert c.status == "reconnect" and c.access_token_enc is None and c.refresh_token_enc is None and view(az, "amazon")["status"] == "reconnect"
    shop = c.id
    amazon.refresh = "Atzr|9"
    fm.connect(az, "amazon"), sync(az, "amazon")
    assert one(ChannelConnection).status == "active" and one(ChannelConnection).id == shop


def test_our_own_bad_keys_dont_cost_the_seller_their_connection(az, amazon):
    later("amazon", token_expires_at=utcnow())
    amazon.oauth = lambda r: fm.reply({"error": "invalid_client"}, 401)
    sync(az, "amazon")
    assert one(ChannelConnection).status == "active" and "for EcomMind to fix" in one(ChannelConnection).last_error


# ------------------------------------------------------------------ Flipkart

def test_flipkart_connects_and_knows_the_account_by_its_listings(client, seller, flipkart):
    url, landed = fm.connect(seller, "flipkart")
    q = parse_qs(urlparse(url).query)
    assert "connected=1" in landed and url.startswith("https://api.flipkart.net/oauth-service/oauth/authorize?") and q["scope"] == ["Seller_Api"]
    sync(seller, "flipkart")
    first = one(ChannelConnection)
    fm.connect(seller, "flipkart")
    assert one(ChannelConnection).id == first.id and one(ChannelConnection).shop_id == first.shop_id
    seller.post("/api/auth/logout")
    register(client, "two@gmail.com", business="Other")
    assert "problem=store_in_use" in fm.connect(client, "flipkart")[1]


def test_a_different_flipkart_account_starts_fresh(fk, flipkart):
    first = one(ChannelConnection).id
    flipkart.items = {"PHN-003": ["OTHER1", "Phone stand", 349, 499, {"w": 9}, "NON_FBF"]}
    fm.connect(fk, "flipkart")
    assert one(ChannelConnection).id != first and one(ChannelItem) is None


def test_flipkart_listings_and_locations(fk, flipkart):
    d = fk.get("/api/channels/flipkart").json()["items"]
    assert {(i["sku"], i["fulfilledBy"]) for i in d["linked"]} == {("EAR-001", "seller"), ("PHN-003", "channel")} and not d["unlinked"]  # archived one left out
    ear = one(ChannelItem, ChannelItem.item_id == "LST1")
    assert ear.quantity == units(fk) and ear.data["mrp"] == 199900


@pytest.mark.parametrize("per_unit", [True, False])
def test_flipkart_orders_move_through_their_life(fk, flipkart, per_unit):
    flipkart.per_unit = per_unit
    start = units(fk)
    a = flipkart.sell("1", "EAR-001", 2)
    b = flipkart.sell("2", "EAR-001", 1, hold=True)
    flipkart.sell("3", "PHN-003", 1)
    sync(fk, "flipkart"), sync(fk, "flipkart")
    o = orders(fk, "flipkart", "OD1")[0]
    assert units(fk) == start - 3 and (o["quantity"], o["grossAmount"], o["paymentMethod"], o["status"]) == (2, 299800, None, "confirmed")
    flipkart.move(b, "CANCELLED")
    flipkart.move(a, "SHIPPED")
    sync(fk, "flipkart")
    assert units(fk) == start - 2 and orders(fk, "flipkart", "OD2")[0]["status"] == "cancelled" and orders(fk, "flipkart", "OD1")[0]["status"] == "dispatched"
    flipkart.move(a, "DELIVERED")
    a["orderItems"][0]["orderDate"] = "2026-01-01T00:00:00+00:00"  # too old for the search by order date: only asking for it by number finds it
    sync(fk, "flipkart")
    assert orders(fk, "flipkart", "OD1")[0]["status"] == "delivered"


def test_a_split_flipkart_order_is_read_whole(fk, flipkart):
    start = units(fk)
    x, y = flipkart.sell("5", "EAR-001", 1, part="a"), flipkart.sell("5", "EAR-001", 2, part="b")
    sync(fk, "flipkart")
    assert units(fk) == start - 3 and orders(fk, "flipkart", "OD5")[0]["quantity"] == 3
    flipkart.move(x, "CANCELLED", "sellerCancellation"), flipkart.move(y, "SHIPPED")
    sync(fk, "flipkart")
    o = orders(fk, "flipkart", "OD5")
    assert units(fk) == start - 2 and [(i["quantity"], i["status"], i["grossAmount"]) for i in o] == [(2, "dispatched", 299800)]


def test_flipkart_returns_count_once_and_only_when_finished(fk, flipkart):
    start = units(fk)
    s = flipkart.sell("6", "EAR-001", 1)
    flipkart.move(s, "DELIVERED")
    r = {"returnId": "R1", "orderItemId": "I6", "listingId": "LST1", "quantity": 1, "source": "courier_return", "status": "CREATED", "updatedDate": fm.iso()}
    flipkart.returns = [r]
    sync(fk, "flipkart"), sync(fk, "flipkart")
    assert units(fk) == start - 1
    r["status"] = "COMPLETED"
    sync(fk, "flipkart"), sync(fk, "flipkart")
    assert units(fk) == start and orders(fk, "flipkart", "OD6")[0]["status"] == "rto"


def test_flipkart_stock_and_price_are_sent(fk, flipkart):
    fk.patch("/api/channels/flipkart", json={"pushStock": True, "pushPrice": True})
    n = units(fk)
    fk.post("/api/products/EAR-001/stock-adjustments", json={"delta": 2 - n, "reason": "Count"})
    sync(fk, "flipkart")
    assert flipkart.items["EAR-001"][4] == {"loc-a": 0, "loc-b": 2}
    from app.services import push_queue

    def price(v):
        with dbmod.SessionLocal() as s:
            s.scalar(select(MarketplaceListing).where(MarketplaceListing.channel == "flipkart", MarketplaceListing.sku == "EAR-001")).price = v
            push_queue.add(s, s.scalar(select(ChannelConnection)), "price", ["EAR-001"])
            s.commit()
        background(channel="flipkart")
    price(139900)
    assert flipkart.items["EAR-001"][2] == 1399 and one(ChannelPush) is None
    price(139950)
    assert "whole rupees" in one(ChannelPush).last_error
    price(250000)
    assert "above the MRP" in one(ChannelPush).last_error and flipkart.items["EAR-001"][2] == 1399


def test_flipkart_access_is_renewed_early_and_its_end_is_told(fk, flipkart):
    later("flipkart", token_expires_at=utcnow() + timedelta(days=5))
    sync(fk, "flipkart")
    c = one(ChannelConnection)
    assert c.token_expires_at - utcnow() > timedelta(days=50) and token_box.open_(c.access_token_enc) == flipkart.token
    later("flipkart", refresh_expires_at=utcnow() + timedelta(days=9))
    assert view(fk, "flipkart")["accessEndsAt"]
    flipkart.token = "changed"
    sync(fk, "flipkart")
    assert view(fk, "flipkart")["status"] == "reconnect"


def test_flipkart_paging_never_leaves_flipkart(fk, flipkart):
    flipkart.queue = [("/v3/shipments/filter/", fm.reply({"shipments": [], "hasMore": True, "nextPageUrl": "https://evil.example/x"}))]
    r = sync(fk, "flipkart")
    assert r["result"] == "failed" and "doesn't recognise" in one(ChannelConnection).last_error


# ------------------------------------------------------------------ all three at once

def test_the_last_unit_sells_on_three_channels_at_nearly_the_same_moment(seller, monkeypatch):
    shop, az, fk = fs.install(monkeypatch), fm.FakeAmazon(), fm.FakeFlipkart()
    fm.install(monkeypatch, shop, az, fk)
    seller.post("/api/products/EAR-001/stock-adjustments", json={"delta": 1 - units(seller), "reason": "Count"})
    shop.variants["11"][3], az.items["EAR-001"][2], fk.items["EAR-001"][4] = {"1": 1}, 1, {"loc-a": 1}
    fs.connect(seller), fm.connect(seller, "amazon"), fm.connect(seller, "flipkart")
    channels = ("shopify", "amazon", "flipkart")
    for ch in channels:
        assert sync(seller, ch)["result"] == "completed"
        assert seller.patch(f"/api/channels/{ch}", json={"pushStock": True}).status_code == 200
        background(channel=ch)
    fk.sell("1", "EAR-001", at=now() + timedelta(seconds=1))
    shop.sell("1", [("11", 1)], at=now() + timedelta(seconds=2))
    az.sell("400-1", [("EAR-001", 1)], at=now() + timedelta(seconds=3))
    later("amazon", orders_since=utcnow() - timedelta(minutes=5))
    for ch in ("amazon", "flipkart", "shopify", *channels):  # whichever EcomMind hears of first gets the unit
        background(channel=ch)
    got = {ch: orders(seller, ch)[0] for ch in channels}
    assert units(seller) == 0 and {ch: o["issue"] for ch, o in got.items()} == {"amazon": None, "flipkart": "oversold", "shopify": "oversold"}
    with dbmod.SessionLocal() as s:
        told = s.scalars(select(ActivityEvent.detail).where(ActivityEvent.action.like("Oversold%"))).all()
    assert len(told) == 2 and all("Restock" in t and "cancel it on" in t for t in told)
    assert (shop.variants["11"][3], az.items["EAR-001"][2], fk.items["EAR-001"][4]) == ({"1": 0}, 0, {"loc-a": 0})
    # Restocked: the seller gives the units to the waiting orders, and only the rest goes back on sale, everywhere.
    seller.post("/api/products/EAR-001/stock-adjustments", json={"delta": 5, "reason": "Restocked"})
    for ch in ("flipkart", "shopify"):
        assert seller.post(f"/api/orders/{got[ch]['id']}/stock/take").status_code == 200
    for ch in channels:
        background(channel=ch)
    assert units(seller) == 3 and (shop.variants["11"][3], az.items["EAR-001"][2], fk.items["EAR-001"][4]) == ({"1": 3}, 3, {"loc-a": 3})
