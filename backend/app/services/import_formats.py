"""Export files that marketplaces and Shopify produce themselves, read without renaming any column.

Each format is recognised by its headers and turned into rows with our own column names. The Amazon and
Shopify headers come from their public documentation. Flipkart and Meesho don't publish theirs, so those
two follow commonly seen exports and may differ from a given file; the column-matching step on the
Import page covers any file that isn't recognised here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional


def slug(h: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(h or "").strip().lower()).strip("_")


def clean(v: str) -> str:
    """Exports protect long numbers and SKUs from Excel with quotes, a leading ' or a "SKU:" label."""
    v = v.strip().strip('"').strip()
    if v.startswith("'"):
        v = v[1:]
    return re.sub(r"^SKU:\s*", "", v, flags=re.IGNORECASE).strip()


@dataclass(frozen=True)
class Format:
    id: str
    label: str
    dataset: str
    channel: str
    needs: tuple[tuple[str, ...], ...]  # every group must have one of its headers in the file
    columns: dict[str, tuple[str, ...]]  # our column -> their headers, best first; a trailing * matches a prefix
    finish: Optional[Callable[[dict, dict], None]] = field(default=None)  # (our row, their row)


def _shopify_order(row: dict, raw: dict) -> None:
    shipped = "fulfilled" in raw.get("fulfillment_status", "").lower() and "unfulfilled" not in raw.get("fulfillment_status", "").lower()
    refunded = raw.get("financial_status", "").lower() in ("refunded", "voided")
    row["status"] = "cancelled" if raw.get("cancelled_at") or (refunded and not shipped) else "returned" if refunded else "shipped" if shipped else "pending"


FORMATS = [
    Format("amazon_orders", "Amazon order report", "orders", "amazon",
           (("amazon_order_id",), ("purchase_date",), ("sku",), ("quantity", "quantity_purchased")),
           {"order_id": ("amazon_order_id",), "date": ("purchase_date",), "sku": ("sku",), "units": ("quantity", "quantity_purchased"),
            "revenue": ("item_price",), "status": ("order_status", "item_status"), "payment_method": ("payment_method", "payment_method_details"),
            "pincode": ("ship_postal_code",), "city": ("ship_city",), "state": ("ship_state",)}),
    Format("amazon_returns", "Amazon FBA customer returns", "order_returns", "amazon",
           (("return_date",), ("order_id",), ("sku",), ("detailed_disposition", "fulfillment_center_id", "license_plate_number")),
           {"order_id": ("order_id",), "sku": ("sku",), "return_date": ("return_date",), "return_reason": ("reason",)}),
    Format("shopify_orders", "Shopify order export", "orders", "shopify",
           (("name",), ("created_at",), ("lineitem_sku",), ("lineitem_quantity",)),
           {"order_id": ("name",), "date": ("created_at",), "sku": ("lineitem_sku",), "units": ("lineitem_quantity",), "price": ("lineitem_price",),
            "discount": ("lineitem_discount",), "payment_method": ("payment_method",), "pincode": ("shipping_zip", "billing_zip"),
            "city": ("shipping_city", "billing_city"), "state": ("shipping_province_name", "shipping_province")}, _shopify_order),
    Format("shopify_payouts", "Shopify payout transactions", "settlements", "shopify",
           (("payout_date",), ("order",), ("amount",), ("fee",), ("net",)),
           {"order_id": ("order",), "net_payout": ("net",), "sale_amount": ("amount",), "commission": ("fee",), "settlement_date": ("payout_date",),
            "settlement_id": ("payout_id",)}),
    Format("flipkart_returns", "Flipkart returns report", "order_returns", "flipkart",
           (("return_id",), ("order_id",), ("return_type", "return_sub_type", "return_reason")),
           {"order_id": ("order_id",), "sku": ("sku",), "return_date": ("return_completion_date", "return_requested_date", "return_approval_date", "return_created_date"),
            "return_type": ("return_type",), "return_reason": ("return_reason", "return_sub_reason")}),
    Format("flipkart_orders", "Flipkart order report", "orders", "flipkart",
           (("order_item_id",), ("order_id",), ("sku",), ("quantity", "item_quantity"), ("order_date", "ordered_on")),
           {"order_id": ("order_id",), "date": ("order_date", "ordered_on"), "sku": ("sku",), "units": ("quantity", "item_quantity"),
            "revenue": ("final_invoice_amount*", "invoice_amount", "total_amount"), "price": ("selling_price_per_item", "selling_price"),
            "status": ("order_state", "order_item_status", "order_status"), "payment_method": ("payment_type", "payment_mode"),
            "pincode": ("pin_code", "customer_s_delivery_pincode", "pincode"), "city": ("city",), "state": ("state", "customer_s_delivery_state")}),
    Format("meesho_returns", "Meesho returns report", "order_returns", "meesho",
           (("sub_order_no", "suborder_number", "sub_order_number"), ("type_of_return", "return_type")),
           {"order_id": ("sub_order_no", "suborder_number", "sub_order_number"), "sku": ("sku",), "return_type": ("type_of_return", "return_type"),
            "return_date": ("return_created_date", "delivered_date", "return_date"), "return_reason": ("detailed_return_reason", "return_reason", "reason")}),
    Format("meesho_orders", "Meesho order report", "orders", "meesho",
           (("sub_order_no",), ("order_date",), ("sku",), ("quantity",)),
           {"order_id": ("sub_order_no",), "date": ("order_date",), "sku": ("sku",), "units": ("quantity",),
            "price": ("supplier_discounted_price*", "supplier_listed_price*"), "status": ("reason_for_credit_entry", "order_status"),
            "state": ("customer_state",), "pincode": ("customer_pincode", "pincode")}),
]
FILL_DOWN = {"shopify_orders": "name"}  # an order's details are only on its first line


def _pick(slugs: list[str], names: tuple[str, ...]) -> Optional[int]:
    for n in names:
        for i, s in enumerate(slugs):
            if s == n or (n.endswith("*") and s.startswith(n[:-1])):
                return i
    return None


def detect(headers: list) -> Optional[Format]:
    slugs = [slug(h) for h in headers]
    return next((f for f in FORMATS if all(_pick(slugs, group) is not None for group in f.needs)), None)


def columns(f: Format, headers: list) -> dict[str, int]:
    slugs = [slug(h) for h in headers]
    found = {ours: _pick(slugs, theirs) for ours, theirs in f.columns.items()}
    return {k: i for k, i in found.items() if i is not None}


def read(f: Format, headers: list, data: list[tuple[int, list[str]]]) -> list[dict[str, str]]:
    slugs, cols = [slug(h) for h in headers], columns(f, headers)
    key = slugs.index(FILL_DOWN[f.id]) if f.id in FILL_DOWN else None
    first: dict[str, list[str]] = {}
    out = []
    for n, cells in data:
        cells = [clean(cells[i]) if i < len(cells) else "" for i in range(len(slugs))]
        if key is not None:
            top = first.setdefault(cells[key], cells)
            cells = [c or (top[i] if not slugs[i].startswith("lineitem_") else "") for i, c in enumerate(cells)]
        row = {"_row": str(n), "channel": f.channel, **{k: cells[i] for k, i in cols.items()}}
        if f.finish:
            f.finish(row, dict(zip(slugs, cells)))
        if f.dataset == "settlements" and not row.get("order_id"):
            continue  # a payout or adjustment line that isn't about one order
        out.append(row)
    return out
