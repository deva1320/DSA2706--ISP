from app.services.auth_service import (
    AuthenticationError,
    record_audit_log,
    record_login_event,
    resolve_google_user,
)
from app.services.google_oidc import (
    GoogleOIDCError,
    build_google_authorization_url,
    clear_jwks_cache,
    exchange_code_for_tokens,
    generate_oidc_request_params,
    verify_google_id_token,
)
from app.services.qr_crypto_service import (
    QRVerificationError,
    canonical_payload_bytes,
    parse_and_verify_qr_token,
    sign_qr_payload,
)
from app.services.qr_service import (
    QRServiceError,
    create_signed_qr_request,
    verify_and_consume_qr,
)
from app.services.user_service import (
    RoleConversionError,
    convert_user_role,
    deactivate_user_account,
    promote_user_to_admin,
    provision_google_user,
)

__all__ = [
    "AuthenticationError",
    "GoogleOIDCError",
    "QRServiceError",
    "QRVerificationError",
    "RoleConversionError",
    "build_google_authorization_url",
    "canonical_payload_bytes",
    "clear_jwks_cache",
    "convert_user_role",
    "create_signed_qr_request",
    "deactivate_user_account",
    "exchange_code_for_tokens",
    "generate_oidc_request_params",
    "parse_and_verify_qr_token",
    "promote_user_to_admin",
    "provision_google_user",
    "record_audit_log",
    "record_login_event",
    "resolve_google_user",
    "sign_qr_payload",
    "verify_and_consume_qr",
    "verify_google_id_token",
]
