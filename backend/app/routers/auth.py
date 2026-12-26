"""Registration, login (password or Google), logout, sessions, email verification and password reset."""
from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..deps import SESSION_COOKIE, current_user, is_admin
from ..errors import ApiError
from ..models import AuthSession, Business, EmailVerification, User
from ..security import DUMMY_HASH, hash_password, new_token, token_hash, verify_password
from ..seed import ensure_mandate, load_demo_business, purge_expired_demos, refresh_demo_sales
from ..services import email_sender, google_auth, login_guard
from ..validation.email import validate_email
from ..validation.gstin import mask
from ..validation.password import MAX_LENGTH as PASSWORD_MAX, check_password

log = logging.getLogger("ecommind.auth")
router = APIRouter(prefix="/api/auth", tags=["auth"])

DEMO_EMAIL = "ecommind.demo.seller@gmail.com"
DEMO_NAME = "John Doe"
# Demo workspaces one network (IP) may open per hour; each one is a full copy of the sample data.
DEMO_STARTS_PER_HOUR = 10
DEMO_START_KEY = "demo:start"
CODE_MINUTES = {"verify": 10, "reset": 15}
CODE_RESEND_SECONDS = 60
CODE_MAX_ATTEMPTS = 5
# Per account and purpose, per 24 hours: stops endless re-issuing (5 guesses per new code) from
# brute-forcing a 6-digit code, and stops the resend button being used to flood someone's inbox.
CODES_PER_DAY = 5
WRONG_CODES_PER_DAY = 10
# Per network, per hour. Sign-up has to say when an email is already registered (until email codes are
# required, a new account is signed in at once and an existing one can't be), so these limits stop it
# being used to test long lists of addresses.
SIGNUPS_PER_HOUR = 30
SIGNUP_TAKEN_PER_HOUR = 10
SIGNUP_KEY = "signup:attempt"
SIGNUP_TAKEN_KEY = "signup:taken"
# Reset codes one network may ask for per hour, for any address. Sending takes a moment, so a slow answer
# hints that an account exists; this stops long lists being tested that way, and protects the mailbox.
FORGOTS_PER_HOUR = 20
FORGOT_KEY = "password:forgot"


class RegisterIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    business: str = Field(min_length=1, max_length=160)
    email: str = Field(max_length=400)
    password: str = Field(max_length=PASSWORD_MAX)
    confirmPassword: str | None = Field(default=None, max_length=PASSWORD_MAX)
    category: str | None = Field(default=None, max_length=80)
    location: str | None = Field(default=None, max_length=300)
    gstin: str | None = Field(default=None, max_length=40)


class LoginIn(BaseModel):
    email: str = Field(max_length=400)
    password: str = Field(max_length=PASSWORD_MAX)
    remember: bool = True


class GoogleIn(BaseModel):
    credential: str = Field(min_length=20, max_length=4096)
    remember: bool = True


class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class ForgotIn(BaseModel):
    email: str = Field(max_length=400)


class ResetIn(BaseModel):
    email: str = Field(max_length=400)
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    password: str = Field(max_length=PASSWORD_MAX)
    confirmPassword: str | None = Field(default=None, max_length=PASSWORD_MAX)
    remember: bool = True


def _check_email(raw: str):
    res = validate_email(raw)
    if not res.ok:
        raise ApiError(422, res.code, res.message, field="email")
    return res


def _refuse_demo_email(canonical: str) -> None:
    """The demo address is public (it's in the source and shown in every demo workspace), so no real
    account may use it: a squatter's account would look like the official demo."""
    if canonical == validate_email(DEMO_EMAIL).canonical:
        raise ApiError(409, "email_taken", "An account with this email address already exists. Sign in instead.", field="email")


def _check_new_password(password: str, confirm: str | None, *, name: str, email: str, business: str = "") -> None:
    if confirm is not None and confirm != password:
        raise ApiError(422, "password_mismatch", "The two passwords don't match.", field="confirmPassword")
    check = check_password(password, name=name, email=email, business=business)
    if not check.ok:
        raise ApiError(422, "weak_password", f"Choose a stronger password. {check.message}", field="password",
                       details={"issues": check.issues})


def _start_session(db: Session, response: Response, user: User, remember: bool = True) -> None:
    token = new_token()
    now = datetime.now(timezone.utc)
    lifetime = timedelta(days=settings.session_days) if remember else timedelta(hours=settings.short_session_hours)
    # Housekeeping: drop this user's expired sessions.
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id, AuthSession.expires_at < now))
    db.add(AuthSession(user_id=user.id, token_hash=token_hash(token), expires_at=now + lifetime))
    db.commit()
    # Without "Remember me" the cookie has no max-age, so the browser drops it when it closes.
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", secure=settings.cookie_secure,
                        max_age=int(lifetime.total_seconds()) if remember else None, path="/")


def needs_verification(user: User) -> bool:
    return settings.email_verification == "required" and not user.email_verified and not user.is_demo


def user_out(user: User, biz: Business | None) -> dict:
    return {
        "user": {"id": user.id, "name": user.name, "email": user.email, "emailVerified": user.email_verified, "isDemo": user.is_demo,
                 "googleLinked": bool(user.google_sub), "needsVerification": needs_verification(user), "isAdmin": is_admin(user)},
        "business": None if not biz else {
            "id": biz.id, "name": biz.name, "category": biz.category, "currency": biz.currency, "channel": biz.channel,
            "businessType": biz.business_type, "onboarded": biz.onboarded, "demoLoaded": biz.demo_loaded, "agentStatus": biz.agent_status, "plan": biz.plan,
            "location": {"text": biz.location_text, "city": biz.location_city, "state": biz.location_state,
                         "country": biz.location_country, "verified": biz.location_verified} if biz.location_text else None,
            # Only a masked GSTIN travels with the session; the full value needs GET /api/business/profile.
            "gstinMasked": mask(biz.gstin), "gstinStatus": biz.gstin_status,
        },
        "verification": {"mode": settings.email_verification, "providerConfigured": settings.email_provider_configured},
    }


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _codes_today(db: Session, user: User, purpose: str) -> list[EmailVerification]:
    since = datetime.now(timezone.utc) - timedelta(days=1)
    return list(db.scalars(select(EmailVerification).where(EmailVerification.user_id == user.id, EmailVerification.purpose == purpose,
                                                           EmailVerification.created_at > since)))


def _code_limit(db: Session, user: User, purpose: str) -> str | None:
    """Why a new code can't be sent right now ("too_soon" or "daily_limit"), or None."""
    today = _codes_today(db, user, purpose)
    if len(today) >= CODES_PER_DAY:
        return "daily_limit"
    newest = max((_aware(c.created_at) for c in today), default=None)
    if newest and (datetime.now(timezone.utc) - newest).total_seconds() < CODE_RESEND_SECONDS:
        return "too_soon"
    return None


def _issue_code(db: Session, user: User, purpose: str) -> str | None:
    """Store a fresh 6-digit code and return it, or None if the resend or daily limit says not yet."""
    if _code_limit(db, user, purpose):
        return None
    now = datetime.now(timezone.utc)
    code = f"{secrets.randbelow(1_000_000):06d}"
    db.add(EmailVerification(user_id=user.id, code_hash=token_hash(code), purpose=purpose,
                             expires_at=now + timedelta(minutes=CODE_MINUTES[purpose])))
    db.commit()
    return code


def _use_code(db: Session, user: User | None, purpose: str, code: str, invalid_message: str) -> None:
    """Consume a matching code. Five wrong tries or expiry end it."""
    rec = None if user is None else db.scalar(
        select(EmailVerification).where(EmailVerification.user_id == user.id, EmailVerification.purpose == purpose,
                                        EmailVerification.consumed.is_(False)).order_by(EmailVerification.id.desc()))
    now = datetime.now(timezone.utc)
    if not rec:
        raise ApiError(400, "no_code", "Request a code first.") if purpose == "verify" else ApiError(400, "code_invalid", invalid_message, field="code")
    if sum(c.attempts for c in _codes_today(db, user, purpose)) >= WRONG_CODES_PER_DAY:
        if purpose == "verify":  # signed in already, so saying why reveals nothing
            raise ApiError(429, "too_many_codes", "Too many wrong codes today. Try again tomorrow, or sign in with Google.")
        # Password reset is unauthenticated: answer exactly like a wrong code, so the limit can't reveal accounts.
        raise ApiError(400, "code_invalid", invalid_message, field="code")
    expires = rec.expires_at if rec.expires_at.tzinfo else rec.expires_at.replace(tzinfo=timezone.utc)
    if expires < now or rec.attempts >= CODE_MAX_ATTEMPTS:
        raise ApiError(400, "code_expired", "This code has expired. Request a new one.", field="code")
    rec.attempts += 1
    if not secrets.compare_digest(rec.code_hash, token_hash(code)):
        db.commit()
        raise ApiError(400, "code_invalid", invalid_message, field="code")
    rec.consumed = True


# --------------------------------------------------------------------------- sign up and sign in

@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)):
    from .business import _apply_gstin, _commit  # business.py imports this module

    email = _check_email(body.email)
    _refuse_demo_email(email.canonical)
    if not body.name.strip():
        raise ApiError(422, "invalid_name", "Enter your full name.", field="name")
    if not body.business.strip():
        raise ApiError(422, "invalid_business", "Enter your business name.", field="business")
    _check_new_password(body.password, body.confirmPassword, name=body.name, email=email.email, business=body.business)
    ip = login_guard.client_ip(request)
    hour = timedelta(hours=1)
    if (login_guard.count_recent(db, SIGNUP_KEY, ip, hour) >= SIGNUPS_PER_HOUR
            or login_guard.count_recent(db, SIGNUP_TAKEN_KEY, ip, hour) >= SIGNUP_TAKEN_PER_HOUR):
        raise ApiError(429, "too_many_signups", "Too many sign-up attempts from this network. Try again in an hour.",
                       headers={"Retry-After": "3600"})
    login_guard.note(db, SIGNUP_KEY, ip)
    if db.scalar(select(User.id).where(User.email_canonical == email.canonical)):
        login_guard.note(db, SIGNUP_TAKEN_KEY, ip)
        db.commit()
        raise ApiError(409, "email_taken", "An account with this email address already exists. Sign in instead.", field="email")
    user = User(email=email.email, email_canonical=email.canonical, password_hash=hash_password(body.password), name=body.name.strip())
    db.add(user)
    try:
        db.flush()
    except IntegrityError:  # lost a race with a parallel registration
        db.rollback()
        raise ApiError(409, "email_taken", "An account with this email address already exists. Sign in instead.", field="email")
    biz = Business(owner_id=user.id, name=body.business.strip(), category=body.category,
                   location_text=(body.location or "").strip() or None, location_verified=False)
    db.add(biz)
    db.flush()
    if body.gstin and body.gstin.strip():
        _apply_gstin(db, biz, body.gstin)  # a rejected GSTIN rolls the whole registration back
    ensure_mandate(db, biz)
    _commit(db)
    log.info("user registered id=%s", user.id)
    # Prove the inbox is real and theirs: send the 6-digit code straight away.
    sent = False
    # Only when sign-up goes on to ask for it: a code nobody asks for is just confusing.
    if needs_verification(user) and settings.email_provider_configured:
        code = _issue_code(db, user, "verify")
        try:
            email_sender.send_verification_code(user.email, code)
            sent = True
        except email_sender.EmailSendFailed:
            log.warning("verification email failed for user id=%s", user.id)
    _start_session(db, response, user)
    return {**user_out(user, biz), "verificationSent": sent}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    email = _check_email(body.email)  # same rules as registration
    ip = login_guard.client_ip(request)
    login_guard.ensure_allowed(db, email.canonical, ip)
    user = db.scalar(select(User).where(User.email_canonical == email.canonical))
    # Verify against a dummy hash for unknown users so timing doesn't reveal which emails exist.
    ok = verify_password(body.password, user.password_hash if user else DUMMY_HASH)
    login_guard.record(db, email.canonical, ip, success=bool(user and ok))
    if not user or not ok:
        # One message for every failure: a hint shown only for Google-linked accounts would reveal they exist.
        hint = " If you signed up with Google, use Continue with Google." if settings.google_client_id else ""
        raise ApiError(401, "invalid_credentials", "Incorrect email or password." + hint)
    _start_session(db, response, user, body.remember)
    log.info("user login id=%s", user.id)
    return user_out(user, user.business)


@router.get("/google/config")
def google_config():
    return {"enabled": bool(settings.google_client_id), "clientId": settings.google_client_id or None}


def google_account(db: Session, credential: str) -> tuple[User, bool]:
    """The account for a Google sign-in, and whether it was just created. An existing account with the same email is linked."""
    claims = google_auth.verify_id_token(credential)
    email = validate_email(claims["email"])  # Google has verified it (google_auth checks email_verified)
    if not email.ok:
        raise ApiError(422, email.code, "This Google account's email address can't be used with EcomMind.")
    if email.canonical == validate_email(DEMO_EMAIL).canonical:
        raise ApiError(403, "demo_account", "The demo account can only be opened with Demo Login.")
    sub = str(claims["sub"])
    user = db.scalar(select(User).where(User.google_sub == sub)) or db.scalar(select(User).where(User.email_canonical == email.canonical))
    created = False
    if user:
        if user.is_demo:
            raise ApiError(403, "demo_account", "The demo account can only be opened with Demo Login.")
        if user.google_sub and user.google_sub != sub:
            raise ApiError(409, "google_account_mismatch", "This email address is linked to a different Google account.")
        if not user.google_sub and not user.email_verified:
            # Nobody ever proved they own this inbox, so whoever registered it (maybe not this person)
            # still knows its password. The Google sign-in is the proven owner: end that password and
            # every existing session before handing the account over.
            user.password_hash = hash_password(secrets.token_urlsafe(32))
            db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
            log.info("google sign-in took over unverified account id=%s; password and sessions reset", user.id)
        user.google_sub = sub
        user.email_verified = True
    else:
        name = (claims.get("name") or claims.get("given_name") or email.email.split("@")[0]).strip()[:120]
        user = User(email=email.email, email_canonical=email.canonical, password_hash=hash_password(secrets.token_urlsafe(32)),
                    name=name, email_verified=True, google_sub=sub)
        db.add(user)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise ApiError(409, "email_taken", "That account was just created. Try Continue with Google again.")
        first = name.split(" ")[0] or "My"
        biz = Business(owner_id=user.id, name=f"{first}'s Store"[:160])
        db.add(biz)
        db.flush()
        ensure_mandate(db, biz)
        created = True
    db.commit()
    log.info("google sign-in user id=%s created=%s", user.id, created)
    return user, created


@router.post("/google")
def google_sign_in(body: GoogleIn, response: Response, db: Session = Depends(get_db)):
    """Sign in, or sign up, with a Google account."""
    user, created = google_account(db, body.credential)
    _start_session(db, response, user, body.remember)
    biz = db.scalar(select(Business).where(Business.owner_id == user.id))
    return {**user_out(user, biz), "created": created}


@router.post("/demo")
def demo_login(request: Request, response: Response, db: Session = Depends(get_db)):
    """Open a private copy of the UrbanNest Living sample business.

    Every visitor gets their own copy, so nothing one visitor changes reaches another.
    Pressing Demo Login again in the same browser keeps the copy already open; copies
    are deleted DEMO_LIFETIME after they were made."""
    try:
        current = current_user(request, db)
    except ApiError:
        current = None
    if current is not None and current.is_demo:
        biz = db.scalar(select(Business).where(Business.owner_id == current.id))
        if biz is not None:
            refresh_demo_sales(db, biz)
            return user_out(current, biz)

    purge_expired_demos(db)
    ip = login_guard.client_ip(request)
    if login_guard.count_recent(db, DEMO_START_KEY, ip, timedelta(hours=1)) >= DEMO_STARTS_PER_HOUR:
        raise ApiError(429, "too_many_demos", "Too many demo workspaces were opened from this network. Try again in an hour.",
                       headers={"Retry-After": "3600"})
    login_guard.note(db, DEMO_START_KEY, ip)

    # The canonical key is not an email address, so no sign-in, sign-up or reset can ever reach this account.
    user = User(email=DEMO_EMAIL, email_canonical=f"demo:{secrets.token_hex(16)}", password_hash=hash_password(secrets.token_urlsafe(24)),
                name=DEMO_NAME, is_demo=True)
    db.add(user)
    db.flush()
    biz = Business(owner_id=user.id, name="UrbanNest Living", category="Home & Kitchen", channel="Amazon",
                   onboarded=True, location_text="Jaipur, Rajasthan, India", location_city="Jaipur",
                   location_state="Rajasthan", location_country="India")
    db.add(biz)
    db.flush()
    ensure_mandate(db, biz)
    db.commit()
    load_demo_business(db, biz, user, with_deals=True)
    # Session cookie only (no "remember me"): the copy itself is deleted within a day.
    _start_session(db, response, user, remember=False)
    return user_out(user, biz)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        sess = db.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash(token)))
        if sess:
            db.delete(sess)
            db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    return Response(status_code=204)


@router.get("/session")
def session(request: Request, db: Session = Depends(get_db)):
    """Like /me, but answers 200 with `authenticated: false` when signed out, so
    the app's start-up check doesn't log a 401 in the browser console."""
    try:
        user = current_user(request, db)
    except ApiError:
        return {"authenticated": False}
    biz = db.scalar(select(Business).where(Business.owner_id == user.id))
    return {"authenticated": True, **user_out(user, biz)}


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = db.scalar(select(Business).where(Business.owner_id == user.id))
    return user_out(user, biz)


# --------------------------------------------------------------------------- email verification (6-digit code)

@router.get("/verification")
def verification_status(user: User = Depends(current_user)):
    return {"mode": settings.email_verification, "providerConfigured": settings.email_provider_configured,
            "verified": user.email_verified}


@router.post("/verification/send")
def send_code(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if settings.email_verification == "off":
        raise ApiError(404, "verification_disabled", "Email verification is turned off on this server.")
    if user.email_verified:
        return {"sent": False, "alreadyVerified": True}
    if not settings.email_provider_configured:
        raise ApiError(503, "email_provider_not_configured",
                       "Email verification isn't available yet: no email provider is configured on this server, so no code was sent.")
    limit = _code_limit(db, user, "verify")
    if limit == "daily_limit":
        raise ApiError(429, "verification_rate_limited", "That's the most codes we can send today. Try again tomorrow, or sign in with Google.")
    code = _issue_code(db, user, "verify")
    if code is None:
        raise ApiError(429, "verification_rate_limited", "Wait a minute before requesting another code.")
    try:
        email_sender.send_verification_code(user.email, code)
    except email_sender.EmailSendFailed:
        raise ApiError(502, "email_send_failed", "We couldn't send the verification email. Try again later.")
    return {"sent": True, "expiresInSeconds": CODE_MINUTES["verify"] * 60}


@router.post("/verification/confirm")
def confirm_code(body: CodeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _use_code(db, user, "verify", body.code, "That code isn't correct.")
    user.email_verified = True
    db.commit()
    return {"verified": True}


# --------------------------------------------------------------------------- forgot password

FORGOT_MESSAGE = "If an EcomMind account uses that email address, we've sent it a 6-digit code. It expires in 15 minutes."


@router.post("/password/forgot")
def forgot_password(body: ForgotIn, request: Request, db: Session = Depends(get_db)):
    """Always gives the same answer, so it can't be used to find out which email addresses have accounts."""
    email = _check_email(body.email)
    if not settings.email_provider_configured:
        raise ApiError(503, "email_provider_not_configured",
                       "Password reset needs email, and no email provider is set up on this server yet.")
    ip = login_guard.client_ip(request)
    if login_guard.count_recent(db, FORGOT_KEY, ip, timedelta(hours=1)) >= FORGOTS_PER_HOUR:
        raise ApiError(429, "too_many_resets", "Too many password reset requests from this network. Try again in an hour.",
                       headers={"Retry-After": "3600"})
    login_guard.note(db, FORGOT_KEY, ip)
    db.commit()
    user = db.scalar(select(User).where(User.email_canonical == email.canonical))
    if user and not user.is_demo:
        code = _issue_code(db, user, "reset")
        if code:
            try:
                email_sender.send_password_reset_code(user.email, code)
            except email_sender.EmailSendFailed:
                log.warning("reset email failed for user id=%s", user.id)
    return {"ok": True, "message": FORGOT_MESSAGE}


@router.post("/password/reset")
def reset_password(body: ResetIn, request: Request, response: Response, db: Session = Depends(get_db)):
    email = _check_email(body.email)
    user = db.scalar(select(User).where(User.email_canonical == email.canonical))
    if user and user.is_demo:
        user = None
    _use_code(db, user, "reset", body.code, "That code isn't correct or has expired.")
    _check_new_password(body.password, body.confirmPassword, name=user.name, email=user.email,
                        business=(user.business.name if user.business else ""))
    user.password_hash = hash_password(body.password)
    user.email_verified = True  # the code proved they read this inbox
    # Sign out everywhere else: a reset is often because someone else got in.
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    login_guard.clear(db, user.email_canonical)
    db.commit()
    log.info("password reset user id=%s", user.id)
    _start_session(db, response, user, body.remember)
    return user_out(user, user.business)
