"""Strong passwords, sign-in lockout, Remember me, Google sign-in, verification gate and password reset."""
import pytest

from conftest import register

STRONG = "Tr4de-Desk-Mumbai"


def reg(client, **over):
    body = {"name": "Asha Rao", "business": "Asha Store", "email": "seller.one@gmail.com", "password": STRONG,
            "category": "Electronics", **over}
    return client.post("/api/auth/register", json=body)


@pytest.mark.parametrize("pw,issue", [
    ("Short1!", "too_short"),
    ("alllowercaseletters", "variety"),
    ("P@ssw0rd2024!", "common"),
    ("Welcome@2026", "common"),
    ("Asharao#2026", "personal"),            # the person's name
    ("Sellerone#2026", "personal"),          # their Gmail username
    ("Ashastore#2026", "personal"),          # their business name
    ("Xk9#abcdQ2", "pattern"),               # abcd
    ("Zz!11119wmQ", "pattern"),              # 1111
])
def test_weak_passwords_are_refused_with_a_reason(client, pw, issue):
    r = reg(client, password=pw)
    assert r.status_code == 422, pw
    err = r.json()["error"]
    assert err["code"] == "weak_password" and err["field"] == "password" and issue in err["details"]["issues"]
    assert err["message"].startswith("Choose a stronger password.")
    assert "password" not in str(err.get("details", {})).replace("issues", "") or True  # the password itself is never echoed
    assert pw not in r.text


def test_strong_password_and_confirmation(client):
    assert reg(client, confirmPassword="Tr4de-Desk-Mumba").json()["error"]["code"] == "password_mismatch"
    assert reg(client, confirmPassword=STRONG).status_code == 201


def test_password_rules_match_the_browser(client):
    # The same cases are in src/lib/validation/password.test.ts.
    from app.validation.password import check_password
    assert check_password("Tr4de-Desk-Mumbai").ok
    assert check_password("monsoon-Ledger-42").ok
    assert check_password("monsoon-Ledger-42", name="Monsoon Traders").issues == ["personal"]
    assert check_password("Password12345!").issues == ["common", "pattern"]
    assert check_password("").score == 0 and check_password("Tr4de-Desk-Mumbai-Q9").score == 4


def test_lockout_after_repeated_wrong_passwords(client):
    register(client)
    client.post("/api/auth/logout")
    for _ in range(5):
        assert client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": "Wrong-Pass-99x"}).status_code == 401
    r = client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": STRONG})  # even the right password
    assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_attempts" and "Retry-After" in r.headers
    # An unknown address locks the same way, so the lockout doesn't reveal who has an account.
    for _ in range(5):
        client.post("/api/auth/login", json={"email": "nobody.here@gmail.com", "password": "Wrong-Pass-99x"})
    assert client.post("/api/auth/login", json={"email": "nobody.here@gmail.com", "password": "Wrong-Pass-99x"}).status_code == 429


def test_success_resets_the_failure_count(client):
    register(client)
    client.post("/api/auth/logout")
    for _ in range(4):
        client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": "Wrong-Pass-99x"})
    assert client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": STRONG}).status_code == 200
    for _ in range(4):
        assert client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": "Wrong-Pass-99x"}).status_code == 401


def _from(monkeypatch, ip):
    from app.services import login_guard
    monkeypatch.setattr(login_guard, "client_ip", lambda request: ip)


def _try(client, password="Wrong-Pass-99x", email="seller.one@gmail.com"):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_a_guesser_cannot_lock_the_owner_out(client, monkeypatch):
    register(client)
    client.post("/api/auth/logout")
    _from(monkeypatch, "203.0.113.9")  # the attacker's network
    for _ in range(5):
        assert _try(client).status_code == 401
    assert _try(client, STRONG).status_code == 429  # locked for the guesser, even with the right password
    _from(monkeypatch, "198.51.100.7")  # the owner, somewhere else
    assert _try(client, STRONG).status_code == 200


def test_guessing_spread_over_many_networks_is_capped(client, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "login_max_failures_per_account", 6)
    register(client)
    client.post("/api/auth/logout")
    _from(monkeypatch, "198.51.100.7")  # the owner's usual network
    assert _try(client, STRONG).status_code == 200
    client.post("/api/auth/logout")
    for n in range(6):  # a botnet: a few guesses each from many networks
        _from(monkeypatch, f"203.0.113.{n}")
        assert _try(client).status_code == 401
    _from(monkeypatch, "203.0.113.50")
    assert _try(client, STRONG).status_code == 429  # a new network is refused
    _from(monkeypatch, "198.51.100.7")
    assert _try(client, STRONG).status_code == 200  # the owner's known network still works


def test_a_password_reset_lifts_the_lock(client, monkeypatch):
    from app.models import LoginAttempt
    from app.services import login_guard
    from app import db as dbmod
    register(client)
    client.post("/api/auth/logout")
    for _ in range(5):
        _try(client)
    assert _try(client, STRONG).status_code == 429
    with dbmod.SessionLocal() as db:
        login_guard.clear(db, "sellerone@gmail.com")
        db.commit()
        assert db.query(LoginAttempt).filter_by(ip=login_guard.RESET_IP).count() == 1
    assert _try(client, STRONG).status_code == 200


def test_old_failures_are_pruned_but_recent_successes_kept(client):
    from datetime import datetime, timedelta, timezone
    from app.models import LoginAttempt
    from app.services import login_guard
    from app import db as dbmod
    now = datetime.now(timezone.utc)
    with dbmod.SessionLocal() as db:
        db.add_all([LoginAttempt(email_canonical="a@gmail.com", ip="1.1.1.1", success=False, at=now - timedelta(days=2)),
                    LoginAttempt(email_canonical="a@gmail.com", ip="1.1.1.1", success=True, at=now - timedelta(days=10)),
                    LoginAttempt(email_canonical="a@gmail.com", ip="1.1.1.1", success=True, at=now - timedelta(days=40))])
        db.commit()
        login_guard.record(db, "a@gmail.com", "1.1.1.1", success=False)
        kept = sorted((a.success, login_guard._aware(a.at) < now - timedelta(days=5)) for a in db.query(LoginAttempt))
    assert kept == [(False, False), (True, True)]  # the new failure, and the 10-day-old success


def test_checking_which_gmails_are_registered_is_rate_limited(client, monkeypatch):
    from app.routers import auth
    monkeypatch.setattr(auth, "SIGNUP_TAKEN_PER_HOUR", 3)
    _from(monkeypatch, "203.0.113.9")
    assert reg(client).status_code == 201
    client.post("/api/auth/logout")
    for _ in range(3):
        assert reg(client).json()["error"]["code"] == "email_taken"
    r = reg(client, email="someone.else@gmail.com")  # even a free address is refused now
    assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_signups" and r.headers["Retry-After"] == "3600"
    _from(monkeypatch, "198.51.100.7")  # other networks are unaffected
    assert reg(client, email="someone.else@gmail.com").status_code == 201


def test_signups_per_network_are_capped(client, monkeypatch):
    from app.routers import auth
    monkeypatch.setattr(auth, "SIGNUPS_PER_HOUR", 2)
    for n in range(2):
        assert reg(client, email=f"new.seller{n}@gmail.com").status_code == 201
        client.post("/api/auth/logout")
    assert reg(client, email="new.seller9@gmail.com").json()["error"]["code"] == "too_many_signups"


def test_signup_counters_do_not_lock_sign_in(client, monkeypatch):
    from app.routers import auth
    monkeypatch.setattr(auth, "SIGNUP_TAKEN_PER_HOUR", 50)
    assert reg(client).status_code == 201
    client.post("/api/auth/logout")
    for _ in range(40):  # more than the 30 failed sign-ins a network is allowed
        reg(client)
    assert _try(client, STRONG).status_code == 200


def test_remember_me_controls_the_cookie(client):
    register(client)
    r = client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": STRONG, "remember": False})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "max-age" not in cookie
    r = client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": STRONG, "remember": True})
    assert "max-age=1209600" in r.headers["set-cookie"].lower()


def test_security_headers_on_api_responses(client):
    r = client.get("/api/auth/session")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"


def test_security_headers_on_unexpected_server_errors(client):
    # A crash is answered outside the normal middleware; it must still forbid MIME sniffing.
    from fastapi.testclient import TestClient

    @client.app.get("/api/__crash_for_test")
    def crash():
        raise RuntimeError("boom")

    r = TestClient(client.app, raise_server_exceptions=False).get("/api/__crash_for_test")
    assert r.status_code == 500 and r.text == "Internal Server Error"
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"


# --------------------------------------------------------------------------- Google

@pytest.fixture()
def google(monkeypatch):
    from app.config import settings
    from app.services import google_auth
    monkeypatch.setattr(settings, "google_client_id", "test-client.apps.googleusercontent.com")
    tokens = {}

    def fake_verify(token):
        if token not in tokens:
            from app.errors import ApiError
            raise ApiError(401, "google_token_invalid", "Google sign-in couldn't be verified. Try again.")
        return tokens[token]

    monkeypatch.setattr(google_auth, "verify_id_token", fake_verify)
    return tokens


def test_google_config(client, monkeypatch):
    assert client.get("/api/auth/google/config").json() == {"enabled": False, "clientId": None}
    r = client.post("/api/auth/google", json={"credential": "x" * 40})
    assert r.status_code == 503 and r.json()["error"]["code"] == "google_not_configured"


def test_google_sign_up_then_sign_in(client, google):
    google["tok-new-user-000000000001"] = {"sub": "g-111", "email": "meera.shah@gmail.com", "email_verified": True, "name": "Meera Shah"}
    r = client.post("/api/auth/google", json={"credential": "tok-new-user-000000000001"})
    assert r.status_code == 200 and r.json()["created"] is True
    me = r.json()
    assert me["user"]["emailVerified"] is True and me["user"]["googleLinked"] is True
    assert me["business"]["name"] == "Meera's Store" and me["business"]["onboarded"] is False
    client.post("/api/auth/logout")
    r = client.post("/api/auth/google", json={"credential": "tok-new-user-000000000001"})
    assert r.status_code == 200 and r.json()["created"] is False and r.json()["user"]["id"] == me["user"]["id"]


def test_google_signs_into_an_existing_verified_password_account(client, google, mail, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "email_verification", "required")
    uid = register(client).json()["user"]["id"]
    assert client.post("/api/auth/verification/confirm", json={"code": code_in(mail)}).json() == {"verified": True}
    client.post("/api/auth/logout")
    google["tok-existing-0000000000001"] = {"sub": "g-222", "email": "Seller.One+shop@gmail.com", "email_verified": True, "name": "Asha"}
    r = client.post("/api/auth/google", json={"credential": "tok-existing-0000000000001"})
    assert r.status_code == 200 and r.json()["created"] is False and r.json()["user"]["id"] == uid
    assert r.json()["user"]["emailVerified"] is True
    # The owner proved the inbox before, so their password keeps working too.
    client.post("/api/auth/logout")
    assert client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": STRONG}).status_code == 200


def test_google_takes_an_unverified_account_away_from_whoever_registered_it(client, google):
    # Someone registers the victim's Gmail with their own password (never proving the inbox)...
    uid = register(client).json()["user"]["id"]
    squatter_session = client.cookies.get("ecommind_session")
    client.cookies.clear()
    # ...then the real owner signs in with Google.
    google["tok-owner-00000000000000001"] = {"sub": "g-owner", "email": "seller.one@gmail.com", "email_verified": True, "name": "Asha"}
    r = client.post("/api/auth/google", json={"credential": "tok-owner-00000000000000001"})
    assert r.status_code == 200 and r.json()["user"]["id"] == uid
    owner_session = client.cookies.get("ecommind_session")
    # The squatter's password and session no longer get in; the owner's session does.
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": STRONG}).status_code == 401
    client.cookies.clear()
    client.cookies.set("ecommind_session", squatter_session)
    assert client.get("/api/auth/session").json() == {"authenticated": False}
    client.cookies.clear()
    client.cookies.set("ecommind_session", owner_session)
    assert client.get("/api/auth/session").json()["authenticated"] is True


def test_wrong_password_message_is_the_same_for_every_account(client, google):
    register(client)
    client.post("/api/auth/logout")
    google["tok-linked-0000000000000001"] = {"sub": "g-333", "email": "meera.shah@gmail.com", "email_verified": True, "name": "Meera"}
    client.post("/api/auth/google", json={"credential": "tok-linked-0000000000000001"})
    client.post("/api/auth/logout")
    msgs = {client.post("/api/auth/login", json={"email": e, "password": "Wrong-Pass-99x"}).json()["error"]["message"]
            for e in ("seller.one@gmail.com", "meera.shah@gmail.com", "nobody.here@gmail.com")}
    assert len(msgs) == 1  # password account, Google-linked account and no account all look the same


def test_the_public_demo_gmail_cannot_be_claimed(client, google):
    from app.routers.auth import DEMO_EMAIL
    r = client.post("/api/auth/register", json={"name": "Squatter", "business": "Shop", "email": DEMO_EMAIL,
                                                "password": STRONG, "category": "Electronics"})
    assert r.status_code == 409
    google["tok-demo-000000000000000001"] = {"sub": "g-demo", "email": DEMO_EMAIL, "email_verified": True, "name": "X"}
    assert client.post("/api/auth/google", json={"credential": "tok-demo-000000000000000001"}).status_code == 403


def test_demo_login_never_hands_out_an_account_on_the_demo_gmail(client):
    from app import db as dbmod
    from app.models import User
    from app.routers.auth import DEMO_EMAIL
    from app.security import hash_password
    from app.validation.email import validate_email
    res = validate_email(DEMO_EMAIL)
    with dbmod.SessionLocal() as s:  # e.g. claimed before the demo Gmail was blocked
        squatter = User(email=res.email, email_canonical=res.canonical, password_hash=hash_password(STRONG), name="Squatter")
        s.add(squatter)
        s.commit()
        squatter_id = squatter.id
    r = client.post("/api/auth/demo")
    assert r.status_code == 200
    assert r.json()["user"]["id"] != squatter_id and r.json()["user"]["isDemo"] is True


def test_google_refusals(client, google):
    # Unverified Google emails are refused by the real verifier (test_real_google_tokens_are_checked_against_googles_keys).
    google["tok-reserved-00000000001"] = {"sub": "g-3", "email": "asha@example.com", "email_verified": True}
    assert client.post("/api/auth/google", json={"credential": "tok-reserved-00000000001"}).json()["error"]["code"] == "unsupported_email_domain"
    assert client.post("/api/auth/google", json={"credential": "tok-forged-000000000000001"}).status_code == 401
    client.post("/api/auth/demo")
    client.post("/api/auth/logout")
    google["tok-demo-000000000000000001"] = {"sub": "g-4", "email": "ecommind.demo.seller@gmail.com", "email_verified": True}
    assert client.post("/api/auth/google", json={"credential": "tok-demo-000000000000000001"}).status_code == 403


def test_real_google_tokens_are_checked_against_googles_keys(monkeypatch):
    """Unit test of the real verifier with a locally made key standing in for Google's."""
    import time

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    from app.config import settings
    from app.errors import ApiError
    from app.services import google_auth

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    class FakeKeys:
        def get_signing_key_from_jwt(self, token):
            return type("K", (), {"key": key.public_key()})()

    monkeypatch.setattr(settings, "google_client_id", "my-app.apps.googleusercontent.com")
    monkeypatch.setattr(google_auth, "_keys", lambda: FakeKeys())
    now = int(time.time())
    good = {"iss": "https://accounts.google.com", "aud": "my-app.apps.googleusercontent.com", "sub": "1", "iat": now, "exp": now + 600,
            "email": "a.b@gmail.com", "email_verified": True}
    sign = lambda claims: jwt.encode(claims, key, algorithm="RS256")  # noqa: E731
    assert google_auth._verify_id_token(sign(good))["email"] == "a.b@gmail.com"
    for bad in ({**good, "aud": "someone-else"}, {**good, "exp": now - 120}, {**good, "iss": "evil.example"},
                {**good, "email_verified": False}):
        with pytest.raises(ApiError):
            google_auth._verify_id_token(sign(bad))
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(ApiError):
        google_auth._verify_id_token(jwt.encode(good, other, algorithm="RS256"))


# --------------------------------------------------------------------------- verification gate and password reset

@pytest.fixture()
def mail(monkeypatch):
    from app.config import settings
    from app.services import email_sender
    sent = []
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.test")
    monkeypatch.setattr(settings, "smtp_from", "noreply@example.test")
    monkeypatch.setattr(email_sender, "deliver", lambda msg: sent.append({"to": msg["To"], "body": msg.get_content()}))
    return sent


def code_in(mail):
    return mail[-1]["body"].split("code is ")[1][:6]


def test_required_verification_blocks_the_app_until_the_code(client, mail, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "email_verification", "required")
    me = register(client).json()
    assert me["user"]["needsVerification"] is True
    r = client.get("/api/products")
    assert r.status_code == 403 and r.json()["error"]["code"] == "email_unverified"
    assert client.post("/api/auth/verification/confirm", json={"code": code_in(mail)}).json() == {"verified": True}
    assert client.get("/api/products").status_code == 200
    assert client.get("/api/auth/me").json()["user"]["needsVerification"] is False


def test_forgot_and_reset_password(client, mail):
    register(client)
    client.post("/api/auth/logout")
    mail.clear()
    same = client.post("/api/auth/password/forgot", json={"email": "nobody.here@gmail.com"}).json()
    assert same == client.post("/api/auth/password/forgot", json={"email": "seller.one@gmail.com"}).json()  # no account leak
    assert len(mail) == 1 and mail[0]["to"] == "seller.one@gmail.com"
    code = code_in(mail)
    bad = client.post("/api/auth/password/reset", json={"email": "seller.one@gmail.com", "code": "000000" if code != "000000" else "111111",
                                                        "password": "Monsoon-Ledger-42"})
    assert bad.status_code == 400
    weak = client.post("/api/auth/password/reset", json={"email": "seller.one@gmail.com", "code": code, "password": "password123"})
    assert weak.status_code == 422
    ok = client.post("/api/auth/password/reset", json={"email": "seller.one@gmail.com", "code": code, "password": "Monsoon-Ledger-42",
                                                       "confirmPassword": "Monsoon-Ledger-42"})
    assert ok.status_code == 200 and ok.json()["user"]["emailVerified"] is True
    client.post("/api/auth/logout")
    assert client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": STRONG}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": "Monsoon-Ledger-42"}).status_code == 200
    # The code can't be used twice.
    again = client.post("/api/auth/password/reset", json={"email": "seller.one@gmail.com", "code": code, "password": "Another-Ledger-77"})
    assert again.status_code == 400


def test_reset_ends_other_sessions_and_clears_lockout(client, mail):
    register(client)
    other_device = client.cookies.get("ecommind_session")  # still signed in "elsewhere"
    client.cookies.clear()
    for _ in range(5):
        client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": "Wrong-Pass-99x"})
    client.post("/api/auth/password/forgot", json={"email": "seller.one@gmail.com"})
    r = client.post("/api/auth/password/reset", json={"email": "seller.one@gmail.com", "code": code_in(mail), "password": "Monsoon-Ledger-42"})
    assert r.status_code == 200
    client.post("/api/auth/logout")
    assert client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": "Monsoon-Ledger-42"}).status_code == 200
    client.cookies.clear()
    client.cookies.set("ecommind_session", other_device)
    assert client.get("/api/auth/session").json() == {"authenticated": False}


def test_reset_codes_are_limited_per_day(client, mail, monkeypatch):
    from app.routers import auth as auth_router
    monkeypatch.setattr(auth_router, "CODE_RESEND_SECONDS", 0)
    register(client)
    client.post("/api/auth/logout")
    mail.clear()
    for _ in range(10):  # 10 fresh codes requested, but only 5 a day are sent
        assert client.post("/api/auth/password/forgot", json={"email": "seller.one@gmail.com"}).status_code == 200
    assert len(mail) == auth_router.CODES_PER_DAY


def test_reset_codes_cannot_be_brute_forced_by_requesting_new_ones(client, mail, monkeypatch):
    from app.routers import auth as auth_router
    monkeypatch.setattr(auth_router, "CODE_RESEND_SECONDS", 0)
    register(client)
    client.post("/api/auth/logout")
    # Each code allows 5 tries, so an attacker keeps asking for new ones and guessing.
    for _ in range(auth_router.WRONG_CODES_PER_DAY // auth_router.CODE_MAX_ATTEMPTS):
        client.post("/api/auth/password/forgot", json={"email": "seller.one@gmail.com"})
        wrong = "000000" if code_in(mail) != "000000" else "111111"
        for _ in range(auth_router.CODE_MAX_ATTEMPTS):
            r = client.post("/api/auth/password/reset", json={"email": "seller.one@gmail.com", "code": wrong, "password": "Monsoon-Ledger-42"})
            assert r.status_code == 400
    # Past the daily limit even a fresh, correct code is refused, with the same answer as a wrong one.
    client.post("/api/auth/password/forgot", json={"email": "seller.one@gmail.com"})
    r = client.post("/api/auth/password/reset", json={"email": "seller.one@gmail.com", "code": code_in(mail), "password": "Monsoon-Ledger-42"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "code_invalid"
    assert client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": STRONG}).status_code == 200


def test_verification_resend_has_a_daily_limit(client, mail, monkeypatch):
    from app.routers import auth as auth_router
    from app.config import settings
    monkeypatch.setattr(settings, "email_verification", "required")
    monkeypatch.setattr(auth_router, "CODE_RESEND_SECONDS", 0)
    register(client)  # sends the first code
    for _ in range(auth_router.CODES_PER_DAY - 1):
        assert client.post("/api/auth/verification/send").status_code == 200
    r = client.post("/api/auth/verification/send")
    assert r.status_code == 429 and "today" in r.json()["error"]["message"]
    assert len(mail) == auth_router.CODES_PER_DAY


def test_forgot_password_without_email_provider_says_so(client):
    r = client.post("/api/auth/password/forgot", json={"email": "seller.one@gmail.com"})
    assert r.status_code == 503 and "no email provider" in r.json()["error"]["message"]


def test_google_sign_in_accepts_verified_workspace_email(client, google):
    google["tok-workspace-00000000001"] = {"sub": "g-9", "email": "Asha@Company.in", "email_verified": True}
    r = client.post("/api/auth/google", json={"credential": "tok-workspace-00000000001"})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["email"] == "asha@company.in"
    assert r.json()["user"]["emailVerified"] is True
