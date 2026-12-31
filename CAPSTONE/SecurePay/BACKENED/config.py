import json
import os
import secrets
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"

# Load environment variables strictly from BACKENED/.env when present.
if ENV_PATH.exists():
    load_dotenv(ENV_PATH, override=False)

OAUTH_PLACEHOLDERS = {
    "",
    "your-google-oauth-client-id",
    "your-google-oauth-client-secret",
}


def normalize_postgres_url(raw_url: str | None) -> str:
    """Validate and normalize a PostgreSQL URL for SQLAlchemy + Psycopg 3.

    Rejects missing URLs and non-PostgreSQL backends (including SQLite) to ensure
    the application never silently falls back to a local file database.
    """
    if not raw_url or not raw_url.strip():
        raise RuntimeError(
            "DATABASE_URL is not set. Configure Neon PostgreSQL in BACKENED/.env."
        )

    url = raw_url.strip()
    if url.startswith("sqlite"):
        raise RuntimeError(
            "SQLite is not permitted. Configure a Neon PostgreSQL DATABASE_URL."
        )

    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    elif not url.startswith("postgresql+psycopg://"):
        raise RuntimeError(
            "Unsupported DATABASE_URL scheme. Expected postgresql+psycopg:// or postgresql://."
        )

    parsed = urlparse(url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    if "sslmode" not in query:
        query["sslmode"] = ["require"]

    normalized_query = urlencode(query, doseq=True)
    return urlunparse(parsed._replace(query=normalized_query))


def _bool_env(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _parse_provisioned_accounts() -> dict[str, str]:
    """Parse optional server-side email->role allowlist from GOOGLE_PROVISIONED_ACCOUNTS."""
    raw = os.environ.get("GOOGLE_PROVISIONED_ACCOUNTS", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("GOOGLE_PROVISIONED_ACCOUNTS must be valid JSON.") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("GOOGLE_PROVISIONED_ACCOUNTS must be a JSON object.")
    normalized: dict[str, str] = {}
    for email, role in parsed.items():
        if isinstance(email, str) and isinstance(role, str):
            normalized[email.strip().lower()] = role.strip().lower()
    return normalized


def _parse_supported_currencies() -> tuple[str, ...]:
    raw = os.environ.get("QR_SUPPORTED_CURRENCIES", "INR").strip()
    items = [c.strip().upper() for c in raw.split(",") if len(c.strip()) == 3]
    return tuple(items) if items else ("INR",)


def load_p256_private_key_from_pem(pem_text: str):
    """Load and validate an ECDSA NIST P-256 (SECP256R1) private key from PEM."""
    try:
        key = serialization.load_pem_private_key(
            pem_text.encode("utf-8"),
            password=None,
        )
    except Exception as exc:
        raise RuntimeError("Invalid QR signing private key PEM.") from exc

    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(
        key.curve, ec.SECP256R1
    ):
        raise RuntimeError(
            "QR signing key must be an ECDSA private key on curve NIST P-256 (secp256r1)."
        )
    return key


def load_p256_public_key_from_pem(pem_text: str):
    """Load and validate an ECDSA NIST P-256 public key from PEM."""
    try:
        key = serialization.load_pem_public_key(pem_text.encode("utf-8"))
    except Exception as exc:
        raise RuntimeError("Invalid QR verification public key PEM.") from exc

    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(
        key.curve, ec.SECP256R1
    ):
        raise RuntimeError(
            "QR verification key must be an ECDSA public key on curve NIST P-256."
        )
    return key


def resolve_qr_signing_keys(
    *,
    key_id: str,
    private_pem_env: str,
    key_path_env: str,
    legacy_public_keys_json: str = "",
    require_configured: bool = False,
) -> dict:
    """Validate and load server-side ECDSA P-256 signing & verification keys."""
    clean_key_id = (key_id or "").strip()
    if not clean_key_id:
        if require_configured:
            raise RuntimeError("QR_SIGNING_KEY_ID must be non-empty.")
        return {
            "ready": False,
            "key_id": "",
            "private_key": None,
            "public_keys": {},
            "error": "QR signing key ID is not configured.",
        }

    public_keys: dict[str, object] = {}
    if legacy_public_keys_json:
        try:
            parsed_legacy = json.loads(legacy_public_keys_json)
        except json.JSONDecodeError as exc:
            raise RuntimeError("QR_LEGACY_PUBLIC_KEYS_JSON must be valid JSON.") from exc
        if not isinstance(parsed_legacy, dict):
            raise RuntimeError("QR_LEGACY_PUBLIC_KEYS_JSON must be a JSON object.")
        for kid, pub_pem in parsed_legacy.items():
            if isinstance(kid, str) and isinstance(pub_pem, str) and kid.strip():
                public_keys[kid.strip()] = load_p256_public_key_from_pem(
                    pub_pem.replace("\\n", "\n")
                )

    raw_pem = ""
    try:
        if private_pem_env:
            raw_pem = private_pem_env.replace("\\n", "\n").strip()
        elif key_path_env:
            candidate = Path(key_path_env)
            if not candidate.is_absolute():
                candidate = BASE_DIR / candidate
            if not candidate.exists():
                raise RuntimeError("Configured QR signing key file could not be found.")
            raw_pem = candidate.read_text(encoding="utf-8").strip()

        if not raw_pem:
            raise RuntimeError(
                "QR ECDSA signing key is not configured on the server."
            )

        private_key = load_p256_private_key_from_pem(raw_pem)
    except RuntimeError as exc:
        if require_configured:
            raise
        return {
            "ready": False,
            "key_id": clean_key_id,
            "private_key": None,
            "public_keys": public_keys,
            "error": str(exc),
        }

    public_keys[clean_key_id] = private_key.public_key()
    return {
        "ready": True,
        "key_id": clean_key_id,
        "private_key": private_key,
        "public_keys": public_keys,
        "error": None,
    }


def validate_google_oauth_config(config_like, require_https: bool = False) -> None:
    """Validate Google OAuth settings without revealing secret values."""
    getter = (
        config_like.get
        if isinstance(config_like, dict)
        else lambda k, d=None: getattr(config_like, k, d)
    )
    client_id = (getter("GOOGLE_CLIENT_ID") or "").strip()
    client_secret = (getter("GOOGLE_CLIENT_SECRET") or "").strip()
    redirect_uri = (getter("GOOGLE_REDIRECT_URI") or "").strip()

    if client_id in OAUTH_PLACEHOLDERS or client_secret in OAUTH_PLACEHOLDERS:
        raise RuntimeError(
            "Google OAuth credentials are not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET."
        )
    if not redirect_uri:
        raise RuntimeError("GOOGLE_REDIRECT_URI must be configured.")

    parsed_redirect = urlparse(redirect_uri)
    if parsed_redirect.scheme not in {"http", "https"} or not parsed_redirect.netloc:
        raise RuntimeError("GOOGLE_REDIRECT_URI must be a valid HTTP(S) URL.")

    if require_https and parsed_redirect.scheme != "https":
        raise RuntimeError("GOOGLE_REDIRECT_URI must use HTTPS in production.")


class BaseConfig:
    """Shared Flask configuration."""

    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
        "pool_recycle": 240,
        "pool_size": 5,
        "max_overflow": 10,
        "pool_timeout": 10,
        "pool_use_lifo": True,
    }
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_NAME = "securepay_session"
    SESSION_COOKIE_PATH = "/"
    FRONTEND_ORIGIN = os.environ.get("FRONTEND_ORIGIN", "http://localhost:5173").rstrip("/")
    BACKEND_BASE_URL = os.environ.get("BACKEND_BASE_URL", "http://localhost:5000").rstrip("/")
    GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    GOOGLE_REDIRECT_URI = os.environ.get(
        "GOOGLE_REDIRECT_URI",
        f"{os.environ.get('BACKEND_BASE_URL', 'http://localhost:5000').rstrip('/')}/api/auth/google/callback",
    ).strip()
    GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
    GOOGLE_DISCOVERY_URL = "https://accounts.google.com/.well-known/openid-configuration"
    QR_SIGNING_KEY_ID = os.environ.get("QR_SIGNING_KEY_ID", "sp-ecdsa-p256-v1").strip() or "sp-ecdsa-p256-v1"
    QR_SUPPORTED_CURRENCIES = _parse_supported_currencies()
    QR_MAX_AMOUNT_MINOR = 10_000_000  # ₹100,000.00 simulated cap
    QR_MIN_EXPIRY_MINUTES = 1
    QR_MAX_EXPIRY_MINUTES = 30
    MAX_CONTENT_LENGTH = 64 * 1024  # 64 KB cap on JSON request payloads
    JSON_SORT_KEYS = False

    def __init__(self) -> None:
        self.GOOGLE_PROVISIONED_ACCOUNTS = _parse_provisioned_accounts()


class DevelopmentConfig(BaseConfig):
    """Local development configuration backed by Neon PostgreSQL."""

    DEBUG = True
    TESTING = False
    SESSION_COOKIE_SECURE = _bool_env("SESSION_COOKIE_SECURE", False)
    SESSION_COOKIE_SAMESITE = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")

    def __init__(self) -> None:
        super().__init__()
        self.SQLALCHEMY_ENGINE_OPTIONS = {
            **BaseConfig.SQLALCHEMY_ENGINE_OPTIONS,
            "connect_args": {
                "connect_timeout": 6,
                "keepalives": 1,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
            },
        }
        self.SQLALCHEMY_DATABASE_URI = normalize_postgres_url(
            os.environ.get("DATABASE_URL")
        )
        secret = os.environ.get("SECRET_KEY", "").strip()
        if not secret or secret == "replace_with_a_secure_random_secret":
            secret = secrets.token_hex(32)
        self.SECRET_KEY = secret
        self.QR_KEY_REGISTRY = resolve_qr_signing_keys(
            key_id=self.QR_SIGNING_KEY_ID,
            private_pem_env=os.environ.get("QR_SIGNING_PRIVATE_KEY_PEM", ""),
            key_path_env=os.environ.get("QR_SIGNING_KEY_PATH", ""),
            legacy_public_keys_json=os.environ.get("QR_LEGACY_PUBLIC_KEYS_JSON", ""),
            require_configured=False,
        )


class ProductionConfig(BaseConfig):
    """Production configuration with strict secret, HTTPS, OAuth, and QR key validation."""

    DEBUG = False
    TESTING = False
    SESSION_COOKIE_SECURE = _bool_env("SESSION_COOKIE_SECURE", True)
    SESSION_COOKIE_SAMESITE = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")

    def __init__(self) -> None:
        super().__init__()
        self.SQLALCHEMY_ENGINE_OPTIONS = {
            **BaseConfig.SQLALCHEMY_ENGINE_OPTIONS,
            "connect_args": {
                "connect_timeout": 6,
                "keepalives": 1,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
            },
        }
        self.SQLALCHEMY_DATABASE_URI = normalize_postgres_url(
            os.environ.get("DATABASE_URL")
        )
        secret = os.environ.get("SECRET_KEY", "").strip()
        if not secret or secret == "replace_with_a_secure_random_secret":
            raise RuntimeError(
                "SECRET_KEY must be set to a strong random value in production."
            )
        self.SECRET_KEY = secret
        if urlparse(self.FRONTEND_ORIGIN).scheme != "https":
            raise RuntimeError("FRONTEND_ORIGIN must use HTTPS in production.")
        validate_google_oauth_config(self, require_https=True)
        self.QR_KEY_REGISTRY = resolve_qr_signing_keys(
            key_id=self.QR_SIGNING_KEY_ID,
            private_pem_env=os.environ.get("QR_SIGNING_PRIVATE_KEY_PEM", ""),
            key_path_env=os.environ.get("QR_SIGNING_KEY_PATH", ""),
            legacy_public_keys_json=os.environ.get("QR_LEGACY_PUBLIC_KEYS_JSON", ""),
            require_configured=True,
        )


class TestingConfig(BaseConfig):
    """Pytest configuration. Uses TEST_DATABASE_URL when running Neon integration tests."""

    DEBUG = False
    TESTING = True
    SESSION_COOKIE_SECURE = False
    SESSION_COOKIE_SAMESITE = "Lax"
    SECRET_KEY = "pytest-ephemeral-secret-key"
    GOOGLE_CLIENT_ID = "test-google-client-id.apps.googleusercontent.com"
    GOOGLE_CLIENT_SECRET = "test-google-client-secret"
    GOOGLE_REDIRECT_URI = "http://localhost:5000/api/auth/google/callback"

    def __init__(self) -> None:
        super().__init__()
        test_db_url = os.environ.get("TEST_DATABASE_URL")
        if test_db_url:
            self.SQLALCHEMY_DATABASE_URI = normalize_postgres_url(test_db_url)
        else:
            self.SQLALCHEMY_DATABASE_URI = (
                "postgresql+psycopg://unit_test:unit_test@localhost:5432/securepay_test?sslmode=require"
            )
        self.QR_KEY_REGISTRY = {
            "ready": False,
            "key_id": self.QR_SIGNING_KEY_ID,
            "private_key": None,
            "public_keys": {},
            "error": "Test QR key not initialized.",
        }


CONFIG_MAP = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
}


def get_config(config_name: str | None = None) -> BaseConfig:
    """Resolve and instantiate the configuration object for the given environment."""
    env = (config_name or os.environ.get("FLASK_ENV") or "development").strip().lower()
    cfg_cls = CONFIG_MAP.get(env)
    if cfg_cls is None:
        raise RuntimeError(f"Unknown configuration environment: {env}")
    return cfg_cls()
