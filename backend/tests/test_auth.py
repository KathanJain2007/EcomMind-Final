import logging

from conftest import register


def test_register_and_login_with_gmail(client):
    r = register(client, email="  Seller.One@GMAIL.com ")
    assert r.status_code == 201
    assert r.json()["user"]["email"] == "seller.one@gmail.com"
    assert "ecommind_session" in r.cookies or client.cookies.get("ecommind_session")

    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401

    r = client.post("/api/auth/login", json={"email": "SELLER.ONE@gmail.com", "password": "Tr4de-Desk-Mumbai"})
    assert r.status_code == 200, r.text
    assert client.get("/api/auth/me").json()["user"]["email"] == "seller.one@gmail.com"


def test_register_accepts_any_email_domain(client):
    for i, email in enumerate(["asha@yahoo.com", "Asha.Rao@UrbanNest.in", "asha+orders@company.co.in"]):
        r = register(client, email=email)
        assert r.status_code == 201, r.text
        assert r.json()["user"]["email"] == email.lower()
        client.post("/api/auth/logout")


def test_register_rejects_reserved_domains_even_without_frontend(client):
    r = register(client, email="asha@example.com")
    assert r.status_code == 422
    assert r.json()["error"] == {"code": "unsupported_email_domain", "field": "email",
                                 "message": "That domain can't receive email. Use an address you can open."}


def test_non_gmail_duplicates_match_case_insensitively(client):
    assert register(client, email="asha@urbannest.in").status_code == 201
    client.post("/api/auth/logout")
    r = register(client, email="ASHA@UrbanNest.IN")
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_taken"
    client.post("/api/auth/logout")
    assert register(client, email="asha+x@urbannest.in").status_code == 201  # a different inbox elsewhere


def test_register_rejects_bad_format(client):
    r = register(client, email="not an email")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "invalid_email"
    assert r.json()["error"]["message"] == "Please enter a valid email address."


def test_duplicate_registration_by_normalised_email(client):
    assert register(client, email="seller.one@gmail.com").status_code == 201
    client.post("/api/auth/logout")
    for dup in ["SELLER.ONE@gmail.com", " seller.one@GMAIL.COM ", "sellerone@gmail.com", "seller.one+shop@gmail.com"]:
        r = register(client, email=dup)
        assert r.status_code == 409, dup
        assert r.json()["error"]["code"] == "email_taken"


def test_login_uses_same_rules(client):
    register(client)
    client.post("/api/auth/logout")
    r = client.post("/api/auth/login", json={"email": "seller.one@example.com", "password": "Tr4de-Desk-Mumbai"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_email_domain"
    r = client.post("/api/auth/login", json={"email": "seller.one@yahoo.com", "password": "Tr4de-Desk-Mumbai"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_credentials"  # valid shape, no account
    r = client.post("/api/auth/login", json={"email": "seller one@gmail.com", "password": "Tr4de-Desk-Mumbai"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_email"
    r = client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": "wrong-pass"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_credentials"
    r = client.post("/api/auth/login", json={"email": "nobody.here@gmail.com", "password": "Tr4de-Desk-Mumbai"})
    assert r.status_code == 401


def test_password_not_stored_or_logged(client, caplog):
    caplog.set_level(logging.DEBUG)
    register(client, password="Sup3r-Secret-Pw")
    client.post("/api/auth/login", json={"email": "seller.one@gmail.com", "password": "Sup3r-Secret-Pw"})
    assert "Sup3r-Secret-Pw" not in caplog.text
    session_cookie = client.cookies.get("ecommind_session")
    assert session_cookie and session_cookie not in caplog.text
    from app import db as dbmod
    from app.models import AuthSession, User
    with dbmod.SessionLocal() as s:
        u = s.query(User).one()
        assert (u.password_hash.startswith("scrypt$") or u.password_hash.startswith("pbkdf2$")) and "Sup3r" not in u.password_hash
        assert all(sess.token_hash != session_cookie for sess in s.query(AuthSession))


def test_validation_errors_do_not_echo_password(client):
    r = client.post("/api/auth/register", json={"name": "A", "business": "B", "email": "seller.one@gmail.com", "password": "x" * 200})
    assert r.status_code == 422
    assert "xxxxxxxx" not in r.text


def test_email_verification_does_not_pretend_to_send(client):
    register(client)
    r = client.post("/api/auth/verification/send")
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "email_provider_not_configured"
    assert "no code was sent" in r.json()["error"]["message"]


def test_email_verification_with_provider(client, monkeypatch):
    from app.config import settings
    from app.services import email_sender
    sent = {}
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.test")
    monkeypatch.setattr(settings, "smtp_from", "noreply@example.test")
    monkeypatch.setattr(email_sender, "deliver", lambda msg: sent.update(body=msg.get_content(), to=msg["To"]))
    monkeypatch.setattr(settings, "email_verification", "required")
    assert register(client).json()["verificationSent"] is True  # sign-up sends the code straight away
    assert sent["to"] == "seller.one@gmail.com"
    assert client.post("/api/auth/verification/send").status_code == 429  # no second code within a minute
    code = sent["body"].split("code is ")[1][:6]
    assert client.post("/api/auth/verification/confirm", json={"code": "000000" if code != "000000" else "111111"}).status_code == 400
    assert client.post("/api/auth/verification/confirm", json={"code": code}).json() == {"verified": True}
    assert client.get("/api/auth/me").json()["user"]["emailVerified"] is True


def test_demo_login(client):
    r = client.post("/api/auth/demo")
    assert r.status_code == 200
    assert r.json()["business"]["demoLoaded"] is True
    assert r.json()["user"]["name"] == "John Doe"
    assert r.json()["user"]["isDemo"] is True


def _demo_business_id(client) -> int:
    r = client.post("/api/auth/demo")
    assert r.status_code == 200, r.text
    return r.json()["business"]["id"]


def test_each_demo_login_gets_a_private_copy(client):
    first = _demo_business_id(client)
    assert client.patch("/api/business/profile", json={"name": "Defaced Store"}).status_code == 200
    client.post("/api/auth/logout")

    second = _demo_business_id(client)  # the next visitor
    assert second != first
    assert client.get("/api/business/profile").json()["name"] == "UrbanNest Living"
    assert len(client.get("/api/products").json()["products"]) == 6  # five products and a bundle


def test_demo_login_again_keeps_the_open_copy(client):
    first = _demo_business_id(client)
    client.patch("/api/business/profile", json={"name": "My Test Shop"})
    assert _demo_business_id(client) == first
    assert client.get("/api/business/profile").json()["name"] == "My Test Shop"


def test_expired_demo_copies_are_deleted(client):
    from datetime import datetime, timedelta, timezone
    from app import db as dbmod
    from app.models import Business, Product, SalesDaily, User
    from app.seed import purge_expired_demos

    old = _demo_business_id(client)
    client.post("/api/auth/logout")
    register(client)  # a real seller, who must never be purged
    client.post("/api/demo/load")
    client.post("/api/auth/logout")
    with dbmod.SessionLocal() as s:
        for u in s.query(User).all():
            u.created_at = datetime.now(timezone.utc) - timedelta(hours=25)
        s.commit()

    _demo_business_id(client)  # opening a new copy clears out expired ones
    with dbmod.SessionLocal() as s:
        assert s.get(Business, old) is None
        assert s.query(Product).filter(Product.business_id == old).count() == 0
        assert s.query(SalesDaily).filter(SalesDaily.business_id == old).count() == 0
        assert s.query(User).filter(User.is_demo.is_(False)).count() == 1
        assert purge_expired_demos(s) == 0


def test_demo_copies_per_network_are_limited(client, monkeypatch):
    from app.routers import auth
    monkeypatch.setattr(auth, "DEMO_STARTS_PER_HOUR", 2)
    for _ in range(2):
        _demo_business_id(client)
        client.post("/api/auth/logout")
    r = client.post("/api/auth/demo")
    assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_demos"


def test_session_endpoint(client):
    assert client.get("/api/auth/session").json() == {"authenticated": False}
    register(client)
    body = client.get("/api/auth/session").json()
    assert body["authenticated"] is True and body["user"]["email"] == "seller.one@gmail.com"


def test_short_gmail_username_is_accepted(client):
    r = client.post("/api/auth/register", json={"name": "Aryan", "business": "Aryan Traders", "email": "aryan@gmail.com",
                                                "password": "Tr4de-Desk-Mumbai", "category": "Fashion"})
    assert r.status_code == 201, r.text
    assert r.json()["user"]["email"] == "aryan@gmail.com"


def test_register_saves_location_and_gstin(client):
    r = client.post("/api/auth/register", json={"name": "Asha", "business": "Asha Traders", "email": "asharao77@gmail.com", "password": "Tr4de-Desk-Mumbai",
                                                "location": "Bengaluru, Karnataka, India", "gstin": "27aapfu0939f1zv"})
    assert r.status_code == 201, r.text
    p = client.get("/api/business/profile").json()
    assert p["location"]["text"] == "Bengaluru, Karnataka, India" and p["location"]["verified"] is False
    assert p["gstin"] == "27AAPFU0939F1ZV"


def test_register_with_bad_gstin_creates_nothing(client):
    body = {"name": "Asha", "business": "Asha Traders", "email": "asharao78@gmail.com", "password": "Tr4de-Desk-Mumbai"}
    r = client.post("/api/auth/register", json={**body, "gstin": "27ABCDE1234F1Z5"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "gstin_checksum"
    assert client.post("/api/auth/register", json=body).status_code == 201  # the email wasn't used up


def test_demo_workspace_has_sample_deals(client):
    client.post("/api/auth/demo")
    negs = client.get("/api/negotiations").json()
    negs = negs.get("negotiations", negs) if isinstance(negs, dict) else negs
    assert sorted(n["status"] for n in negs) == ["agreed", "agreed", "agreed", "agreed", "offer_received"]

    s = client.get("/api/escrows/summary").json()
    assert s["byStatus"]["released"]["count"] == 1
    assert s["byStatus"]["dispatched"]["count"] == 1
    assert s["byStatus"]["locked"]["count"] == 1
    # Agreed through the negotiation strategy: earbuds at Supplier B's ₹180 floor, the lamp at ₹580.
    # The phone cases arrived a few units short, so their payment waits for the dispute window.
    cases = next(e for e in client.get("/api/escrows").json()["escrows"] if e["sku"] == "PHN-003")
    assert cases["status"] == "delivered" and cases["passedQty"] == 186 and cases["dueToWallet"] == 14 * cases["unitPrice"]
    assert s["held"] == (150 * 180 + 50 * 580) * 100 + cases["amount"]

    w = client.get("/api/wallet").json()
    assert w["balance"] >= 0
    # The samples are dated in the past, so they leave today's mandate budget alone.
    assert client.get("/api/mandate").json()["today"]["consumed"] < 1_000_00
    # Delivery of the released deal reached stock.
    stock = {p["sku"]: p["stock"] for p in client.get("/api/products").json()["products"]}
    assert stock["BOT-004"] == 75 + 100 - 1  # one went out in a Fitness Starter Kit
    assert stock["PHN-003"] == 180 + 186 - 4


def test_reload_demo_in_a_demo_workspace_keeps_the_deals(client):
    client.post("/api/auth/demo")
    assert client.post("/api/demo/load").status_code == 200
    assert client.get("/api/escrows/summary").json()["total"] == 4
