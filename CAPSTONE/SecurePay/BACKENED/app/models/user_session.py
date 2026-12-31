from app.extensions import db
from app.models.base import utc_now


class UserSession(db.Model):
    """Server-persisted application session storing only a SHA-256 token hash."""

    __tablename__ = "user_sessions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    session_token_hash = db.Column(
        db.String(64), unique=True, nullable=False, index=True
    )
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )
    last_seen_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )
    expires_at = db.Column(
        db.DateTime(timezone=True), nullable=False, index=True
    )
    revoked_at = db.Column(
        db.DateTime(timezone=True), nullable=True, index=True
    )
    logout_at = db.Column(db.DateTime(timezone=True), nullable=True)
    ip_address = db.Column(db.String(45), nullable=True)
    user_agent = db.Column(db.String(255), nullable=True)

    user = db.relationship("User", back_populates="sessions")

    def is_valid(self, now=None) -> bool:
        """Return True only when session is unrevoked, not logged out, and unexpired."""
        current = now or utc_now()
        if self.revoked_at is not None or self.logout_at is not None:
            return False
        expires = self.expires_at
        if expires is None:
            return False
        return expires > current

