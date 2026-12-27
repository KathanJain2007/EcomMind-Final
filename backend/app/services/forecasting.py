"""Demand forecasting: one model behind every forecast in the app.

  expected units on a day = level × weekday factor × festival factor

* Level: a weighted average of recent demand with weekday and festival effects taken out.
  A day's weight halves every 28 days. A clear rise or fall over the last 12 weeks is carried
  forward, cautiously: weak trends count for little and every trend fades with distance.
* Weekday factor: this product's own pattern, pulled towards the whole store's when it has
  little history.
* Festival factor: 1 + response × (calendar multiplier − 1). The multiplier comes from the
  seller's festival calendar (the festival_events table). The response starts at 1 and moves
  towards what this product really did during past events.
* Range: P10, P50 and P90 of a day come from how far past days landed from the model. Totals over
  several days also allow for error in the level and trend and for demand drifting.
* New products: with under 28 days on sale the level leans on the product's stated daily
  sales, or on the average of products in its category when none is stated.

Accuracy is measured, not assumed: the model is fitted on everything up to 14 days ago,
predicts the last 14 days and is compared with what sold.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import mean, pstdev
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Product, SalesDaily
from . import festivals
from .metrics import ist_today

HISTORY_DAYS = 180
HORIZON = 60
TEST_DAYS = 14
MIN_TRAIN_DAYS = 28  # a backtest needs at least this much history before the test days
NEW_DAYS = 28
HALF_LIFE = 28
WEEKDAY_PULL = 4  # weeks of the store's pattern mixed into a product's own weekday factors
RESPONSE_PULL = 1.5  # strength of "responds as the calendar says" against what past events show
DAMPING = 0.97  # how fast a trend fades with distance: over 30 days it adds about 19 days' worth
MAX_TREND = 0.01  # of the level, per day
TREND_DOUBT = 2  # how clear a trend must be before it counts in full
DRIFT = 0.02  # demand wanders by about this share of itself a day, on top of what the model sees
LEVEL_AGE = 20  # days the trend carries the average forward to today, roughly
PRIOR_DAYS = 7  # days of the stated or category rate mixed into a new product's level
MIN_CV = 0.25
Z90 = 1.2816  # P10 and P90 of a normal distribution

METHOD = ("Recent demand level and trend × weekday pattern × festival calendar. The festival effect starts from your calendar and adjusts to how "
          "this product sold during past events. The range is built to hold about 8 times in 10. Accuracy = 1 − the average daily miss when the last 14 days "
          "are predicted from the days before them.")


@dataclass
class Fit:
    level: float
    weekday: dict[int, float]
    response: float
    low: float  # P10, P50 and P90 of actual ÷ expected
    mid: float
    high: float
    cv: float  # spread of actual ÷ expected
    sigma: float  # units a day, from the most recent 28 days
    effective_days: float

    slope: float = 0.0  # units a day gained or lost per day, already pulled towards none
    slope_se: float = 0.0
    end: Optional[date] = None  # the day after the last one fitted

    def ahead(self, day: date) -> float:
        """Days of trend to apply by then: each further day counts a little less, so growth levels off."""
        h = (day - self.end).days + 1 if self.end else 0
        return DAMPING * (1 - DAMPING ** h) / (1 - DAMPING) if h > 0 else 0.0

    def expect(self, day: date, up: float) -> float:
        return max(0.0, self.level + self.slope * self.ahead(day)) * self.weekday[day.weekday()] * (1 + self.response * (up - 1))


@dataclass
class Context:
    """One seller's sales history and calendar, loaded once and shared by all of their products."""
    today: date
    events: list
    history: dict[str, dict[date, int]]
    category: dict[str, str]
    weekday: dict[int, float] = field(default_factory=dict)

    def series(self, sku: str) -> list[tuple[date, int]]:
        """Units per full day from the product's first sale to yesterday (today is still in progress)."""
        sales = self.history.get(sku, {})
        first = min((d for d, u in sales.items() if u > 0), default=None)
        if first is None:
            return []
        return [(first + timedelta(days=i), sales.get(first + timedelta(days=i), 0)) for i in range((self.today - first).days)]

    def uplift(self, category: str, day: date) -> float:
        return festivals.uplift(self.events, category, day)

    def category_rate(self, p: Product) -> Optional[float]:
        """Average daily units of the category's other products over the last 28 days."""
        since = self.today - timedelta(days=28)
        rates = [sum(u for d, u in s.items() if since <= d < self.today) / 28
                 for sku, s in self.history.items() if sku != p.sku and self.category.get(sku) == p.category]
        rates = [r for r in rates if r > 0]
        return mean(rates) if rates else None


def context(db: Session, business_id: int, today: Optional[date] = None) -> Context:
    today = today or ist_today()
    rows = db.execute(select(SalesDaily.sku, SalesDaily.day, SalesDaily.units).where(
        SalesDaily.business_id == business_id, SalesDaily.day >= today - timedelta(days=HISTORY_DAYS), SalesDaily.day < today)).all()
    history: dict[str, dict[date, int]] = defaultdict(dict)
    for sku, day, units in rows:
        history[sku][day] = int(units)
    ctx = Context(today, festivals.seller_events(db, business_id), history,
                  dict(db.execute(select(Product.sku, Product.category).where(Product.business_id == business_id)).all()))
    ctx.weekday = store_weekdays(ctx)
    return ctx


def store_weekdays(ctx: Context) -> dict[int, float]:
    """The store's weekday pattern: every product's sales, each scaled to its own average, festival days left out."""
    acc: dict[int, list[float]] = defaultdict(list)
    for sku in ctx.history:
        days = [(d, u) for d, u in ctx.series(sku) if ctx.uplift(ctx.category.get(sku, ""), d) == 1.0]
        avg = mean(u for _, u in days) if len(days) >= 14 else 0
        if avg:
            for d, u in days:
                acc[d.weekday()].append(u / avg)
    raw = {i: (sum(acc[i]) + WEEKDAY_PULL) / (len(acc[i]) + WEEKDAY_PULL) for i in range(7)}
    m = mean(raw.values())
    return {i: v / m for i, v in raw.items()}


def _quantile(values: list[float], q: float) -> float:
    s = sorted(values)
    pos = (len(s) - 1) * q
    lo = int(pos)
    return s[lo] + (s[min(lo + 1, len(s) - 1)] - s[lo]) * (pos - lo)


def _trend(base: list[float], level: float) -> tuple[float, float]:
    """(change in units a day per day, its uncertainty) from the last 84 days, pulled towards no change unless the data is clear."""
    y = base[-84:]
    n = len(y)
    mx, my = (n - 1) / 2, mean(y)
    sxx = sum((i - mx) ** 2 for i in range(n))
    b = sum((i - mx) * (v - my) for i, v in enumerate(y)) / sxx
    left = sum((v - my - b * (i - mx)) ** 2 for i, v in enumerate(y))
    se = math.sqrt(left / max(n - 2, 1) / sxx)
    b *= b * b / (b * b + TREND_DOUBT * se * se) if b else 0.0
    cap = MAX_TREND * level
    return max(-cap, min(cap, b)), se


def fit(series: list[tuple[date, int]], ups: list[float], store: dict[int, float], prior: Optional[float] = None) -> Fit:
    """Fit level, weekday pattern, festival response and spread. ``ups`` are the calendar multipliers for the same days."""
    n = len(series)
    if not n or not any(u for _, u in series):
        level = prior or 0.0
        cv = max(MIN_CV, 1 / math.sqrt(level)) if level else MIN_CV
        return Fit(level, dict(store), 1.0, max(0.0, 1 - Z90 * cv), 1.0, 1 + Z90 * cv, cv, max(level * cv, math.sqrt(level)), PRIOR_DAYS)
    weekday, response = dict(store), 1.0
    smooth: list[float] = []
    for _ in range(4):
        base = [u / (weekday[d.weekday()] * (1 + response * (up - 1))) for (d, u), up in zip(series, ups)]
        prefix = [0.0]
        for b in base:
            prefix.append(prefix[-1] + b)
        smooth = [(prefix[min(n, i + 15)] - prefix[max(0, i - 14)]) / (min(n, i + 15) - max(0, i - 14)) for i in range(n)]
        num: dict[int, float] = defaultdict(float)
        den: dict[int, float] = defaultdict(float)
        for (d, u), up, lv in zip(series, ups, smooth):
            num[d.weekday()] += u
            den[d.weekday()] += lv * (1 + response * (up - 1))
        typical = mean(smooth) or 1e-9
        raw = {i: (num[i] + WEEKDAY_PULL * typical * store[i]) / (den[i] + WEEKDAY_PULL * typical) for i in range(7)}
        m = mean(raw.values())
        weekday = {i: v / m for i, v in raw.items()}
        if any(up != 1.0 for up in ups):
            # Compare event days with the normal days around them, not with a level the event itself pushed up.
            normal = [u / weekday[d.weekday()] for (d, u), up in zip(series, ups) if up == 1.0]
            top = bottom = 0.0
            for i, ((d, u), up) in enumerate(zip(series, ups)):
                if up == 1.0 or len(normal) < 7:
                    continue
                near = [series[j][1] / weekday[series[j][0].weekday()] for j in range(max(0, i - 21), min(n, i + 22)) if ups[j] == 1.0]
                ref = mean(near) if len(near) >= 5 else mean(normal)
                if ref > 0:
                    top += (u / (ref * weekday[d.weekday()]) - 1) * (up - 1)
                    bottom += (up - 1) ** 2
            response = min(1.6, max(0.0, (top + RESPONSE_PULL) / (bottom + RESPONSE_PULL)))
    base = [u / (weekday[d.weekday()] * (1 + response * (up - 1))) for (d, u), up in zip(series, ups)]
    weights = [0.5 ** ((n - 1 - i) / HALF_LIFE) for i in range(n)]
    total = sum(weights)
    level = sum(w * b for w, b in zip(weights, base)) / total
    slope, slope_se = _trend(base, level) if n >= NEW_DAYS else (0.0, 0.0)
    # The average looks back; the trend moves it to today.
    level += slope * sum(w * (n - 1 - i) for i, w in enumerate(weights)) / total
    if n < NEW_DAYS and prior:
        level = (level * n + prior * PRIOR_DAYS) / (n + PRIOR_DAYS)
    # Each day is compared with the days around it, not with an average it is part of: that would hide some of the spread.
    around = []
    for i, b in enumerate(base):
        width = min(n, i + 15) - max(0, i - 14)
        around.append((smooth[i] * width - b) / (width - 1) if width > 1 else 0.0)
    ratios = [b / a for b, a in zip(base[-84:], around[-84:]) if a > 0]
    cv = pstdev(ratios) if len(ratios) >= 7 else max(MIN_CV, 1 / math.sqrt(max(level, 1)))
    if len(ratios) >= NEW_DAYS:
        low, mid, high = (_quantile(ratios, q) for q in (0.1, 0.5, 0.9))
        widen = math.sqrt(1 + 7 / 28 + 1 / 14)  # the weekday factors and the level are estimates too
        low, high = max(0.0, mid - (mid - low) * widen), mid + (high - mid) * widen
    else:  # too few days for quantiles of their own
        cv = max(cv, MIN_CV)
        low, mid, high = max(0.0, 1 - Z90 * cv), 1.0, 1 + Z90 * cv
    recent = ratios[-28:]
    sigma = pstdev(recent) * level if len(recent) >= 7 else math.sqrt(max(level, 0.0))
    return Fit(level, weekday, response, low, mid, high, cv, sigma, total ** 2 / sum(w * w for w in weights),
               slope, slope_se, series[-1][0] + timedelta(days=1))


def _span(f: Fit, days: list[date], means: list[float]) -> dict:
    """P10 / P50 / P90 of the total over several days: day-to-day noise, uncertainty about the level and the trend, and drift."""
    total = sum(means)
    spread = math.sqrt(sum((m * f.cv) ** 2 for m in means) + (total * f.cv / math.sqrt(max(f.effective_days, 1))) ** 2
                       + (f.slope_se * sum(f.ahead(d) + LEVEL_AGE for d in days)) ** 2
                       + (total * DRIFT) ** 2 * (LEVEL_AGE + len(days) / 3))
    return {"p10": max(0, round(total - Z90 * spread)), "p50": round(total), "p90": round(total + Z90 * spread)}


def festival_factor(ctx: Context, p: Product, start: date, end: date) -> float:
    """How much the calendar lifted this product's demand on average over some days (1 = not at all)."""
    series = ctx.series(p.sku)
    f = fit(series, [ctx.uplift(p.category, d) for d, _ in series], ctx.weekday)
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    return mean(1 + f.response * (ctx.uplift(p.category, d) - 1) for d in days)


def backtest(ctx: Context, sku: str, category: str) -> Optional[dict]:
    """Predict the last 14 days from the days before them. None when there isn't enough history."""
    series = ctx.series(sku)
    if len(series) < MIN_TRAIN_DAYS + TEST_DAYS:
        return None
    ups = [ctx.uplift(category, d) for d, _ in series]
    f = fit(series[:-TEST_DAYS], ups[:-TEST_DAYS], ctx.weekday)
    test = list(zip(series[-TEST_DAYS:], ups[-TEST_DAYS:]))
    expected = [f.expect(d, up) for (d, _), up in test]
    errors = [abs(u - e) / u for ((_, u), _), e in zip(test, expected) if u > 0]
    if not errors:
        return None
    sold, said = sum(u for (_, u), _ in test), sum(expected)
    return {"days": TEST_DAYS, "accuracyPct": round(max(0.0, 1 - mean(errors)) * 100),
            "totalAccuracyPct": round(max(0.0, 1 - abs(sold - said) / sold) * 100), "sold": sold, "predicted": round(said),
            "inRangePct": round(100 * mean(e * f.low <= u <= e * f.high for ((_, u), _), e in zip(test, expected)))}


def forecast(ctx: Context, p: Product, chart_days: int = 14, *, test: bool = True) -> dict:
    """The forecast for one product from today, with its range, accuracy and what it is based on.
    ``test=False`` skips measuring the accuracy, which takes as long as the forecast itself."""
    series = ctx.series(p.sku)
    prior, source = None, None
    if len(series) < NEW_DAYS:
        if p.avg_daily_sales > 0:
            prior, source = p.avg_daily_sales, "its stated daily sales"
        elif p.kind != "bundle":  # a guess for a bundle would order real stock of its components
            prior = ctx.category_rate(p)
            source = f"the average of your other {p.category} products" if prior else None
    f = fit(series, [ctx.uplift(p.category, d) for d, _ in series], ctx.weekday, prior)
    days = [ctx.today + timedelta(days=i) for i in range(HORIZON)]
    ups = [ctx.uplift(p.category, d) for d in days]
    means = [f.expect(d, up) for d, up in zip(days, ups)]
    if len(series) >= NEW_DAYS:
        basis, note = "history", f"Based on {len(series)} days of this product's own sales."
    elif prior:
        basis = "new"
        own = f"{len(series)} days of its own sales and " if series else ""
        note = f"New product: based on {own}{source}. The range is wide until it has 4 weeks of sales."
    else:
        basis, note = ("new", f"New product: based on only {len(series)} days of sales.") if series else ("none", "No sales yet to forecast from.")
    tested = backtest(ctx, p.sku, p.category) if test else None
    seven, thirty = _span(f, days[:7], means[:7]), _span(f, days[:30], means[:30])
    shown = [{"date": d.isoformat(), "actual": u} for d, u in series[-chart_days:]]
    if len(shown) < chart_days:
        start = ctx.today - timedelta(days=chart_days)
        shown = [{"date": (start + timedelta(days=i)).isoformat(), "actual": 0} for i in range(chart_days - len(shown))] + shown
    shown += [{"date": d.isoformat(), "predicted": round(m * f.mid, 1), "low": round(m * f.low, 1), "high": round(m * f.high, 1),
               **({"festival": round(1 + f.response * (up - 1), 2)} if up != 1.0 else {})}
              for d, m, up in list(zip(days, means, ups))[:14]]
    boosted = [(d, m, up) for d, m, up in list(zip(days, means, ups))[:30] if up != 1.0]
    extra = sum(m - m / (1 + f.response * (up - 1)) for _, m, up in boosted)
    normal = [f.expect(d, 1.0) for d in days[:30]]
    return {
        "sku": p.sku, "productName": p.name, "series": shown,
        "demand7": seven["p50"], "demand30": thirty["p50"], "range7": seven, "range30": thirty,
        "confidencePct": tested["accuracyPct"] if tested else None, "backtest": tested, "basis": basis, "basisNote": note,
        "festival": {"days": len(boosted), "extraUnits": round(extra), "responsePct": round(f.response * 100)} if boosted else None,
        # A day with no festival. Use it, not demand30, when applying an event's own multiplier.
        "normalDaily": round(mean(normal), 2),
        "predictedDaily": [round(m, 3) for m in means], "historyDaily": [u for _, u in series], "sigma": f.sigma, "method": METHOD,
    }
