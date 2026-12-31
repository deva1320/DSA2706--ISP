from app.extensions import db
from app.models.base import utc_now


class UsedNonce(db.Model):
    """Replay-protection table enforcing PostgreSQL uniqueness on consumed nonces."""

    __tablename__ = "used_nonces"

    id = db.Column(db.Integer, primary_key=True)
    nonce = db.Column(db.String(128), unique=True, nullable=False, index=True)
    transaction_id = db.Column(
        db.Integer,
        db.ForeignKey("transactions.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    used_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    transaction = db.relationship("Transaction", back_populates="used_nonce")

