"""The Users page: one account can open it, and nobody can become that account by registering its address."""
import pytest

from app.config import settings
from app.errors import ApiError
from app.services import google_auth
from tests.conftest import register

OWNER = "site.owner@gmail.com"
URL = "/api/admin/users"


@pytest.fixture()
def google(monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "test-client.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "admin_email", OWNER)

    def verify(token):
        sub, email = token.rstrip("x").split("|")
        if not email:
            raise ApiError(401, "google_token_invalid", "bad token")
        return {"sub": sub, "email": email, "email_verified": True, "name": email.split("@")[0]}

    monkeypatch.setattr(google_auth, "verify_id_token", verify)
    return lambda c, email, sub="g-1": c.post("/api/auth/google", json={"credential": f"{sub}|{email}".ljust(40, "x")})


def test_only_the_owner_signed_in_with_google_can_list_users(client, google):
    assert client.get(URL).status_code == 401
    register(client, "someone@outlook.com", name="Ravi", business="Ravi Traders")
    assert client.get(URL).status_code == 404
    assert client.get("/api/auth/me").json()["user"]["isAdmin"] is False
    google(client, "other@gmail.com", "g-2")
    assert client.get(URL).status_code == 404
    client.post("/api/auth/demo")
    assert client.get(URL).status_code == 404

    client.post("/api/auth/logout")
    assert google(client, OWNER).json()["user"]["isAdmin"] is True
    r = client.get(URL)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    d = r.json()
    assert [u["email"] for u in d["users"]] == [OWNER, "other@gmail.com", "someone@outlook.com"]  # newest first, no demo
    assert d["summary"] == {"total": 3, "google": 2, "verified": 2, "last7Days": 3}
    assert not any(w in r.text for w in ("password", "scrypt", "g-1", "gstin"))


def test_registering_the_owners_address_with_a_password_gives_nothing(client, google):
    assert register(client, OWNER).status_code == 201
    assert client.get(URL).status_code == 404
    squatter = client.cookies.get("ecommind_session")
    client.cookies.clear()
    assert google(client, OWNER).status_code == 200  # the real owner signs in: the squatter's session ends
    assert client.get(URL).status_code == 200
    client.cookies.clear()
    client.cookies.set("ecommind_session", squatter)
    assert client.get(URL).status_code == 401


@pytest.mark.parametrize("value", ["", "   ", "not-an-email", f"{OWNER},other@gmail.com", "*"])
def test_a_missing_or_malformed_setting_lets_nobody_in(client, google, monkeypatch, value):
    monkeypatch.setattr(settings, "admin_email", value)
    google(client, OWNER)
    assert client.get(URL).status_code == 404


def test_search_and_pages(client, google):
    for i in range(3):
        register(client, f"seller{i}@outlook.com", name=f"Seller {i}", business="100% Cotton" if i == 1 else f"Shop {i}")
    google(client, OWNER)
    find = lambda **p: client.get(URL, params=p).json()  # noqa: E731
    assert [u["email"] for u in find(q="SELLER2@")["users"]] == ["seller2@outlook.com"]
    assert [u["business"] for u in find(q="100%")["users"]] == ["100% Cotton"]
    assert find(q="%")["total"] == 1 and find(q="_")["total"] == 0  # wildcards are plain text
    d = find(page=2, pageSize=3)
    assert d["total"] == 4 and [u["email"] for u in d["users"]] == ["seller0@outlook.com"]
    assert client.get(URL, params={"pageSize": 1000}).status_code == 422
