from sqlalchemy import CheckConstraint, text

from app.extensions import db
from app.models.base import utc_now

VALID_ROLES = ("merchant", "customer", "admin")


class User(db.Model):
    """Google-authenticated user account with server-enforced RBAC."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('merchant', 'customer', 'admin')",
            name="ck_users_valid_role",
        ),
        CheckConstraint(
            "auth_provider = 'google'",
            name="ck_users_google_provider",
        ),
        CheckConstraint(
            "login_count >= 0",
            name="ck_users_login_count_nonnegative",
        ),
        CheckConstraint(
            "(last_login_at IS NULL) OR (google_sub IS NOT NULL)",
            name="ck_users_google_sub_on_login",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    # Nullable only while pre-provisioned before first Google Sign-In;
    # enforced non-null on login via PostgreSQL check constraint.
    google_sub = db.Column(db.String(255), unique=True, nullable=True, index=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=True)
    username = db.Column(db.String(64), unique=True, nullable=True, index=True)
    profile_picture = db.Column(db.String(512), nullable=True)
    auth_provider = db.Column(
        db.String(20),
        nullable=False,
        default="google",
        server_default=text("'google'"),
    )
    email_verified = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    role = db.Column(db.String(20), nullable=False, index=True)
    is_active = db.Column(
        db.Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
    last_login_at = db.Column(db.DateTime(timezone=True), nullable=True)
    login_count = db.Column(
        db.Integer, nullable=False, default=0, server_default=text("0")
    )

    merchant_profile = db.relationship(
        "Merchant",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )
    sessions = db.relationship(
        "UserSession",
        back_populates="user",
        lazy="dynamic",
        cascade="all, delete-orphan",
    )
    login_events = db.relationship(
        "LoginHistory",
        back_populates="user",
        lazy="dynamic",
    )
    audit_logs = db.relationship("AuditLog", back_populates="user", lazy="dynamic")

    def to_dict(self) -> dict:
        """Serialize non-sensitive user fields for API responses."""
        return {
            "id": self.id,
            "full_name": self.full_name,
            "username": self.username,
            "email": self.email,
            "profile_picture": self.profile_picture,
            "role": self.role,
            "email_verified": self.email_verified,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_login_at": (
                self.last_login_at.isoformat() if self.last_login_at else None
            ),
        }
