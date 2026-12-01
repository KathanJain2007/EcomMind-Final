"""Sign in with Google: checks the ID token Google gives the browser.

The browser shows Google's own button (Google Identity Services). After the
person picks their account, Google hands the page a signed ID token (a JWT).
The server trusts it only after checking, with Google's published keys, that:

* the signature is Google's (RS256, keys from GOOGLE_CERTS_URL, cached);
* it was issued for this app (aud = GOOGLE_CLIENT_ID) by Google (iss);
* it hasn't expired;
* Google has verified the email address.

That proves the person controls the Gmail inbox, without a password.
"""
from __future__ import annotations

import jwt

from ..config import settings
from ..errors import ApiError

GOOGLE_CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("accounts.google.com", "https://accounts.google.com")

_jwks: jwt.PyJWKClient | None = None


def _keys() -> jwt.PyJWKClient:
    global _jwks
    if _jwks is None:
        _jwks = jwt.PyJWKClient(GOOGLE_CERTS_URL, cache_keys=True, lifespan=3600, timeout=5)
    return _jwks


def _verify_id_token(token: str) -> dict:
    if not settings.google_client_id:
        raise ApiError(503, "google_not_configured", "Google sign-in isn't set up on this server yet.")
    try:
        key = _keys().get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=settings.google_client_id, leeway=30,
                            options={"require": ["exp", "iat", "iss", "aud", "sub"]})
    except jwt.PyJWKClientError:
        raise ApiError(503, "google_unavailable", "Couldn't reach Google to check your sign-in. Try again in a moment.")
    except jwt.PyJWTError:
        raise ApiError(401, "google_token_invalid", "Google sign-in couldn't be verified. Try again.")
    if claims.get("iss") not in ISSUERS:
        raise ApiError(401, "google_token_invalid", "Google sign-in couldn't be verified. Try again.")
    if claims.get("email_verified") is not True or not claims.get("email"):
        raise ApiError(401, "google_email_unverified", "Google hasn't verified this account's email address.")
    return claims


# Tests swap this for a fake that returns claims.
verify_id_token = _verify_id_token
