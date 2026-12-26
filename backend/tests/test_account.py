"""Deleting an account: it needs proof, leaves nothing behind, and touches nobody else's data."""
import csv
import io
import zipfile
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import JSON, Integer, LargeBinary, func, insert, select

from app import db as dbmod
from app.config import settings
from app.models import Base, Business, LoginAttempt, User, UTCDateTime
from app.seed import load_demo_business
from app.services import google_auth
from tests.conftest import register

PASSWORD = "Tr4de-Desk-Mumbai"
EMAIL = "seller.one@gmail.com"
URL = "/api/auth/account/delete"
OWNER_COLUMNS = {"user_id", "owner_id", "buyer_user_id", "decided_by_user_id"}


def rows_of(email: str) -> dict[str, int]:
    """Rows per table that belong to this account, found from the schema so a new table can't be missed."""
    with dbmod.SessionLocal() as s:
        uid = s.scalar(select(User.id).where(User.email == email))
        bid = s.scalar(select(Business.id).where(Business.owner_id == uid))
        return count(s, uid, bid)


def count(s, uid, bid) -> dict[str, int]:
    found = {}
    for t in Base.metadata.sorted_tables:
        where = [t.c.business_id == bid] if "business_id" in t.c else []
        where += [t.c[c] == uid for c in OWNER_COLUMNS & set(t.c.keys())]
        for w in where:
            if n := s.scalar(select(func.count()).select_from(t).where(w)):
                found[t.name] = max(found.get(t.name, 0), n)
    return found


def totals() -> dict[str, int]:
    with dbmod.SessionLocal() as s:
        return {t.name: s.scalar(select(func.count()).select_from(t)) for t in Base.metadata.sorted_tables}


def fill_every_table(uid: int, bid: int) -> None:
    """The demo data covers most tables; add a row to each one it leaves empty for this business."""
    with dbmod.SessionLocal() as s:
        have = count(s, uid, bid)
        for t in Base.metadata.sorted_tables:
            if "business_id" not in t.c or t.name in have:
                continue
            values = {}
            for c in t.c:
                if c.name == "business_id":
                    values[c.name] = bid
                elif c.foreign_keys:
                    ref = next(iter(c.foreign_keys)).column
                    q = select(ref)
                    if "business_id" in ref.table.c and ref.table.name != "suppliers":
                        q = q.where(ref.table.c.business_id == bid)
                    values[c.name] = uid if ref.table.name == "users" else s.scalar(q.limit(1))
                elif c.default is None and not c.nullable and not (c.primary_key and isinstance(c.type, Integer)):
                    # SQLAlchemy 2.1 reports a JSON column's Python type as object (2.0 said dict), so name it here.
                    kind = (bytes if isinstance(c.type, LargeBinary) else datetime if isinstance(c.type, UTCDateTime)
                            else dict if isinstance(c.type, JSON) else c.type.python_type)
                    values[c.name] = {str: f"x{bid}", int: 1, float: 1.0, bool: True, bytes: b"x", dict: {}, list: [],
                                      date: date(2026, 1, 1), datetime: datetime.now(timezone.utc)}[kind]
            s.execute(insert(t).values(**values))
        s.commit()


@pytest.fixture()
def two_sellers(client):
    """seller.two has their own full store; seller.one is signed in, with a row in every table."""
    for email, name in (("seller.two@outlook.com", "Other Shop"), (EMAIL, "Asha Store")):
        client.cookies.clear()
        assert register(client, email, business=name).status_code == 201
        assert client.post("/api/demo/load").status_code == 200
        with dbmod.SessionLocal() as s:
            u = s.scalar(select(User).where(User.email == email))
            load_demo_business(s, s.scalar(select(Business).where(Business.owner_id == u.id)), u, with_deals=True)
            s.commit()
            uid, bid = u.id, u.business.id
        fill_every_table(uid, bid)
    return client


def test_everything_is_erased_and_nobody_else_is_touched(two_sellers):
    client = two_sellers
    before_other, mine = rows_of("seller.two@outlook.com"), rows_of(EMAIL)
    owned = {t.name for t in Base.metadata.sorted_tables if "business_id" in t.c}
    assert owned <= set(mine), f"not covered: {owned - set(mine)}"  # the check below would prove nothing for these
    before = totals()
    with dbmod.SessionLocal() as s:
        uid = s.scalar(select(User.id).where(User.email == EMAIL))
        bid = s.scalar(select(Business.id).where(Business.owner_id == uid))
    client.post("/api/auth/login", json={"email": EMAIL, "password": "wrong-password"})

    r = client.post(URL, json={"email": " Seller.One@gmail.com ", "password": PASSWORD})
    assert r.status_code == 204, r.text
    with dbmod.SessionLocal() as s:
        assert count(s, uid, bid) == {}
        assert not s.scalar(select(func.count()).select_from(User).where(User.email == EMAIL))
        assert not s.scalar(select(func.count()).select_from(LoginAttempt).where(LoginAttempt.email_canonical == "sellerone@gmail.com"))
    assert rows_of("seller.two@outlook.com") == before_other
    after = totals()
    for shared in ("service_agents", "schema_version"):
        assert after.get(shared) == before.get(shared)
    # Messages carry no business id: exactly the other seller's half is left.
    assert before["negotiation_messages"] and after["negotiation_messages"] == before["negotiation_messages"] / 2

    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 401
    fresh = register(client, EMAIL)  # the address is free again, and starts empty
    assert fresh.status_code == 201 and client.get("/api/products").json()["products"] == []


def test_it_signs_out_other_devices(client):
    register(client, EMAIL)
    phone = client.cookies.get("ecommind_session")
    client.cookies.clear()
    client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert client.post(URL, json={"email": EMAIL, "password": PASSWORD}).status_code == 204
    client.cookies.clear()
    client.cookies.set("ecommind_session", phone)
    assert client.get("/api/auth/me").status_code == 401


def test_it_refuses_without_the_right_proof(client):
    assert client.post(URL, json={"email": EMAIL, "password": PASSWORD}).status_code == 401
    register(client, EMAIL)
    for body, status, code in (
        ({"email": EMAIL}, 422, "proof_required"),
        ({"email": "someone@else.in", "password": PASSWORD}, 422, "email_mismatch"),
        ({"email": EMAIL, "password": "not-my-password"}, 403, "wrong_password"),
        ({"email": EMAIL, "googleCredential": "x" * 40}, 403, "wrong_google_account"),  # not linked to Google
    ):
        r = client.post(URL, json=body)
        assert (r.status_code, r.json()["error"]["code"]) == (status, code)
    for _ in range(settings.login_max_failures):
        r = client.post(URL, json={"email": EMAIL, "password": "not-my-password"})
    assert r.status_code == 429  # guessing is limited as at sign-in, and the right password is then refused too
    assert client.post(URL, json={"email": EMAIL, "password": PASSWORD}).status_code == 429
    assert client.get("/api/auth/me").status_code == 200


def test_google_accounts_confirm_with_the_same_google_account(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "test-client.apps.googleusercontent.com")
    monkeypatch.setattr(google_auth, "verify_id_token", lambda t: {"sub": t[:3], "email": EMAIL, "email_verified": True, "name": "Asha"})
    assert client.post("/api/auth/google", json={"credential": "g-1" + "x" * 40}).status_code == 200
    r = client.post(URL, json={"email": EMAIL, "googleCredential": "g-2" + "x" * 40})
    assert r.status_code == 403 and r.json()["error"]["code"] == "wrong_google_account"
    assert client.post(URL, json={"email": EMAIL, "googleCredential": "g-1" + "x" * 40}).status_code == 204
    with dbmod.SessionLocal() as s:
        assert not s.scalar(select(func.count()).select_from(User).where(User.email == EMAIL))


def test_demo_workspaces_cannot_use_it(client):
    email = client.post("/api/auth/demo").json()["user"]["email"]
    assert client.post(URL, json={"email": email, "password": "x"}).status_code == 403
    assert client.get("/api/auth/account/export").status_code == 403


def test_download_holds_the_sellers_own_records_and_no_secrets(two_sellers):
    r = two_sellers.get("/api/auth/account/export")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    assert {"README.txt", "account.csv", "businesses.csv", "products.csv", "negotiation_messages.csv", "wallet_txns.csv"} <= names
    assert not names & {"auth_sessions.csv", "email_verifications.csv", "users.csv", "login_attempts.csv"}
    read = lambda n: list(csv.DictReader(io.StringIO(z.read(n).decode("utf-8-sig"))))  # noqa: E731
    assert [b["name"] for b in read("businesses.csv")] == ["Asha Store"]
    assert len(read("products.csv")) == len(two_sellers.get("/api/products").json()["products"])
    everything = "".join(z.read(n).decode("utf-8-sig") for n in names)
    assert "scrypt$" not in everything and "Other Shop" not in everything and "seller.two" not in everything
