from flask import Blueprint
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.services.db_resilience import classify_db_exception, run_with_db_retry
from app.services.schema_readiness import get_stage4_schema_readiness
from app.utils.responses import error_response, success_response

health_bp = Blueprint("health", __name__, url_prefix="/api")


@health_bp.get("/health")
def health_check():
    """Verify application readiness and live Neon PostgreSQL connectivity."""
    # Ensure a prior aborted transaction on this scoped session never poisons the probe.
    if hasattr(db.session, "execute"):
        try:
            db.session.rollback()
        except Exception:
            pass
    try:
        run_with_db_retry(
            lambda: db.session.execute(text("SELECT 1")),
            operation="health_check",
            max_attempts=2,
        )
    except SQLAlchemyError as exc:
        diag = classify_db_exception(exc)
        return error_response(
            code="DATABASE_UNAVAILABLE",
            message="Database health check failed.",
            status=503,
            details={
                "database": "disconnected",
                "reason": diag.category,
                "diagnostic_message": diag.diagnostic_message,
            },
        )

    schema_readiness = get_stage4_schema_readiness()

    return success_response(
        data={
            "status": "healthy",
            "service": "SecurePay API",
            "database": "connected",
            "stage": 4 if schema_readiness.stage4_ready else 3,
            "stage4_ready": schema_readiness.stage4_ready,
            "schema_revision": schema_readiness.current_revision,
        },
        status=200,
    )

