"""Repricing: the only way a product's selling price changes.

Each request is checked against the seller's mandate:
  * net margin at the new price >= min_net_margin_pct on every channel the
    product sells on (after GST, commission, fixed fee, shipping, packaging and
    expected returns: the Profit Calculator's fee model, services/unit_economics.py)
  * |change| <= max_price_change_pct (festival markdowns use max_discount_pct instead)
  * a markdown never exceeds max_discount_pct
and, for agent-initiated changes, the pricing mode must be "autonomous".

Changes that pass are applied in the same transaction that writes the
price_changes history row and the activity event. Changes that don't are
refused with the safeguard results so they can go to the seller for approval;
an explicit seller approval (``approved=True``) applies them and is recorded
as an override.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..models import Mandate, PriceChange, Product
from ..security import new_id
from .ledger import get_mandate, log_activity

SOURCES = ("seller", "agent", "festival", "approval")
MODES = ("manual", "recommendation", "autonomous")


def inr(paise: int) -> str:
    r = paise / 100
    return f"₹{r:,.0f}" if r == int(r) else f"₹{r:,.2f}"


def gross_margin_pct(price: int, cost: int) -> float:
    return round((price - cost) / price * 100, 1) if price > 0 else -100.0


@dataclass
class Evaluation:
    old_price: int
    new_price: int
    pct_change: float
    margin_pct: float  # net margin on the weakest channel
    gross_margin_pct: float
    worst_channel: str
    min_margin_met: bool
    max_change_met: bool
    max_discount_met: bool
    mode_allows: bool
    autonomy_allows: bool
    band_pct: float

    @property
    def violations(self) -> list[str]:
        out = []
        if not self.min_margin_met:
            out.append("min_margin")
        if not self.max_change_met:
            out.append("max_change")
        if not self.max_discount_met:
            out.append("max_discount")
        if not self.mode_allows:
            out.append("pricing_mode")
        if not self.autonomy_allows:
            out.append("autonomy_level")
        return out

    def safeguards(self, m: Mandate) -> dict:
        return {"minMarginMet": self.min_margin_met, "maxChangeMet": self.max_change_met,
                "maxDiscountMet": self.max_discount_met, "modeAllows": self.mode_allows,
                "marginPct": self.margin_pct, "netMarginPct": self.margin_pct, "grossMarginPct": self.gross_margin_pct,
                "worstChannel": self.worst_channel, "pctChange": self.pct_change,
                "minNetMarginPct": m.min_net_margin_pct, "allowedChangePct": self.band_pct, "commissionsIncluded": True,
                "maxDiscountPct": m.max_discount_pct, "pricingMode": m.pricing_mode, "autonomyLevel": m.autonomy_level}


def evaluate(p: Product, new_price: int, m: Mandate, source: str, channels: Optional[list] = None) -> Evaluation:
    from ..integrations import marketplaces as mk
    from . import unit_economics as ue
    pct = round((new_price - p.price) / p.price * 100, 1) if p.price else 100.0
    w = ue.worst(p, new_price, channels or list(mk.CHANNELS.values()))
    margin = round(w.margin_pct, 1)
    band = m.max_discount_pct if source == "festival" else m.max_price_change_pct
    discount = max(0.0, -pct)
    return Evaluation(
        old_price=p.price, new_price=new_price, pct_change=pct, margin_pct=margin,
        gross_margin_pct=gross_margin_pct(new_price, p.cost), worst_channel=w.channel,
        min_margin_met=margin >= m.min_net_margin_pct,
        max_change_met=abs(pct) <= band,
        max_discount_met=discount <= m.max_discount_pct,
        mode_allows=source != "agent" or m.pricing_mode == "autonomous",
        autonomy_allows=source != "agent" or m.autonomy_level >= 3,
        band_pct=band,
    )


def _explain(ev: Evaluation, m: Mandate) -> str:
    parts = []
    if not ev.min_margin_met:
        parts.append(f"net margin on {ev.worst_channel.title()} would be {ev.margin_pct}% (floor {m.min_net_margin_pct:g}%)")
    if not ev.max_change_met:
        parts.append(f"a {ev.pct_change:+g}% move is outside the ±{ev.band_pct:g}% band")
    if not ev.max_discount_met:
        parts.append(f"a {-ev.pct_change:g}% markdown is above the {m.max_discount_pct:g}% discount cap")
    if not ev.mode_allows:
        parts.append(f"pricing mode is {m.pricing_mode}, so agent price changes need your approval")
    if not ev.autonomy_allows:
        parts.append(f"autonomy level {m.autonomy_level} doesn't let agents act on their own")
    return "; ".join(parts)


def get_product(db: Session, business_id: int, sku: str) -> Product:
    p = db.scalar(select(Product).where(Product.business_id == business_id, Product.sku == sku.upper()))
    if not p:
        raise ApiError(404, "product_not_found", f"{sku.upper()} isn't in your catalogue.", field="sku")
    return p


def _validate_price(new_price: int, p: Product) -> None:
    if new_price <= 0:
        raise ApiError(422, "invalid_price", "Enter a price greater than zero.", field="newPrice")
    if new_price > p.price * 10 and new_price > 10_000_000_00:
        raise ApiError(422, "invalid_price", "That price is unrealistically high.", field="newPrice")


def apply(db: Session, p: Product, ev: Evaluation, m: Mandate, *, reason: str, source: str, actor: str,
          user_id: Optional[int], override: bool, ref: Optional[str] = None) -> PriceChange:
    # Compare-and-set on the price we evaluated, so two concurrent changes can't
    # both be computed from the same old price.
    res = db.execute(update(Product).where(Product.id == p.id, Product.price == ev.old_price).values(price=ev.new_price))
    if res.rowcount != 1:
        raise ApiError(409, "price_changed", "The price changed while this request was processing. Review it and try again.")
    db.refresh(p)
    pc = PriceChange(id=new_id("PRC"), business_id=p.business_id, sku=p.sku, product_name=p.name, old_price=ev.old_price,
                     new_price=ev.new_price, pct_change=ev.pct_change, margin_pct=ev.margin_pct, reason=reason[:300],
                     source=source, actor=actor[:80], user_id=user_id, seller_override=override, safeguards=ev.safeguards(m), ref=ref)
    db.add(pc)
    log_activity(db, p.business_id, agent=actor[:80],
                 action=f"Repriced {p.name}: {inr(ev.old_price)} → {inr(ev.new_price)} ({ev.pct_change:+g}%)",
                 product=p.name, status="warning" if override else "success",
                 detail=f"{reason} · net margin {ev.margin_pct}% on {ev.worst_channel.title()}" + (" · approved by seller outside mandate limits" if override else ""),
                 ref=pc.id)
    return pc


def change_price(db: Session, business_id: int, sku: str, new_price: int, *, reason: str, source: str, actor: str,
                 user_id: Optional[int], approved: bool = False, expected_price: Optional[int] = None,
                 ref: Optional[str] = None) -> PriceChange:
    if source not in SOURCES:
        raise ApiError(422, "invalid_source", "Unknown price change source.", field="source")
    p = get_product(db, business_id, sku)
    _validate_price(new_price, p)
    if expected_price is not None and expected_price != p.price:
        raise ApiError(409, "price_changed", f"{p.name} is now {inr(p.price)}, not {inr(expected_price)}. Review the change again.",
                       details={"currentPrice": p.price})
    if new_price == p.price:
        raise ApiError(422, "no_change", f"{p.name} is already {inr(p.price)}.", field="newPrice")
    m = get_mandate(db, business_id)
    if source == "agent" and m.agents_paused:
        raise ApiError(403, "agents_paused", "All agents are paused. Resume EcomMind before agents change prices.")
    from . import unit_economics as ue
    ev = evaluate(p, new_price, m, source, ue.selling_channels(db, p))
    if ev.violations and not approved:
        raise ApiError(409, "needs_approval", f"{p.name}: {_explain(ev, m)}. This change needs your approval.",
                       details={"sku": p.sku, "productName": p.name, "oldPrice": p.price, "newPrice": new_price,
                                "violations": ev.violations, "safeguards": ev.safeguards(m),
                                "monthlyImpact": round((new_price - p.price) * p.avg_daily_sales * 30)})
    return apply(db, p, ev, m, reason=reason, source=source, actor=actor, user_id=user_id,
                 override=bool(ev.violations), ref=ref)


def out(pc: PriceChange) -> dict:
    return {"id": pc.id, "sku": pc.sku, "productName": pc.product_name, "oldPrice": pc.old_price, "newPrice": pc.new_price,
            "pctChange": pc.pct_change, "marginPct": pc.margin_pct, "reason": pc.reason, "source": pc.source,
            "actor": pc.actor, "sellerOverride": pc.seller_override, "safeguards": pc.safeguards, "ref": pc.ref,
            "createdAt": pc.created_at.isoformat()}


def request_change(db: Session, business_id: int, sku: str, new_price: int, *, reason: str, source: str, actor: str,
                   user_id: Optional[int], expected_price: Optional[int] = None):
    """Apply the change if the mandate allows it; otherwise put it in the approval queue.

    Returns ("applied", PriceChange) or ("queued", Approval)."""
    from . import approvals
    try:
        return "applied", change_price(db, business_id, sku, new_price, reason=reason, source=source, actor=actor,
                                       user_id=user_id, expected_price=expected_price)
    except ApiError as e:
        if e.code != "needs_approval":
            raise
        d = e.details
        m = get_mandate(db, business_id)
        if not m.approval_above_limit and source != "agent":
            raise ApiError(403, "outside_mandate", f"{e.message.replace(' This change needs your approval.', '')}. "
                           "Approval requests are turned off in your mandate, so the change was refused.", details=d)
        pct = d["safeguards"]["pctChange"]
        a = approvals.queue(
            db, business_id, action_type="price_change", agent_name=actor,
            title=f"Reprice {d['productName']}: {inr(d['oldPrice'])} → {inr(d['newPrice'])} ({pct:+g}%)",
            description=f"{reason} · {e.message}", reasons=d["violations"], financial_impact=d["monthlyImpact"],
            payload={"sku": d["sku"], "newPrice": d["newPrice"], "expectedPrice": d["oldPrice"], "reason": reason,
                     "source": source, "safeguards": d["safeguards"]},
            dedupe_key=f"price:{d['sku']}:{d['newPrice']}")
        return "queued", a


# --------------------------------------------------------------------------- suggestions

SCARCE_INCREASE_PCT = 3.0  # the most the agent nudges a price up when stock is short


def suggest_price(db: Session, p: Product, m: Mandate) -> dict:
    """Suggest a price from competitor prices, inside the net-margin floor and the repricing band.

    Inventory comes first: when stock on hand covers fewer days than the supplier lead time plus the
    safety-stock days, a price cut would only sell out faster. Then the price is held, or nudged up by
    at most 3% (within the band) when the cheapest competitor is not below the current price.
    Prices are whole rupees, ending in 9 when charm pricing is on."""
    from ..models import CompetitorPrice
    from . import replenishment, unit_economics as ue

    rows = db.scalars(select(CompetitorPrice).where(CompetitorPrice.business_id == p.business_id,
                                                    CompetitorPrice.sku == p.sku)).all()
    competitors = [{"channel": r.channel, "price": r.price} for r in rows]
    channels = ue.selling_channels(db, p)
    floor = ue.net_margin_floor_price(p, channels, m.min_net_margin_pct)
    band_low = round(p.price * (1 - m.max_price_change_pct / 100))
    band_high = round(p.price * (1 + m.max_price_change_pct / 100))
    lower = max(band_low, floor or 0)

    plan = replenishment.plan_product(db, p, m)
    on_hand_cover = replenishment.cover_days(p.stock, replenishment.intelligence.forecast(db, p)["predictedDaily"])
    daily = plan["forecastDaily"] or 0
    safety_days = round(plan["safetyStock"] / daily, 1) if daily else 0.0
    needed = plan["leadTimeDays"] + safety_days
    scarce = on_hand_cover is not None and on_hand_cover < needed
    inventory = {"coverDays": on_hand_cover, "leadTimeDays": plan["leadTimeDays"], "safetyDays": safety_days,
                 "neededDays": round(needed, 1), "scarce": scarce}

    def margins(price: int) -> dict:
        w = ue.worst(p, price, channels)
        return {"netPct": round(w.margin_pct, 1), "worstChannel": w.channel, "grossPct": gross_margin_pct(price, p.cost)}

    base = {"competitors": competitors, "marginFloor": floor, "minNetMarginPct": m.min_net_margin_pct, "inventory": inventory,
            "band": {"low": band_low, "high": band_high, "pct": m.max_price_change_pct}, "charmPricing": m.charm_pricing,
            "marginNowPct": margins(p.price)["netPct"], "netByChannel": [e.out() for e in ue.by_channel(p, p.price, channels)]}
    if not competitors:
        return {**base, "suggestedPrice": None, "lowestCompetitor": None, "limitedBy": None,
                "reason": "No competitor prices on file for this product."}
    lowest = min(c["price"] for c in competitors)
    target = lowest * 1.02  # ~2% above the cheapest channel
    limited_by = None
    if scarce:
        if lowest >= p.price:
            up = min(SCARCE_INCREASE_PCT, m.max_price_change_pct)
            suggested = ue.whole_rupees(p.price * (1 + up / 100), charm=m.charm_pricing, at_least=p.price, at_most=band_high)
            if suggested <= p.price:
                suggested = p.price
            reason = (f"Stock covers {on_hand_cover} days, less than the {needed:g} days until a reorder arrives "
                      f"(lead time {plan['leadTimeDays']} + {safety_days:g} safety days). No price cut; a small increase is within your band "
                      f"because the cheapest competitor is {inr(lowest)}.")
        else:
            suggested = p.price
            reason = (f"Stock covers {on_hand_cover} days, less than the {needed:g} days until a reorder arrives "
                      f"(lead time {plan['leadTimeDays']} + {safety_days:g} safety days). Holding the price instead of matching "
                      f"the cheapest competitor at {inr(lowest)}.")
        limited_by = "inventory"
    else:
        suggested = ue.whole_rupees(min(max(target, lower), band_high), charm=m.charm_pricing, at_least=lower, at_most=band_high)
        if floor and suggested < floor:
            suggested = ue.whole_rupees(floor, charm=m.charm_pricing, at_least=floor)
            limited_by = "net margin floor"
        elif target < lower:
            limited_by = "net margin floor" if floor and floor >= band_low else "repricing limit"
        elif target > band_high:
            limited_by = "repricing limit"
        reason = f"Cheapest competitor is {inr(lowest)}; aiming about 2% above it"
        if limited_by:
            reason += f", limited by your {limited_by}"
        reason += "."
    at = margins(suggested)
    return {**base, "lowestCompetitor": lowest, "suggestedPrice": suggested, "limitedBy": limited_by, "reason": reason,
            "marginAtSuggestedPct": at["netPct"], "grossMarginAtSuggestedPct": at["grossPct"], "worstChannel": at["worstChannel"],
            "netByChannelAtSuggested": [e.out() for e in ue.by_channel(p, suggested, channels)]}
