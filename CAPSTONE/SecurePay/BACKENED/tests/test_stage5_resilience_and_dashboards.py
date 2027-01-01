import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from sqlalchemy.exc import OperationalError

from app.extensions import db
from app.models.transaction import Transaction
from app.models.user import User
from app.services.db_resilience import classify_db_exception, run_with_db_retry
from app.services.notification_service import (
    count_unread_notifications,
    list_user_notifications_paginated,
)
from app.services.schema_readiness import STAGE3_REVISION, STAGE4_REVISION
from tests.conftest import sign_test_id_token


def _login(client, app, monkeypatch, rsa_keypair, *, sub, email, name):
    private_key, jwks = rsa_keypair
    login_res = client.get("/api/auth/google/login")
    params = parse_qs(urlparse(login_res.headers["Location"]).query)
    now = int(time.time())
    tok = sign_test_id_token(
        private_key,
        {
            "iss": "https://accounts.google.com",
            "aud": app.config["GOOGLE_CLIENT_ID"],
            "sub": sub,
            "email": email,
            "email_verified": True,
            "name": name,
            "nonce": params["nonce"][0],
            "iat": now,
            "exp": now + 300,
        },
    )
    monkeypatch.setattr(
        "app.services.google_oidc.http_session.post",
        lambda *_a, **_kw: SimpleNamespace(status_code=200, json=lambda: {"id_token": tok}),
    )
    monkeypatch.setattr(
        "app.services.google_oidc.http_session.get",
        lambda *_a, **_kw: SimpleNamespace(
            status_code=200,
            headers={"Cache-Control": "public, max-age=1800"},
            raise_for_status=lambda: None,
            json=lambda: jwks,
        ),
    )
    cb = client.get(f"/api/auth/google/callback?code=c&state={params['state'][0]}")
    assert cb.status_code == 302
    me = client.get("/api/auth/me")
    return me.get_json()["data"]["csrf_token"]


def test_neon_ssl_idle_drop_is_transient_and_retried_while_cert_errors_stay_permanent(monkeypatch):
    ssl_drop = OperationalError(
        "SELECT 1",
        {},
        RuntimeError("SSL connection has been closed unexpectedly"),
    )
    diag = classify_db_exception(ssl_drop)
    assert diag.category == "database_unavailable"
    assert diag.is_transient is True
    assert diag.should_retry is True

    cert_err = OperationalError(
        "SELECT 1",
        {},
        RuntimeError("SSL error: certificate verify failed"),
    )
    cert_diag = classify_db_exception(cert_err)
    assert cert_diag.category == "tls_certificate_error"
    assert cert_diag.is_transient is False
    assert cert_diag.should_retry is False

    events = {"attempts": 0, "resets": 0}
    monkeypatch.setattr(
        "app.services.db_resilience.reset_db_session_and_pool",
        lambda dispose_pool=False: events.__setitem__("resets", events["resets"] + 1),
    )

    def flaky():
        events["attempts"] += 1
        if events["attempts"] == 1:
            raise ssl_drop
        return "recovered"

    assert run_with_db_retry(flaky, operation="test_ssl_idle_drop", max_attempts=2) == "recovered"
    assert events["attempts"] == 2
    assert events["resets"] == 1


def test_notifications_at_stage3_do_not_call_session_remove_or_detach_models(
    app_with_stub_db, monkeypatch
):
    app, stub = app_with_stub_db
    app.config["SIMULATED_SCHEMA_REVISION"] = STAGE3_REVISION
    removes = {"count": 0}
    orig_remove = db.session.remove

    def track_remove():
        removes["count"] += 1
        return orig_remove()

    monkeypatch.setattr(db.session, "remove", track_remove)

    with app.app_context():
        cust = db.session.query(User).filter(User.role == "customer").first()
        assert cust is not None
        assert count_unread_notifications(cust.id, "customer") == 0
        listing = list_user_notifications_paginated(user_id=cust.id, role="customer")
        assert listing["schema_ready"] is False
        assert listing["items"] == []
        # Must not have torn down the active request session mid-flight
        assert removes["count"] == 0


def test_three_role_dashboards_compute_accurate_server_breakdowns_and_ownership(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch = app.test_client()
    cust = app.test_client()
    admin = app.test_client()

    m_csrf = _login(
        merch,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    c_csrf = _login(
        cust,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    _login(
        admin,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-admin-3",
        email="admin@securepay.test",
        name="SecurePay Admin",
    )

    app.config["SIMULATED_SCHEMA_REVISION"] = STAGE4_REVISION

    # Seed 6 merchant requests across statuses (>5 to exceed recent_requests limit)
    for idx in range(5):
        r = merch.post(
            "/api/merchant/qr-requests",
            json={"amount": "10.00", "currency": "INR", "expiry_minutes": 5},
            headers={"X-CSRF-Token": m_csrf},
        )
        assert r.status_code == 201

    completed_qr = merch.post(
        "/api/merchant/qr-requests",
        json={"amount": "125.50", "currency": "INR", "expiry_minutes": 5},
        headers={"X-CSRF-Token": m_csrf},
    ).get_json()["data"]

    ver = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": completed_qr["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert ver.status_code == 200
    tok = ver.get_json()["data"]["confirmation_token"]

    pay = cust.post(
        "/api/customer/payments/confirm",
        json={"request_id": completed_qr["request_id"], "confirmation_token": tok},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert pay.status_code == 200

    # Mark one pending tx expired in stub
    pending_ids = [t.id for t in stub.transactions.values() if t.status == "pending"]
    stub.transactions[pending_ids[0]].status = "expired"

    # Merchant overview must report exact DB counts (4 pending, 1 expired, 1 completed, INR 125.50)
    m_dash = merch.get("/api/merchant/dashboard").get_json()["data"]
    assert m_dash["stats"]["total_qr_requests"] == 6
    assert m_dash["stats"]["pending_requests"] == 4
    assert m_dash["stats"]["expired_requests"] == 1
    assert m_dash["stats"]["completed_transactions"] == 1
    assert m_dash["stats"]["completed_amount_total"] == "125.50"
    assert len(m_dash["recent_requests"]) == 5

    # Customer overview must report 1 completed payment totaling 125.50
    c_dash = cust.get("/api/customer/dashboard").get_json()["data"]
    assert c_dash["stats"]["completed_payments_count"] == 1
    assert c_dash["stats"]["completed_amount_total"] == "125.50"
    assert c_dash["stats"]["total_scans_count"] == 1

    # Admin overview must include transaction breakdown + recent transactions + recent activity
    a_dash = admin.get("/api/admin/overview").get_json()["data"]
    assert a_dash["stats"]["transactions_count"] == 6
    assert a_dash["stats"]["transactions_by_status"]["completed"] == 1
    assert a_dash["stats"]["transactions_by_status"]["pending"] == 4
    assert a_dash["stats"]["transactions_by_status"]["expired"] == 1
    assert len(a_dash["recent_transactions"]) == 5
    assert len(a_dash["recent_activity"]) >= 1

    # Customer cannot access Admin or Merchant routes (403)
    assert cust.get("/api/admin/overview").status_code == 403
    assert cust.get("/api/merchant/dashboard").status_code == 403
    # Merchant cannot access Customer or Admin routes (403)
    assert merch.get("/api/customer/dashboard").status_code == 403
    assert merch.get("/api/admin/transactions").status_code == 403
    assert cust.get("/api/admin/login-history").status_code == 403

    # Admin Overview includes notification system status cleanly
    assert a_dash["notification_system"]["schema_ready"] is True
    assert a_dash["notification_system"]["status"] == "operational"
    assert a_dash["notification_system"]["delivered_outbox"] >= 2

    # Admin Login History lists sanitized Google OAuth events without secrets
    lh_res = admin.get("/api/admin/login-history?event_type=login_success")
    assert lh_res.status_code == 200
    lh_data = lh_res.get_json()["data"]
    assert lh_data["total"] >= 3
    assert all(item["event_type"] == "login_success" for item in lh_data["items"])
    assert all("session_token" not in item for item in lh_data["items"])

    # Admin Transactions supports customer_id filtering
    tx_by_cust = admin.get("/api/admin/transactions?customer_id=2")
    assert tx_by_cust.status_code == 200
    assert tx_by_cust.get_json()["data"]["total"] == 1

    # Customer Payments supports status=expired and status=verified filters
    assert cust.get("/api/customer/payments?status=completed").get_json()["data"]["total"] == 1
    assert cust.get("/api/customer/payments?status=expired").get_json()["data"]["total"] == 0

