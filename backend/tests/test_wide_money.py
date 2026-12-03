"""Money columns are 64-bit, so amounts above ₹2.1 crore (2**31 paise) survive on Postgres too."""
from types import SimpleNamespace

from sqlalchemy import BigInteger, Integer

from app.db import Base
from app.migrations import MIGRATIONS, _m10_bigint_money

BIG = 5_00_00_000_00  # ₹5 crore in paise, more than 2**31


def test_every_money_column_is_64_bit():
    narrow = [f"{t.name}.{c.name}" for t in Base.metadata.sorted_tables for c in t.columns
              if isinstance(c.type, Integer) and not isinstance(c.type, BigInteger) and not c.primary_key
              and not c.foreign_keys and any(w in c.name for w in ("price", "amount", "cost", "revenue", "budget",
                                                                     "limit", "value", "profit", "commission", "impact", "mrp"))]
    assert narrow == []


def test_a_budget_above_2_crore_round_trips(seller):
    assert BIG > 2**31
    r = seller.patch("/api/mandate", json={"dailyBudget": BIG, "maxOrderValue": BIG})
    assert r.status_code == 200, r.text
    m = seller.get("/api/mandate").json()["mandate"]
    assert m["dailyBudget"] == BIG and m["maxOrderValue"] == BIG


class _Conn:
    """Enough of a Postgres connection to run the migration and capture its SQL."""

    def __init__(self, columns):
        self.dialect = SimpleNamespace(name="postgresql")
        self.columns, self.sql = columns, []

    def exec_driver_sql(self, sql):
        self.sql.append(sql)


def test_postgres_migration_widens_only_narrow_columns(monkeypatch):
    from app import migrations
    from sqlalchemy.types import BIGINT, INTEGER, VARCHAR
    existing = {"mandates": [{"name": "daily_budget", "type": INTEGER()}, {"name": "max_order_value", "type": BIGINT()},
                             {"name": "autonomy_level", "type": INTEGER()}],
                "products": [{"name": "price", "type": INTEGER()}, {"name": "cost", "type": INTEGER()},
                             {"name": "sku", "type": VARCHAR(40)}]}
    monkeypatch.setattr(migrations, "inspect", lambda conn: SimpleNamespace(get_columns=lambda t: existing.get(t, [])))
    conn = _Conn(existing)
    _m10_bigint_money(conn)
    assert sorted(conn.sql) == [
        'ALTER TABLE "mandates" ALTER COLUMN "daily_budget" TYPE BIGINT',
        'ALTER TABLE "products" ALTER COLUMN "price" TYPE BIGINT, ALTER COLUMN "cost" TYPE BIGINT',
    ]
    # Run again once widened: nothing left to do.
    widened = {t: [{**c, "type": BIGINT()} if "BIGINT" in " ".join(conn.sql) and c["name"] in ("daily_budget", "price", "cost") else c
                   for c in cols] for t, cols in existing.items()}
    monkeypatch.setattr(migrations, "inspect", lambda conn: SimpleNamespace(get_columns=lambda t: widened.get(t, [])))
    again = _Conn(widened)
    _m10_bigint_money(again)
    assert again.sql == []


def test_sqlite_needs_no_change():
    conn = _Conn({})
    conn.dialect.name = "sqlite"
    _m10_bigint_money(conn)
    assert conn.sql == [] and MIGRATIONS[-1] == (10, _m10_bigint_money)
