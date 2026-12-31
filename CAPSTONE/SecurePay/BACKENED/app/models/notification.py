from sqlalchemy import CheckConstraint, Index

from app.extensions import db
from app.models.base import utc_now

VALID_NOTIFICATION_EVENT_TYPES = (
    "payment_completed_customer",
    "payment_cancelled_customer",
    "payment_received_merchant",
    "payment_cancelled_merchant",
    "security_fraud_alert",
)

VALID_OUTBOX_STATUSES = ("pending", "delivered", "failed")


class Notification(db.Model):
    """Persistent, role-scoped notification record linked to committed events."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "recipient_role IN ('customer', 'merchant', 'admin')",
            name="ck_notifications_valid_role",
        ),
        Index(
            "ix_notifications_recipient_role_created",
            "recipient_user_id",
            "recipient_role",
            "created_at",
        ),
        Index(
            "ix_notifications_recipient_read",
            "recipient_user_id",
            "recipient_role",
            "read_at",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    recipient_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    recipient_role = db.Column(db.String(20), nullable=False)
    event_type = db.Column(db.String(64), nullable=False, index=True)
    title = db.Column(db.String(140), nullable=False)
    message = db.Column(db.String(400), nullable=False)
    transaction_id = db.Column(
        db.Integer,
        db.ForeignKey("transactions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    fraud_alert_id = db.Column(
        db.Integer,
        db.ForeignKey("fraud_alerts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    dedupe_key = db.Column(db.String(160), unique=True, nullable=False, index=True)
    read_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "recipient_user_id": self.recipient_user_id,
            "recipient_role": self.recipient_role,
            "event_type": self.event_type,
            "title": self.title,
            "message": self.message,
            "transaction_id": self.transaction_id,
            "fraud_alert_id": self.fraud_alert_id,
            "read_at": self.read_at.isoformat() if self.read_at else None,
            "is_read": self.read_at is not None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class NotificationOutbox(db.Model):
    """Durable transactional outbox ensuring notifications survive post-commit failures."""

    __tablename__ = "notification_outbox"
    __table_args__ = (
        CheckConstraint(
            "recipient_role IN ('customer', 'merchant', 'admin')",
            name="ck_notification_outbox_valid_role",
        ),
        CheckConstraint(
            "status IN ('pending', 'delivered', 'failed')",
            name="ck_notification_outbox_valid_status",
        ),
        Index(
            "ix_notification_outbox_recipient_status",
            "recipient_user_id",
            "recipient_role",
            "status",
        ),
        Index(
            "ix_notification_outbox_status_created",
            "status",
            "created_at",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    recipient_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    recipient_role = db.Column(db.String(20), nullable=False)
    event_type = db.Column(db.String(64), nullable=False, index=True)
    title = db.Column(db.String(140), nullable=False)
    message = db.Column(db.String(400), nullable=False)
    transaction_id = db.Column(
        db.Integer,
        db.ForeignKey("transactions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    fraud_alert_id = db.Column(
        db.Integer,
        db.ForeignKey("fraud_alerts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    dedupe_key = db.Column(db.String(160), unique=True, nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    last_error = db.Column(db.String(200), nullable=True)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )
    delivered_at = db.Column(db.DateTime(timezone=True), nullable=True)
