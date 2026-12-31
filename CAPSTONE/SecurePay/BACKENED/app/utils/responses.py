from flask import jsonify


def success_response(data=None, message: str | None = None, status: int = 200):
    """Build a standardized JSON success envelope."""
    payload = {"success": True}
    if data is not None:
        payload["data"] = data
    if message is not None:
        payload["message"] = message
    return jsonify(payload), status


def error_response(
    code: str,
    message: str,
    status: int = 400,
    details: dict | list | None = None,
):
    """Build a standardized JSON error envelope."""
    error_obj = {"code": code, "message": message}
    if details is not None:
        error_obj["details"] = details
    return jsonify({"success": False, "error": error_obj}), status

