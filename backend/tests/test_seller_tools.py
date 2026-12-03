"""Demo freshness, restock recommendations, the reorder plan and product editing."""
from datetime import date, timedelta

from sqlalchemy import delete, func, select

from app import db as dbmod
from app.models import Business, SalesDaily
from app.seed import refresh_demo_sales


def _drop_recent_sales(business_id: int, days: int) -> None:
    """Make the demo look like it was loaded `days` days ago."""
    with dbmod.SessionLocal() as s:
        s.execute(delete(SalesDaily).where(SalesDaily.business_id == business_id,
                                           SalesDaily.day > date.today() - timedelta(days=days)))
        s.commit()


def test_demo_login_carries_sales_up_to_today(client):
    r = client.post("/api/auth/demo")
    assert r.status_code == 200, r.text
    bid = r.json()["business"]["id"]
    _drop_recent_sales(bid, 21)
    assert client.get("/api/analytics/summary", params={"days": 7}).json()["revenue"] == 0

    assert client.post("/api/auth/demo").status_code == 200  # same browser: the open copy is refreshed
    s7 = client.get("/api/analytics/summary", params={"days": 7}).json()
    assert s7["revenue"] > 0 and s7["orders"] > 0
    f = client.get("/api/analytics/forecast/EAR-001").json()
    assert f["demand30"] > 0

    with dbmod.SessionLocal() as s:
        assert s.scalar(select(func.max(SalesDaily.day)).where(SalesDaily.business_id == bid)) == date.today()
        rows = s.scalar(select(func.count()).select_from(SalesDaily).where(SalesDaily.business_id == bid))
        before = {(d, sku): u for d, sku, u in s.execute(select(SalesDaily.day, SalesDaily.sku, SalesDaily.units)
                                                          .where(SalesDaily.business_id == bid)).all()}
        # Running it again adds nothing, and filled days keep their numbers.
        assert refresh_demo_sales(s, s.get(Business, bid)) == 0
        assert s.scalar(select(func.count()).select_from(SalesDaily).where(SalesDaily.business_id == bid)) == rows

    _drop_recent_sales(bid, 3)
    with dbmod.SessionLocal() as s:
        assert refresh_demo_sales(s, s.get(Business, bid)) == 3 * 5
        after = {(d, sku): u for d, sku, u in s.execute(select(SalesDaily.day, SalesDaily.sku, SalesDaily.units)
                                                         .where(SalesDaily.business_id == bid)).all()}
    assert after == before  # same seed per (sku, day)


def test_restock_tip_needs_something_to_order(seller):
    # The lamp now has ~4 months of stock against its real sales (~3/day), but a stated rate of
    # 200/day keeps it "Critical". The forecast covers demand, so there is nothing to order.
    assert seller.post("/api/products/LED-005/stock-adjustments", json={"delta": 400, "reason": "Found pallet"}).status_code == 201
    assert seller.patch("/api/products/LED-005", json={"avgDailySales": 200}).json()["status"] == "Critical"
    recs = seller.get("/api/analytics/recommendations").json()["recommendations"]
    assert {r["sku"] for r in recs if r["id"].startswith("restock")} == {"EAR-001"}
    for r in recs:
        assert "Order 0 units" not in r["action"]


def test_reorder_plan(seller):
    plan = seller.get("/api/analytics/reorder-plan").json()
    items = {i["sku"]: i for i in plan["items"]}
    assert set(items) == {"EAR-001", "YOG-002", "PHN-003", "BOT-004", "LED-005"}
    ear = items["EAR-001"]
    assert ear["reorderQty"] > 0 and ear["urgency"] == "now"
    assert ear["quote"]["supplierId"] == "SUP-C"  # cheapest valid EAR-001 quote (₹189)
    assert ear["quote"]["quantity"] >= ear["quote"]["moq"]
    assert ear["quote"]["total"] == ear["quote"]["unitPrice"] * ear["quote"]["quantity"]
    assert ear["stockoutDate"] >= date.today().isoformat()
    # Most urgent first; anything with nothing to order is "ok" and has no quote.
    rank = {"now": 0, "soon": 1, "ok": 2}
    assert [rank[i["urgency"]] for i in plan["items"]] == sorted(rank[i["urgency"]] for i in plan["items"])
    for i in plan["items"]:
        assert (i["reorderQty"] == 0) == (i["urgency"] == "ok")
        if i["reorderQty"] == 0:
            assert i["quote"] is None
    planned = [i for i in plan["items"] if i["quote"] and not i["inProgress"]]
    assert plan["totals"]["cost"] == sum(i["quote"]["total"] for i in planned)
    assert plan["totals"]["dailyBudget"] > 0


def test_reorder_plan_skips_paused_products(seller):
    assert seller.patch("/api/products/EAR-001", json={"paused": True}).status_code == 200
    skus = {i["sku"] for i in seller.get("/api/analytics/reorder-plan").json()["items"]}
    assert "EAR-001" not in skus


def test_edit_product(seller):
    r = seller.patch("/api/products/yog-002", json={"name": "Yoga Mat Pro", "category": "Fitness Gear", "cost": 45000,
                                                    "avgDailySales": 7.5})
    assert r.status_code == 200, r.text
    p = r.json()
    assert (p["name"], p["category"], p["cost"], p["avgDailySales"]) == ("Yoga Mat Pro", "Fitness Gear", 45000, 7.5)
    assert p["price"] == 89900 and p["stock"] == 240  # price and stock have their own endpoints
    listed = {x["sku"]: x for x in seller.get("/api/products").json()["products"]}
    assert listed["YOG-002"]["name"] == "Yoga Mat Pro"
    events = seller.get("/api/activity/events", params={"q": "Product updated"}).json()["items"]
    assert events and "unit cost ₹420.00 → ₹450.00" in events[0]["detail"]


def test_edit_product_validation_and_pause(seller):
    assert seller.patch("/api/products/YOG-002", json={"cost": 89900}).status_code == 422  # not below price
    assert seller.patch("/api/products/NOPE-1", json={"name": "x"}).status_code == 404
    assert seller.patch("/api/products/YOG-002", json={"avgDailySales": 0}).status_code == 422
    r = seller.patch("/api/products/YOG-002", json={"paused": True})
    assert r.json()["paused"] is True and r.json()["status"] == "Paused"
    # A paused product can't take orders on any channel.
    order = seller.post("/api/orders", json={"channel": "amazon", "sku": "YOG-002", "quantity": 1},
                        headers={"Idempotency-Key": "test-paused-order"})
    assert order.status_code == 409
    assert seller.patch("/api/products/YOG-002", json={"paused": False}).json()["status"] == "In Stock"
    # No-op edits don't write activity.
    before = seller.get("/api/activity/events", params={"q": "Product updated"}).json()["total"]
    seller.patch("/api/products/YOG-002", json={"name": "Yoga Mat"})
    assert seller.get("/api/activity/events", params={"q": "Product updated"}).json()["total"] == before
