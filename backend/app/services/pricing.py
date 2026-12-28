"""Repricing: the only way a selling price changes, for the catalogue or for one channel.

Each request is checked against the seller's mandate:
  * net margin at the new price >= min_net_margin_pct on every channel that
    sells at that price (just the one channel for a channel price; after GST, commission, fixed fee, shipping, packaging and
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
from ..integrations import marketplaces as mk
from ..models import Mandate, MarketplaceListing, PriceChange, Product, utcnow
from ..security import new_id
from . import push_queue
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


def evaluate(p: Product, new_price: int, m: Mandate, source: str, channels: Optional[list] = None,
             old_price: Optional[int] = None) -> Evaluation:
    from . import unit_economics as ue
    old = p.price if old_price is None else old_price
    pct = round((new_price - old) / old * 100, 1) if old else 100.0
    w = ue.worst(p, new_price, channels or list(mk.CHANNELS.values()))
    margin = round(w.margin_pct, 1)
    band = m.max_discount_pct if source == "festival" else m.max_price_change_pct
    discount = max(0.0, -pct)
    return Evaluation(
        old_price=old, new_price=new_price, pct_change=pct, margin_pct=margin,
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


def get_listing(db: Session, p: Product, channel: str) -> MarketplaceListing:
    l = db.scalar(select(MarketplaceListing).where(MarketplaceListing.business_id == p.business_id, MarketplaceListing.sku == p.sku,
                                                   MarketplaceListing.channel == channel))
    if not l:
        ch = mk.get(channel)
        raise ApiError(422, "not_listed", f"{p.name} isn't listed on {ch.name if ch else channel}. List it first.", field="channel")
    return l


def channel_name(channel: Optional[str]) -> Optional[str]:
    ch = mk.get(channel) if channel else None
    return ch.name if ch else channel


def _monthly_impact(db: Session, p: Product, change: int, channel: Optional[str]) -> int:
    """Revenue change over the next 30 days at the forecast sales, for the units sold at the price that is changing."""
    from . import forecasting, metrics
    own = {l.channel for l in db.scalars(select(MarketplaceListing).where(
        MarketplaceListing.business_id == p.business_id, MarketplaceListing.sku == p.sku, MarketplaceListing.price.is_not(None))).all()}
    sold = {c["channel"]: c["units"] for c in metrics.by_channel(db, p.business_id, metrics.window(30), skus=[p.sku])}
    total = sum(sold.values())
    affected = sold.get(channel, 0) if channel else sum(u for c, u in sold.items() if c not in own)
    share = affected / total if total else 1.0
    expected = forecasting.forecast(forecasting.context(db, p.business_id), p, test=False)["demand30"]
    return round(change * expected * share)


def _validate_price(new_price: int, p: Product) -> None:
    if new_price <= 0:
        raise ApiError(422, "invalid_price", "Enter a price greater than zero.", field="newPrice")
    if new_price > p.price * 10 and new_price > 10_000_000_00:
        raise ApiError(422, "invalid_price", "That price is unrealistically high.", field="newPrice")


def apply(db: Session, p: Product, ev: Evaluation, m: Mandate, *, reason: str, source: str, actor: str,
          user_id: Optional[int], override: bool, ref: Optional[str] = None, listing: Optional[MarketplaceListing] = None,
          follow_catalogue: bool = False, manual: bool = False) -> PriceChange:
    # Compare-and-set on the price we evaluated, so two concurrent changes can't
    # both be computed from the same old price.
    if listing is None:
        res = db.execute(update(Product).where(Product.id == p.id, Product.price == ev.old_price).values(price=ev.new_price))
    else:
        same = MarketplaceListing.price.is_(None) if listing.price is None else MarketplaceListing.price == listing.price
        res = db.execute(update(MarketplaceListing).where(MarketplaceListing.id == listing.id, same)
                         .values(price=None if follow_catalogue else ev.new_price, updated_at=utcnow()))
    if res.rowcount != 1:
        raise ApiError(409, "price_changed", "The price changed while this request was processing. Review it and try again.")
    db.refresh(p if listing is None else listing)
    if listing is not None and not follow_catalogue and (manual or p.channel_pricing == "single"):
        p.channel_pricing, p.target_net_margin_pct = "custom", None
    channel = listing.channel if listing is not None else None
    where = f" on {channel_name(channel)}" if channel else ""
    pc = PriceChange(id=new_id("PRC"), business_id=p.business_id, sku=p.sku, product_name=p.name, old_price=ev.old_price,
                     new_price=ev.new_price, pct_change=ev.pct_change, margin_pct=ev.margin_pct, reason=reason[:300],
                     source=source, actor=actor[:80], user_id=user_id, seller_override=override, safeguards=ev.safeguards(m), ref=ref,
                     channel=channel)
    db.add(pc)
    push_queue.changed(db, p.business_id, p.sku, "price", channel)
    log_activity(db, p.business_id, agent=actor[:80],
                 action=f"Repriced {p.name}{where}: {inr(ev.old_price)} → {inr(ev.new_price)} ({ev.pct_change:+g}%)",
                 product=p.name, status="warning" if override else "success",
                 detail=f"{reason} · net margin {ev.margin_pct}% on {ev.worst_channel.title()}" + (" · approved by seller outside mandate limits" if override else ""),
                 ref=pc.id)
    return pc


def change_price(db: Session, business_id: int, sku: str, new_price: int, *, reason: str, source: str, actor: str,
                 user_id: Optional[int], approved: bool = False, expected_price: Optional[int] = None,
                 ref: Optional[str] = None, channel: Optional[str] = None, follow_catalogue: bool = False,
                 manual: bool = False) -> PriceChange:
    """Change the catalogue price, or with ``channel`` that one listing's price. ``follow_catalogue`` drops the
    channel's own price, so it sells at the catalogue price again. ``manual``: the seller typed this channel's price,
    so the product stops aiming at an equal margin."""
    if source not in SOURCES:
        raise ApiError(422, "invalid_source", "Unknown price change source.", field="source")
    p = get_product(db, business_id, sku)
    listing = get_listing(db, p, channel) if channel else None
    old_price = (listing.price or p.price) if listing is not None else p.price
    if follow_catalogue and approved and new_price != p.price:
        raise ApiError(409, "price_changed", f"The catalogue price of {p.name} is now {inr(p.price)}, not {inr(new_price)}. Review the change again.",
                       details={"currentPrice": old_price})
    if follow_catalogue:
        new_price = p.price
    where = f" on {channel_name(channel)}" if channel else ""
    _validate_price(new_price, p)
    if expected_price is not None and expected_price != old_price:
        raise ApiError(409, "price_changed", f"{p.name} is now {inr(old_price)}{where}, not {inr(expected_price)}. Review the change again.",
                       details={"currentPrice": old_price})
    if new_price == old_price:
        raise ApiError(422, "no_change", f"{p.name} is already {inr(old_price)}{where}.", field="newPrice")
    if listing is not None and listing.mrp and new_price > listing.mrp:
        raise ApiError(422, "above_mrp", f"{inr(new_price)} is above the {inr(listing.mrp)} MRP{where}. Raise the MRP first.", field="newPrice")
    m = get_mandate(db, business_id)
    if source == "agent" and m.agents_paused:
        raise ApiError(403, "agents_paused", "All agents are paused. Resume EcomMind before agents change prices.")
    from . import unit_economics as ue
    sells_on = [ue.product_channels(db, p)[channel]] if channel else ue.selling_channels(db, p)
    ev = evaluate(p, new_price, m, source, sells_on, old_price)
    if ev.violations and not approved:
        raise ApiError(409, "needs_approval", f"{p.name}{where}: {_explain(ev, m)}. This change needs your approval.",
                       details={"sku": p.sku, "productName": p.name, "oldPrice": old_price, "newPrice": new_price,
                                "channel": channel, "followCatalogue": follow_catalogue,
                                "violations": ev.violations, "safeguards": ev.safeguards(m),
                                "monthlyImpact": _monthly_impact(db, p, new_price - old_price, channel)})
    return apply(db, p, ev, m, reason=reason, source=source, actor=actor, user_id=user_id,
                 override=bool(ev.violations), ref=ref, listing=listing, follow_catalogue=follow_catalogue,
                 manual=manual)


def out(pc: PriceChange) -> dict:
    return {"id": pc.id, "sku": pc.sku, "productName": pc.product_name, "oldPrice": pc.old_price, "newPrice": pc.new_price,
            "pctChange": pc.pct_change, "marginPct": pc.margin_pct, "reason": pc.reason, "source": pc.source,
            "actor": pc.actor, "sellerOverride": pc.seller_override, "safeguards": pc.safeguards, "ref": pc.ref,
            "channel": pc.channel, "channelName": channel_name(pc.channel),
            "createdAt": pc.created_at.isoformat()}


def price_key(sku: str, new_price: int, channel: Optional[str] = None) -> str:
    """Identifies one proposed price, so the same proposal isn't queued twice."""
    return f"price:{sku}:{f'{channel}:' if channel else ''}{new_price}"


def request_change(db: Session, business_id: int, sku: str, new_price: int, *, reason: str, source: str, actor: str,
                   user_id: Optional[int], expected_price: Optional[int] = None, channel: Optional[str] = None,
                   follow_catalogue: bool = False, manual: bool = False):
    """Apply the change if the mandate allows it; otherwise put it in the approval queue.

    Returns ("applied", PriceChange) or ("queued", Approval)."""
    from . import approvals
    try:
        return "applied", change_price(db, business_id, sku, new_price, reason=reason, source=source, actor=actor,
                                       user_id=user_id, expected_price=expected_price, channel=channel,
                                       follow_catalogue=follow_catalogue, manual=manual)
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
            title=f"Reprice {d['productName']}{f' on {channel_name(channel)}' if channel else ''}: {inr(d['oldPrice'])} → {inr(d['newPrice'])} ({pct:+g}%)",
            description=f"{reason} · {e.message}", reasons=d["violations"], financial_impact=d["monthlyImpact"],
            payload={"sku": d["sku"], "newPrice": d["newPrice"], "expectedPrice": d["oldPrice"], "reason": reason,
                     "source": source, "safeguards": d["safeguards"], "channel": channel, "followCatalogue": follow_catalogue, "manual": manual},
            dedupe_key=price_key(d["sku"], d["newPrice"], channel))
        return "queued", a


# --------------------------------------------------------------------------- suggestions

SCARCE_INCREASE_PCT = 3.0  # the most the agent nudges a price up when stock is short


def _settle(p: Product, price: int, channels: list, ok: list, *, low: int, high: int, charm: bool) -> int:
    """Re-check a rounded price against the commission limits, staying within [low, high].

    Just above a channel's zero-commission limit a unit can earn less than just below it, or miss the margin floor
    altogether. So the price drops to the limit when that earns more per unit, and otherwise moves up to the next price
    that keeps the floor. When nothing in the range keeps the floor, the price is returned as it is."""
    from . import unit_economics as ue

    def earns(x: int) -> float:
        return sum(e.net for e in ue.by_channel(p, x, channels))

    limits = {c.zero_commission_upto for c in channels if c.zero_commission_upto is not None and c.zero_commission_upto < price}
    below = {ue.whole_rupees(x, charm=charm, at_most=x) for x in limits} | {ue.whole_rupees(x, charm=False, at_most=x) for x in limits}
    options = [x for x in below if low <= x <= high and ue.within(x, ok)]
    fits = ue.within(price, ok)
    best = max(options, key=lambda x: (earns(x), charm and x // 100 % 10 == 9), default=None)
    if best is not None and (not fits or earns(best) > earns(price)):
        return best
    if not fits:
        above = ue.price_in([(max(lo, price), hi) for lo, hi in ok if hi is None or hi >= price], charm=charm)
        if above is not None and above <= high:
            return above
    return price


def suggest_price(db: Session, p: Product, m: Mandate, plan: Optional[dict] = None) -> dict:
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
    ok = ue.shared_ranges(p, channels, m.min_net_margin_pct)  # prices that keep the margin floor on every channel
    floor = ok[0][0] if ok else None
    band_low = round(p.price * (1 - m.max_price_change_pct / 100))
    band_high = round(p.price * (1 + m.max_price_change_pct / 100))
    lower = max(band_low, floor or 0)

    plan = plan or replenishment.plan_product(db, p, m)
    on_hand_cover = plan["onHandCoverDays"]
    daily = plan["forecastDaily"] or 0
    safety_days = round(plan["safetyStock"] / daily, 1) if daily else 0.0
    needed = plan["leadTimeDays"] + safety_days
    scarce = on_hand_cover is not None and on_hand_cover < needed
    inventory = {"coverDays": on_hand_cover, "leadTimeDays": plan["leadTimeDays"], "safetyDays": safety_days,
                 "neededDays": round(needed, 1), "scarce": scarce}

    names = {c.id: c.name for c in channels}

    def margins(price: int) -> dict:
        w = ue.worst(p, price, channels)
        return {"netPct": round(w.margin_pct, 1), "worstChannel": w.channel, "worstChannelName": names[w.channel], "grossPct": gross_margin_pct(price, p.cost)}

    now = margins(p.price)
    base = {"competitors": competitors, "marginFloor": floor, "minNetMarginPct": m.min_net_margin_pct, "inventory": inventory,
            "band": {"low": band_low, "high": band_high, "pct": m.max_price_change_pct}, "charmPricing": m.charm_pricing,
            "marginNowPct": now["netPct"], "worstChannelNow": now["worstChannelName"], "netByChannel": [e.out() for e in ue.by_channel(p, p.price, channels)]}
    if not competitors:
        return {**base, "suggestedPrice": None, "lowestCompetitor": None, "limitedBy": None,
                "reason": "No competitor prices on file for this product."}
    lowest = min(c["price"] for c in competitors)
    target = lowest * 1.02  # ~2% above the cheapest channel
    limited_by = None
    if scarce:
        short = (f"Stock on hand covers {on_hand_cover} days, less than the {needed:g} days until a reorder arrives "
                 f"(lead time {plan['leadTimeDays']} + {safety_days:g} safety days). ")
        if lowest >= p.price:
            up = min(SCARCE_INCREASE_PCT, m.max_price_change_pct)
            suggested = ue.whole_rupees(p.price * (1 + up / 100), charm=m.charm_pricing, at_least=p.price, at_most=band_high)
            if suggested <= p.price:
                suggested = p.price
            reason = short + (f"No price cut; a small increase is within your band because the cheapest competitor is {inr(lowest)}."
                              if suggested > p.price else f"Keeping the price: a small increase doesn't fit your pricing settings. The cheapest competitor is {inr(lowest)}.")
        else:
            suggested = p.price
            reason = short + f"Holding the price instead of matching the cheapest competitor at {inr(lowest)}."
        limited_by = "inventory"
    else:
        suggested = ue.whole_rupees(min(max(target, lower), band_high), charm=m.charm_pricing, at_least=lower, at_most=band_high)
        if floor and suggested < floor:
            suggested = ue.price_in(ok, charm=m.charm_pricing)
            limited_by = "net margin floor"
        elif target < lower:
            limited_by = "net margin floor" if floor and floor >= band_low else "repricing limit"
        elif target > band_high:
            limited_by = "repricing limit"
        reason = f"Cheapest competitor is {inr(lowest)}; aiming about 2% above it"
        if limited_by:
            reason += f", limited by your {limited_by}"
        reason += "."
    if suggested != p.price or not scarce:  # when stock is short the price is held, never cut
        settled = _settle(p, suggested, channels, ok, low=p.price if scarce else band_low, high=band_high, charm=m.charm_pricing)
        if settled < suggested:
            limited_by = "zero-commission limit"
            reason += f" {inr(settled)} is within a zero-commission limit, so it keeps a better margin than {inr(suggested)}."
        elif settled > suggested:
            limited_by = "net margin floor"
            reason += f" {inr(suggested)} would miss your net margin floor after commission, so it moves up to {inr(settled)}."
        suggested = settled
    at = margins(suggested)
    return {**base, "lowestCompetitor": lowest, "suggestedPrice": suggested, "limitedBy": limited_by, "reason": reason,
            "marginAtSuggestedPct": at["netPct"], "grossMarginAtSuggestedPct": at["grossPct"], "worstChannel": at["worstChannel"], "worstChannelAtSuggested": at["worstChannelName"],
            "netByChannelAtSuggested": [e.out() for e in ue.by_channel(p, suggested, channels)]}
