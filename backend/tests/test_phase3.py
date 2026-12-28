"""Phase 3: net profit, channel prices, payout reconciliation and the agent ROI ledger."""
import io
from datetime import datetime, timedelta, timezone

import pytest

from app import db as dbmod
from app.models import AgentOutcome, Business, FestivalEvent, MarketplaceListing, MarketplaceOrder, Mandate, PriceChange, Product, SalesChannelDaily, SalesDaily
from app.services import agent_runner, forecasting, metrics, outcomes, profit
from tests.conftest import key, register

COSTS = ("gst", "commission", "fixedFees", "shipping", "packaging", "returns", "cogs")


def up(c, name, text, dataset=None):
    return c.post("/api/imports", files={"file": (name, io.BytesIO(text.encode()), "text/csv")}, data={"dataset": dataset} if dataset else {})


def order(c, channel="amazon", sku="EAR-001", ext=None, qty=1, deliver=True):
    o = c.post("/api/orders", json={"channel": channel, "sku": sku, "quantity": qty, "externalOrderId": ext},
               headers={"Idempotency-Key": key()}).json()["order"]
    if deliver:
        for a in ("dispatch", "deliver"):
            o = c.post(f"/api/orders/{o['id']}/{a}").json()["order"]
    return o


# ------------------------------------------------------------------- net profit

def test_pnl_lines_add_up_everywhere(seller):
    pl = seller.get("/api/profit", params={"days": 90}).json()
    t = pl["totals"]
    assert t["revenue"] > 0
    assert t["netProfit"] == t["revenue"] - sum(t[k] for k in COSTS) < t["grossProfit"] == t["revenue"] - t["cogs"]
    for part in ("byChannel", "byProduct", "byMonth"):
        for k in ("revenue", "netProfit", "units", "orders", *COSTS):
            assert sum(r[k] for r in pl[part]) == t[k], (part, k)


@pytest.mark.parametrize("days", [7, 30, 90])
def test_net_profit_is_the_same_on_every_page(seller, days):
    want = seller.get("/api/profit", params={"days": days}).json()["totals"]
    q = {"params": {"days": days}}
    s = seller.get("/api/analytics/summary", **q).json()
    f = seller.get("/api/reports/financial", **q).json()["lines"]
    assert (s["netProfit"], s["grossProfit"], s["revenue"]) == (want["netProfit"], want["grossProfit"], want["revenue"])
    assert f == want
    assert sum(p["netProfit"] for p in seller.get("/api/analytics/products", **q).json()["products"]) == want["netProfit"]
    assert sum(c["netProfit"] for c in seller.get("/api/analytics/channels", **q).json()["channels"]) == want["netProfit"]


def test_pnl_filters_and_months(seller):
    whole = seller.get("/api/profit", params={"days": 90}).json()
    amazon = seller.get("/api/profit", params={"days": 90, "channel": "amazon"}).json()
    assert amazon["totals"]["netProfit"] == next(c for c in whole["byChannel"] if c["channel"] == "amazon")["netProfit"]
    ear = seller.get("/api/profit", params={"days": 90, "sku": "ear-001"}).json()
    assert ear["totals"]["netProfit"] == next(p for p in whole["byProduct"] if p["sku"] == "EAR-001")["netProfit"]
    full = next(m for m in reversed(whole["byMonth"]) if not m["partial"])
    month = seller.get("/api/profit", params={"month": full["month"]}).json()
    assert month["totals"]["netProfit"] == full["netProfit"] and month["window"]["start"].endswith("-01")
    assert full["month"] in month["months"]
    assert seller.get("/api/profit", params={"month": "2031-01"}).status_code == 422
    assert seller.get("/api/profit", params={"month": "2026-13"}).status_code == 422
    assert seller.get("/api/profit", params={"sku": "NOPE"}).status_code == 404


def test_unassigned_sales_use_average_fees(client):
    register(client)
    up(client, "Products.csv", "sku,name,price,cost,stock,return_rate\nAAA-1,Lamp,1180,500,50,0\n")
    day = (metrics.ist_today() - timedelta(days=2)).isoformat()
    up(client, "Sales.csv", f"date,sku,units,orders,revenue\n{day},AAA-1,2,1,2360\n")
    t = client.get("/api/profit", params={"days": 7}).json()
    assert [c["channel"] for c in t["byChannel"]] == ["unassigned"]
    # At ₹1,180 each: the average of 14.5, 12, 0, 2 and 5% is 6.7%; average fixed fee ₹10.
    assert t["totals"]["gst"] == 360_00 and t["totals"]["commission"] == round(2360_00 * 0.067) and t["totals"]["fixedFees"] == 10_00
    assert t["totals"]["netProfit"] == 2360_00 - 360_00 - 158_12 - 10_00 - 90_00 - 30_00 - 1000_00


def test_own_fee_rates_are_used_everywhere(seller):
    before = seller.get("/api/profit").json()["totals"]
    r = seller.put("/api/channel-fees/amazon", json={"commissionPct": 20, "fixedFee": 4000, "shippingPerUnit": 6000})
    assert r.status_code == 200 and next(f for f in r.json()["fees"] if f["channel"] == "amazon")["custom"] is True
    after = seller.get("/api/profit").json()["totals"]
    assert after["netProfit"] < before["netProfit"] and after["revenue"] == before["revenue"]
    assert next(m for m in seller.get("/api/marketplaces").json()["marketplaces"] if m["id"] == "amazon")["shippingPerUnit"] == 6000
    o = order(seller, deliver=False)
    assert o["commission"] == round(149900 * 0.20) + 4000 and o["shippingCost"] == 6000
    seller.delete("/api/channel-fees/amazon")
    assert seller.put("/api/channel-fees/ebay", json={"commissionPct": 1, "fixedFee": 0, "shippingPerUnit": 0}).status_code == 422
    assert all(not f["custom"] for f in seller.get("/api/profit").json()["fees"])


def test_smaller_loss_is_an_improvement():
    assert metrics.delta_pct(-50, -100) == 50.0


# ------------------------------------------------------------------- channel prices

def prices(c, sku="EAR-001"):
    return {r["channel"]: r for r in c.get(f"/api/products/{sku}/channel-prices").json()["channels"]}


def test_channel_price_only_changes_that_channel(seller):
    r = seller.post("/api/products/EAR-001/price", json={"newPrice": 155900, "reason": "Amazon only", "channel": "amazon"})
    assert r.status_code == 200 and r.json()["change"]["channel"] == "amazon"
    now = prices(seller)
    assert now["amazon"]["price"] == 155900 and now["amazon"]["ownPrice"] and now["flipkart"]["price"] == 149900
    assert next(p for p in seller.get("/api/products").json()["products"] if p["sku"] == "EAR-001")["price"] == 149900
    assert order(seller, deliver=False)["unitPrice"] == 155900
    assert order(seller, channel="flipkart", deliver=False)["unitPrice"] == 149900
    # A catalogue reprice leaves the channel's own price alone.
    assert seller.post("/api/products/EAR-001/price", json={"newPrice": 145900, "reason": "All channels"}).status_code == 200
    now = prices(seller)
    assert now["amazon"]["price"] == 155900 and now["flipkart"]["price"] == 145900


def test_guardrails_use_that_channels_fees_and_price(seller):
    seller.patch("/api/products/EAR-001", json={"cost": 78000})  # a thin margin, so the 8% floor is close
    # ₹1,349 is inside the 10% band. It clears the 8% floor on Meesho (no commission) but not on Amazon (14.5%).
    ok = seller.post("/api/products/EAR-001/price", json={"newPrice": 134900, "reason": "Meesho deal", "channel": "meesho"})
    assert ok.status_code == 200 and ok.json()["change"]["safeguards"]["worstChannel"] == "meesho"
    held = seller.post("/api/products/EAR-001/price", json={"newPrice": 134900, "reason": "Amazon deal", "channel": "amazon"})
    assert held.status_code == 202 and "min_margin" in held.json()["approval"]["reasons"]
    assert prices(seller)["amazon"]["price"] == 149900
    # The band is measured from the channel's own price: ₹1,349 → ₹1,499 is +11.1%.
    assert seller.post("/api/products/EAR-001/price", json={"newPrice": 149900, "reason": "Back up", "channel": "meesho"}).status_code == 202
    seller.post(f"/api/approvals/{held.json()['approval']['id']}/approve")
    assert prices(seller)["amazon"]["price"] == 134900 and prices(seller)["flipkart"]["price"] == 149900


def test_channel_price_validation(seller):
    post = lambda **b: seller.post("/api/products/EAR-001/price", json={"reason": "Test it", **b})  # noqa: E731
    above = seller.get("/api/listings").json()["listings"]
    mrp = next(l["mrp"] for l in above if l["sku"] == "EAR-001")
    assert post(newPrice=mrp + 100, channel="amazon").json()["error"]["code"] == "above_mrp"
    assert post(newPrice=150000, channel="amazon", expectedPrice=1).json()["error"]["code"] == "price_changed"
    assert seller.post("/api/products/BOT-004/price", json={"newPrice": 65900, "reason": "Test it", "channel": "instagram"}).json()["error"]["code"] == "not_listed"


def test_equal_margin_mode(seller):
    seller.patch("/api/products/EAR-001", json={"cost": 78000})  # a thin margin, so the 8% floor is close
    with dbmod.SessionLocal() as db:
        db.query(Mandate).update({"max_price_change_pct": 60, "max_discount_pct": 60})
        db.commit()
    preview = seller.get("/api/products/EAR-001/channel-prices", params={"target": 15}).json()
    assert preview["mode"] == "single" and all(not c["ownPrice"] for c in preview["channels"])
    r = seller.put("/api/products/EAR-001/channel-prices", json={"mode": "equal_margin", "targetNetMarginPct": 15}).json()
    assert {x["status"] for x in r["results"]} == {"applied"}, r["results"]
    now = prices(seller)
    assert all(15 <= c["economics"]["netMarginPct"] <= 16 and c["onTarget"] for c in now.values())
    assert now["amazon"]["price"] > now["flipkart"]["price"] > now["meesho"]["price"]
    assert [c["price"] for c in now.values()] == [c["targetPrice"] for c in preview["channels"]]

    # Fees go up on one channel: the agent moves only that channel back to the target.
    seller.put("/api/channel-fees/meesho", json={"commissionPct": 9, "fixedFee": 500, "shippingPerUnit": 4500})
    assert prices(seller)["meesho"]["onTarget"] is False
    seller.patch("/api/mandate", json={"autonomyLevel": 3, "pricingMode": "autonomous"})
    with dbmod.SessionLocal() as db:
        run = agent_runner.run_for_business(db, db.query(Business).one(), "manual")
        moved = [a for a in run.actions if a["kind"] == "price" and a["sku"] == "EAR-001"]
        db.commit()
    assert len(moved) == 1 and "Meesho" in moved[0]["detail"] and prices(seller)["meesho"]["onTarget"]

    back = seller.put("/api/products/EAR-001/channel-prices", json={"mode": "single"}).json()
    assert {x["status"] for x in back["results"]} <= {"applied", "unchanged"}
    assert back["mode"] == "single" and all(c["price"] == 149900 and not c["ownPrice"] for c in back["channels"])


def test_equal_margin_channels_are_checked_one_by_one(seller):
    seller.patch("/api/products/EAR-001", json={"cost": 78000})  # a thin margin, so the 8% floor is close
    r = seller.put("/api/products/EAR-001/channel-prices", json={"mode": "equal_margin", "targetNetMarginPct": 12}).json()
    by = {x["channel"]: x["status"] for x in r["results"]}
    assert "applied" in by.values() and "queued" in by.values(), by  # inside and outside the 10% band
    assert seller.put("/api/products/EAR-001/channel-prices", json={"mode": "equal_margin", "targetNetMarginPct": 3}).status_code == 422
    assert seller.put("/api/products/EAR-001/channel-prices", json={"mode": "equal_margin"}).status_code == 422


def test_same_price_can_stop_and_start_following_the_catalogue(seller):
    r = seller.put("/api/products/EAR-001/channel-prices", json={"mode": "custom", "prices": {"amazon": 149900}}).json()
    assert r["results"][0]["status"] == "unchanged" and prices(seller)["amazon"]["ownPrice"] is True
    seller.put("/api/products/EAR-001/channel-prices", json={"mode": "single"})
    assert prices(seller)["amazon"]["ownPrice"] is False


def test_festival_markdown_reaches_channels_with_their_own_price(seller):
    seller.post("/api/products/YOG-002/price", json={"newPrice": 94900, "reason": "Amazon only", "channel": "amazon"})
    r = seller.post("/api/products/prices", json={"changes": [{"sku": "YOG-002", "newPrice": 85400}], "reason": "Sale 5% off", "source": "festival"})
    if r.status_code == 202:
        seller.post(f"/api/approvals/{r.json()['approval']['id']}/approve")
    now = prices(seller, "YOG-002")
    assert now["flipkart"]["price"] == 85400 and now["amazon"]["price"] == 89900


def test_channel_prices_are_private_to_the_seller(seller, client):
    client.post("/api/auth/logout")
    register(client, email="other@gmail.com", business="Other Store")
    assert client.get("/api/products/EAR-001/channel-prices").status_code == 404
    assert client.get("/api/settlements").json()["rows"] == [] and client.get("/api/agent-roi").json()["outcomes"] == []


# ------------------------------------------------------------------- payouts

HEADER = "Order No,Settlement ID,Payment Date,Sale Amount,Commission,Fixed Fee,Shipping Fee,GST on Fees,TCS,TDS,Net Settlement Amount\n"
# ₹1,499 on Amazon: commission 217.36, fixed 25, shipping 45, GST on fees 51.72, TCS 0.5% of 1270.34 = 6.35, TDS 1.50.
GOOD = "{ref},S1,{day},1499,217.36,25,45,51.72,6.35,1.50,1152.07\n"


def test_payout_matching_the_expected_amount(seller):
    order(seller, ext="408-1")
    day = metrics.ist_today().isoformat()
    b = up(seller, "amazon_payouts.csv", HEADER + GOOD.format(ref="408-1", day=day)).json()["batches"][0]
    assert b["dataset"] == "settlements" and b["created"] == 1 and b["failed"] == 0
    r = seller.get("/api/settlements").json()
    row = r["rows"][0]
    assert row["status"] == "matched" and row["claim"] == 0 and row["flags"] == []
    assert row["expected"]["net"] == 115207 == row["actual"]["net"] == r["totals"]["received"]
    assert r["totals"]["tax"]["tcs"] == {"deducted": 635, "expected": 635} and r["totals"]["tax"]["tds"]["deducted"] == 150


def test_overcharge_short_payment_and_tax_are_told_apart(seller):
    for ref in ("A1", "A2", "A3", "A4"):
        order(seller, ext=ref)
    day = metrics.ist_today().isoformat()
    text = HEADER + (
        f"A1,S1,{day},1499,254.83,25,45,58.47,6.35,1.50,1107.85\n"   # commission at 17%: ₹37.47 + 18% GST on it
        f"A2,S1,{day},1499,217.36,25,45,51.72,6.35,1.50,1052.07\n"   # ₹100 short, nothing to explain it
        f"A3,S1,{day},1499,217.36,25,45,51.72,12.70,1.50,1145.72\n"  # TCS at the old 1%
        f"A4,S1,{day},1499,217.36,25,72,56.58,6.35,1.50,1120.21\n"   # heavier shipping slab
        f"ZZ9,S1,{day},500,0,0,0,0,0,0,500\n")
    up(seller, "amazon.csv", text)
    r = seller.get("/api/settlements").json()
    rows = {x["externalOrderId"]: x for x in r["rows"]}
    kinds = {k: [f["kind"] for f in v["flags"]] for k, v in rows.items()}
    assert kinds == {"A1": ["commission"], "A2": ["short"], "A3": ["tcs"], "A4": ["shipping"]}
    assert rows["A1"]["claim"] == 4422 and rows["A2"]["claim"] == 10000 and rows["A4"]["claim"] == 3186
    assert rows["A3"]["claim"] == 0 and rows["A3"]["status"] == "matched"  # a tax credit, not the marketplace's debt
    assert r["totals"]["claim"] == 4422 + 10000 + 3186
    assert [u["orderRef"] for u in r["unmatched"]] == ["ZZ9"]
    assert any(n["route"] == "/payouts" for n in seller.get("/api/analytics/notifications").json()["notifications"])


def test_missing_and_not_yet_due(seller):
    late, fresh = order(seller, ext="LATE"), order(seller, ext="FRESH")
    order(seller, ext="OPEN", deliver=False)
    with dbmod.SessionLocal() as db:
        o = db.get(MarketplaceOrder, late["id"])
        o.sale_day, o.delivered_at = metrics.ist_today() - timedelta(days=20), datetime.now(timezone.utc) - timedelta(days=16)
        db.commit()
    r = seller.get("/api/settlements").json()
    by = {x["externalOrderId"]: x for x in r["rows"]}
    assert set(by) == {"LATE", "FRESH"} and by["LATE"]["status"] == "missing" and by["FRESH"]["status"] == "not_due"
    assert r["totals"]["missing"] == 115207 == r["totals"]["notDue"] and by["LATE"]["orderId"] == late["id"] and fresh["id"]


def test_returned_order_expects_only_its_costs(seller):
    o = order(seller, ext="RET")
    seller.post(f"/api/orders/{o['id']}/return")
    up(seller, "amazon.csv", "order_id,net_payout\nRET,-135.70\n")  # (25 + 2 × 45) × 1.18
    r = seller.get("/api/settlements").json()
    row = r["rows"][0]
    assert row["expected"]["net"] == -13570 and row["status"] == "matched"


def test_tax_is_compared_only_where_the_report_states_it(seller):
    order(seller, ext="NOTAX")
    up(seller, "amazon.csv", "order_id,net_payout\nNOTAX,1152.07\n")
    assert seller.get("/api/settlements").json()["totals"]["tax"] == {"tcs": {"deducted": 0, "expected": 0}, "tds": {"deducted": 0, "expected": 0}}


def test_reimport_updates_and_negative_deductions(seller):
    order(seller, ext="N1")
    neg = "order_id,settlement_id,commission,fixed_fee,shipping_fee,gst_on_fees,tcs,tds,settlement_amount\nN1,S9,-217.36,-25,-45,-51.72,-6.35,-1.50,{net}\n"
    assert up(seller, "amazon.csv", neg.format(net="1100")).json()["batches"][0]["created"] == 1
    assert up(seller, "amazon.csv", neg.format(net="1152.07")).json()["batches"][0]["updated"] == 1
    row = seller.get("/api/settlements").json()["rows"][0]
    assert row["actual"]["commission"] == 24236 and row["status"] == "matched"


def test_report_with_titles_above_the_header_and_sales_like_columns(seller):
    order(seller, channel="meesho", ext="M1")
    text = ("Payments report\nSupplier: Test,,\nOrder Date,SKU,Quantity,Sub Order No,Final Settlement Amount\n"
            "2026-12-01,EAR-001,1,M1,1400\n2026-12-01,EAR-001,1,M2,oops\n")
    b = up(seller, "payments.csv", text, "sales").json()["batches"][0]
    assert b["dataset"] == "settlements" and b["created"] == 1 and b["errors"][0]["row"] == 5
    assert seller.get("/api/settlements").json()["rows"][0]["channel"] == "meesho"  # from the order itself
    unknown = up(seller, "payments.csv", "order_id,net_payout\nQQ,10\n").json()["batches"][0]
    assert unknown["failed"] == 1 and "which marketplace" in unknown["errors"][0]["message"]


def test_header_that_spells_out_its_own_sum(seller):
    order(seller, channel="flipkart", ext="OD1")
    text = ('Payment Details,,,Transaction Summary\nNEFT ID,Payment Date,Order ID,"Bank Settlement Value (Rs.) \n= SUM(I:Q)"\n'
            "N1,2026-12-01,OD1,1200\n")
    b = up(seller, "flipkart payments.csv", text).json()["batches"][0]
    assert b["dataset"] == "settlements" and b["created"] == 1, b
    assert seller.get("/api/settlements").json()["rows"][0]["actual"]["net"] == 120000


def test_amazon_flat_file(seller):
    order(seller, ext="408-9")
    cols = "settlement-id\tdeposit-date\ttotal-amount\torder-id\tamount-type\tamount-description\tamount\n"
    rows = [("", "", "", ""), ("408-9", "ItemPrice", "Principal", "1270.34"), ("408-9", "ItemPrice", "Product Tax", "228.66"),
            ("408-9", "ItemFees", "Commission", "-217.36"), ("408-9", "ItemFees", "Fixed closing fee", "-25"),
            ("408-9", "ItemFees", "Easy Ship weight handling fee", "-45"), ("408-9", "ItemFees", "Tax on fees", "-51.72"),
            ("408-9", "ItemTCS", "TCS-IGST", "-6.35"), ("408-9", "ItemTDS", "TDS (Section 194-O)", "-1.50")]
    text = cols + "".join(f"777\t{metrics.ist_today().isoformat() if not r[0] else ''}\t\t" + "\t".join(r) + "\n" for r in rows)
    b = up(seller, "settlement.txt", text).json()["batches"][0]
    assert b["dataset"] == "settlements" and b["created"] == 1, b
    row = seller.get("/api/settlements").json()["rows"][0]
    assert row["actual"]["net"] == 115207 and row["status"] == "matched" and row["settledOn"] and row["actual"]["sale"] == 149900


def test_several_products_in_one_marketplace_order(seller):
    order(seller, ext="MULTI")
    order(seller, sku="YOG-002", ext="MULTI")
    r = seller.get("/api/settlements").json()
    assert len(r["rows"]) == 1 and r["rows"][0]["quantity"] == 2 and r["rows"][0]["expected"]["sale"] == 149900 + 89900


# ------------------------------------------------------------------- agent ROI

def test_reprice_outcome_is_measured_from_stored_sales(seller):
    today = metrics.ist_today()
    with dbmod.SessionLocal() as db:
        biz = db.query(Business).one()
        p = db.query(Product).filter_by(sku="LED-005").one()
        db.query(SalesDaily).filter_by(sku="LED-005").delete()
        db.query(SalesChannelDaily).filter_by(sku="LED-005").delete()
        for d in range(1, 21):
            price = 119900 if d > 5 else 124900
            db.add(SalesDaily(business_id=biz.id, sku="LED-005", day=today - timedelta(days=d), units=2, orders=2, revenue=2 * price))
        when = metrics.midnight_utc(today - timedelta(days=5)) + timedelta(hours=1)
        def change(source, ref=None):
            return PriceChange(id=f"PRC-{source}", business_id=biz.id, sku=p.sku, product_name=p.name, old_price=119900, new_price=124900, pct_change=4.2,
                               margin_pct=12, reason="Test", source=source, actor="EcomMind", seller_override=False, safeguards={}, created_at=when, ref=ref)
        db.add(change("agent"))
        db.commit()
        outcomes.refresh(db, biz.id)
        o = db.query(AgentOutcome).filter_by(kind="reprice").one()
        w = lambda a, b: metrics.Window(today - timedelta(days=a), today - timedelta(days=b))  # noqa: E731
        before = profit.totals(db, biz.id, w(19, 6), skus=["LED-005"])["netProfit"] / 14
        after = profit.totals(db, biz.id, w(4, 1), skus=["LED-005"])["netProfit"] / 4
        ctx = forecasting.context(db, biz.id)
        season = (forecasting.festival_factor(ctx, p, today - timedelta(days=4), today - timedelta(days=1))
                  / forecasting.festival_factor(ctx, p, today - timedelta(days=19), today - timedelta(days=6)))
        if abs(season - 1) < 0.01:
            season = 1
        assert o.status == "measuring" and o.value == round((after - before * season) * 4) > 0
        value = o.value
        outcomes.refresh(db, biz.id)
        assert db.query(AgentOutcome).filter_by(kind="reprice").count() == 1 and o.value == value
        db.add(change("seller"))  # the seller's own reprice isn't an agent action
        db.commit()
        outcomes.refresh(db, biz.id)
        assert db.query(AgentOutcome).filter_by(kind="reprice").count() == 1


def test_demo_ledger_and_payouts(client):
    client.post("/api/auth/demo")
    r = client.get("/api/agent-roi").json()
    by = {(o["kind"], o["sku"]): o for o in r["outcomes"]}
    pos = {p["sku"]: p for p in client.get("/api/suppliers/performance").json()["purchaseOrders"]}
    bottle = by[("negotiation", "BOT-004")]
    assert bottle["status"] == "final" and bottle["basis"] == "recorded" and bottle["value"] == pos["BOT-004"]["savings"] > 0
    assert by[("negotiation", "EAR-001")]["status"] == "measuring" and by[("negotiation", "EAR-001")]["value"] == 0
    assert by[("restock", "BOT-004")]["basis"] == "estimated" and by[("reprice", "BOT-004")]["value"] != 0
    t = r["totals"]
    assert t["value"] == sum(o["value"] for o in r["outcomes"] if o["credited"]) == t["recorded"] + t["estimated"]
    assert t["spend"] == sum(a["spend"] for a in r["spendByAgent"]) > 0 and t["net"] == t["value"] - t["spend"]

    def shape():
        p = client.get("/api/settlements").json()
        return p["totals"], sorted((f["kind"], f["orders"], f["amount"]) for f in p["byFlag"]), len(p["rows"])
    first = shape()
    assert {k for k, *_ in first[1]} == {"commission", "shipping", "other", "missing", "tcs"}
    assert client.post("/api/demo/load").status_code == 200
    assert shape() == first and len(client.get("/api/agent-roi").json()["outcomes"]) == len(r["outcomes"])
    # Sample orders come out of the recorded sales, so no channel sells more in orders than in its daily total.
    with dbmod.SessionLocal() as db:
        for o in db.query(MarketplaceOrder).all():
            sold = db.query(SalesChannelDaily).filter_by(business_id=o.business_id, day=o.sale_day, sku=o.sku, channel=o.channel).one()
            assert sold.units >= o.quantity and sold.revenue // sold.units == o.unit_price


def test_restock_counts_only_units_the_old_stock_could_not_cover(client):
    client.post("/api/auth/demo")
    with dbmod.SessionLocal() as db:
        from app.models import Escrow, StockMovement
        e = db.query(Escrow).filter_by(sku="BOT-004").one()
        mv = db.query(StockMovement).filter_by(ref=e.id, kind="restock_receipt").one()
        mv.resulting_stock = e.quantity + 4  # only 4 were left when it arrived
        db.commit()
        outcomes.refresh(db, e.business_id)
        o = db.query(AgentOutcome).filter_by(kind="restock", sku="BOT-004").one()
        day = outcomes._day(e.delivered_at)
        sold = sum(s.units for s in db.query(SalesDaily).filter_by(business_id=e.business_id, sku="BOT-004") if day < s.day < metrics.ist_today())
        t = profit.totals(db, e.business_id, metrics.window(30), skus=["BOT-004"])
        assert o.credited and o.value == round(max(0, sold - 4) * t["netProfit"] / t["units"]) > 0 and o.projected >= o.value


# ------------------------------------------------------------------- review fixes

def test_approving_a_return_to_the_catalogue_price_keeps_the_reviewed_price(seller):
    with dbmod.SessionLocal() as db:
        db.query(MarketplaceListing).filter_by(sku="YOG-002", channel="amazon").one().price = 129900
        db.commit()
    r = seller.put("/api/products/YOG-002/channel-prices", json={"mode": "single"}).json()["results"][0]
    assert r["status"] == "queued"
    with dbmod.SessionLocal() as db:
        db.query(Product).filter_by(sku="YOG-002").one().price = 69900
        db.commit()
    a = seller.post(f"/api/approvals/{r['approvalId']}/approve")
    assert a.status_code == 409 and a.json()["error"]["code"] == "price_changed"
    assert prices(seller, "YOG-002")["amazon"]["price"] == 129900


def test_payout_upload_never_touches_sales(seller):
    day = (metrics.ist_today() - timedelta(days=2)).isoformat()
    before = seller.get("/api/analytics/summary?days=7").json()["revenue"]
    text = f"order_id,order_date,sku,quantity,my_share\nX1,{day},EAR-001,1,900\n"
    b = up(seller, "report.csv", text, "settlements").json()["batches"][0]
    assert b["dataset"] == "settlements" and b["status"] == "failed" and "net_payout" in b["errors"][0]["message"]
    assert seller.get("/api/analytics/summary?days=7").json()["revenue"] == before


def test_payouts_without_a_settlement_number_add_up(seller):
    order(seller, ext="TWO")
    for d, net in ((3, 1000), (1, 152.07)):
        day = (metrics.ist_today() - timedelta(days=d)).isoformat()
        up(seller, "amazon.csv", f"order_id,settlement_date,net_payout\nTWO,{day},{net}\n")
    row = seller.get("/api/settlements").json()["rows"][0]
    assert row["actual"]["net"] == 115207 and row["claim"] == 0


def test_amazon_file_with_mostly_refunds_keeps_its_signs(seller):
    order(seller, ext="408-A")
    cols = "settlement-id\torder-id\tamount-type\tamount-description\tamount\n"
    rows = [("408-A", "ItemPrice", "Principal", "1499"), ("408-A", "ItemFees", "Commission", "-300")]
    rows += [(f"408-R{i}", "ItemFees", "RefundCommission", "217") for i in range(3)]
    up(seller, "settlement.txt", cols + "".join("9\t" + "\t".join(r) + "\n" for r in rows))
    row = seller.get("/api/settlements").json()["rows"][0]
    assert row["actual"]["commission"] == 30000 and row["flags"][0]["kind"] == "commission"


def test_paid_order_returned_later_is_not_flagged(seller):
    o = order(seller, ext="LATE")
    up(seller, "amazon.csv", "order_id,commission,fixed_fee,shipping_fee,net_payout\nLATE,217.36,25,45,1152.07\n")
    seller.post(f"/api/orders/{o['id']}/return")
    row = seller.get("/api/settlements").json()["rows"][0]
    assert row["status"] == "matched" and row["flags"] == [] and row["claim"] == 0


def _equal_margin(c):
    c.put("/api/products/EAR-001/channel-prices", json={"mode": "equal_margin", "targetNetMarginPct": 15})
    for a in c.get("/api/approvals?status=pending").json()["approvals"]:
        c.post(f"/api/approvals/{a['id']}/approve")


def test_typing_a_channel_price_ends_the_equal_margin_mode(seller):
    _equal_margin(seller)
    now = prices(seller)["amazon"]["price"]
    r = seller.post("/api/products/EAR-001/price", json={"newPrice": now + 2000, "reason": "My own price", "channel": "amazon"})
    if r.status_code == 202:
        seller.post(f"/api/approvals/{r.json()['approval']['id']}/approve")
    view = seller.get("/api/products/EAR-001/channel-prices").json()
    assert view["mode"] == "custom" and view["targetNetMarginPct"] is None


def test_agent_leaves_a_running_campaign_alone_and_counts_it_once(seller):
    _equal_margin(seller)
    seller.get("/api/festivals")
    with dbmod.SessionLocal() as db:
        e = db.query(FestivalEvent).filter(FestivalEvent.end_date >= metrics.ist_today()).first()
        fest, cat = e.key, db.query(Product).filter_by(sku="EAR-001").one().price
    r = seller.post("/api/products/prices", json={"changes": [{"sku": "EAR-001", "newPrice": round(cat * 0.75)}], "reason": "Festival", "source": "festival", "ref": fest})
    assert r.status_code == 202  # a 25% cut is above the discount cap
    assert seller.post(f"/api/approvals/{r.json()['approval']['id']}/approve").status_code == 200
    sale = {c: v["price"] for c, v in prices(seller).items()}
    with dbmod.SessionLocal() as db:
        db.query(Mandate).update({"autonomy_level": 3, "pricing_mode": "autonomous"})
        db.commit()
        biz = db.query(Business).one()
        agent_runner.run_for_business(db, biz, "manual")
        db.commit()
        kinds = [(o.channel, o.credited) for o in db.query(AgentOutcome).filter_by(kind="reprice", sku="EAR-001").all()]
        assert (None, True) in kinds and ("amazon", True) in kinds  # approved campaigns are listed
        own = {l.channel for l in db.query(MarketplaceListing).filter_by(sku="EAR-001") if l.price}
        w = metrics.window(30)
        rest = profit.totals(db, biz.id, w, skus=["EAR-001"], without=own)["netProfit"]
        parts = sum(profit.totals(db, biz.id, w, skus=["EAR-001"], channel=c)["netProfit"] for c in own)
        assert rest + parts == profit.totals(db, biz.id, w, skus=["EAR-001"])["netProfit"]
        pending = [a for a in db.query(PriceChange).filter_by(sku="EAR-001", source="agent").all()]
        assert pending == []
    assert {c: v["price"] for c, v in prices(seller).items()} == sale


def test_failed_measuring_never_loses_a_run(seller, monkeypatch):
    def boom(*_):
        raise RuntimeError("measuring failed")
    monkeypatch.setattr(outcomes, "refresh", boom)
    assert seller.post("/api/agent/runs").json()["run"]["status"] == "completed"


def test_two_requests_measuring_at_once_do_not_clash(seller, monkeypatch):
    seller.post("/api/products/YOG-002/price", json={"newPrice": 94900, "reason": "Agent price", "source": "festival"})
    real = outcomes._reprice
    with dbmod.SessionLocal() as db:
        def other_request_first(session, pc):
            result = real(session, pc)
            session.add(AgentOutcome(business_id=pc.business_id, kind="reprice", ref=pc.id, sku=pc.sku, product_name=pc.product_name, actor="x",
                                     status="measuring", basis="estimated", value=0, why={"text": ""}, executed_at=pc.created_at))
            session.flush()
            return result
        monkeypatch.setattr(outcomes, "_reprice", other_request_first)
        outcomes.refresh(db, db.query(Business).one().id)
        assert db.query(AgentOutcome).filter_by(kind="reprice").count() == 1
