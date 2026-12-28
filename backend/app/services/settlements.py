"""Payout reconciliation: what each marketplace paid per order against what it should have paid.

Expected payout for a delivered order, from the amounts stored on it when it was recorded:

  sale value − commission and fixed fee − shipping (where the marketplace books it)
  − 18% GST on those fees − TCS (0.5% of the value before GST) − TDS (0.1% of the sale value)

A returned or undelivered order is refunded, so only the fixed fee, shipping both ways and their GST
are expected as a deduction. After a partial refund, the percentage fees and tax are expected on what the customer kept.
Payout reports come from uploaded files (services/imports.py) and, on a connected Amazon account, from Amazon itself. A figure the report leaves out is not checked.

TCS and TDS are tax credits, not fees: a difference there is shown, but it is never part
of the amount to claim from the marketplace.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..integrations import marketplaces as mk
from ..models import MarketplaceOrder, SettlementLine
from . import metrics

TOLERANCE = 2_00  # paise: differences up to ₹2 are rounding
TAX_TOLERANCE = 1_00  # TCS and TDS are small amounts, so a smaller slip matters
SENT_BACK = ("returned", "rto")
FIELDS = ("sale_amount", "commission", "fixed_fee", "shipping_fee", "other_fee", "gst_on_fees", "tcs", "tds", "net_payout")
FLAGS = {"commission": "Commission above the agreed rate", "shipping": "Shipping above the expected charge",
         "other": "Deduction that isn't in your fee rates", "short": "Paid less than expected", "missing": "Payout is overdue",
         "tcs": "TCS differs from 0.5%", "tds": "TDS differs from 0.1%"}


def expected(o: MarketplaceOrder) -> dict:
    """Expected payout lines for one order, in paise; deductions are positive."""
    c = mk.CHANNELS[o.channel]
    zero = {"sale": 0, "commission": 0, "shipping": 0, "gstOnFees": 0, "tcs": 0, "tds": 0, "net": 0}
    if o.status == "cancelled":
        return zero
    shipping = o.shipping_cost if c.deducts_shipping else 0
    if o.status in SENT_BACK:
        fees, shipping = o.fixed_fee or 0, shipping * 2
        gst = round((fees + shipping) * mk.FEE_GST_PCT / 100)
        return {**zero, "commission": fees, "shipping": shipping, "gstOnFees": gst, "net": -(fees + shipping + gst)}
    gst = round((o.commission + shipping) * mk.FEE_GST_PCT / 100)
    tcs = round((o.gross_amount - o.tax_amount) * mk.TCS_PCT / 100) if c.deducts_tax else 0
    tds = round(o.gross_amount * mk.TDS_PCT / 100) if c.deducts_tax else 0
    return {"sale": o.gross_amount, "commission": o.commission, "shipping": shipping, "gstOnFees": gst, "tcs": tcs, "tds": tds,
            "net": o.gross_amount - o.commission - shipping - gst - tcs - tds}


def _less_refund(exp: dict, refund: int, fixed: int) -> dict:
    """The expected payout once part of the sale has been given back: percentage fees and tax shrink with it, and the
    fixed fee and shipping stay."""
    refund = min(refund, exp["sale"])
    if refund <= 0:
        return exp
    sale = exp["sale"] - refund
    part = lambda v: round(v * sale / exp["sale"])  # noqa: E731
    commission, tcs, tds = fixed + part(exp["commission"] - fixed), part(exp["tcs"]), part(exp["tds"])
    gst = round((commission + exp["shipping"]) * mk.FEE_GST_PCT / 100)
    return {**exp, "sale": sale, "commission": commission, "tcs": tcs, "tds": tds, "gstOnFees": gst,
            "net": sale - commission - exp["shipping"] - gst - tcs - tds}


def _sum(values: list[Optional[int]]) -> Optional[int]:
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def _actual(rows: list[SettlementLine]) -> dict:
    a = {f: _sum([getattr(r, f) for r in rows]) for f in FIELDS}
    fees = _sum([a["commission"], a["fixed_fee"]]) if a["commission"] is not None else None
    return {"sale": a["sale_amount"], "commission": fees, "shipping": a["shipping_fee"], "other": a["other_fee"],
            "gstOnFees": a["gst_on_fees"], "tcs": a["tcs"], "tds": a["tds"], "net": a["net_payout"]}


def _check(exp: dict, act: dict, returned: bool = False) -> tuple[list[dict], int]:
    """Flags for one paid order, and how much to claim back from the marketplace."""
    flags = []
    if returned and act["net"] >= exp["net"] - TOLERANCE:
        return flags, 0  # paid before the return, and the marketplace hasn't taken the refund back yet

    def flag(kind: str, amount: int, why: str) -> None:
        flags.append({"kind": kind, "label": FLAGS[kind], "amount": amount, "why": why})

    inr = lambda v: f"₹{v / 100:,.2f}"  # noqa: E731
    for kind, name in (("commission", "Commission and fixed fee"), ("shipping", "Shipping")):
        if act[kind] is not None and act[kind] - exp[kind] > TOLERANCE:
            flag(kind, act[kind] - exp[kind], f"{name} charged {inr(act[kind])}, expected {inr(exp[kind])}.")
    if act["other"] is not None and act["other"] > TOLERANCE:
        flag("other", act["other"], f"The report deducts {inr(act['other'])} in other charges.")
    tax_over = 0
    for kind in ("tcs", "tds"):
        if act[kind] is not None and abs(act[kind] - exp[kind]) > TAX_TOLERANCE:
            flag(kind, act[kind] - exp[kind], f"{kind.upper()} deducted {inr(act[kind])}, expected {inr(exp[kind])}. Claim it as a tax credit, not from the marketplace.")
            tax_over += max(0, act[kind] - exp[kind])
    claim = exp["net"] - act["net"] - tax_over
    if claim <= TOLERANCE:
        return flags, 0
    explained = sum(f["amount"] for f in flags if f["kind"] in ("commission", "shipping", "other"))
    gst_over = max(0, act["gstOnFees"] - exp["gstOnFees"]) if act["gstOnFees"] is not None else round(explained * mk.FEE_GST_PCT / 100)
    rest = claim - explained - gst_over
    if rest > TOLERANCE:
        flag("short", rest, f"Paid {inr(act['net'])} against {inr(exp['net'])} expected; {inr(rest)} isn't explained by the charges in the report.")
    return flags, claim


def reconcile(db: Session, business_id: int, days: int, channel: Optional[str] = None) -> dict:
    """Every order since the window's start that has a payout or should have one, plus payouts with no matching order."""
    start = metrics.window(days).start
    today = metrics.ist_today()
    stmt = select(MarketplaceOrder).where(MarketplaceOrder.business_id == business_id)
    lines_stmt = select(SettlementLine).where(SettlementLine.business_id == business_id)
    if channel:
        stmt, lines_stmt = stmt.where(MarketplaceOrder.channel == channel), lines_stmt.where(SettlementLine.channel == channel)
    # One marketplace order can hold several products: they are recorded separately but paid out together.
    groups: dict[tuple[str, str], list[MarketplaceOrder]] = defaultdict(list)
    key_of: dict[tuple[str, str], tuple[str, str]] = {}
    for o in db.scalars(stmt.order_by(MarketplaceOrder.created_at)).all():
        key = (o.channel, (o.external_order_id or o.id).strip().upper())
        groups[key].append(o)
        key_of[key] = key_of[(o.channel, o.id.upper())] = key
    paid: dict[tuple[str, str], list[SettlementLine]] = defaultdict(list)
    unmatched = []
    for ln in db.scalars(lines_stmt.order_by(SettlementLine.settled_on, SettlementLine.id)).all():
        key = key_of.get((ln.channel, ln.order_ref.upper()))
        if key:
            paid[key].append(ln)
        elif (ln.settled_on or ln.created_at.astimezone(metrics.IST).date()) >= start:
            unmatched.append({"orderRef": ln.order_ref, "channel": ln.channel, "channelName": mk.CHANNELS[ln.channel].name,
                              "settlementRef": ln.settlement_ref or None, "settledOn": ln.settled_on.isoformat() if ln.settled_on else None,
                              "netPayout": ln.net_payout})

    rows = []
    for key, orders in groups.items():
        first = orders[0]
        if first.sale_day < start:
            continue
        c = mk.CHANNELS[first.channel]
        exp = {k: sum(expected(o)[k] for o in orders) for k in ("sale", "commission", "shipping", "gstOnFees", "tcs", "tds", "net")}
        got = paid.get(key)
        whole = [o for o in orders if o.status not in (*SENT_BACK, "cancelled")]
        stated = _sum([x.refund_amount for x in got]) if got else None
        # A report's refund covers the whole order, so leave out the products that are already counted as sent back.
        refund = (stated - sum(o.gross_amount for o in orders if o.status in SENT_BACK)) if stated else sum(o.refunded_amount or 0 for o in whole)
        exp = _less_refund(exp, refund, sum(o.fixed_fee or 0 for o in whole))
        delivered = [o.delivered_at for o in orders if o.status == "delivered" and o.delivered_at]
        due = (max(delivered).astimezone(metrics.IST).date() + timedelta(days=c.payout_days)) if delivered else None
        if got:
            act = _actual(got)
            flags, claim = _check(exp, act, returned=any(o.status in SENT_BACK for o in orders))
            status = "review" if any(f["kind"] not in ("tcs", "tds") for f in flags) else "matched"
        elif due:
            act, claim = None, exp["net"] if due < today else 0
            status = "missing" if due < today else "not_due"
            flags = [{"kind": "missing", "label": FLAGS["missing"], "amount": claim,
                      "why": f"Delivered {max(delivered).astimezone(metrics.IST):%d %b}; the payout was due by {due:%d %b}."}] if claim else []
        else:
            continue  # not delivered yet, cancelled, or returned with nothing charged
        rows.append({"orderId": first.id, "externalOrderId": first.external_order_id, "channel": c.id, "channelName": c.name,
                     "productName": first.product_name + (f" +{len(orders) - 1}" if len(orders) > 1 else ""),
                     "quantity": sum(o.quantity for o in orders), "orderStatus": first.status, "saleDay": first.sale_day.isoformat(),
                     "dueOn": due.isoformat() if due else None, "status": status, "expected": exp, "actual": act, "flags": flags, "claim": claim,
                     "settledOn": max((x.settled_on for x in got if x.settled_on), default=None).isoformat() if got and any(x.settled_on for x in got) else None,
                     "settlementRef": ", ".join(sorted({x.settlement_ref for x in got if x.settlement_ref})) or None if got else None})
    rows.sort(key=lambda r: (-r["claim"], r["saleDay"]))

    settled = [r for r in rows if r["actual"]]
    by_channel = []
    for cid, c in mk.CHANNELS.items():
        mine = [r for r in rows if r["channel"] == cid]
        if not mine:
            continue
        done = [r for r in mine if r["actual"]]
        stated = [r for r in done if r["actual"]["commission"] is not None and r["expected"]["sale"]]
        sale = sum(r["expected"]["sale"] for r in stated)
        by_channel.append({
            "channel": cid, "name": c.name, "orders": len(done), "expected": sum(r["expected"]["net"] for r in done),
            "received": sum(r["actual"]["net"] for r in done), "claim": sum(r["claim"] for r in mine),
            "feePctExpected": round(sum(r["expected"]["commission"] for r in stated) / sale * 100, 1) if sale else None,
            "feePctCharged": round(sum(r["actual"]["commission"] for r in stated) / sale * 100, 1) if sale else None})
    # Compared only over the payouts whose report states the tax.
    tax = {}
    for k in ("tcs", "tds"):
        stated = [r for r in settled if r["actual"][k] is not None]
        tax[k] = {"deducted": sum(r["actual"][k] for r in stated), "expected": sum(r["expected"][k] for r in stated)}
    by_flag: dict[str, dict] = {}
    for r in rows:
        for f in r["flags"]:
            b = by_flag.setdefault(f["kind"], {"kind": f["kind"], "label": f["label"], "orders": 0, "amount": 0})
            b["orders"] += 1
            b["amount"] += f["amount"]
    return {
        "since": start.isoformat(), "days": days, "rows": rows, "unmatched": unmatched, "byChannel": by_channel, "byFlag": list(by_flag.values()),
        "totals": {"settledOrders": len(settled), "expected": sum(r["expected"]["net"] for r in settled),
                   "received": sum(r["actual"]["net"] for r in settled), "claim": sum(r["claim"] for r in rows),
                   "overcharged": sum(r["claim"] for r in settled), "missing": sum(r["claim"] for r in rows if r["status"] == "missing"),
                   "missingOrders": sum(r["status"] == "missing" for r in rows), "reviewOrders": sum(r["status"] == "review" for r in rows),
                   "notDue": sum(r["expected"]["net"] for r in rows if r["status"] == "not_due"), "tax": tax},
        "hasReports": bool(settled or unmatched),
        "method": "Expected payout = sale value − commission and fixed fee − shipping the marketplace charges − 18% GST on those fees − TCS "
                  "(0.5% of the value before GST) − TDS (0.1% of the sale value). Fees are the rates in force when the order was recorded. "
                  "Shopify and Instagram: no shipping or tax deduction is expected. Differences up to ₹2 (₹1 for tax) are ignored. A payout counts as "
                  "missing 14 days after delivery on Amazon, Flipkart and Meesho, 7 days elsewhere.",
    }


# --------------------------------------------------------------------------- reading payout reports

NAMES = {  # other names for the columns of the "settlements" dataset (services/imports.py)
    "order_id": ("order_no", "order_number", "sub_order_no", "sub_order_number", "suborder_no", "amazon_order_id", "external_order_id"),
    "net_payout": ("settlement_amount", "final_settlement_amount", "bank_settlement_value", "settlement_value", "net_settlement_amount",
                   "net_settlement", "payout", "payout_amount", "amount_settled"),
    "settlement_id": ("neft_id", "utr", "utr_number", "neft_utr", "payment_id", "settlement_ref", "payout_id", "transaction_id"),
    "settlement_date": ("payment_date", "payout_date", "deposit_date", "settled_on"),
    "sale_amount": ("total_sale_amount", "gross_sale", "gross_sales", "gross_amount", "order_item_value", "order_amount"),
    "commission": ("commission_fee", "meesho_commission", "referral_fee", "marketplace_commission"),
    "fixed_fee": ("fixed_fees", "closing_fee", "fixed_closing_fee"),
    "shipping_fee": ("shipping_fees", "shipping_charge", "shipping_charges", "weight_handling_fee", "forward_shipping_fee"),
    "other_fee": ("other_fees", "other_charges", "other_deductions", "penalty"),
    "gst_on_fees": ("gst_on_mp_fees", "taxes_on_fees", "tax_on_fees", "gst_on_commission"),
    "tcs": ("tcs_amount", "gst_tcs", "tcs_gst"),
    "tds": ("tds_amount", "tds_194o", "tds_194_o", "income_tax_tds"),
}
ALIASES = {alias: col for col, aliases in NAMES.items() for alias in aliases}
REQUIRED = ("order_id", "net_payout")
DEDUCTIONS = ("commission", "fixed_fee", "shipping_fee", "other_fee", "gst_on_fees", "tcs", "tds")


def widen(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """Amazon's flat file lists one amount per row (amount type, description, amount); add them up to one row per order.
    Its rows are matched by words in the description, so a charge with an unknown name lands in "other"."""
    if not rows or not {"order_id", "amount_type", "amount_description", "revenue"} <= set(rows[0]):
        return rows
    out: dict[tuple[str, str], dict[str, Decimal]] = {}
    meta: dict[tuple[str, str], dict[str, str]] = {}
    deposit = {r.get("settlement_id", ""): r["settlement_date"] for r in rows if r.get("settlement_date")}
    for r in rows:
        if not r["order_id"]:
            continue  # settlement header, advertising, storage: not about one order
        try:
            amount = Decimal(r["revenue"].replace(",", ""))
        except InvalidOperation:
            continue
        sid = r.get("settlement_id", "")
        key = (r["order_id"], sid)
        t = out.setdefault(key, defaultdict(Decimal))
        meta.setdefault(key, {"channel": "amazon", "settlement_id": sid, "settlement_date": deposit.get(sid, "")})
        what = f"{r['amount_type']} {r['amount_description']}".lower()
        t["net_payout"] += amount
        if "tcs" in what:
            t["tcs"] -= amount
        elif "tds" in what or "194" in what:
            t["tds"] -= amount
        elif "price" in r["amount_type"].lower() or "promotion" in r["amount_type"].lower():
            t["sale_amount"] += amount
            if r.get("transaction_type", "").strip().lower() == "refund":
                t["refund_amount"] -= amount
        elif "tax" in what or "gst" in what:
            t["gst_on_fees"] -= amount
        elif "commission" in what or "referral" in what:
            t["commission"] -= amount
        elif "closing" in what or "fixed" in what:
            t["fixed_fee"] -= amount
        elif any(w in what for w in ("shipping", "weight", "easy ship", "fulfil")):
            t["shipping_fee"] -= amount
        else:
            t["other_fee"] -= amount
    # "_signed": deductions are already positive here, so the import doesn't need to work out the file's sign.
    return [{"order_id": oid, "_signed": "1", **meta[(oid, sid)], **{k: f"{v:.2f}" for k, v in t.items()}} for (oid, sid), t in out.items()]
