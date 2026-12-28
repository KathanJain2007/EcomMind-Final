"""SQLAlchemy models. Money is stored as integer paise (₹1 = 100), in 64-bit (BigInteger) columns:
a 32-bit column on Postgres would overflow at about ₹2.1 crore."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import (
    JSON, BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Stores UTC and always returns timezone-aware datetimes.

    SQLite has no timezone type, so without this a stored time comes back
    naive and serialises without an offset, and browsers then read UTC as
    local time (5.5 hours off in India).
    """
    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value


# --------------------------------------------------------------------------- accounts

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320))
    # Gmail ignores dots and +tags, so a.b+x@gmail.com and ab@gmail.com are one
    # mailbox. Uniqueness is enforced on this canonical form.
    email_canonical: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(120))
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    # Google's stable account ID ("sub"), set once the user signs in with Google. Unique via migration 9.
    google_sub: Mapped[Optional[str]] = mapped_column(String(64))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)

    business: Mapped[Optional["Business"]] = relationship(back_populates="owner", uselist=False, cascade="all, delete-orphan")


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class EmailVerification(Base):
    __tablename__ = "email_verifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    consumed: Mapped[bool] = mapped_column(Boolean, default=False)
    # "verify" proves the inbox at sign-up; "reset" is a forgot-password code;
    # "app" and "app_confirm" carry a Google sign-in to the desktop app (services/app_codes.py).
    purpose: Mapped[str] = mapped_column(String(12), default="verify")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class LoginAttempt(Base):
    """One password sign-in attempt, kept briefly to lock out password guessing."""
    __tablename__ = "login_attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    email_canonical: Mapped[str] = mapped_column(String(320), index=True)
    ip: Mapped[str] = mapped_column(String(64), index=True)
    success: Mapped[bool] = mapped_column(Boolean, default=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class Business(Base):
    __tablename__ = "businesses"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    category: Mapped[Optional[str]] = mapped_column(String(80))
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    channel: Mapped[Optional[str]] = mapped_column(String(40))
    business_type: Mapped[Optional[str]] = mapped_column(String(60))
    onboarded: Mapped[bool] = mapped_column(Boolean, default=False)
    demo_loaded: Mapped[bool] = mapped_column(Boolean, default=False)
    agent_status: Mapped[str] = mapped_column(String(12), default="active")
    plan: Mapped[str] = mapped_column(String(40), default="Growth Plan")

    # Business location (from Google Places when verified)
    location_text: Mapped[Optional[str]] = mapped_column(String(300))
    location_place_id: Mapped[Optional[str]] = mapped_column(String(300))
    location_lat: Mapped[Optional[float]] = mapped_column(Float)
    location_lng: Mapped[Optional[float]] = mapped_column(Float)
    location_city: Mapped[Optional[str]] = mapped_column(String(120))
    location_state: Mapped[Optional[str]] = mapped_column(String(120))
    location_country: Mapped[Optional[str]] = mapped_column(String(120))
    location_verified: Mapped[bool] = mapped_column(Boolean, default=False)

    # GSTIN. services/gst_check.py lists the statuses and fills the gst_ columns from GST records.
    gstin: Mapped[Optional[str]] = mapped_column(String(15), unique=True)
    gstin_status: Mapped[Optional[str]] = mapped_column(String(32))  # format_validated | active | inactive | not_found
    gstin_updated_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    gst_record_status: Mapped[Optional[str]] = mapped_column(String(40))  # as GST records word it
    gst_legal_name: Mapped[Optional[str]] = mapped_column(String(200))
    gst_trade_name: Mapped[Optional[str]] = mapped_column(String(200))
    gst_taxpayer_type: Mapped[Optional[str]] = mapped_column(String(60))
    gst_checked_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    gst_confirmed_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())  # the seller said this registration is theirs

    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)

    owner: Mapped[User] = relationship(back_populates="business")


# --------------------------------------------------------------------------- catalogue + sales

class Product(Base):
    __tablename__ = "products"
    __table_args__ = (UniqueConstraint("business_id", "sku"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    sku: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(80))
    price: Mapped[int] = mapped_column(BigInteger)  # paise
    cost: Mapped[int] = mapped_column(BigInteger)  # paise
    stock: Mapped[int] = mapped_column(BigInteger)
    avg_daily_sales: Mapped[float] = mapped_column(Float)
    return_rate: Mapped[float] = mapped_column(Float, default=0.05)
    icon: Mapped[str] = mapped_column(String(40), default="package")
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    # single: one catalogue price everywhere · custom: the seller set prices per channel ·
    # equal_margin: channel prices aim at target_net_margin_pct on every channel
    channel_pricing: Mapped[str] = mapped_column(String(16), default="single")
    target_net_margin_pct: Mapped[Optional[float]] = mapped_column(Float)
    # simple: has stock of its own · bundle: stock and cost are worked out from its components (bundle_items)
    kind: Mapped[str] = mapped_column(String(12), default="simple")
    # Products that are versions of one item (sizes, colours) share a group; options say how they differ.
    variant_group: Mapped[Optional[str]] = mapped_column(String(80), index=True)
    variant_options: Mapped[Optional[dict]] = mapped_column(JSON)
    hsn_code: Mapped[Optional[str]] = mapped_column(String(8))
    gst_rate: Mapped[float] = mapped_column(Float, default=18.0)  # percent, included in the selling price
    image_id: Mapped[Optional[str]] = mapped_column(String(40))  # stored_files.id
    # One unit, packed: grams and whole centimetres. NULL = not entered, so a courier's price can't be worked out.
    weight_g: Mapped[Optional[int]] = mapped_column(Integer)
    length_cm: Mapped[Optional[int]] = mapped_column(Integer)
    width_cm: Mapped[Optional[int]] = mapped_column(Integer)
    height_cm: Mapped[Optional[int]] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class BundleItem(Base):
    """One component of a bundle: selling the bundle takes ``quantity`` units of it."""
    __tablename__ = "bundle_items"
    __table_args__ = (UniqueConstraint("business_id", "bundle_sku", "component_sku"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    bundle_sku: Mapped[str] = mapped_column(String(40), index=True)
    component_sku: Mapped[str] = mapped_column(String(40), index=True)
    quantity: Mapped[int] = mapped_column(Integer)


class StockLocation(Base):
    """A place that holds stock besides the main warehouse.

    The main warehouse has no row: it holds whatever part of ``products.stock`` isn't in ``stock_levels``."""
    __tablename__ = "stock_locations"
    __table_args__ = (UniqueConstraint("business_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(12))  # own | fba (sells on Amazon only) | flipkart (sells on Flipkart only)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class StockLevel(Base):
    __tablename__ = "stock_levels"
    __table_args__ = (UniqueConstraint("location_id", "sku"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("stock_locations.id", ondelete="CASCADE"), index=True)
    sku: Mapped[str] = mapped_column(String(40), index=True)
    quantity: Mapped[int] = mapped_column(BigInteger, default=0)


class StoredFile(Base):
    """A small upload kept in the database: product images and dispute evidence."""
    __tablename__ = "stored_files"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # product_image | evidence
    ref: Mapped[str] = mapped_column(String(40), index=True)  # SKU or escrow id
    file_name: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(40))
    size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class SalesDaily(Base):
    __tablename__ = "sales_daily"
    __table_args__ = (UniqueConstraint("business_id", "day", "sku"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    sku: Mapped[str] = mapped_column(String(40))
    units: Mapped[int] = mapped_column(BigInteger)
    orders: Mapped[int] = mapped_column(BigInteger)
    revenue: Mapped[int] = mapped_column(BigInteger)  # paise


class SalesChannelDaily(Base):
    """How one day's sales of a SKU split across channels.

    ``sales_daily`` keeps the day's total; these rows say where it came from. Any part of the total
    without a row here is reported as "Unassigned" (e.g. an import without a channel column)."""
    __tablename__ = "sales_channel_daily"
    __table_args__ = (UniqueConstraint("business_id", "day", "sku", "channel"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    sku: Mapped[str] = mapped_column(String(40))
    channel: Mapped[str] = mapped_column(String(16))  # amazon | flipkart | meesho | shopify | instagram
    units: Mapped[int] = mapped_column(BigInteger)
    orders: Mapped[int] = mapped_column(BigInteger)
    revenue: Mapped[int] = mapped_column(BigInteger)  # paise


class FestivalEvent(Base):
    """One dated event in a seller's festival calendar (copied from the network calendar, then editable)."""
    __tablename__ = "festival_events"
    __table_args__ = (UniqueConstraint("business_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(60))  # e.g. diwali-2027; seller-added events get a generated key
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))  # festival | sale | season | occasion
    start_date: Mapped[date] = mapped_column(Date, index=True)
    end_date: Mapped[date] = mapped_column(Date)
    regions: Mapped[list] = mapped_column(JSON, default=list)
    categories: Mapped[list] = mapped_column(JSON, default=list)
    demand_multiplier: Mapped[float] = mapped_column(Float, default=1.0)
    source: Mapped[str] = mapped_column(String(200))
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)  # False = estimated date
    edited_by_seller: Mapped[bool] = mapped_column(Boolean, default=False)
    campaign_applied_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ReturnStat(Base):
    __tablename__ = "return_stats"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    pincode: Mapped[str] = mapped_column(String(10))
    city: Mapped[str] = mapped_column(String(80))
    sku: Mapped[str] = mapped_column(String(40))
    orders: Mapped[int] = mapped_column(Integer)
    returns: Mapped[int] = mapped_column(Integer)


class CompetitorPrice(Base):
    __tablename__ = "competitor_prices"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    sku: Mapped[str] = mapped_column(String(40))
    channel: Mapped[str] = mapped_column(String(40))
    price: Mapped[int] = mapped_column(BigInteger)  # paise


# --------------------------------------------------------------------------- network (shared)

class LogisticsQuote(Base):
    __tablename__ = "logistics_quotes"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    courier: Mapped[str] = mapped_column(String(60))
    service: Mapped[str] = mapped_column(String(60))
    cost_per_500g: Mapped[int] = mapped_column(BigInteger)  # paise
    eta_days: Mapped[int] = mapped_column(Integer)
    rating: Mapped[float] = mapped_column(Float)
    cod: Mapped[bool] = mapped_column(Boolean)
    # NULL = shared network quote; set = imported by that seller and visible only to them
    business_id: Mapped[Optional[int]] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)


class ServiceAgent(Base):
    __tablename__ = "service_agents"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    type: Mapped[str] = mapped_column(String(20))
    operation: Mapped[str] = mapped_column(String(40))
    price_per_call: Mapped[int] = mapped_column(BigInteger)  # paise
    unit: Mapped[str] = mapped_column(String(40))
    rating: Mapped[float] = mapped_column(Float)
    # Authoritative, network-wide count of successful executions.
    calls_served: Mapped[int] = mapped_column(Integer, default=0)
    availability: Mapped[str] = mapped_column(String(12), default="Online")
    latency: Mapped[str] = mapped_column(String(20))
    capabilities: Mapped[list] = mapped_column(JSON, default=list)
    description: Mapped[str] = mapped_column(Text)
    icon: Mapped[str] = mapped_column(String(40))


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    agent_id: Mapped[str] = mapped_column(String(40))
    location: Mapped[str] = mapped_column(String(80))
    rating: Mapped[float] = mapped_column(Float)
    reviews: Mapped[int] = mapped_column(Integer)
    verified: Mapped[bool] = mapped_column(Boolean)
    # True when the supplier agent answers RFQs automatically. Otherwise an RFQ
    # waits in "awaiting supplier response" until a real reply arrives.
    auto_respond: Mapped[bool] = mapped_column(Boolean, default=True)
    # NULL = supplier on the shared network; set = a seller's own supplier from an import
    business_id: Mapped[Optional[int]] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)


class SupplierQuote(Base):
    __tablename__ = "supplier_quotes"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"), index=True)
    sku: Mapped[str] = mapped_column(String(40))
    unit_price: Mapped[int] = mapped_column(BigInteger)  # paise
    floor_price: Mapped[int] = mapped_column(BigInteger)  # paise, private to the supplier agent
    delivery_days: Mapped[int] = mapped_column(Integer)
    moq: Mapped[int] = mapped_column(BigInteger)
    available: Mapped[int] = mapped_column(BigInteger)
    valid_till: Mapped[date] = mapped_column(Date)
    # NULL = the supplier agent's network quote; set = a quote the seller imported (private to them)
    business_id: Mapped[Optional[int]] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(16), default="network")  # network | import
    updated_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())


# --------------------------------------------------------------------------- money + agents

class Mandate(Base):
    __tablename__ = "mandates"

    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True)
    daily_budget: Mapped[int] = mapped_column(BigInteger, default=75_000_00)
    max_order_value: Mapped[int] = mapped_column(BigInteger, default=60_000_00)
    max_per_call_cost: Mapped[int] = mapped_column(BigInteger, default=10_00)
    wallet_daily_limit: Mapped[int] = mapped_column(BigInteger, default=1_000_00)
    max_price_change_pct: Mapped[float] = mapped_column(Float, default=10)
    min_gross_margin_pct: Mapped[float] = mapped_column(Float, default=15)
    auto_pause_return_pct: Mapped[float] = mapped_column(Float, default=25)
    auto_purchasing: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_negotiation: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_repricing: Mapped[bool] = mapped_column(Boolean, default=False)
    approval_above_limit: Mapped[bool] = mapped_column(Boolean, default=True)
    agents_paused: Mapped[bool] = mapped_column(Boolean, default=False)
    # Repricing policy. pricing_mode: manual | recommendation | autonomous
    # (auto_repricing is kept equal to pricing_mode == "autonomous").
    max_discount_pct: Mapped[float] = mapped_column(Float, default=25)
    pricing_mode: Mapped[str] = mapped_column(String(16), default="recommendation")
    # 1 advisory · 2 approval-based · 3 restricted autonomous (agent actions inside the mandate run on their own)
    autonomy_level: Mapped[int] = mapped_column(Integer, default=2)
    # Replenishment: chance of not running out before a reorder arrives (sets safety stock).
    service_level_pct: Mapped[float] = mapped_column(Float, default=95)
    # Pricing guardrail on channel net margin (after GST, fees, shipping, packaging and returns).
    min_net_margin_pct: Mapped[float] = mapped_column(Float, default=8)
    charm_pricing: Mapped[bool] = mapped_column(Boolean, default=True)  # suggested prices end in 9
    # COD orders with a risk score from here up wait for the customer's confirmation before dispatch.
    cod_confirm_score: Mapped[int] = mapped_column(Integer, default=60)
    # Escrow pays the supplier this many days after the goods were checked in, unless there's a dispute.
    escrow_auto_release_days: Mapped[int] = mapped_column(Integer, default=5)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class WalletTxn(Base):
    __tablename__ = "wallet_txns"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    time: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    counterparty: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(24))  # service_call | topup | logistics | escrow_lock | escrow_release | refund
    amount: Mapped[int] = mapped_column(BigInteger)  # paise, negative = debit
    status: Mapped[str] = mapped_column(String(16))
    signature: Mapped[str] = mapped_column(String(80))
    memo: Mapped[str] = mapped_column(String(300))
    ref: Mapped[Optional[str]] = mapped_column(String(40))
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(80))
    # Money moved by this entry when it differs from the wallet effect, e.g. an
    # escrow release pays the supplier from escrow (wallet effect 0).
    gross_amount: Mapped[Optional[int]] = mapped_column(BigInteger)


class Escrow(Base):
    """Funds held for one agreed negotiation until delivery.

    pending -> locked -> dispatched -> delivered -> released
    pending -> cancelled;  locked | dispatched -> refunded
    delivered -> disputed -> released | refunded

    Only units that pass the quality check are paid for: settling pays ``paid_amount`` to the supplier
    and returns ``refunded_amount`` to the wallet, and the two always add up to ``amount``.
    """
    __tablename__ = "escrows"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    negotiation_id: Mapped[str] = mapped_column(ForeignKey("negotiations.id", ondelete="CASCADE"), unique=True)
    rfq_id: Mapped[str] = mapped_column(String(40))
    buyer_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"))
    supplier_name: Mapped[str] = mapped_column(String(120))
    sku: Mapped[str] = mapped_column(String(40))
    product_name: Mapped[str] = mapped_column(String(160))
    quantity: Mapped[int] = mapped_column(BigInteger)
    unit_price: Mapped[int] = mapped_column(BigInteger)  # paise
    amount: Mapped[int] = mapped_column(BigInteger)  # paise
    status: Mapped[str] = mapped_column(String(16), index=True)
    status_note: Mapped[Optional[str]] = mapped_column(String(300))
    courier: Mapped[Optional[str]] = mapped_column(String(80))
    tracking_id: Mapped[Optional[str]] = mapped_column(String(80))
    refund_reason: Mapped[Optional[str]] = mapped_column(String(300))
    # Goods receipt. NULL on orders from before receipts were recorded: they count as complete.
    received_qty: Mapped[Optional[int]] = mapped_column(BigInteger)
    passed_qty: Mapped[Optional[int]] = mapped_column(BigInteger)
    receipt_note: Mapped[Optional[str]] = mapped_column(String(300))
    auto_release_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime(), index=True)  # also the end of the dispute window
    paid_amount: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise
    refunded_amount: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise
    lock_txn_id: Mapped[Optional[str]] = mapped_column(String(40))
    settle_txn_id: Mapped[Optional[str]] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    locked_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    dispatched_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    delivered_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    released_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    refunded_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())


class EscrowDispute(Base):
    """The seller's claim against a delivery, raised before the escrow pays out."""
    __tablename__ = "escrow_disputes"

    escrow_id: Mapped[str] = mapped_column(ForeignKey("escrows.id", ondelete="CASCADE"), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    reason: Mapped[str] = mapped_column(String(24))
    detail: Mapped[str] = mapped_column(String(1000))
    claim_amount: Mapped[int] = mapped_column(BigInteger)  # paise, on top of the refund for units that failed or never came
    agreed_amount: Mapped[Optional[int]] = mapped_column(BigInteger)
    resolution_note: Mapped[Optional[str]] = mapped_column(String(500))
    opened_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())


class PriceChange(Base):
    """Every applied change to a product's selling price."""
    __tablename__ = "price_changes"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    sku: Mapped[str] = mapped_column(String(40), index=True)
    product_name: Mapped[str] = mapped_column(String(160))
    old_price: Mapped[int] = mapped_column(BigInteger)  # paise
    new_price: Mapped[int] = mapped_column(BigInteger)  # paise
    pct_change: Mapped[float] = mapped_column(Float)
    margin_pct: Mapped[float] = mapped_column(Float)  # gross margin at the new price
    reason: Mapped[str] = mapped_column(String(300))
    source: Mapped[str] = mapped_column(String(16))  # seller | agent | festival | approval
    actor: Mapped[str] = mapped_column(String(80))
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    seller_override: Mapped[bool] = mapped_column(Boolean, default=False)  # applied outside the mandate with explicit approval
    safeguards: Mapped[dict] = mapped_column(JSON)
    ref: Mapped[Optional[str]] = mapped_column(String(40))  # campaign / approval that caused it
    channel: Mapped[Optional[str]] = mapped_column(String(20))  # NULL = the catalogue price
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class MarketplaceListing(Base):
    """A product offered on a sales channel. Stock always comes from the product, so every
    channel sells from one pool. The price is the catalogue price unless the channel has its own."""
    __tablename__ = "marketplace_listings"
    __table_args__ = (UniqueConstraint("business_id", "channel", "sku"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    sku: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(200))
    mrp: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise
    price: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise; NULL = sells at the catalogue price
    commission_pct: Mapped[Optional[float]] = mapped_column(Float)  # this listing's own rate at any price; NULL = the channel's rule
    commission_source: Mapped[Optional[str]] = mapped_column(String(12))  # channel = the rate is the marketplace's own estimate; NULL = the seller's
    status: Mapped[str] = mapped_column(String(12), default="active")  # active | paused
    external_listing_id: Mapped[Optional[str]] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class MarketplaceOrder(Base):
    """A customer order on a sales channel. Stock is taken when it is created."""
    __tablename__ = "marketplace_orders"
    __table_args__ = (UniqueConstraint("business_id", "idempotency_key"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20), index=True)
    listing_id: Mapped[str] = mapped_column(String(40))
    sku: Mapped[str] = mapped_column(String(40), index=True)
    product_name: Mapped[str] = mapped_column(String(160))
    quantity: Mapped[int] = mapped_column(BigInteger)
    unit_price: Mapped[int] = mapped_column(BigInteger)  # paise, the product price when ordered
    unit_cost: Mapped[int] = mapped_column(BigInteger)
    gross_amount: Mapped[int] = mapped_column(BigInteger)
    commission: Mapped[int] = mapped_column(BigInteger)  # includes the fixed fee
    fixed_fee: Mapped[Optional[int]] = mapped_column(BigInteger)  # NULL on orders recorded before it was kept apart
    shipping_cost: Mapped[int] = mapped_column(BigInteger)
    # Set once a courier booked through EcomMind replaced the estimate: what shipping_cost was before. NULL = it is an estimate.
    shipping_estimate: Mapped[Optional[int]] = mapped_column(BigInteger)
    packaging_cost: Mapped[int] = mapped_column(BigInteger)
    tax_amount: Mapped[int] = mapped_column(BigInteger)  # GST included in the price
    net_profit: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(12), index=True)  # confirmed | dispatched | delivered | cancelled | returned | rto
    sale_day: Mapped[date] = mapped_column(Date)  # India date the sale was counted in sales_daily
    customer_city: Mapped[Optional[str]] = mapped_column(String(80))
    customer_state: Mapped[Optional[str]] = mapped_column(String(80))
    customer_pincode: Mapped[Optional[str]] = mapped_column(String(10))
    external_order_id: Mapped[Optional[str]] = mapped_column(String(80))
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    dispatched_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    delivered_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    returned_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    rto_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    payment_method: Mapped[Optional[str]] = mapped_column(String(8))  # prepaid | cod; NULL = not stated
    risk_score: Mapped[Optional[int]] = mapped_column(Integer)  # 0-100, when the order was recorded
    risk_reasons: Mapped[Optional[list]] = mapped_column(JSON)
    confirmation: Mapped[Optional[str]] = mapped_column(String(12))  # needed | confirmed; NULL = not required
    # Where its units came from: [{sku, locationId, quantity}]. NULL on older orders (main warehouse) and imported ones.
    stock_taken: Mapped[Optional[list]] = mapped_column(JSON)
    origin: Mapped[str] = mapped_column(String(12), default="recorded")  # recorded | import (never changes stock) | live (from a connected channel)
    outside_id: Mapped[Optional[str]] = mapped_column(String(120), index=True)  # the connected channel's own id for the whole order
    outside_items: Mapped[Optional[list]] = mapped_column(JSON)  # the channel's ids of the things sold, kept if one is linked elsewhere later
    outside_updated_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())  # an older copy of the order never overwrites a newer one
    fulfilled_by: Mapped[Optional[str]] = mapped_column(String(8))  # channel = shipped from the marketplace's warehouse; NULL = by the seller
    issue: Mapped[Optional[str]] = mapped_column(String(20))  # oversold: sold on the channel with no unit left here
    stock_units: Mapped[Optional[int]] = mapped_column(BigInteger)  # live orders: units of this product it holds from stock now
    returned_units: Mapped[Optional[int]] = mapped_column(BigInteger)  # units back so far, on an order that isn't fully returned
    refunded_amount: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise the channel says was refunded
    outside_returns: Mapped[Optional[dict]] = mapped_column(JSON)  # returns reported apart from the order, by their own id


class CourierAccount(Base):
    """One seller's own Shiprocket account (services/shipping.py). The sign-in is encrypted: Shiprocket's access ends after
    ten days and can only be renewed by signing in again. Courier charges are paid from the seller's wallet there."""
    __tablename__ = "courier_accounts"

    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(12), default="disconnected")  # active | reconnect | disconnected
    login_enc: Mapped[Optional[str]] = mapped_column(Text)
    token_enc: Mapped[Optional[str]] = mapped_column(Text)
    token_expires_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    login_hint: Mapped[Optional[str]] = mapped_column(String(80))  # a***@shop.in
    pickup_name: Mapped[Optional[str]] = mapped_column(String(80))  # what Shiprocket calls the pickup address
    pickup_pincode: Mapped[Optional[str]] = mapped_column(String(6))
    pickup_city: Mapped[Optional[str]] = mapped_column(String(80))
    hook_hash: Mapped[Optional[str]] = mapped_column(String(64), index=True)  # of the token Shiprocket sends with its updates
    tries: Mapped[int] = mapped_column(Integer, default=0)  # sign-ins since tried_at, so nobody can guess passwords through us
    tried_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    connected_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    last_error: Mapped[Optional[str]] = mapped_column(String(300))


class Shipment(Base):
    """One parcel for one customer order, from the address being typed to delivery. ``open_key`` names the order while the
    parcel stands and is unique, so an order can never have two bookings; cancelling clears it. The customer's name, address
    and number are encrypted and are deleted as soon as the courier is booked, because Shiprocket has them from then on."""
    __tablename__ = "shipments"
    __table_args__ = (UniqueConstraint("business_id", "open_key"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    open_key: Mapped[Optional[str]] = mapped_column(String(150))
    channel: Mapped[str] = mapped_column(String(20))
    order_id: Mapped[str] = mapped_column(String(40), index=True)
    order_ids: Mapped[list] = mapped_column(JSON)  # every row of the order in this parcel: a Shopify order can have several
    # draft | approval | ready | booking (asked for, answer not known yet) | booked | cancelling | cancelled
    state: Mapped[str] = mapped_column(String(12), default="draft", index=True)
    # How far a booked parcel is: waiting | moving | out | attempt | coming_back | delivered | back | lost
    stage: Mapped[Optional[str]] = mapped_column(String(12))
    label: Mapped[Optional[str]] = mapped_column(String(60))  # the courier's latest status in its own words
    address_enc: Mapped[Optional[str]] = mapped_column(Text)
    phone_last4: Mapped[Optional[str]] = mapped_column(String(4))
    city: Mapped[Optional[str]] = mapped_column(String(80))
    pincode: Mapped[Optional[str]] = mapped_column(String(6))
    weight_g: Mapped[Optional[int]] = mapped_column(Integer)
    length_cm: Mapped[Optional[int]] = mapped_column(Integer)
    width_cm: Mapped[Optional[int]] = mapped_column(Integer)
    height_cm: Mapped[Optional[int]] = mapped_column(Integer)
    payment: Mapped[Optional[str]] = mapped_column(String(8))  # prepaid | cod
    parcel_value: Mapped[int] = mapped_column(BigInteger, default=0)  # paise; for a cash order, what the courier collects
    eway_bill: Mapped[Optional[str]] = mapped_column(String(14))
    unconfirmed: Mapped[bool] = mapped_column(Boolean, default=False)  # the seller chose to send a cash order nobody confirmed
    courier_id: Mapped[Optional[int]] = mapped_column(Integer)
    courier_name: Mapped[Optional[str]] = mapped_column(String(80))
    quoted_price: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise: the price the seller agreed to, never exceeded
    charge_amount: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise: what Shiprocket took
    agreed_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    attempt: Mapped[int] = mapped_column(Integer, default=0)  # each booking attempt is a new order at Shiprocket
    outside_order: Mapped[Optional[str]] = mapped_column(String(40))
    outside_shipment: Mapped[Optional[str]] = mapped_column(String(40))
    awb: Mapped[Optional[str]] = mapped_column(String(40), index=True)
    track_url: Mapped[Optional[str]] = mapped_column(String(300))
    pickup: Mapped[Optional[str]] = mapped_column(String(8))  # wanted | asked | failed
    pickup_on: Mapped[Optional[str]] = mapped_column(String(20))
    error: Mapped[Optional[str]] = mapped_column(String(300))  # in plain words
    tries: Mapped[int] = mapped_column(Integer, default=0)
    next_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime(), index=True)  # when the next step is due
    busy_until: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())  # one step at a time
    last_event_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())  # an older courier update never overwrites a newer one
    checked_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    booked_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    closed_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class WhatsAppSettings(Base):
    """How one seller lets EcomMind ask customers about risky cash orders. Everything is off until they turn it on."""
    __tablename__ = "whatsapp_settings"

    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    language: Mapped[str] = mapped_column(String(4), default="en")  # en | hi
    auto_cancel: Mapped[bool] = mapped_column(Boolean, default=False)  # a customer's "Cancel" cancels the order without asking the seller
    send_from: Mapped[int] = mapped_column(Integer, default=9)  # India hours: messages leave from this hour ...
    send_to: Mapped[int] = mapped_column(Integer, default=20)  # ... until this one
    daily_messages: Mapped[int] = mapped_column(Integer, default=50)  # messages
    monthly_limit: Mapped[int] = mapped_column(BigInteger, default=50_00)  # paise
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class CustomerAsk(Base):
    """Asking one customer whether they want their cash order. ``order_id`` is the order, or the first of the rows of a
    Shopify order with several products (they share ``outside_id``). The phone number is encrypted and is deleted,
    with its hash and last digits, 30 days after the order closes."""
    __tablename__ = "customer_asks"
    __table_args__ = (UniqueConstraint("business_id", "order_id"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("marketplace_orders.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    outside_id: Mapped[Optional[str]] = mapped_column(String(120))
    # looking (for the number) | waiting (to be sent) | asked | reminded | confirmed | cancel_asked | cancelled | back (with the seller) | closed
    state: Mapped[str] = mapped_column(String(12), index=True)
    reason: Mapped[Optional[str]] = mapped_column(String(16))  # why it went back to the seller
    item: Mapped[str] = mapped_column(String(160), default="")
    amount: Mapped[int] = mapped_column(BigInteger, default=0)  # paise to pay on delivery
    agreed: Mapped[bool] = mapped_column(Boolean, default=False)
    agreed_how: Mapped[Optional[str]] = mapped_column(String(12))  # where the customer agreed to be messaged
    phone_enc: Mapped[Optional[str]] = mapped_column(Text)
    phone_hash: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    phone_last4: Mapped[Optional[str]] = mapped_column(String(4))
    person_hash: Mapped[Optional[str]] = mapped_column(String(64), index=True)  # of WhatsApp's own id for them, which can come without a number
    tries: Mapped[int] = mapped_column(Integer, default=0)
    next_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime(), index=True)  # when the next step is due
    asked_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    answer: Mapped[Optional[str]] = mapped_column(String(8))  # confirm | cancel
    answered_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    late_answer: Mapped[bool] = mapped_column(Boolean, default=False)  # they answered again once it was too late
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class WhatsAppMessage(Base):
    """One message sent. It never holds the number or the text."""
    __tablename__ = "whatsapp_messages"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    ask_id: Mapped[Optional[str]] = mapped_column(ForeignKey("customer_asks.id", ondelete="CASCADE"), index=True)  # NULL = a test
    kind: Mapped[str] = mapped_column(String(10))  # ask | reminder | test
    language: Mapped[str] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(10), default="sending")  # sending (no answer from WhatsApp yet) | sent | delivered | read | failed
    outside_id: Mapped[Optional[str]] = mapped_column(String(200), unique=True)  # WhatsApp's own id
    cost: Mapped[int] = mapped_column(BigInteger, default=0)  # paise, estimated from WhatsApp's price list
    error_code: Mapped[Optional[int]] = mapped_column(Integer)
    answer: Mapped[Optional[str]] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())


class WhatsAppOptOut(Base):
    """Someone who told EcomMind's number to stop. It applies to every shop, and holds no number, only a keyed hash."""
    __tablename__ = "whatsapp_opt_outs"

    person_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ChannelConnection(Base):
    """One seller's own account on one sales channel. The tokens are encrypted (services/token_box.py), and
    columns ending in _enc or _hash are never exported."""
    __tablename__ = "channel_connections"
    __table_args__ = (UniqueConstraint("business_id", "channel"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    shop_id: Mapped[str] = mapped_column(String(160), index=True)
    shop_name: Mapped[str] = mapped_column(String(160), default="")
    access_token_enc: Mapped[Optional[str]] = mapped_column(Text)
    refresh_token_enc: Mapped[Optional[str]] = mapped_column(Text)
    token_expires_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    refresh_expires_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    scopes: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="active", index=True)  # active | reconnect | disconnected
    push_stock: Mapped[bool] = mapped_column(Boolean, default=False)  # "Update my store": off until the seller turns it on
    push_price: Mapped[bool] = mapped_column(Boolean, default=False)
    connected_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)  # orders placed before this never change stock
    details: Mapped[Optional[dict]] = mapped_column(JSON)  # what the adapter needs to remember, such as a location id. Never secrets
    orders_since: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())  # orders changed before this are already in
    checked_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())  # when every listing was last compared
    progress: Mapped[Optional[dict]] = mapped_column(JSON)  # where an unfinished sync picks up
    last_sync_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    next_sync_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime(), index=True)
    busy_until: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())  # one sync at a time per connection
    last_error: Mapped[Optional[str]] = mapped_column(String(300))  # in plain words
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ChannelAuthState(Base):
    """A connection being authorised: the one-time value the channel must send back."""
    __tablename__ = "channel_auth_states"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    shop_id: Mapped[str] = mapped_column(String(160), default="")
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    want_price: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[str] = mapped_column(ForeignKey("channel_connections.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    trigger: Mapped[str] = mapped_column(String(12))  # manual | schedule | change (an event, or stock or a price that changed here)
    status: Mapped[str] = mapped_column(String(12), default="running")  # running | completed | partial | failed
    counts: Mapped[Optional[dict]] = mapped_column(JSON)
    error: Mapped[Optional[str]] = mapped_column(String(300))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())


class WebhookEvent(Base):
    """An event a channel sent. Its outside id is unique, so the same event sent twice does nothing.
    Only the ids inside it are kept, never the customer details it may carry."""
    __tablename__ = "webhook_events"
    __table_args__ = (UniqueConstraint("channel", "event_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[str] = mapped_column(ForeignKey("channel_connections.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    event_id: Mapped[str] = mapped_column(String(120))
    topic: Mapped[str] = mapped_column(String(60))
    data: Mapped[Optional[dict]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(12), default="waiting", index=True)  # waiting | done | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    done_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())


class ChannelItem(Base):
    """One thing for sale on a connected channel, and the product here that the seller says it is."""
    __tablename__ = "channel_items"
    __table_args__ = (UniqueConstraint("connection_id", "item_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[str] = mapped_column(ForeignKey("channel_connections.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    item_id: Mapped[str] = mapped_column(String(120))  # the channel's id for it
    outside_sku: Mapped[str] = mapped_column(String(120), default="")
    title: Mapped[str] = mapped_column(String(200), default="")
    sku: Mapped[Optional[str]] = mapped_column(String(40), index=True)  # our product; NULL = not linked yet
    ignored: Mapped[bool] = mapped_column(Boolean, default=False)
    fulfilled_by: Mapped[Optional[str]] = mapped_column(String(8))  # channel = its stock is in the marketplace's warehouse
    price: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise, on the channel when last checked
    quantity: Mapped[Optional[int]] = mapped_column(BigInteger)  # on the channel when last checked
    our_price: Mapped[Optional[int]] = mapped_column(BigInteger)  # ours at that same moment, for the comparison
    our_quantity: Mapped[Optional[int]] = mapped_column(BigInteger)
    data: Mapped[Optional[dict]] = mapped_column(JSON)  # what the adapter needs to update it
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ChannelPush(Base):
    """A product whose stock or price has to be sent to a channel. What is sent is worked out when it is sent."""
    __tablename__ = "channel_pushes"
    __table_args__ = (UniqueConstraint("connection_id", "kind", "sku"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[str] = mapped_column(ForeignKey("channel_connections.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # stock | price
    sku: Mapped[str] = mapped_column(String(40))
    revision: Mapped[int] = mapped_column(Integer, default=1)  # grows with every change, so one made mid-send isn't lost
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_try_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    last_error: Mapped[Optional[str]] = mapped_column(String(300))


class HeldOrder(Base):
    """An outside order line for something that isn't linked to a product yet. It is taken in once it is linked."""
    __tablename__ = "held_orders"
    __table_args__ = (UniqueConstraint("connection_id", "outside_id", "item_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[str] = mapped_column(ForeignKey("channel_connections.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    outside_id: Mapped[str] = mapped_column(String(120))
    order_ref: Mapped[str] = mapped_column(String(80))
    item_id: Mapped[str] = mapped_column(String(120))
    title: Mapped[str] = mapped_column(String(200), default="")
    data: Mapped[dict] = mapped_column(JSON)  # the order with only this item's lines
    placed_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class PincodeRule(Base):
    """What to do with cash-on-delivery orders to a pincode, or to every pincode starting with a prefix."""
    __tablename__ = "pincode_rules"
    __table_args__ = (UniqueConstraint("business_id", "prefix"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    prefix: Mapped[str] = mapped_column(String(6))
    action: Mapped[str] = mapped_column(String(12))  # prepaid_only | confirm
    note: Mapped[Optional[str]] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class DeliveryIssue(Base):
    """A failed delivery attempt (NDR: non-delivery report) and what was decided about it."""
    __tablename__ = "delivery_issues"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("marketplace_orders.id", ondelete="CASCADE"), index=True)
    attempt: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(24))
    note: Mapped[Optional[str]] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)  # open | reattempt | failed | delivered | rto | cancelled
    next_attempt_on: Mapped[Optional[date]] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())


class ChannelFee(Base):
    """A seller's own fee rates on one channel. Without a row, the published estimates apply."""
    __tablename__ = "channel_fees"
    __table_args__ = (UniqueConstraint("business_id", "channel"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    commission_pct: Mapped[float] = mapped_column(Float)
    zero_commission_upto: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise; NULL = the channel's default, 0 = switched off
    fixed_fee: Mapped[int] = mapped_column(BigInteger)  # paise per order
    shipping_per_unit: Mapped[int] = mapped_column(BigInteger)  # paise
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class SettlementLine(Base):
    """What a marketplace's payout report says about one order in one settlement.

    Deductions are positive. NULL means the report didn't state that figure, so it can't be checked."""
    __tablename__ = "settlement_lines"
    __table_args__ = (UniqueConstraint("business_id", "channel", "order_ref", "settlement_ref"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20), index=True)
    order_ref: Mapped[str] = mapped_column(String(80), index=True)  # the marketplace's order number, or EcomMind's
    settlement_ref: Mapped[str] = mapped_column(String(80), default="")
    settled_on: Mapped[Optional[date]] = mapped_column(Date)
    sale_amount: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise, GST included
    refund_amount: Mapped[Optional[int]] = mapped_column(BigInteger)  # of the sale, given back to the customer
    commission: Mapped[Optional[int]] = mapped_column(BigInteger)
    fixed_fee: Mapped[Optional[int]] = mapped_column(BigInteger)
    shipping_fee: Mapped[Optional[int]] = mapped_column(BigInteger)
    other_fee: Mapped[Optional[int]] = mapped_column(BigInteger)
    gst_on_fees: Mapped[Optional[int]] = mapped_column(BigInteger)
    tcs: Mapped[Optional[int]] = mapped_column(BigInteger)
    tds: Mapped[Optional[int]] = mapped_column(BigInteger)
    net_payout: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class AgentOutcome(Base):
    """What one executed action led to: the agent ROI ledger. Rows are recalculated while they are
    being measured and frozen once final."""
    __tablename__ = "agent_outcomes"
    __table_args__ = (UniqueConstraint("business_id", "kind", "ref"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # negotiation | restock | reprice
    ref: Mapped[str] = mapped_column(String(40))  # negotiation, escrow or price-change id
    sku: Mapped[str] = mapped_column(String(40))
    product_name: Mapped[str] = mapped_column(String(160))
    channel: Mapped[Optional[str]] = mapped_column(String(20))
    actor: Mapped[str] = mapped_column(String(80))
    credited: Mapped[bool] = mapped_column(Boolean, default=True)  # False = the seller did it themselves
    status: Mapped[str] = mapped_column(String(12))  # measuring | final | void
    basis: Mapped[str] = mapped_column(String(12))  # recorded | estimated
    value: Mapped[int] = mapped_column(BigInteger, default=0)  # paise, may be negative
    projected: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise, while still measuring
    why: Mapped[dict] = mapped_column(JSON)
    executed_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Approval(Base):
    """An action waiting for the seller's decision. Approving executes it once."""
    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    action_type: Mapped[str] = mapped_column(String(24))  # price_change | bulk_price_change | purchase | restock | escrow_lock | negotiation_strategy | cancel_order | book_courier
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(String(1000))
    agent_name: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict] = mapped_column(JSON)
    reasons: Mapped[list] = mapped_column(JSON)  # why it needs approval
    financial_impact: Mapped[int] = mapped_column(BigInteger, default=0)  # paise
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)  # pending | approved | rejected
    dedupe_key: Mapped[Optional[str]] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    decided_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    decided_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_by_name: Mapped[Optional[str]] = mapped_column(String(120))
    rejection_reason: Mapped[Optional[str]] = mapped_column(String(300))
    executed_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
    result: Mapped[Optional[dict]] = mapped_column(JSON)
    last_error: Mapped[Optional[str]] = mapped_column(String(500))


class ImportBatch(Base):
    """One uploaded dataset (a CSV file or one sheet of a workbook) and what happened to its rows."""
    __tablename__ = "import_batches"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    dataset: Mapped[str] = mapped_column(String(24))  # products | sales | returns | supplier_quotes | logistics | mandate
    file_name: Mapped[str] = mapped_column(String(200))
    sheet: Mapped[Optional[str]] = mapped_column(String(100))
    content_sha256: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16), default="import_page")  # import_page | onboarding
    status: Mapped[str] = mapped_column(String(12))  # completed | failed
    rows_total: Mapped[int] = mapped_column(Integer, default=0)
    rows_created: Mapped[int] = mapped_column(Integer, default=0)
    rows_updated: Mapped[int] = mapped_column(Integer, default=0)
    rows_unchanged: Mapped[int] = mapped_column(Integer, default=0)
    rows_failed: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class ImportMapping(Base):
    """How the seller matched a file's columns to EcomMind's, reused for files with the same headers."""
    __tablename__ = "import_mappings"
    __table_args__ = (UniqueConstraint("business_id", "dataset", "signature"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    dataset: Mapped[str] = mapped_column(String(24))
    signature: Mapped[str] = mapped_column(String(64))  # SHA-256 of the headers
    mapping: Mapped[dict] = mapped_column(JSON)  # {our column: their header}
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class StockMovement(Base):
    """Every change to a product's stock, with what caused it."""
    __tablename__ = "stock_movements"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    sku: Mapped[str] = mapped_column(String(40), index=True)
    delta: Mapped[int] = mapped_column(BigInteger)
    resulting_stock: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(24))  # restock_receipt | sale | adjustment | import | return
    channel: Mapped[Optional[str]] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(String(300))
    ref: Mapped[Optional[str]] = mapped_column(String(40))
    location_id: Mapped[Optional[int]] = mapped_column(Integer)  # stock_locations.id; NULL = main warehouse
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class AgentCall(Base):
    __tablename__ = "agent_calls"
    __table_args__ = (UniqueConstraint("user_id", "idempotency_key"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("service_agents.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    operation: Mapped[str] = mapped_column(String(40))
    sku: Mapped[Optional[str]] = mapped_column(String(40))
    product_name: Mapped[Optional[str]] = mapped_column(String(160))
    # pending | success | failed | rejected | timed_out
    status: Mapped[str] = mapped_column(String(16), index=True)
    cost: Mapped[int] = mapped_column(BigInteger)  # paise; charged only when status == success
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(80))
    error_code: Mapped[Optional[str]] = mapped_column(String(60))
    error_message: Mapped[Optional[str]] = mapped_column(String(300))
    result: Mapped[Optional[dict]] = mapped_column(JSON)
    txn_id: Mapped[Optional[str]] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())


# --------------------------------------------------------------------------- RFQ + negotiation

class RFQ(Base):
    __tablename__ = "rfqs"
    __table_args__ = (UniqueConstraint("user_id", "idempotency_key"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"))
    supplier_name: Mapped[str] = mapped_column(String(120))
    sku: Mapped[str] = mapped_column(String(40))
    product_name: Mapped[str] = mapped_column(String(160))
    quantity: Mapped[int] = mapped_column(BigInteger)
    target_unit_price: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise
    delivery_location: Mapped[str] = mapped_column(String(300))
    delivery_days: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32))
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(80))
    origin: Mapped[str] = mapped_column(String(12), default="seller")  # seller | agent (EcomMind proposed this restock)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Negotiation(Base):
    __tablename__ = "negotiations"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id", ondelete="CASCADE"), unique=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"))
    sku: Mapped[str] = mapped_column(String(40))
    quantity: Mapped[int] = mapped_column(BigInteger)
    # quotation_requested | awaiting_supplier_response | negotiation_in_progress |
    # offer_received | agreed | declined | cancelled
    status: Mapped[str] = mapped_column(String(32))
    latest_supplier_price: Mapped[Optional[int]] = mapped_column(BigInteger)
    latest_buyer_price: Mapped[Optional[int]] = mapped_column(BigInteger)
    agreed_unit_price: Mapped[Optional[int]] = mapped_column(BigInteger)
    supplier_delivery_days: Mapped[Optional[int]] = mapped_column(Integer)
    rounds: Mapped[int] = mapped_column(Integer, default=0)
    # EcomMind's negotiation plan: {opening, target, walkAway, steps, competing, ...}
    strategy: Mapped[Optional[dict]] = mapped_column(JSON)
    # none | pending_approval | approved | running | done | rejected
    strategy_status: Mapped[str] = mapped_column(String(20), default="none")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)

    messages: Mapped[list["NegotiationMessage"]] = relationship(order_by="NegotiationMessage.id", cascade="all, delete-orphan")


class NegotiationMessage(Base):
    __tablename__ = "negotiation_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    negotiation_id: Mapped[str] = mapped_column(ForeignKey("negotiations.id", ondelete="CASCADE"), index=True)
    sender: Mapped[str] = mapped_column(String(16))  # ecommind | seller | supplier | system
    kind: Mapped[str] = mapped_column(String(20))  # rfq | offer | counter | accept | decline | info
    unit_price: Mapped[Optional[int]] = mapped_column(BigInteger)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


# --------------------------------------------------------------------------- activity

class ActivityEvent(Base):
    __tablename__ = "activity_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    time: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    agent: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(200))
    product: Mapped[Optional[str]] = mapped_column(String(160))
    amount: Mapped[Optional[int]] = mapped_column(BigInteger)  # paise
    status: Mapped[str] = mapped_column(String(12))  # success | info | warning | pending
    detail: Mapped[Optional[str]] = mapped_column(Text)
    ref: Mapped[Optional[str]] = mapped_column(String(40))


class SchemaVersion(Base):
    __tablename__ = "schema_version"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


# --------------------------------------------------------------------------- scheduled agent runs

class AgentRun(Base):
    """One pass of the EcomMind agent over a business: on the daily schedule or started by the seller."""
    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    trigger: Mapped[str] = mapped_column(String(12))  # schedule | manual
    status: Mapped[str] = mapped_column(String(12))  # completed | skipped | failed
    summary: Mapped[str] = mapped_column(String(500))
    # [{kind, sku, productName, outcome, detail, ref}]
    actions: Mapped[list] = mapped_column(JSON, default=list)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())
