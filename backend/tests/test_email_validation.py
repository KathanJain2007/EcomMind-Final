import pytest

from app.validation.email import INVALID_FORMAT, MESSAGES, UNSUPPORTED_DOMAIN, validate_email

# Mirrored in src/lib/validation/validation.test.ts so browser and server rules can't drift apart.


@pytest.mark.parametrize("raw, expected", [
    ("asha.rao@gmail.com", "asha.rao@gmail.com"),
    ("Asha.Rao@Gmail.COM", "asha.rao@gmail.com"),          # uppercase domain + local part
    ("  asharao99@gmail.com  ", "asharao99@gmail.com"),     # surrounding whitespace trimmed
    ("asharao+shop@gmail.com", "asharao+shop@gmail.com"),   # +tag allowed
    ("abc123@GMAIL.com", "abc123@gmail.com"),
    ("asharao@yahoo.com", "asharao@yahoo.com"),             # any domain
    ("Asha.Rao@UrbanNest.in", "asha.rao@urbannest.in"),
    ("asha_rao+orders@company.co.in", "asha_rao+orders@company.co.in"),
    ("asharao@googlemail.com", "asharao@googlemail.com"),
])
def test_valid_email(raw, expected):
    r = validate_email(raw)
    assert r.ok, r
    assert r.email == expected


def test_gmail_canonical_form_ignores_dots_tags_and_googlemail():
    ids = {validate_email(e).canonical for e in ("a.s.h.a.rao+x@gmail.com", "asharao@gmail.com", "AshaRao@googlemail.com")}
    assert ids == {"asharao@gmail.com"}


def test_other_providers_keep_dots_and_tags():
    assert validate_email("a.sha+x@urbannest.in").canonical == "a.sha+x@urbannest.in"
    assert validate_email("a.sha+x@urbannest.in").canonical != validate_email("asha@urbannest.in").canonical


@pytest.mark.parametrize("raw", [
    "", "   ", "plainaddress", "@gmail.com", "asharao@", "asha rao@gmail.com", "asharao@@gmail.com",
    "asharao@gmail", "asharao@gmail..com", ".asharao@gmail.com", "asharao.@gmail.com", "asha..rao@gmail.com",
    "a" * 31 + "@gmail.com",
    "asha_rao@gmail.com",                  # underscores aren't allowed in Gmail usernames
    "asha@urbannest",                      # no TLD
    "a" * 65 + "@urbannest.in",            # local part over 64
], ids=lambda s: repr(s))
def test_invalid_format(raw):
    r = validate_email(raw)
    assert not r.ok
    assert r.code == INVALID_FORMAT
    assert r.message == "Please enter a valid email address."


@pytest.mark.parametrize("raw", ["asha@example.com", "asha@shop.test", "asha@mail.invalid", "asha@EXAMPLE.org"])
def test_reserved_domains(raw):
    r = validate_email(raw)
    assert not r.ok
    assert r.code == UNSUPPORTED_DOMAIN
    assert r.message == MESSAGES[UNSUPPORTED_DOMAIN]


def test_non_string_input():
    assert validate_email(None).code == INVALID_FORMAT
    assert validate_email(123).code == INVALID_FORMAT


def test_short_usernames_are_valid():
    for addr in ("aryan@gmail.com", "aryan123@gmail.com", "abc@gmail.com", "a@urbannest.in"):
        assert validate_email(addr).ok, addr
