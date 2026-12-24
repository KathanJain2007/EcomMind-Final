"""Phase 4: forecasting, catalogue and stock locations, COD risk, escrow receipts and disputes, column matching and order imports."""
import io
import json
from datetime import timedelta

import pytest

from app import db as dbmod
from app.models import (
    Business, DeliveryIssue, Escrow, FestivalEvent, MarketplaceOrder, Product, ReturnStat, SalesChannelDaily, SalesDaily, StockMovement, WalletTxn,
)
from app.services import escrow as escrow_svc
from app.services import forecasting, metrics, replenishment, stock
from app.services.imports import DATASETS, WRITERS
from tests.conftest import key, register
from tests.test_escrow import accepted, balance

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64


def order(c, sku="EAR-001", channel="amazon", qty=1, **extra):
    return c.post("/api/orders", json={"channel": channel, "sku": sku, "quantity": qty, **extra}, headers={"Idempotency-Key": key()})


def product(c, sku):
    return next(p for p in c.get("/api/products").json()["products"] if p["sku"] == sku)


def up(c, name, text, **form):
    return c.post("/api/imports", files={"file": (name, io.BytesIO(text.encode()), "text/csv")}, data=form)


def code(r):
    return r.json()["error"]["code"]


# ------------------------------------------------------------------- forecasting

def flat_history(units, days=60, lift=None):
    """Replace the earbuds' sales with a steady rate; ``lift`` = {days ago: factor}."""
    with dbmod.SessionLocal() as db:
        biz = db.query(Business).one()
        db.query(SalesDaily).filter_by(sku="EAR-001").delete()
        for d in range(1, days + 1):
            u = round(units * (lift or {}).get(d, 1))
            db.add(SalesDaily(business_id=biz.id, sku="EAR-001", day=metrics.ist_today() - timedelta(days=d), units=u, orders=u, revenue=u * 149900))
        db.query(FestivalEvent).delete()
        db.commit()


def test_forecast_has_ordered_ranges_and_a_measured_accuracy(seller):
    f = seller.get("/api/analytics/forecast/EAR-001").json()
    for k in ("range7", "range30"):
        assert f[k]["p10"] < f[k]["p50"] < f[k]["p90"]
    ahead = [x for x in f["series"] if "predicted" in x]
    assert all(x["low"] <= x["predicted"] <= x["high"] for x in ahead)
    assert f["basis"] == "history" and f["confidencePct"] == f["backtest"]["accuracyPct"]
    acc = seller.get("/api/analytics/forecast-accuracy").json()
    row = next(p for p in acc["products"] if p["sku"] == "EAR-001")
    assert row["backtest"] == f["backtest"] and row["demand30"] == f["demand30"]  # same number on every page
    assert acc["tested"] == 5 and acc["accuracyPct"] == round(sum(p["backtest"]["accuracyPct"] for p in acc["products"]) / 5)


def test_backtest_only_uses_the_days_before_the_test(seller):
    flat_history(10, lift={d: 3 for d in range(1, 15)})  # sales tripled inside the test window
    f = seller.get("/api/analytics/forecast/EAR-001").json()
    assert f["backtest"]["sold"] == 420 and f["backtest"]["predicted"] < 200  # it couldn't have known


def test_festival_in_the_calendar_raises_the_forecast(seller):
    flat_history(20)
    with dbmod.SessionLocal() as db:
        biz = db.query(Business).one()
        p = db.query(Product).filter_by(sku="EAR-001").one()
        ctx = forecasting.context(db, biz.id)
        ctx.events = []
        plain = forecasting.forecast(ctx, p)
        assert abs(plain["demand7"] - 140) <= 7 and plain["festival"] is None
        t = metrics.ist_today()
        ctx.events = [(t, t + timedelta(days=6), ["Electronics"], 2.0)]
        lifted = forecasting.forecast(ctx, p)
        assert lifted["demand7"] > 1.7 * plain["demand7"] and lifted["festival"]["extraUnits"] > 0
        ctx.events = [(t, t + timedelta(days=6), ["Fitness"], 2.0)]
        assert forecasting.forecast(ctx, p)["demand7"] == plain["demand7"]  # another category's festival


def test_new_product_falls_back_to_its_stated_rate_or_category(seller):
    body = {"sku": "NEW-1", "name": "New speaker", "category": "Electronics", "price": 99900, "cost": 50000, "stock": 10}
    assert seller.post("/api/products", json={**body, "avgDailySales": 4}).status_code == 201
    assert seller.post("/api/products", json={**body, "sku": "NEW-2"}).status_code == 201
    stated = seller.get("/api/analytics/forecast/NEW-1").json()
    category = seller.get("/api/analytics/forecast/NEW-2").json()
    assert stated["basis"] == "new" and stated["backtest"] is None and stated["confidencePct"] is None and stated["demand30"] > 60
    assert category["basis"] == "new" and category["demand30"] > 0 and category["basisNote"]


# ------------------------------------------------------------------- catalogue

def test_gst_rate_and_hsn_feed_every_margin(seller):
    before = seller.get("/api/profit", params={"days": 30}).json()["totals"]
    assert code(seller.patch("/api/products/EAR-001", json={"gstRate": 7})) == "invalid_gst_rate"
    assert code(seller.patch("/api/products/EAR-001", json={"hsnCode": "85A"})) == "invalid_hsn"
    p = seller.patch("/api/products/EAR-001", json={"gstRate": 5, "hsnCode": "8518 30"}).json()
    assert (p["gstRate"], p["hsnCode"]) == (5, "851830")
    after = seller.get("/api/profit", params={"days": 30}).json()["totals"]
    assert after["gst"] < before["gst"] and after["netProfit"] > before["netProfit"] and after["revenue"] == before["revenue"]
    o = order(seller).json()["order"]
    assert o["taxAmount"] == round(o["grossAmount"] * 5 / 105)


def test_variants_need_distinct_options(seller):
    ok = seller.patch("/api/products/PHN-003", json={"variantGroup": "Case", "variantOptions": {"Colour": "Black"}})
    assert ok.json()["variantOptions"] == {"Colour": "Black"}
    assert code(seller.patch("/api/products/BOT-004", json={"variantGroup": "case", "variantOptions": {"colour": "black"}})) == "variant_exists"
    assert seller.patch("/api/products/BOT-004", json={"variantGroup": "case", "variantOptions": {"Colour": "Red"}}).json()["variantGroup"] == "Case"
    assert seller.patch("/api/products/PHN-003", json={"variantGroup": ""}).json()["variantOptions"] is None


def make_bundle(c, **extra):
    return c.post("/api/bundles", json={"sku": "KIT", "name": "Kit", "category": "Fitness", "price": 160000,
                                        "items": [{"sku": "YOG-002", "quantity": 1}, {"sku": "BOT-004", "quantity": 2}], **extra})


def test_bundle_stock_and_cost_follow_its_components(seller):
    b = make_bundle(seller).json()
    assert b["stock"] == 75 // 2 and b["cost"] == 42000 + 2 * 31000 and b["kind"] == "bundle"
    assert seller.post("/api/listings", json={"channel": "shopify", "sku": "KIT"}).status_code == 201
    r = order(seller, "KIT", "shopify", 3)
    assert r.status_code == 201 and r.json()["stock"] == (75 - 6) // 2
    assert product(seller, "BOT-004")["stock"] == 69 and product(seller, "YOG-002")["stock"] == 237
    seller.post(f"/api/orders/{r.json()['order']['id']}/cancel")
    assert product(seller, "BOT-004")["stock"] == 75 and product(seller, "KIT")["stock"] == 37
    seller.patch("/api/products/BOT-004", json={"cost": 30000})
    assert product(seller, "KIT")["cost"] == 42000 + 2 * 30000
    # Its own stock and cost can't be set, and a failed sale leaves every component alone.
    assert code(seller.post("/api/products/KIT/stock-adjustments", json={"delta": 5, "reason": "count"})) == "bundle_stock"
    assert code(seller.patch("/api/products/KIT", json={"cost": 1})) == "bundle_cost"
    assert code(order(seller, "KIT", "shopify", 40)) == "insufficient_stock"
    assert product(seller, "YOG-002")["stock"] == 240


def test_bundle_rules(seller):
    assert code(make_bundle(seller, items=[{"sku": "YOG-002", "quantity": 1}])) == "bundle_too_small"
    assert code(make_bundle(seller, items=[{"sku": "NOPE", "quantity": 2}])) == "unknown_component"
    assert make_bundle(seller).status_code == 201
    assert code(make_bundle(seller, sku="KIT2", items=[{"sku": "KIT", "quantity": 2}])) == "nested_bundle"


def test_bundle_demand_is_ordered_as_components(seller):
    make_bundle(seller)
    with dbmod.SessionLocal() as db:
        biz = db.query(Business).one()
        bottle = db.query(Product).filter_by(sku="BOT-004").one()
        before = replenishment.plan_product(db, bottle)["demand30"]
        for d in range(1, 41):
            db.add(SalesDaily(business_id=biz.id, sku="KIT", day=metrics.ist_today() - timedelta(days=d), units=5, orders=5, revenue=800000))
        db.commit()
        after = replenishment.plan_product(db, bottle)["demand30"]
        assert after - before >= 0.8 * 2 * 5 * 30
    assert "KIT" not in {i["sku"] for i in seller.get("/api/analytics/reorder-plan").json()["items"]}


def test_stock_locations_keep_marketplace_units_apart(seller):
    loc = seller.post("/api/stock-locations", json={"name": "FBA Mumbai", "kind": "fba"}).json()["locations"][1]
    move = {"sku": "EAR-001", "quantity": 60, "toLocationId": loc["id"]}
    r = seller.post("/api/stock-transfers", json=move).json()
    assert [x["quantity"] for x in r["products"][0]["byLocation"]] == [40, 60] and product(seller, "EAR-001")["stock"] == 100
    assert code(seller.post("/api/stock-transfers", json=move)) == "insufficient_stock"
    listed = {l["channel"]: l["stock"] for l in seller.get("/api/listings").json()["listings"] if l["sku"] == "EAR-001"}
    assert listed["amazon"] == 100 and listed["flipkart"] == 40
    assert code(order(seller, channel="flipkart", qty=41)) == "insufficient_stock"
    big = order(seller, channel="amazon", qty=70).json()["order"]  # all 60 from FBA, 10 from the main warehouse
    split = lambda: [x["quantity"] for x in seller.get("/api/stock-locations").json()["products"][0]["byLocation"]]  # noqa: E731
    assert split() == [30, 0]
    seller.post(f"/api/orders/{big['id']}/cancel")
    assert split() == [40, 60]
    assert code(seller.delete(f"/api/stock-locations/{loc['id']}")) == "location_not_empty"
    with dbmod.SessionLocal() as db:  # every movement is on the record
        assert sum(m.delta for m in db.query(StockMovement).filter_by(sku="EAR-001")) == 100


def test_product_image_checks_content_and_owner(seller, client):
    put = lambda data, name="a.png": seller.put("/api/products/EAR-001/image", files={"file": (name, data, "image/png")})  # noqa: E731
    assert put(b"<svg onload=alert(1)>").status_code == 415 and put(PNG + b"\0" * (1024 * 1024)).status_code == 413
    url = put(PNG).json()["imageUrl"]
    r = seller.get(url)
    assert r.content == PNG and r.headers["content-type"] == "image/png" and r.headers["x-content-type-options"] == "nosniff"
    assert put(PNG).json()["imageUrl"] != url and seller.get(url).status_code == 404  # the old one is gone
    url = product(seller, "EAR-001")["imageUrl"]
    client.post("/api/auth/logout")
    assert client.get(url).status_code == 401
    register(client, email="other.one@gmail.com", business="Other")
    assert client.get(url).status_code == 404


# ------------------------------------------------------------------- COD and RTO

def test_risky_cod_order_waits_for_confirmation(seller):
    o = order(seller, "PHN-003", "meesho", 3, customerPincode="110001", paymentMethod="cod").json()["order"]
    assert o["riskLevel"] == "high" and o["confirmation"] == "needed" and sum(r["points"] for r in o["riskReasons"]) == o["riskScore"]
    assert code(seller.post(f"/api/orders/{o['id']}/dispatch")) == "confirmation_needed"
    assert seller.get("/api/cod").json()["summary"]["waitingConfirmation"] == 1
    seller.post(f"/api/cod/orders/{o['id']}/confirm")
    assert seller.post(f"/api/orders/{o['id']}/dispatch").status_code == 200
    safe = order(seller, "BOT-004", customerPincode="600001", paymentMethod="prepaid").json()["order"]
    assert safe["riskLevel"] == "low" and safe["confirmation"] is None


def test_longest_pincode_rule_wins(seller):
    put = lambda p, a: seller.put("/api/cod/rules", json={"prefix": p, "action": a})  # noqa: E731
    assert put("56", "prepaid_only").status_code == 200 and put("560001", "confirm").status_code == 200
    assert code(order(seller, customerPincode="560002", paymentMethod="cod")) == "prepaid_only"
    assert order(seller, customerPincode="560002", paymentMethod="prepaid").status_code == 201
    assert order(seller, customerPincode="560001", paymentMethod="cod").json()["order"]["confirmation"] == "needed"
    assert product(seller, "EAR-001")["stock"] == 98  # the refused order took nothing
    assert [s["prefix"] for s in seller.get("/api/cod").json()["suggestions"]][0] == "110001"


def test_failed_delivery_queue_to_rto(seller):
    o = order(seller, "YOG-002", customerPincode="700001", paymentMethod="cod").json()["order"]
    fail = lambda: seller.post(f"/api/cod/orders/{o['id']}/failed-delivery", json={"reason": "customer_unavailable"})  # noqa: E731
    assert code(fail()) == "invalid_transition"
    seller.post(f"/api/orders/{o['id']}/dispatch")
    today = metrics.ist_today().isoformat()
    for n in (1, 2, 3):
        issue = fail().json()["issues"][0]
        assert issue["attempt"] == n and code(fail()) == "issue_open"
        if n < 3:
            assert issue["advice"]["action"] == "reattempt"
            seller.post(f"/api/cod/issues/{issue['id']}/reattempt", json={"on": today})
    assert issue["advice"]["action"] == "rto"
    before = product(seller, "YOG-002")["stock"]
    assert seller.post(f"/api/cod/issues/{issue['id']}/rto", json={}).json()["issues"] == []
    assert product(seller, "YOG-002")["stock"] == before + 1
    with dbmod.SessionLocal() as db:
        assert db.query(DeliveryIssue).filter(DeliveryIssue.status.in_(("open", "reattempt"))).count() == 0
        assert db.query(ReturnStat).filter_by(pincode="700001", sku="YOG-002").one().returns == 8


# ------------------------------------------------------------------- escrow

def delivered(c, received=None, passed=None):
    e = c.get(f"/api/escrows/{accepted(c)['escrow']['id']}").json()
    c.post(f"/api/escrows/{e['id']}/dispatch", json={})
    q = e["quantity"]
    r = c.post(f"/api/escrows/{e['id']}/receipt", json={"received": q if received is None else received, "passed": q if passed is None else passed})
    assert r.status_code == 200, r.text
    return r.json()


def money(e):
    with dbmod.SessionLocal() as db:
        return {t.kind: t.gross_amount for t in db.query(WalletTxn).filter_by(ref=e["id"])}


def test_short_receipt_pays_for_good_units_and_refunds_the_rest(seller):
    before = product(seller, "EAR-001")["stock"]
    e = delivered(seller, received=290, passed=280)
    assert product(seller, "EAR-001")["stock"] == before + 280 and e["dueToWallet"] == 20 * e["unitPrice"]
    start = balance(seller)
    out = seller.post(f"/api/escrows/{e['id']}/release").json()
    assert out["paidAmount"] + out["refundedAmount"] == out["amount"] and out["paidAmount"] == 280 * e["unitPrice"]
    assert balance(seller) == start + out["refundedAmount"]
    assert money(e) == {"escrow_lock": e["amount"], "escrow_release": out["paidAmount"], "refund": out["refundedAmount"]}
    seller.post(f"/api/escrows/{e['id']}/release")  # again: nothing moves
    assert balance(seller) == start + out["refundedAmount"]
    s = seller.get("/api/escrows/summary").json()
    assert (s["released"], s["refunded"], s["held"]) == (out["paidAmount"], out["refundedAmount"], 0)


def test_receipt_limits(seller):
    e = accepted(seller)["escrow"]
    receipt = lambda r, p: seller.post(f"/api/escrows/{e['id']}/receipt", json={"received": r, "passed": p})  # noqa: E731
    assert code(receipt(300, 300)) == "invalid_transition"
    seller.post(f"/api/escrows/{e['id']}/dispatch", json={})
    for r, p in ((0, 0), (301, 1), (100, 101)):
        assert code(receipt(r, p)) == "invalid_quantity"
    assert receipt(300, 0).json()["dueToSupplier"] == 0
    assert seller.post(f"/api/escrows/{e['id']}/release").json()["status"] == "refunded"  # nothing passed, nothing paid


def test_dispute_holds_payment_until_settled(seller):
    e = delivered(seller)
    url = f"/api/escrows/{e['id']}"
    body = {"reason": "poor_quality", "detail": "Left earbud is silent on many units", "claimAmount": e["amount"] + 1}
    assert code(seller.post(f"{url}/dispute", json=body)) == "invalid_claim"
    d = seller.post(f"{url}/dispute", json={**body, "claimAmount": 5_000_00}).json()
    assert d["status"] == "disputed" and d["autoReleaseAt"] is None
    assert code(seller.post(f"{url}/release")) == "dispute_open"
    assert seller.post(f"{url}/evidence", files={"file": ("x.exe", b"MZ", "image/png")}).status_code == 415
    ev = seller.post(f"{url}/evidence", files={"file": ("photo.png", PNG, "image/png")}).json()["evidence"]
    assert len(ev) == 1 and seller.get(ev[0]["url"]).status_code == 200
    assert seller.get("/api/escrows/summary").json()["held"] == e["amount"]  # still locked
    start = balance(seller)
    r = seller.post(f"{url}/dispute/resolve", json={"refundAmount": 3_000_00, "note": "Agreed on a call"}).json()
    assert r["status"] == "released" and r["refundedAmount"] == 3_000_00 and r["paidAmount"] == e["amount"] - 3_000_00
    assert balance(seller) == start + 3_000_00
    assert code(seller.post(f"{url}/dispute/resolve", json={"refundAmount": 0, "note": "again"})) == "no_open_dispute"


def test_auto_release_after_the_window_unless_paused(seller):
    e = delivered(seller, received=300, passed=299)
    with dbmod.SessionLocal() as db:
        db.query(Escrow).one().auto_release_at = escrow_svc._now() - timedelta(minutes=1)
        db.commit()
    assert code(seller.post(f"/api/escrows/{e['id']}/dispute", json={"reason": "other", "detail": "Too late now", "claimAmount": 100})) == "window_closed"
    seller.patch("/api/mandate", json={"agentsPaused": True})
    assert seller.get(f"/api/escrows/summary").json()["byStatus"]["delivered"]["count"] == 1
    seller.patch("/api/mandate", json={"agentsPaused": False})
    s = seller.get("/api/escrows/summary").json()
    assert s["byStatus"]["released"]["count"] == 1 and s["refunded"] == e["unitPrice"]


# ------------------------------------------------------------------- import

AMAZON = """amazon-order-id\tpurchase-date\torder-status\tsku\tquantity\titem-price\tship-city\tship-state\tship-postal-code
408-1\t{d}T19:30:00+00:00\tShipped - Delivered to Buyer\tEAR-001\t2\t2998.00\tMUMBAI\tMH\t400001
408-2\t{d}T05:00:00+00:00\tCancelled\tYOG-002\t0\t\tPUNE\tMH\t411001
408-3\t{d}T05:00:00+00:00\tShipped\tNOPE\t1\t100.00\tPUNE\tMH\t411001
"""


def day_sales(sku, day):
    with dbmod.SessionLocal() as db:
        s = db.query(SalesDaily).filter_by(sku=sku, day=day).one_or_none()
        ch = {c.channel: c.units for c in db.query(SalesChannelDaily).filter_by(sku=sku, day=day)}
        return (s.units, s.revenue) if s else (0, 0), ch


def test_every_dataset_has_a_writer():
    assert set(DATASETS) == set(WRITERS)


def test_amazon_order_report_is_read_as_it_is(seller):
    d = metrics.ist_today() - timedelta(days=200)  # before the demo's sales history
    stock_before = product(seller, "EAR-001")["stock"]
    b = up(seller, "orders.txt", AMAZON.format(d=d)).json()["batches"][0]
    assert (b["dataset"], b["format"], b["created"], b["unchanged"], b["failed"]) == ("orders", "Amazon order report", 1, 1, 1)
    assert b["errors"][0]["row"] == 4 and "NOPE" in b["errors"][0]["message"]
    o = next(o for o in seller.get("/api/orders").json()["orders"] if o["externalOrderId"] == "408-1")
    assert (o["status"], o["grossAmount"], o["origin"], o["customerPincode"]) == ("delivered", 299800, "import", "400001")
    assert product(seller, "EAR-001")["stock"] == stock_before
    # 19:30 UTC is already the next day in India
    assert day_sales("EAR-001", d + timedelta(days=1)) == ((2, 299800), {"amazon": 2})


def test_orders_do_not_double_count_known_sales(seller):
    day = metrics.ist_today() - timedelta(days=5)
    (units, revenue), split = day_sales("EAR-001", day)
    csv = "order_id,date,sku,units,revenue,channel,status\n" + f"A1,{day},EAR-001,1,1499,Amazon,delivered\n"
    assert up(seller, "x.csv", csv).json()["batches"][0]["created"] == 1
    assert day_sales("EAR-001", day) == ((units, revenue), split)  # the day already had more Amazon sales than this
    many = split["amazon"] + 7
    big = "order_id,date,sku,units,revenue,channel,status\n" + f"A2,{day},EAR-001,{many - 1},{1499 * (many - 1)},Amazon,shipped\n"
    up(seller, "y.csv", big)
    (after, _), now = day_sales("EAR-001", day)
    assert now["amazon"] == many and after == units + 7
    # cancelling in a later file takes back only what the orders explained
    up(seller, "z.csv", big.replace("shipped", "cancelled"))
    (last, _), now = day_sales("EAR-001", day)
    assert now["amazon"] == 1 and last == units + 7 - (many - 1)


def test_shopify_lines_share_their_order_details(seller):
    d = metrics.ist_today() - timedelta(days=150)
    csv = ("Name,Financial Status,Fulfillment Status,Created at,Lineitem quantity,Lineitem price,Lineitem sku,Lineitem discount,Shipping City,Shipping Zip,Payment Method,Cancelled at\n"
           f"#1001,pending,fulfilled,{d} 10:00:00 +0530,2,899.00,YOG-002,100.00,Pune,'411001,Cash on Delivery (COD),\n"
           f"#1001,,,{d} 10:00:00 +0530,1,649.00,BOT-004,0.00,,,,\n")
    assert up(seller, "orders_export.csv", csv).json()["batches"][0]["created"] == 2
    rows = {o["sku"]: o for o in seller.get("/api/orders").json()["orders"] if o["externalOrderId"] == "#1001"}
    assert rows["YOG-002"]["grossAmount"] == 169800
    assert {(o["paymentMethod"], o["customerPincode"], o["status"]) for o in rows.values()} == {("cod", "411001", "dispatched")}


def test_return_file_marks_orders_and_restocks_only_recorded_ones(seller):
    d = metrics.ist_today() - timedelta(days=100)
    up(seller, "o.csv", f"order_id,date,sku,units,channel,status,pincode\nM1,{d},BOT-004,1,Meesho,shipped,600001\n")
    o = order(seller, "BOT-004", externalOrderId="R1").json()["order"]
    for a in ("dispatch", "deliver"):
        seller.post(f"/api/orders/{o['id']}/{a}")
    before = product(seller, "BOT-004")["stock"]
    csv = f"order_id,return_type,return_date\nM1,Courier Return (RTO),{d + timedelta(days=6)}\nR1,Customer Return,\nZZ,Customer Return,\n"
    b = up(seller, "back.csv", csv).json()["batches"][0]
    assert (b["dataset"], b["updated"], b["failed"]) == ("order_returns", 2, 1)
    with dbmod.SessionLocal() as db:
        assert {x.external_order_id: x.status for x in db.query(MarketplaceOrder)} == {"M1": "rto", "R1": "returned"}
    assert product(seller, "BOT-004")["stock"] == before + 1


ODD = "Item Code,Kitna Becha,Kis Din\nEAR-001,3,{d}\nYOG-002,1,{d}\n"


def test_match_columns_once_then_reuse(seller):
    d = metrics.ist_today() - timedelta(days=120)
    text = ODD.format(d=d)
    pv = seller.post("/api/imports/preview", files={"file": ("odd.csv", text.encode())}, data={"dataset": "sales"}).json()["tables"][0]
    assert not pv["ready"] and set(pv["missing"]) == {"date", "units"} and pv["mapping"] == {"sku": "Item Code"}
    assert pv["headers"] == ["Item Code", "Kitna Becha", "Kis Din"] and pv["samples"][0]["Kitna Becha"] == "3"
    m = json.dumps({"sku": "Item Code", "units": "Kitna Becha", "date": "Kis Din"})
    assert code(up(seller, "odd.csv", text, dataset="sales", mapping=json.dumps({"sku": "Nope"}))) == "invalid_mapping"
    b = up(seller, "odd.csv", text, dataset="sales", mapping=m, channel="meesho").json()["batches"][0]
    assert b["created"] == 2 and day_sales("EAR-001", d)[1] == {"meesho": 3}
    later = ODD.format(d=d + timedelta(days=1))
    pv = seller.post("/api/imports/preview", files={"file": ("odd2.csv", later.encode())}).json()["tables"][0]
    assert pv["ready"] and pv["matchedBy"] == "saved" and pv["dataset"] == "sales"
    assert up(seller, "odd2.csv", later).json()["batches"][0]["created"] == 2
    assert day_sales("EAR-001", d + timedelta(days=1))[1] == {"meesho": 3}


def test_preview_writes_nothing(seller):
    before = seller.get("/api/imports").json()["batches"]
    seller.post("/api/imports/preview", files={"file": ("orders.txt", AMAZON.format(d=metrics.ist_today()).encode())})
    assert seller.get("/api/imports").json()["batches"] == before and not seller.get("/api/orders").json()["orders"]


def test_payout_slot_still_refuses_other_files(seller):
    b = up(seller, "orders.csv", AMAZON.format(d=metrics.ist_today()).replace("\t", ","), dataset="settlements").json()["batches"][0]
    assert b["dataset"] == "settlements" and b["status"] == "failed"


def test_reload_demo_clears_phase4_records(client):
    client.post("/api/auth/demo")
    snap = lambda: (client.get("/api/stock-locations").json()["locations"][1]["units"], len(client.get("/api/cod").json()["rules"]),  # noqa: E731
                    len(client.get("/api/bundles").json()["bundles"]), len(client.get("/api/cod").json()["issues"]))
    first = snap()
    assert client.post("/api/demo/load").status_code == 200
    assert snap() == first == (30, 1, 1, 1)


def test_bundle_stock_is_not_counted_twice_in_inventory_value(seller):
    before = seller.get("/api/analytics/summary").json()["inventoryValue"]
    make_bundle(seller)
    assert seller.get("/api/analytics/summary").json()["inventoryValue"] == before
    assert seller.get("/api/reports/inventory").json()["totals"]["valuation"] == before


def test_forecast_follows_a_clear_trend_and_ignores_none():
    from datetime import date, timedelta
    from app.services import forecasting

    start, flat_week = date(2026, 9, 1), {i: 1.0 for i in range(7)}
    days = [start + timedelta(days=i) for i in range(84)]
    ahead = days[-1] + timedelta(days=10)
    rising = forecasting.fit([(d, 20 + i // 4) for i, d in enumerate(days)], [1.0] * 84, flat_week)
    steady = forecasting.fit([(d, 20) for d in days], [1.0] * 84, flat_week)
    assert rising.expect(ahead, 1.0) > 39  # the average of recent days alone would lag behind
    assert steady.expect(ahead, 1.0) == pytest.approx(20)
