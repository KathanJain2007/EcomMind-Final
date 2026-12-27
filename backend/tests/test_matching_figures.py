"""The same measure shows the same value on every page."""
import csv
import io
from datetime import timedelta

import pytest

from app import db as dbmod
from app.models import Business, Escrow, Product, SalesDaily, StockMovement
from app.seed import DEMO_PRODUCTS, SUPPLIER_QUOTES
from app.services import forecasting, metrics, outcomes, pricing
from tests.conftest import key


@pytest.fixture
def demo(client):
    assert client.post("/api/auth/demo").status_code == 200
    return client


def get(c, path, **params):
    r = c.get(path, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def set_stock(sku, units):
    with dbmod.SessionLocal() as db:
        db.query(Product).filter_by(sku=sku).update({"stock": units})
        db.commit()


def test_products_to_order_leaves_out_restocks_under_way(demo):
    with dbmod.SessionLocal() as db:  # nothing on the way, so the lamp and the yoga mat must be ordered now
        db.query(Escrow).update({"status": "released"})
        db.commit()
    set_stock("LED-005", 1)
    set_stock("YOG-002", 1)
    p = get(demo, "/api/analytics/reorder-plan")
    now = {i["sku"]: i["inProgress"] for i in p["items"] if i["urgency"] == "now"}
    assert {"LED-005", "YOG-002"} <= set(now) and now["YOG-002"] and not now["LED-005"]  # a mat deal is being negotiated
    assert p["totals"]["products"] == sum(1 for busy in now.values() if not busy)


def test_recommended_stock_comes_only_from_the_plan(seller):
    plan = {i["sku"]: i for i in get(seller, "/api/analytics/reorder-plan")["items"]}
    for sku, item in plan.items():
        intel = get(seller, f"/api/products/{sku}/intelligence")
        assert intel["replenishment"]["orderUpTo"] == item["orderUpTo"] and "recommendedStock" not in intel["forecast"]


def test_festival_stock_uses_the_forecast_not_the_typed_in_rate(seller):
    products = {p["sku"]: p for p in get(seller, "/api/products")["products"]}
    events = get(seller, "/api/festivals")["events"]
    assert events
    for e in events:
        want = sum(products[s]["normalDaily"] for s in e["suggestedSkus"]) * max(e["expectedDemandMultiplier"] - 1, 0) * e["durationDays"]
        assert e["stockBufferNeeded"] == round(want), e["name"]
    seller.patch("/api/products/EAR-001", json={"avgDailySales": 500})  # 90 days of real sales outweigh it
    assert get(seller, "/api/festivals")["events"] == events


def test_normal_day_leaves_festivals_out(seller):
    with dbmod.SessionLocal() as db:
        ctx = forecasting.context(db, db.query(Business).one().id)
        f = forecasting.forecast(ctx, db.query(Product).filter_by(sku="EAR-001").one())
        extra = f["festival"]["extraUnits"] if f["festival"] else 0
    assert f["normalDaily"] * 30 == pytest.approx(sum(f["predictedDaily"][:30]) - extra, abs=1.5)


def test_price_impact_uses_the_30_day_forecast(seller):
    sold = get(seller, "/api/products")["products"]
    expected = next(p for p in sold if p["sku"] == "EAR-001")["ownDemand30"]
    with dbmod.SessionLocal() as db:
        assert pricing._monthly_impact(db, db.query(Product).filter_by(sku="EAR-001").one(), 1000, None) == 1000 * expected


def test_restock_projection_uses_the_forecast(demo):
    with dbmod.SessionLocal() as db:
        e = db.query(Escrow).filter_by(sku="BOT-004").one()
        mv = db.query(StockMovement).filter_by(ref=e.id, kind="restock_receipt").one()
        p = db.query(Product).filter_by(sku="BOT-004").one()
        mv.delta, mv.resulting_stock = 100_000, 100_000  # the old stock covered nothing
        e.delivered_at = e.delivered_at.replace(hour=6)
        start = outcomes._day(e.delivered_at) + timedelta(days=1)
        days = max(0, (metrics.ist_today() - start).days)
        sold = sum(r.units for r in db.query(SalesDaily).filter(SalesDaily.sku == "BOT-004", SalesDaily.day >= start, SalesDaily.day < metrics.ist_today()))
        ahead = round(sum(forecasting.forecast(forecasting.context(db, p.business_id), p)["predictedDaily"][:30 - days]))
        r = outcomes._restock(db, e)
        assert r["status"] == "measuring" and f"{ahead:,} more sold in the next {30 - days} days, so about {sold + ahead:,} by day 30" in r["why"]


@pytest.mark.parametrize("days", [7, 30])
def test_business_reports_cover_the_overviews_days(seller, days):
    seller.post("/api/orders", json={"channel": "amazon", "sku": "EAR-001", "quantity": 1}, headers={"Idempotency-Key": key()})  # sold today
    revenue = get(seller, "/api/analytics/summary", days=days)["revenue"]
    assert get(seller, "/api/activity/reports", days=days)["snapshot"]["revenue"] == revenue
    rows = list(csv.DictReader(io.StringIO(seller.get("/api/activity/reports/sales.csv", params={"days": days}).text.lstrip("\ufeff"))))
    assert round(sum(float(r["Revenue (INR)"]) for r in rows) * 100) == revenue
    assert metrics.ist_today().isoformat() not in {r["Date"] for r in rows}


def test_listing_rows_add_up_to_the_channel_cards(seller):
    cards = {m["id"]: m for m in get(seller, "/api/marketplaces")["marketplaces"]}
    rows = get(seller, "/api/listings")["listings"]
    assert cards["amazon"]["revenue"] > 0
    for ch, card in cards.items():
        mine = [r for r in rows if r["channel"] == ch]
        assert (sum(r["revenue"] for r in mine), sum(r["unitsSold"] for r in mine), sum(r["ordersCount"] for r in mine)) == (
            card["revenue"], card["units"], card["orders"]), ch


def test_demo_costs_are_close_to_what_suppliers_quote():
    for p in DEMO_PRODUCTS:
        quotes = [q[3] for q in SUPPLIER_QUOTES if q[2] == p["sku"]]
        assert quotes and max(quotes) <= p["cost"] <= min(quotes) * 1.25, p["sku"]


def test_margin_at_risk_is_called_margin(seller):
    with dbmod.SessionLocal() as db:
        db.query(Escrow).update({"status": "released"})
        db.commit()
    set_stock("LED-005", 1)
    r = next(x for x in get(seller, "/api/analytics/recommendations")["recommendations"] if x["id"] == "restock-LED-005")
    assert r["impactValue"] and "gross margin at risk" in r["impact"]
