from decimal import Decimal

from flask import Blueprint, current_app, g, request
from sqlalchemy import case, func, select

from app.extensions import db
from app.models.merchant import Merchant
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
    cancel_merchant_pending_request,
    create_signed_qr_request,
    get_qr_readiness_status,
)
from app.services.user_service import (
    MerchantProfileError,
    update_merchant_business_name,
)
from app.utils.responses import error_response, success_response

merchant_bp = Blueprint("merchant", __name__, url_prefix="/api/merchant")


def _get_merchant_profile(user_id: int) -> Merchant | None:
    return db.session.query(Merchant).filter(Merchant.user_id == user_id).first()


@merchant_bp.get("/dashboard")
@roles_required("merchant")
def merchant_dashboard():
    """Return Merchant-only workspace identity and real PostgreSQL transaction metrics."""
    user = g.current_user
    readiness = get_qr_readiness_status()
    supported_currencies = current_app.config.get("QR_SUPPORTED_CURRENCIES", ("INR",))

    def _load_merchant_dashboard():
        m = user.merchant_profile or _get_merchant_profile(user.id)
        t_reqs = 0
        p_reqs = 0
        v_reqs = 0
        c_reqs = 0
        x_reqs = 0
        e_reqs = 0
        c_amount = Decimal("0.00")
        rec_reqs = []

        if m is not None:
            if hasattr(db.session, "execute"):
                agg_stmt = select(
                    func.count(Transaction.id).label("total_cnt"),
                    func.coalesce(
                        func.sum(
                            case((Transaction.status == "pending", 1), else_=0)
                        ),
                        0,
                    ).label("pending_cnt"),
                    func.coalesce(
                        func.sum(
                            case((Transaction.status == "verified", 1), else_=0)
                        ),
                        0,
                    ).label("verified_cnt"),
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
                            case((Transaction.status == "expired", 1), else_=0)
                        ),
                        0,
                    ).label("expired_cnt"),
                    func.coalesce(
                        func.sum(
                            case(
                                (Transaction.status == "completed", Transaction.amount),
                                else_=0,
                            )
                        ),
                        0,
                    ).label("completed_amt"),
                ).where(Transaction.merchant_id == m.id)
                agg_row = db.session.execute(agg_stmt).one()
                t_reqs = int(agg_row.total_cnt or 0)
                p_reqs = int(agg_row.pending_cnt or 0)
                v_reqs = int(agg_row.verified_cnt or 0)
                c_reqs = int(agg_row.completed_cnt or 0)
                x_reqs = int(agg_row.cancelled_cnt or 0)
                e_reqs = int(agg_row.expired_cnt or 0)
                c_amount = Decimal(str(agg_row.completed_amt or 0)).quantize(
                    Decimal("0.01")
                )
            else:
                m_txs = (
                    db.session.query(Transaction)
                    .filter(Transaction.merchant_id == m.id)
                    .all()
                )
                t_reqs = len(m_txs)
                p_reqs = sum(1 for t in m_txs if t.status == "pending")
                v_reqs = sum(1 for t in m_txs if t.status == "verified")
                c_reqs = sum(1 for t in m_txs if t.status == "completed")
                x_reqs = sum(1 for t in m_txs if t.status == "cancelled")
                e_reqs = sum(1 for t in m_txs if t.status == "expired")
                c_amount = sum(
                    (
                        Decimal(str(t.amount or 0))
                        for t in m_txs
                        if t.status == "completed"
                    ),
                    Decimal("0.00"),
                ).quantize(Decimal("0.01"))

            rec_reqs = list_recent_transactions(merchant_id=m.id, limit=5)
        unread_cnt = count_unread_notifications(user.id, user.role)
        return (
            m,
            t_reqs,
            p_reqs,
            v_reqs,
            c_reqs,
            x_reqs,
            e_reqs,
            c_amount,
            rec_reqs,
            unread_cnt,
        )

    (
        merchant,
        total_requests,
        pending_requests,
        verified_requests,
        completed_requests,
        cancelled_requests,
        expired_requests,
        completed_amount_total,
        recent_requests,
        unread_count,
    ) = run_with_db_retry(
        _load_merchant_dashboard,
        operation="merchant_dashboard",
        max_attempts=2,
    )

    schema = get_stage4_schema_readiness()
    return success_response(
        data={
            "account": user.to_dict(),
            "merchant": merchant.to_dict() if merchant else None,
            "stats": {
                "total_qr_requests": total_requests,
                "pending_requests": pending_requests,
                "verified_requests": verified_requests,
                "completed_transactions": completed_requests,
                "verified_transactions": completed_requests,
                "cancelled_requests": cancelled_requests,
                "expired_requests": expired_requests,
                "completed_amount_total": str(completed_amount_total),
            },
            "recent_requests": recent_requests,
            "unread_notifications_count": unread_count,
            "qr_generation_enabled": readiness["signing_available"],
            "stage4_features_enabled": schema.stage4_ready,
            "schema_readiness": schema.to_dict(),
            "key_id": readiness["active_key_id"],
            "qr_readiness": readiness,
            "supported_currencies": list(supported_currencies),
        },
        status=200,
    )


@merchant_bp.get("/requests")
@roles_required("merchant")
def merchant_requests():
    """Return paginated, filtered QR payment requests belonging strictly to this merchant."""
    user = g.current_user
    readiness = get_qr_readiness_status()
    page = request.args.get("page", 1, type=int) or 1
    per_page = request.args.get("per_page", 15, type=int) or 15
    search = request.args.get("q", "")
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")
    raw_status = (request.args.get("status") or "").strip().lower()
    status_filter_map = {
        "pending": ("pending",),
        "verified": ("verified",),
        "completed": ("completed",),
        "cancelled": ("cancelled",),
        "expired": ("expired",),
        "failed": ("failed", "flagged"),
    }
    statuses = status_filter_map.get(raw_status)

    def _load_requests():
        m = user.merchant_profile or _get_merchant_profile(user.id)
        if m is None:
            return {
                "items": [],
                "total": 0,
                "page": 1,
                "per_page": 15,
                "total_pages": 1,
            }
        return list_transactions_paginated(
            merchant_id=m.id,
            statuses=statuses,
            search=search,
            date_from=date_from,
            date_to=date_to,
            page=page,
            per_page=per_page,
        )

    data = run_with_db_retry(
        _load_requests,
        operation="merchant_requests",
        max_attempts=2,
    )
    schema = get_stage4_schema_readiness()
    data["qr_generation_enabled"] = readiness["signing_available"]
    data["stage4_features_enabled"] = schema.stage4_ready
    data["schema_readiness"] = schema.to_dict()
    data["qr_readiness"] = readiness
    return success_response(data=data, status=200)


@merchant_bp.post("/requests/<string:request_id>/cancel")
@roles_required("merchant")
def cancel_merchant_request(request_id: str):
    """Cancel an owned pending QR request cleanly without deleting records."""
    try:
        result = cancel_merchant_pending_request(
            merchant_user=g.current_user,
            request_id=request_id,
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


@merchant_bp.post("/qr-requests")
@roles_required("merchant")
def create_qr_request():
    """Generate and persist an ECDSA P-256 signed QR payment request for this merchant."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return error_response(
            code="VALIDATION_ERROR",
            message="Request body must be valid JSON.",
            status=400,
        )

    try:
        result = create_signed_qr_request(
            merchant_user=g.current_user,
            raw_amount=payload.get("amount"),
            currency=payload.get("currency"),
            expiry_minutes=payload.get("expiry_minutes", 5),
            description=payload.get("description"),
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
        message="Signed QR payment request created.",
        status=201,
    )


@merchant_bp.patch("/profile")
@roles_required("merchant")
def update_merchant_profile():
    """Update the authenticated merchant's editable business profile fields."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return error_response(
            code="VALIDATION_ERROR",
            message="Request body must be valid JSON.",
            status=400,
        )

    immutable_keys = ("merchant_code", "merchant_id", "id", "user_id", "public_key")
    forbidden_present = tuple(k for k in immutable_keys if k in payload)

    try:
        merchant, previous_name, changed = update_merchant_business_name(
            merchant_user=g.current_user,
            raw_name=payload.get("merchant_name"),
            forbidden_fields_present=forbidden_present,
            ip_address=request.remote_addr,
        )
    except MerchantProfileError as exc:
        return error_response(code=exc.code, message=exc.message, status=exc.status)

    return success_response(
        data={
            "merchant": merchant.to_dict(),
            "previous_merchant_name": previous_name,
            "changed": changed,
        },
        message=(
            "Business name updated successfully."
            if changed
            else "Business name is already up to date."
        ),
        status=200,
    )
