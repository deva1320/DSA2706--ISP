from flask import Blueprint, g, request

from app.security.auth import login_required
from app.services.db_resilience import run_with_db_retry
from app.services.notification_service import (
    count_unread_notifications,
    list_user_notifications_paginated,
    mark_all_notifications_read,
    mark_notification_read,
)
from app.utils.responses import error_response, success_response

notifications_bp = Blueprint("notifications", __name__, url_prefix="/api/notifications")


@notifications_bp.get("")
@login_required
def get_notifications():
    """Return paginated notifications strictly scoped to the authenticated user & role."""
    user = g.current_user
    unread_only = (request.args.get("unread_only") or "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    page = request.args.get("page", 1, type=int) or 1
    per_page = request.args.get("per_page", 15, type=int) or 15

    data = run_with_db_retry(
        lambda: list_user_notifications_paginated(
            user_id=user.id,
            role=user.role,
            unread_only=unread_only,
            page=page,
            per_page=per_page,
        ),
        operation="notifications_list",
        max_attempts=2,
    )
    return success_response(data=data, status=200)


@notifications_bp.patch("/<int:notification_id>/read")
@login_required
def read_single_notification(notification_id: int):
    """Mark one owned notification as read."""
    user = g.current_user
    notif = mark_notification_read(
        user_id=user.id,
        role=user.role,
        notification_id=notification_id,
    )
    if notif is None:
        return error_response(
            code="NOTIFICATION_NOT_FOUND",
            message="Notification was not found.",
            status=404,
        )
    unread_count = count_unread_notifications(user.id, user.role)
    return success_response(
        data={"notification": notif.to_dict(), "unread_count": unread_count},
        status=200,
    )


@notifications_bp.post("/read-all")
@login_required
def read_all_notifications():
    """Mark all unread notifications for the authenticated user & role as read."""
    user = g.current_user
    updated = mark_all_notifications_read(user_id=user.id, role=user.role)
    return success_response(
        data={"marked_read": updated, "unread_count": 0},
        status=200,
    )

