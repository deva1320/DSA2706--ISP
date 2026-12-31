import base64
import json
import math

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

QR_PAYLOAD_VERSION = 1
MAX_QR_RAW_BYTES = 4096
ALLOWED_PAYLOAD_KEYS = frozenset(
    {"ver", "rid", "mid", "amt", "cur", "iat", "exp", "non", "kid", "desc"}
)
ALLOWED_ENVELOPE_KEYS = frozenset({"p", "s"})


class QRVerificationError(Exception):
    """Raised when QR payload parsing, schema, or ECDSA signature validation fails."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


QR_ALGORITHM = "ECDSA-SHA256"
QR_CURVE = "secp256r1"
_SELF_TEST_LOCK_CACHE: set[tuple[str, int, int, int, int]] = set()
_SELF_TEST_SAMPLE = b"securepay-ecdsa-p256-readiness-probe"


def _is_valid_p256_private_key(key) -> bool:
    return isinstance(key, ec.EllipticCurvePrivateKey) and isinstance(
        key.curve, ec.SECP256R1
    )


def _is_valid_p256_public_key(key) -> bool:
    return isinstance(key, ec.EllipticCurvePublicKey) and isinstance(
        key.curve, ec.SECP256R1
    )


def _sanitize_readiness_reason(raw_reason: str | None, default_reason: str) -> str:
    if not isinstance(raw_reason, str) or not raw_reason.strip():
        return default_reason
    cleaned = raw_reason.strip()
    forbidden_markers = ("/", "\\", ".pem", ".key", "BEGIN ", "ENV", "_PEM", "_PATH", "postgres")
    if any(marker.lower() in cleaned.lower() for marker in forbidden_markers):
        return default_reason
    return cleaned[:160]


def evaluate_qr_key_readiness(registry: dict | None) -> dict:
    """Compute safe, non-secret ECDSA P-256 signing and verification readiness."""
    reg = registry if isinstance(registry, dict) else {}
    raw_kid = reg.get("key_id")
    active_key_id = raw_kid.strip() if isinstance(raw_kid, str) and raw_kid.strip() else None

    raw_public_keys = reg.get("public_keys")
    valid_public_keys: dict[str, ec.EllipticCurvePublicKey] = {}
    if isinstance(raw_public_keys, dict):
        for kid, pub in raw_public_keys.items():
            if isinstance(kid, str) and kid.strip() and _is_valid_p256_public_key(pub):
                valid_public_keys[kid.strip()] = pub

    private_key = reg.get("private_key")
    has_valid_private = bool(reg.get("ready")) and _is_valid_p256_private_key(private_key)
    active_public_key = valid_public_keys.get(active_key_id) if active_key_id else None

    signing_available = False
    verification_available = bool(valid_public_keys)
    reason: str | None = None

    if not active_key_id:
        reason = _sanitize_readiness_reason(
            reg.get("error"),
            "QR signing key identifier is not configured.",
        )
    elif not has_valid_private:
        reason = _sanitize_readiness_reason(
            reg.get("error"),
            "QR signing key is not configured on the server.",
        )
    elif active_public_key is None:
        reason = "Active QR verification public key is not registered."
    elif private_key.public_key().public_numbers() != active_public_key.public_numbers():
        other_valid_keys = [k for k in valid_public_keys if k != active_key_id]
        verification_available = bool(other_valid_keys)
        reason = "Configured ECDSA private and public keys do not match."
    else:
        pub_nums = active_public_key.public_numbers()
        cache_key = (
            active_key_id,
            id(private_key),
            id(active_public_key),
            pub_nums.x,
            pub_nums.y,
        )
        if cache_key in _SELF_TEST_LOCK_CACHE:
            signing_available = True
            verification_available = True
        else:
            try:
                probe_sig = private_key.sign(_SELF_TEST_SAMPLE, ec.ECDSA(hashes.SHA256()))
                active_public_key.verify(
                    probe_sig, _SELF_TEST_SAMPLE, ec.ECDSA(hashes.SHA256())
                )
                if len(_SELF_TEST_LOCK_CACHE) >= 32:
                    _SELF_TEST_LOCK_CACHE.clear()
                _SELF_TEST_LOCK_CACHE.add(cache_key)
                signing_available = True
                verification_available = True
            except Exception:
                other_valid_keys = [k for k in valid_public_keys if k != active_key_id]
                verification_available = bool(other_valid_keys)
                reason = "ECDSA signing and verification self-test failed."

    if signing_available and verification_available:
        status = "ready"
        reason = None
    elif verification_available:
        status = "verification_only"
        if not reason:
            reason = "QR signing key is unavailable; legacy public-key verification only."
    else:
        status = "unavailable"
        if not reason:
            reason = "QR cryptographic keys are unavailable on the server."

    return {
        "signing_available": signing_available,
        "verification_available": verification_available,
        "active_key_id": active_key_id,
        "algorithm": QR_ALGORITHM,
        "curve": QR_CURVE,
        "status": status,
        "reason": reason,
    }


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    if not isinstance(encoded, str) or not encoded or len(encoded) > 512:
        raise ValueError("Invalid base64url signature encoding.")
    padded = encoded + "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _reject_non_finite(token: str):
    raise ValueError(f"Non-finite JSON constant '{token}' is not permitted.")


def canonical_payload_bytes(payload: dict) -> bytes:
    """Serialize the QR payload into deterministic UTF-8 canonical JSON bytes."""
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _validate_payload_dict(
    payload: dict,
    *,
    supported_currencies: tuple[str, ...],
    max_amount_minor: int,
) -> dict:
    if not isinstance(payload, dict):
        raise QRVerificationError("MALFORMED_QR", "QR payload must be a JSON object.")

    keys = set(payload.keys())
    if keys != ALLOWED_PAYLOAD_KEYS:
        raise QRVerificationError(
            "MALFORMED_QR",
            "QR payload contains missing or unexpected fields.",
        )

    ver = payload["ver"]
    if isinstance(ver, bool) or not isinstance(ver, int):
        raise QRVerificationError("MALFORMED_QR", "QR version must be an integer.")
    if ver != QR_PAYLOAD_VERSION:
        raise QRVerificationError(
            "UNSUPPORTED_VERSION",
            f"Unsupported QR payload version '{ver}'.",
        )

    rid = payload["rid"]
    mid = payload["mid"]
    non = payload["non"]
    kid = payload["kid"]
    cur = payload["cur"]
    desc = payload["desc"]
    amt = payload["amt"]
    iat = payload["iat"]
    exp = payload["exp"]

    for field_name, val, min_len, max_len in (
        ("rid", rid, 8, 64),
        ("mid", mid, 3, 64),
        ("non", non, 16, 128),
        ("kid", kid, 2, 64),
    ):
        if not isinstance(val, str) or not (min_len <= len(val) <= max_len):
            raise QRVerificationError(
                "MALFORMED_QR", f"Invalid '{field_name}' field in QR payload."
            )

    if not isinstance(desc, str) or len(desc) > 140:
        raise QRVerificationError("MALFORMED_QR", "Invalid description field.")

    if not isinstance(cur, str) or cur not in supported_currencies:
        raise QRVerificationError(
            "MALFORMED_QR", "Unsupported or invalid currency in QR payload."
        )

    for num_name, num_val in (("amt", amt), ("iat", iat), ("exp", exp)):
        if isinstance(num_val, bool) or not isinstance(num_val, int):
            raise QRVerificationError(
                "MALFORMED_QR", f"Field '{num_name}' must be an integer."
            )

    if amt <= 0 or amt > max_amount_minor:
        raise QRVerificationError(
            "MALFORMED_QR", "QR amount is outside permitted simulated bounds."
        )

    if exp <= iat:
        raise QRVerificationError(
            "MALFORMED_QR", "QR expiry timestamp must be after issued timestamp."
        )

    return payload


def sign_qr_payload(payload: dict, private_key) -> tuple[str, str]:
    """Sign a canonical QR payload with ECDSA NIST P-256 + SHA-256.

    Returns `(qr_token, signature_b64)`.
    """
    canonical_bytes = canonical_payload_bytes(payload)
    signature_der = private_key.sign(canonical_bytes, ec.ECDSA(hashes.SHA256()))
    sig_b64 = _b64url_encode(signature_der)
    qr_token = json.dumps(
        {"p": payload, "s": sig_b64},
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return qr_token, sig_b64


def parse_and_verify_qr_token(
    raw_qr: str,
    *,
    public_keys: dict,
    supported_currencies: tuple[str, ...],
    max_amount_minor: int = 10_000_000,
) -> tuple[dict, str]:
    """Parse raw QR content, enforce canonical schema, and verify ECDSA signature."""
    if not isinstance(raw_qr, str) or not raw_qr.strip():
        raise QRVerificationError("MALFORMED_QR", "QR content is empty or invalid.")

    raw_bytes = raw_qr.encode("utf-8")
    if len(raw_bytes) > MAX_QR_RAW_BYTES:
        raise QRVerificationError(
            "MALFORMED_QR", "QR payload exceeds maximum allowed size."
        )

    try:
        envelope = json.loads(raw_qr, parse_constant=_reject_non_finite)
    except (ValueError, TypeError) as exc:
        raise QRVerificationError(
            "MALFORMED_QR", "QR content is not valid JSON."
        ) from exc

    if not isinstance(envelope, dict) or set(envelope.keys()) != ALLOWED_ENVELOPE_KEYS:
        raise QRVerificationError(
            "MALFORMED_QR", "QR envelope must contain only 'p' and 's'."
        )

    payload = _validate_payload_dict(
        envelope["p"],
        supported_currencies=supported_currencies,
        max_amount_minor=max_amount_minor,
    )

    sig_b64 = envelope["s"]
    try:
        sig_bytes = _b64url_decode(sig_b64)
    except ValueError as exc:
        raise QRVerificationError(
            "INVALID_SIGNATURE", "QR signature format is invalid."
        ) from exc

    public_key = public_keys.get(payload["kid"])
    if public_key is None:
        raise QRVerificationError(
            "INVALID_SIGNATURE", "Unknown QR signing key identifier."
        )

    canonical_bytes = canonical_payload_bytes(payload)
    try:
        public_key.verify(sig_bytes, canonical_bytes, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature as exc:
        raise QRVerificationError(
            "INVALID_SIGNATURE",
            "QR cryptographic signature verification failed.",
        ) from exc

    # Ensure finite float guard isn't bypassed
    if not math.isfinite(payload["amt"]):
        raise QRVerificationError("MALFORMED_QR", "Invalid amount.")

    return payload, sig_b64

