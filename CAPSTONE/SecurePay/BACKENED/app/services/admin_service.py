from datetime import datetime, time, timezone
from math import ceil

from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models.audit_log import AuditLog
from app.models.base import utc_now
from app.models.fraud_alert import (
    VALID_ALERT_SEVERITIES,
    VALID_ALERT_STATUSES,
    FraudAlert,
)
from app.models.login_history import VALID_LOGIN_EVENTS, LoginHistory
from app.models.merchant import Merchant
from app.models.notification import Notification, NotificationOutbox
from app.models.transaction import Transaction
from app.models.user import VALID_ROLES, User
from app.services.schema_readiness import (
    apply_stage3_tx_projection,
    is_stage4_schema_ready,
    safe_tx_attr,
)


class AdminServiceError(Exception):
    """Raised on invalid admin alert update requests."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def serialize_admin_user(user: User) -> dict:
    """Serialize safe administrative user view without exposing google_sub or secrets."""
    data = user.to_dict()
    data["login_count"] = user.login_count or 0
    if user.merchant_profile is not None:
        data["merchant"] = user.merchant_profile.to_dict()
    return data


def _paginate_query(query, *, order_by_clauses, page: int, per_page: int) -> tuple[list, int, int, int]:
    """Fetch bounded page rows and total count in one PostgreSQL round-trip when possible."""
    page = max(1, int(page))
    per_page = min(50, max(1, int(per_page)))
    offset = (page - 1) * per_page

    if hasattr(db.session, "execute") and hasattr(query, "add_columns"):
        total_col = func.count().over().label("_total_count")
        rows_with_total = (
            query.add_columns(total_col)
            .order_by(*order_by_clauses)
            .offset(offset)
            .limit(per_page)
            .all()
        )
        if rows_with_total:
            items = [row[0] for row in rows_with_total]
            total = int(rows_with_total[0][1] or 0)
            total_pages = max(1, ceil(total / per_page)) if total else 1
            return items, total, page, total_pages

        # Page requested beyond end or empty result: fetch exact count once.
        if page > 1:
            total = int(query.count() or 0)
            total_pages = max(1, ceil(total / per_page)) if total else 1
            current_page = min(page, total_pages)
            if total > 0:
                clamped_offset = (current_page - 1) * per_page
                items = (
                    query.order_by(*order_by_clauses)
                    .offset(clamped_offset)
                    .limit(per_page)
                    .all()
                )
                return items, total, current_page, total_pages
            return [], 0, 1, 1
        return [], 0, 1, 1

    total = query.count()
    total_pages = max(1, ceil(total / per_page)) if total else 1
    current_page = min(page, total_pages)
    offset = (current_page - 1) * per_page
    items = (
        query.order_by(*order_by_clauses)
        .offset(offset)
        .limit(per_page)
        .all()
    )
    return items, total, current_page, total_pages


def list_users_paginated(
    *,
    search: str = "",
    role: str = "",
    status: str = "",
    page: int = 1,
    per_page: int = 10,
) -> dict:
    """Return bounded, filtered, paginated user records from PostgreSQL."""
    cleaned_search = (search or "").strip()[:100]
    cleaned_role = (role or "").strip().lower()
    cleaned_status = (status or "").strip().lower()

    query = db.session.query(User)
    if hasattr(query, "options"):
        query = query.options(joinedload(User.merchant_profile))

    if cleaned_role in VALID_ROLES:
        query = query.filter(User.role == cleaned_role)

    if cleaned_status == "active":
        query = query.filter(User.is_active.is_(True))
    elif cleaned_status == "inactive":
        query = query.filter(User.is_active.is_(False))

    if cleaned_search:
        pattern = f"%{cleaned_search}%"
        query = query.filter(
            or_(
                User.email.ilike(pattern),
                User.full_name.ilike(pattern),
            )
        )

    items, total, current_page, total_pages = _paginate_query(
        query,
        order_by_clauses=(User.created_at.desc(), User.id.desc()),
        page=page,
        per_page=per_page,
    )

    return {
        "items": [serialize_admin_user(u) for u in items],
        "total": total,
        "page": current_page,
        "per_page": min(50, max(1, int(per_page))),
        "total_pages": total_pages,
    }


def get_admin_overview_stats() -> dict:
    """Return real aggregate counts from PostgreSQL in a single round-trip."""
    if hasattr(db.session, "execute"):
        stmt = select(
            select(func.count(User.id)).scalar_subquery().label("total_users"),
            select(func.count(User.id))
            .where(User.role == "customer")
            .scalar_subquery()
            .label("customer_count"),
            select(func.count(User.id))
            .where(User.role == "merchant")
            .scalar_subquery()
            .label("merchant_count"),
            select(func.count(User.id))
            .where(User.role == "admin")
            .scalar_subquery()
            .label("admin_count"),
            select(func.count(User.id))
            .where(User.is_active.is_(True))
            .scalar_subquery()
            .label("active_users"),
            select(func.count(Merchant.id)).scalar_subquery().label("merchants_count"),
            select(func.count(Transaction.id))
            .scalar_subquery()
            .label("transactions_count"),
            select(func.count(FraudAlert.id))
            .where(FraudAlert.status == "open")
            .scalar_subquery()
            .label("open_fraud_alerts"),
            select(func.count(AuditLog.id)).scalar_subquery().label("audit_logs_count"),
        )
        row = db.session.execute(stmt).one()
        return {
            "users": {
                "total": int(row.total_users or 0),
                "active": int(row.active_users or 0),
                "customers": int(row.customer_count or 0),
                "merchants": int(row.merchant_count or 0),
                "admins": int(row.admin_count or 0),
            },
            "merchants_count": int(row.merchants_count or 0),
            "transactions_count": int(row.transactions_count or 0),
            "open_fraud_alerts_count": int(row.open_fraud_alerts or 0),
            "audit_logs_count": int(row.audit_logs_count or 0),
        }

    # InMemorySessionStub fallback for isolated unit tests
    total_users = db.session.query(User).count()
    customer_count = db.session.query(User).filter(User.role == "customer").count()
    merchant_count = db.session.query(User).filter(User.role == "merchant").count()
    admin_count = db.session.query(User).filter(User.role == "admin").count()
    active_users = db.session.query(User).filter(User.is_active.is_(True)).count()
    merchants_table_count = db.session.query(Merchant).count()
    transactions_count = db.session.query(Transaction).count()
    open_fraud_alerts = (
        db.session.query(FraudAlert).filter(FraudAlert.status == "open").count()
    )
    audit_logs_count = db.session.query(AuditLog).count()

    return {
        "users": {
            "total": total_users,
            "active": active_users,
            "customers": customer_count,
            "merchants": merchant_count,
            "admins": admin_count,
        },
        "merchants_count": merchants_table_count,
        "transactions_count": transactions_count,
        "open_fraud_alerts_count": open_fraud_alerts,
        "audit_logs_count": audit_logs_count,
    }


def get_admin_status_breakdowns() -> dict:
    """Return transaction status and fraud alert breakdowns from PostgreSQL."""
    if hasattr(db.session, "execute"):
        stmt = select(
            select(func.count(Transaction.id))
            .where(Transaction.status == "pending")
            .scalar_subquery()
            .label("tx_pending"),
            select(func.count(Transaction.id))
            .where(Transaction.status == "verified")
            .scalar_subquery()
            .label("tx_verified"),
            select(func.count(Transaction.id))
            .where(Transaction.status == "completed")
            .scalar_subquery()
            .label("tx_completed"),
            select(func.count(Transaction.id))
            .where(Transaction.status == "cancelled")
            .scalar_subquery()
            .label("tx_cancelled"),
            select(func.count(Transaction.id))
            .where(Transaction.status == "expired")
            .scalar_subquery()
            .label("tx_expired"),
            select(func.count(Transaction.id))
            .where(Transaction.status.in_(("failed", "flagged")))
            .scalar_subquery()
            .label("tx_failed_flagged"),
            select(func.count(FraudAlert.id))
            .scalar_subquery()
            .label("total_fraud_alerts"),
            select(func.count(FraudAlert.id))
            .where(FraudAlert.status == "resolved")
            .scalar_subquery()
            .label("resolved_fraud_alerts"),
        )
        row = db.session.execute(stmt).one()
        return {
            "transactions_by_status": {
                "pending": int(row.tx_pending or 0),
                "verified": int(row.tx_verified or 0),
                "completed": int(row.tx_completed or 0),
                "cancelled": int(row.tx_cancelled or 0),
                "expired": int(row.tx_expired or 0),
                "failed_flagged": int(row.tx_failed_flagged or 0),
            },
            "fraud_alerts_total": int(row.total_fraud_alerts or 0),
            "resolved_fraud_alerts_count": int(row.resolved_fraud_alerts or 0),
        }

    all_tx = db.session.query(Transaction).all()
    all_alerts = db.session.query(FraudAlert).all()
    return {
        "transactions_by_status": {
            "pending": sum(1 for t in all_tx if t.status == "pending"),
            "verified": sum(1 for t in all_tx if t.status == "verified"),
            "completed": sum(1 for t in all_tx if t.status == "completed"),
            "cancelled": sum(1 for t in all_tx if t.status == "cancelled"),
            "expired": sum(1 for t in all_tx if t.status == "expired"),
            "failed_flagged": sum(1 for t in all_tx if t.status in ("failed", "flagged")),
        },
        "fraud_alerts_total": len(all_alerts),
        "resolved_fraud_alerts_count": sum(1 for a in all_alerts if a.status == "resolved"),
    }


def list_audit_logs_paginated(
    *,
    search: str = "",
    action: str = "",
    user_id: int | None = None,
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    per_page: int = 15,
) -> dict:
    """Return paginated, filtered audit log entries ordered newest first."""
    bounded_per_page = min(50, max(1, int(per_page)))
    cleaned_search = (search or "").strip()[:100]
    cleaned_action = (action or "").strip()[:100]

    query = db.session.query(AuditLog)
    if cleaned_action:
        query = query.filter(AuditLog.action == cleaned_action)
    if user_id is not None:
        query = query.filter(AuditLog.user_id == int(user_id))

    dt_from = _parse_iso_date(date_from, end_of_day=False)
    dt_to = _parse_iso_date(date_to, end_of_day=True)
    if dt_from is not None:
        query = query.filter(AuditLog.created_at >= dt_from)
    if dt_to is not None:
        query = query.filter(AuditLog.created_at <= dt_to)

    if cleaned_search and hasattr(db.session, "execute"):
        pattern = f"%{cleaned_search}%"
        from sqlalchemy import String, cast

        query = query.filter(
            or_(
                AuditLog.action.ilike(pattern),
                cast(AuditLog.details, String).ilike(pattern),
            )
        )

    if cleaned_search and not hasattr(db.session, "execute"):
        needle = cleaned_search.lower()
        matched_rows = [
            row
            for row in query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).all()
            if needle in (row.action or "").lower()
            or needle in str(row.details or "").lower()
        ]
        total = len(matched_rows)
        total_pages = max(1, ceil(total / bounded_per_page)) if total else 1
        current_page = min(max(1, int(page)), total_pages)
        offset = (current_page - 1) * bounded_per_page
        rows = matched_rows[offset : offset + bounded_per_page]
    else:
        rows, total, current_page, total_pages = _paginate_query(
            query,
            order_by_clauses=(AuditLog.created_at.desc(), AuditLog.id.desc()),
            page=page,
            per_page=bounded_per_page,
        )
    items = [
        {
            "id": row.id,
            "user_id": row.user_id,
            "action": row.action,
            "details": row.details,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]
    return {
        "items": items,
        "total": total,
        "page": current_page,
        "per_page": bounded_per_page,
        "total_pages": total_pages,
    }


def _parse_iso_date(date_str: str | None, *, end_of_day: bool = False) -> datetime | None:
    if not date_str or not isinstance(date_str, str):
        return None
    cleaned = date_str.strip()
    if not cleaned:
        return None
    try:
        parsed_date = datetime.strptime(cleaned, "%Y-%m-%d").date()
    except ValueError:
        return None
    t = time.max if end_of_day else time.min
    return datetime.combine(parsed_date, t, tzinfo=timezone.utc)


def list_fraud_alerts_paginated(
    *,
    status: str = "",
    severity: str = "",
    alert_type: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    per_page: int = 15,
) -> dict:
    """Return paginated, server-filtered fraud alerts from PostgreSQL."""
    bounded_per_page = min(50, max(1, int(per_page)))

    cleaned_status = (status or "").strip().lower()
    cleaned_severity = (severity or "").strip().lower()
    cleaned_type = (alert_type or "").strip().lower()[:64]

    query = db.session.query(FraudAlert)
    if cleaned_status in VALID_ALERT_STATUSES:
        query = query.filter(FraudAlert.status == cleaned_status)
    if cleaned_severity in VALID_ALERT_SEVERITIES:
        query = query.filter(FraudAlert.severity == cleaned_severity)
    if cleaned_type:
        query = query.filter(FraudAlert.alert_type == cleaned_type)

    dt_from = _parse_iso_date(date_from, end_of_day=False)
    dt_to = _parse_iso_date(date_to, end_of_day=True)
    if dt_from is not None:
        query = query.filter(FraudAlert.created_at >= dt_from)
    if dt_to is not None:
        query = query.filter(FraudAlert.created_at <= dt_to)

    rows, total, current_page, total_pages = _paginate_query(
        query,
        order_by_clauses=(FraudAlert.created_at.desc(), FraudAlert.id.desc()),
        page=page,
        per_page=bounded_per_page,
    )
    items = [
        {
            "id": row.id,
            "transaction_id": row.transaction_id,
            "user_id": row.user_id,
            "merchant_id": row.merchant_id,
            "alert_type": row.alert_type,
            "description": row.description,
            "severity": row.severity,
            "status": row.status,
            "reviewed_by": row.reviewed_by,
            "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]
    return {
        "items": items,
        "total": total,
        "page": current_page,
        "per_page": bounded_per_page,
        "total_pages": total_pages,
    }


VALID_ALERT_TRANSITIONS = {
    "open": ("reviewed", "investigating", "resolved", "dismissed"),
    "reviewed": ("investigating", "resolved", "dismissed"),
    "investigating": ("reviewed", "resolved", "dismissed"),
    "resolved": (),
    "dismissed": (),
}


def update_fraud_alert_status(
    *,
    actor_user: User,
    alert_id: int,
    new_status: str,
    note: str | None = None,
    ip_address: str | None = None,
) -> FraudAlert:
    """Admin-only transactional review/resolution of a fraud alert with audit logging."""
    cleaned_status = (new_status or "").strip().lower()
    if cleaned_status not in VALID_ALERT_STATUSES:
        raise AdminServiceError(
            "INVALID_ALERT_STATUS",
            f"Alert status must be one of: {', '.join(VALID_ALERT_STATUSES)}.",
            status=400,
        )

    alert = db.session.get(FraudAlert, alert_id)
    if alert is None:
        raise AdminServiceError(
            "ALERT_NOT_FOUND",
            "Fraud alert was not found.",
            status=404,
        )

    previous_status = alert.status
    allowed_next = VALID_ALERT_TRANSITIONS.get(previous_status, ())
    if cleaned_status not in allowed_next:
        raise AdminServiceError(
            "INVALID_ALERT_TRANSITION",
            f"Cannot transition fraud alert from '{previous_status}' to '{cleaned_status}'.",
            status=400,
        )
    now = utc_now()
    cleaned_note = note.strip()[:200] if isinstance(note, str) and note.strip() else None

    try:
        alert.status = cleaned_status
        alert.reviewed_by = actor_user.id
        alert.reviewed_at = now
        db.session.add(
            AuditLog(
                user_id=actor_user.id,
                action="admin.fraud_alert_updated",
                details={
                    "alert_id": alert.id,
                    "alert_type": alert.alert_type,
                    "previous_status": previous_status,
                    "new_status": cleaned_status,
                    "note": cleaned_note,
                },
                ip_address=ip_address,
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return alert


def serialize_transaction(row: Transaction) -> dict:
    merchant = getattr(row, "merchant", None)
    completed_at = safe_tx_attr(row, "completed_at")
    cancelled_at = safe_tx_attr(row, "cancelled_at")
    hidden_at = safe_tx_attr(row, "hidden_by_customer_at")
    return {
        "id": row.id,
        "request_id": row.request_id,
        "merchant_id": row.merchant_id,
        "merchant_code": merchant.merchant_code if merchant else None,
        "merchant_name": merchant.merchant_name if merchant else None,
        "customer_id": row.customer_id,
        "amount": str(row.amount),
        "currency": row.currency,
        "description": row.description,
        "status": row.status,
        "key_id": row.key_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "verified_at": row.verified_at.isoformat() if row.verified_at else None,
        "completed_at": completed_at.isoformat() if completed_at else None,
        "cancelled_at": cancelled_at.isoformat() if cancelled_at else None,
        "hidden_by_customer_at": hidden_at.isoformat() if hidden_at else None,
    }


def list_recent_transactions(
    *,
    merchant_id: int | None = None,
    customer_id: int | None = None,
    statuses: tuple[str, ...] | None = None,
    exclude_hidden_customer: bool = False,
    limit: int = 5,
) -> list[dict]:
    """Fetch bounded recent transactions with eager merchant loading without running COUNT(*)."""
    stage4_ready = is_stage4_schema_ready()
    query = apply_stage3_tx_projection(
        db.session.query(Transaction),
        stage4_ready=stage4_ready,
    )
    if hasattr(query, "options"):
        query = query.options(joinedload(Transaction.merchant))
    if merchant_id is not None:
        query = query.filter(Transaction.merchant_id == merchant_id)
    if customer_id is not None:
        query = query.filter(Transaction.customer_id == customer_id)
    if statuses:
        query = query.filter(Transaction.status.in_(statuses))
    if exclude_hidden_customer and stage4_ready:
        query = query.filter(Transaction.hidden_by_customer_at.is_(None))

    rows = (
        query.order_by(Transaction.created_at.desc(), Transaction.id.desc())
        .limit(max(1, int(limit)))
        .all()
    )
    return [serialize_transaction(row) for row in rows]


def list_transactions_paginated(
    *,
    merchant_id: int | None = None,
    customer_id: int | None = None,
    statuses: tuple[str, ...] | None = None,
    search: str = "",
    date_from: str = "",
    date_to: str = "",
    exclude_hidden_customer: bool = False,
    page: int = 1,
    per_page: int = 15,
) -> dict:
    """Return paginated, filtered transaction records from PostgreSQL with eager merchant info."""
    stage4_ready = is_stage4_schema_ready()
    bounded_per_page = min(50, max(1, int(per_page)))
    cleaned_search = (search or "").strip()[:100]
    query = apply_stage3_tx_projection(
        db.session.query(Transaction),
        stage4_ready=stage4_ready,
    )
    if hasattr(query, "options"):
        query = query.options(joinedload(Transaction.merchant))

    if merchant_id is not None:
        query = query.filter(Transaction.merchant_id == merchant_id)
    if customer_id is not None:
        query = query.filter(Transaction.customer_id == customer_id)
    if statuses:
        query = query.filter(Transaction.status.in_(statuses))
    if exclude_hidden_customer and stage4_ready:
        query = query.filter(Transaction.hidden_by_customer_at.is_(None))

    dt_from = _parse_iso_date(date_from, end_of_day=False)
    dt_to = _parse_iso_date(date_to, end_of_day=True)
    if dt_from is not None:
        query = query.filter(Transaction.created_at >= dt_from)
    if dt_to is not None:
        query = query.filter(Transaction.created_at <= dt_to)

    if cleaned_search and hasattr(db.session, "execute"):
        pattern = f"%{cleaned_search}%"
        query = query.join(Transaction.merchant).filter(
            or_(
                Transaction.request_id.ilike(pattern),
                Transaction.description.ilike(pattern),
                Merchant.merchant_code.ilike(pattern),
                Merchant.merchant_name.ilike(pattern),
            )
        )

    if cleaned_search and not hasattr(db.session, "execute"):
        needle = cleaned_search.lower()
        all_rows = query.order_by(Transaction.created_at.desc(), Transaction.id.desc()).all()
        matched_rows = []
        for row in all_rows:
            merch = getattr(row, "merchant", None)
            if (
                needle in (row.request_id or "").lower()
                or needle in (row.description or "").lower()
                or needle in (getattr(merch, "merchant_code", "") or "").lower()
                or needle in (getattr(merch, "merchant_name", "") or "").lower()
            ):
                matched_rows.append(row)
        total = len(matched_rows)
        total_pages = max(1, ceil(total / bounded_per_page)) if total else 1
        current_page = min(max(1, int(page)), total_pages)
        offset = (current_page - 1) * bounded_per_page
        rows = matched_rows[offset : offset + bounded_per_page]
    else:
        rows, total, current_page, total_pages = _paginate_query(
            query,
            order_by_clauses=(Transaction.created_at.desc(), Transaction.id.desc()),
            page=page,
            per_page=bounded_per_page,
        )
    return {
        "items": [serialize_transaction(row) for row in rows],
        "total": total,
        "page": current_page,
        "per_page": bounded_per_page,
        "total_pages": total_pages,
    }


def get_admin_notification_system_status() -> dict:
    """Return safe persistent notification & outbox status without failing on Stage 3."""
    if not is_stage4_schema_ready():
        return {
            "schema_ready": False,
            "status": "pending_migration_0004",
            "pending_outbox": 0,
            "delivered_outbox": 0,
            "failed_outbox": 0,
            "total_notifications": 0,
        }

    if hasattr(db.session, "execute"):
        stmt = select(
            select(func.count(NotificationOutbox.id))
            .where(NotificationOutbox.status == "pending")
            .scalar_subquery()
            .label("pending_cnt"),
            select(func.count(NotificationOutbox.id))
            .where(NotificationOutbox.status == "delivered")
            .scalar_subquery()
            .label("delivered_cnt"),
            select(func.count(NotificationOutbox.id))
            .where(NotificationOutbox.status == "failed")
            .scalar_subquery()
            .label("failed_cnt"),
            select(func.count(Notification.id))
            .scalar_subquery()
            .label("total_notifs"),
        )
        row = db.session.execute(stmt).one()
        pending_cnt = int(row.pending_cnt or 0)
        delivered_cnt = int(row.delivered_cnt or 0)
        failed_cnt = int(row.failed_cnt or 0)
        total_notifs = int(row.total_notifs or 0)
    else:
        all_outbox = db.session.query(NotificationOutbox).all()
        pending_cnt = sum(1 for o in all_outbox if o.status == "pending")
        delivered_cnt = sum(1 for o in all_outbox if o.status == "delivered")
        failed_cnt = sum(1 for o in all_outbox if o.status == "failed")
        total_notifs = db.session.query(Notification).count()

    return {
        "schema_ready": True,
        "status": "degraded" if failed_cnt > 0 else "operational",
        "pending_outbox": pending_cnt,
        "delivered_outbox": delivered_cnt,
        "failed_outbox": failed_cnt,
        "total_notifications": total_notifs,
    }


def list_login_history_paginated(
    *,
    search: str = "",
    event_type: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    per_page: int = 15,
) -> dict:
    """Return paginated, filtered authentication events without exposing tokens or secrets."""
    bounded_per_page = min(50, max(1, int(per_page)))
    cleaned_search = (search or "").strip()[:100]
    cleaned_event = (event_type or "").strip().lower()

    query = db.session.query(LoginHistory)
    if hasattr(query, "options"):
        query = query.options(joinedload(LoginHistory.user))

    if cleaned_event in VALID_LOGIN_EVENTS:
        query = query.filter(LoginHistory.event_type == cleaned_event)

    dt_from = _parse_iso_date(date_from, end_of_day=False)
    dt_to = _parse_iso_date(date_to, end_of_day=True)
    if dt_from is not None:
        query = query.filter(LoginHistory.occurred_at >= dt_from)
    if dt_to is not None:
        query = query.filter(LoginHistory.occurred_at <= dt_to)

    if cleaned_search and hasattr(db.session, "execute"):
        pattern = f"%{cleaned_search}%"
        query = query.outerjoin(LoginHistory.user).filter(
            or_(
                LoginHistory.event_type.ilike(pattern),
                LoginHistory.failure_code.ilike(pattern),
                LoginHistory.ip_address.ilike(pattern),
                User.email.ilike(pattern),
                User.full_name.ilike(pattern),
            )
        )

    if cleaned_search and not hasattr(db.session, "execute"):
        needle = cleaned_search.lower()
        all_rows = query.order_by(
            LoginHistory.occurred_at.desc(), LoginHistory.id.desc()
        ).all()
        matched_rows = []
        for row in all_rows:
            usr = getattr(row, "user", None)
            if (
                needle in (row.event_type or "").lower()
                or needle in (row.failure_code or "").lower()
                or needle in (row.ip_address or "").lower()
                or needle in (getattr(usr, "email", "") or "").lower()
                or needle in (getattr(usr, "full_name", "") or "").lower()
            ):
                matched_rows.append(row)
        total = len(matched_rows)
        total_pages = max(1, ceil(total / bounded_per_page)) if total else 1
        current_page = min(max(1, int(page)), total_pages)
        offset = (current_page - 1) * bounded_per_page
        rows = matched_rows[offset : offset + bounded_per_page]
    else:
        rows, total, current_page, total_pages = _paginate_query(
            query,
            order_by_clauses=(LoginHistory.occurred_at.desc(), LoginHistory.id.desc()),
            page=page,
            per_page=bounded_per_page,
        )

    items = []
    for row in rows:
        usr = getattr(row, "user", None)
        items.append(
            {
                "id": row.id,
                "user_id": row.user_id,
                "user_email": usr.email if usr else None,
                "user_name": usr.full_name if usr else None,
                "event_type": row.event_type,
                "provider": row.provider,
                "failure_code": row.failure_code,
                "ip_address": row.ip_address,
                "user_agent": row.user_agent,
                "occurred_at": row.occurred_at.isoformat() if row.occurred_at else None,
            }
        )

    return {
        "items": items,
        "total": total,
        "page": current_page,
        "per_page": bounded_per_page,
        "total_pages": total_pages,
    }
