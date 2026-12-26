"""How outgoing email is set up. Nothing here connects to a mail server."""
import logging
import smtplib
import ssl

import pytest
from conftest import register

from app.config import Settings, settings
from app.routers import auth
from app.services import email_sender


class FakeServer:
    """Stands in for smtplib.SMTP and records what it was asked to do."""
    refuse = False

    def __init__(self, host, port, timeout):
        self.calls = {"address": (host, port)}
        FakeServer.last = self.calls

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def starttls(self, context=None):
        self.calls["tls"] = context

    def login(self, user, password):
        password.encode("ascii")  # as smtplib does
        if self.refuse:
            raise smtplib.SMTPAuthenticationError(535, b"bad login for seller.one@gmail.com")
        self.calls["login"] = (user, password)

    def send_message(self, msg):
        self.calls["from"], self.calls["to"] = msg["From"], msg["To"]


@pytest.fixture()
def gmail(monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP", FakeServer)
    monkeypatch.setattr(FakeServer, "refuse", False)
    monkeypatch.setattr(settings, "smtp_host", "smtp.gmail.com")
    monkeypatch.setattr(settings, "smtp_username", "shop@gmail.com")
    monkeypatch.setattr(settings, "smtp_password", "abcd\u00a0efgh ijkl mnop")  # as copied from Google's page
    monkeypatch.setattr(settings, "smtp_from", "")


def test_gmail_works_with_three_settings(gmail):
    assert settings.email_provider_configured
    email_sender.send_password_reset_code("seller.one@gmail.com", "123456")
    sent = FakeServer.last
    assert sent["address"] == ("smtp.gmail.com", 587)
    assert sent["login"] == ("shop@gmail.com", "abcdefghijklmnop")
    assert sent["from"] == "EcomMind <shop@gmail.com>" and sent["to"] == "seller.one@gmail.com"
    assert sent["tls"].verify_mode == ssl.CERT_REQUIRED and sent["tls"].check_hostname


@pytest.mark.parametrize("problem", ["refused", "not ascii"])
def test_a_failed_email_is_logged_without_the_address_and_sign_up_still_works(client, gmail, monkeypatch, caplog, problem):
    monkeypatch.setattr(settings, "email_verification", "required")
    if problem == "refused":
        monkeypatch.setattr(FakeServer, "refuse", True)
    else:
        monkeypatch.setattr(settings, "smtp_password", "pässword")
    with caplog.at_level(logging.WARNING):
        r = register(client)
    assert r.status_code == 201 and r.json()["verificationSent"] is False
    assert "email not sent" in caplog.text and "seller.one" not in caplog.text


def test_sign_up_sends_no_code_it_will_not_ask_for(client, gmail, monkeypatch):
    monkeypatch.setattr(settings, "email_verification", "optional")
    FakeServer.last = None
    assert register(client).json()["verificationSent"] is False
    assert FakeServer.last is None


def test_password_reset_requests_are_limited_per_network(client, gmail, monkeypatch):
    monkeypatch.setattr(auth, "FORGOTS_PER_HOUR", 2)
    ask = lambda: client.post("/api/auth/password/forgot", json={"email": "nobody.here@gmail.com"}).status_code  # noqa: E731
    assert [ask(), ask(), ask()] == [200, 200, 429]


def test_blank_settings_mean_off_and_do_not_crash(monkeypatch):
    for name in ("SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_FROM"):
        monkeypatch.setenv(name, "")
    blank = Settings()
    assert blank.smtp_port == 587 and not blank.email_provider_configured
