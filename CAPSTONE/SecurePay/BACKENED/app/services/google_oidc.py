import hmac
import os
import re
import secrets
import threading
import time
from urllib.parse import urlencode

import requests
from requests.adapters import HTTPAdapter
from authlib.jose import JoseError, JsonWebKey, JsonWebToken
from authlib.oauth2.rfc7636 import create_s256_code_challenge
from authlib.oidc.core import CodeIDToken

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"

_DEFAULT_JWKS_TTL_SECONDS = 3600
_MIN_JWKS_TTL_SECONDS = 300
_MAX_JWKS_TTL_SECONDS = 86400
_HTTP_TIMEOUT = (3.0, 5.0)
_JWKS_WAIT_TIMEOUT_SECONDS = 9.0
_JWKS_REFRESH_LEASE_SECONDS = 10.0
_MAX_AGE_RE = re.compile(r"max-age=(\d+)", re.IGNORECASE)

_JWKS_CACHE: dict = {"keys": None, "expires_at": 0.0, "generation": 0}
_JWKS_COND = threading.Condition()
_JWKS_REFRESH_STATE: dict = {
    "refreshing": False,
    "owner_token": 0,
    "next_token": 1,
    "deadline": 0.0,
    "cycle_id": 0,
    "finished_cycle_id": 0,
    "finished_error": None,
}
_JWT = JsonWebToken(["RS256"])

# Persistent HTTP session reuses TLS connections to Google's token and JWKS endpoints.
http_session = requests.Session()
_http_adapter = HTTPAdapter(pool_connections=4, pool_maxsize=16)
http_session.mount("https://", _http_adapter)
_OIDC_METRICS_LOCAL = threading.local()


def get_last_oidc_metrics() -> dict:
    """Return non-sensitive per-thread timing & JWKS cache-hit metrics for the last OIDC call."""
    return {
        "jwks_ms": float(getattr(_OIDC_METRICS_LOCAL, "jwks_ms", 0.0)),
        "jwks_cache_hit": bool(getattr(_OIDC_METRICS_LOCAL, "jwks_cache_hit", False)),
        "jwks_lock_wait_ms": float(getattr(_OIDC_METRICS_LOCAL, "jwks_lock_wait_ms", 0.0)),
        "jwks_fetch_ms": float(getattr(_OIDC_METRICS_LOCAL, "jwks_fetch_ms", 0.0)),
        "jwks_import_ms": float(getattr(_OIDC_METRICS_LOCAL, "jwks_import_ms", 0.0)),
        "jwt_decode_ms": float(getattr(_OIDC_METRICS_LOCAL, "jwt_decode_ms", 0.0)),
        "jwks_retry": bool(getattr(_OIDC_METRICS_LOCAL, "jwks_retry", False)),
    }


class GoogleOIDCError(Exception):
    """Raised when Google OIDC exchange or token validation fails."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 401,
        detail_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.detail_code = detail_code


def clear_jwks_cache() -> None:
    """Clear cached Google JWKS keys and reset any active single-flight state."""
    with _JWKS_COND:
        _JWKS_CACHE["keys"] = None
        _JWKS_CACHE["expires_at"] = 0.0
        _JWKS_CACHE["generation"] += 1
        _JWKS_REFRESH_STATE["refreshing"] = False
        _JWKS_REFRESH_STATE["owner_token"] = 0
        _JWKS_REFRESH_STATE["deadline"] = 0.0
        _JWKS_REFRESH_STATE["finished_cycle_id"] = 0
        _JWKS_REFRESH_STATE["finished_error"] = None
        _JWKS_COND.notify_all()


def _parse_cache_ttl(headers) -> int:
    """Extract Cache-Control max-age bounded within safe limits."""
    if not headers or not hasattr(headers, "get"):
        return _DEFAULT_JWKS_TTL_SECONDS
    cache_control = headers.get("Cache-Control", "") or ""
    if "no-store" in cache_control.lower():
        return _MIN_JWKS_TTL_SECONDS
    match = _MAX_AGE_RE.search(cache_control)
    if not match:
        return _DEFAULT_JWKS_TTL_SECONDS
    ttl = int(match.group(1))
    return max(_MIN_JWKS_TTL_SECONDS, min(ttl, _MAX_JWKS_TTL_SECONDS))


def generate_oidc_request_params() -> dict[str, str]:
    """Generate cryptographically random state, nonce, and PKCE S256 verifier."""
    code_verifier = secrets.token_urlsafe(64)
    return {
        "state": secrets.token_urlsafe(32),
        "nonce": secrets.token_urlsafe(32),
        "code_verifier": code_verifier,
        "code_challenge": create_s256_code_challenge(code_verifier),
    }


def build_google_authorization_url(
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    nonce: str,
    code_challenge: str,
) -> str:
    """Construct the Google OpenID Connect authorization redirect URL."""
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
    )
    return f"{GOOGLE_AUTH_URL}?{query}"


def _set_jwks_metrics(
    *,
    cache_hit: bool,
    total_ms: float,
    lock_wait_ms: float = 0.0,
    fetch_ms: float = 0.0,
    import_ms: float = 0.0,
    generation: int = 0,
) -> None:
    _OIDC_METRICS_LOCAL.jwks_cache_hit = cache_hit
    _OIDC_METRICS_LOCAL.jwks_ms = total_ms
    _OIDC_METRICS_LOCAL.jwks_lock_wait_ms = lock_wait_ms
    _OIDC_METRICS_LOCAL.jwks_fetch_ms = fetch_ms
    _OIDC_METRICS_LOCAL.jwks_import_ms = import_ms
    _OIDC_METRICS_LOCAL.jwks_generation = generation


def _fetch_google_jwks(
    force_refresh: bool = False,
    *,
    min_generation: int | None = None,
):
    """Fetch Google's JWKS using non-blocking single-flight refresh with Condition waiters."""
    t0 = time.perf_counter()
    t_wait_start = t0
    wait_deadline = time.monotonic() + _JWKS_WAIT_TIMEOUT_SECONDS

    owner_token = 0
    cycle_id = 0
    start_gen = 0

    with _JWKS_COND:
        entry_gen = _JWKS_CACHE["generation"]
        required_gen = (
            min_generation
            if min_generation is not None
            else (entry_gen + 1 if force_refresh else 0)
        )

        while True:
            now = time.monotonic()
            cached_keys = _JWKS_CACHE["keys"]
            if (
                cached_keys is not None
                and now < _JWKS_CACHE["expires_at"]
                and _JWKS_CACHE["generation"] >= required_gen
            ):
                _set_jwks_metrics(
                    cache_hit=True,
                    total_ms=(time.perf_counter() - t0) * 1000.0,
                    lock_wait_ms=(time.perf_counter() - t_wait_start) * 1000.0,
                    generation=_JWKS_CACHE["generation"],
                )
                return cached_keys

            is_active = (
                _JWKS_REFRESH_STATE["refreshing"]
                and now < _JWKS_REFRESH_STATE["deadline"]
            )
            if is_active:
                observed_cycle = _JWKS_REFRESH_STATE["cycle_id"]
                remaining = wait_deadline - now
                if remaining <= 0:
                    _set_jwks_metrics(
                        cache_hit=False,
                        total_ms=(time.perf_counter() - t0) * 1000.0,
                        lock_wait_ms=(time.perf_counter() - t_wait_start) * 1000.0,
                        generation=_JWKS_CACHE["generation"],
                    )
                    raise GoogleOIDCError(
                        code="OIDC_JWKS_UNAVAILABLE",
                        message="Timed out waiting for Google signing key refresh.",
                        status=503,
                        detail_code="jwks_wait_timeout",
                    )

                _JWKS_COND.wait(timeout=remaining)
                now_after = time.monotonic()
                refreshed_keys = _JWKS_CACHE["keys"]
                if (
                    refreshed_keys is not None
                    and now_after < _JWKS_CACHE["expires_at"]
                    and _JWKS_CACHE["generation"] >= required_gen
                ):
                    _set_jwks_metrics(
                        cache_hit=True,
                        total_ms=(time.perf_counter() - t0) * 1000.0,
                        lock_wait_ms=(time.perf_counter() - t_wait_start) * 1000.0,
                        generation=_JWKS_CACHE["generation"],
                    )
                    return refreshed_keys

                if (
                    _JWKS_REFRESH_STATE["finished_cycle_id"] == observed_cycle
                    and _JWKS_REFRESH_STATE["finished_error"] is not None
                ):
                    _set_jwks_metrics(
                        cache_hit=False,
                        total_ms=(time.perf_counter() - t0) * 1000.0,
                        lock_wait_ms=(time.perf_counter() - t_wait_start) * 1000.0,
                        generation=_JWKS_CACHE["generation"],
                    )
                    raise _JWKS_REFRESH_STATE["finished_error"]
                continue

            # Elect this thread as the single-flight refresh owner; release _JWKS_COND before I/O.
            owner_token = _JWKS_REFRESH_STATE["next_token"]
            _JWKS_REFRESH_STATE["next_token"] = owner_token + 1
            cycle_id = _JWKS_REFRESH_STATE["cycle_id"] + 1
            _JWKS_REFRESH_STATE["cycle_id"] = cycle_id
            _JWKS_REFRESH_STATE["refreshing"] = True
            _JWKS_REFRESH_STATE["owner_token"] = owner_token
            _JWKS_REFRESH_STATE["deadline"] = now + _JWKS_REFRESH_LEASE_SECONDS
            _JWKS_REFRESH_STATE["finished_error"] = None
            start_gen = _JWKS_CACHE["generation"]
            lock_wait_ms = (time.perf_counter() - t_wait_start) * 1000.0
            break

    fetch_ms = 0.0
    import_ms = 0.0
    key_set = None
    ttl = _DEFAULT_JWKS_TTL_SECONDS
    refresh_err: GoogleOIDCError | None = None

    try:
        t_fetch = time.perf_counter()
        try:
            resp = http_session.get(GOOGLE_JWKS_URL, timeout=_HTTP_TIMEOUT)
            resp.raise_for_status()
            jwks_data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            fetch_ms = (time.perf_counter() - t_fetch) * 1000.0
            refresh_err = GoogleOIDCError(
                code="OIDC_JWKS_UNAVAILABLE",
                message="Unable to verify Google signing keys.",
                status=503,
                detail_code=f"jwks_fetch_{type(exc).__name__}",
            )
            raise refresh_err from exc
        fetch_ms = (time.perf_counter() - t_fetch) * 1000.0

        t_import = time.perf_counter()
        try:
            key_set = JsonWebKey.import_key_set(jwks_data)
        except Exception as exc:
            import_ms = (time.perf_counter() - t_import) * 1000.0
            refresh_err = GoogleOIDCError(
                code="OIDC_JWKS_UNAVAILABLE",
                message="Unable to load Google signing keys.",
                status=503,
                detail_code=f"jwks_import_{type(exc).__name__}",
            )
            raise refresh_err from exc
        import_ms = (time.perf_counter() - t_import) * 1000.0
        ttl = _parse_cache_ttl(getattr(resp, "headers", None))
    except GoogleOIDCError:
        raise
    except Exception as exc:
        refresh_err = GoogleOIDCError(
            code="OIDC_JWKS_UNAVAILABLE",
            message="Unable to verify Google signing keys.",
            status=503,
            detail_code=f"jwks_unexpected_{type(exc).__name__}",
        )
        raise refresh_err from exc
    finally:
        with _JWKS_COND:
            if _JWKS_REFRESH_STATE["owner_token"] == owner_token:
                if (
                    refresh_err is None
                    and key_set is not None
                    and _JWKS_CACHE["generation"] == start_gen
                ):
                    _JWKS_CACHE["keys"] = key_set
                    _JWKS_CACHE["expires_at"] = time.monotonic() + ttl
                    _JWKS_CACHE["generation"] = start_gen + 1
                    _JWKS_REFRESH_STATE["finished_cycle_id"] = cycle_id
                    _JWKS_REFRESH_STATE["finished_error"] = None
                elif refresh_err is not None:
                    _JWKS_REFRESH_STATE["finished_cycle_id"] = cycle_id
                    _JWKS_REFRESH_STATE["finished_error"] = refresh_err
                _JWKS_REFRESH_STATE["refreshing"] = False
                _JWKS_REFRESH_STATE["owner_token"] = 0
                _JWKS_REFRESH_STATE["deadline"] = 0.0
                _JWKS_COND.notify_all()
            published_gen = _JWKS_CACHE["generation"]
        _set_jwks_metrics(
            cache_hit=False,
            total_ms=(time.perf_counter() - t0) * 1000.0,
            lock_wait_ms=lock_wait_ms,
            fetch_ms=fetch_ms,
            import_ms=import_ms,
            generation=published_gen,
        )

    return key_set


def warm_jwks_async() -> None:
    """Warm Google's JWKS cache in a background daemon thread without blocking startup."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    with _JWKS_COND:
        now = time.monotonic()
        if _JWKS_CACHE["keys"] is not None and now < _JWKS_CACHE["expires_at"]:
            return

    def _worker() -> None:
        try:
            _fetch_google_jwks()
        except Exception:
            pass

    thread = threading.Thread(target=_worker, name="jwks-prewarm", daemon=True)
    thread.start()


_SAFE_ERR_TOKEN_RE = re.compile(r"^[a-z0-9_.-]{1,64}$", re.IGNORECASE)


def _extract_safe_provider_error(resp) -> str:
    """Extract only a sanitized short OAuth error code from a failed HTTP response."""
    detail = f"http_{resp.status_code}"
    try:
        payload = resp.json()
    except ValueError:
        return detail
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, str) and _SAFE_ERR_TOKEN_RE.match(err):
            return f"{detail}:{err}"
    return detail


def exchange_code_for_tokens(
    *,
    code: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    code_verifier: str,
) -> str:
    """Exchange the authorization code server-side and return only the raw ID token."""
    try:
        resp = http_session.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
            },
            timeout=_HTTP_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise GoogleOIDCError(
            code="OAUTH_TOKEN_EXCHANGE_FAILED",
            message="Unable to complete Google sign-in.",
            status=502,
            detail_code=type(exc).__name__,
        ) from exc

    if resp.status_code != 200:
        raise GoogleOIDCError(
            code="OAUTH_TOKEN_EXCHANGE_FAILED",
            message="Google rejected the authorization code.",
            status=401,
            detail_code=_extract_safe_provider_error(resp),
        )

    try:
        payload = resp.json()
    except ValueError as exc:
        raise GoogleOIDCError(
            code="OAUTH_INVALID_RESPONSE",
            message="Invalid token response from Google.",
            status=502,
        ) from exc

    id_token = payload.get("id_token")
    if not id_token or not isinstance(id_token, str):
        raise GoogleOIDCError(
            code="OAUTH_MISSING_ID_TOKEN",
            message="Google did not return a valid ID token.",
            status=401,
        )
    return id_token


def verify_google_id_token(
    *,
    id_token: str,
    client_id: str,
    expected_nonce: str,
    allowed_issuers: tuple[str, ...] = ("https://accounts.google.com", "accounts.google.com"),
) -> dict:
    """Cryptographically verify Google's ID token and extract trusted identity claims."""
    _OIDC_METRICS_LOCAL.jwks_retry = False
    _OIDC_METRICS_LOCAL.jwt_decode_ms = 0.0
    claims_options = {
        "iss": {"essential": True, "values": list(allowed_issuers)},
        "aud": {"essential": True, "value": client_id},
        "sub": {"essential": True},
        "exp": {"essential": True},
        "nonce": {"essential": True},
    }

    key_set = _fetch_google_jwks()
    initial_gen = int(getattr(_OIDC_METRICS_LOCAL, "jwks_generation", 0))
    t_jwt = time.perf_counter()
    try:
        claims = _JWT.decode(
            id_token,
            key_set,
            claims_cls=CodeIDToken,
            claims_options=claims_options,
        )
        claims.validate()
        _OIDC_METRICS_LOCAL.jwt_decode_ms = (time.perf_counter() - t_jwt) * 1000.0
    except (JoseError, ValueError) as exc:
        _OIDC_METRICS_LOCAL.jwks_retry = True
        # Perform at most one controlled refresh in case Google rotated keys (Authlib raises ValueError on unknown kid).
        try:
            key_set = _fetch_google_jwks(
                force_refresh=True,
                min_generation=initial_gen + 1,
            )
            t_jwt_retry = time.perf_counter()
            claims = _JWT.decode(
                id_token,
                key_set,
                claims_cls=CodeIDToken,
                claims_options=claims_options,
            )
            claims.validate()
            _OIDC_METRICS_LOCAL.jwt_decode_ms = (
                (time.perf_counter() - t_jwt_retry) * 1000.0
            )
        except (JoseError, ValueError) as retry_exc:
            _OIDC_METRICS_LOCAL.jwt_decode_ms = (time.perf_counter() - t_jwt) * 1000.0
            raise GoogleOIDCError(
                code="INVALID_ID_TOKEN",
                message="Google ID token validation failed.",
                status=401,
                detail_code=type(retry_exc).__name__,
            ) from (retry_exc or exc)
        except GoogleOIDCError:
            raise
        except Exception as retry_unexpected:
            _OIDC_METRICS_LOCAL.jwt_decode_ms = (time.perf_counter() - t_jwt) * 1000.0
            raise GoogleOIDCError(
                code="INVALID_ID_TOKEN",
                message="Google ID token validation failed.",
                status=401,
                detail_code=f"decode_{type(retry_unexpected).__name__}",
            ) from retry_unexpected
    except Exception as exc:
        _OIDC_METRICS_LOCAL.jwt_decode_ms = (time.perf_counter() - t_jwt) * 1000.0
        raise GoogleOIDCError(
            code="INVALID_ID_TOKEN",
            message="Google ID token validation failed.",
            status=401,
            detail_code=f"decode_{type(exc).__name__}",
        ) from exc

    token_nonce = claims.get("nonce")
    if not token_nonce or not hmac.compare_digest(str(token_nonce), str(expected_nonce)):
        raise GoogleOIDCError(
            code="INVALID_OAUTH_NONCE",
            message="Invalid authentication nonce.",
            status=401,
        )

    email = claims.get("email")
    email_verified = claims.get("email_verified")
    sub = claims.get("sub")

    if not sub or not isinstance(sub, str):
        raise GoogleOIDCError(
            code="MISSING_GOOGLE_SUB",
            message="Google account identifier is missing.",
            status=401,
        )

    if not email or not isinstance(email, str) or email_verified is not True:
        raise GoogleOIDCError(
            code="EMAIL_NOT_VERIFIED",
            message="A verified Google email address is required.",
            status=403,
        )

    picture = claims.get("picture")
    safe_picture = (
        picture
        if isinstance(picture, str) and picture.startswith("https://")
        else None
    )

    name = claims.get("name")
    safe_name = name.strip()[:120] if isinstance(name, str) and name.strip() else None

    return {
        "sub": sub.strip(),
        "email": email.strip().lower(),
        "email_verified": True,
        "name": safe_name,
        "picture": safe_picture,
    }
