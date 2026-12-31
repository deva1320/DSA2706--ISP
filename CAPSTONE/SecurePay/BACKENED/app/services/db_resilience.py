import logging
import socket
import threading
import time
from dataclasses import dataclass
from typing import Callable, TypeVar

from flask import current_app, has_app_context
from sqlalchemy import text
from sqlalchemy.exc import (
    DataError,
    DisconnectionError,
    IntegrityError,
    InterfaceError,
    OperationalError,
    ProgrammingError,
    SQLAlchemyError,
    StatementError,
    TimeoutError as SQLAlchemyTimeoutError,
)

from app.extensions import db

T = TypeVar("T")
_FALLBACK_LOGGER = logging.getLogger(__name__)
_POOL_DISPOSE_LOCK = threading.Lock()
_LAST_POOL_DISPOSE_AT = 0.0
_POOL_DISPOSE_COOLDOWN_SECONDS = 0.5


@dataclass(frozen=True)
class DatabaseDiagnostic:
    """Sanitized PostgreSQL failure classification safe for logs and health details."""

    category: str
    safe_code: str
    is_transient: bool
    should_retry: bool
    exc_type: str
    orig_type: str | None
    diagnostic_message: str


class DatabaseUnavailableError(Exception):
    """Raised when PostgreSQL remains unreachable after bounded transient recovery."""

    def __init__(self, diagnostic: DatabaseDiagnostic) -> None:
        super().__init__(diagnostic.diagnostic_message)
        self.diagnostic = diagnostic
        self.code = "DATABASE_UNAVAILABLE"
        self.message = diagnostic.diagnostic_message
        self.status = 503


def _iter_exception_chain(exc: BaseException) -> list[BaseException]:
    chain: list[BaseException] = []
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen and len(chain) < 6:
        seen.add(id(cur))
        chain.append(cur)
        cur = getattr(cur, "orig", None) or cur.__cause__ or cur.__context__
    return chain


def classify_db_exception(exc: BaseException) -> DatabaseDiagnostic:
    """Classify a database exception without exposing URLs, passwords, or SQL params."""
    chain = _iter_exception_chain(exc)
    exc_type = type(exc).__name__
    orig = getattr(exc, "orig", None)
    orig_type = type(orig).__name__ if orig is not None else None

    sqlstate = None
    for item in chain:
        code = getattr(item, "pgcode", None) or getattr(item, "sqlstate", None)
        if isinstance(code, str) and code:
            sqlstate = code.upper()
            break

    lowered_messages = " ".join(str(item).lower() for item in chain if str(item))

    # 1. Permanent SQL / constraint errors (never retry).
    # Note: OperationalError/InterfaceError/DisconnectionError/TimeoutError inherit from
    # StatementError or DBAPIError in SQLAlchemy, so exclude connection/pool errors here.
    if isinstance(exc, (IntegrityError, DataError, ProgrammingError)) or (
        isinstance(exc, StatementError)
        and not isinstance(
            exc,
            (
                OperationalError,
                InterfaceError,
                DisconnectionError,
                SQLAlchemyTimeoutError,
            ),
        )
    ) or (sqlstate and sqlstate[:2] in {"22", "23", "42"} and sqlstate != "42501"):
        return DatabaseDiagnostic(
            category="database_query_failure",
            safe_code="DB_QUERY_FAILED",
            is_transient=False,
            should_retry=False,
            exc_type=exc_type,
            orig_type=orig_type,
            diagnostic_message="A database query or constraint validation failed.",
        )

    # 2. Authentication / missing database / privilege errors (never retry)
    if sqlstate in {"28000", "28P01", "3D000", "42501"} or any(
        token in lowered_messages
        for token in (
            "password authentication failed",
            "no pg_hba.conf",
            "authentication failed",
            "permission denied",
            "role ",
        )
    ):
        return DatabaseDiagnostic(
            category="authentication_failed",
            safe_code="DB_AUTH_FAILED",
            is_transient=False,
            should_retry=False,
            exc_type=exc_type,
            orig_type=orig_type,
            diagnostic_message="Database authentication or authorization check failed.",
        )

    # 3. TLS / SSL / Certificate errors (never weaken or retry)
    # Note: Neon serverless idle compute suspension drops sockets with
    # "SSL connection has been closed unexpectedly" or "unexpected eof while reading";
    # treat those as transient disconnects unless an actual certificate/handshake failure occurred.
    is_ssl_idle_drop = any(
        token in lowered_messages
        for token in (
            "ssl connection has been closed unexpectedly",
            "unexpected eof while reading",
            "eof detected",
        )
    )
    is_tls_cert_failure = any(
        token in lowered_messages
        for token in (
            "certificate verify failed",
            "x509",
            "sslmode",
            "handshake",
            "self signed",
            "tlsv1 alert",
        )
    )
    if (
        is_tls_cert_failure
        or ("ssl error" in lowered_messages and not is_ssl_idle_drop)
        or ("tls" in lowered_messages and not is_ssl_idle_drop)
    ):
        return DatabaseDiagnostic(
            category="tls_certificate_error",
            safe_code="DB_TLS_ERROR",
            is_transient=False,
            should_retry=False,
            exc_type=exc_type,
            orig_type=orig_type,
            diagnostic_message="Secure TLS verification with Neon PostgreSQL failed.",
        )

    # 4. Operating-system DNS resolution failure
    if any(isinstance(item, socket.gaierror) for item in chain) or any(
        token in lowered_messages
        for token in (
            "getaddrinfo",
            "11001",
            "11002",
            "name or service not known",
            "temporary failure in name resolution",
            "could not translate host name",
            "nodename nor servname",
            "dns query refused",
        )
    ):
        return DatabaseDiagnostic(
            category="dns_resolution_failed",
            safe_code="DNS_RESOLUTION_FAILED",
            is_transient=True,
            should_retry=True,
            exc_type=exc_type,
            orig_type=orig_type,
            diagnostic_message=(
                "The operating system DNS resolver could not resolve the database hostname. "
                "Check DNS settings or switch to a network that permits standard DNS resolution."
            ),
        )

    # 5. Connection timeout / SQLAlchemy pool checkout timeout
    if (
        isinstance(exc, SQLAlchemyTimeoutError)
        or any(isinstance(item, TimeoutError) for item in chain)
        or any(type(item).__name__ == "ConnectionTimeout" for item in chain)
        or any(token in lowered_messages for token in ("connection timeout expired", "timed out"))
    ):
        return DatabaseDiagnostic(
            category="connection_timeout",
            safe_code="DB_CONNECTION_TIMEOUT",
            is_transient=True,
            should_retry=False,
            exc_type=exc_type,
            orig_type=orig_type,
            diagnostic_message=(
                "Connection to PostgreSQL timed out. Port 5432 may be blocked by the current network or firewall."
            ),
        )

    # 6. Connection refused
    if any(isinstance(item, ConnectionRefusedError) for item in chain) or any(
        token in lowered_messages for token in ("connection refused", "econnrefused")
    ):
        return DatabaseDiagnostic(
            category="connection_refused",
            safe_code="DB_CONNECTION_REFUSED",
            is_transient=True,
            should_retry=True,
            exc_type=exc_type,
            orig_type=orig_type,
            diagnostic_message="PostgreSQL refused the connection attempt.",
        )

    # 7. Other transient disconnects / server unavailable (stale pool socket after Wi-Fi/hotspot switch, etc.)
    return DatabaseDiagnostic(
        category="database_unavailable",
        safe_code="DATABASE_UNAVAILABLE",
        is_transient=True,
        should_retry=True,
        exc_type=exc_type,
        orig_type=orig_type,
        diagnostic_message=(
            "PostgreSQL is temporarily unavailable. Check internet connectivity and retry."
        ),
    )


def reset_db_session_and_pool(*, dispose_pool: bool = False) -> None:
    """Roll back and clean up scoped session state, optionally disposing stale pooled sockets."""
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

    if dispose_pool and has_app_context() and hasattr(db, "engine"):
        global _LAST_POOL_DISPOSE_AT
        try:
            # Only dispose when db.session is real SQLAlchemy (not an isolated unit-test stub).
            if hasattr(db.session, "execute"):
                with _POOL_DISPOSE_LOCK:
                    now = time.monotonic()
                    if (now - _LAST_POOL_DISPOSE_AT) >= _POOL_DISPOSE_COOLDOWN_SECONDS:
                        db.engine.dispose()
                        _LAST_POOL_DISPOSE_AT = now
        except Exception:
            pass


def log_db_diagnostic(operation: str, diag: DatabaseDiagnostic, *, attempt: int = 1) -> None:
    """Log sanitized database connectivity diagnostics without secrets or URLs."""
    logger = current_app.logger if has_app_context() else _FALLBACK_LOGGER
    logger.warning(
        "Database connectivity issue: operation=%s attempt=%d category=%s safe_code=%s exc_type=%s orig_type=%s",
        operation,
        attempt,
        diag.category,
        diag.safe_code,
        diag.exc_type,
        diag.orig_type or "None",
    )


def run_with_db_retry(
    fn: Callable[[], T],
    *,
    operation: str = "db_operation",
    max_attempts: int = 2,
    base_delay_seconds: float = 0.12,
    retry_on_timeout: bool = False,
) -> T:
    """Execute a DB operation with bounded retries on transient connection/stale-pool errors."""
    attempts = max(1, int(max_attempts))
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except SQLAlchemyError as exc:
            diag = classify_db_exception(exc)
            should_retry_now = diag.should_retry or (
                retry_on_timeout and diag.category == "connection_timeout"
            )
            reset_db_session_and_pool(dispose_pool=diag.is_transient)
            log_db_diagnostic(operation, diag, attempt=attempt)
            if not should_retry_now or attempt >= attempts:
                raise
            time.sleep(base_delay_seconds * attempt)

    raise RuntimeError("Unreachable retry state")


def ensure_db_connection_ready(*, operation: str = "db_preflight") -> None:
    """Validate and refresh pooled PostgreSQL connection before a multi-step transaction."""
    if not hasattr(db.session, "execute"):
        return
    run_with_db_retry(
        lambda: db.session.execute(text("SELECT 1")),
        operation=operation,
        max_attempts=2,
    )

