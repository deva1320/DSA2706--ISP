from flask import Blueprint, g, request
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.security.auth import roles_required
from app.services.admin_service import (
    AdminServiceError,
    get_admin_notification_system_status,
    get_admin_overview_stats,
    get_admin_status_breakdowns,
    list_audit_logs_paginated,
    list_fraud_alerts_paginated,
    list_login_history_paginated,
    list_recent_transactions,
    list_transactions_paginated,
    list_users_paginated,
    serialize_admin_user,
    update_fraud_alert_status,
)
from app.services.db_resilience import run_with_db_retry
from app.services.notification_service import count_unread_notifications
from app.services.schema_readiness import get_stage4_schema_readiness
from app.services.user_service import RoleConversionError, convert_user_role
from app.utils.responses import error_response, success_response

admin_bp = Blueprint("admin", __name__, url_prefix="/api/admin")


@admin_bp.get("/overview")
@roles_required("admin")
def admin_overview():
    """Return real PostgreSQL counts and bounded recent activity for Admin Overview."""
    user = g.current_user

    def _load_overview():
        stats = {
            **get_admin_overview_stats(),
            **get_admin_status_breakdowns(),
        }
        recent_transactions = list_recent_transactions(limit=5)
        recent_activity = list_audit_logs_paginated(page=1, per_page=5).get("items", [])
        unread_count = count_unread_notifications(user.id, user.role)
        notification_system = get_admin_notification_system_status()
        return stats, recent_transactions, recent_activity, unread_count, notification_system

    stats, recent_transactions, recent_activity, unread_count, notification_system = run_with_db_retry(
        _load_overview,
        operation="admin_overview",
        max_attempts=2,
    )
    schema = get_stage4_schema_readiness()
    return success_response(
        data={
            "stats": stats,
            "recent_transactions": recent_transactions,
            "recent_activity": recent_activity,
            "unread_notifications_count": unread_count,
            "notification_system": notification_system,
            "stage4_features_enabled": schema.stage4_ready,
            "schema_readiness": schema.to_dict(),
        },
        status=200,
    )


@admin_bp.get("/users")
@roles_required("admin")
def list_users():
    """Return bounded, filtered, paginated user list for Admin Users & Roles."""
    search = request.args.get("q", "")
    role = request.args.get("role", "")
    status = request.args.get("status", "")
    page = request.args.get("page", 1, type=int) or 1
    per_page = request.args.get("per_page", 10, type=int) or 10

    result = run_with_db_retry(
        lambda: list_users_paginated(
            search=search,
            role=role,
            status=status,
            page=page,
            per_page=per_page,
        ),
        operation="admin_list_users",
        max_attempts=2,
    )
    return success_response(data=result, status=200)


@admin_bp.patch("/users/<int:user_id>/role")
@roles_required("admin")
def update_user_role(user_id: int):
    """Admin-only transactional conversion between 'customer' and 'merchant'."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return error_response(
            code="VALIDATION_ERROR",
            message="Request body must be valid JSON.",
            status=400,
        )

    target_role = payload.get("role")
    reason = payload.get("reason")
    merchant_name = payload.get("merchant_name")

    if not isinstance(target_role, str) or not target_role.strip():
        return error_response(
            code="VALIDATION_ERROR",
            message="Target role ('customer' or 'merchant') is required.",
            status=400,
        )

    try:
        updated_user, previous_role, revoked_count = convert_user_role(
            actor_user=g.current_user,
            target_user_id=user_id,
            new_role=target_role,
            reason=reason if isinstance(reason, str) else None,
            merchant_name=merchant_name if isinstance(merchant_name, str) else None,
            ip_address=request.remote_addr,
        )
    except RoleConversionError as exc:
        return error_response(code=exc.code, message=exc.message, status=exc.status)
    except SQLAlchemyError:
        db.session.rollback()
        return error_response(
            code="DATABASE_ERROR",
            message="Failed to update user role due to a database error.",
            status=503,
        )

    return success_response(
        data={
            "user": serialize_admin_user(updated_user),
            "previous_role": previous_role,
            "new_role": updated_user.role,
            "revoked_sessions": revoked_count,
        },
        message=f"Updated account role from {previous_role} to {updated_user.role}.",
        status=200,
    )


@admin_bp.get("/audit-logs")
@roles_required("admin")
def admin_audit_logs():
    """Return paginated, filtered append-only audit log events from PostgreSQL."""
    search = request.args.get("q", "")
    action = request.args.get("action", "")
    user_id = request.args.get("user_id", type=int)
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")
    page = request.args.get("page", 1, type=int) or 1
    per_page = request.args.get("per_page", 15, type=int) or 15
    data = run_with_db_retry(
        lambda: list_audit_logs_paginated(
            search=search,
            action=action,
            user_id=user_id,
            date_from=date_from,
            date_to=date_to,
            page=page,
            per_page=per_page,
        ),
        operation="admin_audit_logs",
        max_attempts=2,
    )
    return success_response(data=data, status=200)


@admin_bp.get("/fraud-alerts")
@roles_required("admin")
def admin_fraud_alerts():
    """Return paginated, filtered fraud alerts from PostgreSQL."""
    status = request.args.get("status", "")
    severity = request.args.get("severity", "")
    alert_type = request.args.get("alert_type", "")
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")
    page = request.args.get("page", 1, type=int) or 1
    per_page = request.args.get("per_page", 15, type=int) or 15

    data = run_with_db_retry(
        lambda: list_fraud_alerts_paginated(
            status=status,
            severity=severity,
            alert_type=alert_type,
            date_from=date_from,
            date_to=date_to,
            page=page,
            per_page=per_page,
        ),
        operation="admin_fraud_alerts",
        max_attempts=2,
    )
    return success_response(data=data, status=200)


@admin_bp.patch("/fraud-alerts/<int:alert_id>")
@roles_required("admin")
def admin_update_fraud_alert(alert_id: int):
    """Admin-only transactional update of fraud alert review status."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return error_response(
            code="VALIDATION_ERROR",
            message="Request body must be valid JSON.",
            status=400,
        )

    status_val = payload.get("status")
    note = payload.get("note")
    if not isinstance(status_val, str) or not status_val.strip():
        return error_response(
            code="VALIDATION_ERROR",
            message="New alert status is required.",
            status=400,
        )

    try:
        updated = update_fraud_alert_status(
            actor_user=g.current_user,
            alert_id=alert_id,
            new_status=status_val,
            note=note if isinstance(note, str) else None,
            ip_address=request.remote_addr,
        )
    except AdminServiceError as exc:
        return error_response(code=exc.code, message=exc.message, status=exc.status)
    except SQLAlchemyError:
        db.session.rollback()
        return error_response(
            code="DATABASE_ERROR",
            message="Unable to update fraud alert due to a database error.",
            status=503,
        )

    return success_response(
        data={
            "alert": {
                "id": updated.id,
                "status": updated.status,
                "reviewed_by": updated.reviewed_by,
                "reviewed_at": updated.reviewed_at.isoformat() if updated.reviewed_at else None,
            }
        },
        message=f"Alert #{updated.id} marked as {updated.status}.",
        status=200,
    )


@admin_bp.get("/login-history")
@roles_required("admin")
def admin_login_history():
    """Return paginated, filtered Google OAuth login/logout/session events."""
    search = request.args.get("q", "")
    event_type = request.args.get("event_type", "")
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")
    page = request.args.get("page", 1, type=int) or 1
    per_page = request.args.get("per_page", 15, type=int) or 15

    data = run_with_db_retry(
        lambda: list_login_history_paginated(
            search=search,
            event_type=event_type,
            date_from=date_from,
            date_to=date_to,
            page=page,
            per_page=per_page,
        ),
        operation="admin_login_history",
        max_attempts=2,
    )
    return success_response(data=data, status=200)


@admin_bp.get("/transactions")
@roles_required("admin")
def admin_transactions():
    """Return paginated, filtered system transactions from PostgreSQL."""
    search = request.args.get("q", "")
    raw_status = (request.args.get("status") or "").strip().lower()
    customer_id = request.args.get("customer_id", type=int)
    merchant_id = request.args.get("merchant_id", type=int)
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")
    status_filter_map = {
        "pending": ("pending",),
        "verified": ("verified",),
        "completed": ("completed",),
        "cancelled": ("cancelled",),
        "expired": ("expired",),
        "failed": ("failed", "flagged"),
        "flagged": ("flagged",),
    }
    statuses = status_filter_map.get(raw_status)
    page = request.args.get("page", 1, type=int) or 1
    per_page = request.args.get("per_page", 15, type=int) or 15
    data = run_with_db_retry(
        lambda: list_transactions_paginated(
            merchant_id=merchant_id,
            customer_id=customer_id,
            statuses=statuses,
            search=search,
            date_from=date_from,
            date_to=date_to,
            page=page,
            per_page=per_page,
        ),
        operation="admin_transactions",
        max_attempts=2,
    )
    schema = get_stage4_schema_readiness()
    data["stage4_features_enabled"] = schema.stage4_ready
    data["schema_readiness"] = schema.to_dict()
    return success_response(data=data, status=200)
