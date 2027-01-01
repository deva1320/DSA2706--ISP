from decimal import Decimal

from flask import Blueprint, g, request
from sqlalchemy import case, func, select

from app.extensions import db
from app.models.transaction import Transaction
from app.security.auth import roles_required
from app.services.admin_service import (
    list_recent_transactions,
    list_transactions_paginated,
)
from app.services.db_resilience import run_with_db_retry
from app.services.notification_service import count_unread_notifications
from app.services.schema_readiness import get_stage4_schema_readiness
from app.services.qr_service import (
    QRServiceError,
    cancel_customer_payment,
    confirm_customer_payment,
    get_qr_readiness_status,
    hide_customer_payment_record,
    verify_qr_request,
)
from app.utils.responses import error_response, success_response

customer_bp = Blueprint("customer", __name__, url_prefix="/api/customer")


@customer_bp.get("/dashboard")
@roles_required("customer")
def customer_dashboard():
    """Return authenticated Customer workspace data and real payment outcomes."""
    user = g.current_user
    readiness = get_qr_readiness_status()

    def _load_customer_dashboard():
        recent = list_recent_transactions(
            customer_id=user.id,
            statuses=("completed", "cancelled"),
            exclude_hidden_customer=True,
            limit=5,
        )
        if hasattr(db.session, "execute"):
            agg = db.session.execute(
                select(
                    func.coalesce(
                        func.sum(
                            case((Transaction.status == "completed", 1), else_=0)
                        ),
                        0,
                    ).label("completed_cnt"),
                    func.coalesce(
                        func.sum(
                            case((Transaction.status == "cancelled", 1), else_=0)
                        ),
                        0,
                    ).label("cancelled_cnt"),
                    func.coalesce(
                        func.sum(
                            case((Transaction.status == "verified", 1), else_=0)
                        ),
                        0,
                    ).label("verified_cnt"),
                    func.coalesce(
                        func.sum(
                            case(
                                (Transaction.status == "completed", Transaction.amount),
                                else_=0,
                            )
                        ),
                        0,
                    ).label("completed_amt"),
                ).where(Transaction.customer_id == user.id)
            ).one()
            c_cnt = int(agg.completed_cnt or 0)
            x_cnt = int(agg.cancelled_cnt or 0)
            v_cnt = int(agg.verified_cnt or 0)
            c_amt = Decimal(str(agg.completed_amt or 0)).quantize(Decimal("0.01"))
        else:
            c_txs = (
                db.session.query(Transaction)
                .filter(Transaction.customer_id == user.id)
                .all()
            )
            c_cnt = sum(1 for t in c_txs if t.status == "completed")
            x_cnt = sum(1 for t in c_txs if t.status == "cancelled")
            v_cnt = sum(1 for t in c_txs if t.status == "verified")
            c_amt = sum(
                (
                    Decimal(str(t.amount or 0))
                    for t in c_txs
                    if t.status == "completed"
                ),
                Decimal("0.00"),
            ).quantize(Decimal("0.01"))
        unread_cnt = count_unread_notifications(user.id, user.role)
        return recent, c_cnt, x_cnt, v_cnt, c_amt, unread_cnt

    (
        recent_payments,
        completed_count,
        cancelled_count,
        awaiting_count,
        completed_amount_total,
        unread_count,
    ) = run_with_db_retry(
        _load_customer_dashboard,
        operation="customer_dashboard",
        max_attempts=2,
    )
    schema = get_stage4_schema_readiness()

    return success_response(
        data={
            "account": user.to_dict(),
            "stats": {
                "completed_payments_count": completed_count,
                "verified_payments_count": completed_count,
                "cancelled_payments_count": cancelled_count,
                "awaiting_confirmation_count": awaiting_count,
                "total_scans_count": completed_count + cancelled_count + awaiting_count,
                "completed_amount_total": str(completed_amount_total),
                "login_count": user.login_count or 0,
            },
            "recent_payments": recent_payments,
            "unread_notifications_count": unread_count,
            "qr_verification_enabled": readiness["verification_available"] and schema.stage4_ready,
            "stage4_features_enabled": schema.stage4_ready,
            "schema_readiness": schema.to_dict(),
            "qr_readiness": readiness,
        },
        status=200,
    )


@customer_bp.get("/payments")
@roles_required("customer")
def customer_payments():
    """Return paginated, filtered customer payment history (completed & cancelled)."""
    readiness = get_qr_readiness_status()
    page = request.args.get("page", 1, type=int) or 1
    per_page = request.args.get("per_page", 15, type=int) or 15
    search = request.args.get("q", "")
    raw_status = (request.args.get("status") or "").strip().lower()
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")
    include_hidden = (request.args.get("include_hidden") or "").strip().lower() in {
        "1",
        "true",
        "yes",
    }

    status_map = {
        "completed": ("completed",),
        "cancelled": ("cancelled",),
        "verified": ("verified",),
        "expired": ("expired",),
        "all": ("completed", "cancelled", "verified", "expired"),
    }
    statuses = status_map.get(
        raw_status,
        ("completed", "cancelled", "verified", "expired"),
    )

    data = run_with_db_retry(
        lambda: list_transactions_paginated(
            customer_id=g.current_user.id,
            statuses=statuses,
            search=search,
            date_from=date_from,
            date_to=date_to,
            exclude_hidden_customer=not include_hidden,
            page=page,
            per_page=per_page,
        ),
        operation="customer_payments",
        max_attempts=2,
    )
    schema = get_stage4_schema_readiness()
    data["qr_verification_enabled"] = readiness["verification_available"] and schema.stage4_ready
    data["stage4_features_enabled"] = schema.stage4_ready
    data["schema_readiness"] = schema.to_dict()
    data["qr_readiness"] = readiness
    return success_response(data=data, status=200)


@customer_bp.post("/verify-qr")
@roles_required("customer")
def verify_qr():
    """Step 1: Verify decoded QR via ECDSA P-256 and issue confirmation challenge."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return error_response(
            code="VALIDATION_ERROR",
            message="Request body must be valid JSON.",
            status=400,
        )

    raw_qr = payload.get("qr_data")
    if not isinstance(raw_qr, str) or not raw_qr.strip():
        return error_response(
            code="MALFORMED_QR",
            message="Decoded QR content ('qr_data') is required.",
            status=400,
        )

    try:
        result = verify_qr_request(
            customer_user=g.current_user,
            raw_qr=raw_qr,
            ip_address=request.remote_addr,
        )
    except QRServiceError as exc:
        return error_response(
            code=exc.code,
            message=exc.message,
            status=exc.status,
            details=exc.details,
        )

    return success_response(
        data=result,
        message=result["message"],
        status=200,
    )


@customer_bp.post("/payments/confirm")
@roles_required("customer")
def confirm_payment():
    """Step 2A: Confirm simulated payment atomically using server challenge & nonce."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return error_response(
            code="VALIDATION_ERROR",
            message="Request body must be valid JSON.",
            status=400,
        )

    request_id = payload.get("request_id")
    confirmation_token = payload.get("confirmation_token")
    if not isinstance(request_id, str) or not isinstance(confirmation_token, str):
        return error_response(
            code="VALIDATION_ERROR",
            message="Both 'request_id' and 'confirmation_token' are required.",
            status=400,
        )

    try:
        result = confirm_customer_payment(
            customer_user=g.current_user,
            request_id=request_id,
            confirmation_token=confirmation_token,
            ip_address=request.remote_addr,
        )
    except QRServiceError as exc:
        return error_response(
            code=exc.code,
            message=exc.message,
            status=exc.status,
            details=exc.details,
        )

    return success_response(data=result, message=result["message"], status=200)


@customer_bp.post("/payments/cancel")
@roles_required("customer")
def cancel_payment():
    """Step 2B: Cancel verified payment request atomically and invalidate nonce."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return error_response(
            code="VALIDATION_ERROR",
            message="Request body must be valid JSON.",
            status=400,
        )

    request_id = payload.get("request_id")
    confirmation_token = payload.get("confirmation_token")
    if not isinstance(request_id, str) or not isinstance(confirmation_token, str):
        return error_response(
            code="VALIDATION_ERROR",
            message="Both 'request_id' and 'confirmation_token' are required.",
            status=400,
        )

    try:
        result = cancel_customer_payment(
            customer_user=g.current_user,
            request_id=request_id,
            confirmation_token=confirmation_token,
            ip_address=request.remote_addr,
        )
    except QRServiceError as exc:
        return error_response(
            code=exc.code,
            message=exc.message,
            status=exc.status,
            details=exc.details,
        )

    return success_response(data=result, message=result["message"], status=200)


@customer_bp.post("/payments/<int:transaction_id>/hide")
@roles_required("customer")
def hide_payment_history_item(transaction_id: int):
    """Presentation-only hide of an owned history item without deleting records."""
    try:
        tx = hide_customer_payment_record(
            customer_user=g.current_user,
            transaction_id=transaction_id,
            ip_address=request.remote_addr,
        )
    except QRServiceError as exc:
        return error_response(
            code=exc.code,
            message=exc.message,
            status=exc.status,
            details=exc.details,
        )

    return success_response(
        data={
            "id": tx.id,
            "request_id": tx.request_id,
            "hidden_by_customer_at": (
                tx.hidden_by_customer_at.isoformat()
                if tx.hidden_by_customer_at
                else None
            ),
        },
        message="Record hidden from your personal view without altering transaction history.",
        status=200,
    )
