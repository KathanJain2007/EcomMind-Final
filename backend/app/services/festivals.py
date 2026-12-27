"""Festival calendar: a per-year table of dated events.

The network calendar below is copied into each seller's own ``festival_events``
rows the first time they open the calendar (and new years are added as they're
published here). Sellers can then correct dates and demand multipliers; their
edits are never overwritten.

``confirmed`` is True only for fixed dates and dates published in a calendar.
Marketplace sale windows and moon-dependent dates are estimates until the seller
confirms them.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Iterable, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import FestivalEvent, Product
from .metrics import ist_today

ALL_INDIA = ["All India"]
MARKETPLACE_NOTE = "Estimated from previous years' marketplace sale windows; confirm the dates in your seller dashboard."
PANCHANG = "Hindu calendar (Drik Panchang)"


@dataclass(frozen=True)
class Seed:
    key: str
    name: str
    kind: str  # festival | sale | season | occasion
    start: str
    end: str
    regions: list
    categories: list  # empty = every category
    multiplier: float
    source: str
    confirmed: bool


CALENDAR: list[Seed] = [
    # ---- 2026 (from the festive season on: past events let the forecast tell a festival peak from normal demand)
    Seed("big-festive-sales-2026", "Big Billion Days & Great Indian Festival", "sale", "2026-10-03", "2026-10-12", ALL_INDIA, [], 1.9,
         MARKETPLACE_NOTE, False),
    Seed("sharad-navratri-2026", "Sharad Navratri & Durga Puja", "festival", "2026-10-11", "2026-10-19",
         ["Gujarat", "West Bengal", "North India", "Maharashtra"], ["Home & Kitchen", "Fitness", "Accessories"], 1.35,
         f"{PANCHANG}: Sharad Navratri starts 11 Oct 2026.", True),
    Seed("dussehra-2026", "Dussehra", "festival", "2026-10-20", "2026-10-20", ALL_INDIA, [], 1.3,
         f"{PANCHANG}: Vijayadashami on 20 Oct 2026.", True),
    Seed("diwali-2026", "Diwali (Dhanteras to Lakshmi Puja)", "festival", "2026-10-25", "2026-11-08", ALL_INDIA,
         ["Electronics", "Home & Kitchen", "Accessories"], 2.0, f"{PANCHANG}: Lakshmi Puja on 8 Nov 2026.", True),
    Seed("wedding-season-2026-winter", "Wedding season (winter)", "season", "2026-11-20", "2026-12-14", ALL_INDIA,
         ["Home & Kitchen", "Electronics", "Accessories"], 1.2, "Typical muhurat window; exact dates vary by region and panchang.", False),
    Seed("christmas-2026", "Christmas & year-end sales", "sale", "2026-12-20", "2026-12-31", ALL_INDIA,
         ["Electronics", "Home & Kitchen", "Accessories"], 1.3, "Christmas is 25 Dec; the sale window is estimated.", False),
    # ---- 2027
    Seed("lohri-sankranti-pongal-2027", "Lohri, Makar Sankranti & Pongal", "festival", "2027-01-13", "2027-01-15",
         ["Punjab", "Gujarat", "Maharashtra", "Tamil Nadu", "Karnataka", "Andhra Pradesh"], ["Home & Kitchen", "Accessories"], 1.15,
         f"{PANCHANG}: Makara Sankranti and Thai Pongal on 15 Jan 2027; some calendars list Sankranti on 14 Jan.", False),
    Seed("republic-day-sale-2027", "Republic Day sales", "sale", "2027-01-13", "2027-01-19", ALL_INDIA, [], 1.4, MARKETPLACE_NOTE, False),
    Seed("wedding-season-2027-spring", "Wedding season (spring)", "season", "2027-01-20", "2027-03-05", ALL_INDIA,
         ["Home & Kitchen", "Electronics", "Accessories"], 1.15, "Typical muhurat window; exact dates vary by region and panchang.", False),
    Seed("valentines-day-2027", "Valentine's Day", "occasion", "2027-02-07", "2027-02-14", ALL_INDIA,
         ["Accessories", "Electronics"], 1.2, "Fixed date: 14 February.", True),
    Seed("eid-ul-fitr-2027", "Eid-ul-Fitr", "festival", "2027-03-03", "2027-03-10", ALL_INDIA,
         ["Home & Kitchen", "Accessories"], 1.2, "Expected 10 Mar 2027, subject to moon sighting.", False),
    Seed("holi-2027", "Holi", "festival", "2027-03-15", "2027-03-22", ["North India", "West India", "East India"],
         ["Accessories", "Home & Kitchen"], 1.25, f"{PANCHANG}: Holi (Rangwali) on 22 Mar 2027.", True),
    Seed("prime-day-2027", "Amazon Prime Day", "sale", "2027-07-10", "2027-07-12", ALL_INDIA,
         ["Electronics", "Home & Kitchen", "Accessories"], 1.5, MARKETPLACE_NOTE, False),
    Seed("independence-day-sale-2027", "Independence Day sales", "sale", "2027-08-05", "2027-08-10", ALL_INDIA, [], 1.35,
         MARKETPLACE_NOTE, False),
    Seed("raksha-bandhan-2027", "Raksha Bandhan", "festival", "2027-08-10", "2027-08-17", ["North India", "West India"],
         ["Accessories", "Electronics"], 1.3, f"{PANCHANG}: Raksha Bandhan on 17 Aug 2027.", True),
    Seed("big-festive-sales-2027", "Big Billion Days & Great Indian Festival", "sale", "2027-09-24", "2027-10-03", ALL_INDIA, [], 1.9,
         MARKETPLACE_NOTE, False),
    Seed("sharad-navratri-2027", "Sharad Navratri & Durga Puja", "festival", "2027-09-30", "2027-10-08",
         ["Gujarat", "West Bengal", "North India", "Maharashtra"], ["Home & Kitchen", "Fitness", "Accessories"], 1.35,
         f"{PANCHANG}: Sharad Navratri starts 30 Sep 2027.", True),
    Seed("dussehra-2027", "Dussehra", "festival", "2027-10-09", "2027-10-09", ALL_INDIA, [], 1.3,
         f"{PANCHANG}: Vijayadashami on 9 Oct 2027.", True),
    Seed("diwali-2027", "Diwali (Dhanteras to Lakshmi Puja)", "festival", "2027-10-15", "2027-10-29", ALL_INDIA,
         ["Electronics", "Home & Kitchen", "Accessories"], 2.0, f"{PANCHANG}: Lakshmi Puja on 29 Oct 2027.", True),
    Seed("wedding-season-2027-winter", "Wedding season (winter)", "season", "2027-11-10", "2027-12-12", ALL_INDIA,
         ["Home & Kitchen", "Electronics", "Accessories"], 1.2, "Typical muhurat window; exact dates vary by region and panchang.", False),
    Seed("christmas-2027", "Christmas & year-end sales", "sale", "2027-12-18", "2027-12-31", ALL_INDIA,
         ["Electronics", "Home & Kitchen", "Accessories"], 1.3, "Christmas is 25 Dec; the sale window is estimated.", False),
]

KIND_LABEL = {"festival": "Major Festival", "sale": "Mega Sale Event", "season": "Seasonal Promotion", "occasion": "Seasonal Promotion"}


def _d(s: str) -> date:
    return date.fromisoformat(s)


def uplift(events: Iterable[tuple[date, date, Sequence[str], float]], category: str, day: date) -> float:
    """How far above normal the calendar puts demand on one day: the strongest event that covers the category.

    ``events`` are (start, end, categories, demand multiplier). Overlapping events don't multiply each other."""
    return max((m for start, end, cats, m in events if start <= day <= end and (not cats or category in cats)), default=1.0)


def seller_events(db: Session, business_id: int) -> list[tuple[date, date, Sequence[str], float]]:
    """The seller's calendar as ``uplift`` reads it, with their own corrections to dates and multipliers.
    Network events they haven't opened yet count too."""
    rows = db.scalars(select(FestivalEvent).where(FestivalEvent.business_id == business_id)).all()
    have = {e.key for e in rows}
    return ([(e.start_date, e.end_date, e.categories or [], e.demand_multiplier) for e in rows]
            + [s for s in network_events(have)])


def network_events(without: Iterable[str] = ()) -> list[tuple[date, date, Sequence[str], float]]:
    skip = set(without)
    return [(_d(s.start), _d(s.end), s.categories, s.multiplier) for s in CALENDAR if s.key not in skip]


def ensure_calendar(db: Session, business_id: int) -> None:
    """Copy network events this seller doesn't have yet. Never touches events they already have."""
    have = set(db.scalars(select(FestivalEvent.key).where(FestivalEvent.business_id == business_id)).all())
    for s in CALENDAR:
        if s.key in have:
            continue
        db.add(FestivalEvent(business_id=business_id, key=s.key, name=s.name, kind=s.kind, start_date=_d(s.start), end_date=_d(s.end),
                             regions=list(s.regions), categories=list(s.categories), demand_multiplier=s.multiplier,
                             source=s.source, confirmed=s.confirmed))
    db.flush()


def status(e: FestivalEvent, today: date) -> str:
    if e.end_date < today:
        return "Completed"
    if e.start_date <= today:
        return "Active"
    return "Upcoming"


def impact(multiplier: float) -> str:
    return "Extreme" if multiplier >= 1.8 else "High" if multiplier >= 1.3 else "Medium"


def suggested_discount(e: FestivalEvent, max_discount_pct: float) -> int:
    """A starting markdown: deeper for marketplace sales than for seasons. Capped by the mandate."""
    base = {"sale": 15, "festival": 10, "season": 5, "occasion": 8}.get(e.kind, 5)
    return int(min(base, max_discount_pct))


def normal_rates(db: Session, business_id: int, products: list[Product], today: Optional[date] = None) -> dict[str, float]:
    """Forecast sales on a day with no festival, by SKU."""
    from . import forecasting
    ctx = forecasting.context(db, business_id, today)
    return {p.sku: forecasting.forecast(ctx, p, test=False)["normalDaily"] for p in products}


def event_out(e: FestivalEvent, products: list[Product], today: date, max_discount_pct: float, rates: dict[str, float]) -> dict:
    """``rates``: from normal_rates."""
    cats = set(e.categories or [])
    skus = [p for p in products if not p.paused and (not cats or p.category in cats)]
    days = (e.end_date - e.start_date).days + 1
    # Extra units the event needs beyond normal sales: forecast rate on a normal day × (multiplier − 1) × event days.
    buffer = round(sum(rates[p.sku] for p in skus) * max(e.demand_multiplier - 1, 0) * days)
    until = (e.start_date - today).days
    st = status(e, today)
    lead = "Stock up now" if 0 <= until <= 21 else "Plan stock" if until > 21 else "Running now" if st == "Active" else "Ended"
    rec = (f"{lead}: about {buffer:,} extra units across {len(skus)} matching product{'s' if len(skus) != 1 else ''} "
           f"for {days} day{'s' if days != 1 else ''} at {e.demand_multiplier:g}× normal demand." if skus
           else "None of your products match this event's categories.")
    if not e.confirmed:
        rec += " Dates are estimated: confirm them before committing stock."
    return {
        "id": e.key, "dbId": e.id, "name": e.name, "kind": e.kind, "category": KIND_LABEL.get(e.kind, "Seasonal Promotion"),
        "startDate": e.start_date.isoformat(), "endDate": e.end_date.isoformat(), "regions": e.regions or [],
        "categories": e.categories or [], "expectedDemandMultiplier": e.demand_multiplier, "impactRating": impact(e.demand_multiplier),
        "source": e.source, "confirmed": e.confirmed, "dateStatus": "Confirmed" if e.confirmed else "Estimated",
        "editedBySeller": e.edited_by_seller, "status": st, "daysUntil": max(0, until), "durationDays": days,
        "suggestedSkus": [p.sku for p in skus], "suggestedDiscountPct": suggested_discount(e, max_discount_pct),
        "stockBufferNeeded": buffer, "aiRecommendation": rec,
        "description": f"{e.name}: {', '.join(e.regions or ALL_INDIA)}. {('Categories: ' + ', '.join(e.categories)) if e.categories else 'All categories'}.",
        "campaignAppliedAt": e.campaign_applied_at.isoformat() if e.campaign_applied_at else None,
    }


def listing(db: Session, business_id: int, max_discount_pct: float, include_past: bool = False,
            today: Optional[date] = None) -> list[dict]:
    ensure_calendar(db, business_id)
    today = today or ist_today()
    products = db.scalars(select(Product).where(Product.business_id == business_id)).all()
    rows = db.scalars(select(FestivalEvent).where(FestivalEvent.business_id == business_id)
                      .order_by(FestivalEvent.start_date, FestivalEvent.id)).all()
    rates = normal_rates(db, business_id, products, today)
    return [event_out(e, products, today, max_discount_pct, rates) for e in rows if include_past or e.end_date >= today]


def update(db: Session, e: FestivalEvent, *, start: Optional[date], end: Optional[date], multiplier: Optional[float],
           confirmed: Optional[bool], name: Optional[str]) -> None:
    from ..errors import ApiError
    s, en = start or e.start_date, end or e.end_date
    if en < s:
        raise ApiError(422, "invalid_dates", "The end date can't be before the start date.", field="endDate")
    if (en - s).days > 92:
        raise ApiError(422, "invalid_dates", "An event can't run for more than three months.", field="endDate")
    e.start_date, e.end_date = s, en
    if multiplier is not None:
        e.demand_multiplier = multiplier
    if confirmed is not None:
        e.confirmed = confirmed
    if name:
        e.name = name.strip()[:120]
    e.edited_by_seller = True
    e.updated_at = datetime.now(timezone.utc)
