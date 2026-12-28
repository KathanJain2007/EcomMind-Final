"""Business intelligence computed from stored data: demand
forecast, price suggestion, return risk and courier ranking. Used by the
analytics endpoints AND by the paid service agents, so a forecast bought from
the Demand Forecast Agent matches the forecast chart."""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import LogisticsQuote, Mandate, Product, ReturnStat
from . import forecasting

HIGH_RISK_RETURN_RATE = 0.15


def forecast(db: Session, product: Product, history_days: int = 14, ctx: Optional[forecasting.Context] = None) -> dict:
    """The product's demand forecast (services/forecasting.py). Pass ``ctx`` when forecasting several products.
    How much to stock or reorder comes from services/replenishment.py."""
    return forecasting.forecast(ctx or forecasting.context(db, product.business_id), product, history_days)


def chart_forecast(db: Session, product: Product, history_days: int) -> dict:
    """The forecast without the day-by-day inputs other services use."""
    f = forecast(db, product, history_days)
    return {k: v for k, v in f.items() if k not in ("predictedDaily", "historyDaily", "sigma")}


def price_suggestion(db: Session, product: Product, mandate: Mandate, plan: Optional[dict] = None) -> dict:
    """Inventory-aware, net-margin price suggestion (see pricing.suggest_price)."""
    from .pricing import suggest_price
    return suggest_price(db, product, mandate, plan)


def return_risk(db: Session, business_id: int, sku: str | None = None) -> dict:
    q = select(ReturnStat).where(ReturnStat.business_id == business_id)
    if sku:
        q = q.where(ReturnStat.sku == sku)
    rows = db.scalars(q).all()
    pincodes = [{
        "pincode": r.pincode, "city": r.city, "sku": r.sku, "orders": r.orders, "returns": r.returns,
        "returnRate": round(r.returns / r.orders, 4) if r.orders else 0.0,
    } for r in rows]
    orders = sum(r.orders for r in rows)
    returns = sum(r.returns for r in rows)
    return {
        "overallReturnRate": round(returns / orders, 4) if orders else None,
        "pincodes": sorted(pincodes, key=lambda x: -x["returnRate"]),
        "highRisk": [p for p in pincodes if p["returnRate"] >= HIGH_RISK_RETURN_RATE],
        "threshold": HIGH_RISK_RETURN_RATE,
    }


def logistics_ranking(db: Session, business_id: int | None = None) -> dict:
    from sqlalchemy import or_
    quotes = db.scalars(select(LogisticsQuote).where(or_(LogisticsQuote.business_id.is_(None),
                                                         LogisticsQuote.business_id == business_id))).all()
    if any(q.business_id for q in quotes):  # the seller's own rates replace the sample ones
        quotes = [q for q in quotes if q.business_id]
    if not quotes:
        return {"quotes": [], "recommended": None, "sample": False}
    max_cost = max(q.cost_per_500g for q in quotes)
    max_eta = max(q.eta_days for q in quotes)

    def score(q: LogisticsQuote) -> float:
        # Lower is better: cost and speed weighted equally, rating as tiebreaker, COD required for a pick.
        return 0.45 * q.cost_per_500g / max_cost + 0.45 * q.eta_days / max_eta - 0.1 * q.rating / 5 + (0 if q.cod else 1)

    ranked = sorted(quotes, key=score)
    rows = [{"id": q.id, "courier": q.courier, "service": q.service, "costPer500g": q.cost_per_500g,
             "etaDays": q.eta_days, "rating": q.rating, "cod": q.cod} for q in ranked]
    return {"quotes": rows, "recommended": rows[0]["id"], "sample": all(q.business_id is None for q in quotes),
            "method": "Ranked on cost and delivery time (45% each) and rating (10%); couriers without COD rank last."}
