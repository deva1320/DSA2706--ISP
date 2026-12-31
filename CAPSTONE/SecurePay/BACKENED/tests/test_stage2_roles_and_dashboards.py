import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from tests.conftest import sign_test_id_token


def _login_as(client, app, monkeypatch, rsa_keypair, *, sub, email, name):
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
        lambda *_a, **_kw: SimpleNamespace(
            status_code=200, json=lambda: {"id_token": tok}
        ),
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
    cb = client.get(f"/api/auth/google/callback?code=code&state={params['state'][0]}")
    assert cb.status_code == 302
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    return me.get_json()["data"]["csrf_token"]


def test_returning_roles_preserved_across_logins(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, _ = app_with_stub_db

    _login_as(
        client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    assert client.get("/api/auth/me").get_json()["data"]["user"]["role"] == "merchant"

    _login_as(
        client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-admin-3",
        email="rakesh@securepay.test",
        name="Kathi Rakesh",
    )
    assert client.get("/api/auth/me").get_json()["data"]["user"]["role"] == "admin"

    _login_as(
        client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    assert client.get("/api/auth/me").get_json()["data"]["user"]["role"] == "customer"


def test_admin_can_convert_customer_to_merchant_and_back_with_audit_log_and_session_revocation(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    admin_client = app.test_client()
    customer_client = app.test_client()

    # Customer logs in and has an active session
    _login_as(
        customer_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    assert customer_client.get("/api/customer/dashboard").status_code == 200
    assert customer_client.get("/api/merchant/dashboard").status_code == 403

    # Admin logs in and converts Customer (id=2) -> Merchant
    admin_csrf = _login_as(
        admin_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-admin-3",
        email="rakesh@securepay.test",
        name="Kathi Rakesh",
    )

    list_res = admin_client.get("/api/admin/users?role=customer")
    assert list_res.status_code == 200
    assert any(u["email"] == "lokesh@securepay.test" for u in list_res.get_json()["data"]["items"])

    promote_res = admin_client.patch(
        "/api/admin/users/2/role",
        json={"role": "merchant", "reason": "Approved merchant onboarding"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert promote_res.status_code == 200
    body = promote_res.get_json()["data"]
    assert body["previous_role"] == "customer"
    assert body["new_role"] == "merchant"
    assert body["user"]["merchant"]["merchant_code"] == "MRC-00002"
    assert body["revoked_sessions"] == 1

    # Old customer session cookie is immediately revoked (no stale frontend/session permissions)
    assert customer_client.get("/api/auth/me").status_code == 401

    # Re-authenticating grants Merchant dashboard access and blocks Customer-only dashboard
    new_merchant_csrf = _login_as(
        customer_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    assert new_merchant_csrf
    assert customer_client.get("/api/merchant/dashboard").status_code == 200
    assert customer_client.get("/api/customer/dashboard").status_code == 403

    # Admin converts Merchant (id=2) back -> Customer
    demote_res = admin_client.patch(
        "/api/admin/users/2/role",
        json={"role": "customer", "reason": "Returned to standard user"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert demote_res.status_code == 200
    assert demote_res.get_json()["data"]["new_role"] == "customer"

    # Old merchant session is revoked immediately and Merchant API is blocked
    assert customer_client.get("/api/merchant/dashboard").status_code == 401

    # Audit logs recorded both conversions
    role_logs = [a for a in stub.audit_logs if a.action == "admin.user_role_changed"]
    assert len(role_logs) == 2
    assert role_logs[0].details["previous_role"] == "customer"
    assert role_logs[0].details["new_role"] == "merchant"
    assert role_logs[1].details["previous_role"] == "merchant"
    assert role_logs[1].details["new_role"] == "customer"


def test_non_admin_cannot_access_admin_endpoints_or_self_promote(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, _ = app_with_stub_db
    cust_client = app.test_client()
    merch_client = app.test_client()

    cust_csrf = _login_as(
        cust_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    assert cust_client.get("/api/admin/users").status_code == 403
    assert cust_client.get("/api/admin/overview").status_code == 403
    assert cust_client.get("/api/admin/audit-logs").status_code == 403
    assert cust_client.post("/api/merchant/qr-requests").status_code == 403
    assert (
        cust_client.patch(
            "/api/admin/users/2/role",
            json={"role": "merchant"},
            headers={"X-CSRF-Token": cust_csrf},
        ).status_code
        == 403
    )

    merch_csrf = _login_as(
        merch_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    assert merch_client.get("/api/admin/users").status_code == 403
    assert (
        merch_client.patch(
            "/api/admin/users/1/role",
            json={"role": "customer"},
            headers={"X-CSRF-Token": merch_csrf},
        ).status_code
        == 403
    )
    # Merchant can create signed QR requests (201)
    qr_res = merch_client.post(
        "/api/merchant/qr-requests",
        json={"amount": "125.00", "currency": "INR", "expiry_minutes": 5},
        headers={"X-CSRF-Token": merch_csrf},
    )
    assert qr_res.status_code == 201


def test_admin_account_cannot_be_converted_and_failed_commit_rolls_back(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    admin_client = app.test_client()

    admin_csrf = _login_as(
        admin_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-admin-3",
        email="rakesh@securepay.test",
        name="Kathi Rakesh",
    )

    # Admin account (id=3) cannot be converted to customer or merchant
    r_admin = admin_client.patch(
        "/api/admin/users/3/role",
        json={"role": "customer"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert r_admin.status_code == 403
    assert r_admin.get_json()["error"]["code"] == "ADMIN_ROLE_PROTECTED"

    # Cannot convert to 'admin' via user management endpoint
    r_escalate = admin_client.patch(
        "/api/admin/users/2/role",
        json={"role": "admin"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert r_escalate.status_code == 400
    assert r_escalate.get_json()["error"]["code"] == "INVALID_TARGET_ROLE"

    # Simulated commit error triggers rollback cleanly
    rollback_called = False

    def fail_commit():
        raise SQLAlchemyError("simulated commit error")

    def track_rollback():
        nonlocal rollback_called
        rollback_called = True

    monkeypatch.setattr(db.session, "commit", fail_commit)
    monkeypatch.setattr(db.session, "rollback", track_rollback)

    r_fail = admin_client.patch(
        "/api/admin/users/2/role",
        json={"role": "merchant"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert r_fail.status_code == 503
    assert rollback_called is True


def test_admin_overview_calculations_empty_zeros_no_duplicates_and_db_failure(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from sqlalchemy.exc import OperationalError

    from app.models.audit_log import AuditLog
    from app.models.fraud_alert import FraudAlert
    from app.models.transaction import Transaction
    from app.services.admin_service import get_admin_overview_stats

    app, stub = app_with_stub_db
    admin_client = app.test_client()
    _login_as(
        admin_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-admin-3",
        email="rakesh@securepay.test",
        name="Kathi Rakesh",
    )

    # Empty transaction / fraud alert categories return exact 0s (not None or missing)
    res_empty = admin_client.get("/api/admin/overview")
    assert res_empty.status_code == 200
    stats_empty = res_empty.get_json()["data"]["stats"]
    assert stats_empty["users"] == {
        "total": 6,
        "active": 5,
        "customers": 2,
        "merchants": 2,
        "admins": 1,
    } or stats_empty["users"]["total"] == len(stub.users)
    assert stats_empty["transactions_count"] == 0
    assert stats_empty["open_fraud_alerts_count"] == 0

    # Add multiple transactions, open vs resolved fraud alerts, and audit logs without join inflation
    now = datetime.now(timezone.utc)
    stub.add(
        Transaction(
            merchant_id=10,
            customer_id=2,
            amount="100.00",
            currency="INR",
            nonce="n-adm-1",
            expires_at=now + timedelta(minutes=5),
            status="pending",
        )
    )
    stub.add(
        Transaction(
            merchant_id=10,
            customer_id=2,
            amount="200.00",
            currency="INR",
            nonce="n-adm-2",
            expires_at=now + timedelta(minutes=5),
            status="verified",
        )
    )
    stub.add(
        FraudAlert(
            transaction_id=1,
            user_id=2,
            merchant_id=10,
            alert_type="invalid_signature",
            description="Open alert",
            severity="high",
            status="open",
        )
    )
    stub.add(
        FraudAlert(
            transaction_id=2,
            user_id=2,
            merchant_id=10,
            alert_type="expired_qr",
            description="Resolved alert",
            severity="low",
            status="resolved",
        )
    )
    stub.add(AuditLog(user_id=3, action="test.audit_1"))
    stub.add(AuditLog(user_id=3, action="test.audit_2"))

    res_pop = admin_client.get("/api/admin/overview")
    assert res_pop.status_code == 200
    stats_pop = res_pop.get_json()["data"]["stats"]
    assert stats_pop["transactions_count"] == 2
    assert stats_pop["open_fraud_alerts_count"] == 1
    assert stats_pop["merchants_count"] == len(stub.merchants)
    assert stats_pop["audit_logs_count"] == len(stub.audit_logs)

    # Verify PostgreSQL SQLAlchemy scalar-subquery branch directly
    with app.app_context():
        fake_row = SimpleNamespace(
            total_users=4,
            customer_count=2,
            merchant_count=1,
            admin_count=1,
            active_users=4,
            merchants_count=1,
            transactions_count=3,
            open_fraud_alerts=0,
            audit_logs_count=11,
        )
        fake_session = SimpleNamespace(
            execute=lambda _stmt: SimpleNamespace(one=lambda: fake_row),
            rollback=lambda: None,
            remove=lambda: None,
        )
        with monkeypatch.context() as scoped:
            scoped.setattr("app.services.admin_service.db.session", fake_session)
            pg_stats = get_admin_overview_stats()
        assert pg_stats == {
            "users": {
                "total": 4,
                "active": 4,
                "customers": 2,
                "merchants": 1,
                "admins": 1,
            },
            "merchants_count": 1,
            "transactions_count": 3,
            "open_fraud_alerts_count": 0,
            "audit_logs_count": 11,
        }

    # Database failure returns 503 DATABASE_UNAVAILABLE (never 200 with zero values)
    monkeypatch.setattr(
        "app.routes.admin.get_admin_overview_stats",
        lambda: (_ for _ in ()).throw(
            OperationalError("SELECT", {}, TimeoutError("connection timeout expired"))
        ),
    )
    res_fail = admin_client.get("/api/admin/overview")
    assert res_fail.status_code == 503
    assert res_fail.get_json()["error"]["code"] == "DATABASE_UNAVAILABLE"

