from app.extensions import db
from app.models.base import utc_now


class Merchant(db.Model):
    """Merchant profile linked to a user with role='merchant'."""

    __tablename__ = "merchants"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    merchant_name = db.Column(db.String(150), nullable=False)
    merchant_code = db.Column(db.String(64), unique=True, nullable=False, index=True)
    public_key = db.Column(db.Text, nullable=True)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )

    user = db.relationship("User", back_populates="merchant_profile")
    transactions = db.relationship(
        "Transaction", back_populates="merchant", lazy="dynamic"
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "merchant_name": self.merchant_name,
            "merchant_code": self.merchant_code,
            # SecurePay uses a platform-managed ECDSA P-256 signing registry (sp-ecdsa-p256-v1);
            # `public_key` / `has_merchant_public_key` stays optional for future per-merchant keys.
            "signing_key_mode": "platform_managed",
            "has_merchant_public_key": bool(self.public_key),
            "has_public_key": bool(self.public_key),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

