import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.extensions import db
from app.models.transaction import Transaction
from app.services.db_resilience import DatabaseUnavailableError
from app.services.schema_readiness import (
    STAGE3_REVISION,
    STAGE4_REVISION,
    STAGE4_TX_COLUMNS,
    apply_stage3_tx_projection,
    clear_schema_readiness_cache,
    get_stage4_schema_readiness,
    safe_tx_attr,
)
from tests.conftest import sign_test_id_token


class _UndefinedTableOrig(Exception):
    pgcode = "42P01"


class _FakeResult:
    def __init__(self, *, first_val=None, scalar_list=None):
        self._first = first_val
        self._scalars = scalar_list or []

    def first(self):
        return self._first

    def scalars(self):
        return SimpleNamespace(all=lambda: list(self._scalars))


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


def test_stage3_sql_projection_omits_0004_columns_and_avoids_lazy_reload():
    stage3_q = apply_stage3_tx_projection(select(Transaction), stage4_ready=False)
    stage3_sql = str(stage3_q.compile(dialect=postgresql.dialect()))
    for col in STAGE4_TX_COLUMNS:
        assert col not in stage3_sql
    assert "transactions.verified_at" in stage3_sql
    assert "transactions.request_id" in stage3_sql

    stage4_q = apply_stage3_tx_projection(select(Transaction), stage4_ready=True)
    stage4_sql = str(stage4_q.compile(dialect=postgresql.dialect()))
    for col in STAGE4_TX_COLUMNS:
        assert col in stage4_sql

    # Simulate an unloaded attribute state without firing any DB query
    tx = Transaction(request_id="rid-safe", merchant_id=1, amount="10.00", currency="INR", nonce="n-safe")
    assert safe_tx_attr(tx, "completed_at") is None


def test_postgres_information_schema_probe_distinguishes_0003_and_0004(app_with_stub_db, monkeypatch):
    app, _stub = app_with_stub_db
    clear_schema_readiness_cache()

    with app.app_context():
        # Simulate live 0003 catalog response
        def exec_0003(stmt, *a, **kw):
            sql = str(stmt)
            if "alembic_version" in sql:
                return _FakeResult(first_val=(STAGE3_REVISION,))
            if "information_schema.columns" in sql:
                return _FakeResult(scalar_list=["id", "request_id", "merchant_id", "status", "verified_at"])
            if "information_schema.tables" in sql:
                return _FakeResult(scalar_list=[])
            raise AssertionError(f"Unexpected write/DDL SQL during schema probe: {sql}")

        monkeypatch.setattr(db.session, "execute", exec_0003, raising=False)
        r3 = get_stage4_schema_readiness(force_refresh=True)
        assert r3.stage4_ready is False
        assert r3.current_revision == STAGE3_REVISION
        assert set(r3.missing_tx_columns) == set(STAGE4_TX_COLUMNS)
        assert set(r3.missing_tables) == {"notifications", "notification_outbox"}

        # Simulate upgraded 0004 catalog response
        def exec_0004(stmt, *a, **kw):
            sql = str(stmt)
            if "alembic_version" in sql:
                return _FakeResult(first_val=(STAGE4_REVISION,))
            if "information_schema.columns" in sql:
                return _FakeResult(scalar_list=["id", *STAGE4_TX_COLUMNS])
            if "information_schema.tables" in sql:
                return _FakeResult(scalar_list=["notifications", "notification_outbox"])
            raise AssertionError(f"Unexpected write/DDL SQL during schema probe: {sql}")

        monkeypatch.setattr(db.session, "execute", exec_0004, raising=False)
        r4 = get_stage4_schema_readiness(force_refresh=True)
        assert r4.stage4_ready is True
        assert r4.current_revision == STAGE4_REVISION
        assert r4.missing_tx_columns == ()
        assert r4.missing_tables == ()

        # Transient network outage must raise DatabaseUnavailableError, never fake 0003
        monkeypatch.setattr(
            db.session,
            "execute",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                OperationalError("SELECT version_num", {}, TimeoutError("timeout"))
            ),
            raising=False,
        )
        with pytest.raises(DatabaseUnavailableError):
            get_stage4_schema_readiness(force_refresh=True)


def test_stage3_routes_remain_operational_while_stage4_routes_gate_and_recover_at_0004(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, _stub = app_with_stub_db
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
    a_csrf = _login(
        admin,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-admin-3",
        email="admin@securepay.test",
        name="SecurePay Admin",
    )

    # Create a Stage 3 signed QR before simulating 0003
    app.config["SIMULATED_SCHEMA_REVISION"] = STAGE3_REVISION

    # 1. /api/health reports Stage 3 readiness cleanly
    with monkeypatch.context() as mp:
        mp.setattr(db.session, "execute", lambda *_a, **_kw: 1, raising=False)
        health_res = cust.get("/api/health")
    assert health_res.status_code == 200
    health_data = health_res.get_json()["data"]
    assert health_data["stage"] == 3
    assert health_data["stage4_ready"] is False
    assert health_data["schema_revision"] == STAGE3_REVISION

    # 2. /api/auth/me succeeds and reports stage4_ready=False safely
    me_res = cust.get("/api/auth/me")
    assert me_res.status_code == 200
    assert me_res.get_json()["data"]["stage4_ready"] is False

    # 3. Read dashboards + Stage 3 QR generation remain available at 0003
    create_res = merch.post(
        "/api/merchant/qr-requests",
        json={"amount": "45.00", "currency": "INR", "expiry_minutes": 5},
        headers={"X-CSRF-Token": m_csrf},
    )
    assert create_res.status_code == 201
    qr_payload = create_res.get_json()["data"]

    m_dash = merch.get("/api/merchant/dashboard")
    assert m_dash.status_code == 200
    assert m_dash.get_json()["data"]["stage4_features_enabled"] is False
    assert m_dash.get_json()["data"]["qr_generation_enabled"] is True

    m_reqs = merch.get("/api/merchant/requests")
    assert m_reqs.status_code == 200
    assert len(m_reqs.get_json()["data"]["items"]) >= 1

    c_dash = cust.get("/api/customer/dashboard")
    assert c_dash.status_code == 200
    assert c_dash.get_json()["data"]["stage4_features_enabled"] is False
    assert c_dash.get_json()["data"]["qr_verification_enabled"] is False

    c_pay = cust.get("/api/customer/payments")
    assert c_pay.status_code == 200
    assert c_pay.get_json()["data"]["stage4_features_enabled"] is False

    a_over = admin.get("/api/admin/overview")
    assert a_over.status_code == 200
    assert a_over.get_json()["data"]["stage4_features_enabled"] is False

    a_tx = admin.get("/api/admin/transactions")
    assert a_tx.status_code == 200
    assert len(a_tx.get_json()["data"]["items"]) >= 1

    # Notifications read degrades gracefully even if DB raises UndefinedTable 42P01
    orig_query = db.session.query
    with monkeypatch.context() as mp:
        mp.setattr(
            db.session,
            "query",
            lambda *ent, **kw: (_ for _ in ()).throw(
                ProgrammingError(
                    "SELECT * FROM notifications",
                    {},
                    _UndefinedTableOrig('relation "notifications" does not exist'),
                )
            )
            if getattr(ent[0] if ent else None, "__name__", "") in {"Notification", "NotificationOutbox"}
            else orig_query(*ent, **kw),
        )
        notif_read = cust.get("/api/notifications")
        assert notif_read.status_code == 200
        assert notif_read.get_json()["data"]["items"] == []
        assert notif_read.get_json()["data"]["schema_ready"] is False

    # 4. Stage 4-only endpoints gate safely with HTTP 503 STAGE4_MIGRATION_REQUIRED
    for method, url, client, csrf, body in (
        ("POST", "/api/customer/verify-qr", cust, c_csrf, {"qr_data": qr_payload["qr_token"]}),
        ("POST", "/api/customer/payments/confirm", cust, c_csrf, {"request_id": qr_payload["request_id"], "confirmation_token": "tok"}),
        ("POST", "/api/customer/payments/cancel", cust, c_csrf, {"request_id": qr_payload["request_id"], "confirmation_token": "tok"}),
        ("POST", f"/api/customer/payments/{qr_payload['id']}/hide", cust, c_csrf, {}),
        ("POST", f"/api/merchant/requests/{qr_payload['request_id']}/cancel", merch, m_csrf, {}),
        ("PATCH", "/api/notifications/1/read", cust, c_csrf, {}),
        ("POST", "/api/notifications/read-all", cust, c_csrf, {}),
    ):
        resp = client.open(
            url,
            method=method,
            json=body,
            headers={"X-CSRF-Token": csrf},
        )
        assert resp.status_code == 503, f"Expected 503 for {method} {url}, got {resp.status_code}"
        err = resp.get_json()["error"]
        assert err["code"] == "STAGE4_MIGRATION_REQUIRED"
        assert err["details"]["required_revision"] == STAGE4_REVISION

    # Admin CSRF verified still intact
    assert a_csrf

    # 5. Once schema advertises 0004, Stage 4 endpoints unlock and work normally
    app.config["SIMULATED_SCHEMA_REVISION"] = STAGE4_REVISION
    verify_ok = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_payload["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert verify_ok.status_code == 200
    conf_tok = verify_ok.get_json()["data"]["confirmation_token"]

    pay_ok = cust.post(
        "/api/customer/payments/confirm",
        json={"request_id": qr_payload["request_id"], "confirmation_token": conf_tok},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert pay_ok.status_code == 200
    assert pay_ok.get_json()["data"]["payment_status"] == "completed"
