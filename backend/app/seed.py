"""Seed data.

* Network data (service agents, suppliers, quotes, couriers) is shared by every
  seller and inserted once, on first start.
* The demo business (UrbanNest Living) is copied into a seller's own store only
  when they press "Load Demo Business" or use Demo Login. It is clearly demo
  data: deterministic, generated from a fixed random seed, never randomised
  per request.
"""
from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import (
    RFQ, ActivityEvent, AgentCall, AgentOutcome, AgentRun, Approval, ChannelFee, SettlementLine, AuthSession, EmailVerification, ImportBatch, Business, CompetitorPrice, Escrow, LogisticsQuote, Mandate, Negotiation,
    MarketplaceListing, MarketplaceOrder, NegotiationMessage, PriceChange, Product, ReturnStat, SalesChannelDaily, SalesDaily, ServiceAgent,
    StockMovement, Supplier, SupplierQuote, User, WalletTxn, FestivalEvent,
    BundleItem, DeliveryIssue, EscrowDispute, ImportMapping, PincodeRule, StockLevel, StockLocation, StoredFile,
)
from .security import new_id, sign
from .services import registry
from .services.festivals import network_events, uplift
from .services.metrics import ist_today

IST = timezone(timedelta(hours=5, minutes=30))
# The demo's stock history starts this long before today: opening stock first, then the sample deals.
DEMO_HISTORY_START = timedelta(days=10)


def rupees(x: float) -> int:
    return int(round(x * 100))


# Specialist agents come from the shared registry (app/data/agents.json).
SERVICE_AGENTS = registry.seed_rows()

SUPPLIERS = [
    dict(id="SUP-A", name="Supplier A — NovaSource Traders", agent_id="sup-agent-a7", location="Delhi NCR", rating=4.4, reviews=312, verified=True, auto_respond=True),
    dict(id="SUP-B", name="Supplier B — Kedar Electronics", agent_id="sup-agent-b2", location="Mumbai", rating=4.6, reviews=489, verified=True, auto_respond=True),
    dict(id="SUP-C", name="Supplier C — Sona Wholesale", agent_id="sup-agent-c9", location="Surat", rating=4.2, reviews=158, verified=False, auto_respond=True),
]

# (id, supplier, sku, price, floor, days, moq, available, valid_days)
SUPPLIER_QUOTES = [
    ("Q-101", "SUP-A", "EAR-001", 198, 190, 5, 100, 2000, 6),
    ("Q-102", "SUP-B", "EAR-001", 195, 180, 3, 150, 1500, 4),
    ("Q-103", "SUP-C", "EAR-001", 189, 185, 8, 200, 3200, 9),
    ("Q-104", "SUP-B", "LED-005", 605, 580, 4, 50, 800, 5),
    ("Q-105", "SUP-A", "PHN-003", 88, 82, 6, 200, 5000, 7),
    ("Q-106", "SUP-C", "YOG-002", 398, 380, 7, 100, 1200, 3),
    ("Q-107", "SUP-B", "BOT-004", 296, 284, 4, 100, 900, 5),
]

LOGISTICS = [
    ("LG-1", "BlueDart", "Surface Express", 42, 2, 4.7, True),
    ("LG-2", "Delhivery", "Surface", 34, 3, 4.4, True),
    ("LG-3", "Ekart", "Economy", 29, 4, 4.2, True),
    ("LG-4", "XpressBees", "Standard", 31, 4, 4.1, False),
    ("LG-5", "Shiprocket Air", "Air Priority", 58, 1, 4.5, True),
]

DEMO_PRODUCTS = [
    dict(sku="EAR-001", name="Wireless Earbuds", category="Electronics", price=1499, cost=780, stock=100, avg=20, rr=0.06, icon="headphones", hsn="8518"),
    dict(sku="YOG-002", name="Yoga Mat", category="Fitness", price=899, cost=420, stock=240, avg=6, rr=0.04, icon="stretch", hsn="9506"),
    dict(sku="PHN-003", name="Phone Case", category="Accessories", price=349, cost=95, stock=180, avg=14, rr=0.19, icon="smartphone", hsn="3926"),
    dict(sku="BOT-004", name="Insulated Water Bottle", category="Home & Kitchen", price=649, cost=310, stock=75, avg=5, rr=0.03, icon="bottle", hsn="9617"),
    dict(sku="LED-005", name="LED Desk Lamp", category="Electronics", price=1199, cost=640, stock=12, avg=3, rr=0.05, icon="lamp", hsn="9405"),
]

DEMO_RETURNS = [
    ("110001", "New Delhi", "PHN-003", 142, 44), ("400001", "Mumbai", "EAR-001", 268, 19),
    ("560001", "Bengaluru", "EAR-001", 231, 12), ("700001", "Kolkata", "YOG-002", 96, 7),
    ("600001", "Chennai", "BOT-004", 84, 3), ("500001", "Hyderabad", "LED-005", 61, 4),
    ("380001", "Ahmedabad", "PHN-003", 118, 21), ("411001", "Pune", "YOG-002", 77, 2),
]

DEMO_COMPETITORS = {
    "EAR-001": [("Amazon.in", 1549), ("Flipkart", 1479), ("Meesho", 1399)],
    "YOG-002": [("Amazon.in", 949), ("Flipkart", 899), ("Meesho", 829)],
    "PHN-003": [("Amazon.in", 399), ("Flipkart", 349), ("Meesho", 299)],
    "BOT-004": [("Amazon.in", 699), ("Flipkart", 649), ("Meesho", 599)],
    "LED-005": [("Amazon.in", 1249), ("Flipkart", 1199), ("Meesho", 1099)],
}


# Demo channel mix: where UrbanNest Living's sales come from. Instagram doesn't carry the lamp or bottle.
DEMO_CHANNEL_MIX = {"amazon": 0.42, "flipkart": 0.27, "meesho": 0.16, "shopify": 0.08, "instagram": 0.07}
NOT_ON_INSTAGRAM = ("LED-005", "BOT-004")


def demo_channels(sku: str) -> list[str]:
    return [c for c in DEMO_CHANNEL_MIX if not (c == "instagram" and sku in NOT_ON_INSTAGRAM)]


def _split(total: int, weights: dict[str, float], rng: random.Random) -> dict[str, int]:
    """Split a whole number across channels: proportional, remainders to the largest fractions."""
    if total <= 0:
        return {c: 0 for c in weights}
    jittered = {c: w * (0.8 + rng.random() * 0.4) for c, w in weights.items()}
    norm = sum(jittered.values())
    raw = {c: total * w / norm for c, w in jittered.items()}
    out = {c: int(v) for c, v in raw.items()}
    for c in sorted(raw, key=lambda c: raw[c] - out[c], reverse=True)[: total - sum(out.values())]:
        out[c] += 1
    return out


def split_demo_day(units: int, orders: int, weights: dict[str, float], rng: random.Random) -> dict[str, tuple[int, int]]:
    """Split one day's units and orders across channels so both add up exactly and every channel
    with units has between 1 and that many orders."""
    u = _split(units, weights, rng)
    live = sorted((c for c in u if u[c] > 0), key=lambda c: -u[c])
    if orders < len(live):  # fewer orders than selling channels: fold the smallest channels into the largest
        for c in live[orders:]:
            u[live[0]] += u[c]
            u[c] = 0
        live = live[:orders]
    o = {c: 1 for c in live}
    left = orders - len(live)
    while left > 0:
        c = max((c for c in live if o[c] < u[c]), key=lambda c: (u[c] - o[c]) / u[c])
        o[c] += 1
        left -= 1
    return {c: (u[c], o.get(c, 0)) for c in weights if u[c]}


def add_demo_day(db: Session, bid: int, sku: str, day: date, units: int, orders: int, price: int,
                 channel_prices: dict[str, int] | None = None) -> None:
    """One day's demo sales: the total row plus its channel split. ``channel_prices``: channels with a price of their own."""
    if not units:
        db.add(SalesDaily(business_id=bid, day=day, sku=sku, units=0, orders=orders, revenue=0))
        return
    revenue = 0
    weights = {c: DEMO_CHANNEL_MIX[c] for c in demo_channels(sku)}
    for c, (cu, co) in split_demo_day(units, orders, weights, random.Random(f"demo-channels:{sku}:{day.isoformat()}")).items():
        sold = cu * (channel_prices or {}).get(c, price)
        revenue += sold
        db.add(SalesChannelDaily(business_id=bid, day=day, sku=sku, channel=c, units=cu, orders=co, revenue=sold))
    db.add(SalesDaily(business_id=bid, day=day, sku=sku, units=units, orders=orders, revenue=revenue))


def seed_network(db: Session) -> None:
    """Insert shared network data once. Never overwrites call counters."""
    for a in SERVICE_AGENTS:
        existing = db.get(ServiceAgent, a["id"])
        if existing:
            # The registry is the source of truth for names, prices and copy; the call counter is kept.
            for k, v in a.items():
                setattr(existing, k, v)
        else:
            # calls_served counts real successful calls from here on; no invented starting number.
            db.add(ServiceAgent(availability="Online", rating=0.0, calls_served=0, **a))
    for s in SUPPLIERS:
        existing = db.get(Supplier, s["id"])
        if existing:
            existing.auto_respond = s["auto_respond"]
        else:
            db.add(Supplier(**s))
    # Suppliers a seller imported used to stay silent; they answer from the imported quote now.
    for imported in db.scalars(select(Supplier).where(Supplier.business_id.is_not(None), Supplier.auto_respond.is_(False))).all():
        imported.auto_respond = True
    db.flush()
    today = date.today()
    for qid, sid, sku, price, floor, days, moq, avail, valid in SUPPLIER_QUOTES:
        q = db.get(SupplierQuote, qid)
        if not q:
            db.add(SupplierQuote(id=qid, supplier_id=sid, sku=sku, unit_price=rupees(price), floor_price=rupees(floor),
                                 delivery_days=days, moq=moq, available=avail, valid_till=today + timedelta(days=valid)))
        elif q.valid_till < today:
            # Demo network: keep seeded quotes current instead of letting them expire.
            q.valid_till = today + timedelta(days=valid)
    for lid, courier, service, cost, eta, rating, cod in LOGISTICS:
        if not db.get(LogisticsQuote, lid):
            db.add(LogisticsQuote(id=lid, courier=courier, service=service, cost_per_500g=rupees(cost), eta_days=eta, rating=rating, cod=cod))
    db.flush()
    from .services.negotiation import answer_waiting_negotiations
    answer_waiting_negotiations(db)
    db.commit()


def ensure_mandate(db: Session, business: Business) -> Mandate:
    m = db.get(Mandate, business.id)
    if not m:
        m = Mandate(business_id=business.id)
        db.add(m)
        db.flush()
    return m


def _today_at(h: int, m: int) -> datetime:
    """That clock time today in IST; yesterday if it hasn't happened yet."""
    now = datetime.now(IST)
    t = datetime.combine(now.date(), time(h, m), IST)
    if t > now:
        t -= timedelta(days=1)
    return t.astimezone(timezone.utc)


def clear_store(db: Session, bid: int) -> None:
    """Delete everything in one seller's store except the business row and its mandate."""
    # Deals, escrows and stock history belong to the products being replaced,
    # and escrow balances only make sense next to the ledger that funded them.
    neg_ids = select(Negotiation.id).where(Negotiation.business_id == bid)
    db.execute(delete(NegotiationMessage).where(NegotiationMessage.negotiation_id.in_(neg_ids)))
    for model in (EscrowDispute, StoredFile, DeliveryIssue, PincodeRule, ImportMapping, BundleItem, StockLevel, StockLocation, AgentOutcome, SettlementLine, ChannelFee, ImportBatch, Approval, Escrow, StockMovement, PriceChange, MarketplaceOrder, MarketplaceListing, Negotiation, RFQ, SalesDaily, SalesChannelDaily, FestivalEvent, ReturnStat, CompetitorPrice, WalletTxn,
                  ActivityEvent, AgentCall, Product):
        db.execute(delete(model).where(model.business_id == bid))
    for model in (SupplierQuote, LogisticsQuote, Supplier):  # the seller's own imported network data
        db.execute(delete(model).where(model.business_id == bid))


def load_demo_business(db: Session, business: Business, user: User, with_deals: bool = False) -> None:
    """Replace this seller's store contents with the UrbanNest Living demo.

    ``with_deals`` also adds sample supplier negotiations and escrow deals. Only Demo Login
    workspaces get them: a real seller's wallet should never show money locked for a made-up deal."""
    bid = business.id
    clear_store(db, bid)

    for p in DEMO_PRODUCTS:
        db.add(Product(business_id=bid, sku=p["sku"], name=p["name"], category=p["category"], price=rupees(p["price"]),
                       cost=rupees(p["cost"]), stock=p["stock"], avg_daily_sales=p["avg"], return_rate=p["rr"], icon=p["icon"], hsn_code=p["hsn"]))
        db.add(StockMovement(business_id=bid, sku=p["sku"], delta=p["stock"], resulting_stock=p["stock"], kind="opening",
                             reason="Opening stock (demo data)", created_at=_today_at(8, 0) - DEMO_HISTORY_START))
        # Listed on every channel (Instagram only for small items); price and stock come from the product.
        for channel in demo_channels(p["sku"]):
            db.add(MarketplaceListing(id=f"LST-{channel[:3].upper()}-{p['sku']}-{bid}", business_id=bid, channel=channel,
                                      sku=p["sku"], title=p["name"], mrp=rupees(round(p["price"] * 1.35)), status="active"))

    # 90 days of daily sales: slow growth, weekly seasonality, fixed-seed noise.
    rng = random.Random(20261031)
    today = ist_today()
    events = network_events()
    for p in DEMO_PRODUCTS:
        trend = 0.75 + rng.random() * 0.15
        for d in range(89, -1, -1):
            day = today - timedelta(days=d)
            growth = trend + ((89 - d) / 89) * (1 - trend)
            dow = day.weekday()  # Mon=0
            weekly = 1.25 if dow >= 5 else 1.12 if dow == 4 else 0.95
            noise = 0.55 + rng.random() * 0.9
            # Festivals lift the sample sales as the calendar says, so the forecast has real events to learn from.
            units = max(0, round(p["avg"] * growth * weekly * noise * uplift(events, p["category"], day)))
            # Most orders are single units; a share are multi-unit baskets.
            orders = units if units < 2 else max(1, round(units / (1.08 + rng.random() * 0.2)))
            repriced = DEMO_REPRICE if with_deals and p["sku"] == DEMO_REPRICE["sku"] else None
            price = repriced["old_price"] if repriced and d > repriced["days_ago"] else p["price"]
            add_demo_day(db, bid, p["sku"], day, units, orders, rupees(price))

    for pin, city, sku, orders, rets in DEMO_RETURNS:
        db.add(ReturnStat(business_id=bid, pincode=pin, city=city, sku=sku, orders=orders, returns=rets))
    for sku, rows in DEMO_COMPETITORS.items():
        for channel, price in rows:
            db.add(CompetitorPrice(business_id=bid, sku=sku, channel=channel, price=rupees(price)))

    # Wallet: opening top-up, then today's agent purchases. Balance is always
    # the sum of the ledger, so seeded calls and seeded debits agree.
    db.add(WalletTxn(id=new_id("TXN"), business_id=bid, time=_today_at(8, 30), counterparty="Wallet top-up (simulated)",
                     kind="topup", amount=rupees(5000), status="Completed", signature=sign("topup", bid, 5000), memo="Opening balance · demo funds"))
    seeded_calls = [
        ("agent-forecast-01", "EAR-001", 3, (8, 55)),
        ("agent-logistics-04", "EAR-001", 3, (9, 10)),
        ("agent-return-03", "PHN-003", 40, (9, 15)),
        ("agent-price-02", "EAR-001", 4, (9, 18)),
    ]
    names = {p["sku"]: p["name"] for p in DEMO_PRODUCTS}
    agents = {a["id"]: a for a in SERVICE_AGENTS}
    for agent_id, sku, count, (h, m) in seeded_calls:
        a = agents[agent_id]
        for i in range(count):
            t = _today_at(h, m) + timedelta(seconds=i * 7)
            call_id, txn_id = new_id("CALL"), new_id("TXN")
            db.add(AgentCall(id=call_id, agent_id=agent_id, user_id=user.id, business_id=bid, operation=a["operation"], sku=sku,
                             product_name=names[sku], status="success", cost=a["price_per_call"], result={"seeded": True},
                             txn_id=txn_id, created_at=t, completed_at=t))
            db.add(WalletTxn(id=txn_id, business_id=bid, time=t, counterparty=a["name"], kind="service_call",
                             amount=-a["price_per_call"], status="Completed", signature=sign(txn_id, -a["price_per_call"]),
                             memo=f"1 call · {names[sku]} ({sku})", ref=call_id))
    db.add(WalletTxn(id=new_id("TXN"), business_id=bid, time=_today_at(9, 12), counterparty="BlueDart (booking)", kind="logistics",
                     amount=-rupees(500), status="Completed", signature=sign("bluedart", bid, 500), memo="Logistics booking advance — inbound consignment"))

    events = [
        ((8, 55), "Demand Forecast Agent", "3 demand forecasts purchased", "Wireless Earbuds +2", 12, "success", "7-day and 30-day forecasts for EAR-001, PHN-003, LED-005."),
        ((9, 0), "EcomMind", "Stockout risk detected", "Wireless Earbuds", None, "warning", "Coverage fell to 5 days."),
        ((9, 10), "Logistics Agent", "Logistics quotation purchased", None, 3, "success", "3 courier quotes compared; BlueDart Surface recommended."),
        ((9, 12), "EcomMind", "Logistics booking advance paid", None, 500, "success", "BlueDart Surface Express booked for the inbound consignment (simulated)."),
        ((9, 15), "Return Risk Agent", "40 pincode risk scores purchased", "Phone Case", 40, "success", "Pincode 110001 flagged at 31% return rate."),
        ((9, 18), "Market Price Agent", "4 competitor price queries purchased", None, 8, "success", "Earbuds competitor range ₹1,399–₹1,549."),
    ]
    for (h, m), agent, action, product, amount, status, detail in events:
        db.add(ActivityEvent(business_id=bid, time=_today_at(h, m), agent=agent, action=action, product=product,
                             amount=rupees(amount) if amount is not None else None, status=status, detail=detail))

    ensure_mandate(db, business)
    if with_deals:
        _seed_demo_deals(db, business, user)
        _seed_demo_reprice(db, business)
        _seed_demo_payouts(db, business)
        _seed_demo_operations(db, business)
    business.demo_loaded = True
    business.agent_status = "active"
    db.commit()


# (sku, supplier, quantity, target price ₹, started this long ago, how far the deal got)
DEMO_DEALS = [
    ("BOT-004", "SUP-B", 100, 290, timedelta(days=6), "released"),
    ("EAR-001", "SUP-B", 150, 182, timedelta(days=2), "dispatched"),
    ("PHN-003", "SUP-A", 200, 84, timedelta(days=4), "received"),
    ("LED-005", "SUP-B", 50, 590, timedelta(hours=26), "locked"),
    ("YOG-002", "SUP-C", 100, 370, timedelta(hours=3), "offer"),
]


def _seed_demo_deals(db: Session, business: Business, user: User) -> None:
    """Run sample deals through the real negotiation and escrow code, then date them in the past.

    Using the services keeps the ledger, escrow states, stock movements and activity log consistent
    with each other. Each deal is moved into the past before the next one locks money, so the
    samples never use up today's mandate budget."""
    from .errors import ApiError
    from .services import escrow as escrow_svc, negotiation as neg_svc

    bid = business.id
    db.add(WalletTxn(id=new_id("TXN"), business_id=bid, time=_today_at(8, 30) - timedelta(days=7), counterparty="Wallet top-up (simulated)",
                     kind="topup", amount=rupees(100000), status="Completed", signature=sign("topup-deals", bid, 100000),
                     memo="Restock fund · demo funds"))
    db.flush()
    now = datetime.now(timezone.utc)
    for sku, supplier_id, qty, target, ago, outcome in DEMO_DEALS:
        try:
            rfq, neg, _ = neg_svc.create_rfq(db, bid, user.id, supplier_id=supplier_id, sku=sku, quantity=qty,
                                             target_unit_price=rupees(target), delivery_location=business.location_text or "Jaipur",
                                             delivery_days=7, idempotency_key=f"demo-deal-{sku}", origin="agent")
            esc = None
            if neg.strategy_status == "pending_approval":
                # The sample deals show the seller approving EcomMind's negotiation plan.
                from .models import Approval
                from .services import approvals as approvals_svc
                a = db.scalar(select(Approval).where(Approval.business_id == bid, Approval.dedupe_key == f"strategy:{neg.id}"))
                if a:
                    approvals_svc.approve(db, a, user)
            if outcome != "offer":
                esc = neg_svc.accept_offer(db, neg, user.id)
                if outcome in ("dispatched", "received", "released"):
                    escrow_svc.dispatch(db, esc, "BlueDart Surface Express", f"BD{bid:04d}{sku.replace('-', '')}")
                if outcome == "received":  # a few units short and a few damaged: the rest is paid when the dispute window ends
                    escrow_svc.receive(db, esc, 192, 186, "One carton arrived torn")
                if outcome == "released":
                    escrow_svc.confirm_delivery(db, esc)
                    escrow_svc.release(db, esc)
            db.flush()
        except ApiError:
            continue  # e.g. the seller paused all agents before reloading the demo; the rest of the demo still loads
        _backdate_deal(db, rfq, neg, esc, now - ago)


# A price change EcomMind made in the demo's recent past, so its result can be measured on the sample sales.
DEMO_REPRICE = {"sku": "BOT-004", "old_price": 629, "days_ago": 9}


def _seed_demo_reprice(db: Session, business: Business) -> None:
    from .services import pricing, unit_economics as ue

    p = db.scalar(select(Product).where(Product.business_id == business.id, Product.sku == DEMO_REPRICE["sku"]))
    m = ensure_mandate(db, business)
    old, when = rupees(DEMO_REPRICE["old_price"]), _today_at(6, 0) - timedelta(days=DEMO_REPRICE["days_ago"])
    ev = pricing.evaluate(p, p.price, m, "agent", ue.selling_channels(db, p), old_price=old)
    pc = PriceChange(id=new_id("PRC"), business_id=business.id, sku=p.sku, product_name=p.name, old_price=old, new_price=p.price,
                     pct_change=ev.pct_change, margin_pct=ev.margin_pct, reason="Cheapest competitor rose; moved up inside your price band.",
                     source="agent", actor="EcomMind", seller_override=False, safeguards=ev.safeguards(m), created_at=when)
    db.add(pc)
    db.add(ActivityEvent(business_id=business.id, time=when, agent="EcomMind", product=p.name, status="success", ref=pc.id,
                         action=f"Repriced {p.name}: {pricing.inr(old)} → {pricing.inr(p.price)} ({ev.pct_change:+g}%)", detail=pc.reason))


def _seed_demo_payouts(db: Session, business: Business) -> None:
    """Sample orders taken from the demo's recorded sales, and the payouts a marketplace report would show for them.

    Most payouts are exactly what was expected. A few carry the mistakes sellers look for: a commission above the
    rate, a heavier shipping slab, a penalty, tax collected at the old rate and a payout that never came."""
    from .services import orders as orders_svc, settlements, unit_economics as ue

    db.flush()
    bid, today = business.id, ist_today()
    channels = ue.channels(db, bid)
    products = {p.sku: p for p in db.scalars(select(Product).where(Product.business_id == bid)).all()}
    prefix = {"amazon": "408-55", "flipkart": "OD43", "meesho": "2190", "shopify": "UN-1", "instagram": "IG-7"}
    order = ["amazon", "flipkart", "meesho", "amazon", "flipkart", "shopify", "amazon", "meesho", "instagram"]
    skus = list(products)
    for i in range(27):
        day, channel, c = today - timedelta(days=13 + i), order[i % len(order)], channels[order[i % len(order)]]
        sale = next((s for s in (db.scalar(select(SalesChannelDaily).where(
            SalesChannelDaily.business_id == bid, SalesChannelDaily.day == day, SalesChannelDaily.channel == channel,
            SalesChannelDaily.sku == skus[(i + k) % len(skus)])) for k in range(len(skus))) if s and s.units), None)
        if not sale:
            continue
        p = products[sale.sku]
        placed = datetime.combine(day, time(11, 0), IST).astimezone(timezone.utc) + timedelta(minutes=17 * i)
        delivered = placed + timedelta(days=3)
        ref = f"{prefix[channel]}{70412 + i * 137}"
        o = MarketplaceOrder(id=new_id("ORD"), business_id=bid, channel=channel, listing_id=f"LST-{channel[:3].upper()}-{p.sku}-{bid}",
                             sku=p.sku, product_name=p.name, **orders_svc.order_money(p, c, sale.revenue // sale.units, 1),
                             status="returned" if i in (11, 20) else "delivered", sale_day=day, external_order_id=ref,
                             idempotency_key=f"demo-order-{i}", created_at=placed, dispatched_at=placed + timedelta(days=1),
                             delivered_at=delivered, returned_at=delivered + timedelta(days=4) if i in (11, 20) else None)
        db.add(o)
        settled = day + timedelta(days=11)
        if settled >= today or i == 16:  # not due yet, or the one the marketplace missed
            continue
        x = settlements.expected(o)
        paid = {"commission": x["commission"] - (o.fixed_fee if o.status == "delivered" else x["commission"]), "fixed_fee": o.fixed_fee,
                "shipping_fee": x["shipping"], "other_fee": 0, "tcs": x["tcs"], "tds": x["tds"]}
        if i == 9:
            paid["commission"] = round(o.gross_amount * 0.17)
        elif i == 10:
            paid["shipping_fee"] = rupees(72)
        elif i == 15:
            paid["other_fee"] = rupees(50)
        elif i == 12:
            paid["tcs"] *= 2
        paid["gst_on_fees"] = round((paid["commission"] + paid["fixed_fee"] + paid["shipping_fee"] + paid["other_fee"]) * 0.18)
        db.add(SettlementLine(business_id=bid, channel=channel, order_ref=ref, settlement_ref=f"{channel[:3].upper()}-{settled:%d%m%y}",
                              settled_on=settled, sale_amount=x["sale"], net_payout=x["sale"] - sum(paid.values()), **paid))


def _seed_demo_operations(db: Session, business: Business) -> None:
    """A bundle, a second stock location and a few of today's orders with delivery risk, all through the real services."""
    from .services import catalogue, cod, orders as orders_svc, stock

    db.flush()
    bid = business.id
    db.add(PincodeRule(business_id=bid, prefix="110001", action="confirm", note="Nearly a third of orders here came back"))
    fba = StockLocation(business_id=bid, name="Amazon FBA Mumbai", kind="fba")
    db.add(fba)
    db.flush()
    stock.transfer(db, stock.find(db, bid, "EAR-001"), 30, None, fba.id, "FBA inbound shipment")
    kit = catalogue.create_bundle(db, bid, sku="FIT-KIT", name="Fitness Starter Kit", category="Fitness", price=rupees(1399),
                                  items=[("YOG-002", 1), ("BOT-004", 1)], hsn_code=None, gst_rate=None)
    db.add(MarketplaceListing(id=f"LST-SHO-{kit.sku}-{bid}", business_id=bid, channel="shopify", sku=kit.sku, title=kit.name,
                              mrp=rupees(1899), status="active"))
    db.flush()
    for i, (channel, sku, qty, city, state, pin, pay, failed) in enumerate([
        ("meesho", "PHN-003", 3, "New Delhi", "Delhi", "110001", "cod", None),
        ("flipkart", "PHN-003", 1, "Ahmedabad", "Gujarat", "380001", "cod", "phone_unreachable"),
        ("shopify", "FIT-KIT", 1, "Pune", "Maharashtra", "411001", "prepaid", None),
    ]):
        o, _ = orders_svc.place_order(db, bid, channel=channel, sku=sku, quantity=qty, idempotency_key=f"demo-cod-{i}", customer_city=city,
                                      customer_state=state, customer_pincode=pin, payment_method=pay)
        db.flush()
        if failed:
            o.confirmation = "confirmed" if o.confirmation else None
            db.flush()
            orders_svc.transition(db, o, "dispatch")
            cod.report_failure(db, o, failed, None)
    db.flush()


def _backdate_deal(db: Session, rfq: RFQ, neg: Negotiation, esc: Escrow | None, start: datetime) -> None:
    step = timedelta(minutes=6)
    messages = db.scalars(select(NegotiationMessage).where(NegotiationMessage.negotiation_id == neg.id)
                          .order_by(NegotiationMessage.id)).all()
    for i, m in enumerate(messages):
        m.created_at = start + i * step
    agreed = start + max(0, len(messages) - 1) * step
    rfq.created_at = neg.created_at = start
    neg.updated_at = agreed
    milestones = [start, agreed]
    if esc is not None:
        esc.created_at = esc.locked_at = agreed
        milestones.append(agreed)
        if esc.dispatched_at:
            esc.dispatched_at = start + timedelta(days=1)
            milestones.append(esc.dispatched_at)
        if esc.delivered_at:
            esc.delivered_at = start + timedelta(days=3)
            milestones.append(esc.delivered_at)
            if esc.auto_release_at:
                esc.auto_release_at = esc.delivered_at + timedelta(days=ensure_mandate(db, db.get(Business, esc.business_id)).escrow_auto_release_days)
            for mv in db.scalars(select(StockMovement).where(StockMovement.ref == esc.id)).all():
                mv.created_at = esc.delivered_at
        if esc.released_at:
            esc.released_at = esc.delivered_at + timedelta(minutes=10)
            milestones.append(esc.released_at)
        for t in db.scalars(select(WalletTxn).where(WalletTxn.ref == esc.id)).all():
            t.time = esc.released_at if t.kind == "escrow_release" else esc.locked_at
    refs = [neg.id] + ([esc.id] if esc is not None else [])
    events = db.scalars(select(ActivityEvent).where(ActivityEvent.ref.in_(refs)).order_by(ActivityEvent.id)).all()
    for i, ev in enumerate(events):
        ev.time = milestones[min(i, len(milestones) - 1)]
    db.flush()


def _demo_day_units(sku: str, avg: float, day: date, lift: float = 1.0) -> tuple[int, int]:
    """Units and orders for one demo SKU on one day after the seeded window.

    Seeded from (sku, day), so every refresh produces the same numbers for the
    same day, whichever request happens to fill it in."""
    rng = random.Random(f"demo-sales:{sku}:{day.isoformat()}")
    dow = day.weekday()
    weekly = 1.25 if dow >= 5 else 1.12 if dow == 4 else 0.95
    units = max(0, round(avg * weekly * (0.55 + rng.random() * 0.9) * lift))
    orders = units if units < 2 else max(1, round(units / (1.08 + rng.random() * 0.2)))
    return units, orders


def refresh_demo_sales(db: Session, business: Business) -> int:
    """Carry the demo's daily sales up to today; returns the number of days added.

    The demo history is generated once, ending on the day it was loaded, so a
    demo account opened weeks later would show no recent sales: KPIs falling
    ~60%, empty forecasts and "order 0 units" restock tips. Only the sample
    SKUs are filled, and only on days that have no row yet."""
    avg = {p["sku"]: p["avg"] for p in DEMO_PRODUCTS}
    categories = {p["sku"]: p["category"] for p in DEMO_PRODUCTS}
    products = db.scalars(select(Product).where(Product.business_id == business.id, Product.sku.in_(list(avg)))).all()
    today = ist_today()
    added = 0
    events = network_events()
    for p in products:
        days = set(db.scalars(select(SalesDaily.day).where(SalesDaily.business_id == business.id, SalesDaily.sku == p.sku)).all())
        if not days:
            continue  # this SKU never had demo history (e.g. re-created by hand); leave it alone
        own_prices = dict(db.execute(select(MarketplaceListing.channel, MarketplaceListing.price).where(
            MarketplaceListing.business_id == business.id, MarketplaceListing.sku == p.sku, MarketplaceListing.price.is_not(None))).all())
        day = max(min(days), today - timedelta(days=89))
        while day <= today:
            if day not in days:
                units, orders = _demo_day_units(p.sku, avg[p.sku], day, uplift(events, categories[p.sku], day))
                # A channel split left behind without its day total is replaced along with it.
                db.execute(delete(SalesChannelDaily).where(SalesChannelDaily.business_id == business.id,
                                                           SalesChannelDaily.sku == p.sku, SalesChannelDaily.day == day))
                add_demo_day(db, business.id, p.sku, day, units, orders, p.price, own_prices)
                added += 1
            day += timedelta(days=1)
    if added:
        try:
            db.commit()
        except IntegrityError:
            # Another request filled the same days first; its rows are identical.
            db.rollback()
            return 0
    return added


def demo_user_exists(db: Session, canonical: str) -> User | None:
    return db.scalar(select(User).where(User.email_canonical == canonical))


# Each Demo Login gets its own copy of the sample business, so visitors never see
# each other's changes. Copies are deleted this long after they were made.
DEMO_LIFETIME = timedelta(hours=24)


def delete_demo_account(db: Session, user: User) -> None:
    """Remove a demo user with their business and sessions. Does not commit."""
    if not user.is_demo:
        raise ValueError("refusing to delete a real account")
    for biz_id in db.scalars(select(Business.id).where(Business.owner_id == user.id)).all():
        clear_store(db, biz_id)
        db.execute(delete(Mandate).where(Mandate.business_id == biz_id))
        db.execute(delete(AgentRun).where(AgentRun.business_id == biz_id))
        db.execute(delete(Business).where(Business.id == biz_id))
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    db.execute(delete(EmailVerification).where(EmailVerification.user_id == user.id))
    db.execute(delete(User).where(User.id == user.id))


def purge_expired_demos(db: Session, now: datetime | None = None) -> int:
    """Delete demo copies older than DEMO_LIFETIME; returns how many were removed."""
    cutoff = (now or datetime.now(timezone.utc)) - DEMO_LIFETIME
    expired = db.scalars(select(User).where(User.is_demo.is_(True), User.created_at < cutoff)).all()
    for user in expired:
        delete_demo_account(db, user)
    if expired:
        db.commit()
    return len(expired)
