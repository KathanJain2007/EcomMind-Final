"""Data import: one service for the Import Data page and onboarding.

A file is parsed on the server (CSV, or every matching sheet of an XLSX
workbook), each row is validated, and valid rows are written to the seller's
own tables in one transaction:

  products         -> products (upsert by SKU; price changes go to price_changes,
                      stock changes to stock_movements)
  sales            -> sales_daily (upsert by date + SKU), then avg_daily_sales is
                      recomputed from the last 28 days
  returns          -> return_stats (upsert by pincode + SKU)
  supplier_quotes  -> the seller's own suppliers / supplier_quotes (upsert by supplier + SKU)
  logistics        -> the seller's own logistics_quotes (upsert by courier + service)
  mandate          -> the seller's mandate limits
  orders           -> marketplace_orders (upsert by channel + order + SKU; never changes stock)
  order_returns    -> marks stored orders returned or undelivered
  settlements      -> settlement_lines (upsert by channel + order + settlement), from a
                      marketplace's payout report; checked by services/settlements.py

Re-importing the same file into the same dataset is detected by its SHA-256
and changes nothing. Overlapping rows from different files update instead of
duplicating. Invalid rows are skipped and reported with their row number.

Columns are matched in this order: a match the seller made for a file with the same
headers, a marketplace's own export (services/import_formats.py), then the column names
themselves. preview() shows the result before anything is written.
"""
from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import re
import sys
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Optional

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from ..errors import ApiError
from ..models import (
    ImportBatch, ImportMapping, LogisticsQuote, MarketplaceOrder, PriceChange, Product, ReturnStat, SalesChannelDaily, SalesDaily, SettlementLine, Supplier,
    SupplierQuote,
)
from ..security import new_id
from . import catalogue as catalogue_svc, import_formats, import_orders, pricing, push_queue, settlements, stock as stock_svc
from .ledger import IST, get_mandate, log_activity

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 50_000
MAX_ERRORS = 200

DATASETS: dict[str, dict] = {
    "products": {"label": "Products", "required": ["sku", "name", "price", "cost", "stock"],
                 "optional": ["category", "avg_daily_sales", "return_rate", "hsn_code", "gst_rate"], "match": ["product", "inventory", "catalog"]},
    "sales": {"label": "Sales history", "required": ["date", "sku", "units"], "optional": ["orders", "revenue", "channel"], "match": ["sales"]},
    "returns": {"label": "Returns by pincode", "required": ["pincode", "sku", "orders", "returns"], "optional": ["city"],
                "match": ["return"]},
    "supplier_quotes": {"label": "Supplier quotes", "required": ["supplier", "sku", "unit_price", "delivery_days"],
                        "optional": ["moq", "available_qty", "valid_until", "location"], "match": ["supplier", "quote"]},
    "logistics": {"label": "Logistics quotes", "required": ["courier", "cost_per_500g", "eta_days"],
                  "optional": ["service", "rating", "cod"], "match": ["logistic", "courier"]},
    "mandate": {"label": "Seller mandate", "required": ["daily_budget", "max_order_value", "max_per_call_cost"],
                "optional": [], "match": ["mandate"]},
    "orders": {"label": "Marketplace orders", "required": ["order_id", "date", "sku", "units"],
               "optional": ["channel", "revenue", "price", "status", "payment_method", "pincode", "city", "state"], "match": ["order"]},
    "order_returns": {"label": "Returned orders", "required": ["order_id"],
                      "optional": ["sku", "channel", "return_date", "return_type", "return_reason"], "match": []},
    "settlements": {"label": "Marketplace payouts", "required": list(settlements.REQUIRED),
                    "optional": ["channel", "settlement_id", "settlement_date", "sale_amount", *settlements.DEDUCTIONS],
                    "match": ["settlement", "payout", "payment"]},
}
ORDER = ["products", "mandate", "logistics", "supplier_quotes", "sales", "returns", "orders", "order_returns", "settlements"]  # products first: others refer to SKUs

ALIASES = {
    # Products
    "product": "name", "product_name": "name", "item": "name", "item_name": "name",
    "title": "name", "description": "name", "item_code": "sku", "product_code": "sku",
    "sku_code": "sku", "barcode": "sku", "selling_price": "price", "sale_price": "price",
    "retail_price": "price", "mrp": "price", "listing_price": "price", "unit_cost": "cost",
    "cost_price": "cost", "purchase_price": "cost", "buy_price": "cost", "cogs": "cost",
    "inventory": "stock", "available_stock": "stock", "stock_quantity": "stock",
    "quantity_on_hand": "stock", "qty_on_hand": "stock", "on_hand": "stock", "in_stock": "stock",
    "category_name": "category", "department": "category",
    "avg_sales": "avg_daily_sales", "daily_sales": "avg_daily_sales", "average_daily_sales": "avg_daily_sales",
    "ads": "avg_daily_sales", "return_pct": "return_rate", "return_percentage": "return_rate",
    "returns_rate": "return_rate", "hsn": "hsn_code", "gst": "gst_rate", "gst_pct": "gst_rate", "gst_percent": "gst_rate", "tax_rate": "gst_rate",
    # Sales
    "quantity": "units", "qty": "units", "units_sold": "units", "quantity_sold": "units", "volume": "units",
    "order_date": "date", "sale_date": "date", "sales_date": "date", "day": "date", "transaction_date": "date",
    "total_orders": "orders", "order_count": "orders", "no_of_orders": "orders",
    "sales": "revenue", "total_sales": "revenue", "gross_revenue": "revenue", "amount": "revenue", "order_value": "revenue",
    "marketplace": "channel", "sales_channel": "channel", "platform": "channel",
    # Returns
    "pin": "pincode", "pin_code": "pincode", "postal_code": "pincode", "zip": "pincode", "zip_code": "pincode", "zipcode": "pincode",
    "return_count": "returns", "returned_units": "returns", "returned_orders": "returns", "total_returns": "returns",
    "rto": "returns", "rto_count": "returns", "rto_orders": "returns",
    # Supplier quotes
    "supplier_name": "supplier", "vendor": "supplier", "vendor_name": "supplier", "seller": "supplier",
    "price_per_unit": "unit_price", "quote": "unit_price", "quoted_price": "unit_price", "rate": "unit_price",
    "lead_time_days": "delivery_days", "lead_time": "delivery_days", "delivery_time": "delivery_days",
    "min_order_qty": "moq", "min_qty": "moq", "minimum_order_quantity": "moq",
    "available": "available_qty", "valid_till": "valid_until", "expiry": "valid_until", "validity": "valid_until",
    # Logistics
    "courier_name": "courier", "carrier": "courier", "logistics_partner": "courier", "delivery_partner": "courier", "provider": "courier",
    "cost_500g": "cost_per_500g", "rate_500g": "cost_per_500g", "rate_per_500g": "cost_per_500g", "cost_per_half_kg": "cost_per_500g",
    "shipping_rate": "cost_per_500g", "shipping_cost": "cost_per_500g",
    "eta": "eta_days", "estimated_days": "eta_days", "tat": "eta_days", "tat_days": "eta_days", "sla_days": "eta_days",
    # Mandate
    "budget": "daily_budget", "daily_spending_limit": "daily_budget", "max_order": "max_order_value", "max_order_limit": "max_order_value",
    "per_call_cost": "max_per_call_cost", "max_call_cost": "max_per_call_cost",
    # Marketplace payout reports
    **settlements.ALIASES,
}

ORDER_ALIASES = {  # only read this way in order and return files
    "order_status": "status", "order_state": "status", "item_status": "status", "fulfillment_status": "status",
    "payment_mode": "payment_method", "payment_type": "payment_method", "payment": "payment_method",
    "customer_pincode": "pincode", "shipping_pincode": "pincode", "ship_postal_code": "pincode", "delivery_pincode": "pincode", "shipping_zip": "pincode",
    "customer_city": "city", "shipping_city": "city", "ship_city": "city", "customer_state": "state", "shipping_state": "state", "ship_state": "state",
    "returned_on": "return_date", "date_of_return": "return_date", "type_of_return": "return_type", "reason_for_return": "return_reason",
}
HAS_CHANNEL = ("sales", "orders", "order_returns", "settlements")

SKU_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
PIN_RE = re.compile(r"^[1-9][0-9]{5}$")


class RowError(Exception):
    pass


# --------------------------------------------------------------------------- parsing

def _norm_header(h: Any) -> str:
    text = re.sub(r"\s*=\s*sum\s*\(.*$", "", str(h or "").strip().lower(), flags=re.DOTALL)  # "Settlement Value (Rs.) = SUM(I:Q)"
    k = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    k = re.sub(r"_(inr|rs|rupees)$", "", k)  # "Price (INR)" -> "price"
    return ALIASES.get(k, k)


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


@dataclass
class Table:
    """One CSV file or one sheet, before its columns are matched to ours."""
    sheet: Optional[str]
    headers: list[str]
    data: list[tuple[int, list[str]]]  # (row number in the file, cells)

    @property
    def signature(self) -> str:
        """The same for files with the same headers, whatever their order."""
        return hashlib.sha256("|".join(sorted(import_formats.slug(h) for h in self.headers if h)).encode()).hexdigest()

    def rows(self, columns: Optional[dict[str, int]] = None) -> list[dict[str, str]]:
        """Rows by our column names: from ``columns`` when given, otherwise from the headers' own names."""
        cols = list(columns.items()) if columns is not None else [(_norm_header(h), i) for i, h in enumerate(self.headers)]
        value = import_formats.clean if columns is not None else str
        return [{"_row": str(n), **{k: value(r[i]) if i < len(r) else "" for k, i in cols if k}} for n, r in self.data]


def parse_csv(content: bytes) -> Table:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")
    first_line = text.split("\n", 1)[0]
    reader = csv.reader(io.StringIO(text), delimiter="\t" if first_line.count("\t") > first_line.count(",") else ",")
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        return Table(None, [], [])
    top = _header_index(rows)
    return Table(None, [h.strip() for h in rows[top]], [(n, [c.strip() for c in r]) for n, r in enumerate(rows[top + 1:], start=top + 2)])


def _header_index(rows: list) -> int:
    """Where the header is. Reports often put titles above it."""
    for i, r in enumerate(rows[:10]):
        if set(settlements.REQUIRED) <= {_norm_header(h) for h in r} or import_formats.detect(list(r)):
            return i
    filled = [sum(1 for c in r if str(c if c is not None else "").strip()) for r in rows[:10]]
    if filled and filled[0] == 1 and max(filled) >= 3:  # a title line, then a header we don't know
        return next(i for i, n in enumerate(filled) if n >= 3)
    return 0


MAX_XLSX_UNZIPPED = 100 * 1024 * 1024
MAX_XLSX_PARTS = 2_000


def _check_xlsx_size(content: bytes) -> None:
    """An .xlsx is a zip. A small upload can expand to gigabytes (a "zip bomb") and exhaust the server's
    memory inside openpyxl, so check the sizes the zip declares before opening it."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            parts = z.infolist()
    except (zipfile.BadZipFile, ValueError) as e:
        raise ApiError(422, "unreadable_file", "That Excel file couldn't be read. Save it as .xlsx and try again.") from e
    if len(parts) > MAX_XLSX_PARTS or sum(p.file_size for p in parts) > MAX_XLSX_UNZIPPED:
        raise ApiError(413, "file_too_large", "That Excel file expands to more data than we can import. Split it into smaller files.")


def parse_xlsx(content: bytes) -> list[Table]:
    try:
        import openpyxl
    except ImportError as e:  # pragma: no cover
        raise ApiError(500, "xlsx_unavailable", "Excel support isn't installed on the server (openpyxl).") from e
    _check_xlsx_size(content)
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 - any parse failure is a bad file
        raise ApiError(422, "unreadable_file", "That Excel file couldn't be read. Save it as .xlsx and try again.") from e
    out: list[Table] = []
    for ws in wb.worksheets:
        it = ws.iter_rows(values_only=True)
        head = [r for r in itertools.islice(it, 10) if r]
        if not head:
            continue
        top = _header_index(head)
        rows = []
        for n, r in enumerate(itertools.chain(head[top + 1:], it), start=top + 2):
            if r is None or not any(_cell(v) for v in r):
                continue
            rows.append((n, [_cell(v) for v in r]))
            if len(rows) > MAX_ROWS:
                break
        out.append(Table(ws.title, [_cell(h) for h in head[top]], rows))
    wb.close()
    return out


def _effective_cols(columns: list[str]) -> set[str]:
    cols = set(columns)
    if "units" in cols or "quantity" in cols or "qty" in cols:
        cols.add("units")
        cols.add("stock")
    if "price" in cols or "unit_price" in cols:
        cols.add("price")
        cols.add("unit_price")
    if "delivery_days" in cols or "eta_days" in cols:
        cols.add("delivery_days")
        cols.add("eta_days")
    return cols


def detect_dataset(name: str, columns: Optional[list[str]] = None) -> Optional[str]:
    # 1. Match by columns first when provided (most definitive signal)
    if columns:
        if set(settlements.REQUIRED) <= set(columns):
            return "settlements"  # payout reports also carry dates, SKUs and quantities, so they would look like sales
        cols = _effective_cols(columns)
        matches = [k for k, d in DATASETS.items() if set(d["required"]) <= cols and k not in ("orders", "order_returns")]
        if "order_id" in columns:  # one line per order, not a day's totals
            if set(DATASETS["orders"]["required"]) <= cols and ("channel" in columns or _channel_in(name)):
                return "orders"
            if cols & {"return_date", "returned_on", "date_of_return", "return_type", "type_of_return"}:
                return "order_returns"
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            matches.sort(key=lambda k: len(DATASETS[k]["required"]), reverse=True)
            return matches[0]

    # 2. Fall back to filename or sheet name keywords
    n = name.lower()
    for key in ("products", "settlements", "sales", "returns", "orders", "logistics", "mandate", "supplier_quotes"):  # most specific first
        if any(m in n for m in DATASETS[key]["match"]):
            return key
    return None


# --------------------------------------------------------------------------- value helpers

def _num(row: dict, col: str, *, required: bool = True, minimum: Optional[float] = None, integer: bool = False,
         gt: Optional[float] = None) -> Optional[float]:
    raw = (row.get(col) or "").strip()
    raw = raw.replace(",", "").replace("₹", "").replace("$", "").strip()
    raw = re.sub(r"^(rs\.?|inr)\s*", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\s*/-\s*$", "", raw).strip()
    if raw == "":
        if required:
            raise RowError(f'"{col}" is empty')
        return None
    try:
        v = float(raw)
    except ValueError:
        raise RowError(f'"{col}" must be a number (got "{row.get(col)}")') from None
    if v != v or v in (float("inf"), float("-inf")):
        raise RowError(f'"{col}" must be a number')
    if integer and not v.is_integer():
        raise RowError(f'"{col}" must be a whole number (got "{row.get(col)}")')
    if minimum is not None and v < minimum:
        raise RowError(f'"{col}" can\'t be below {minimum:g}')
    if gt is not None and v <= gt:
        raise RowError(f'"{col}" must be greater than {gt:g}')
    return v


def _paise(row: dict, col: str, **kw) -> Optional[int]:
    v = _num(row, col, **kw)
    return None if v is None else int(round(v * 100))


def _text(row: dict, col: str, max_len: int, required: bool = True) -> Optional[str]:
    v = (row.get(col) or "").strip()
    if not v:
        if required:
            raise RowError(f'"{col}" is empty')
        return None
    if len(v) > max_len:
        raise RowError(f'"{col}" is longer than {max_len} characters')
    return v


def _date(row: dict, col: str, required: bool = True) -> Optional[date]:
    raw = (row.get(col) or "").strip()
    if not raw:
        if required:
            raise RowError(f'"{col}" is empty')
        return None
    cleaned = raw.split("T")[0].strip() if "T" in raw else raw
    for fmt in (
        "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d.%m.%Y", "%m.%d.%Y",
        "%Y-%m-%d %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%m/%d/%Y %H:%M:%S",
        "%Y-%m-%d %H:%M", "%d-%m-%Y %H:%M", "%d/%m/%Y %H:%M",
        "%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d %b %y",
    ):
        for candidate in (raw, cleaned):
            try:
                return datetime.strptime(candidate, fmt).date()
            except ValueError:
                continue
    raise RowError(f'"{col}" isn\'t a date (use YYYY-MM-DD or DD-MM-YYYY; got "{raw}")')


def _sku(row: dict, catalogue: dict[str, Product]) -> Product:
    sku = _text(row, "sku", 40).upper()
    if sku not in catalogue:
        raise RowError(f'unknown product SKU "{sku}" (import or add the product first)')
    return catalogue[sku]


# --------------------------------------------------------------------------- dataset writers

class Ctx:
    def __init__(self, db: Session, business_id: int, user_name: str, file_name: str = "", channel: Optional[str] = None):
        self.db, self.business_id, self.user_name = db, business_id, user_name
        self.channel = channel or _channel_in(file_name)  # for rows that don't name one
        self.chosen_channel = channel
        self.created = self.updated = self.unchanged = 0
        self.touched_skus: set[str] = set()

    def catalogue(self) -> dict[str, Product]:
        return {p.sku: p for p in self.db.scalars(select(Product).where(Product.business_id == self.business_id)).all()}


def _products(ctx: Ctx, rows: list[dict], fail: Callable[[int, str], None]) -> None:
    cat = ctx.catalogue()
    seen: set[str] = set()
    costs_changed = False
    for i, row in enumerate(rows, start=2):
        try:
            sku = _text(row, "sku", 40).upper()
            if not SKU_RE.match(sku):
                raise RowError(f'SKU "{sku}" may only contain letters, digits, - and _')
            if sku in seen:
                raise RowError(f'SKU "{sku}" appears more than once in this file')
            name = _text(row, "name", 160)
            price = _paise(row, "price", gt=0)
            cost = _paise(row, "cost", required=False, minimum=0) or 0
            stock_num = _num(row, "stock", required=False, minimum=0, integer=True)
            stock = int(stock_num) if stock_num is not None else 0
            avg = _num(row, "avg_daily_sales", required=False, minimum=0)
            rr = _num(row, "return_rate", required=False, minimum=0)
            if rr is not None and rr > 1:
                rr = rr / 100 if rr <= 100 else None
                if rr is None:
                    raise RowError('"return_rate" must be a fraction (0.06) or a percentage (6)')
            category = _text(row, "category", 80, required=False) or "General"
            gst = _num(row, "gst_rate", required=False, minimum=0)
            try:
                gst = catalogue_svc.check_gst(gst) if gst is not None else None
                hsn = catalogue_svc.check_hsn(row.get("hsn_code"))
            except ApiError as e:
                raise RowError(e.message) from None
        except RowError as e:
            fail(i, str(e))
            continue
        seen.add(sku)
        p = cat.get(sku)
        if p is None:
            p = Product(business_id=ctx.business_id, sku=sku, name=name, category=category, price=price, cost=cost, stock=stock,
                        avg_daily_sales=avg or 0.0, return_rate=rr if rr is not None else 0.05, icon="package",
                        hsn_code=hsn, gst_rate=gst if gst is not None else 18.0)
            ctx.db.add(p)
            ctx.db.flush()
            stock_svc.record(ctx.db, p, stock, "import", "Opening stock from import")
            cat[sku] = p
            ctx.created += 1
            continue
        changed = False
        if p.kind == "bundle" and (stock != p.stock or cost != p.cost):
            fail(i, f"{sku} is a bundle: its stock and cost come from its components, so only its other details can be imported")
            continue
        if stock != p.stock:
            try:
                stock_svc.set_total(ctx.db, p, stock, "import", "Stock count from imported catalogue file")
            except ApiError as e:
                fail(i, e.message)
                continue
            changed = True
        if p.price != price:
            ev = pricing.Evaluation(old_price=p.price, new_price=price,
                                    pct_change=round((price - p.price) / p.price * 100, 1) if p.price else 100.0,
                                    margin_pct=pricing.gross_margin_pct(price, cost), gross_margin_pct=pricing.gross_margin_pct(price, cost),
                                    worst_channel="", min_margin_met=True, max_change_met=True,
                                    max_discount_met=True, mode_allows=True, autonomy_allows=True, band_pct=0)
            ctx.db.add(PriceChange(id=new_id("PRC"), business_id=ctx.business_id, sku=sku, product_name=name,
                                   old_price=p.price, new_price=price, pct_change=ev.pct_change, margin_pct=ev.margin_pct,
                                   reason="Price from imported catalogue file", source="import",
                                   actor=f"Seller · {ctx.user_name}"[:80], user_id=None, seller_override=False,
                                   safeguards={"import": True}))
            p.price = price
            push_queue.changed(ctx.db, ctx.business_id, sku, "price")
            changed = True
        costs_changed = costs_changed or p.cost != cost
        for attr, val in (("name", name), ("category", category), ("cost", cost), *([("gst_rate", gst)] if gst is not None else []),
                          *([("hsn_code", hsn)] if hsn else [])):
            if getattr(p, attr) != val:
                setattr(p, attr, val)
                changed = True
        if avg is not None and p.avg_daily_sales != avg:
            p.avg_daily_sales, changed = avg, True
        if rr is not None and p.return_rate != rr:
            p.return_rate, changed = rr, True
        if changed:
            ctx.updated += 1
        else:
            ctx.unchanged += 1
    if costs_changed:
        stock_svc.refresh_bundles(ctx.db, ctx.business_id)


CHANNEL_NAMES = {
    "amazon": "amazon", "amazon_in": "amazon", "amazon_india": "amazon", "amazon_fba": "amazon",
    "flipkart": "flipkart", "meesho": "meesho", "shopify": "shopify", "shopify_store": "shopify", "website": "shopify",
    "instagram": "instagram", "instagram_shopping": "instagram", "insta": "instagram",
    "unassigned": None, "unknown": None, "other": None, "": None,
}


def _channel_in(name: str) -> Optional[str]:
    """The marketplace a file name mentions, if it mentions exactly one."""
    found = [c for c in ("amazon", "flipkart", "meesho", "shopify", "instagram") if c in name.lower()]
    return found[0] if len(found) == 1 else None


def _channel(row: dict) -> Optional[str]:
    raw = row.get("channel")
    key = re.sub(r"[^a-z0-9]+", "_", str(raw or "").strip().lower()).strip("_")
    if key not in CHANNEL_NAMES:
        raise RowError(f"channel \"{str(raw)[:30]}\" isn't one of Amazon, Flipkart, Meesho, Shopify or Instagram (leave it empty for unassigned)")
    return CHANNEL_NAMES[key]


def _sales(ctx: Ctx, rows: list[dict], fail: Callable[[int, str], None]) -> None:
    """Each (date, SKU) in the file replaces that day's sales for the SKU. With a channel column, rows for the
    same date and SKU are added up for the day's total and stored per channel; rows without one are Unassigned."""
    cat = ctx.catalogue()
    today = datetime.now(IST).date()
    seen: set[tuple] = set()
    groups: dict[tuple, dict] = {}
    for i, row in enumerate(rows, start=2):
        try:
            day = _date(row, "date")
            if day > today:
                raise RowError(f"date {day.isoformat()} is in the future")
            if day < today - timedelta(days=3650):
                raise RowError(f"date {day.isoformat()} is more than 10 years ago")
            p = _sku(row, cat)
            units = int(_num(row, "units", minimum=0, integer=True))
            orders = _num(row, "orders", required=False, minimum=0, integer=True)
            orders = int(orders) if orders is not None else units
            if orders > units:
                raise RowError("orders can't be more than units")
            revenue = _paise(row, "revenue", required=False, minimum=0)
            revenue = revenue if revenue is not None else units * p.price
            channel = _channel(row) or ctx.chosen_channel
            key = (day, p.sku, channel)
            if key in seen:
                where = f" on {channel}" if channel else ""
                raise RowError(f"{p.sku} on {day.isoformat()}{where} appears more than once in this file")
        except RowError as e:
            fail(i, str(e))
            continue
        seen.add(key)
        ctx.touched_skus.add(p.sku)
        g = groups.setdefault((day, p.sku), {"units": 0, "orders": 0, "revenue": 0, "channels": {}})
        g["units"] += units
        g["orders"] += orders
        g["revenue"] += revenue
        if channel:
            g["channels"][channel] = (units, orders, revenue)

    existing = {(s.day, s.sku): s for s in ctx.db.scalars(select(SalesDaily).where(SalesDaily.business_id == ctx.business_id))}
    for (day, sku), g in groups.items():
        row_db = existing.get((day, sku))
        if row_db is None:
            ctx.db.add(SalesDaily(business_id=ctx.business_id, day=day, sku=sku, units=g["units"], orders=g["orders"], revenue=g["revenue"]))
            ctx.created += 1
        elif (row_db.units, row_db.orders, row_db.revenue) != (g["units"], g["orders"], g["revenue"]):
            row_db.units, row_db.orders, row_db.revenue = g["units"], g["orders"], g["revenue"]
            ctx.updated += 1
        else:
            ctx.unchanged += 1
        # The file describes the whole day for this SKU, so its channel split replaces the old one.
        ctx.db.execute(delete(SalesChannelDaily).where(SalesChannelDaily.business_id == ctx.business_id,
                                                       SalesChannelDaily.day == day, SalesChannelDaily.sku == sku))
        for ch, (u, o, r) in g["channels"].items():
            ctx.db.add(SalesChannelDaily(business_id=ctx.business_id, day=day, sku=sku, channel=ch, units=u, orders=o, revenue=r))
    ctx.db.flush()
    _refresh_averages(ctx, cat)


def _refresh_averages(ctx: Ctx, cat: dict[str, Product]) -> None:
    """Recompute avg_daily_sales from the last 28 days of sales. New products are forecast from it."""
    today = datetime.now(IST).date()
    since = today - timedelta(days=27)
    for sku in ctx.touched_skus:
        total, first = ctx.db.execute(select(func.coalesce(func.sum(SalesDaily.units), 0), func.min(SalesDaily.day)).where(
            SalesDaily.business_id == ctx.business_id, SalesDaily.sku == sku, SalesDaily.day >= since)).one()
        if first is None:
            continue
        days = max(7, (today - first).days + 1)
        cat[sku].avg_daily_sales = round(int(total) / days, 2)


def _returns(ctx: Ctx, rows: list[dict], fail: Callable[[int, str], None]) -> None:
    cat = ctx.catalogue()
    existing = {(r.pincode, r.sku): r for r in ctx.db.scalars(select(ReturnStat).where(ReturnStat.business_id == ctx.business_id))}
    seen: set[tuple] = set()
    for i, row in enumerate(rows, start=2):
        try:
            pin = re.sub(r"[\s\-]", "", _text(row, "pincode", 10))
            if not PIN_RE.match(pin):
                raise RowError(f'"{pin}" isn\'t a 6-digit Indian pincode')
            p = _sku(row, cat)
            orders = int(_num(row, "orders", minimum=0, integer=True))
            rets = int(_num(row, "returns", minimum=0, integer=True))
            if rets > orders:
                raise RowError("returns can't be more than orders")
            city = _text(row, "city", 80, required=False) or ""
            key = (pin, p.sku)
            if key in seen:
                raise RowError(f"{p.sku} for pincode {pin} appears more than once in this file")
        except RowError as e:
            fail(i, str(e))
            continue
        seen.add(key)
        r = existing.get(key)
        if r is None:
            r = ReturnStat(business_id=ctx.business_id, pincode=pin, city=city, sku=p.sku, orders=orders, returns=rets)
            ctx.db.add(r)
            existing[key] = r
            ctx.created += 1
        elif (r.orders, r.returns) != (orders, rets) or (city and r.city != city):
            r.orders, r.returns = orders, rets
            r.city = city or r.city
            ctx.updated += 1
        else:
            ctx.unchanged += 1


def _supplier_for(ctx: Ctx, name: str, location: Optional[str]) -> Supplier:
    """Match a network supplier by name, else use (or create) the seller's own supplier."""
    low = name.lower().strip()
    for s in ctx.db.scalars(select(Supplier).where(or_(Supplier.business_id.is_(None), Supplier.business_id == ctx.business_id))):
        full = s.name.lower()
        parts = [x.strip() for x in full.split("—")]
        if low == full or low in parts or low == s.id.lower():
            return s
    s = Supplier(id=new_id("SUP"), name=name[:120], agent_id="manual", location=(location or "")[:80], rating=0.0, reviews=0,
                 verified=False, auto_respond=True, business_id=ctx.business_id)
    ctx.db.add(s)
    ctx.db.flush()
    return s


def _supplier_quotes(ctx: Ctx, rows: list[dict], fail: Callable[[int, str], None]) -> None:
    cat = ctx.catalogue()
    seen: set[tuple] = set()
    now = datetime.now(timezone.utc)
    for i, row in enumerate(rows, start=2):
        try:
            name = _text(row, "supplier", 120)
            p = _sku(row, cat)
            price = _paise(row, "unit_price", gt=0)
            days = int(_num(row, "delivery_days", minimum=0, integer=True))
            if days > 365:
                raise RowError('"delivery_days" must be 365 or less')
            moq = _num(row, "moq", required=False, minimum=1, integer=True)
            avail = _num(row, "available_qty", required=False, minimum=0, integer=True)
            valid = _date(row, "valid_until", required=False) or (datetime.now(IST).date() + timedelta(days=30))
            location = _text(row, "location", 80, required=False)
        except RowError as e:
            fail(i, str(e))
            continue
        s = _supplier_for(ctx, name, location)
        key = (s.id, p.sku)
        if key in seen:
            fail(i, f"{name} / {p.sku} appears more than once in this file")
            continue
        seen.add(key)
        q = ctx.db.scalar(select(SupplierQuote).where(SupplierQuote.business_id == ctx.business_id, SupplierQuote.supplier_id == s.id,
                                                      SupplierQuote.sku == p.sku))
        vals = dict(unit_price=price, floor_price=price, delivery_days=days, moq=int(moq or 1),
                    available=int(avail if avail is not None else 0), valid_till=valid)
        if q is None:
            ctx.db.add(SupplierQuote(id=new_id("SQ"), supplier_id=s.id, sku=p.sku, business_id=ctx.business_id, source="import",
                                     updated_at=now, **vals))
            ctx.created += 1
        elif any(getattr(q, k) != v for k, v in vals.items()):
            for k, v in vals.items():
                setattr(q, k, v)
            q.updated_at = now
            ctx.updated += 1
        else:
            ctx.unchanged += 1


def _logistics(ctx: Ctx, rows: list[dict], fail: Callable[[int, str], None]) -> None:
    seen: set[tuple] = set()
    for i, row in enumerate(rows, start=2):
        try:
            courier = _text(row, "courier", 60)
            service = _text(row, "service", 60, required=False) or "Standard"
            cost = _paise(row, "cost_per_500g", gt=0)
            eta = int(_num(row, "eta_days", minimum=0, integer=True))
            rating = _num(row, "rating", required=False, minimum=0)
            if rating is not None and rating > 5:
                raise RowError('"rating" must be between 0 and 5')
            cod_raw = (row.get("cod") or "").strip().lower()
            cod = cod_raw in ("1", "yes", "y", "true") if cod_raw else True
            key = (courier.lower(), service.lower())
            if key in seen:
                raise RowError(f"{courier} {service} appears more than once in this file")
        except RowError as e:
            fail(i, str(e))
            continue
        seen.add(key)
        q = ctx.db.scalar(select(LogisticsQuote).where(LogisticsQuote.business_id == ctx.business_id,
                                                       func.lower(LogisticsQuote.courier) == key[0],
                                                       func.lower(LogisticsQuote.service) == key[1]))
        vals = dict(cost_per_500g=cost, eta_days=eta, rating=rating if rating is not None else 0.0, cod=cod)
        if q is None:
            ctx.db.add(LogisticsQuote(id=new_id("LQ"), courier=courier, service=service, business_id=ctx.business_id, **vals))
            ctx.created += 1
        elif any(getattr(q, k) != v for k, v in vals.items()):
            for k, v in vals.items():
                setattr(q, k, v)
            ctx.updated += 1
        else:
            ctx.unchanged += 1


def _mandate(ctx: Ctx, rows: list[dict], fail: Callable[[int, str], None]) -> None:
    if len(rows) != 1:
        for i in range(3, len(rows) + 2):
            fail(i, "a mandate file has exactly one data row; extra rows were ignored")
    if not rows:
        return
    row = rows[0]
    try:
        vals = {"daily_budget": _paise(row, "daily_budget", gt=0), "max_order_value": _paise(row, "max_order_value", gt=0),
                "max_per_call_cost": _paise(row, "max_per_call_cost", gt=0)}
        if vals["max_order_value"] > vals["daily_budget"]:
            raise RowError("max_order_value can't be above daily_budget")
    except RowError as e:
        fail(2, str(e))
        return
    m = get_mandate(ctx.db, ctx.business_id)
    if any(getattr(m, k) != v for k, v in vals.items()):
        for k, v in vals.items():
            setattr(m, k, v)
        m.updated_at = datetime.now(timezone.utc)
        ctx.updated += 1
    else:
        ctx.unchanged += 1


def _settlements(ctx: Ctx, rows: list[dict], fail: Callable[[int, str], None]) -> None:
    """One line per order and settlement. Several rows for the same order (one per item) are added up.

    Some reports show deductions as negative amounts and some as positive; the file's own totals say which."""
    def value(row: dict, col: str, required: bool = False) -> Optional[int]:
        return _paise(row, col, required=required)

    total = 0
    for row in rows:
        for col in settlements.DEDUCTIONS:
            try:
                total += value(row, col) or 0
            except RowError:
                pass  # reported below
    sign = -1 if total < 0 and not any(r.get("_signed") for r in rows) else 1

    order_channel: dict[str, str] = {}
    for oid, ext, ch in ctx.db.execute(select(MarketplaceOrder.id, MarketplaceOrder.external_order_id, MarketplaceOrder.channel)
                                       .where(MarketplaceOrder.business_id == ctx.business_id)).all():
        order_channel[oid.upper()] = ch
        if ext:
            order_channel[ext.strip().upper()] = ch
    found: dict[tuple[str, str, str], dict] = {}
    for i, row in enumerate(rows, start=2):
        try:
            ref = _text(row, "order_id", 80)
            net = value(row, "net_payout", required=True)
            channel = _channel(row) or order_channel.get(ref.upper()) or ctx.channel
            if not channel:
                raise RowError(f"can't tell which marketplace order {ref} is from; add a channel column or put the marketplace in the file name")
            vals = {"net_payout": net, "sale_amount": value(row, "sale_amount"), "refund_amount": value(row, "refund_amount")}
            for col in settlements.DEDUCTIONS:
                v = value(row, col)
                vals[col] = None if v is None else v * sign
            day = _date(row, "settlement_date", required=False)
            # Without a settlement number the date tells two payouts for the same order apart.
            key = (channel, ref, _text(row, "settlement_id", 80, required=False) or (day.isoformat() if day else ""))
        except RowError as e:
            fail(i, str(e))
            continue
        f = found.setdefault(key, {"settled_on": day, **{k: None for k in vals}})
        for k, v in vals.items():
            if v is not None:
                f[k] = (f[k] or 0) + v
        f["settled_on"] = f["settled_on"] or day

    existing = {(s.channel, s.order_ref, s.settlement_ref): s for s in ctx.db.scalars(
        select(SettlementLine).where(SettlementLine.business_id == ctx.business_id))}
    for (channel, ref, settlement), vals in found.items():
        s = existing.get((channel, ref, settlement))
        if s is None:
            ctx.db.add(SettlementLine(business_id=ctx.business_id, channel=channel, order_ref=ref, settlement_ref=settlement, **vals))
            ctx.created += 1
        elif any(getattr(s, k) != v for k, v in vals.items()):
            for k, v in vals.items():
                setattr(s, k, v)
            ctx.updated += 1
        else:
            ctx.unchanged += 1


def _orders(ctx: Ctx, rows: list[dict], fail: Callable[[int, str], None]) -> None:
    import_orders.write_orders(ctx, rows, fail, sys.modules[__name__])
    _refresh_averages(ctx, ctx.catalogue())


def _order_returns(ctx: Ctx, rows: list[dict], fail: Callable[[int, str], None]) -> None:
    import_orders.write_returns(ctx, rows, fail, sys.modules[__name__])


WRITERS: dict[str, Callable[[Ctx, list[dict], Callable[[int, str], None]], None]] = {
    "products": _products, "sales": _sales, "returns": _returns, "supplier_quotes": _supplier_quotes,
    "logistics": _logistics, "mandate": _mandate, "settlements": _settlements, "orders": _orders, "order_returns": _order_returns,
}


# --------------------------------------------------------------------------- entry point

def out(b: ImportBatch, duplicate: bool = False) -> dict:
    return {"id": b.id, "dataset": b.dataset, "datasetLabel": DATASETS[b.dataset]["label"], "fileName": b.file_name,
            "sheet": b.sheet, "source": b.source, "status": b.status, "rowsTotal": b.rows_total, "created": b.rows_created,
            "updated": b.rows_updated, "unchanged": b.rows_unchanged, "failed": b.rows_failed,
            "imported": b.rows_created + b.rows_updated + b.rows_unchanged, "errors": b.errors,
            "createdAt": b.created_at.isoformat(), "duplicate": duplicate}


def _fill(dataset: str, rows: list[dict]) -> set[str]:
    """Read a column under the name another dataset gives it ("quantity" is stock in a catalogue); returns the columns."""
    cols = set(rows[0]) - {"_row", "_signed"} if rows else set()
    if dataset in ("orders", "order_returns"):
        for alias, ours in ORDER_ALIASES.items():
            if alias in cols and ours not in cols:
                for r in rows:
                    r[ours] = r[alias]
                cols.add(ours)
    elif dataset == "products":
        if "stock" not in cols:
            for alt in ("units", "quantity", "qty", "inventory", "available"):
                if alt in cols:
                    for r in rows:
                        r["stock"] = r[alt]
                    cols.add("stock")
                    break
        if "price" not in cols and "unit_price" in cols:
            for r in rows:
                r["price"] = r["unit_price"]
            cols.add("price")
    elif dataset == "sales":
        if "units" not in cols:
            for alt in ("stock", "quantity", "qty", "volume"):
                if alt in cols:
                    for r in rows:
                        r["units"] = r[alt]
                    cols.add("units")
                    break
    elif dataset == "supplier_quotes":
        if "unit_price" not in cols and "price" in cols:
            for r in rows:
                r["unit_price"] = r["price"]
            cols.add("unit_price")
        if "delivery_days" not in cols and "eta_days" in cols:
            for r in rows:
                r["delivery_days"] = r["eta_days"]
            cols.add("delivery_days")
    elif dataset == "logistics":
        if "cost_per_500g" not in cols and "cost" in cols:
            for r in rows:
                r["cost_per_500g"] = r["cost"]
            cols.add("cost_per_500g")
        if "eta_days" not in cols and "delivery_days" in cols:
            for r in rows:
                r["eta_days"] = r["delivery_days"]
            cols.add("eta_days")
    return cols


def _run_one(db: Session, business_id: int, user_id: Optional[int], user_name: str, dataset: str, rows: list[dict],
             file_name: str, sheet: Optional[str], digest: str, source: str,
             channel: Optional[str] = None) -> tuple[ImportBatch, bool]:
    existing_batch = db.scalar(select(ImportBatch).where(ImportBatch.business_id == business_id, ImportBatch.dataset == dataset,
                                                          ImportBatch.content_sha256 == digest))
    # Rows skipped for an unknown SKU or order can work the second time, so those files may be sent again.
    retry = dataset in ("orders", "order_returns") and existing_batch and existing_batch.rows_failed
    if existing_batch and existing_batch.status == "completed" and not retry:
        return existing_batch, True
    errors: list[dict] = []
    failed = 0

    def fail(row: int, msg: str) -> None:
        """``row`` counts from 2 through the rows read; the message shows the row's number in the file."""
        nonlocal failed
        if 0 <= row - 2 < len(rows):
            row = int(rows[row - 2].get("_row") or row)
        failed += 1
        if len(errors) < MAX_ERRORS:
            errors.append({"row": row, "message": msg})

    spec = DATASETS[dataset]
    cols = _fill(dataset, rows)
    missing = [c for c in spec["required"] if c not in cols]
    ctx = Ctx(db, business_id, user_name, f"{file_name} {sheet or ''}", channel)
    if not rows:
        errors.append({"row": None, "message": "The file has no data rows."})
    elif len(rows) > MAX_ROWS:
        errors.append({"row": None, "message": f"The file has more than {MAX_ROWS:,} rows. Split it and import the parts."})
        failed = len(rows)
    elif missing:
        errors.append({"row": 1, "message": f"Missing required column{'s' if len(missing) > 1 else ''}: {', '.join(missing)}. "
                                            f"Expected: {', '.join(spec['required'])}."})
        failed = len(rows)
    else:
        WRITERS[dataset](ctx, rows, fail)
    ok = ctx.created + ctx.updated + ctx.unchanged
    if existing_batch:
        b = existing_batch
        b.status = "completed" if ok else "failed"
        b.rows_total = len(rows)
        b.rows_created = ctx.created
        b.rows_updated = ctx.updated
        b.rows_unchanged = ctx.unchanged
        b.rows_failed = failed
        b.errors = errors
    else:
        b = ImportBatch(id=new_id("IMP"), business_id=business_id, user_id=user_id, dataset=dataset, file_name=file_name[:200],
                        sheet=sheet[:100] if sheet else None, content_sha256=digest, source=source,
                        status="completed" if ok else "failed", rows_total=len(rows), rows_created=ctx.created,
                        rows_updated=ctx.updated, rows_unchanged=ctx.unchanged, rows_failed=failed, errors=errors)
        db.add(b)
    db.flush()
    log_activity(db, business_id, agent=f"Seller · {user_name}"[:80],
                 action=f"Imported {spec['label'].lower()}: {ok} of {len(rows)} rows"[:200],
                 status="success" if ok and not failed else "warning",
                 detail=f"{file_name}{f' / {sheet}' if sheet else ''} · {ctx.created} new, {ctx.updated} updated, "
                        f"{ctx.unchanged} unchanged, {failed} skipped · {b.id}", ref=b.id)
    return b, False


# --------------------------------------------------------------------------- matching columns

@dataclass
class Job:
    table: Table
    dataset: Optional[str]
    rows: list[dict]
    columns: dict[str, str]  # ours -> theirs
    source: str  # saved | format | names | chosen
    format: Optional[str] = None
    channel: Optional[str] = None


def read_tables(file_name: str, content: bytes) -> list[Table]:
    if not content:
        raise ApiError(422, "empty_file", "The file is empty.")
    if len(content) > MAX_BYTES:
        raise ApiError(413, "file_too_large", "Files can be at most 10 MB.")
    name = file_name.lower()
    if name.endswith((".csv", ".txt", ".tsv")):
        return [parse_csv(content)]
    if name.endswith(".xlsx"):
        return parse_xlsx(content)
    raise ApiError(415, "unsupported_format", "Upload a .csv, .xlsx or tab-separated .txt file.")


def _by_mapping(t: Table, dataset: str, mapping: dict) -> tuple[dict[str, int], dict[str, str]]:
    """Column positions for {ours: their header}. Unknown names and headers are refused."""
    known = {*DATASETS[dataset]["required"], *DATASETS[dataset]["optional"]}
    at = {h: i for i, h in reversed(list(enumerate(t.headers))) if h}
    cols: dict[str, int] = {}
    for ours, theirs in mapping.items():
        if not theirs or ours.startswith("_"):
            continue
        if ours not in known or theirs not in at:
            raise ApiError(422, "invalid_mapping", f'"{str(theirs)[:60]}" can\'t be matched to "{str(ours)[:40]}".', field="mapping")
        cols[ours] = at[theirs]
    return cols, {k: t.headers[i] for k, i in cols.items()}


def _saved(db: Session, business_id: int, t: Table) -> Optional[ImportMapping]:
    return db.scalar(select(ImportMapping).where(ImportMapping.business_id == business_id, ImportMapping.signature == t.signature)
                     .order_by(ImportMapping.updated_at.desc()).limit(1))


def match(db: Session, business_id: int, t: Table, name: str, dataset: Optional[str]) -> Job:
    """Work out what a table is and which column is which. ``dataset`` is where the seller dropped it."""
    saved = _saved(db, business_id, t)
    if saved and (dataset != "settlements" or saved.dataset == "settlements"):
        try:
            cols, names = _by_mapping(t, saved.dataset, saved.mapping)
            return Job(t, saved.dataset, t.rows(cols), names, "saved", channel=saved.mapping.get("_channel"))
        except ApiError:
            pass  # same headers spelled differently: match them afresh
    rows = settlements.widen(t.rows())
    own = list(rows[0]) if rows else [_norm_header(h) for h in t.headers]
    payout = set(settlements.REQUIRED) <= set(own)
    f = None if payout else import_formats.detect(t.headers)
    # A file sent as a payout report is never read as anything else: it could overwrite the seller's sales.
    if f and (dataset != "settlements" or f.dataset == "settlements"):
        cols = import_formats.columns(f, t.headers)
        return Job(t, f.dataset, import_formats.read(f, t.headers, t.data), {k: t.headers[i] for k, i in cols.items()}, "format", f.label)
    if dataset == "settlements":
        ds: Optional[str] = "settlements"
    else:
        ds = detect_dataset(name, [c for c in own if c != "_row"] if rows or t.headers else None)
        if ds == "orders" and dataset == "sales" and not set(DATASETS["orders"]["required"]) <= set(own):
            ds = None
    names: dict[str, str] = {}
    for h in t.headers:
        n = _norm_header(h)
        names.setdefault(ORDER_ALIASES.get(n, n) if (ds or dataset) in ("orders", "order_returns") else n, h)
    return Job(t, ds, rows, names, "names", "Amazon settlement report" if payout and rows and rows[0].get("_signed") else None)


def preview(db: Session, business_id: int, *, file_name: str, content: bytes, dataset: Optional[str]) -> list[dict]:
    """What an import would read from each table, without writing anything."""
    if dataset is not None and dataset not in DATASETS:
        raise ApiError(422, "unknown_dataset", "Unknown dataset.", field="dataset")
    out_ = []
    for t in read_tables(file_name, content):
        job = match(db, business_id, t, t.sheet or file_name.lower(), dataset)
        ds = job.dataset or dataset
        cols = _fill(ds, job.rows) if ds else set()
        fields = [*DATASETS[ds]["required"], *DATASETS[ds]["optional"]] if ds else []
        missing = [c for c in DATASETS[ds]["required"] if c not in cols] if ds and job.rows else DATASETS[ds]["required"] if ds else []
        has_channel = "channel" in cols or bool(job.channel or _channel_in(f"{file_name} {t.sheet or ''}"))
        needs_channel = ds == "orders" and not has_channel
        out_.append({"sheet": t.sheet, "headers": [h for h in dict.fromkeys(t.headers) if h], "rows": len(t.data),
                     "samples": [{h: (r[i] if i < len(r) else "") for i, h in enumerate(t.headers) if h} for _, r in t.data[:3]],
                     "dataset": ds, "detected": job.dataset is not None, "format": job.format, "matchedBy": job.source,
                     "mapping": {k: v for k, v in job.columns.items() if k in fields}, "channel": job.channel, "missing": missing,
                     "needsChannel": needs_channel, "ready": bool(job.dataset) and not missing and not needs_channel and bool(job.rows)})
    return out_


def import_file(db: Session, business_id: int, user_id: Optional[int], user_name: str, *, file_name: str, content: bytes,
                dataset: Optional[str] = None, source: str = "import_page", mapping: Optional[dict] = None,
                channel: Optional[str] = None, sheet: Optional[str] = None) -> list[dict]:
    if dataset is not None and dataset not in DATASETS:
        raise ApiError(422, "unknown_dataset", "Unknown dataset.", field="dataset")
    if channel is not None and channel not in CHANNEL_NAMES.values():
        raise ApiError(422, "unknown_channel", "Unknown sales channel.", field="channel")
    tables = read_tables(file_name, content)
    digest = hashlib.sha256(content).hexdigest()
    jobs: list[Job] = []
    if mapping is not None:
        if not dataset:
            raise ApiError(422, "unknown_dataset", "Choose what this file contains.", field="dataset")
        t = next((t for t in tables if t.sheet == sheet), None) if sheet else tables[0] if tables else None
        if t is None:
            raise ApiError(422, "no_matching_sheets", "That sheet isn't in the file.", field="sheet")
        cols, names = _by_mapping(t, dataset, mapping)
        jobs.append(Job(t, dataset, t.rows(cols), names, "chosen", channel=channel))
        saved = db.scalar(select(ImportMapping).where(ImportMapping.business_id == business_id, ImportMapping.dataset == dataset,
                                                      ImportMapping.signature == t.signature))
        if not saved:
            saved = ImportMapping(business_id=business_id, dataset=dataset, signature=t.signature)
            db.add(saved)
        saved.mapping, saved.updated_at = {**names, **({"_channel": channel} if channel else {})}, datetime.now(timezone.utc)
        # The same file matched differently is a different import.
        digest = hashlib.sha256((digest + json.dumps(saved.mapping, sort_keys=True)).encode()).hexdigest()
    elif tables and tables[0].sheet is None:
        job = match(db, business_id, tables[0], file_name.lower(), dataset)
        if not file_name.lower().endswith(".csv") and job.dataset not in ("settlements", "orders", "order_returns"):
            raise ApiError(415, "unsupported_format", "Upload a .csv or .xlsx file. A .txt file can only be a marketplace's own report.")
        job.dataset = job.dataset or dataset
        if not job.dataset:
            raise ApiError(422, "unknown_dataset", "Couldn't tell which dataset this file is. Choose one, or name the file "
                                                   "like Products.csv, Sales_History.csv, Returns.csv or Supplier_Quotes.csv.")
        jobs.append(job)
    else:
        for t in tables:
            job = match(db, business_id, t, t.sheet or "", dataset)
            if dataset == "settlements" and not (job.rows and set(settlements.REQUIRED) <= set(job.rows[0])):
                continue  # the report's other sheets (ads, tax, summaries)
            if job.dataset is None and dataset and len(tables) == 1:
                job.dataset = dataset
            if job.dataset:
                jobs.append(job)
        if not jobs:
            if not (dataset and tables):
                raise ApiError(422, "no_matching_sheets", "No sheet matched a dataset. Name sheets Products, Sales, Returns, "
                                                          "Supplier Quotes, Logistics or Mandate.")
            job = match(db, business_id, tables[0], tables[0].sheet or "", dataset)
            job.dataset = dataset
            jobs.append(job)
    jobs.sort(key=lambda j: ORDER.index(j.dataset))
    results = []
    for j in jobs:
        where = j.table.sheet
        sheet_digest = digest if where is None else hashlib.sha256(digest.encode() + where.encode()).hexdigest()
        b, dup = _run_one(db, business_id, user_id, user_name, j.dataset, j.rows, file_name, where, sheet_digest, source, channel or j.channel)
        results.append({**out(b, duplicate=dup), "matchedBy": j.source, "format": j.format})
    return results
