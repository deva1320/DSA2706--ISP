import hashlib
import secrets
import time
from datetime import timedelta
from functools import wraps

from flask import current_app, g, session
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models.base import utc_now
from app.models.login_history import LoginHistory
from app.models.user import User
from app.models.user_session import UserSession
from app.security.csrf import rotate_csrf_token
from app.services.db_resilience import (
    DatabaseUnavailableError,
    classify_db_exception,
    log_db_diagnostic,
    reset_db_session_and_pool,
    run_with_db_retry,
)
from app.utils.responses import error_response


def hash_session_token(raw_token: str) -> str:
    """Return a SHA-256 hex digest so raw session tokens are never persisted in DB."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


_LAST_SEEN_THROTTLE = timedelta(minutes=5)


def apply_server_session_cookie(user_id: int, raw_token: str) -> str:
    """Apply authenticated session keys and fresh CSRF token onto Flask session cookie."""
    session.clear()
    session.permanent = True
    session["user_id"] = user_id
    session["session_token"] = raw_token
    return rotate_csrf_token()


def create_server_session(
    user: User,
    ip_address: str | None = None,
    user_agent: str | None = None,
    *,
    commit: bool = True,
    apply_flask_session: bool = True,
) -> str:
    """Create a persisted server-side session and optionally write the Flask cookie."""
    now = utc_now()
    lifetime = current_app.config["PERMANENT_SESSION_LIFETIME"]
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_session_token(raw_token)

    truncated_ua = user_agent[:255] if isinstance(user_agent, str) else None
    user_session = UserSession(
        user_id=user.id,
        session_token_hash=token_hash,
        created_at=now,
        last_seen_at=now,
        expires_at=now + lifetime,
        ip_address=ip_address,
        user_agent=truncated_ua,
    )
    db.session.add(user_session)
    if commit:
        db.session.commit()

    if not apply_flask_session:
        return raw_token

    return apply_server_session_cookie(user.id, raw_token)


def revoke_session_record(
    user_session: UserSession,
    *,
    is_logout: bool = False,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> None:
    """Revoke a specific server-side session and record the authentication event."""
    now = utc_now()
    user_session.revoked_at = now
    if is_logout:
        user_session.logout_at = now

    event_type = "logout" if is_logout else "session_revoked"
    db.session.add(
        LoginHistory(
            user_id=user_session.user_id,
            event_type=event_type,
            provider="google",
            occurred_at=now,
            ip_address=ip_address,
            user_agent=user_agent[:255] if isinstance(user_agent, str) else None,
        )
    )
    db.session.commit()


def revoke_all_user_sessions(user_id: int) -> int:
    """Invalidate every active server-side session belonging to user_id."""
    now = utc_now()
    active_sessions = (
        db.session.query(UserSession)
        .filter(
            UserSession.user_id == user_id,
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
                user_id=user_id,
                event_type="session_revoked",
                provider="google",
                occurred_at=now,
            )
        )
    db.session.commit()
    return len(active_sessions)


def get_current_user_and_session() -> tuple[User | None, UserSession | None]:
    """Validate both the persisted server session and the user's active DB status."""
    t0 = time.perf_counter()
    user_id = session.get("user_id")
    raw_token = session.get("session_token")
    if not user_id or not raw_token:
        g.auth_session_lookup_ms = 0.0
        return None, None

    token_hash = hash_session_token(str(raw_token))

    def _fetch_session():
        q = db.session.query(UserSession)
        if hasattr(q, "options"):
            q = q.options(joinedload(UserSession.user).joinedload(User.merchant_profile))
        return q.filter(
            UserSession.session_token_hash == token_hash,
            UserSession.user_id == user_id,
        ).first()

    try:
        user_session = run_with_db_retry(
            _fetch_session,
            operation="session_lookup",
            max_attempts=2,
        )
    except SQLAlchemyError as exc:
        # Preserve browser session state during transient DB/network outages.
        raise DatabaseUnavailableError(classify_db_exception(exc)) from exc

    if user_session is None or not user_session.is_valid():
        session.clear()
        return None, None

    try:
        user = (
            user_session.user
            if getattr(user_session, "user", None) is not None
            else run_with_db_retry(
                lambda: db.session.get(User, user_id),
                operation="session_user_fallback",
                max_attempts=2,
            )
        )
    except SQLAlchemyError as exc:
        raise DatabaseUnavailableError(classify_db_exception(exc)) from exc

    if user is None or not user.is_active:
        session.clear()
        return None, None

    now = utc_now()
    if user_session.last_seen_at is None or (now - user_session.last_seen_at) >= _LAST_SEEN_THROTTLE:
        try:
            user_session.last_seen_at = now
            db.session.commit()
        except SQLAlchemyError as exc:
            diag = classify_db_exception(exc)
            reset_db_session_and_pool(dispose_pool=diag.is_transient)
            log_db_diagnostic("session_last_seen_update", diag)

    g.auth_session_lookup_ms = (time.perf_counter() - t0) * 1000.0
    return user, user_session


def get_current_user() -> User | None:
    """Return the authenticated active User from PostgreSQL, or None."""
    user, _ = get_current_user_and_session()
    return user


def login_required(fn):
    """Require an active, unrevoked server-side session."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        user, user_session = get_current_user_and_session()
        if user is None or user_session is None:
            return error_response(
                code="UNAUTHENTICATED",
                message="Authentication is required.",
                status=401,
            )
        g.current_user = user
        g.current_session = user_session
        return fn(*args, **kwargs)

    return wrapper


def roles_required(*allowed_roles: str):
    """Require an authenticated user whose database role is in allowed_roles."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user, user_session = get_current_user_and_session()
            if user is None or user_session is None:
                return error_response(
                    code="UNAUTHENTICATED",
                    message="Authentication is required.",
                    status=401,
                )
            if user.role not in allowed_roles:
                return error_response(
                    code="FORBIDDEN",
                    message="You do not have permission to access this resource.",
                    status=403,
                )
            g.current_user = user
            g.current_session = user_session
            return fn(*args, **kwargs)

        return wrapper

    return decorator
