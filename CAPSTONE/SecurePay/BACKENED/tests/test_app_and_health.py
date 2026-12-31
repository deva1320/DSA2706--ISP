import importlib
import logging
import sys

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from flask import Flask, request
from sqlalchemy.exc import OperationalError
from werkzeug.middleware.proxy_fix import ProxyFix

from app import create_app
from app.extensions import db
from config import ProductionConfig, normalize_postgres_url, validate_google_oauth_config


def test_app_startup_rejects_missing_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("FLASK_ENV", "development")

    with pytest.raises(RuntimeError, match="DATABASE_URL is not set"):
        create_app("development")


def test_app_startup_rejects_sqlite_url(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///local.db")

    with pytest.raises(RuntimeError, match="SQLite is not permitted"):
        create_app("development")


def test_normalize_postgres_url_enforces_psycopg_and_ssl():
    normalized = normalize_postgres_url(
        "postgresql://user:pass@ep-demo.neon.tech/securepay"
    )
    assert normalized.startswith("postgresql+psycopg://")
    assert "sslmode=require" in normalized


def test_validate_google_oauth_config_rejects_placeholders():
    with pytest.raises(RuntimeError, match="Google OAuth credentials"):
        validate_google_oauth_config(
            {
                "GOOGLE_CLIENT_ID": "your-google-oauth-client-id",
                "GOOGLE_CLIENT_SECRET": "your-google-oauth-client-secret",
                "GOOGLE_REDIRECT_URI": "http://localhost:5000/api/auth/google/callback",
            }
        )


def test_app_startup_succeeds_with_postgres_url(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://user:pass@ep-demo.neon.tech/securepay?sslmode=require",
    )
    app = create_app("development")
    assert app is not None
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    engine_opts = app.config["SQLALCHEMY_ENGINE_OPTIONS"]
    assert engine_opts["pool_pre_ping"] is True
    assert engine_opts["pool_use_lifo"] is True
    assert engine_opts["pool_recycle"] == 240
    assert engine_opts["pool_timeout"] == 10
    assert engine_opts["connect_args"]["connect_timeout"] == 6
    assert engine_opts["connect_args"]["keepalives"] == 1


def test_health_endpoint_returns_healthy_when_database_responds(monkeypatch):
    app = create_app("testing")

    class HealthySession:
        def execute(self, _stmt):
            return 1

        def rollback(self):
            return None

        def remove(self):
            return None

    with app.app_context():
        monkeypatch.setattr(db, "session", HealthySession())
        client = app.test_client()
        response = client.get("/api/health")

    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    assert body["data"]["status"] == "healthy"
    assert body["data"]["database"] == "connected"


def test_health_endpoint_returns_503_when_database_unavailable(monkeypatch):
    app = create_app("testing")

    class BrokenSession:
        def __init__(self):
            self.rolled_back = False

        def execute(self, _stmt):
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

        def rollback(self):
            self.rolled_back = True

        def remove(self):
            return None

    broken = BrokenSession()
    with app.app_context():
        monkeypatch.setattr(db, "session", broken)
        client = app.test_client()
        response = client.get("/api/health")

    assert response.status_code == 503
    assert broken.rolled_back is True
    body = response.get_json()
    assert body["success"] is False
    assert body["error"]["code"] == "DATABASE_UNAVAILABLE"


def test_proxy_fix_disabled_in_development_ignores_client_forwarded_headers(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://user:pass@ep-demo.neon.tech/securepay?sslmode=require",
    )
    app = create_app("development")
    assert not isinstance(app.wsgi_app, ProxyFix)

    @app.get("/api/test-proxy-dev")
    def _inspect_dev():
        return {"scheme": request.scheme, "remote_addr": request.remote_addr}

    res = app.test_client().get(
        "/api/test-proxy-dev",
        headers={
            "X-Forwarded-Proto": "https",
            "X-Forwarded-For": "203.0.113.99",
        },
        environ_base={"REMOTE_ADDR": "127.0.0.1"},
    )
    assert res.status_code == 200
    assert res.get_json() == {"scheme": "http", "remote_addr": "127.0.0.1"}


def test_proxy_fix_configured_single_hop_and_https_detection():
    app = create_app("testing")
    assert isinstance(app.wsgi_app, ProxyFix)
    assert app.wsgi_app.x_for == 1
    assert app.wsgi_app.x_proto == 1
    assert app.wsgi_app.x_host == 1
    assert app.wsgi_app.x_prefix == 0

    @app.get("/api/test-proxy-headers")
    def _inspect_proxied():
        return {
            "scheme": request.scheme,
            "is_secure": request.is_secure,
            "remote_addr": request.remote_addr,
            "host": request.host,
            "script_root": request.script_root,
        }

    res = app.test_client().get(
        "/api/test-proxy-headers",
        headers={
            "X-Forwarded-Proto": "http, https",
            "X-Forwarded-For": "10.0.0.1, 198.51.100.42",
            "X-Forwarded-Host": "spoofed.example, securepay-api.onrender.com",
            "X-Forwarded-Prefix": "/injected",
        },
        environ_base={"REMOTE_ADDR": "10.20.30.40"},
    )
    assert res.status_code == 200
    assert res.get_json() == {
        "scheme": "https",
        "is_secure": True,
        "remote_addr": "198.51.100.42",
        "host": "securepay-api.onrender.com",
        "script_root": "",
    }


def test_health_endpoint_compatible_behind_forwarded_https_proxy(monkeypatch):
    app = create_app("testing")

    class HealthySession:
        def execute(self, _stmt):
            return 1

        def rollback(self):
            return None

        def remove(self):
            return None

    with app.app_context():
        monkeypatch.setattr(db, "session", HealthySession())
        response = app.test_client().get(
            "/api/health",
            headers={
                "X-Forwarded-Proto": "https",
                "X-Forwarded-For": "198.51.100.42",
                "X-Forwarded-Host": "securepay-api.onrender.com",
            },
        )

    assert response.status_code == 200
    assert response.get_json()["data"]["status"] == "healthy"


def test_production_startup_configures_proxy_fix_and_gunicorn_logging(monkeypatch):
    private_pem = (
        ec.generate_private_key(ec.SECP256R1())
        .private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        .decode("utf-8")
        .replace("\n", "\\n")
    )
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://user:pass@ep-demo.neon.tech/securepay?sslmode=require",
    )
    monkeypatch.setenv("SECRET_KEY", "x" * 48)
    monkeypatch.setattr(
        ProductionConfig, "FRONTEND_ORIGIN", "https://securepay-app.vercel.app"
    )
    monkeypatch.setattr(
        ProductionConfig, "BACKEND_BASE_URL", "https://securepay-api.onrender.com"
    )
    monkeypatch.setattr(
        ProductionConfig,
        "GOOGLE_CLIENT_ID",
        "prod-client-id.apps.googleusercontent.com",
    )
    monkeypatch.setattr(
        ProductionConfig, "GOOGLE_CLIENT_SECRET", "prod-client-secret-value"
    )
    monkeypatch.setattr(
        ProductionConfig,
        "GOOGLE_REDIRECT_URI",
        "https://securepay-api.onrender.com/api/auth/google/callback",
    )
    monkeypatch.setenv("QR_SIGNING_PRIVATE_KEY_PEM", private_pem)
    monkeypatch.delenv("QR_SIGNING_KEY_PATH", raising=False)

    monkeypatch.setattr("app.warm_jwks_async", lambda: None)

    gunicorn_logger = logging.getLogger("gunicorn.error")
    original_handlers = list(gunicorn_logger.handlers)
    original_level = gunicorn_logger.level
    dummy_handler = logging.StreamHandler()
    gunicorn_logger.handlers = [dummy_handler]
    gunicorn_logger.setLevel(logging.INFO)
    try:
        app = create_app("production")
    finally:
        gunicorn_logger.handlers = original_handlers
        gunicorn_logger.setLevel(original_level)

    assert app.debug is False
    assert app.testing is False
    assert isinstance(app.wsgi_app, ProxyFix)
    assert app.wsgi_app.x_for == 1
    assert app.wsgi_app.x_proto == 1
    assert app.wsgi_app.x_host == 1
    assert app.wsgi_app.x_prefix == 0
    assert dummy_handler in app.logger.handlers


def test_run_module_exports_flask_app_for_gunicorn(monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "testing")
    sys.modules.pop("run", None)
    try:
        run_mod = importlib.import_module("run")
        assert isinstance(run_mod.app, Flask)
        assert isinstance(run_mod.app.wsgi_app, ProxyFix)
    finally:
        sys.modules.pop("run", None)
