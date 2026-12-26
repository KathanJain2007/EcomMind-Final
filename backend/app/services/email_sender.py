"""Outgoing email for verification codes.

If SMTP isn't configured, `send` raises EmailNotConfigured and callers tell the
user plainly that no email was sent. Nothing pretends a message went out.
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage

import certifi

from ..config import settings

log = logging.getLogger("ecommind.email")


class EmailNotConfigured(Exception):
    pass


class EmailSendFailed(Exception):
    pass


# Tests swap this for a fake.
def _deliver(msg: EmailMessage) -> None:
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as s:
        if settings.smtp_starttls:
            # Python skips the certificate check here unless it is given a context.
            s.starttls(context=ssl.create_default_context(cafile=certifi.where()))
        if settings.smtp_username:
            # Google shows app passwords in groups of four, and the copied gaps can be non-breaking spaces.
            gmail = settings.smtp_host.lower() == "smtp.gmail.com"
            s.login(settings.smtp_username, "".join(settings.smtp_password.split()) if gmail else settings.smtp_password)
        s.send_message(msg)


deliver = _deliver


def _send(to: str, subject: str, body: str) -> None:
    if not settings.email_provider_configured:
        raise EmailNotConfigured()
    msg = EmailMessage()
    msg["From"] = settings.smtp_sender
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        deliver(msg)
    except (OSError, smtplib.SMTPException, ValueError) as e:  # ValueError: a password that isn't plain ASCII
        # The kind of failure only: the server's reply can contain the address.
        log.warning("email not sent: %s %s", type(e).__name__, getattr(e, "smtp_code", ""))
        raise EmailSendFailed() from e


def send_verification_code(to: str, code: str) -> None:
    _send(to, "Your EcomMind verification code",
          f"Your EcomMind verification code is {code}. It expires in 10 minutes.\n\n"
          "If you didn't create an EcomMind account, you can ignore this email.")


def send_password_reset_code(to: str, code: str) -> None:
    _send(to, "Reset your EcomMind password",
          f"Your EcomMind password reset code is {code}. It expires in 15 minutes.\n\n"
          "If you didn't ask to reset your password, ignore this email: your password stays the same.")
