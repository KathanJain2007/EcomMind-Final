"""Email validation for sign-up and sign-in: any domain, with Gmail's own rules for Gmail.

Kept rule-for-rule identical to src/lib/validation/email.ts so the browser and
the API never disagree. Steps:

1. Trim surrounding whitespace.
2. Check the general address shape (one "@", a valid local part of at most 64
   characters, a domain of valid labels with a letter TLD). Failure -> INVALID_FORMAT.
3. Reserved names that can never receive mail (example.com, .test, .invalid,
   .localhost, .example) -> UNSUPPORTED_DOMAIN.
4. Gmail (gmail.com, googlemail.com): the local part must follow Gmail's rules,
   up to 30 letters, digits or dots, no leading/trailing/double dot, plus an
   optional "+tag". Failure -> INVALID_FORMAT. There's no minimum length: Gmail's
   6-letter floor only applies to new sign-ups.

Ownership is proven separately, by the 6-digit code sent to the address (or by
Google sign-in), not by the domain.

The stored address is lower-cased. For uniqueness we also compute a canonical
form. Gmail delivers a.b+shop@gmail.com, ab@gmail.com and ab@googlemail.com to
one inbox, so for Gmail the dots and "+tag" are removed and the domain unified.
Other providers handle dots and tags differently, so their canonical form is
simply the lower-cased address.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

INVALID_FORMAT = "invalid_email"
UNSUPPORTED_DOMAIN = "unsupported_email_domain"

MESSAGES = {
    INVALID_FORMAT: "Please enter a valid email address.",
    UNSUPPORTED_DOMAIN: "That domain can't receive email. Use an address you can open.",
}

GMAIL_DOMAIN = "gmail.com"
GMAIL_DOMAINS = frozenset({"gmail.com", "googlemail.com"})
# RFC 2606 / 6761 names reserved for documentation and testing.
RESERVED_DOMAINS = frozenset({"example.com", "example.net", "example.org"})
RESERVED_TLDS = frozenset({"test", "invalid", "localhost", "example"})
MAX_LENGTH = 254

# General shape: dot-atom local part, then a domain of LDH labels with a TLD.
_LOCAL_ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
_GENERAL_RE = re.compile(
    rf"^{_LOCAL_ATOM}(?:\.{_LOCAL_ATOM})*@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$"
)
# Gmail username: 1-30 chars of letters/digits/dots, no leading/trailing/double
# dot. Optional "+tag" for sub-addressing.
_GMAIL_USER_RE = re.compile(r"^(?=.{1,30}$)[a-z0-9]+(?:\.[a-z0-9]+)*$")
_GMAIL_TAG_RE = re.compile(r"^[a-z0-9._-]{1,40}$")


@dataclass(frozen=True)
class EmailCheck:
    ok: bool
    email: str | None = None  # normalised (trimmed, lower-cased)
    canonical: str | None = None  # one value per real inbox, for uniqueness
    code: str | None = None
    message: str | None = None


def _fail(code: str) -> EmailCheck:
    return EmailCheck(ok=False, code=code, message=MESSAGES[code])


def is_gmail(email: str) -> bool:
    return email.rsplit("@", 1)[-1].lower() in GMAIL_DOMAINS


def validate_email(raw: object) -> EmailCheck:
    if not isinstance(raw, str):
        return _fail(INVALID_FORMAT)
    value = raw.strip()
    if not value or len(value) > MAX_LENGTH or any(ch.isspace() for ch in value):
        return _fail(INVALID_FORMAT)
    if value.count("@") != 1 or not _GENERAL_RE.match(value):
        return _fail(INVALID_FORMAT)

    local, domain = value.rsplit("@", 1)
    if len(local) > 64:
        return _fail(INVALID_FORMAT)
    local, domain = local.lower(), domain.lower()
    if domain in RESERVED_DOMAINS or domain.rsplit(".", 1)[-1] in RESERVED_TLDS:
        return _fail(UNSUPPORTED_DOMAIN)

    if domain not in GMAIL_DOMAINS:
        email = f"{local}@{domain}"
        return EmailCheck(ok=True, email=email, canonical=email)

    user, _, tag = local.partition("+")
    if not _GMAIL_USER_RE.match(user):
        return _fail(INVALID_FORMAT)
    if "+" in local and not _GMAIL_TAG_RE.match(tag):
        return _fail(INVALID_FORMAT)
    return EmailCheck(ok=True, email=f"{local}@{domain}", canonical=f"{user.replace('.', '')}@{GMAIL_DOMAIN}")
