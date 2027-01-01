import hmac
import re
import secrets
import time
from urllib.parse import urlencode

from flask import Blueprint, current_app, g, make_response, redirect, request, session
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.security.auth import (
    apply_server_session_cookie,
    create_server_session,
    login_required,
    revoke_session_record,
)
from app.security.csrf import get_or_create_csrf_token
from app.security.rate_limit import oauth_rate_limiter
from app.services.auth_service import (
    AuthenticationError,
    record_login_event,
    resolve_google_user,
)
from app.services.db_resilience import (
    classify_db_exception,
    ensure_db_connection_ready,
    reset_db_session_and_pool,
)
from app.services.notification_service import count_unread_notifications
from app.services.schema_readiness import get_stage4_schema_readiness
from app.services.google_oidc import (
    GoogleOIDCError,
    build_google_authorization_url,
    exchange_code_for_tokens,
    generate_oidc_request_params,
    get_last_oidc_metrics,
    verify_google_id_token,
)
from app.utils.responses import error_response, success_response
from config import validate_google_oauth_config

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")

_CORRELATION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,48}$")


def _normalize_correlation_id(candidate: str | None) -> str:
    if isinstance(candidate, str):
        cleaned = candidate.strip()
        if _CORRELATION_ID_RE.match(cleaned):
            return cleaned
    return f"sp_{secrets.token_hex(6)}"

FRONTEND_ERROR_CODE_MAP = {
    "ACCOUNT_NOT_PROVISIONED": "account_not_provisioned",
    "ACCOUNT_INACTIVE": "account_inactive",
    "EMAIL_NOT_VERIFIED": "email_not_verified",
    "EMAIL_SUB_MISMATCH": "account_conflict",
    "EMAIL_CONFLICT": "account_conflict",
    "INVALID_OAUTH_STATE": "invalid_oauth_state",
    "INVALID_OAUTH_NONCE": "invalid_oauth_state",
    "INVALID_ID_TOKEN": "google_verification_failed",
    "OIDC_JWKS_UNAVAILABLE": "google_verification_failed",
    "OAUTH_INVALID_RESPONSE": "google_verification_failed",
    "OAUTH_MISSING_ID_TOKEN": "google_verification_failed",
    "MISSING_GOOGLE_SUB": "google_verification_failed",
    "OAUTH_TOKEN_EXCHANGE_FAILED": "google_auth_failed",
    "OAUTH_UNEXPECTED_ERROR": "google_auth_failed",
    "OAUTH_PROVIDER_ERROR": "google_auth_cancelled",
    "DATABASE_ERROR": "database_unavailable",
    "SESSION_ERROR": "session_creation_failed",
}


def _log_oauth_callback_failure(
    stage: str,
    *,
    code: str,
    cid: str = "unavailable",
    exc: Exception | None = None,
    detail: str | None = None,
    elapsed_ms: float | None = None,
) -> None:
    """Log sanitized callback failure stage, correlation ID, and exception types without secrets."""
    exc_type = type(exc).__name__ if exc is not None else "None"
    orig_exc = getattr(exc, "orig", None)
    orig_type = type(orig_exc).__name__ if orig_exc is not None else None
    parts = [f"cid={cid}", f"stage={stage}", f"code={code}", f"exc_type={exc_type}"]
    if orig_type:
        parts.append(f"orig_type={orig_type}")
    if detail:
        parts.append(f"detail={detail}")
    if elapsed_ms is not None:
        parts.append(f"elapsed_ms={elapsed_ms:.2f}")
    current_app.logger.warning("Google OAuth callback failed: %s", " ".join(parts))


def _frontend_error_redirect(code: str):
    frontend_origin = current_app.config["FRONTEND_ORIGIN"].rstrip("/")
    safe_code = FRONTEND_ERROR_CODE_MAP.get(code, "google_auth_failed")
    query = urlencode({"error": safe_code})
    return redirect(f"{frontend_origin}/login?{query}", code=302)


def _frontend_success_redirect():
    frontend_origin = current_app.config["FRONTEND_ORIGIN"].rstrip("/")
    return redirect(f"{frontend_origin}/auth/callback", code=302)


@auth_bp.get("/csrf")
def get_csrf_token():
    """Issue or return the session-bound CSRF token."""
    token = get_or_create_csrf_token()
    return success_response(data={"csrf_token": token}, status=200)


@auth_bp.get("/google/login")
def google_login():
    """Initiate Google OpenID Connect Authorization Code + PKCE flow."""
    t_start = time.perf_counter()
    cid = _normalize_correlation_id(request.args.get("cid"))
    client_ip = request.remote_addr or "unknown"
    if not oauth_rate_limiter.allow(f"login:{client_ip}"):
        return error_response(
            code="RATE_LIMITED",
            message="Too many sign-in attempts. Please wait a moment and try again.",
            status=429,
        )

    try:
        validate_google_oauth_config(
            current_app.config,
            require_https=not current_app.debug and not current_app.testing,
        )
    except RuntimeError as exc:
        return error_response(
            code="OAUTH_NOT_CONFIGURED",
            message=str(exc),
            status=503,
        )

    params = generate_oidc_request_params()
    session["oauth_state"] = params["state"]
    session["oauth_nonce"] = params["nonce"]
    session["oauth_code_verifier"] = params["code_verifier"]
    session["oauth_cid"] = cid

    auth_url = build_google_authorization_url(
        client_id=current_app.config["GOOGLE_CLIENT_ID"],
        redirect_uri=current_app.config["GOOGLE_REDIRECT_URI"],
        state=params["state"],
        nonce=params["nonce"],
        code_challenge=params["code_challenge"],
    )
    init_ms = (time.perf_counter() - t_start) * 1000.0
    current_app.logger.info(
        "OAuth timing cid=%s stage=login_init init_ms=%.2f",
        cid,
        init_ms,
    )
    response = make_response(redirect(auth_url, code=302))
    response.headers["X-Auth-Correlation-Id"] = cid
    response.headers["Server-Timing"] = f"oauth_init;dur={init_ms:.2f}"
    return response


@auth_bp.get("/google/callback")
def google_callback():
    """Validate Google OIDC callback, enforce provisioning, and create app session."""
    t_cb_start = time.perf_counter()
    raw_cid = session.pop("oauth_cid", None)
    cid = (
        raw_cid.strip()
        if isinstance(raw_cid, str) and _CORRELATION_ID_RE.match(raw_cid.strip())
        else "unavailable"
    )
    client_ip = request.remote_addr or "unknown"
    user_agent = request.headers.get("User-Agent")

    current_app.logger.info(
        "OAuth timing cid=%s stage=callback_enter elapsed_ms=%.2f has_session_state=%s",
        cid,
        (time.perf_counter() - t_cb_start) * 1000.0,
        bool(session.get("oauth_state")),
    )

    if not oauth_rate_limiter.allow(f"callback:{client_ip}"):
        _log_oauth_callback_failure(
            "rate_limit",
            code="RATE_LIMITED",
            cid=cid,
            elapsed_ms=(time.perf_counter() - t_cb_start) * 1000.0,
        )
        return error_response(
            code="RATE_LIMITED",
            message="Too many authentication callbacks. Please try again shortly.",
            status=429,
        )

    expected_state = session.pop("oauth_state", None)
    expected_nonce = session.pop("oauth_nonce", None)
    code_verifier = session.pop("oauth_code_verifier", None)

    if request.args.get("error"):
        _log_oauth_callback_failure(
            "provider_error",
            code="OAUTH_PROVIDER_ERROR",
            cid=cid,
            elapsed_ms=(time.perf_counter() - t_cb_start) * 1000.0,
        )
        record_login_event(
            "login_failure",
            failure_code="OAUTH_PROVIDER_ERROR",
            ip_address=client_ip,
            user_agent=user_agent,
        )
        return _frontend_error_redirect("OAUTH_PROVIDER_ERROR")

    code = request.args.get("code", "")
    provided_state = request.args.get("state", "")

    if (
        not expected_state
        or not expected_nonce
        or not code_verifier
        or not code
        or not provided_state
        or not hmac.compare_digest(str(expected_state), provided_state)
    ):
        missing_parts = [
            name
            for name, present in (
                ("session_state", bool(expected_state)),
                ("session_nonce", bool(expected_nonce)),
                ("session_verifier", bool(code_verifier)),
                ("query_code", bool(code)),
                ("query_state", bool(provided_state)),
            )
            if not present
        ]
        detail = (
            f"missing:{','.join(missing_parts)}"
            if missing_parts
            else "state_mismatch"
        )
        _log_oauth_callback_failure(
            "state_pkce_validation",
            code="INVALID_OAUTH_STATE",
            cid=cid,
            detail=detail,
            elapsed_ms=(time.perf_counter() - t_cb_start) * 1000.0,
        )
        record_login_event(
            "login_failure",
            failure_code="INVALID_OAUTH_STATE",
            ip_address=client_ip,
            user_agent=user_agent,
        )
        return _frontend_error_redirect("INVALID_OAUTH_STATE")

    try:
        validate_google_oauth_config(
            current_app.config,
            require_https=not current_app.debug and not current_app.testing,
        )
    except RuntimeError as exc:
        _log_oauth_callback_failure(
            "oauth_config_validation",
            code="OAUTH_NOT_CONFIGURED",
            cid=cid,
            exc=exc,
            elapsed_ms=(time.perf_counter() - t_cb_start) * 1000.0,
        )
        return error_response(
            code="OAUTH_NOT_CONFIGURED",
            message="Google Sign-In is not configured on the server.",
            status=503,
        )

    stage_ref = {"stage": "token_exchange"}
    try:
        current_app.logger.info(
            "OAuth timing cid=%s stage=token_exchange status=start elapsed_ms=%.2f",
            cid,
            (time.perf_counter() - t_cb_start) * 1000.0,
        )
        t_tok = time.perf_counter()
        raw_id_token = exchange_code_for_tokens(
            code=code,
            client_id=current_app.config["GOOGLE_CLIENT_ID"],
            client_secret=current_app.config["GOOGLE_CLIENT_SECRET"],
            redirect_uri=current_app.config["GOOGLE_REDIRECT_URI"],
            code_verifier=code_verifier,
        )
        token_ms = (time.perf_counter() - t_tok) * 1000.0
        current_app.logger.info(
            "OAuth timing cid=%s stage=token_exchange status=ok token_ms=%.2f elapsed_ms=%.2f",
            cid,
            token_ms,
            (time.perf_counter() - t_cb_start) * 1000.0,
        )

        stage_ref["stage"] = "id_token_verification"
        current_app.logger.info(
            "OAuth timing cid=%s stage=id_token_verification status=start elapsed_ms=%.2f",
            cid,
            (time.perf_counter() - t_cb_start) * 1000.0,
        )
        t_ver = time.perf_counter()
        claims = verify_google_id_token(
            id_token=raw_id_token,
            client_id=current_app.config["GOOGLE_CLIENT_ID"],
            expected_nonce=expected_nonce,
            allowed_issuers=current_app.config["GOOGLE_ISSUERS"],
        )
        verify_ms = (time.perf_counter() - t_ver) * 1000.0
        oidc_metrics = get_last_oidc_metrics()
        current_app.logger.info(
            "OAuth timing cid=%s stage=id_token_verification status=ok verify_ms=%.2f jwks_ms=%.2f jwks_hit=%s jwks_lock_ms=%.2f jwks_fetch_ms=%.2f jwks_import_ms=%.2f jwt_ms=%.2f jwks_retry=%s elapsed_ms=%.2f",
            cid,
            verify_ms,
            oidc_metrics["jwks_ms"],
            oidc_metrics["jwks_cache_hit"],
            oidc_metrics["jwks_lock_wait_ms"],
            oidc_metrics["jwks_fetch_ms"],
            oidc_metrics["jwks_import_ms"],
            oidc_metrics["jwt_decode_ms"],
            oidc_metrics["jwks_retry"],
            (time.perf_counter() - t_cb_start) * 1000.0,
        )

        # Clear any stale pooled connection via an idempotent preflight SELECT 1
        # before starting the OAuth user/session write transaction. Never blindly
        # retry an uncertain commit.
        stage_ref["stage"] = "db_preflight"
        current_app.logger.info(
            "OAuth timing cid=%s stage=db_preflight status=start elapsed_ms=%.2f",
            cid,
            (time.perf_counter() - t_cb_start) * 1000.0,
        )
        t_pre = time.perf_counter()
        ensure_db_connection_ready(operation="oauth_preflight")
        preflight_ms = (time.perf_counter() - t_pre) * 1000.0
        current_app.logger.info(
            "OAuth timing cid=%s stage=db_preflight status=ok preflight_ms=%.2f elapsed_ms=%.2f",
            cid,
            preflight_ms,
            (time.perf_counter() - t_cb_start) * 1000.0,
        )

        stage_ref["stage"] = "user_resolution"
        current_app.logger.info(
            "OAuth timing cid=%s stage=user_resolution status=start elapsed_ms=%.2f",
            cid,
            (time.perf_counter() - t_cb_start) * 1000.0,
        )
        t_user = time.perf_counter()
        user = resolve_google_user(
            claims,
            provisioned_allowlist=current_app.config.get("GOOGLE_PROVISIONED_ACCOUNTS"),
            ip_address=client_ip,
            commit=False,
        )
        user_ms = (time.perf_counter() - t_user) * 1000.0

        stage_ref["stage"] = "session_creation"
        current_app.logger.info(
            "OAuth timing cid=%s stage=session_creation status=start elapsed_ms=%.2f",
            cid,
            (time.perf_counter() - t_cb_start) * 1000.0,
        )
        t_sess = time.perf_counter()
        raw_session_token = create_server_session(
            user,
            ip_address=client_ip,
            user_agent=user_agent,
            commit=False,
            apply_flask_session=False,
        )
        record_login_event(
            "login_success",
            user_id=user.id,
            ip_address=client_ip,
            user_agent=user_agent,
            commit=False,
        )
        session_ms = (time.perf_counter() - t_sess) * 1000.0

        stage_ref["stage"] = "db_commit"
        current_app.logger.info(
            "OAuth timing cid=%s stage=db_commit status=start elapsed_ms=%.2f",
            cid,
            (time.perf_counter() - t_cb_start) * 1000.0,
        )
        t_commit = time.perf_counter()
        db.session.commit()
        commit_ms = (time.perf_counter() - t_commit) * 1000.0

        apply_server_session_cookie(user.id, raw_session_token)
        cb_total_ms = (time.perf_counter() - t_cb_start) * 1000.0
        if cid != "unavailable":
            session["post_auth_cid"] = cid
        session["post_auth_cb_ms"] = round(cb_total_ms, 2)
        current_app.logger.info(
            "OAuth timing cid=%s stage=user_and_session status=ok user_ms=%.2f session_ms=%.2f commit_ms=%.2f elapsed_ms=%.2f",
            cid,
            user_ms,
            session_ms,
            commit_ms,
            cb_total_ms,
        )
        current_app.logger.info(
            "OAuth timing cid=%s stage=callback outcome=success total_ms=%.2f token_ms=%.2f verify_ms=%.2f jwks_ms=%.2f jwks_hit=%s preflight_ms=%.2f user_ms=%.2f session_ms=%.2f commit_ms=%.2f",
            cid,
            cb_total_ms,
            token_ms,
            verify_ms,
            oidc_metrics["jwks_ms"],
            oidc_metrics["jwks_cache_hit"],
            preflight_ms,
            user_ms,
            session_ms,
            commit_ms,
        )
    except GoogleOIDCError as exc:
        reset_db_session_and_pool()
        session.clear()
        _log_oauth_callback_failure(
            stage_ref["stage"],
            code=exc.code,
            cid=cid,
            exc=exc,
            detail=getattr(exc, "detail_code", None),
            elapsed_ms=(time.perf_counter() - t_cb_start) * 1000.0,
        )
        record_login_event(
            "login_failure",
            failure_code=exc.code,
            ip_address=client_ip,
            user_agent=user_agent,
        )
        return _frontend_error_redirect(exc.code)
    except AuthenticationError as exc:
        reset_db_session_and_pool()
        session.clear()
        _log_oauth_callback_failure(
            stage_ref["stage"],
            code=exc.code,
            cid=cid,
            exc=exc,
            elapsed_ms=(time.perf_counter() - t_cb_start) * 1000.0,
        )
        record_login_event(
            "login_failure",
            user_id=exc.user_id,
            failure_code=exc.code,
            ip_address=client_ip,
            user_agent=user_agent,
        )
        return _frontend_error_redirect(exc.code)
    except SQLAlchemyError as exc:
        diag = classify_db_exception(exc)
        reset_db_session_and_pool(dispose_pool=diag.is_transient)
        session.clear()
        _log_oauth_callback_failure(
            stage_ref["stage"],
            code="DATABASE_ERROR",
            cid=cid,
            exc=exc,
            detail=diag.category,
            elapsed_ms=(time.perf_counter() - t_cb_start) * 1000.0,
        )
        return _frontend_error_redirect("DATABASE_ERROR")
    except Exception as exc:
        reset_db_session_and_pool()
        session.clear()
        _log_oauth_callback_failure(
            stage_ref["stage"],
            code="OAUTH_UNEXPECTED_ERROR",
            cid=cid,
            exc=exc,
            elapsed_ms=(time.perf_counter() - t_cb_start) * 1000.0,
        )
        return _frontend_error_redirect("OAUTH_UNEXPECTED_ERROR")

    return _frontend_success_redirect()


@auth_bp.post("/logout")
@login_required
def logout():
    """Revoke server-side session and clear the session cookie."""
    user_session = g.current_session
    revoke_session_record(
        user_session,
        is_logout=True,
        ip_address=request.remote_addr,
        user_agent=request.headers.get("User-Agent"),
    )
    session.clear()
    return success_response(message="Logged out successfully.", status=200)


@auth_bp.get("/me")
@login_required
def current_user():
    """Return safe current-user fields loaded freshly from PostgreSQL."""
    t_me_start = time.perf_counter()
    user = g.current_user
    csrf_token = get_or_create_csrf_token()
    raw_cid = request.headers.get("X-Auth-Correlation-Id") or session.pop("post_auth_cid", None)
    cid = _normalize_correlation_id(raw_cid) if raw_cid else None
    callback_ms = session.pop("post_auth_cb_ms", None)

    user_data = user.to_dict()
    if user.role == "merchant" and user.merchant_profile is not None:
        user_data["merchant"] = user.merchant_profile.to_dict()

    t_notif = time.perf_counter()
    unread_count = count_unread_notifications(user.id, user.role)
    notif_ms = (time.perf_counter() - t_notif) * 1000.0
    user_data["unread_notifications_count"] = unread_count

    t_schema = time.perf_counter()
    schema_readiness = get_stage4_schema_readiness()
    schema_ms = (time.perf_counter() - t_schema) * 1000.0

    session_lookup_ms = float(getattr(g, "auth_session_lookup_ms", 0.0))
    total_ms = session_lookup_ms + (time.perf_counter() - t_me_start) * 1000.0

    if cid:
        current_app.logger.info(
            "OAuth timing cid=%s stage=auth_me total_ms=%.2f session_lookup_ms=%.2f notif_ms=%.2f schema_ms=%.2f",
            cid,
            total_ms,
            session_lookup_ms,
            notif_ms,
            schema_ms,
        )

    timing_payload: dict[str, float | str] = {
        "total_ms": round(total_ms, 2),
        "session_lookup_ms": round(session_lookup_ms, 2),
        "notif_ms": round(notif_ms, 2),
        "schema_ms": round(schema_ms, 2),
    }
    if cid:
        timing_payload["cid"] = cid
    if isinstance(callback_ms, (int, float)):
        timing_payload["callback_ms"] = float(callback_ms)

    resp, status = success_response(
        data={
            "user": user_data,
            "csrf_token": csrf_token,
            "unread_notifications_count": unread_count,
            "stage4_ready": schema_readiness.stage4_ready,
            "schema_readiness": schema_readiness.to_dict(),
            "timing": timing_payload,
        },
        status=200,
    )
    response = make_response(resp, status)
    response.headers["Server-Timing"] = (
        f"auth_me;dur={total_ms:.2f}, session_lookup;dur={session_lookup_ms:.2f}, "
        f"notif;dur={notif_ms:.2f}, schema;dur={schema_ms:.2f}"
    )
    if cid:
        response.headers["X-Auth-Correlation-Id"] = cid
    return response
