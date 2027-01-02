import hashlib
import hmac
import secrets
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from flask import current_app
from sqlalchemy import insert, or_, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models.audit_log import AuditLog
from app.models.base import utc_now
from app.models.fraud_alert import FraudAlert
from app.models.merchant import Merchant
from app.models.transaction import Transaction
from app.models.used_nonce import UsedNonce
from app.models.user import User
from app.services.db_resilience import classify_db_exception, log_db_diagnostic
from app.services.notification_service import (
    flush_notification_outbox,
    stage_fraud_alert_admin_outbox,
    stage_payment_cancelled_outbox,
    stage_payment_completed_outbox,
)
from app.services.qr_crypto_service import (
    QR_PAYLOAD_VERSION,
    QRVerificationError,
    evaluate_qr_key_readiness,
    parse_and_verify_qr_token,
    sign_qr_payload,
)
from app.services.schema_readiness import (
    is_stage4_schema_ready,
    require_stage4_schema,
    safe_tx_attr,
)

FAILED_VELOCITY_WINDOW = timedelta(minutes=5)
FAILED_VELOCITY_THRESHOLD = 5
CONFIRMATION_CHALLENGE_TTL = timedelta(minutes=5)


class QRServiceError(Exception):
    """Raised when QR generation, verification, confirmation, or cancellation fails."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 400,
        details: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details


def _hash_challenge_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _serialize_tx_outcome(tx: Transaction, merchant: Merchant | None) -> dict:
    m = merchant or getattr(tx, "merchant", None)
    completed_at = safe_tx_attr(tx, "completed_at")
    cancelled_at = safe_tx_attr(tx, "cancelled_at")
    return {
        "id": tx.id,
        "request_id": tx.request_id,
        "merchant_code": m.merchant_code if m else None,
        "merchant_name": m.merchant_name if m else None,
        "amount": str(tx.amount),
        "currency": tx.currency,
        "description": tx.description,
        "issued_at": tx.created_at.isoformat() if tx.created_at else None,
        "expires_at": tx.expires_at.isoformat() if tx.expires_at else None,
        "verified_at": tx.verified_at.isoformat() if tx.verified_at else None,
        "completed_at": completed_at.isoformat() if completed_at else None,
        "cancelled_at": cancelled_at.isoformat() if cancelled_at else None,
        "status": tx.status,
        "key_id": tx.key_id,
    }


def _parse_amount_to_decimal_and_minor(
    raw_amount, *, max_amount_minor: int
) -> tuple[Decimal, int]:
    if raw_amount is None or isinstance(raw_amount, (bool, float)):
        # Require string or integer input on API to prevent binary float rounding.
        if isinstance(raw_amount, float):
            raw_amount = str(raw_amount)
        else:
            raise QRServiceError(
                "VALIDATION_ERROR",
                "Amount must be a positive decimal string or number.",
                status=400,
            )

    try:
        dec = Decimal(str(raw_amount).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise QRServiceError(
            "VALIDATION_ERROR", "Amount must be a valid decimal value.", status=400
        ) from exc

    if not dec.is_finite() or dec <= Decimal("0"):
        raise QRServiceError(
            "VALIDATION_ERROR", "Amount must be greater than zero.", status=400
        )

    if dec.as_tuple().exponent < -2:
        raise QRServiceError(
            "VALIDATION_ERROR",
            "Amount cannot have more than 2 decimal places.",
            status=400,
        )

    quantized = dec.quantize(Decimal("0.01"))
    minor = int((quantized * 100).to_integral_value())
    if minor <= 0 or minor > max_amount_minor:
        max_major = Decimal(max_amount_minor) / Decimal(100)
        raise QRServiceError(
            "VALIDATION_ERROR",
            f"Amount must be between 0.01 and {max_major:.2f}.",
            status=400,
        )
    return quantized, minor


def _record_fraud_alert_and_check_velocity(
    *,
    alert_type: str,
    severity: str,
    description: str,
    transaction_id: int | None = None,
    user_id: int | None = None,
    merchant_id: int | None = None,
) -> None:
    """Persist a fraud alert cleanly, detect velocity bursts, and notify admins post-commit."""
    created_alerts: list[FraudAlert] = []
    try:
        now = utc_now()
        alert = FraudAlert(
            transaction_id=transaction_id,
            user_id=user_id,
            merchant_id=merchant_id,
            alert_type=alert_type,
            severity=severity,
            description=description[:500],
            status="open",
            created_at=now,
        )
        db.session.add(alert)
        created_alerts.append(alert)

        if user_id is not None:
            cutoff = now - FAILED_VELOCITY_WINDOW
            recent_failures = (
                db.session.query(FraudAlert)
                .filter(
                    FraudAlert.user_id == user_id,
                    FraudAlert.created_at >= cutoff,
                )
                .count()
            )
            if recent_failures + 1 >= FAILED_VELOCITY_THRESHOLD:
                vel_alert = FraudAlert(
                    transaction_id=transaction_id,
                    user_id=user_id,
                    merchant_id=merchant_id,
                    alert_type="repeated_failed_verifications",
                    severity="critical",
                    description=(
                        f"Detected {recent_failures + 1} failed QR verification attempts "
                        "within a 5-minute window."
                    ),
                    status="open",
                    created_at=now,
                )
                db.session.add(vel_alert)
                created_alerts.append(vel_alert)

        db.session.flush()
        stage4_ready = is_stage4_schema_ready()
        if stage4_ready:
            stage_fraud_alert_admin_outbox(created_alerts)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return

    if is_stage4_schema_ready():
        flush_notification_outbox()


def get_qr_readiness_status() -> dict:
    """Return authoritative, non-secret ECDSA P-256 signing and verification readiness."""
    registry = current_app.config.get("QR_KEY_REGISTRY") or {}
    return evaluate_qr_key_readiness(registry)


def create_signed_qr_request(
    *,
    merchant_user: User,
    raw_amount,
    currency: str | None = None,
    expiry_minutes=5,
    description: str | None = None,
    ip_address: str | None = None,
) -> dict:
    """Create and persist a signed ECDSA P-256 QR payment request for the merchant."""
    registry = current_app.config.get("QR_KEY_REGISTRY") or {}
    readiness = evaluate_qr_key_readiness(registry)
    if not readiness["signing_available"] or registry.get("private_key") is None:
        raise QRServiceError(
            "QR_SIGNING_NOT_CONFIGURED",
            readiness["reason"] or "QR signing key is not configured on the server.",
            status=503,
        )

    merchant = merchant_user.merchant_profile or (
        db.session.query(Merchant).filter(Merchant.user_id == merchant_user.id).first()
    )
    if merchant is None:
        raise QRServiceError(
            "MERCHANT_PROFILE_MISSING",
            "No merchant profile is associated with this account.",
            status=404,
        )

    supported_currencies = current_app.config.get("QR_SUPPORTED_CURRENCIES", ("INR",))
    chosen_currency = (currency or supported_currencies[0]).strip().upper()
    if chosen_currency not in supported_currencies:
        raise QRServiceError(
            "UNSUPPORTED_CURRENCY",
            f"Currency must be one of: {', '.join(supported_currencies)}.",
            status=400,
        )

    max_amount_minor = int(current_app.config.get("QR_MAX_AMOUNT_MINOR", 10_000_000))
    amount_dec, amount_minor = _parse_amount_to_decimal_and_minor(
        raw_amount, max_amount_minor=max_amount_minor
    )

    if isinstance(expiry_minutes, bool) or not isinstance(expiry_minutes, int):
        try:
            expiry_minutes = int(expiry_minutes)
        except (ValueError, TypeError) as exc:
            raise QRServiceError(
                "VALIDATION_ERROR",
                "Expiry minutes must be an integer.",
                status=400,
            ) from exc

    min_exp = int(current_app.config.get("QR_MIN_EXPIRY_MINUTES", 1))
    max_exp = int(current_app.config.get("QR_MAX_EXPIRY_MINUTES", 30))
    if expiry_minutes < min_exp or expiry_minutes > max_exp:
        raise QRServiceError(
            "VALIDATION_ERROR",
            f"Expiry must be between {min_exp} and {max_exp} minutes.",
            status=400,
        )

    cleaned_desc = ""
    if description is not None:
        if not isinstance(description, str):
            raise QRServiceError(
                "VALIDATION_ERROR", "Description must be a string.", status=400
            )
        cleaned_desc = description.strip()
        if len(cleaned_desc) > 140:
            raise QRServiceError(
                "VALIDATION_ERROR",
                "Description cannot exceed 140 characters.",
                status=400,
            )

    now = utc_now()
    expires_at = now + timedelta(minutes=expiry_minutes)
    request_id = uuid4().hex
    nonce = secrets.token_urlsafe(32)
    key_id = registry["key_id"]

    payload = {
        "ver": QR_PAYLOAD_VERSION,
        "rid": request_id,
        "mid": merchant.merchant_code,
        "amt": amount_minor,
        "cur": chosen_currency,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "non": nonce,
        "kid": key_id,
        "desc": cleaned_desc,
    }

    qr_token, sig_b64 = sign_qr_payload(payload, registry["private_key"])

    tx_status = "pending"
    merch_id = merchant.id
    merch_code = merchant.merchant_code
    merch_name = merchant.merchant_name
    actor_user_id = merchant_user.id
    stage4_ready = is_stage4_schema_ready()

    try:
        if hasattr(db.session, "execute") and not stage4_ready:
            # At schema revision 0003_stage3_qr_security, ORM flush() includes nullable
            # Stage 4 columns (completed_at, etc.) which do not exist yet (SQLSTATE 42703).
            # Insert strictly the 0003 columns inside the same atomic session transaction.
            insert_stmt = (
                insert(Transaction.__table__)
                .values(
                    request_id=request_id,
                    merchant_id=merch_id,
                    amount=amount_dec,
                    currency=chosen_currency,
                    description=cleaned_desc or None,
                    nonce=nonce,
                    key_id=key_id,
                    created_at=now,
                    expires_at=expires_at,
                    signature=sig_b64,
                    status=tx_status,
                )
                .returning(Transaction.id)
            )
            tx_id = int(db.session.execute(insert_stmt).scalar_one())
        else:
            tx = Transaction(
                request_id=request_id,
                merchant_id=merch_id,
                amount=amount_dec,
                currency=chosen_currency,
                description=cleaned_desc or None,
                nonce=nonce,
                key_id=key_id,
                created_at=now,
                expires_at=expires_at,
                signature=sig_b64,
                status=tx_status,
            )
            db.session.add(tx)
            db.session.flush()
            tx_id = tx.id

        db.session.add(
            AuditLog(
                user_id=actor_user_id,
                action="merchant.qr_created",
                details={
                    "transaction_id": tx_id,
                    "request_id": request_id,
                    "merchant_code": merch_code,
                    "amount": str(amount_dec),
                    "currency": chosen_currency,
                    "key_id": key_id,
                },
                ip_address=ip_address,
            )
        )
        db.session.commit()
    except SQLAlchemyError as exc:
        db.session.rollback()
        diag = classify_db_exception(exc)
        log_db_diagnostic("create_signed_qr_request", diag)
        if diag.is_transient:
            raise QRServiceError(
                "DATABASE_UNAVAILABLE",
                diag.diagnostic_message,
                status=503,
            ) from exc
        if isinstance(exc, IntegrityError):
            raise QRServiceError(
                "DUPLICATE_REQUEST",
                "A conflicting QR payment request already exists. Please try again.",
                status=409,
            ) from exc
        raise QRServiceError(
            "DB_QUERY_FAILED",
            "Unable to save signed QR payment request due to a database validation error.",
            status=500,
        ) from exc

    return {
        "id": tx_id,
        "request_id": request_id,
        "qr_token": qr_token,
        "amount": str(amount_dec),
        "amount_minor": amount_minor,
        "currency": chosen_currency,
        "description": cleaned_desc or None,
        "merchant_code": merch_code,
        "merchant_name": merch_name,
        "key_id": key_id,
        "issued_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
        "status": tx_status,
    }


def _claim_pending_tx_for_confirmation(
    tx: Transaction,
    *,
    customer_id: int,
    verified_at,
    challenge_hash: str,
    challenge_expires_at,
) -> bool:
    """Atomically claim a pending QR request into 'verified' awaiting customer confirmation."""
    if hasattr(db.session, "execute"):
        stmt = (
            update(Transaction)
            .where(
                Transaction.id == tx.id,
                Transaction.status == "pending",
                Transaction.expires_at >= verified_at,
            )
            .values(
                status="verified",
                customer_id=customer_id,
                verified_at=verified_at,
                challenge_token_hash=challenge_hash,
                challenge_expires_at=challenge_expires_at,
            )
        )
        res = db.session.execute(stmt)
        if int(getattr(res, "rowcount", 0) or 0) != 1:
            return False
        tx.status = "verified"
        tx.customer_id = customer_id
        tx.verified_at = verified_at
        tx.challenge_token_hash = challenge_hash
        tx.challenge_expires_at = challenge_expires_at
        return True

    with db.session._lock:
        if (
            tx.status != "pending"
            or tx.id in db.session.used_tx_ids
            or (tx.expires_at is not None and verified_at > tx.expires_at)
        ):
            return False
        tx.status = "verified"
        tx.customer_id = customer_id
        tx.verified_at = verified_at
        tx.challenge_token_hash = challenge_hash
        tx.challenge_expires_at = challenge_expires_at
        return True


def _atomic_transition_verified_tx(
    tx: Transaction,
    *,
    customer_id: int,
    new_status: str,
    now,
) -> None:
    """Lock/update parent Transaction FIRST, then insert UsedNonce atomically."""
    if hasattr(db.session, "execute"):
        values = {"status": new_status}
        if new_status == "completed":
            values["completed_at"] = now
        elif new_status == "cancelled":
            values["cancelled_at"] = now
        stmt = (
            update(Transaction)
            .where(
                Transaction.id == tx.id,
                Transaction.status == "verified",
                Transaction.customer_id == customer_id,
                Transaction.expires_at >= now,
                or_(
                    Transaction.challenge_expires_at.is_(None),
                    Transaction.challenge_expires_at >= now,
                ),
            )
            .values(**values)
        )
        res = db.session.execute(stmt)
        if int(getattr(res, "rowcount", 0) or 0) != 1:
            raise IntegrityError(
                "UPDATE transactions",
                {},
                Exception("concurrent status transition conflict"),
            )
        db.session.add(
            UsedNonce(
                nonce=tx.nonce,
                transaction_id=tx.id,
                used_at=now,
            )
        )
        tx.status = new_status
        if new_status == "completed":
            tx.completed_at = now
        elif new_status == "cancelled":
            tx.cancelled_at = now
        return

    with db.session._lock:
        if (
            tx.status != "verified"
            or tx.customer_id != customer_id
            or (tx.expires_at is not None and now > tx.expires_at)
            or (tx.challenge_expires_at is not None and now > tx.challenge_expires_at)
        ):
            raise IntegrityError(
                "UPDATE transactions",
                {},
                Exception("concurrent status transition conflict"),
            )
        db.session.add(
            UsedNonce(
                nonce=tx.nonce,
                transaction_id=tx.id,
                used_at=now,
            )
        )
        tx.status = new_status
        if new_status == "completed":
            tx.completed_at = now
        elif new_status == "cancelled":
            tx.cancelled_at = now


def verify_qr_request(
    *,
    customer_user: User,
    raw_qr: str,
    ip_address: str | None = None,
) -> dict:
    """Step 1: Verify ECDSA signature, merchant, and expiry; bind challenge without completing."""
    require_stage4_schema("Two-step QR verification and payment confirmation")
    registry = current_app.config.get("QR_KEY_REGISTRY") or {}
    readiness = evaluate_qr_key_readiness(registry)
    public_keys = registry.get("public_keys") or {}
    if not readiness["verification_available"] or not public_keys:
        raise QRServiceError(
            "QR_SIGNING_NOT_CONFIGURED",
            readiness["reason"] or "QR verification keys are not configured on the server.",
            status=503,
        )

    supported_currencies = current_app.config.get("QR_SUPPORTED_CURRENCIES", ("INR",))
    max_amount_minor = int(current_app.config.get("QR_MAX_AMOUNT_MINOR", 10_000_000))

    try:
        payload, sig_b64 = parse_and_verify_qr_token(
            raw_qr,
            public_keys=public_keys,
            supported_currencies=supported_currencies,
            max_amount_minor=max_amount_minor,
        )
    except QRVerificationError as exc:
        alert_type = (
            "invalid_signature"
            if exc.code == "INVALID_SIGNATURE"
            else "malformed_qr"
        )
        severity = "high" if exc.code == "INVALID_SIGNATURE" else "medium"
        _record_fraud_alert_and_check_velocity(
            alert_type=alert_type,
            severity=severity,
            description=exc.message,
            user_id=customer_user.id,
        )
        raise QRServiceError(exc.code, exc.message, status=400) from exc

    q_merchant = db.session.query(Merchant)
    if hasattr(q_merchant, "options"):
        q_merchant = q_merchant.options(joinedload(Merchant.user))
    merchant = q_merchant.filter(Merchant.merchant_code == payload["mid"]).first()

    if merchant is None:
        _record_fraud_alert_and_check_velocity(
            alert_type="untrusted_merchant",
            severity="high",
            description=f"QR references unknown merchant code '{payload['mid']}'.",
            user_id=customer_user.id,
        )
        raise QRServiceError(
            "UNKNOWN_MERCHANT",
            "The merchant encoded in this QR code does not exist.",
            status=404,
        )

    merchant_owner = merchant.user or db.session.get(User, merchant.user_id)
    if (
        merchant_owner is None
        or not merchant_owner.is_active
        or merchant_owner.role != "merchant"
    ):
        _record_fraud_alert_and_check_velocity(
            alert_type="untrusted_merchant",
            severity="high",
            description=f"QR references inactive or non-merchant account '{merchant.merchant_code}'.",
            user_id=customer_user.id,
            merchant_id=merchant.id,
        )
        raise QRServiceError(
            "INACTIVE_MERCHANT",
            "This merchant account is currently inactive or unauthorized.",
            status=403,
        )

    tx = (
        db.session.query(Transaction)
        .filter(Transaction.request_id == payload["rid"])
        .first()
    )
    if tx is None:
        _record_fraud_alert_and_check_velocity(
            alert_type="payload_mismatch",
            severity="critical",
            description="Signed QR request_id was not found in transaction records.",
            user_id=customer_user.id,
            merchant_id=merchant.id,
        )
        raise QRServiceError(
            "INVALID_SIGNATURE",
            "QR payment request could not be matched to a valid merchant issuance.",
            status=400,
        )

    tx_amount_minor = int((tx.amount * 100).to_integral_value())
    if (
        tx.merchant_id != merchant.id
        or tx.nonce != payload["non"]
        or tx_amount_minor != payload["amt"]
        or tx.currency != payload["cur"]
        or int(tx.expires_at.timestamp()) != payload["exp"]
        or (tx.key_id is not None and tx.key_id != payload["kid"])
        or (tx.description or "") != payload["desc"]
        or tx.signature != sig_b64
    ):
        _record_fraud_alert_and_check_velocity(
            alert_type="payload_mismatch",
            severity="critical",
            description="QR payload fields do not match the stored signed transaction.",
            transaction_id=tx.id,
            user_id=customer_user.id,
            merchant_id=merchant.id,
        )
        raise QRServiceError(
            "INVALID_SIGNATURE",
            "QR payload integrity check failed.",
            status=400,
        )

    if tx.status in ("failed", "flagged"):
        _record_fraud_alert_and_check_velocity(
            alert_type="payload_mismatch",
            severity="high",
            description=f"QR request '{tx.request_id}' is marked '{tx.status}' and cannot be verified.",
            transaction_id=tx.id,
            user_id=customer_user.id,
            merchant_id=merchant.id,
        )
        raise QRServiceError(
            "INVALID_SIGNATURE",
            "This QR payment request is no longer eligible for verification.",
            status=400,
        )

    existing_used = (
        db.session.query(UsedNonce)
        .filter(UsedNonce.transaction_id == tx.id)
        .first()
    )
    if existing_used is not None or tx.status in ("completed", "cancelled", "verified"):
        _record_fraud_alert_and_check_velocity(
            alert_type="replay_attack",
            severity="critical",
            description=f"Duplicate scan/verification attempt detected for request '{tx.request_id}'.",
            transaction_id=tx.id,
            user_id=customer_user.id,
            merchant_id=merchant.id,
        )
        raise QRServiceError(
            "REPLAY_DETECTED",
            "This QR payment request has already been used or claimed (replay detected).",
            status=409,
        )

    now = utc_now()
    if tx.status == "expired" or now > tx.expires_at or int(now.timestamp()) > payload["exp"]:
        if tx.status == "pending":
            tx.status = "expired"
        _record_fraud_alert_and_check_velocity(
            alert_type="expired_qr",
            severity="low",
            description=f"Expired QR request '{tx.request_id}' presented for verification.",
            transaction_id=tx.id,
            user_id=customer_user.id,
            merchant_id=merchant.id,
        )
        raise QRServiceError(
            "EXPIRED_REQUEST",
            "This QR payment request has expired.",
            status=410,
        )

    if tx.status != "pending":
        _record_fraud_alert_and_check_velocity(
            alert_type="replay_attack",
            severity="critical",
            description=f"Ineligible QR state '{tx.status}' presented for verification.",
            transaction_id=tx.id,
            user_id=customer_user.id,
            merchant_id=merchant.id,
        )
        raise QRServiceError(
            "REPLAY_DETECTED",
            "This QR payment request is no longer pending verification.",
            status=409,
        )

    confirmation_token = secrets.token_urlsafe(32)
    challenge_hash = _hash_challenge_token(confirmation_token)
    challenge_expires_at = min(tx.expires_at, now + CONFIRMATION_CHALLENGE_TTL)

    try:
        claimed = _claim_pending_tx_for_confirmation(
            tx,
            customer_id=customer_user.id,
            verified_at=now,
            challenge_hash=challenge_hash,
            challenge_expires_at=challenge_expires_at,
        )
        if not claimed:
            db.session.rollback()
            _record_fraud_alert_and_check_velocity(
                alert_type="replay_attack",
                severity="critical",
                description=f"Concurrent QR verification race detected for request '{tx.request_id}'.",
                transaction_id=tx.id,
                user_id=customer_user.id,
                merchant_id=merchant.id,
            )
            raise QRServiceError(
                "REPLAY_DETECTED",
                "This QR payment request has already been used or claimed (replay detected).",
                status=409,
            )

        db.session.add(
            AuditLog(
                user_id=customer_user.id,
                action="customer.qr_verified",
                details={
                    "transaction_id": tx.id,
                    "request_id": tx.request_id,
                    "merchant_code": merchant.merchant_code,
                    "amount": str(tx.amount),
                    "currency": tx.currency,
                    "key_id": tx.key_id,
                },
                ip_address=ip_address,
            )
        )
        db.session.commit()
    except QRServiceError:
        raise
    except IntegrityError as exc:
        db.session.rollback()
        _record_fraud_alert_and_check_velocity(
            alert_type="replay_attack",
            severity="critical",
            description=f"Duplicate verification constraint hit for request '{tx.request_id}'.",
            transaction_id=tx.id,
            user_id=customer_user.id,
            merchant_id=merchant.id,
        )
        raise QRServiceError(
            "REPLAY_DETECTED",
            "This QR payment request has already been used (replay detected).",
            status=409,
        ) from exc
    except SQLAlchemyError as exc:
        db.session.rollback()
        raise QRServiceError(
            "DATABASE_ERROR",
            "Unable to complete QR verification due to a database error.",
            status=503,
        ) from exc

    return {
        "verification_status": "verified",
        "confirmation_required": True,
        "confirmation_token": confirmation_token,
        "challenge_expires_at": challenge_expires_at.isoformat(),
        "message": "QR signature verified. Choose Pay to complete simulated payment or Cancel to abort.",
        "transaction": _serialize_tx_outcome(tx, merchant),
    }


def _load_and_validate_customer_challenge(
    *,
    customer_user: User,
    request_id: str,
    confirmation_token: str,
) -> tuple[Transaction, Merchant | None, str]:
    clean_rid = (request_id or "").strip()
    clean_token = (confirmation_token or "").strip()
    if not clean_rid or not clean_token:
        raise QRServiceError(
            "VALIDATION_ERROR",
            "Both 'request_id' and 'confirmation_token' are required.",
            status=400,
        )

    q = db.session.query(Transaction)
    if hasattr(q, "options"):
        q = q.options(joinedload(Transaction.merchant))
    tx = q.filter(Transaction.request_id == clean_rid).first()
    if tx is None:
        raise QRServiceError(
            "REQUEST_NOT_FOUND",
            "The requested QR payment record was not found.",
            status=404,
        )

    merchant = getattr(tx, "merchant", None) or db.session.get(Merchant, tx.merchant_id)
    if tx.customer_id != customer_user.id:
        _record_fraud_alert_and_check_velocity(
            alert_type="unauthorized_confirmation",
            severity="high",
            description=(
                f"Customer #{customer_user.id} attempted to act on request "
                f"'{tx.request_id}' not bound to their account."
            ),
            transaction_id=tx.id,
            user_id=customer_user.id,
            merchant_id=tx.merchant_id,
        )
        raise QRServiceError(
            "CHALLENGE_CUSTOMER_MISMATCH",
            "You are not authorized to confirm or cancel this QR payment request.",
            status=403,
        )

    provided_hash = _hash_challenge_token(clean_token)
    stored_hash = tx.challenge_token_hash or ""
    if not stored_hash or not hmac.compare_digest(stored_hash, provided_hash):
        _record_fraud_alert_and_check_velocity(
            alert_type="unauthorized_confirmation",
            severity="high",
            description=f"Invalid confirmation challenge supplied for request '{tx.request_id}'.",
            transaction_id=tx.id,
            user_id=customer_user.id,
            merchant_id=tx.merchant_id,
        )
        raise QRServiceError(
            "INVALID_CONFIRMATION_TOKEN",
            "Invalid or expired payment confirmation challenge.",
            status=403,
        )

    return tx, merchant, provided_hash


def confirm_customer_payment(
    *,
    customer_user: User,
    request_id: str,
    confirmation_token: str,
    ip_address: str | None = None,
) -> dict:
    """Step 2A: Atomically consume nonce and transition verified -> completed."""
    require_stage4_schema("Simulated payment confirmation")
    tx, merchant, _provided_hash = _load_and_validate_customer_challenge(
        customer_user=customer_user,
        request_id=request_id,
        confirmation_token=confirmation_token,
    )

    if tx.status == "completed":
        flush_notification_outbox(transaction_id=tx.id)
        return {
            "payment_status": "completed",
            "idempotent": True,
            "message": "Simulated payment was already completed.",
            "transaction": _serialize_tx_outcome(tx, merchant),
        }

    if tx.status == "cancelled":
        raise QRServiceError(
            "REQUEST_CANCELLED",
            "This payment request has been cancelled and cannot be paid.",
            status=409,
        )

    if tx.status in ("failed", "flagged"):
        raise QRServiceError(
            "INVALID_SIGNATURE",
            "This QR payment request is ineligible for completion.",
            status=400,
        )

    now = utc_now()
    if (
        tx.status == "expired"
        or now > tx.expires_at
        or (tx.challenge_expires_at is not None and now > tx.challenge_expires_at)
    ):
        if tx.status in ("pending", "verified"):
            tx.status = "expired"
        _record_fraud_alert_and_check_velocity(
            alert_type="expired_qr",
            severity="low",
            description=f"Expired QR request '{tx.request_id}' submitted for payment confirmation.",
            transaction_id=tx.id,
            user_id=customer_user.id,
            merchant_id=tx.merchant_id,
        )
        raise QRServiceError(
            "EXPIRED_REQUEST",
            "This QR payment request has expired and can no longer be paid.",
            status=410,
        )

    if tx.status != "verified":
        raise QRServiceError(
            "REPLAY_DETECTED",
            "This QR payment request cannot be confirmed.",
            status=409,
        )

    merchant_owner = (
        getattr(merchant, "user", None) or db.session.get(User, merchant.user_id)
        if merchant
        else None
    )
    if (
        merchant is None
        or merchant_owner is None
        or not merchant_owner.is_active
        or merchant_owner.role != "merchant"
    ):
        raise QRServiceError(
            "INACTIVE_MERCHANT",
            "This merchant account is currently inactive or unauthorized.",
            status=403,
        )

    try:
        _atomic_transition_verified_tx(
            tx,
            customer_id=customer_user.id,
            new_status="completed",
            now=now,
        )
        db.session.add(
            AuditLog(
                user_id=customer_user.id,
                action="customer.payment_completed",
                details={
                    "transaction_id": tx.id,
                    "request_id": tx.request_id,
                    "merchant_code": merchant.merchant_code,
                    "amount": str(tx.amount),
                    "currency": tx.currency,
                    "key_id": tx.key_id,
                },
                ip_address=ip_address,
            )
        )
        stage_payment_completed_outbox(
            tx=tx,
            merchant=merchant,
            customer_user=customer_user,
        )
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        if hasattr(db.session, "expire_all"):
            db.session.expire_all()
        latest = (
            db.session.query(Transaction)
            .filter(Transaction.request_id == tx.request_id)
            .first()
        )
        if latest and latest.status == "completed" and latest.customer_id == customer_user.id:
            flush_notification_outbox(transaction_id=latest.id)
            return {
                "payment_status": "completed",
                "idempotent": True,
                "message": "Simulated payment was already completed.",
                "transaction": _serialize_tx_outcome(latest, merchant),
            }
        if latest and latest.status == "cancelled":
            raise QRServiceError(
                "REQUEST_CANCELLED",
                "This payment request was cancelled and cannot be paid.",
                status=409,
            ) from exc
        _record_fraud_alert_and_check_velocity(
            alert_type="replay_attack",
            severity="critical",
            description=f"Duplicate payment confirmation conflict on request '{tx.request_id}'.",
            transaction_id=tx.id,
            user_id=customer_user.id,
            merchant_id=tx.merchant_id,
        )
        raise QRServiceError(
            "REPLAY_DETECTED",
            "This QR payment request has already been used (replay detected).",
            status=409,
        ) from exc
    except SQLAlchemyError as exc:
        db.session.rollback()
        raise QRServiceError(
            "DATABASE_ERROR",
            "Unable to complete simulated payment due to a database error.",
            status=503,
        ) from exc

    flush_notification_outbox(transaction_id=tx.id)

    return {
        "payment_status": "completed",
        "idempotent": False,
        "message": "Simulated payment completed successfully.",
        "transaction": _serialize_tx_outcome(tx, merchant),
    }


def cancel_customer_payment(
    *,
    customer_user: User,
    request_id: str,
    confirmation_token: str,
    ip_address: str | None = None,
) -> dict:
    """Step 2B: Atomically consume nonce and transition verified -> cancelled."""
    require_stage4_schema("Payment cancellation")
    tx, merchant, _provided_hash = _load_and_validate_customer_challenge(
        customer_user=customer_user,
        request_id=request_id,
        confirmation_token=confirmation_token,
    )

    if tx.status == "cancelled":
        flush_notification_outbox(transaction_id=tx.id)
        return {
            "payment_status": "cancelled",
            "idempotent": True,
            "message": "Payment request was already cancelled.",
            "transaction": _serialize_tx_outcome(tx, merchant),
        }

    if tx.status == "completed":
        raise QRServiceError(
            "ALREADY_COMPLETED",
            "This simulated payment is already completed and cannot be cancelled.",
            status=409,
        )

    now = utc_now()
    if (
        tx.status == "expired"
        or now > tx.expires_at
        or (tx.challenge_expires_at is not None and now > tx.challenge_expires_at)
    ):
        if tx.status in ("pending", "verified"):
            tx.status = "expired"
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
        raise QRServiceError(
            "EXPIRED_REQUEST",
            "This QR payment request has already expired.",
            status=410,
        )

    if tx.status != "verified":
        raise QRServiceError(
            "REPLAY_DETECTED",
            "This QR payment request cannot be cancelled.",
            status=409,
        )

    try:
        _atomic_transition_verified_tx(
            tx,
            customer_id=customer_user.id,
            new_status="cancelled",
            now=now,
        )
        db.session.add(
            AuditLog(
                user_id=customer_user.id,
                action="customer.payment_cancelled",
                details={
                    "transaction_id": tx.id,
                    "request_id": tx.request_id,
                    "merchant_code": merchant.merchant_code if merchant else None,
                    "amount": str(tx.amount),
                    "currency": tx.currency,
                },
                ip_address=ip_address,
            )
        )
        if merchant is not None:
            stage_payment_cancelled_outbox(
                tx=tx,
                merchant=merchant,
                customer_user=customer_user,
                cancelled_by_role="customer",
            )
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        if hasattr(db.session, "expire_all"):
            db.session.expire_all()
        latest = (
            db.session.query(Transaction)
            .filter(Transaction.request_id == tx.request_id)
            .first()
        )
        if latest and latest.status == "cancelled" and latest.customer_id == customer_user.id:
            flush_notification_outbox(transaction_id=latest.id)
            return {
                "payment_status": "cancelled",
                "idempotent": True,
                "message": "Payment request was already cancelled.",
                "transaction": _serialize_tx_outcome(latest, merchant),
            }
        if latest and latest.status == "completed":
            raise QRServiceError(
                "ALREADY_COMPLETED",
                "This simulated payment was already completed and cannot be cancelled.",
                status=409,
            ) from exc
        raise QRServiceError(
            "REPLAY_DETECTED",
            "This QR payment request could not be cancelled due to a state conflict.",
            status=409,
        ) from exc
    except SQLAlchemyError as exc:
        db.session.rollback()
        raise QRServiceError(
            "DATABASE_ERROR",
            "Unable to cancel payment request due to a database error.",
            status=503,
        ) from exc

    flush_notification_outbox(transaction_id=tx.id)

    return {
        "payment_status": "cancelled",
        "idempotent": False,
        "message": "Payment request cancelled. No simulated payment was completed.",
        "transaction": _serialize_tx_outcome(tx, merchant),
    }


def cancel_merchant_pending_request(
    *,
    merchant_user: User,
    request_id: str,
    ip_address: str | None = None,
) -> dict:
    """Allow an authenticated merchant to safely cancel their own unverified pending request."""
    require_stage4_schema("Merchant QR request cancellation")
    merchant = merchant_user.merchant_profile or (
        db.session.query(Merchant).filter(Merchant.user_id == merchant_user.id).first()
    )
    if merchant is None:
        raise QRServiceError(
            "MERCHANT_PROFILE_MISSING",
            "No merchant profile is associated with this account.",
            status=404,
        )

    clean_rid = (request_id or "").strip()
    tx = (
        db.session.query(Transaction)
        .filter(Transaction.request_id == clean_rid)
        .first()
    )
    if tx is None or tx.merchant_id != merchant.id:
        raise QRServiceError(
            "REQUEST_NOT_FOUND",
            "Pending QR request was not found for your merchant account.",
            status=404,
        )

    if tx.status == "cancelled":
        flush_notification_outbox(transaction_id=tx.id)
        return {
            "status": "cancelled",
            "idempotent": True,
            "message": "QR payment request is already cancelled.",
            "transaction": _serialize_tx_outcome(tx, merchant),
        }

    now = utc_now()
    if tx.status == "expired" or now > tx.expires_at:
        if tx.status == "pending":
            tx.status = "expired"
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
        raise QRServiceError(
            "EXPIRED_REQUEST",
            "This QR request has already expired.",
            status=410,
        )

    if tx.status != "pending":
        raise QRServiceError(
            "CANNOT_CANCEL_NON_PENDING",
            f"Requests in '{tx.status}' status cannot be cancelled by the merchant.",
            status=409,
        )

    try:
        if hasattr(db.session, "execute"):
            res = db.session.execute(
                update(Transaction)
                .where(
                    Transaction.id == tx.id,
                    Transaction.merchant_id == merchant.id,
                    Transaction.status == "pending",
                    Transaction.expires_at >= now,
                )
                .values(status="cancelled", cancelled_at=now)
            )
            if int(getattr(res, "rowcount", 0) or 0) != 1:
                raise IntegrityError(
                    "UPDATE transactions",
                    {},
                    Exception("concurrent merchant cancel conflict"),
                )
            db.session.add(
                UsedNonce(
                    nonce=tx.nonce,
                    transaction_id=tx.id,
                    used_at=now,
                )
            )
            tx.status = "cancelled"
            tx.cancelled_at = now
        else:
            with db.session._lock:
                if tx.status != "pending" or (tx.expires_at is not None and now > tx.expires_at):
                    raise IntegrityError(
                        "UPDATE transactions",
                        {},
                        Exception("concurrent merchant cancel conflict"),
                    )
                db.session.add(
                    UsedNonce(
                        nonce=tx.nonce,
                        transaction_id=tx.id,
                        used_at=now,
                    )
                )
                tx.status = "cancelled"
                tx.cancelled_at = now

        db.session.add(
            AuditLog(
                user_id=merchant_user.id,
                action="merchant.qr_cancelled",
                details={
                    "transaction_id": tx.id,
                    "request_id": tx.request_id,
                    "merchant_code": merchant.merchant_code,
                    "amount": str(tx.amount),
                    "currency": tx.currency,
                },
                ip_address=ip_address,
            )
        )
        stage_payment_cancelled_outbox(
            tx=tx,
            merchant=merchant,
            customer_user=None,
            cancelled_by_role="merchant",
        )
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise QRServiceError(
            "CANNOT_CANCEL_NON_PENDING",
            "This QR request is no longer pending and cannot be cancelled.",
            status=409,
        ) from exc
    except SQLAlchemyError as exc:
        db.session.rollback()
        raise QRServiceError(
            "DATABASE_ERROR",
            "Unable to cancel QR request due to a database error.",
            status=503,
        ) from exc

    flush_notification_outbox(transaction_id=tx.id)

    return {
        "status": "cancelled",
        "idempotent": False,
        "message": "Pending QR request cancelled and nonce invalidated.",
        "transaction": _serialize_tx_outcome(tx, merchant),
    }


def hide_customer_payment_record(
    *,
    customer_user: User,
    transaction_id: int,
    ip_address: str | None = None,
) -> Transaction:
    """Presentation-only hide of a customer's own completed/cancelled history item."""
    require_stage4_schema("Hiding payment history items")
    tx = db.session.get(Transaction, transaction_id)
    if tx is None or tx.customer_id != customer_user.id:
        raise QRServiceError(
            "REQUEST_NOT_FOUND",
            "Payment record was not found for your account.",
            status=404,
        )

    if tx.status not in ("completed", "cancelled", "verified"):
        raise QRServiceError(
            "INVALID_STATE",
            "Only completed or cancelled payment records can be hidden from personal history.",
            status=400,
        )

    if tx.hidden_by_customer_at is None:
        now = utc_now()
        tx.hidden_by_customer_at = now
        db.session.add(
            AuditLog(
                user_id=customer_user.id,
                action="customer.payment_hidden_from_view",
                details={
                    "transaction_id": tx.id,
                    "request_id": tx.request_id,
                    "status": tx.status,
                },
                ip_address=ip_address,
            )
        )
        try:
            db.session.commit()
        except SQLAlchemyError as exc:
            db.session.rollback()
            raise QRServiceError(
                "DATABASE_ERROR",
                "Unable to update history visibility due to a database error.",
                status=503,
            ) from exc

    return tx


# Preserve backward-compatible symbol name if referenced externally.
verify_and_consume_qr = verify_qr_request
