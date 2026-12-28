import os
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ["GOOGLE_MAPS_API_KEY"] = ""
os.environ["SMTP_HOST"] = ""
os.environ["GOOGLE_CLIENT_ID"] = ""  # tests that need Google sign-in turn it on themselves
os.environ["ADMIN_EMAIL"] = ""

from fastapi.testclient import TestClient  # noqa: E402

from cryptography.fernet import Fernet  # noqa: E402

for name in ("SHOPIFY_CLIENT_ID", "SHOPIFY_CLIENT_SECRET", "AMAZON_APP_ID", "AMAZON_CLIENT_ID", "AMAZON_CLIENT_SECRET", "FLIPKART_APP_ID",
             "FLIPKART_APP_SECRET", "CRON_SECRET", "PUBLIC_URL", "WHATSAPP_TOKEN", "WHATSAPP_PHONE_ID", "WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN",
             "WHATSAPP_OPEN", "COURIER_OPEN", "WHATSAPP_SHOPIFY_PHONES", "GST_CHECK_KEY"):
    os.environ[name] = ""
os.environ["OPEN_CHANNELS"] = "shopify,amazon,flipkart"
os.environ["CONNECTION_KEYS"] = Fernet.generate_key().decode()

import httpx  # noqa: E402

from app import db as dbmod  # noqa: E402
from app.integrations.channels import base as channel_base  # noqa: E402
from app.main import create_app  # noqa: E402

VALID_GSTIN = "27AAPFU0939F1ZV"


def _no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"a test tried to reach {request.url.host}")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No test reaches a real channel, and nothing syncs behind a test's back. A test that wants either sets it up."""
    from app.services import channel_sync, shipping, whatsapp
    monkeypatch.setattr(channel_base, "transport", httpx.MockTransport(_no_network))
    monkeypatch.setattr(channel_sync, "wake", lambda ids: None)
    monkeypatch.setattr(whatsapp, "wake", lambda: None)
    monkeypatch.setattr(shipping, "wake", lambda: None)


@pytest.fixture()
def client(tmp_path):
    dbmod.configure(f"sqlite:///{tmp_path / 'test.db'}")
    with TestClient(create_app()) as c:
        yield c


def register(client, email="seller.one@gmail.com", password="Tr4de-Desk-Mumbai", name="Asha Rao", business="Asha Store"):
    return client.post("/api/auth/register", json={"name": name, "business": business, "email": email,
                                                   "password": password, "category": "Electronics"})


@pytest.fixture()
def seller(client):
    r = register(client)
    assert r.status_code == 201, r.text
    r = client.post("/api/demo/load")
    assert r.status_code == 200, r.text
    return client


def key() -> str:
    return "test-" + uuid.uuid4().hex
