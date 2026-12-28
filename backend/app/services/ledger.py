"""Wallet ledger, activity log and mandate helpers shared by several routers."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import ActivityEvent, Mandate, Shipment, WalletTxn

IST = timezone(timedelta(hours=5, minutes=30))


def start_of_today_utc() -> datetime:
    """Budgets reset at midnight India time."""
    now = datetime.now(IST)
    return datetime.combine(now.date(), time(0, 0), IST).astimezone(timezone.utc)


def wallet_balance(db: Session, business_id: int) -> int:
    """Balance is derived from the ledger, never stored, so it can't drift."""
    return int(db.scalar(select(func.coalesce(func.sum(WalletTxn.amount), 0)).where(WalletTxn.business_id == business_id)) or 0)


def wallet_spent_today(db: Session, business_id: int) -> int:
    debit = select(func.coalesce(func.sum(WalletTxn.amount), 0)).where(
        WalletTxn.business_id == business_id, WalletTxn.amount < 0, WalletTxn.time >= start_of_today_utc(),
        WalletTxn.kind.in_(["service_call", "logistics"]),
    )
    return -int(db.scalar(debit) or 0)


def budget_consumed_today(db: Session, business_id: int) -> int:
    """Everything counted against the daily mandate: agent calls, logistics and escrow locks, minus escrow refunded today,
    plus the couriers booked today. Those are paid from the seller's own Shiprocket wallet, not from this one."""
    since = start_of_today_utc()
    debit = select(func.coalesce(func.sum(WalletTxn.amount), 0)).where(
        WalletTxn.business_id == business_id, WalletTxn.amount < 0, WalletTxn.time >= since,
    )
    refunds = select(func.coalesce(func.sum(WalletTxn.amount), 0)).where(
        WalletTxn.business_id == business_id, WalletTxn.kind == "refund", WalletTxn.time >= since,
    )
    couriers = select(func.coalesce(func.sum(func.coalesce(Shipment.charge_amount, Shipment.quoted_price)), 0)).where(
        Shipment.business_id == business_id, Shipment.agreed_at >= since, Shipment.state.in_(("ready", "booking", "booked", "cancelling")))
    return max(0, -int(db.scalar(debit) or 0) - int(db.scalar(refunds) or 0)) + int(db.scalar(couriers) or 0)


def escrow_held(db: Session, business_id: int) -> int:
    from ..models import Escrow
    return int(db.scalar(select(func.coalesce(func.sum(Escrow.amount), 0)).where(
        Escrow.business_id == business_id, Escrow.status.in_(["locked", "dispatched", "delivered", "disputed"]))) or 0)


def limits_out(db: Session, business_id: int, m: Mandate) -> dict:
    """The two daily spending limits, side by side, so pages label them the same way.

    * Mandate budget: everything agents commit in a day (purchases locked in escrow, logistics, agent calls) and couriers the seller books.
    * Wallet micro-payment limit: pay-per-call agent fees and logistics bookings paid from the wallet."""
    budget_used = budget_consumed_today(db, business_id)
    micro_used = wallet_spent_today(db, business_id)
    return {
        "dailyBudget": {"limit": m.daily_budget, "used": budget_used, "remaining": max(0, m.daily_budget - budget_used),
                        "label": "Daily mandate budget",
                        "covers": "Purchases locked in escrow, courier bookings and agent calls"},
        "walletMicro": {"limit": m.wallet_daily_limit, "used": micro_used, "remaining": max(0, m.wallet_daily_limit - micro_used),
                        "label": "Wallet micro-payment limit",
                        "covers": "Pay-per-call agent fees and logistics bookings"},
        "perCall": m.max_per_call_cost, "maxOrderValue": m.max_order_value,
        "resetsAt": "Midnight India time",
    }


def get_mandate(db: Session, business_id: int) -> Mandate:
    m = db.get(Mandate, business_id)
    if not m:
        m = Mandate(business_id=business_id)
        db.add(m)
        db.flush()
    return m


def log_activity(db: Session, business_id: int, *, agent: str, action: str, status: str, product: str | None = None,
                 amount: int | None = None, detail: str | None = None, ref: str | None = None) -> ActivityEvent:
    ev = ActivityEvent(business_id=business_id, agent=agent, action=action, status=status, product=product,
                       amount=amount, detail=detail, ref=ref)
    db.add(ev)
    return ev
