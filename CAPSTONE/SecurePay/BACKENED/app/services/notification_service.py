from math import ceil

from flask import current_app, has_app_context
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.extensions import db
from app.models.base import utc_now
from app.models.merchant import Merchant
from app.models.notification import Notification, NotificationOutbox
from app.models.transaction import Transaction
from app.models.user import User
from app.services.db_resilience import (
    classify_db_exception,
    log_db_diagnostic,
    reset_db_session_and_pool,
)
from app.services.schema_readiness import is_stage4_schema_ready, require_stage4_schema


def _is_missing_notification_schema_error(exc: BaseException) -> bool:
    """Detect PostgreSQL UndefinedTable (42P01) when migration 0004 is not yet applied."""
    cur: BaseException | None = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        code = getattr(cur, "pgcode", None) or getattr(cur, "sqlstate", None)
        if isinstance(code, str) and code.upper() == "42P01":
            return True
        if type(cur).__name__ == "UndefinedTable":
            return True
        msg = str(cur).lower()
        if ("notification_outbox" in msg or "notifications" in msg) and "does not exist" in msg:
            return True
        cur = getattr(cur, "orig", None) or cur.__cause__ or cur.__context__
    return False


def _handle_notification_db_failure(operation: str, exc: SQLAlchemyError) -> None:
    """Always roll back failed transactions without detaching active request ORM models."""
    diag = classify_db_exception(exc)
    try:
        db.session.rollback()
    except Exception:
        pass
    # Only reset/dispose pool when an actual transient connectivity failure happened;
    # never call db.session.remove() mid-request for pre-0004 UndefinedTable errors.
    if diag.is_transient:
        reset_db_session_and_pool(dispose_pool=True)
    log_db_diagnostic(operation, diag)
    if _is_missing_notification_schema_error(exc) and has_app_context():
        current_app.logger.warning(
            "Notification table/outbox unavailable (%s): migration 0004_stage4_pay_notifications not yet applied.",
            operation,
        )
def _stage_outbox_event(
    *,
    recipient_user_id: int,
    recipient_role: str,
    event_type: str,
    title: str,
    message: str,
    dedupe_key: str,
    transaction_id: int | None = None,
    fraud_alert_id: int | None = None,
) -> None:
    """Stage a durable notification outbox row in the active DB transaction."""
    clean_key = dedupe_key[:160]
    if (
        db.session.query(NotificationOutbox)
        .filter(NotificationOutbox.dedupe_key == clean_key)
        .first()
        is not None
    ):
        return

    db.session.add(
        NotificationOutbox(
            recipient_user_id=recipient_user_id,
            recipient_role=recipient_role,
            event_type=event_type,
            title=title[:140],
            message=message[:400],
            transaction_id=transaction_id,
            fraud_alert_id=fraud_alert_id,
            dedupe_key=clean_key,
            status="pending",
            attempts=0,
            created_at=utc_now(),
        )
    )


def stage_payment_completed_outbox(
    *,
    tx: Transaction,
    merchant: Merchant,
    customer_user: User,
) -> None:
    """Stage Customer and Merchant notifications inside the payment completion transaction."""
    amount_label = f"{tx.currency} {tx.amount}"
    merchant_label = merchant.merchant_name or merchant.merchant_code

    _stage_outbox_event(
        recipient_user_id=customer_user.id,
        recipient_role="customer",
        event_type="payment_completed_customer",
        title="Simulated Payment Successful",
        message=(
            f"Simulated payment of {amount_label} to {merchant_label} "
            f"({merchant.merchant_code}) completed (Ref: {tx.request_id})."
        ),
        transaction_id=tx.id,
        dedupe_key=f"payment_completed_customer:tx:{tx.id}:u:{customer_user.id}",
    )

    if merchant.user_id:
        _stage_outbox_event(
            recipient_user_id=merchant.user_id,
            recipient_role="merchant",
            event_type="payment_received_merchant",
            title="Simulated Payment Received",
            message=(
                f"Simulated payment of {amount_label} received for request "
                f"{tx.request_id}."
            ),
            transaction_id=tx.id,
            dedupe_key=f"payment_received_merchant:tx:{tx.id}:u:{merchant.user_id}",
        )


def stage_payment_cancelled_outbox(
    *,
    tx: Transaction,
    merchant: Merchant,
    customer_user: User | None = None,
    cancelled_by_role: str = "customer",
) -> None:
    """Stage cancellation notifications inside the cancellation transaction."""
    amount_label = f"{tx.currency} {tx.amount}"
    merchant_label = merchant.merchant_name or merchant.merchant_code

    if customer_user is not None:
        _stage_outbox_event(
            recipient_user_id=customer_user.id,
            recipient_role="customer",
            event_type="payment_cancelled_customer",
            title="Payment Cancelled",
            message=(
                f"Payment request {tx.request_id} for {amount_label} to "
                f"{merchant_label} was cancelled. No simulated payment occurred."
            ),
            transaction_id=tx.id,
            dedupe_key=f"payment_cancelled_customer:tx:{tx.id}:u:{customer_user.id}",
        )

    if merchant.user_id:
        reason = (
            "cancelled by customer before confirmation"
            if cancelled_by_role == "customer"
            else "cancelled from your merchant dashboard"
        )
        _stage_outbox_event(
            recipient_user_id=merchant.user_id,
            recipient_role="merchant",
            event_type="payment_cancelled_merchant",
            title="QR Request Cancelled",
            message=f"QR request {tx.request_id} ({amount_label}) was {reason}.",
            transaction_id=tx.id,
            dedupe_key=f"payment_cancelled_merchant:tx:{tx.id}:u:{merchant.user_id}",
        )


def stage_fraud_alert_admin_outbox(alerts: list) -> None:
    """Stage active administrator security notifications inside the fraud alert commit."""
    if not alerts:
        return
    admins = (
        db.session.query(User)
        .filter(User.role == "admin", User.is_active.is_(True))
        .all()
    )
    if not admins:
        return

    for alert in alerts:
        if getattr(alert, "alert_type", None) not in {
            "replay_attack",
            "invalid_signature",
            "untrusted_merchant",
            "payload_mismatch",
            "unauthorized_confirmation",
            "repeated_failed_verifications",
        }:
            continue
        severity_label = str(getattr(alert, "severity", "medium")).upper()
        title = f"Security Alert ({severity_label}): {alert.alert_type}"
        for admin in admins:
            _stage_outbox_event(
                recipient_user_id=admin.id,
                recipient_role="admin",
                event_type="security_fraud_alert",
                title=title,
                message=str(alert.description or "Security alert triggered.")[:380],
                transaction_id=getattr(alert, "transaction_id", None),
                fraud_alert_id=getattr(alert, "id", None),
                dedupe_key=f"security_fraud_alert:a:{alert.id}:u:{admin.id}",
            )


def _deliver_single_outbox_item(item: NotificationOutbox) -> bool:
    """Idempotently materialize a pending outbox row into Notification."""
    existing = (
        db.session.query(Notification)
        .filter(Notification.dedupe_key == item.dedupe_key)
        .first()
    )
    now = utc_now()
    if existing is None:
        db.session.add(
            Notification(
                recipient_user_id=item.recipient_user_id,
                recipient_role=item.recipient_role,
                event_type=item.event_type,
                title=item.title,
                message=item.message,
                transaction_id=item.transaction_id,
                fraud_alert_id=item.fraud_alert_id,
                dedupe_key=item.dedupe_key,
                created_at=now,
            )
        )
    item.status = "delivered"
    item.attempts = int(item.attempts or 0) + 1
    item.last_error = None
    item.delivered_at = now
    return True


def flush_notification_outbox(
    *,
    transaction_id: int | None = None,
    recipient_user_id: int | None = None,
    recipient_role: str | None = None,
    limit: int = 25,
) -> int:
    """Deliver pending outbox entries safely without ever reverting committed payments."""
    if not is_stage4_schema_ready():
        return 0
    try:
        query = db.session.query(NotificationOutbox).filter(
            NotificationOutbox.status == "pending"
        )
        if transaction_id is not None:
            query = query.filter(NotificationOutbox.transaction_id == transaction_id)
        if recipient_user_id is not None:
            query = query.filter(
                NotificationOutbox.recipient_user_id == recipient_user_id
            )
        if recipient_role is not None:
            query = query.filter(NotificationOutbox.recipient_role == recipient_role)

        pending = (
            query.order_by(NotificationOutbox.created_at.asc(), NotificationOutbox.id.asc())
            .limit(max(1, int(limit)))
            .all()
        )
    except SQLAlchemyError as exc:
        _handle_notification_db_failure("notification_outbox_query", exc)
        return 0

    delivered_count = 0
    for item in pending:
        try:
            _deliver_single_outbox_item(item)
            db.session.commit()
            delivered_count += 1
        except IntegrityError:
            db.session.rollback()
            # Notification row already existed from concurrent delivery; mark delivered cleanly.
            try:
                fresh = db.session.get(NotificationOutbox, item.id)
                if fresh is not None and fresh.status != "delivered":
                    fresh.status = "delivered"
                    fresh.attempts = int(fresh.attempts or 0) + 1
                    fresh.delivered_at = utc_now()
                    fresh.last_error = None
                    db.session.commit()
                    delivered_count += 1
            except SQLAlchemyError:
                db.session.rollback()
        except SQLAlchemyError as exc:
            db.session.rollback()
            try:
                fresh = db.session.get(NotificationOutbox, item.id)
                if fresh is not None and fresh.status == "pending":
                    fresh.attempts = int(fresh.attempts or 0) + 1
                    fresh.last_error = type(exc).__name__[:200]
                    db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()

    return delivered_count


# Backward-compatible aliases kept clean if imported directly
def emit_payment_completed_notifications(
    *,
    tx: Transaction,
    merchant: Merchant,
    customer_user: User,
) -> None:
    stage_payment_completed_outbox(tx=tx, merchant=merchant, customer_user=customer_user)
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return
    flush_notification_outbox(transaction_id=tx.id)


def emit_payment_cancelled_notifications(
    *,
    tx: Transaction,
    merchant: Merchant,
    customer_user: User | None = None,
    cancelled_by_role: str = "customer",
) -> None:
    stage_payment_cancelled_outbox(
        tx=tx,
        merchant=merchant,
        customer_user=customer_user,
        cancelled_by_role=cancelled_by_role,
    )
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return
    flush_notification_outbox(transaction_id=tx.id)


def emit_fraud_alert_admin_notifications(alerts: list) -> None:
    stage_fraud_alert_admin_outbox(alerts)
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return
    flush_notification_outbox()


def count_unread_notifications(user_id: int, role: str) -> int:
    """Flush pending outbox for this user and return unread count strictly scoped by role."""
    if not is_stage4_schema_ready():
        return 0
    flush_notification_outbox(recipient_user_id=user_id, recipient_role=role)
    try:
        if hasattr(db.session, "execute"):
            stmt = select(func.count(Notification.id)).where(
                Notification.recipient_user_id == user_id,
                Notification.recipient_role == role,
                Notification.read_at.is_(None),
            )
            return int(db.session.execute(stmt).scalar_one() or 0)

        return (
            db.session.query(Notification)
            .filter(
                Notification.recipient_user_id == user_id,
                Notification.recipient_role == role,
                Notification.read_at.is_(None),
            )
            .count()
        )
    except SQLAlchemyError as exc:
        _handle_notification_db_failure("notification_unread_count", exc)
        if _is_missing_notification_schema_error(exc):
            return 0
        raise


def list_user_notifications_paginated(
    *,
    user_id: int,
    role: str,
    unread_only: bool = False,
    page: int = 1,
    per_page: int = 15,
) -> dict:
    """Flush pending outbox and return paginated notifications scoped to user & role."""
    page = max(1, int(page))
    per_page = min(50, max(1, int(per_page)))
    if not is_stage4_schema_ready():
        return {
            "items": [],
            "unread_count": 0,
            "total": 0,
            "page": 1,
            "per_page": per_page,
            "total_pages": 1,
            "schema_ready": False,
        }
    flush_notification_outbox(recipient_user_id=user_id, recipient_role=role)

    try:
        query = db.session.query(Notification).filter(
            Notification.recipient_user_id == user_id,
            Notification.recipient_role == role,
        )
        if unread_only:
            query = query.filter(Notification.read_at.is_(None))

        total = query.count()
        total_pages = max(1, ceil(total / per_page)) if total else 1
        current_page = min(page, total_pages)
        offset = (current_page - 1) * per_page
        rows = (
            query.order_by(Notification.created_at.desc(), Notification.id.desc())
            .offset(offset)
            .limit(per_page)
            .all()
        )
        unread_count = (
            db.session.query(Notification)
            .filter(
                Notification.recipient_user_id == user_id,
                Notification.recipient_role == role,
                Notification.read_at.is_(None),
            )
            .count()
        )

        return {
            "items": [row.to_dict() for row in rows],
            "unread_count": int(unread_count or 0),
            "total": total,
            "page": current_page,
            "per_page": per_page,
            "total_pages": total_pages,
            "schema_ready": True,
        }
    except SQLAlchemyError as exc:
        _handle_notification_db_failure("notification_list", exc)
        if _is_missing_notification_schema_error(exc):
            return {
                "items": [],
                "unread_count": 0,
                "total": 0,
                "page": 1,
                "per_page": per_page,
                "total_pages": 1,
                "schema_ready": False,
            }
        raise


def mark_notification_read(*, user_id: int, role: str, notification_id: int) -> Notification | None:
    """Mark one notification read strictly if owned by the requesting user + role."""
    require_stage4_schema("Notification read acknowledgement")
    notif = db.session.get(Notification, notification_id)
    if (
        notif is None
        or notif.recipient_user_id != user_id
        or notif.recipient_role != role
    ):
        return None
    if notif.read_at is None:
        notif.read_at = utc_now()
        db.session.commit()
    return notif


def mark_all_notifications_read(*, user_id: int, role: str) -> int:
    """Mark all unread notifications read for the requesting user + role."""
    require_stage4_schema("Notification read-all acknowledgement")
    now = utc_now()
    unread = (
        db.session.query(Notification)
        .filter(
            Notification.recipient_user_id == user_id,
            Notification.recipient_role == role,
            Notification.read_at.is_(None),
        )
        .all()
    )
    if not unread:
        return 0
    for item in unread:
        item.read_at = now
    db.session.commit()
    return len(unread)
