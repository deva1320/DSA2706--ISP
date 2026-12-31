from app.extensions import db
from sqlalchemy.exc import SQLAlchemyError
from app.models.audit_log import AuditLog
from app.models.base import utc_now
from app.models.login_history import LoginHistory
from app.models.merchant import Merchant
from app.models.user import VALID_ROLES, User
from app.models.user_session import UserSession
from app.security.auth import revoke_all_user_sessions
from app.services.auth_service import record_audit_log

CONVERTIBLE_ROLES = ("customer", "merchant")


class RoleConversionError(Exception):
    """Raised when an admin role conversion request is invalid or disallowed."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class MerchantProfileError(Exception):
    """Raised when a merchant profile update fails validation or ownership rules."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def update_merchant_business_name(
    *,
    merchant_user: User,
    raw_name,
    forbidden_fields_present: tuple[str, ...] = (),
    ip_address: str | None = None,
) -> tuple[Merchant, str, bool]:
    """Update only the authenticated merchant's business name with audit logging."""
    if merchant_user is None or not merchant_user.is_active or merchant_user.role != "merchant":
        raise MerchantProfileError(
            code="FORBIDDEN",
            message="Only an active merchant account may update its business profile.",
            status=403,
        )

    if forbidden_fields_present:
        raise MerchantProfileError(
            code="VALIDATION_ERROR",
            message="Merchant code and account identifiers are read-only and cannot be modified.",
            status=400,
        )

    if not isinstance(raw_name, str):
        raise MerchantProfileError(
            code="VALIDATION_ERROR",
            message="Business name is required.",
            status=400,
        )

    cleaned = " ".join(raw_name.strip().split())
    if len(cleaned) < 2 or len(cleaned) > 150:
        raise MerchantProfileError(
            code="VALIDATION_ERROR",
            message="Business name must be between 2 and 150 characters.",
            status=400,
        )

    if any(ord(ch) < 32 for ch in cleaned) or "<" in cleaned or ">" in cleaned:
        raise MerchantProfileError(
            code="VALIDATION_ERROR",
            message="Business name contains invalid characters.",
            status=400,
        )

    merchant = merchant_user.merchant_profile or (
        db.session.query(Merchant).filter(Merchant.user_id == merchant_user.id).first()
    )
    if merchant is None:
        raise MerchantProfileError(
            code="MERCHANT_PROFILE_MISSING",
            message="No merchant profile is associated with this account.",
            status=404,
        )

    previous_name = merchant.merchant_name
    if cleaned == previous_name:
        return merchant, previous_name, False

    try:
        merchant.merchant_name = cleaned
        db.session.add(
            AuditLog(
                user_id=merchant_user.id,
                action="merchant.profile_updated",
                details={
                    "merchant_id": merchant.id,
                    "merchant_code": merchant.merchant_code,
                    "changed_fields": ["merchant_name"],
                    "previous_merchant_name": previous_name,
                    "new_merchant_name": cleaned,
                },
                ip_address=ip_address,
            )
        )
        db.session.commit()
    except SQLAlchemyError as exc:
        db.session.rollback()
        raise MerchantProfileError(
            code="DATABASE_ERROR",
            message="Unable to update merchant profile due to a database error.",
            status=503,
        ) from exc

    return merchant, previous_name, True


def provision_google_user(
    *,
    email: str,
    role: str,
    full_name: str | None = None,
    is_active: bool = True,
    merchant_name: str | None = None,
    merchant_code: str | None = None,
) -> User:
    """Pre-provision a Google-only user account with a server-assigned role.

    `google_sub` remains unset until the user completes their first verified
    Google Sign-In, at which point it binds once and becomes immutable.
    """
    normalized_role = (role or "").strip().lower()
    if normalized_role not in VALID_ROLES:
        raise ValueError(f"Role must be one of: {', '.join(VALID_ROLES)}.")

    normalized_email = (email or "").strip().lower()
    if not normalized_email or "@" not in normalized_email:
        raise ValueError("A valid email address is required.")

    existing = db.session.query(User).filter(User.email == normalized_email).first()
    if existing is not None:
        raise ValueError(f"A user with email '{normalized_email}' already exists.")

    cleaned_name = (
        full_name.strip() if isinstance(full_name, str) and full_name.strip() else None
    )

    user = User(
        full_name=cleaned_name,
        email=normalized_email,
        auth_provider="google",
        email_verified=False,
        role=normalized_role,
        is_active=is_active,
        login_count=0,
    )
    db.session.add(user)
    db.session.flush()

    if normalized_role == "merchant":
        code = (merchant_code or f"MRC-{user.id:05d}").strip().upper()
        name = (merchant_name or cleaned_name or f"Merchant {user.id}").strip()
        merchant = Merchant(
            user_id=user.id,
            merchant_name=name,
            merchant_code=code,
        )
        db.session.add(merchant)

    db.session.commit()
    record_audit_log(
        action="user.provisioned_cli",
        user_id=user.id,
        details={"role": normalized_role},
    )
    return user


def promote_user_to_admin(
    email: str,
    *,
    reason: str | None = None,
) -> tuple[User, str]:
    """Transactionally promote an existing active user to the 'admin' role.

    Preserves the existing user record, `google_sub`, and all other users,
    and writes the role transition to `audit_logs` within the same transaction.
    """
    normalized_email = (email or "").strip().lower()
    if not normalized_email or "@" not in normalized_email:
        raise ValueError("A valid email address is required.")

    user = db.session.query(User).filter(User.email == normalized_email).first()
    if user is None:
        raise ValueError(f"No user found for email '{normalized_email}'.")

    if not user.is_active:
        raise ValueError(
            f"Cannot promote inactive user '{normalized_email}'. Reactivate the account first."
        )

    previous_role = user.role
    if previous_role == "admin":
        raise ValueError(f"User '{normalized_email}' already has role 'admin'.")

    cleaned_reason = (
        reason.strip()[:200]
        if isinstance(reason, str) and reason.strip()
        else "explicit_cli_promotion"
    )

    try:
        user.role = "admin"
        db.session.add(
            AuditLog(
                user_id=user.id,
                action="user.role_promoted",
                details={
                    "previous_role": previous_role,
                    "new_role": "admin",
                    "google_sub_preserved": bool(user.google_sub),
                    "reason": cleaned_reason,
                },
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return user, previous_role


def convert_user_role(
    *,
    actor_user: User,
    target_user_id: int,
    new_role: str,
    reason: str | None = None,
    merchant_name: str | None = None,
    ip_address: str | None = None,
) -> tuple[User, str, int]:
    """Admin-controlled transactional conversion between 'customer' and 'merchant'.

    - Rejects non-admin actors, admin targets, self-modification, and invalid roles.
    - Preserves google_sub, email, and existing Merchant records for FK integrity.
    - Revokes active sessions for the target user and logs the transition to audit_logs
      inside one atomic database transaction.
    """
    if actor_user is None or actor_user.role != "admin" or not actor_user.is_active:
        raise RoleConversionError(
            code="FORBIDDEN",
            message="Only an active administrator may change user roles.",
            status=403,
        )

    normalized_role = (new_role or "").strip().lower()
    if normalized_role not in CONVERTIBLE_ROLES:
        raise RoleConversionError(
            code="INVALID_TARGET_ROLE",
            message="Role conversion only supports 'customer' and 'merchant'.",
            status=400,
        )

    target_user = db.session.get(User, target_user_id)
    if target_user is None:
        raise RoleConversionError(
            code="USER_NOT_FOUND",
            message="Target user account was not found.",
            status=404,
        )

    if target_user.id == actor_user.id or target_user.role == "admin":
        raise RoleConversionError(
            code="ADMIN_ROLE_PROTECTED",
            message="Administrator accounts cannot be converted via user role management.",
            status=403,
        )

    if not target_user.is_active:
        raise RoleConversionError(
            code="ACCOUNT_INACTIVE",
            message="Cannot change the role of an inactive user account.",
            status=400,
        )

    previous_role = target_user.role
    if previous_role == normalized_role:
        raise RoleConversionError(
            code="ROLE_UNCHANGED",
            message=f"User already has the '{normalized_role}' role.",
            status=400,
        )

    cleaned_reason = (
        reason.strip()[:200]
        if isinstance(reason, str) and reason.strip()
        else "admin_role_conversion"
    )

    now = utc_now()
    try:
        target_user.role = normalized_role

        if normalized_role == "merchant":
            existing_merchant = target_user.merchant_profile or (
                db.session.query(Merchant)
                .filter(Merchant.user_id == target_user.id)
                .first()
            )
            if existing_merchant is None:
                cleaned_merchant_name = (
                    merchant_name.strip()[:150]
                    if isinstance(merchant_name, str) and merchant_name.strip()
                    else (target_user.full_name or f"Merchant {target_user.id}")
                )
                db.session.add(
                    Merchant(
                        user_id=target_user.id,
                        merchant_name=cleaned_merchant_name,
                        merchant_code=f"MRC-{target_user.id:05d}",
                    )
                )
            elif isinstance(merchant_name, str) and merchant_name.strip():
                existing_merchant.merchant_name = merchant_name.strip()[:150]

        active_sessions = (
            db.session.query(UserSession)
            .filter(
                UserSession.user_id == target_user.id,
                UserSession.revoked_at.is_(None),
                UserSession.logout_at.is_(None),
            )
            .all()
        )
        for sess in active_sessions:
            sess.revoked_at = now

        if active_sessions:
            db.session.add(
                LoginHistory(
                    user_id=target_user.id,
                    event_type="session_revoked",
                    provider="google",
                    occurred_at=now,
                )
            )

        db.session.add(
            AuditLog(
                user_id=actor_user.id,
                action="admin.user_role_changed",
                details={
                    "actor_user_id": actor_user.id,
                    "actor_email": actor_user.email,
                    "target_user_id": target_user.id,
                    "target_email": target_user.email,
                    "previous_role": previous_role,
                    "new_role": normalized_role,
                    "reason": cleaned_reason,
                    "revoked_sessions": len(active_sessions),
                },
                ip_address=ip_address,
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return target_user, previous_role, len(active_sessions)


def deactivate_user_account(email: str) -> tuple[User, int]:
    """Deactivate a user account and revoke all active server sessions."""
    normalized_email = (email or "").strip().lower()
    user = db.session.query(User).filter(User.email == normalized_email).first()
    if user is None:
        raise ValueError(f"No user found for email '{normalized_email}'.")

    user.is_active = False
    db.session.commit()
    revoked_count = revoke_all_user_sessions(user.id)
    record_audit_log(
        action="user.deactivated",
        user_id=user.id,
        details={"revoked_sessions": revoked_count},
    )
    return user, revoked_count
