import hmac
import secrets
from urllib.parse import urlparse

from flask import current_app, request, session

from app.utils.responses import error_response

STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def get_or_create_csrf_token() -> str:
    """Return the active session's CSRF token, creating one if needed."""
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def rotate_csrf_token() -> str:
    """Generate a fresh CSRF token after authentication state changes."""
    token = secrets.token_urlsafe(32)
    session["csrf_token"] = token
    return token


def validate_csrf_header() -> bool:
    """Validate X-CSRF-Token header against the session-bound CSRF token."""
    expected = session.get("csrf_token")
    provided = request.headers.get("X-CSRF-Token", "")
    if not expected or not provided:
        return False
    return hmac.compare_digest(str(expected), str(provided))


def validate_origin_if_present() -> bool:
    """Ensure Origin/Referer matches FRONTEND_ORIGIN when provided by a browser."""
    allowed_origin = current_app.config.get("FRONTEND_ORIGIN", "").rstrip("/")
    origin = request.headers.get("Origin")
    if origin:
        return origin.rstrip("/") == allowed_origin

    referer = request.headers.get("Referer")
    if referer:
        parsed_ref = urlparse(referer)
        ref_origin = f"{parsed_ref.scheme}://{parsed_ref.netloc}"
        return ref_origin.rstrip("/") == allowed_origin

    return True


def init_csrf_protection(app) -> None:
    """Enforce CSRF token and Origin checks on cookie-authenticated state-changing requests."""

    @app.before_request
    def _verify_csrf():
        if request.method not in STATE_CHANGING_METHODS:
            return None

        if not validate_origin_if_present():
            return error_response(
                code="INVALID_ORIGIN",
                message="Request origin is not permitted.",
                status=403,
            )

        if session.get("user_id") is None:
            return None

        if not validate_csrf_header():
            return error_response(
                code="CSRF_VALIDATION_FAILED",
                message="Missing or invalid CSRF token.",
                status=403,
            )
        return None
