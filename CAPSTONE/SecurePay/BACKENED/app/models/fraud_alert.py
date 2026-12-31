from sqlalchemy import CheckConstraint, Index

from app.extensions import db
from app.models.base import utc_now

VALID_ALERT_SEVERITIES = ("low", "medium", "high", "critical")
VALID_ALERT_STATUSES = ("open", "reviewed", "investigating", "resolved", "dismissed")


class FraudAlert(db.Model):
    """Security and fraud alert records linked to suspicious QR activity."""

    __tablename__ = "fraud_alerts"
    __table_args__ = (
        CheckConstraint(
            "severity IN ('low', 'medium', 'high', 'critical')",
            name="ck_fraud_alerts_valid_severity",
        ),
        CheckConstraint(
            "status IN ('open', 'reviewed', 'investigating', 'resolved', 'dismissed')",
            name="ck_fraud_alerts_valid_status",
        ),
        Index("ix_fraud_alerts_status_created", "status", "created_at"),
        Index("ix_fraud_alerts_user_created", "user_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    transaction_id = db.Column(
        db.Integer,
        db.ForeignKey("transactions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    merchant_id = db.Column(
        db.Integer,
        db.ForeignKey("merchants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    alert_type = db.Column(db.String(64), nullable=False, index=True)
    description = db.Column(db.Text, nullable=False)
    severity = db.Column(db.String(20), nullable=False, default="medium")
    status = db.Column(db.String(20), nullable=False, default="open", index=True)
    reviewed_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )

    transaction = db.relationship("Transaction", back_populates="fraud_alerts")
