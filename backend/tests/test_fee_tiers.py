"""Commission by selling price: channels that charge none up to a limit, and listings with a rate of their own."""
import io
import json
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

from app import db as dbmod
from app.integrations import marketplaces as mk
from app.models import ActivityEvent, Business, ChannelFee, CompetitorPrice, Mandate, MarketplaceListing, MarketplaceOrder, Product
from app.services import metrics, pricing, settlements, unit_economics as ue
from tests.conftest import key, register

CASES = json.loads((Path(__file__).resolve().parents[2] / "src/lib/feeCases.json").read_text(encoding="utf-8"))


def order(c, channel="amazon", sku="BOT-004", qty=1, **extra):
    r = c.post("/api/orders", json={"channel": channel, "sku": sku, "quantity": qty, **extra}, headers={"Idempotency-Key": key()})
    assert r.status_code == 201, r.text
    return r.json()["order"]


def listing(c, channel="amazon", sku="BOT-004"):
    return next(l for l in c.get("/api/listings").json()["listings"] if l["channel"] == channel and l["sku"] == sku)


def set_price(sku, rupees):
    with dbmod.SessionLocal() as db:
        db.query(Product).filter_by(sku=sku).update({"price": rupees * 100})
        db.commit()


@pytest.mark.parametrize("c", CASES, ids=lambda c: c["name"])
def test_cases_shared_with_the_calculator(c):
    fees = dict(cost=c["cost"], commission_pct=c["commissionPct"], zero_commission_upto=c["zeroCommissionUpTo"], fixed_fee=c["fixedFee"],
                return_rate=c["returnRatePct"] / 100, shipping=c["shipping"], packaging=c["packaging"], gst_pct=c["gstPct"])
    e = ue.unit_economics(price=c["price"], **fees)
    assert e.commission == pytest.approx(c["expected"]["fees"], abs=0.001) and e.net == pytest.approx(c["expected"]["net"], abs=0.001)
    assert ue.price_for_margin(**fees, margin_pct=0) == c["expected"]["breakEven"]
    assert ue.price_for_margin(**fees, margin_pct=c["targetMarginPct"]) == c["expected"]["targetPrice"]


def test_every_price_in_the_ranges_earns_the_margin_and_no_other_does():
    fees = dict(cost=64000, commission_pct=14.5, zero_commission_upto=1000_00, fixed_fee=2500, return_rate=0.05)
    ranges = ue.margin_ranges(**fees, margin_pct=8)
    assert len(ranges) == 2 and ranges[0][1] == 1000_00 and ranges[1][0] > 1100_00  # nothing between ₹1,000 and there works
    for price in range(800_00, 1500_00, 97):
        assert ue.within(price, ranges) == (ue.unit_economics(price=price, **fees).margin_pct >= 8), price


def test_no_gap_at_the_limit_is_one_range():
    fees = dict(cost=31000, commission_pct=14.5, zero_commission_upto=1000_00, fixed_fee=2500, return_rate=0.03, margin_pct=8)
    assert ue.margin_ranges(**fees) == [(ue.price_for_margin(**fees), None)]


def test_rounding_never_leaves_the_range():
    assert ue.price_in([(999_20, 1000_00), (1240_00, None)], charm=True) == 1000_00  # …9 would be ₹1,009
    assert ue.price_in([(999_20, 999_99), (1240_00, None)], charm=True) == 1249_00  # no whole rupee fits below ₹1,000
    assert ue.price_in([(995_00, 999_99)], charm=True) == 999_00 and ue.price_in([], charm=True) is None


# ------------------------------------------------------------------- orders and P&L

@pytest.mark.parametrize("channel,rupees,pct", [("amazon", 999, 0), ("amazon", 1000, 0), ("amazon", 1001, 14.5),
                                               ("flipkart", 999, 0), ("flipkart", 1000, 12), ("shopify", 999, 2), ("meesho", 1499, 0)])
def test_order_commission_follows_the_unit_price(seller, channel, rupees, pct):
    set_price("BOT-004", rupees)
    fixed = mk.CHANNELS[channel].fixed_fee
    o = order(seller, channel=channel, qty=2)  # two units: the limit is on the price of one
    assert o["commission"] == round(2 * rupees * 100 * pct / 100) + fixed
    assert listing(seller, channel)["commissionPct"] == pct


def test_demo_bottle_at_629(seller):
    set_price("BOT-004", 629)
    o = order(seller)
    assert o["commission"] == 25_00 and o["netProfit"] == 138_05


def test_listing_rate_wins_over_the_channel(seller):
    lid = listing(seller)["id"]
    r = seller.patch(f"/api/listings/{lid}", json={"commissionPct": 9}).json()
    assert (r["commissionPct"], r["ownCommissionPct"]) == (9, 9)
    seller.put("/api/channel-fees/amazon", json={"commissionPct": 20, "fixedFee": 2500, "shippingPerUnit": 4500})
    assert order(seller)["commission"] == round(649_00 * 0.09) + 25_00
    # It shows in channel prices and pricing safeguards, and only on that channel.
    rows = {x["channel"]: x["economics"]["commissionPct"] for x in seller.get("/api/products/BOT-004/channel-prices").json()["channels"]}
    assert rows["amazon"] == 9 and rows["flipkart"] == 0
    # Another change to the listing leaves it alone; null goes back to the channel's rule.
    assert seller.patch(f"/api/listings/{lid}", json={"title": "Steel bottle"}).json()["ownCommissionPct"] == 9
    assert seller.patch(f"/api/listings/{lid}", json={"commissionPct": None}).json()["commissionPct"] == 0
    assert seller.patch(f"/api/listings/{lid}", json={"commissionPct": 61}).status_code == 422
    with dbmod.SessionLocal() as db:
        assert db.query(ActivityEvent).filter(ActivityEvent.action.like("Commission updated%")).count() == 2


def test_zero_percent_listing_above_the_limit(seller):
    """Flipkart fashion: no commission at any price."""
    lid = listing(seller, "flipkart", "EAR-001")["id"]
    seller.patch(f"/api/listings/{lid}", json={"commissionPct": 0})
    assert order(seller, "flipkart", "EAR-001")["commission"] == 20_00


def test_another_business_cannot_change_it(seller, client):
    lid = listing(seller)["id"]
    client.post("/api/auth/logout")
    register(client, email="other.seller@gmail.com")
    assert client.patch(f"/api/listings/{lid}", json={"commissionPct": 1}).status_code == 404


def test_channel_limit_can_be_changed_switched_off_and_kept(seller):
    put = lambda **b: next(f for f in seller.put("/api/channel-fees/amazon", json={"commissionPct": 14.5, "fixedFee": 2500, "shippingPerUnit": 4500, **b})  # noqa: E731
                           .json()["fees"] if f["channel"] == "amazon")
    assert put()["zeroCommissionUpTo"] == 1000_00 and put()["custom"] is False
    assert put(zeroCommissionUpTo=500_00)["zeroCommissionUpTo"] == 500_00
    assert order(seller)["commission"] == round(649_00 * 0.145) + 25_00
    assert put()["zeroCommissionUpTo"] == 500_00  # a form that doesn't know about the limit keeps it
    off = put(zeroCommissionUpTo=0)
    assert off["zeroCommissionUpTo"] is None and off["custom"] is True and off["estimate"]["zeroCommissionUpTo"] == 1000_00
    assert put(zeroCommissionUpTo=None)["zeroCommissionUpTo"] == 1000_00
    assert seller.put("/api/channel-fees/amazon", json={"commissionPct": 1, "fixedFee": 0, "shippingPerUnit": 0, "zeroCommissionUpTo": -1}).status_code == 422


def test_pnl_uses_each_days_average_price(client):
    register(client)
    up = lambda n, t: client.post("/api/imports", files={"file": (n, io.BytesIO(t.encode()), "text/csv")})  # noqa: E731
    up("Products.csv", "sku,name,price,cost,stock\nAAA-1,Lamp,1100,400,50\n")
    d1, d2 = ((metrics.ist_today() - timedelta(days=n)).isoformat() for n in (3, 2))
    up("Sales.csv", f"date,sku,units,orders,revenue,channel\n{d1},AAA-1,2,2,1998,amazon\n{d2},AAA-1,2,2,2200,amazon\n")
    t = client.get("/api/profit", params={"days": 7}).json()
    assert t["totals"]["commission"] == round(2200_00 * 0.145)  # ₹999 each on the first day, ₹1,100 on the second
    with dbmod.SessionLocal() as db:
        b = db.query(Business).one()
        db.add(MarketplaceListing(id="L1", business_id=b.id, channel="amazon", sku="AAA-1", title="Lamp", commission_pct=10))
        db.commit()
    assert client.get("/api/profit", params={"days": 7}).json()["totals"]["commission"] == round(1998_00 * 0.1) + round(2200_00 * 0.1)


def test_recorded_orders_and_expected_payouts_keep_their_fees(seller):
    seller.put("/api/channel-fees/amazon", json={"commissionPct": 14.5, "fixedFee": 2500, "shippingPerUnit": 4500, "zeroCommissionUpTo": 0})
    before = order(seller)
    seller.delete("/api/channel-fees/amazon")
    with dbmod.SessionLocal() as db:
        o = db.get(MarketplaceOrder, before["id"])
        assert o.commission == before["commission"] == round(649_00 * 0.145) + 25_00
        assert settlements.expected(o)["commission"] == before["commission"]


def test_fee_rates_say_when_they_were_reviewed(seller):
    fees = {f["channel"]: f for f in seller.get("/api/profit").json()["fees"]}
    assert fees["amazon"]["reviewedOn"] == mk.FEES_REVIEWED.isoformat() and fees["instagram"]["reviewedOn"] is None


# ------------------------------------------------------------------- prices

def suggest(sku, price, cost, competitor, *, charm=True, stock=5000, band=10):
    with dbmod.SessionLocal() as db:
        p = db.query(Product).filter_by(sku=sku).one()
        p.price, p.cost, p.stock, p.return_rate = price * 100, cost * 100, stock, 0.0
        db.query(CompetitorPrice).filter_by(sku=sku).delete()
        db.add(CompetitorPrice(business_id=p.business_id, sku=sku, channel="Flipkart", price=competitor * 100))
        m = db.query(Mandate).one()
        m.charm_pricing, m.max_price_change_pct = charm, band
        db.flush()
        s = pricing.suggest_price(db, p, m)
        ok = ue.shared_ranges(p, ue.selling_channels(db, p), m.min_net_margin_pct)
        db.commit()
    return s, ok


def test_suggestion_stays_under_the_limit_when_that_earns_more(seller):
    s, ok = suggest("BOT-004", 980, 400, 1010)  # 2% above the competitor is ₹1,030
    assert s["suggestedPrice"] == 999_00 and "₹999" in s["reason"] and s["limitedBy"] == "zero-commission limit"
    assert suggest("BOT-004", 980, 400, 1010, charm=False)[0]["suggestedPrice"] in (999_00, 1000_00)


def test_suggestion_never_lands_in_the_gap(seller):
    # At this cost ₹1,000 keeps the 8% floor and ₹1,121 doesn't. ₹1,000 is outside the 10% band, so the price goes up instead.
    s, ok = suggest("BOT-004", 1200, 680, 1099)
    assert len(ok) == 2 and not ue.within(1129_00, ok)
    assert ue.within(s["suggestedPrice"], ok) and s["suggestedPrice"] <= 1320_00 and s["marginAtSuggestedPct"] >= 8


def test_short_stock_is_never_cut_to_reach_the_limit(seller):
    s, _ = suggest("BOT-004", 1010, 400, 1100, stock=1)
    assert s["inventory"]["scarce"] and s["suggestedPrice"] >= 1010_00


def test_suggestions_keep_the_floor_wherever_a_price_in_the_band_does(seller):
    for cost in (300, 520, 640, 700, 760):
        for price in (890, 960, 1040, 1150, 1300):
            for competitor in (850, 985, 1005, 1120, 1290):
                s, ok = suggest("BOT-004", price, cost, competitor)
                lo, hi = s["band"]["low"], s["band"]["high"]
                if any(ue.within(x, ok) for x in range(-(-lo // 100) * 100, hi + 1, 100)):
                    assert ue.within(s["suggestedPrice"], ok), (cost, price, competitor, s["suggestedPrice"], ok)
                    assert lo <= s["suggestedPrice"] <= hi, (cost, price, competitor, s["suggestedPrice"])


def test_equal_margin_prices_earn_the_target_after_rounding(seller):
    with dbmod.SessionLocal() as db:
        db.query(Mandate).update({"max_price_change_pct": 60, "max_discount_pct": 60})
        db.query(Product).filter_by(sku="LED-005").update({"cost": 700_00})
        db.commit()
    for target in (8, 9.5, 11, 14):
        for r in seller.get("/api/products/LED-005/channel-prices", params={"target": target}).json()["channels"]:
            assert r["targetEconomics"]["netMarginPct"] >= target and r["okPrices"], (target, r["channel"])


# ------------------------------------------------------------------- migration

def test_old_databases_gain_the_new_columns(tmp_path):
    from app import migrations
    engine = create_engine(f"sqlite:///{tmp_path}/old.db")
    migrations.migrate(engine)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE channel_fees DROP COLUMN zero_commission_upto"))
        conn.execute(text("ALTER TABLE marketplace_listings DROP COLUMN commission_pct"))
        conn.execute(text("DELETE FROM schema_version WHERE version = 14"))
    assert migrations.migrate(engine) == migrations.MIGRATIONS[-1][0]
    assert "zero_commission_upto" in {c["name"] for c in inspect(engine).get_columns("channel_fees")}
    assert "commission_pct" in {c["name"] for c in inspect(engine).get_columns("marketplace_listings")}
    # A rate saved before limits existed keeps the channel's own limit.
    own = ChannelFee(channel="amazon", commission_pct=8, fixed_fee=0, shipping_per_unit=0, zero_commission_upto=None)
    assert ue._limit(own, mk.CHANNELS["amazon"]) == 1000_00
