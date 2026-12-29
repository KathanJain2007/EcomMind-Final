"""Runtime settings, read from environment variables (and backend/.env if present)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines; real environment variables win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BACKEND_DIR / ".env")


def _bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def _public_url() -> str:
    url = os.environ.get("PUBLIC_URL", "").strip()
    if not url and os.environ.get("VERCEL_PROJECT_PRODUCTION_URL"):  # set by Vercel, without https://
        url = "https://" + os.environ["VERCEL_PROJECT_PRODUCTION_URL"].strip()
    return (url or os.environ.get("FRONTEND_ORIGIN", "http://localhost:3000")).rstrip("/")


DEFAULT_SECRET = "dev-insecure-secret-change-me"

@dataclass
class Settings:
    secret_key: str = field(default_factory=lambda: os.environ.get("SECRET_KEY", DEFAULT_SECRET))
    database_url: str = field(default_factory=lambda: os.environ.get("DATABASE_URL", f"sqlite:///{BACKEND_DIR / 'ecommind.db'}"))
    frontend_origin: str = field(default_factory=lambda: os.environ.get("FRONTEND_ORIGIN", "http://localhost:3000"))
    # Vercel serves only HTTPS, so cookies are Secure there unless explicitly turned off.
    cookie_secure: bool = field(default_factory=lambda: _bool("COOKIE_SECURE", bool(os.environ.get("VERCEL"))))
    session_days: int = 14
    # Without "Remember me" the cookie ends with the browser and the server session after this long.
    short_session_hours: int = 12

    # OAuth client ID from Google Cloud Console (Web application). Empty = Google sign-in is off.
    google_client_id: str = field(default_factory=lambda: os.environ.get("GOOGLE_CLIENT_ID", "").strip())

    # The one account that may open the Users page (/admin). Empty = nobody can. See deps.is_admin.
    admin_email: str = field(default_factory=lambda: os.environ.get("ADMIN_EMAIL", "").strip())

    # Failed sign-ins allowed in the window before sign-in is locked: per email address from one IP, per IP across
    # addresses, and per address across all IPs (not applied on an IP the owner signed in from recently).
    # See services/login_guard.py.
    login_max_failures: int = 5
    login_max_failures_per_ip: int = 30
    login_max_failures_per_account: int = 50
    login_window_minutes: int = 15

    google_maps_api_key: str = field(default_factory=lambda: os.environ.get("GOOGLE_MAPS_API_KEY", "").strip())
    places_region_codes: list[str] = field(default_factory=lambda: [c.strip().lower() for c in os.environ.get("PLACES_REGION_CODES", "in").split(",") if c.strip()])
    places_timeout_seconds: float = 4.0
    location_verification_required: bool = field(default_factory=lambda: _bool("LOCATION_VERIFICATION_REQUIRED", False))

    email_verification: str = field(default_factory=lambda: os.environ.get("EMAIL_VERIFICATION", "optional").strip().lower())
    smtp_host: str = field(default_factory=lambda: os.environ.get("SMTP_HOST", "").strip())
    smtp_port: int = field(default_factory=lambda: int(os.environ.get("SMTP_PORT", "").strip() or 587))
    smtp_username: str = field(default_factory=lambda: os.environ.get("SMTP_USERNAME", "").strip())
    smtp_password: str = field(default_factory=lambda: os.environ.get("SMTP_PASSWORD", ""))
    smtp_from: str = field(default_factory=lambda: os.environ.get("SMTP_FROM", "").strip())
    smtp_starttls: bool = field(default_factory=lambda: _bool("SMTP_STARTTLS", True))

    # Vercel Cron sends "Authorization: Bearer <CRON_SECRET>". Without it the cron endpoint refuses every call.
    cron_secret: str = field(default_factory=lambda: os.environ.get("CRON_SECRET", "").strip())

    # Connecting sellers' stores. These are EcomMind's own app keys. Each seller's access is stored encrypted, per seller.
    # CONNECTION_KEYS: Fernet keys, newest first, separated by commas (see services/token_box.py).
    connection_keys: str = field(default_factory=lambda: os.environ.get("CONNECTION_KEYS", "").strip())
    # Where channels send people and events back to. Must match the address registered with each channel.
    public_url: str = field(default_factory=lambda: _public_url())
    # Channels every seller may connect. Leave one out until it has approved EcomMind: until then only ADMIN_EMAIL can
    # connect it, to test, and the site says "File import" for it.
    open_channels: tuple[str, ...] = field(default_factory=lambda: tuple(
        c.strip().lower() for c in os.environ.get("OPEN_CHANNELS", "").split(",") if c.strip()))
    shopify_client_id: str = field(default_factory=lambda: os.environ.get("SHOPIFY_CLIENT_ID", "").strip())
    shopify_client_secret: str = field(default_factory=lambda: os.environ.get("SHOPIFY_CLIENT_SECRET", "").strip())
    amazon_app_id: str = field(default_factory=lambda: os.environ.get("AMAZON_APP_ID", "").strip())
    amazon_client_id: str = field(default_factory=lambda: os.environ.get("AMAZON_CLIENT_ID", "").strip())
    amazon_client_secret: str = field(default_factory=lambda: os.environ.get("AMAZON_CLIENT_SECRET", "").strip())
    amazon_app_draft: bool = field(default_factory=lambda: _bool("AMAZON_APP_DRAFT", False))  # until Amazon lists the app
    flipkart_app_id: str = field(default_factory=lambda: os.environ.get("FLIPKART_APP_ID", "").strip())
    flipkart_app_secret: str = field(default_factory=lambda: os.environ.get("FLIPKART_APP_SECRET", "").strip())

    # Asking customers about risky cash orders on WhatsApp (services/whatsapp.py), from EcomMind's own number at Meta.
    # Until WHATSAPP_OPEN is yes only ADMIN_EMAIL can turn it on, to test. CONNECTION_KEYS encrypts the numbers.
    whatsapp_token: str = field(default_factory=lambda: os.environ.get("WHATSAPP_TOKEN", "").strip())
    whatsapp_phone_id: str = field(default_factory=lambda: os.environ.get("WHATSAPP_PHONE_ID", "").strip())
    whatsapp_app_secret: str = field(default_factory=lambda: os.environ.get("WHATSAPP_APP_SECRET", "").strip())
    whatsapp_verify_token: str = field(default_factory=lambda: os.environ.get("WHATSAPP_VERIFY_TOKEN", "").strip())
    whatsapp_open: bool = field(default_factory=lambda: _bool("WHATSAPP_OPEN", False))
    # Yes only after Shopify has approved EcomMind to read phone numbers (protected customer data, level 2).
    whatsapp_shopify_phones: bool = field(default_factory=lambda: _bool("WHATSAPP_SHOPIFY_PHONES", False))

    # Looking a seller's GSTIN up on GST records (integrations/gst_records.py). Empty = format checks only.
    gst_check_key: str = field(default_factory=lambda: os.environ.get("GST_CHECK_KEY", "").strip())

    # Booking couriers through each seller's own Shiprocket account (services/shipping.py). There are no keys of ours: until this
    # is yes only ADMIN_EMAIL can connect one, to test. CONNECTION_KEYS encrypts the sign-ins.
    courier_open: bool = field(default_factory=lambda: _bool("COURIER_OPEN", False))

    agent_timeout_seconds: float = field(default_factory=lambda: float(os.environ.get("AGENT_TIMEOUT_SECONDS", "10")))

    @property
    def email_provider_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_sender)

    @property
    def smtp_sender(self) -> str:
        """SMTP_FROM, or the login address when that's an email address, as it is with Gmail."""
        return self.smtp_from or (f"EcomMind <{self.smtp_username}>" if "@" in self.smtp_username else "")


settings = Settings()
