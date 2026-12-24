"""Desktop app: the browser-to-app Google hand-off, and the published installers."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import func, select, update

from app import db as dbmod
from app.config import settings
from app.models import EmailVerification, User
from app.routers import desktop
from app.services import app_codes, google_auth

VERIFIER = "v" * 43
CHALLENGE = app_codes.challenge_for(VERIFIER)
ASHA, RAVI = "g-1" + "x" * 40, "g-2" + "x" * 40


@pytest.fixture(autouse=True)
def google(monkeypatch):
    emails = {"g-1": "asha.k@outlook.com", "g-2": "ravi@ravitraders.in"}
    monkeypatch.setattr(settings, "google_client_id", "test-client.apps.googleusercontent.com")
    monkeypatch.setattr(google_auth, "verify_id_token",
                        lambda t: {"sub": t[:3], "email": emails[t[:3]], "email_verified": True, "name": "Asha K"})


def get_code(client, credential=ASHA, confirm=False):
    return client.post("/api/auth/desktop/code", json={"credential": credential, "challenge": CHALLENGE, "confirm": confirm})


def swap(client, code, verifier=VERIFIER):
    return client.post("/api/auth/desktop/session", json={"code": code, "verifier": verifier})


def users():
    with dbmod.SessionLocal() as s:
        return s.scalar(select(func.count()).select_from(User).where(User.is_demo.is_(False)))


def test_known_challenge():
    # The example from RFC 7636, so the browser's own SHA-256 is certain to agree.
    assert app_codes.challenge_for("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk") == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_the_app_signs_in_with_a_code_and_the_browser_does_not(client):
    r = get_code(client)
    assert r.status_code == 200 and "set-cookie" not in r.headers and r.headers["cache-control"] == "no-store"
    assert client.get("/api/auth/me").status_code == 401
    r = swap(client, r.json()["code"])
    assert r.status_code == 200 and r.json()["user"]["email"] == "asha.k@outlook.com"
    assert client.get("/api/auth/me").status_code == 200


def test_a_code_works_once_only_in_the_app_that_asked_and_only_for_a_few_minutes(client):
    code = get_code(client).json()["code"]
    assert swap(client, code, "w" * 43).json()["error"]["code"] == "app_code_invalid"
    assert swap(client, code).status_code == 200
    assert swap(client, code).status_code == 400
    code = get_code(client).json()["code"]
    with dbmod.SessionLocal() as s:
        s.execute(update(EmailVerification).values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        s.commit()
    assert swap(client, code).status_code == 400
    old, new = get_code(client).json()["code"], get_code(client).json()["code"]
    assert swap(client, old).status_code == 400 and swap(client, new).status_code == 200


def test_confirming_never_creates_an_account_or_signs_in(client):
    before = users()
    assert get_code(client, confirm=True).json()["error"]["code"] == "wrong_google_account"
    assert users() == before
    get_code(client)
    assert swap(client, get_code(client, confirm=True).json()["code"]).status_code == 400


def test_deleting_the_account_from_the_app(client):
    get_code(client, RAVI)
    swap(client, get_code(client).json()["code"])

    def erase(code):
        return client.post("/api/auth/account/delete", json={"email": "asha.k@outlook.com", "appCode": code, "appVerifier": VERIFIER})

    assert erase(get_code(client).json()["code"]).status_code == 400  # a sign-in code isn't a confirmation
    assert erase(get_code(client, RAVI, confirm=True).json()["code"]).json()["error"]["code"] == "wrong_google_account"
    assert erase(get_code(client, confirm=True).json()["code"]).status_code == 204
    assert client.get("/api/auth/me").status_code == 401


def test_release_lists_only_what_is_published(client, monkeypatch):
    def github(request):
        if request.url.path.endswith("latest-mac.yml"):
            return httpx.Response(200, text="version: 1.2.0\nfiles:\n  - url: EcomMind-mac.dmg\n")
        return httpx.Response(404, text="version: not a release")

    monkeypatch.setattr(desktop, "transport", httpx.MockTransport(github))
    r = client.get("/api/desktop/release")
    assert r.json()["mac"]["version"] == "1.2.0" and r.json()["mac"]["url"].endswith("/EcomMind-mac.dmg")
    assert r.json()["windows"] is None and "s-maxage=60" in r.headers["cache-control"]

    def down(request):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(desktop, "transport", httpx.MockTransport(down))
    assert client.get("/api/desktop/release").json() == {"mac": None, "windows": None}
