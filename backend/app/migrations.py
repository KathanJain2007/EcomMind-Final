"""Tiny, additive migration runner.

create_all() creates missing tables but never alters existing ones, so each
column added after a database already exists gets a numbered migration here.
Migrations only ADD — they never drop tables or rewrite seller records.
"""
from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import BigInteger, inspect, text
from sqlalchemy.engine import Connection, Engine

from . import models  # noqa: F401  (registers tables)
from .db import Base


def _add_column(conn: Connection, table: str, column: str, ddl: str) -> None:
    cols = {c["name"] for c in inspect(conn).get_columns(table)}
    if column not in cols:
        conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _m1_gstin_and_location(conn: Connection) -> None:
    # Older databases (created before GSTIN / location support) get the new
    # nullable columns. Existing sellers keep working with GSTIN unset.
    for column, ddl in [
        ("gstin", "VARCHAR(15)"),
        ("gstin_status", "VARCHAR(32)"),
        ("gstin_updated_at", "DATETIME"),
        ("location_text", "VARCHAR(300)"),
        ("location_place_id", "VARCHAR(300)"),
        ("location_lat", "FLOAT"),
        ("location_lng", "FLOAT"),
        ("location_city", "VARCHAR(120)"),
        ("location_state", "VARCHAR(120)"),
        ("location_country", "VARCHAR(120)"),
        ("location_verified", "BOOLEAN DEFAULT 0"),
    ]:
        _add_column(conn, "businesses", column, ddl)
    conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_businesses_gstin ON businesses (gstin) WHERE gstin IS NOT NULL"
    )


def _m2_wallet_daily_limit(conn: Connection) -> None:
    _add_column(conn, "mandates", "wallet_daily_limit", "INTEGER DEFAULT 100000")


def _m3_business_type(conn: Connection) -> None:
    _add_column(conn, "businesses", "business_type", "VARCHAR(60)")


def _m4_escrow(conn: Connection) -> None:
    # escrows / stock_movements are new tables (created by create_all).
    _add_column(conn, "wallet_txns", "gross_amount", "INTEGER")
    # A second lock, release or refund for the same escrow is impossible at the
    # database level, not just in application code.
    conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_wallet_escrow_entry ON wallet_txns (ref, kind) "
        "WHERE kind IN ('escrow_lock', 'escrow_release', 'refund')"
    )


def _m5_repricing(conn: Connection) -> None:
    # price_changes is a new table (created by create_all).
    _add_column(conn, "mandates", "max_discount_pct", "FLOAT DEFAULT 25")
    _add_column(conn, "mandates", "pricing_mode", "VARCHAR(16) DEFAULT 'recommendation'")
    conn.exec_driver_sql("UPDATE mandates SET pricing_mode = 'autonomous' WHERE auto_repricing = 1")


def _m6_marketplace(conn: Connection) -> None:
    # marketplace_listings / marketplace_orders are new tables (created by create_all).
    # Existing products get an opening-stock movement so the stock history adds up.
    conn.exec_driver_sql(
        "INSERT INTO stock_movements (business_id, sku, delta, resulting_stock, kind, channel, reason, ref, created_at) "
        "SELECT p.business_id, p.sku, p.stock, p.stock, 'opening', NULL, 'Opening stock', NULL, CURRENT_TIMESTAMP "
        "FROM products p WHERE NOT EXISTS (SELECT 1 FROM stock_movements m WHERE m.business_id = p.business_id AND m.sku = p.sku)"
    )


def _m7_approvals(conn: Connection) -> None:
    # approvals is a new table (created by create_all).
    _add_column(conn, "mandates", "autonomy_level", "INTEGER DEFAULT 2")
    # The same proposal can't be pending twice.
    conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_approvals_pending ON approvals (business_id, dedupe_key) "
        "WHERE status = 'pending' AND dedupe_key IS NOT NULL"
    )


def _m8_imports(conn: Connection) -> None:
    # import_batches is a new table (created by create_all).
    _add_column(conn, "suppliers", "business_id", "INTEGER REFERENCES businesses(id) ON DELETE CASCADE")
    _add_column(conn, "supplier_quotes", "business_id", "INTEGER REFERENCES businesses(id) ON DELETE CASCADE")
    _add_column(conn, "supplier_quotes", "source", "VARCHAR(16) DEFAULT 'network'")
    _add_column(conn, "supplier_quotes", "updated_at", "DATETIME")
    _add_column(conn, "logistics_quotes", "business_id", "INTEGER REFERENCES businesses(id) ON DELETE CASCADE")
    # The same file can't be imported twice into the same dataset.
    conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_import_once ON import_batches (business_id, dataset, content_sha256) "
        "WHERE status = 'completed'"
    )


def _m9_auth_security(conn: Connection) -> None:
    # login_attempts is a new table (created by create_all).
    _add_column(conn, "users", "google_sub", "VARCHAR(64)")
    _add_column(conn, "email_verifications", "purpose", "VARCHAR(12) DEFAULT 'verify'")
    conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_users_google_sub ON users (google_sub) WHERE google_sub IS NOT NULL"
    )


def _m10_bigint_money(conn: Connection) -> None:
    # Money is paise, so a 32-bit INTEGER tops out at about ₹2.1 crore: a mandate budget, a big order or a
    # year's revenue can exceed it. Every column the models declare as BigInteger is widened in place.
    # SQLite's INTEGER is already 64-bit, so only Postgres needs this.
    if conn.dialect.name != "postgresql":
        return
    insp = inspect(conn)
    for table in Base.metadata.sorted_tables:
        wide = {c.name for c in table.columns if isinstance(c.type, BigInteger)}
        narrow = [c["name"] for c in insp.get_columns(table.name)
                  if c["name"] in wide and not isinstance(c["type"], BigInteger)]
        if narrow:
            changes = ", ".join(f'ALTER COLUMN "{name}" TYPE BIGINT' for name in narrow)
            conn.exec_driver_sql(f'ALTER TABLE "{table.name}" {changes}')


def _m11_one_source_of_truth(conn: Connection) -> None:
    # sales_channel_daily and festival_events are new tables (created by create_all).
    _add_column(conn, "mandates", "service_level_pct", "FLOAT DEFAULT 95")
    _add_column(conn, "mandates", "min_net_margin_pct", "FLOAT DEFAULT 8")
    _add_column(conn, "mandates", "charm_pricing", "BOOLEAN DEFAULT TRUE")
    _add_column(conn, "negotiations", "strategy", "JSON")
    _add_column(conn, "negotiations", "strategy_status", "VARCHAR(20) DEFAULT 'none'")


def _m12_profit_and_pricing(conn: Connection) -> None:
    # channel_fees, settlement_lines and agent_outcomes are new tables (created by create_all).
    _add_column(conn, "products", "channel_pricing", "VARCHAR(16) DEFAULT 'single'")
    _add_column(conn, "products", "target_net_margin_pct", "FLOAT")
    _add_column(conn, "marketplace_listings", "price", "BIGINT")
    _add_column(conn, "price_changes", "channel", "VARCHAR(20)")
    _add_column(conn, "marketplace_orders", "fixed_fee", "BIGINT")
    _add_column(conn, "rfqs", "origin", "VARCHAR(12) DEFAULT 'seller'")
    # Restocks sent by the agent or from an approved agent proposal were its own idea; older rows show it in their key.
    conn.exec_driver_sql("UPDATE rfqs SET origin = 'agent' WHERE substr(idempotency_key, 1, 6) = 'agent-' "
                         "OR substr(idempotency_key, 1, 9) = 'approval-'")


def _m13_operations(conn: Connection) -> None:
    # bundle_items, stock_locations, stock_levels, stored_files, escrow_disputes, pincode_rules, delivery_issues and
    # import_mappings are new tables (created by create_all).
    stamp = "TIMESTAMP" if conn.dialect.name == "postgresql" else "DATETIME"
    for table, column, ddl in [
        ("products", "kind", "VARCHAR(12) DEFAULT 'simple'"),
        ("products", "variant_group", "VARCHAR(80)"),
        ("products", "variant_options", "JSON"),
        ("products", "hsn_code", "VARCHAR(8)"),
        ("products", "gst_rate", "FLOAT DEFAULT 18"),
        ("products", "image_id", "VARCHAR(40)"),
        ("mandates", "cod_confirm_score", "INTEGER DEFAULT 60"),
        ("mandates", "escrow_auto_release_days", "INTEGER DEFAULT 5"),
        ("escrows", "received_qty", "BIGINT"),
        ("escrows", "passed_qty", "BIGINT"),
        ("escrows", "receipt_note", "VARCHAR(300)"),
        ("escrows", "auto_release_at", stamp),
        ("escrows", "paid_amount", "BIGINT"),
        ("escrows", "refunded_amount", "BIGINT"),
        ("marketplace_orders", "rto_at", stamp),
        ("marketplace_orders", "payment_method", "VARCHAR(8)"),
        ("marketplace_orders", "risk_score", "INTEGER"),
        ("marketplace_orders", "risk_reasons", "JSON"),
        ("marketplace_orders", "confirmation", "VARCHAR(12)"),
        ("marketplace_orders", "stock_taken", "JSON"),
        ("marketplace_orders", "origin", "VARCHAR(12) DEFAULT 'recorded'"),
        ("stock_movements", "location_id", "INTEGER"),
    ]:
        _add_column(conn, table, column, ddl)
    # Every existing deal that was settled paid or returned the whole amount.
    conn.exec_driver_sql("UPDATE escrows SET paid_amount = amount, refunded_amount = 0 WHERE status = 'released' AND paid_amount IS NULL")
    conn.exec_driver_sql("UPDATE escrows SET paid_amount = 0, refunded_amount = amount WHERE status = 'refunded' AND paid_amount IS NULL")


def _m14_fee_tiers(conn: Connection) -> None:
    # NULL keeps today's meaning for existing rows: the channel's own limit, and no rate of the listing's own.
    _add_column(conn, "channel_fees", "zero_commission_upto", "BIGINT")
    _add_column(conn, "marketplace_listings", "commission_pct", "FLOAT")


def _m15_channel_connections(conn: Connection) -> None:
    # The new tables come from create_all. origin gains the value "live", which fits its VARCHAR(12).
    stamp = "TIMESTAMP" if conn.dialect.name == "postgresql" else "DATETIME"
    for column, ddl in [("outside_id", "VARCHAR(120)"), ("outside_items", "JSON"), ("outside_updated_at", stamp), ("fulfilled_by", "VARCHAR(8)"), ("issue", "VARCHAR(20)"),
                        ("stock_units", "BIGINT"), ("returned_units", "BIGINT"), ("refunded_amount", "BIGINT"), ("outside_returns", "JSON")]:
        _add_column(conn, "marketplace_orders", column, ddl)
    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_marketplace_orders_outside_id ON marketplace_orders (outside_id)")
    _add_column(conn, "marketplace_listings", "commission_source", "VARCHAR(12)")
    _add_column(conn, "settlement_lines", "refund_amount", "BIGINT")


def _m16_whatsapp(_conn: Connection) -> None:
    """whatsapp_settings, customer_asks, whatsapp_messages and whatsapp_opt_outs are new tables, which create_all makes."""


def _m17_gst_records(conn: Connection) -> None:
    stamp = "TIMESTAMP" if conn.dialect.name == "postgresql" else "DATETIME"
    for column, ddl in [("gst_record_status", "VARCHAR(40)"), ("gst_legal_name", "VARCHAR(200)"), ("gst_trade_name", "VARCHAR(200)"),
                        ("gst_taxpayer_type", "VARCHAR(60)"), ("gst_checked_at", stamp), ("gst_confirmed_at", stamp)]:
        _add_column(conn, "businesses", column, ddl)


def _m18_shipping(conn: Connection) -> None:
    """courier_accounts and shipments are new tables, which create_all makes."""
    for column in ("weight_g", "length_cm", "width_cm", "height_cm"):
        _add_column(conn, "products", column, "INTEGER")
    _add_column(conn, "marketplace_orders", "shipping_estimate", "BIGINT")


# From this version on, migrations also run on Postgres: the live database
# already exists there, so create_all alone can't add columns to it.
ALL_DIALECTS_FROM = 9

MIGRATIONS: list[tuple[int, Callable[[Connection], None]]] = [
    (1, _m1_gstin_and_location),
    (2, _m2_wallet_daily_limit),
    (3, _m3_business_type),
    (4, _m4_escrow),
    (5, _m5_repricing),
    (6, _m6_marketplace),
    (7, _m7_approvals),
    (8, _m8_imports),
    (9, _m9_auth_security),
    (10, _m10_bigint_money),
    (11, _m11_one_source_of_truth),
    (12, _m12_profit_and_pricing),
    (13, _m13_operations),
    (14, _m14_fee_tiers),
    (15, _m15_channel_connections),
    (16, _m16_whatsapp),
    (17, _m17_gst_records),
    (18, _m18_shipping),
]


def migrate(engine: Engine) -> int:
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        applied = {row[0] for row in conn.execute(text("SELECT version FROM schema_version"))}
        for version, fn in MIGRATIONS:
            if version in applied:
                continue
            # Versions before ALL_DIALECTS_FROM upgrade old SQLite files only; Postgres databases started from later models.
            if engine.dialect.name == "sqlite" or version >= ALL_DIALECTS_FROM:
                fn(conn)
            conn.execute(text("INSERT INTO schema_version (version, applied_at) VALUES (:v, CURRENT_TIMESTAMP)"), {"v": version})
    return max(v for v, _ in MIGRATIONS)
