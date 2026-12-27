"""Agent ROI ledger: what each action EcomMind carried out led to, against what the agents cost.

  negotiation  recorded   (supplier's first offer − agreed price) × units, once the goods are delivered
  restock      estimated  units sold after the delivery that the stock on hand before it couldn't have
                          covered × the product's net profit per unit, over the next 30 days
  reprice      estimated  net profit per day after the change minus net profit per day before it × days
                          measured (up to 14 full days, or until the next price change). The days before
                          are scaled by the festival calendar, so a festival isn't credited to the price

Nobody can know for certain that a stockout was avoided or that a price caused a change in
sales, so those two are labelled as estimates and keep the numbers they were worked out from.
Rows are recalculated from stored records while they are being measured, then frozen.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import (
    RFQ, AgentOutcome, Approval, Escrow, MarketplaceListing, NegotiationMessage, PriceChange, Product, SalesDaily, StockMovement, WalletTxn,
)
from . import forecasting, metrics, profit, supplier_ledger
from .pricing import channel_name, inr

RESTOCK_DAYS = 30
REPRICE_DAYS = 14
LABELS = {"negotiation": "Negotiation savings", "restock": "Stockouts avoided", "reprice": "Margin change after repricing"}
AGENT_SOURCES = ("agent", "festival")


def _day(t: datetime) -> date:
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(metrics.IST).date()


def _yesterday() -> date:
    return metrics.ist_today() - timedelta(days=1)


def _negotiation(po: dict) -> dict:
    saved = po["savings"]
    math = f"First offer {inr(po['quotedPrice'])}, agreed {inr(po['finalPrice'])}, {po['acceptedQty']:,} units."
    if po["status"] in ("cancelled", "refunded"):
        return {"status": "void", "value": 0, "projected": None, "why": f"{math} The deal was {po['status']}, so nothing was saved."}
    if po["status"] in ("delivered", "disputed", "released"):
        return {"status": "final", "value": saved, "projected": None, "why": math}
    return {"status": "measuring", "value": 0, "projected": saved, "why": f"{math} Counted once the goods are delivered."}


def _net_per_unit(db: Session, business_id: int, sku: str) -> float:
    t = profit.totals(db, business_id, metrics.window(30), skus=[sku])
    return t["netProfit"] / t["units"] if t["units"] else 0.0


def _restock(db: Session, e: Escrow) -> dict:
    mv = db.scalar(select(StockMovement).where(StockMovement.business_id == e.business_id, StockMovement.ref == e.id,
                                               StockMovement.kind == "restock_receipt"))
    p = db.scalar(select(Product).where(Product.business_id == e.business_id, Product.sku == e.sku))
    if not mv or not p:
        return {"status": "void", "value": 0, "projected": None, "why": "The product or its delivery record no longer exists."}
    before = mv.resulting_stock - mv.delta
    start = _day(e.delivered_at) + timedelta(days=1)
    end = min(start + timedelta(days=RESTOCK_DAYS - 1), _yesterday())
    sold = int(db.scalar(select(func.coalesce(func.sum(SalesDaily.units), 0)).where(
        SalesDaily.business_id == e.business_id, SalesDaily.sku == e.sku, SalesDaily.day >= start, SalesDaily.day <= end)) or 0)
    days = max(0, (end - start).days + 1)
    saved = min(mv.delta, max(0, sold - before))
    unit = _net_per_unit(db, e.business_id, e.sku)
    why = (f"{before:,} units were in stock before the delivery of {mv.delta:,}. {sold:,} sold in the {days} full days since, so {saved:,} "
           f"could not have been sold without it, at {inr(round(unit))} net profit each.")
    if days >= RESTOCK_DAYS:
        return {"status": "final", "value": round(saved * unit), "projected": None, "why": why}
    left = RESTOCK_DAYS - days
    ahead = round(sum(forecasting.forecast(forecasting.context(db, e.business_id), p, test=False)["predictedDaily"][:left]))
    likely = min(mv.delta, max(0, sold + ahead - before))
    return {"status": "measuring", "value": round(saved * unit), "projected": round(likely * unit),
            "why": f"{why} The forecast is {ahead:,} more sold in the next {left} days, so about {likely:,} by day {RESTOCK_DAYS}."}


def _reprice(db: Session, pc: PriceChange) -> dict:
    changed = _day(pc.created_at)
    same = [PriceChange.business_id == pc.business_id, PriceChange.sku == pc.sku, PriceChange.id != pc.id,
            PriceChange.channel.is_(None) if pc.channel is None else PriceChange.channel == pc.channel]
    following = db.scalar(select(func.min(PriceChange.created_at)).where(*same, PriceChange.created_at >= pc.created_at))
    previous = db.scalar(select(func.max(PriceChange.created_at)).where(*same, PriceChange.created_at < pc.created_at))
    first_sale = db.scalar(select(func.min(SalesDaily.day)).where(SalesDaily.business_id == pc.business_id, SalesDaily.sku == pc.sku,
                                                                  SalesDaily.units > 0))
    base_start = max(changed - timedelta(days=REPRICE_DAYS), first_sale or changed, _day(previous) + timedelta(days=1) if previous else date.min)
    planned_end = changed + timedelta(days=REPRICE_DAYS)
    if following:
        planned_end = min(planned_end, _day(following) - timedelta(days=1))
    start, end = changed + timedelta(days=1), min(planned_end, _yesterday())
    done = planned_end <= _yesterday()
    if base_start >= changed:
        return {"status": "final", "value": 0, "projected": None, "why": "There were no full days of sales at the old price to compare with."}
    if end < start:
        return {"status": "final" if done else "measuring", "value": 0, "projected": None,
                "why": "The price changed again before a full day of sales." if done else "Waiting for the first full day of sales at the new price."}

    # Channels with their own price didn't move with the catalogue, and their changes have results of their own.
    own = set() if pc.channel else set(db.scalars(select(MarketplaceListing.channel).where(
        MarketplaceListing.business_id == pc.business_id, MarketplaceListing.sku == pc.sku, MarketplaceListing.price.is_not(None))).all())

    def per_day(a: date, b: date) -> float:
        w = metrics.Window(a, b)
        return profit.totals(db, pc.business_id, w, skus=[pc.sku], channel=pc.channel, without=own)["netProfit"] / w.days

    old, new = per_day(base_start, changed - timedelta(days=1)), per_day(start, end)
    season = ""
    p = db.scalar(select(Product).where(Product.business_id == pc.business_id, Product.sku == pc.sku))
    if p:
        ctx = forecasting.context(db, pc.business_id)
        ratio = forecasting.festival_factor(ctx, p, start, end) / forecasting.festival_factor(ctx, p, base_start, changed - timedelta(days=1))
        if abs(ratio - 1) >= 0.01:
            old *= ratio
            season = f" (scaled by {ratio:.2f} for the festivals in your calendar)"
    days = (end - start).days + 1
    where = f" on {channel_name(pc.channel)}" if pc.channel else ""
    return {"status": "final" if done else "measuring", "value": round((new - old) * days), "projected": None,
            "why": f"{inr(pc.old_price)} → {inr(pc.new_price)}{where}. Net profit was {inr(round(old))} a day over the {(changed - base_start).days} days "
                   f"before{season} and {inr(round(new))} a day over the {days} full days since. Other things that changed sales are included too."}


def refresh(db: Session, business_id: int) -> None:
    """Add outcomes for new actions and recalculate the ones still being measured. Does not commit."""
    db.flush()
    known = {(o.kind, o.ref): o for o in db.scalars(select(AgentOutcome).where(AgentOutcome.business_id == business_id)).all()}

    def store(kind: str, ref: str, result: dict, **fields) -> None:
        o = known.get((kind, ref))
        vals = {"status": result["status"], "value": result["value"], "projected": result["projected"], "why": {"text": result["why"]}}
        if o is None:
            try:
                with db.begin_nested():
                    db.add(AgentOutcome(business_id=business_id, kind=kind, ref=ref, **fields, **vals))
            except IntegrityError:
                pass  # another request added the same outcome a moment ago
        elif any(getattr(o, k) != v for k, v in vals.items()):
            for k, v in vals.items():
                setattr(o, k, v)
            o.updated_at = datetime.now(timezone.utc)

    def frozen(kind: str, ref: str) -> bool:
        o = known.get((kind, ref))
        return o is not None and o.status != "measuring"

    escrows = {e.id: e for e in db.scalars(select(Escrow).where(Escrow.business_id == business_id)).all()}
    origin = dict(db.execute(select(RFQ.id, RFQ.origin).where(RFQ.business_id == business_id)).all())
    neg_ids = [e.negotiation_id for e in escrows.values()]
    bargained = set(db.scalars(select(NegotiationMessage.negotiation_id).where(
        NegotiationMessage.negotiation_id.in_(neg_ids), NegotiationMessage.sender == "ecommind", NegotiationMessage.unit_price.is_not(None))).all())
    for po in supplier_ledger.purchase_orders(db, business_id):
        e = escrows[po["id"]]
        about = {"sku": e.sku, "product_name": e.product_name, "channel": None}
        if not frozen("negotiation", po["negotiationId"]):
            by_agent = po["negotiationId"] in bargained
            store("negotiation", po["negotiationId"], _negotiation(po), **about, basis="recorded", credited=by_agent,
                  actor="EcomMind" if by_agent else "Seller", executed_at=e.locked_at or e.created_at)
        if e.delivered_at and not frozen("restock", e.id):
            by_agent = origin.get(e.rfq_id) == "agent"
            store("restock", e.id, _restock(db, e), **about, basis="estimated", credited=by_agent,
                  actor="EcomMind" if by_agent else "Seller", executed_at=e.delivered_at)

    approved = db.scalars(select(Approval).where(Approval.business_id == business_id, Approval.status == "approved",
                                                                   Approval.action_type.in_(("price_change", "bulk_price_change")))).all()
    # Found by the price changes each approval made: a campaign's changes carry the festival as their ref.
    proposed = {cid: a for a in approved for cid in (a.result or {}).get("priceChangeIds") or [(a.result or {}).get("priceChangeId")]}
    for pc in db.scalars(select(PriceChange).where(PriceChange.business_id == business_id,
                                                   PriceChange.source.in_((*AGENT_SOURCES, "approval")))).all():
        a = proposed.get(pc.id) if pc.source == "approval" else None
        if pc.source == "approval" and not (a and a.payload.get("source") in AGENT_SOURCES):
            continue  # the seller's own price, sent through the approval queue
        if not frozen("reprice", pc.id):
            store("reprice", pc.id, _reprice(db, pc), sku=pc.sku, product_name=pc.product_name, channel=pc.channel, basis="estimated",
                  credited=True, actor=(a.agent_name if a else pc.actor)[:80], executed_at=pc.created_at)
    db.flush()


def out(o: AgentOutcome) -> dict:
    return {"id": o.id, "kind": o.kind, "label": LABELS[o.kind], "ref": o.ref, "sku": o.sku, "productName": o.product_name,
            "channel": o.channel, "channelName": channel_name(o.channel), "actor": o.actor, "credited": o.credited, "status": o.status,
            "basis": o.basis, "value": o.value, "projected": o.projected, "why": o.why["text"],
            "executedAt": o.executed_at.isoformat()}


def report(db: Session, business_id: int, days: Optional[int] = 30) -> dict:
    """Outcomes of actions carried out in the last ``days`` days (today included) against agent spend in the same days."""
    refresh(db, business_id)
    since = metrics.midnight_utc(metrics.ist_today() - timedelta(days=days - 1))
    rows = db.scalars(select(AgentOutcome).where(AgentOutcome.business_id == business_id, AgentOutcome.executed_at >= since)
                      .order_by(AgentOutcome.executed_at.desc(), AgentOutcome.id.desc())).all()
    spend_rows = db.execute(select(WalletTxn.counterparty, func.count(), func.sum(WalletTxn.amount)).where(
        WalletTxn.business_id == business_id, WalletTxn.kind == "service_call", WalletTxn.time >= since).group_by(WalletTxn.counterparty)).all()
    spend = -sum(int(a or 0) for *_, a in spend_rows)
    counted = [o for o in rows if o.credited and o.status != "void"]
    recorded = sum(o.value for o in counted if o.basis == "recorded")
    estimated = sum(o.value for o in counted if o.basis == "estimated")
    kinds = []
    for kind, label in LABELS.items():
        mine = [o for o in counted if o.kind == kind]
        kinds.append({"kind": kind, "label": label, "basis": "recorded" if kind == "negotiation" else "estimated", "actions": len(mine),
                      "measuring": sum(o.status == "measuring" for o in mine), "value": sum(o.value for o in mine),
                      "projected": sum(o.projected or 0 for o in mine if o.status == "measuring")})
    return {"days": days, "since": metrics.ist_today().isoformat() if days == 1 else (metrics.ist_today() - timedelta(days=days - 1)).isoformat(),
            "totals": {"value": recorded + estimated, "recorded": recorded, "estimated": estimated, "spend": spend,
                       "net": recorded + estimated - spend, "multiple": round((recorded + estimated) / spend, 1) if spend else None,
                       "actions": len(counted), "measuring": sum(o.status == "measuring" for o in counted)},
            "byKind": kinds, "outcomes": [out(o) for o in rows],
            "spendByAgent": sorted(({"agent": name, "calls": int(n), "spend": -int(a or 0)} for name, n, a in spend_rows), key=lambda x: -x["spend"]),
            "method": "Negotiation savings are recorded amounts: the supplier's first offer minus the agreed price, counted when the goods are "
                      "delivered. Stockouts avoided and margin changes are estimates worked out from your stored sales; open a row to see the "
                      "numbers. Spend is what the specialist agents charged your wallet in the same period. Actions you took yourself are listed "
                      "but not credited to the agents."}
