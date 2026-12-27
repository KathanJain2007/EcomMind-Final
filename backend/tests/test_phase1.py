"""Phase 1: one source of truth for metrics, replenishment, pricing guardrails, festivals and supplier history."""
from datetime import date, datetime, timedelta, timezone

import pytest

from app import db as dbmod
from app.models import Escrow, Product, SupplierQuote
from app.services import festivals, metrics, registry, replenishment, unit_economics as ue
from conftest import key

# --------------------------------------------------------------------------- metrics window


def test_window_is_last_full_ist_days():
    w = metrics.window(30, today=date(2026, 12, 10))
    assert (w.start, w.end, w.days) == (date(2026, 11, 10), date(2026, 12, 9), 30)
    prev = metrics.window(30, 1, today=date(2026, 12, 10))
    assert prev.end == w.start - timedelta(days=1) and prev.days == 30


def test_ist_today_rolls_over_at_ist_midnight():
    # 19:00 UTC on 9 Dec is 00:30 on 10 Dec in India.
    assert metrics.ist_today(datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc)) == date(2026, 12, 10)
    assert metrics.ist_today(datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc)) == date(2026, 12, 9)


def test_same_metric_same_value_everywhere(seller):
    for days in (7, 30, 90):
        s = seller.get("/api/analytics/summary", params={"days": days}).json()
        products = seller.get("/api/analytics/products", params={"days": days}).json()["products"]
        daily = seller.get("/api/analytics/daily", params={"days": days}).json()["series"]
        report = seller.get("/api/reports/sales", params={"days": days}).json()
        channels = seller.get("/api/marketplaces", params={"days": days}).json()
        for field in ("revenue", "orders", "units"):
            assert s[field] == sum(p[field] for p in products) == sum(d[field] for d in daily) == report["totals"][field]
            assert s[field] == sum(m[field] for m in channels["marketplaces"]) + channels["unassigned"][field]
        assert s["avgOrderValue"] == report["totals"]["avgOrderValue"]
        assert s["window"] == report["window"] == channels["window"]
        assert s["window"]["end"] == (metrics.ist_today() - timedelta(days=1)).isoformat()


def test_imported_sales_with_and_without_channel(seller):
    day = (metrics.ist_today() - timedelta(days=1)).isoformat()
    csv = f"date,sku,units,revenue,channel\n{day},EAR-001,3,4497,Amazon.in\n{day},EAR-001,2,2998,\n"
    r = seller.post("/api/imports", files={"file": ("Sales_History.csv", csv, "text/csv")}, data={"dataset": "sales"})
    assert r.status_code in (200, 201), r.text
    ch = {c["channel"]: c for c in seller.get("/api/analytics/channels", params={"days": 1}).json()["channels"]}
    ear_amazon = seller.get("/api/reports/sales", params={"days": 1, "sku": "EAR-001"}).json()
    assert ear_amazon["totals"]["units"] == 5 and ear_amazon["totals"]["revenue"] == 749500
    assert ch["unassigned"]["units"] >= 2  # the row without a channel
    bad = f"date,sku,units,channel\n{day},EAR-001,1,Snapdeal\n"
    r = seller.post("/api/imports", files={"file": ("Sales_History.csv", bad, "text/csv")}, data={"dataset": "sales"})
    assert "isn't one of Amazon" in r.text

# --------------------------------------------------------------------------- replenishment engine


def test_engine_math():
    assert replenishment.z_score(95) == pytest.approx(1.645, abs=0.001)
    assert replenishment.demand_over([2.0] * 10, 3.5) == pytest.approx(7.0)
    assert replenishment.cover_days(10, [4.0] * 10) == 2.5
    assert replenishment.cover_days(10, [0.0] * 10) is None
    inp = replenishment.Inputs(stock=20, inbound=10, predicted=[5.0] * 60, sigma=2.0, service_level_pct=95, unit_margin=10000)
    q = replenishment.evaluate_quote(inp, 1.645, 20000, 4, 100, None, 100)
    # ROP = 20 (4 days × 5) + 1.645 × 2 × √4 ≈ 26.6; position 30 is above it.
    assert q["reorderPoint"] == 27 and q["safetyStock"] == 7
    assert q["need"] == 147  # top up to 34 days of demand (170) + safety stock (6.6) − position (30)
    assert q["quantity"] == max(q["need"], 100) and q["arrivesInTime"]
    slow = replenishment.evaluate_quote(inp, 1.645, 15000, 9, 100, None, 100)
    assert not slow["arrivesInTime"] and slow["stockoutUnits"] == 15 and slow["stockoutCost"] == 15 * 10000


def test_faster_valid_quote_beats_cheaper_late_one(seller):
    item = seller.get("/api/analytics/replenishment/EAR-001").json()
    by = {a["supplierId"]: a for a in item["alternatives"]}
    assert by["SUP-C"]["unitPrice"] < by["SUP-B"]["unitPrice"] and not by["SUP-C"]["arrivesInTime"]
    assert by["SUP-B"]["chosen"] and item["bestQuote"]["supplierId"] == "SUP-B"
    labels = {i["label"] for i in item["why"]["inputs"]}
    assert {"Stock on hand", "Inbound (undelivered escrow orders)", "Reorder point", "Safety stock", "Service level"} <= labels


def test_expired_quotes_are_never_chosen_and_moq_is_respected(seller):
    with dbmod.SessionLocal() as s:
        s.get(SupplierQuote, "Q-102").valid_till = date.today() - timedelta(days=1)  # Supplier B's earbuds quote
        s.commit()
    item = seller.get("/api/analytics/replenishment/EAR-001").json()
    b = next(a for a in item["alternatives"] if a["supplierId"] == "SUP-B")
    assert b["expired"] and not b["eligible"] and not b["chosen"] and b["rejectedBecause"][0].startswith("Expired")
    led = seller.get("/api/analytics/replenishment/LED-005").json()
    assert led["reorderQty"] >= led["quote"]["moq"]


def test_inbound_escrow_is_netted_off(client):
    assert client.post("/api/auth/demo").status_code == 200
    with dbmod.SessionLocal() as s:
        inbound = {e.sku: e.quantity for e in s.query(Escrow).filter(Escrow.status.in_(("pending", "locked", "dispatched")))}
    item = client.get("/api/analytics/replenishment/EAR-001").json()
    assert item["inbound"] == inbound["EAR-001"] == 150 and item["position"] == item["stock"] + 150
    assert item["urgency"] != "now"  # 150 units on the way cover the gap


def test_unverified_supplier_always_needs_approval(seller):
    # Make the unverified Supplier C the only valid earbuds quote, give it fast delivery, and run at level 3.
    with dbmod.SessionLocal() as s:
        for qid in ("Q-101", "Q-102"):
            s.get(SupplierQuote, qid).valid_till = date.today() - timedelta(days=1)
        s.get(SupplierQuote, "Q-103").delivery_days = 2
        p = s.query(Product).filter_by(sku="EAR-001").one()
        p.stock = 20
        s.commit()
    seller.patch("/api/mandate", json={"autonomyLevel": 3, "autoPurchasing": True})
    run = seller.post("/api/agent/runs").json()["run"]
    ear = next(a for a in run["actions"] if a["sku"] == "EAR-001" and a["kind"] == "restock")
    assert ear["outcome"] == "queued"
    approval = next(a for a in seller.get("/api/approvals").json()["approvals"] if a["actionType"] == "restock")
    assert approval["reasons"] == ["unverified_supplier"]

# --------------------------------------------------------------------------- pricing guardrails


def test_whole_rupee_and_charm_pricing():
    assert ue.whole_rupees(125320, charm=True) == 124900
    assert ue.whole_rupees(125620, charm=True) == 125900
    assert ue.whole_rupees(125320, charm=False) == 125300
    assert ue.whole_rupees(100000, charm=True, at_least=125100) == 125900
    assert ue.whole_rupees(200000, charm=True, at_most=130000) == 129900
    assert all(ue.whole_rupees(x, charm=True) % 1000 == 900 for x in range(50000, 60000, 77))


def test_net_margin_matches_profit_calculator_model():
    e = ue.unit_economics(price=149900, cost=78000, commission_pct=14.5, fixed_fee=2500, return_rate=0.06)
    # Same arithmetic as src/lib/unitEconomics.ts: GST inside the price, commission + fixed fee, ₹45 + ₹15, and
    # returns, which refund the sale (its margin is lost) and pay shipping back.
    gst = 149900 * 18 / 118
    returns = 0.06 * (149900 - gst - 149900 * 0.145 - 78000 + 4500)
    expected = 149900 - gst - (149900 * 0.145 + 2500) - 4500 - 1500 - returns - 78000
    assert e.net == pytest.approx(expected)
    floor = ue.price_for_margin(cost=78000, commission_pct=14.5, fixed_fee=2500, return_rate=0.06, margin_pct=8)
    at_floor = ue.unit_economics(price=floor, cost=78000, commission_pct=14.5, fixed_fee=2500, return_rate=0.06)
    assert at_floor.margin_pct >= 8 > ue.unit_economics(price=floor - 200, cost=78000, commission_pct=14.5, fixed_fee=2500,
                                                      return_rate=0.06).margin_pct


def test_price_below_net_floor_needs_approval(seller):
    seller.patch("/api/products/EAR-001", json={"cost": 78000})  # a thin margin, so the 8% floor is close
    # ₹1,299 earbuds: gross margin 40%, but Amazon's net margin is under the 8% floor.
    r = seller.post("/api/products/EAR-001/price", json={"newPrice": 129900, "reason": "test"})
    assert r.status_code == 202
    sg = r.json()["approval"]["payload"]["safeguards"]
    assert not sg["minMarginMet"] and sg["worstChannel"] == "amazon" and sg["grossMarginPct"] > 39 and sg["netMarginPct"] < 8


def test_no_price_cut_when_stock_is_short(seller):
    # The lamp has ~4 days of stock against a 4-day lead time plus safety days; a cheap competitor must not trigger a cut.
    with dbmod.SessionLocal() as s:
        from app.models import CompetitorPrice
        for c in s.query(CompetitorPrice).filter_by(sku="LED-005"):
            c.price = 99900
        s.commit()
    intel = seller.get("/api/products/LED-005/intelligence").json()["pricing"]
    assert intel["inventory"]["scarce"] and intel["limitedBy"] == "inventory"
    assert intel["suggestedPrice"] >= 119900  # held, never below the current ₹1,199


def test_suggestions_are_whole_rupees_and_respect_net_floor(seller):
    for sku in ("EAR-001", "YOG-002", "PHN-003", "BOT-004", "LED-005"):
        s = seller.get(f"/api/products/{sku}/intelligence").json()["pricing"]
        if s["suggestedPrice"] is None:
            continue
        assert s["suggestedPrice"] % 100 == 0
        if s["limitedBy"] != "inventory":
            assert s["suggestedPrice"] // 100 % 10 == 9  # charm pricing on by default
            assert s["marginFloor"] is None or s["suggestedPrice"] >= s["marginFloor"] or s["limitedBy"] == "repricing limit"

# --------------------------------------------------------------------------- festivals


def test_festival_dates_2027():
    cal = {s.key: s for s in festivals.CALENDAR}
    assert cal["holi-2027"].end == "2027-03-22"
    assert cal["sharad-navratri-2027"].start == "2027-09-30"
    assert cal["dussehra-2027"].start == cal["dussehra-2027"].end == "2027-10-09"
    assert cal["diwali-2027"].end == "2027-10-29"
    for k in ("big-festive-sales-2027", "prime-day-2027", "republic-day-sale-2027", "independence-day-sale-2027"):
        assert not cal[k].confirmed  # marketplace sale windows stay estimated until the seller confirms them
    names = " ".join(s.name for s in festivals.CALENDAR)
    for must in ("Sankranti", "Pongal", "Republic Day", "Valentine", "Eid-ul-Fitr", "Raksha Bandhan", "Independence Day",
                 "Prime Day", "Wedding season"):
        assert must in names
    for s in festivals.CALENDAR:
        assert date.fromisoformat(s.start) <= date.fromisoformat(s.end)


def test_seller_can_edit_and_confirm_an_estimated_date(seller):
    events = seller.get("/api/festivals").json()["events"]
    bbd = next(e for e in events if e["id"] == "big-festive-sales-2027")
    assert bbd["dateStatus"] == "Estimated"
    r = seller.patch("/api/festivals/big-festive-sales-2027", json={"startDate": "2027-09-26", "endDate": "2027-10-04", "confirmed": True})
    assert r.status_code == 200 and r.json()["event"]["dateStatus"] == "Confirmed"
    again = next(e for e in seller.get("/api/festivals").json()["events"] if e["id"] == "big-festive-sales-2027")
    assert (again["startDate"], again["editedBySeller"]) == ("2027-09-26", True)
    bad = seller.patch("/api/festivals/big-festive-sales-2027", json={"startDate": "2027-10-10", "endDate": "2027-10-01"})
    assert bad.status_code == 422

# --------------------------------------------------------------------------- ledger-derived supplier data


def test_purchase_orders_match_escrow(client):
    assert client.post("/api/auth/demo").status_code == 200
    perf = client.get("/api/suppliers/performance").json()
    escrows = {e["id"]: e for e in client.get("/api/escrows").json()["escrows"]}
    assert {p["id"] for p in perf["purchaseOrders"]} == set(escrows)
    for p in perf["purchaseOrders"]:
        e = escrows[p["id"]]
        assert (p["quantity"], p["finalPrice"], p["total"]) == (e["quantity"], e["unitPrice"], e["amount"])
    b = next(s for s in perf["suppliers"] if s["supplierId"] == "SUP-B")
    assert b["orders"] == 3 and b["score"]["deliveryScore"] == 100
    a = next(s for s in perf["suppliers"] if s["supplierId"] == "SUP-A")["score"]
    assert a["basedOn"] == 1 and a["fulfilmentScore"] == 93  # 186 of 200 units arrived in good condition
    assert next(s for s in perf["suppliers"] if s["supplierId"] == "SUP-C")["score"] is None  # no history, no invented score

# --------------------------------------------------------------------------- negotiation strategy + registry


def test_level_3_runs_the_strategy_without_waiting(seller):
    seller.patch("/api/mandate", json={"autonomyLevel": 3})
    body = {"supplierId": "SUP-B", "sku": "EAR-001", "quantity": 300, "targetUnitPrice": 17500,
            "deliveryLocation": "Jaipur", "deliveryDays": 5}
    neg = seller.post("/api/rfqs", json=body, headers={"Idempotency-Key": key()}).json()["negotiation"]
    assert neg["strategyStatus"] == "done" and neg["latestSupplierPrice"] == 18000


def test_level_1_only_proposes_the_strategy(seller):
    seller.patch("/api/mandate", json={"autonomyLevel": 1})
    body = {"supplierId": "SUP-B", "sku": "EAR-001", "quantity": 300, "targetUnitPrice": 17500,
            "deliveryLocation": "Jaipur", "deliveryDays": 5}
    neg = seller.post("/api/rfqs", json=body, headers={"Idempotency-Key": key()}).json()["negotiation"]
    assert neg["strategyStatus"] == "proposed" and not [m for m in neg["messages"] if m["kind"] == "counter"]
    assert not [a for a in seller.get("/api/approvals").json()["approvals"] if a["actionType"] == "negotiation_strategy"]


def test_registry_drives_service_agents(seller):
    agents = seller.get("/api/service-agents").json()["agents"]
    assert sorted((a["id"], a["name"], a["pricePerCall"]) for a in agents) == \
        sorted((a["id"], a["name"], a["pricePerCall"]) for a in registry.service_agents())
    s = seller.get("/api/analytics/summary").json()
    assert s["activeAgents"] == len(registry.service_agents()) + 1
    limits = s["limits"]
    assert limits["dailyBudget"]["label"] == "Daily mandate budget" and limits["walletMicro"]["label"] == "Wallet micro-payment limit"


def test_demo_stock_history_is_chronological(client):
    assert client.post("/api/auth/demo").status_code == 200
    mv = client.get("/api/stock-movements", params={"limit": 200}).json()["movements"]
    for sku in {m["sku"] for m in mv}:
        times = [m["createdAt"] for m in mv if m["sku"] == sku]
        rows = sorted(times)
        opening = [m for m in mv if m["sku"] == sku and m["kind"] == "opening"]
        assert opening and opening[0]["createdAt"] == rows[0]
