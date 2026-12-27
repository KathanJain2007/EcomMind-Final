"""Stock cover, run-out dates and statuses come from one place, and price explanations match the price."""
import csv
import io

import pytest
from sqlalchemy import event

from app import db as dbmod
from app.models import ActivityEvent, CompetitorPrice, Mandate, Product
from app.services import intelligence, replenishment
from tests.conftest import key, register

SAME = ("forecastDaily", "inbound", "onHandCoverDays", "coverDays", "stockoutDate", "status")


@pytest.fixture
def demo(client):
    assert client.post("/api/auth/demo").status_code == 200
    return client


def products(c):
    return {p["sku"]: p for p in c.get("/api/products").json()["products"]}


def plan(c):
    return {i["sku"]: i for i in c.get("/api/analytics/reorder-plan").json()["items"]}


def test_every_page_agrees_for_every_demo_product(demo):
    stock, items = products(demo), plan(demo)
    simple = {s for s, p in stock.items() if p["kind"] != "bundle"}
    assert set(items) == simple and any(i["inbound"] for i in items.values())
    report = {r["sku"]: r for r in demo.get("/api/reports/inventory").json()["rows"]}
    bundles = {b["sku"]: b for b in demo.get("/api/bundles").json()["bundles"]}
    for sku in simple:
        want = {k: items[sku][k] for k in SAME}
        assert {k: stock[sku][k] for k in SAME} == want, sku
        assert {k: demo.get(f"/api/products/{sku}/intelligence").json()["product"][k] for k in SAME} == want, sku
        assert {k: demo.get(f"/api/analytics/replenishment/{sku}").json()[k] for k in SAME} == want, sku
        assert {k: report[sku][k] for k in ("inbound", "onHandCoverDays", "coverDays", "status")} == {k: want[k] for k in ("inbound", "onHandCoverDays", "coverDays", "status")}
        # The status never contradicts the plan.
        assert (want["status"] == "Critical") == (items[sku]["urgency"] == "now")
        if want["status"] == "In Stock":
            assert items[sku]["urgency"] == "ok"
    for sku, b in bundles.items():
        assert {k: b[k] for k in SAME} == {k: stock[sku][k] for k in SAME}


def test_exported_inventory_matches_the_page(demo):
    export = next(r["id"] for r in demo.get("/api/activity/reports").json()["reports"] if r["id"] == "inventory")
    r = demo.get(f"/api/activity/reports/{export}.csv")
    assert r.status_code == 200, r.text
    rows = {x["SKU"]: x for x in csv.DictReader(io.StringIO(r.text.lstrip("\ufeff")))}
    for sku, p in products(demo).items():
        shown = lambda v: "" if v is None else str(v)  # noqa: E731
        assert (rows[sku]["Days on hand"], rows[sku]["Days including on the way"], rows[sku]["Status"]) == (
            shown(p["onHandCoverDays"]), shown(p["coverDays"]), p["status"]), sku


def test_stock_on_the_way_counts_but_low_stock_still_shows(demo):
    lamp = products(demo)["LED-005"]
    assert lamp["inbound"] == 50 and lamp["onHandCoverDays"] < 7 < lamp["coverDays"]
    assert lamp["status"] == "Low Stock" and plan(demo)["LED-005"]["urgency"] == "ok"
    labels = {i["label"] for i in plan(demo)["LED-005"]["why"]["inputs"]}
    assert {"Days on hand", "Days including 50 on the way"} <= labels


@pytest.mark.parametrize("paused,stock,urgency,cover,want", [
    (True, 0, "now", 0, "Paused"), (False, 0, "ok", None, "Out of Stock"), (False, 9, "now", 20, "Critical"),
    (False, 9, "soon", 20, "Low Stock"), (False, 9, "ok", 7, "Low Stock"), (False, 9, "ok", 7.1, "In Stock"), (False, 9, "ok", None, "In Stock")])
def test_status_rule(paused, stock, urgency, cover, want):
    assert replenishment.stock_status(Product(paused=paused, stock=stock), urgency, cover) == want


def test_a_bundle_is_as_urgent_as_its_products(demo):
    r = demo.post("/api/bundles", json={"sku": "DESK", "name": "Desk set", "category": "Electronics", "price": 249900,
                                        "items": [{"sku": "LED-005", "quantity": 1}, {"sku": "YOG-002", "quantity": 1}]})
    assert r.status_code == 201, r.text
    p = products(demo)
    assert p["DESK"]["status"] == p["LED-005"]["status"] and p["DESK"]["onHandCoverDays"] == p["LED-005"]["onHandCoverDays"]


def test_the_plan_is_loaded_once_not_once_per_product(seller):
    def queries(path):
        seen = []
        hook = lambda *a: seen.append(a[2])  # noqa: E731
        event.listen(dbmod.engine, "before_cursor_execute", hook)
        try:
            assert seller.get(path).status_code == 200
        finally:
            event.remove(dbmod.engine, "before_cursor_execute", hook)
        return len(seen)

    pages = ("/api/products", "/api/analytics/reorder-plan", "/api/analytics/recommendations", "/api/analytics/notifications",
             "/api/festivals")
    seller.get("/api/festivals")  # the first visit copies the calendar
    before = [queries(p) for p in pages]
    for n in range(20):
        assert seller.post("/api/products", json={"sku": f"NEW-{n}", "name": f"New {n}", "category": "Fitness", "price": 50000, "cost": 20000,
                                                  "stock": 40, "avgDailySales": 2}).status_code == 201
    assert [queries(p) for p in pages] == before


def test_another_sellers_stock_never_counts(demo, client):
    client.post("/api/auth/logout")
    register(client, email="other.seller@gmail.com")
    client.post("/api/products", json={"sku": "LED-005", "name": "My lamp", "category": "Electronics", "price": 50000, "cost": 20000, "stock": 30, "avgDailySales": 3})
    mine = products(client)
    assert set(mine) == {"LED-005"} and mine["LED-005"]["inbound"] == 0


def test_low_stock_alert_uses_the_same_cover(demo):
    r = demo.post("/api/orders", json={"channel": "amazon", "sku": "LED-005", "quantity": 1}, headers={"Idempotency-Key": key()})
    assert r.status_code == 201, r.text
    lamp = products(demo)["LED-005"]
    with dbmod.SessionLocal() as db:
        e = db.query(ActivityEvent).filter(ActivityEvent.action == "Low stock: LED Desk Lamp").order_by(ActivityEvent.id.desc()).first()
    assert e.detail == f"{lamp['stock']} units left · {lamp['onHandCoverDays']} days on hand · {lamp['coverDays']} days including 50 on the way"


# ------------------------------------------------------------------- price explanations

def suggest(sku, *, stock, lowest, band=10):
    """The suggestion when the cheapest competitor charges ``lowest`` times the product's price."""
    with dbmod.SessionLocal() as db:
        p = db.query(Product).filter_by(sku=sku).one()
        p.stock = stock
        db.query(CompetitorPrice).filter_by(sku=sku).delete()
        db.add(CompetitorPrice(business_id=p.business_id, sku=sku, channel="Flipkart", price=round(p.price * lowest / 100) * 100))
        m = db.query(Mandate).one()
        m.max_price_change_pct = band
        db.commit()
        return p.price, intelligence.price_suggestion(db, p, m)


def test_reason_when_stock_is_short(seller):
    price, s = suggest("YOG-002", stock=5, lowest=0.9)
    assert s["suggestedPrice"] == price and "Holding the price" in s["reason"] and "above it" not in s["reason"]
    price, s = suggest("YOG-002", stock=5, lowest=1.2)
    assert s["suggestedPrice"] > price and "a small increase is within your band" in s["reason"]
    price, s = suggest("YOG-002", stock=5, lowest=1.2, band=0)
    assert s["suggestedPrice"] == price and "Keeping the price" in s["reason"] and "within your band" not in s["reason"]


def test_reason_when_stock_is_fine(seller):
    price, s = suggest("YOG-002", stock=900, lowest=0.95)
    assert "aiming about 2% above it" in s["reason"] and "Holding" not in s["reason"]
    assert s["suggestedPrice"] == pytest.approx(s["lowestCompetitor"] * 1.02, abs=600) and s["limitedBy"] is None
    price, s = suggest("YOG-002", stock=900, lowest=0.5)
    assert "limited by your" in s["reason"] and s["suggestedPrice"] > s["lowestCompetitor"] * 1.1


def test_net_margins_name_their_channel(seller):
    s = seller.get("/api/products/BOT-004/intelligence").json()["pricing"]
    low = min(s["netByChannel"], key=lambda e: e["netMarginPct"])
    assert s["marginNowPct"] == pytest.approx(low["netMarginPct"], abs=0.1) and s["worstChannelNow"].lower().startswith(low["channel"])
    assert s["worstChannelAtSuggested"]
