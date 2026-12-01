"""Outgoing email for verification codes.

If SMTP isn't configured, `send` raises EmailNotConfigured and callers tell the
user plainly that no email was sent. Nothing pretends a message went out.
"""
from __future__ import annotations

import smtplib
from email.message import EmailMessage

from ..config import settings


class EmailNotConfigured(Exception):
    pass


class EmailSendFailed(Exception):
    pass


# Tests swap this for a fake.
def _deliver(msg: EmailMessage) -> None:
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as s:
        if settings.smtp_starttls:
            s.starttls()
        if settings.smtp_username:
            s.login(settings.smtp_username, settings.smtp_password)
        s.send_message(msg)


deliver = _deliver


def _send(to: str, subject: str, body: str) -> None:
    if not settings.email_provider_configured:
        raise EmailNotConfigured()
    msg = EmailMessage()
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        deliver(msg)
    except (OSError, smtplib.SMTPException) as e:
        raise EmailSendFailed() from e


def send_verification_code(to: str, code: str) -> None:
    _send(to, "Your EcomMind verification code",
          f"Your EcomMind verification code is {code}. It expires in 10 minutes.\n\n"
          "If you didn't create an EcomMind account, you can ignore this email.")


def send_password_reset_code(to: str, code: str) -> None:
    _send(to, "Reset your EcomMind password",
          f"Your EcomMind password reset code is {code}. It expires in 15 minutes.\n\n"
          "If you didn't ask to reset your password, ignore this email: your password stays the same.")
