from sqlalchemy import CheckConstraint, Index, text

from app.extensions import db
from app.models.base import utc_now

VALID_LOGIN_EVENTS = (
    "login_success",
    "login_failure",
    "logout",
    "session_revoked",
)


class LoginHistory(db.Model):
    """Authentication event log (never stores OAuth codes, tokens, or secrets)."""

    __tablename__ = "login_history"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('login_success', 'login_failure', 'logout', 'session_revoked')",
            name="ck_login_history_event_type",
        ),
        CheckConstraint(
            "provider = 'google'",
            name="ck_login_history_provider",
        ),
        Index("ix_login_history_user_occurred", "user_id", "occurred_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    event_type = db.Column(db.String(32), nullable=False, index=True)
    provider = db.Column(
        db.String(20),
        nullable=False,
        default="google",
        server_default=text("'google'"),
    )
    occurred_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )
    failure_code = db.Column(db.String(64), nullable=True)
    ip_address = db.Column(db.String(45), nullable=True)
    user_agent = db.Column(db.String(255), nullable=True)

    user = db.relationship("User", back_populates="login_events")

