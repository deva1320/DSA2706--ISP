import logging
import os
import threading

from flask import Flask, current_app, request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from app.cli import register_cli_commands
from app.extensions import cors, db, migrate
from app.routes import (
    admin_bp,
    auth_bp,
    customer_bp,
    health_bp,
    merchant_bp,
    notifications_bp,
)
from app.security.csrf import init_csrf_protection
from app.services.db_resilience import (
    DatabaseUnavailableError,
    classify_db_exception,
    log_db_diagnostic,
    reset_db_session_and_pool,
)
from app.services.google_oidc import warm_jwks_async
from app.services.schema_readiness import (
    Stage4SchemaUnavailableError,
    get_stage4_schema_readiness,
)
from app.utils.responses import error_response
from config import get_config


def create_app(config_name: str | None = None) -> Flask:
    """Application factory for SecurePay Flask backend."""
    app = Flask(__name__)
    cfg = get_config(config_name)
    app.config.from_object(cfg)

    db.init_app(app)
    # Import models so Alembic / Flask-Migrate detects all metadata tables.
    from app import models  # noqa: F401

    migrate.init_app(app, db)
    cors.init_app(
        app,
        resources={
            r"/api/*": {
                "origins": [app.config["FRONTEND_ORIGIN"]],
                "supports_credentials": True,
                "allow_headers": ["Content-Type", "X-CSRF-Token"],
                "methods": ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                "max_age": 3600,
            }
        },
    )

    init_csrf_protection(app)
    register_cli_commands(app)

    if not app.testing:
        warm_jwks_async()
        warm_db_pool_async(app)

    app.register_blueprint(health_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(customer_bp)
    app.register_blueprint(merchant_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(notifications_bp)

    @app.after_request
    def _apply_security_headers(response):
        """Attach baseline defensive HTTP security headers to backend responses."""
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.teardown_request
    def _cleanup_request_session(exception=None):
        """Ensure failed/aborted transactions are rolled back and scoped sessions removed."""
        if exception is not None:
            try:
                db.session.rollback()
            except Exception:
                pass
        remove_fn = getattr(db.session, "remove", None)
        if callable(remove_fn):
            try:
                remove_fn()
            except Exception:
                pass

    _register_error_handlers(app)
    _configure_logging(app)

    if not app.debug:
        # Trust only the single Render reverse-proxy hop; ignore upstream spoofed hops and prefixes.
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=1,
            x_proto=1,
            x_host=1,
            x_prefix=0,
        )

    return app


def warm_db_pool_async(app: Flask) -> None:
    """Warm Neon PostgreSQL connection pool and schema readiness cache on cold start."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return

    def _worker() -> None:
        with app.app_context():
            try:
                db.session.execute(text("SELECT 1"))
                get_stage4_schema_readiness()
            except Exception:
                try:
                    db.session.rollback()
                except Exception:
                    pass
            finally:
                remove_fn = getattr(db.session, "remove", None)
                if callable(remove_fn):
                    try:
                        remove_fn()
                    except Exception:
                        pass

    thread = threading.Thread(target=_worker, name="db-pool-prewarm", daemon=True)
    thread.start()


def _configure_logging(app: Flask) -> None:
    """Route Flask application logs through Gunicorn handlers when running under Gunicorn."""
    gunicorn_logger = logging.getLogger("gunicorn.error")
    if gunicorn_logger.handlers:
        app.logger.handlers = list(gunicorn_logger.handlers)
        app.logger.setLevel(gunicorn_logger.level or logging.INFO)
    elif not app.testing and not app.debug:
        if not app.logger.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(
                logging.Formatter("[%(asctime)s] %(levelname)s in %(module)s: %(message)s")
            )
            app.logger.addHandler(handler)
        if app.logger.level == logging.NOTSET:
            app.logger.setLevel(logging.INFO)


def _register_error_handlers(app: Flask) -> None:
    """Return consistent JSON error envelopes for HTTP and server errors."""

    @app.errorhandler(HTTPException)
    def handle_http_exception(exc: HTTPException):
        return error_response(
            code=exc.name.upper().replace(" ", "_"),
            message=exc.description or "Request error.",
            status=exc.code or 400,
        )

    @app.errorhandler(DatabaseUnavailableError)
    def handle_database_unavailable(exc: DatabaseUnavailableError):
        diag = exc.diagnostic
        return error_response(
            code="DATABASE_UNAVAILABLE",
            message=diag.diagnostic_message,
            status=503,
            details={
                "database": "disconnected",
                "reason": diag.category,
                "diagnostic_message": diag.diagnostic_message,
            },
        )

    @app.errorhandler(Stage4SchemaUnavailableError)
    def handle_stage4_schema_unavailable(exc: Stage4SchemaUnavailableError):
        return error_response(
            code=exc.code,
            message=exc.message,
            status=exc.status,
            details=exc.readiness.to_dict(),
        )

    @app.errorhandler(SQLAlchemyError)
    def handle_sqlalchemy_exception(exc: SQLAlchemyError):
        diag = classify_db_exception(exc)
        reset_db_session_and_pool(dispose_pool=diag.is_transient)
        log_db_diagnostic("request_handler", diag)
        return error_response(
            code="DATABASE_UNAVAILABLE" if diag.is_transient else "DATABASE_ERROR",
            message=diag.diagnostic_message,
            status=503 if diag.is_transient else 500,
            details={
                "database": "disconnected" if diag.is_transient else "error",
                "reason": diag.category,
                "diagnostic_message": diag.diagnostic_message,
            },
        )

    @app.errorhandler(Exception)
    def handle_unexpected_exception(_exc: Exception):
        try:
            db.session.rollback()
        except Exception:
            pass
        try:
            current_app.logger.error(
                "Unhandled exception on %s: exc_type=%s",
                request.path,
                type(_exc).__name__,
            )
        except Exception:
            pass
        return error_response(
            code="INTERNAL_SERVER_ERROR",
            message="An unexpected internal error occurred.",
            status=500,
        )

