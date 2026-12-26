"""Sales channels EcomMind knows about, and their API integration points.

No marketplace API adapter is implemented yet, so no channel is ever reported
as connected. Orders are recorded in EcomMind by the seller (or, later, by an
adapter). When an adapter is added, it registers in ADAPTERS and reads its
credentials from the environment variables listed here.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Optional


@dataclass(frozen=True)
class Channel:
    id: str
    name: str
    commission_pct: float  # of the order value; services/unit_economics.commission_rate says when it applies
    fixed_fee: int  # paise per order
    credential_env: tuple[str, ...] = field(default_factory=tuple)
    docs: str = ""
    shipping_per_unit: int = 45_00  # estimated, paise
    # Marketplaces that take their own shipping charge and the statutory TCS/TDS out of the payout.
    # On Shopify and Instagram the seller books the courier and no e-commerce operator deducts tax.
    deducts_shipping: bool = False
    deducts_tax: bool = False
    payout_days: int = 7  # payout expected this many days after delivery
    zero_commission_upto: Optional[int] = None  # paise: no commission on a unit sold at this price or less
    reviewed: Optional[date] = None  # when the commission default was last checked against the channel's own published fees


FEES_REVIEWED = date(2026, 12, 27)


# Default commissions, from each channel's public page on FEES_REVIEWED:
#   Amazon    0% up to and including ₹1,000 in most categories (sell.amazon.in/fees-and-pricing); 14.5% stands in for the
#             category rates above it, which run from about 3% to 16%.
#   Flipkart  0% below ₹1,000 in every category (seller.flipkart.com/fees-and-commission). Fashion pays 0% at any price:
#             set 0% on those listings. 12% stands in for the category rates.
#   Meesho    0% in every category (supplier.meesho.com/pricing).
#   Shopify   2% on the Basic plan with an outside payment gateway (shopify.com/pricing); the gateway's own charge isn't included.
# Instagram's rate hasn't been confirmed, so it has no review date. Fixed fees and shipping are rough estimates everywhere.
CHANNELS: dict[str, Channel] = {c.id: c for c in [
    Channel("amazon", "Amazon India", 14.5, 25_00, ("AMAZON_SP_API_CLIENT_ID", "AMAZON_SP_API_CLIENT_SECRET", "AMAZON_SP_API_REFRESH_TOKEN"),
            "Amazon Selling Partner API (Seller Central developer registration)", deducts_shipping=True, deducts_tax=True, payout_days=14,
            zero_commission_upto=1000_00, reviewed=FEES_REVIEWED),
    Channel("flipkart", "Flipkart", 12.0, 20_00, ("FLIPKART_APP_ID", "FLIPKART_APP_SECRET"), "Flipkart Marketplace Seller API",
            deducts_shipping=True, deducts_tax=True, payout_days=14, zero_commission_upto=999_99, reviewed=FEES_REVIEWED),
    Channel("meesho", "Meesho", 0.0, 5_00, ("MEESHO_SUPPLIER_API_KEY",), "Meesho supplier panel API access",
            deducts_shipping=True, deducts_tax=True, payout_days=14, reviewed=FEES_REVIEWED),
    Channel("shopify", "Shopify Storefront", 2.0, 0, ("SHOPIFY_STORE_DOMAIN", "SHOPIFY_ADMIN_API_TOKEN"), "Shopify Admin API custom app",
            reviewed=FEES_REVIEWED),
    Channel("instagram", "Instagram Shopping", 5.0, 0, ("META_COMMERCE_ACCESS_TOKEN", "META_CATALOG_ID"), "Meta Commerce Manager catalog API"),
]}

# channel id -> adapter that pushes listings / pulls orders. Empty until one is built.
ADAPTERS: dict[str, Callable[..., object]] = {}

SHIPPING_PER_UNIT = 45_00  # estimated, paise (each channel's default)
PACKAGING_PER_UNIT = 15_00
GST_PCT = 18.0  # included in the selling price
FEE_GST_PCT = 18.0  # GST a marketplace adds to its own fees (input credit for a GST-registered seller)
TCS_PCT = 0.5  # GST collected at source, on the sale value before GST (CGST Act s.52, since 10 Jul 2024)
TDS_PCT = 0.1  # income tax deducted at source on the gross sale (s.393 of the 2025 Act, formerly 194-O)


def credentials_present(ch: Channel) -> bool:
    return bool(ch.credential_env) and all(os.environ.get(v) for v in ch.credential_env)


def connection_status(ch: Channel) -> tuple[str, str]:
    if ch.id in ADAPTERS and credentials_present(ch):
        return "connected", "Synchronised through the marketplace API."
    if credentials_present(ch):
        return "credentials_only", "Credentials are set, but no API adapter for this channel is built yet. Orders are recorded in EcomMind."
    return "not_connected", "No marketplace API connected. Record orders from this channel in EcomMind."


def get(channel_id: str) -> Optional[Channel]:
    return CHANNELS.get(channel_id)
