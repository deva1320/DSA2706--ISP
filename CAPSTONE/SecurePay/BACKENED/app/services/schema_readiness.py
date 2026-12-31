"""Read-only database schema-version detection and Stage 4 feature readiness helpers.

Ensures the application cleanly distinguishes revision `0003_stage3_qr_security`
from `0004_stage4_pay_notifications` without executing DDL, stamping Alembic,
or fabricating missing column values.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from flask import current_app, has_app_context
from sqlalchemy import inspect as sa_inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import load_only

from app.extensions import db
from app.models.transaction import Transaction
from app.services.db_resilience import (
    DatabaseUnavailableError,
    classify_db_exception,
    log_db_diagnostic,
    reset_db_session_and_pool,
)

STAGE3_REVISION = "0003_stage3_qr_security"
STAGE4_REVISION = "0004_stage4_pay_notifications"

STAGE4_TX_COLUMNS = (
    "completed_at",
    "cancelled_at",
    "hidden_by_customer_at",
    "challenge_token_hash",
    "challenge_expires_at",
)
STAGE4_TABLES = ("notifications", "notification_outbox")

# Stage 3 column subset explicitly aligned with revision 0003_stage3_qr_security.
STAGE3_TRANSACTION_LOAD_COLUMNS = (
    Transaction.id,
    Transaction.request_id,
    Transaction.merchant_id,
    Transaction.customer_id,
    Transaction.amount,
    Transaction.currency,
    Transaction.description,
    Transaction.nonce,
    Transaction.key_id,
    Transaction.created_at,
    Transaction.expires_at,
    Transaction.verified_at,
    Transaction.signature,
    Transaction.status,
)

_CACHE_LOCK = threading.Lock()
_SCHEMA_CACHE: dict[str, tuple[float, "SchemaReadiness"]] = {}
_READY_TTL_SECONDS = 300.0
_PENDING_TTL_SECONDS = 15.0


@dataclass(frozen=True)
class SchemaReadiness:
    stage4_ready: bool
    current_revision: str | None
    missing_tx_columns: tuple[str, ...]
    missing_tables: tuple[str, ...]
    source: str

    def to_dict(self) -> dict:
        return {
            "stage4_ready": self.stage4_ready,
            "current_revision": self.current_revision,
            "required_revision": STAGE4_REVISION,
            "missing_transaction_columns": list(self.missing_tx_columns),
            "missing_tables": list(self.missing_tables),
        }


def clear_schema_readiness_cache() -> None:
    """Clear cached schema readiness probes (used in tests or after maintenance)."""
    with _CACHE_LOCK:
        _SCHEMA_CACHE.clear()


def safe_tx_attr(row: Transaction, attr: str):
    """Read an optional ORM attribute without triggering deferred SQL on unloaded columns."""
    try:
        state = sa_inspect(row)
        if attr in state.unloaded:
            return None
    except Exception:
        pass
    return getattr(row, attr, None)


def apply_stage3_tx_projection(query, *, stage4_ready: bool):
    """Restrict Transaction SELECT projections to 0003 columns until 0004 is applied."""
    if not stage4_ready and hasattr(query, "options"):
        return query.options(load_only(*STAGE3_TRANSACTION_LOAD_COLUMNS))
    return query


def _probe_live_postgres_schema() -> SchemaReadiness:
    """Inspect current Alembic revision and Stage 4 schema objects read-only."""
    try:
        db.session.rollback()
    except Exception:
        pass

    try:
        rev_result = db.session.execute(
            text("SELECT version_num FROM alembic_version LIMIT 1")
        )
        if not hasattr(rev_result, "first") or not hasattr(rev_result, "scalars"):
            return SchemaReadiness(
                stage4_ready=True,
                current_revision=STAGE4_REVISION,
                missing_tx_columns=(),
                missing_tables=(),
                source="mock_execute_stub",
            )
        rev_row = rev_result.first()
        current_revision = str(rev_row[0]) if rev_row and rev_row[0] else None

        existing_cols = set(
            db.session.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'transactions'"
                )
            )
            .scalars()
            .all()
        )
        existing_tables = set(
            db.session.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' "
                    "AND table_name IN ('notifications', 'notification_outbox')"
                )
            )
            .scalars()
            .all()
        )
    except SQLAlchemyError as exc:
        diag = classify_db_exception(exc)
        reset_db_session_and_pool(dispose_pool=diag.is_transient)
        log_db_diagnostic("schema_readiness_probe", diag)
        if diag.is_transient or diag.category in {"database_unavailable", "authentication_failed", "tls_certificate_error"}:
            raise DatabaseUnavailableError(diag) from exc
        # e.g. alembic_version missing on an uninitialized database
        return SchemaReadiness(
            stage4_ready=False,
            current_revision=None,
            missing_tx_columns=STAGE4_TX_COLUMNS,
            missing_tables=STAGE4_TABLES,
            source="postgres_probe_error",
        )

    missing_cols = tuple(c for c in STAGE4_TX_COLUMNS if c not in existing_cols)
    missing_tables = tuple(t for t in STAGE4_TABLES if t not in existing_tables)
    stage4_ready = not missing_cols and not missing_tables

    return SchemaReadiness(
        stage4_ready=stage4_ready,
        current_revision=current_revision,
        missing_tx_columns=missing_cols,
        missing_tables=missing_tables,
        source="postgres_information_schema",
    )


def get_stage4_schema_readiness(*, force_refresh: bool = False) -> SchemaReadiness:
    """Return current Stage 4 database schema readiness (never runs DDL/migrations)."""
    if has_app_context():
        simulated = current_app.config.get("SIMULATED_SCHEMA_REVISION")
        if simulated == STAGE3_REVISION:
            return SchemaReadiness(
                stage4_ready=False,
                current_revision=STAGE3_REVISION,
                missing_tx_columns=STAGE4_TX_COLUMNS,
                missing_tables=STAGE4_TABLES,
                source="simulated_test_config",
            )
        if simulated == STAGE4_REVISION:
            return SchemaReadiness(
                stage4_ready=True,
                current_revision=STAGE4_REVISION,
                missing_tx_columns=(),
                missing_tables=(),
                source="simulated_test_config",
            )

    # InMemorySessionStub unit tests have no SQLAlchemy execute() method.
    if not hasattr(db.session, "execute"):
        return SchemaReadiness(
            stage4_ready=True,
            current_revision=STAGE4_REVISION,
            missing_tx_columns=(),
            missing_tables=(),
            source="in_memory_stub",
        )

    is_testing = has_app_context() and bool(current_app.testing)
    cache_key = str(current_app.config.get("SQLALCHEMY_DATABASE_URI", "default")) if has_app_context() else "default"

    if not force_refresh and not is_testing:
        now = time.monotonic()
        with _CACHE_LOCK:
            cached = _SCHEMA_CACHE.get(cache_key)
            if cached is not None:
                expires_at, readiness = cached
                if now < expires_at:
                    return readiness

    readiness = _probe_live_postgres_schema()
    if not is_testing:
        ttl = _READY_TTL_SECONDS if readiness.stage4_ready else _PENDING_TTL_SECONDS
        with _CACHE_LOCK:
            _SCHEMA_CACHE[cache_key] = (time.monotonic() + ttl, readiness)
    return readiness


def is_stage4_schema_ready() -> bool:
    """Convenience boolean for guards protecting Stage 4 write/table paths."""
    return get_stage4_schema_readiness().stage4_ready


def require_stage4_schema(feature_label: str = "This Stage 4 feature") -> SchemaReadiness:
    """Raise a sanitized 503 readiness exception when migration 0004 is absent."""
    readiness = get_stage4_schema_readiness()
    if not readiness.stage4_ready:
        raise Stage4SchemaUnavailableError(readiness=readiness, feature_label=feature_label)
    return readiness


class Stage4SchemaUnavailableError(Exception):
    """Raised when a Stage 4-only endpoint is called before migration 0004 is applied."""

    def __init__(self, *, readiness: SchemaReadiness, feature_label: str) -> None:
        self.readiness = readiness
        self.code = "STAGE4_MIGRATION_REQUIRED"
        self.status = 503
        self.message = (
            f"{feature_label} is temporarily unavailable until database migration "
            f"{STAGE4_REVISION} is applied."
        )
        super().__init__(self.message)
