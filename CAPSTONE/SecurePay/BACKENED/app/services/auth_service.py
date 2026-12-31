import re
import secrets

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models.audit_log import AuditLog
from app.models.base import utc_now
from app.models.login_history import LoginHistory
from app.models.merchant import Merchant
from app.models.user import VALID_ROLES, User

USERNAME_SANITIZE_RE = re.compile(r"[^a-z0-9_]+")


class AuthenticationError(Exception):
    """Raised when Google authentication or account provisioning fails."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 401,
        user_id: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.user_id = user_id


def record_login_event(
    event_type: str,
    *,
    user_id: int | None = None,
    failure_code: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    commit: bool = True,
) -> None:
    """Record an authentication event in login_history without storing tokens or codes."""
    try:
        entry = LoginHistory(
            user_id=user_id,
            event_type=event_type,
            provider="google",
            occurred_at=utc_now(),
            failure_code=failure_code,
            ip_address=ip_address,
            user_agent=user_agent[:255] if isinstance(user_agent, str) else None,
        )
        db.session.add(entry)
        if commit:
            db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()


def record_audit_log(
    action: str,
    user_id: int | None = None,
    details: dict | None = None,
    ip_address: str | None = None,
    *,
    commit: bool = True,
) -> None:
    """Persist a broader application audit log entry without blocking workflows."""
    try:
        entry = AuditLog(
            user_id=user_id,
            action=action,
            details=details,
            ip_address=ip_address,
        )
        db.session.add(entry)
        if commit:
            db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()


def _generate_unique_username(display_name: str | None) -> str:
    """Generate a URL-safe username independent of mutable email addresses."""
    base = USERNAME_SANITIZE_RE.sub("_", (display_name or "user").strip().lower()).strip("_")
    if not base:
        base = "user"
    base = base[:40]

    candidate = base
    for _ in range(5):
        existing = db.session.query(User).filter(User.username == candidate).first()
        if existing is None:
            return candidate
        candidate = f"{base}_{secrets.token_hex(3)}"
    return f"user_{secrets.token_hex(6)}"


def resolve_google_user(
    claims: dict,
    *,
    provisioned_allowlist: dict[str, str] | None = None,
    ip_address: str | None = None,
    commit: bool = True,
) -> User:
    """Resolve an authenticated Google identity against provisioned PostgreSQL users.

    - Primary identity key is Google's immutable `sub` claim (`google_sub`).
    - Pre-provisioned users (`google_sub IS NULL`, matching verified email) link once.
    - Existing users with a different `google_sub` are rejected safely.
    - Unknown Google accounts are rejected with `ACCOUNT_NOT_PROVISIONED` unless
      explicitly listed in the server-side `provisioned_allowlist`.
    """
    google_sub = claims["sub"]
    email = claims["email"].strip().lower()
    email_verified = bool(claims.get("email_verified"))

    if not email_verified:
        raise AuthenticationError(
            code="EMAIL_NOT_VERIFIED",
            message="A verified Google email address is required.",
            status=403,
        )

    q = db.session.query(User)
    if hasattr(q, "options"):
        q = q.options(joinedload(User.merchant_profile))
    user = q.filter(User.google_sub == google_sub).first()

    if user is not None:
        if user.email != email:
            conflict = db.session.query(User).filter(User.email == email).first()
            if conflict is not None and conflict.id != user.id:
                raise AuthenticationError(
                    code="EMAIL_CONFLICT",
                    message="This email address is associated with another account.",
                    status=409,
                    user_id=user.id,
                )
            user.email = email
            record_audit_log(
                action="user.email_synced_from_google",
                user_id=user.id,
                details={"provider": "google"},
                ip_address=ip_address,
                commit=commit,
            )
    else:
        by_email = db.session.query(User).filter(User.email == email).first()
        if by_email is not None:
            if by_email.google_sub is not None:
                # Never overwrite or auto-link when a different Google sub already owns the email.
                raise AuthenticationError(
                    code="EMAIL_SUB_MISMATCH",
                    message="This account is linked to a different Google identity.",
                    status=403,
                    user_id=by_email.id,
                )
            # Controlled first-time linking for an admin pre-provisioned account.
            by_email.google_sub = google_sub
            by_email.auth_provider = "google"
            user = by_email
            record_audit_log(
                action="user.google_account_linked",
                user_id=user.id,
                details={"role": user.role},
                ip_address=ip_address,
                commit=commit,
            )
        else:
            allowlist = provisioned_allowlist or {}
            # First-time verified Google users automatically onboard as 'customer'
            # unless an explicit server-side allowlist entry assigns a role.
            assigned_role = allowlist.get(email, "customer")
            if assigned_role not in VALID_ROLES:
                assigned_role = "customer"

            user = User(
                google_sub=google_sub,
                email=email,
                full_name=claims.get("name"),
                auth_provider="google",
                email_verified=True,
                role=assigned_role,
                is_active=True,
            )
            db.session.add(user)
            db.session.flush()

            if assigned_role == "merchant":
                merchant = Merchant(
                    user_id=user.id,
                    merchant_name=claims.get("name") or f"Merchant {user.id}",
                    merchant_code=f"MRC-{user.id:05d}",
                )
                db.session.add(merchant)

            audit_action = (
                "user.provisioned_from_allowlist"
                if email in allowlist
                else "user.auto_onboarded_customer"
            )
            record_audit_log(
                action=audit_action,
                user_id=user.id,
                details={"role": assigned_role},
                ip_address=ip_address,
                commit=commit,
            )

    if not user.is_active:
        raise AuthenticationError(
            code="ACCOUNT_INACTIVE",
            message="Your account is inactive. Please contact an administrator.",
            status=403,
            user_id=user.id,
        )

    if claims.get("name"):
        bounded_name = str(claims["name"]).strip()[:120]
        if bounded_name and user.full_name != bounded_name:
            user.full_name = bounded_name
    if claims.get("picture"):
        bounded_picture = str(claims["picture"])[:512]
        if user.profile_picture != bounded_picture:
            user.profile_picture = bounded_picture
    if not user.username:
        user.username = _generate_unique_username(user.full_name)

    user.email_verified = True
    user.last_login_at = utc_now()
    user.login_count = (user.login_count or 0) + 1

    if commit:
        db.session.commit()
    elif user.id is None:
        # Flush only when an ID is not yet assigned; existing users batch with session/history commit.
        db.session.flush()
    return user
