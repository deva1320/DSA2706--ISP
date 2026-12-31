from decimal import Decimal, InvalidOperation

from sqlalchemy import CheckConstraint, Index
from sqlalchemy.orm import validates

from app.extensions import db
from app.models.base import utc_now

VALID_TRANSACTION_STATUSES = (
    "pending",
    "verified",
    "completed",
    "cancelled",
    "expired",
    "failed",
    "flagged",
)


class Transaction(db.Model):
    """Signed QR payment request and simulated verification record."""

    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_transactions_amount_positive"),
        CheckConstraint("char_length(currency) = 3", name="ck_transactions_currency_len"),
        CheckConstraint(
            "status IN ('pending', 'verified', 'completed', 'cancelled', 'expired', 'failed', 'flagged')",
            name="ck_transactions_valid_status",
        ),
        Index("ix_transactions_merchant_created", "merchant_id", "created_at"),
        Index("ix_transactions_customer_verified", "customer_id", "verified_at"),
        Index("ix_transactions_customer_completed", "customer_id", "completed_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.String(64), unique=True, nullable=True, index=True)
    merchant_id = db.Column(
        db.Integer,
        db.ForeignKey("merchants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    customer_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False, default="INR")
    description = db.Column(db.String(140), nullable=True)
    nonce = db.Column(db.String(128), unique=True, nullable=False, index=True)
    key_id = db.Column(db.String(64), nullable=True)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    verified_at = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    cancelled_at = db.Column(db.DateTime(timezone=True), nullable=True)
    hidden_by_customer_at = db.Column(db.DateTime(timezone=True), nullable=True)
    challenge_token_hash = db.Column(db.String(64), nullable=True)
    challenge_expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    signature = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(32), nullable=False, default="pending", index=True)

    merchant = db.relationship("Merchant", back_populates="transactions")
    customer = db.relationship("User", foreign_keys=[customer_id])
    used_nonce = db.relationship(
        "UsedNonce", back_populates="transaction", uselist=False
    )
    fraud_alerts = db.relationship(
        "FraudAlert", back_populates="transaction", lazy="dynamic"
    )

    @validates("amount")
    def validate_amount(self, _key: str, value) -> Decimal:
        """Ensure monetary amounts are valid, finite, and strictly positive."""
        if value is None or isinstance(value, bool):
            raise ValueError("Amount must be a valid positive number.")
        try:
            dec = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError("Amount must be a valid decimal value.") from exc
        if not dec.is_finite() or dec <= Decimal("0"):
            raise ValueError("Amount must be greater than zero.")
        return dec.quantize(Decimal("0.01"))

    @validates("currency")
    def validate_currency(self, _key: str, value: str) -> str:
        if not isinstance(value, str) or len(value.strip()) != 3:
            raise ValueError("Currency must be a 3-letter ISO code.")
        return value.strip().upper()
