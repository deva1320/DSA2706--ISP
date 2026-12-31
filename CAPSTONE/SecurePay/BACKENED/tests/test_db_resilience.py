import socket
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from app import create_app
from app.extensions import db
from app.services.db_resilience import classify_db_exception, run_with_db_retry
from tests.conftest import sign_test_id_token


def test_classify_db_exception_distinguishes_all_failure_modes_without_secrets():
    # 1. OS DNS resolution failure
    dns_exc = OperationalError(
        "SELECT 1",
        {},
        socket.gaierror(11001, "[Errno 11001] getaddrinfo failed"),
    )
    dns_diag = classify_db_exception(dns_exc)
    assert dns_diag.category == "dns_resolution_failed"
    assert dns_diag.safe_code == "DNS_RESOLUTION_FAILED"
    assert dns_diag.is_transient is True
    assert dns_diag.should_retry is True

    # 2. Connection timeout
    timeout_exc = OperationalError(
        "postgresql://user:super_secret_pw@neon.tech/db",
        {},
        TimeoutError("connection timeout expired"),
    )
    timeout_diag = classify_db_exception(timeout_exc)
    assert timeout_diag.category == "connection_timeout"
    assert timeout_diag.is_transient is True
    assert timeout_diag.should_retry is False
    assert "super_secret_pw" not in timeout_diag.diagnostic_message

    # 3. Connection refused
    refused_exc = OperationalError(
        "SELECT 1",
        {},
        ConnectionRefusedError("connection refused"),
    )
    refused_diag = classify_db_exception(refused_exc)
    assert refused_diag.category == "connection_refused"
    assert refused_diag.is_transient is True
    assert refused_diag.should_retry is True

    # 4. TLS / certificate verification error (non-transient, never retry)
    tls_exc = OperationalError(
        "SELECT 1",
        {},
        RuntimeError("SSL error: certificate verify failed"),
    )
    tls_diag = classify_db_exception(tls_exc)
    assert tls_diag.category == "tls_certificate_error"
    assert tls_diag.is_transient is False
    assert tls_diag.should_retry is False

    # 5. Database authentication error (permanent, never retry)
    class FakeAuthOrig(Exception):
        pgcode = "28P01"

    auth_exc = OperationalError(
        "SELECT 1",
        {},
        FakeAuthOrig("password authentication failed for user"),
    )
    auth_diag = classify_db_exception(auth_exc)
    assert auth_diag.category == "authentication_failed"
    assert auth_diag.is_transient is False
    assert auth_diag.should_retry is False

    # 6. Query / integrity constraint error (permanent, never retry)
    query_exc = IntegrityError("INSERT", {}, Exception("duplicate key"))
    query_diag = classify_db_exception(query_exc)
    assert query_diag.category == "database_query_failure"
    assert query_diag.is_transient is False
    assert query_diag.should_retry is False


def test_run_with_db_retry_recovers_from_stale_pool_disconnect(monkeypatch):
    events = {"rollbacks": 0, "disposes": 0, "attempts": 0}

    monkeypatch.setattr(
        "app.services.db_resilience.reset_db_session_and_pool",
        lambda dispose_pool=False: (
            events.__setitem__("rollbacks", events["rollbacks"] + 1),
            dispose_pool and events.__setitem__("disposes", events["disposes"] + 1),
        ),
    )

    def flaky_after_network_switch():
        events["attempts"] += 1
        if events["attempts"] == 1:
            raise OperationalError(
                "SELECT 1",
                {},
                RuntimeError("server closed the connection unexpectedly: EOF detected"),
            )
        return "recovered"

    result = run_with_db_retry(
        flaky_after_network_switch,
        operation="wifi_to_hotspot",
        max_attempts=2,
        base_delay_seconds=0.0,
    )
    assert result == "recovered"
    assert events["attempts"] == 2
    assert events["rollbacks"] == 1
    assert events["disposes"] == 1


def test_run_with_db_retry_never_retries_permanent_query_or_auth_errors(monkeypatch):
    monkeypatch.setattr(
        "app.services.db_resilience.reset_db_session_and_pool",
        lambda **_kw: None,
    )
    attempts = {"count": 0}

    def permanent_failure():
        attempts["count"] += 1
        raise IntegrityError("INSERT", {}, Exception("unique violation"))

    with pytest.raises(IntegrityError):
        run_with_db_retry(
            permanent_failure,
            operation="permanent",
            max_attempts=3,
            base_delay_seconds=0.0,
        )
    assert attempts["count"] == 1


def test_health_endpoint_reports_dns_diagnostic_and_recovers_when_network_returns(
    monkeypatch,
):
    app = create_app("testing")
    state = {"dns_ok": False, "rollbacks": 0}

    class RecoverableSession:
        def execute(self, _stmt):
            if not state["dns_ok"]:
                raise OperationalError(
                    "SELECT 1",
                    {},
                    socket.gaierror(11001, "[Errno 11001] getaddrinfo failed"),
                )
            return 1

        def rollback(self):
            state["rollbacks"] += 1

        def remove(self):
            return None

    with app.app_context():
        monkeypatch.setattr(db, "session", RecoverableSession())
        client = app.test_client()

        res_down = client.get("/api/health")
        assert res_down.status_code == 503
        down_json = res_down.get_json()
        assert down_json["error"]["code"] == "DATABASE_UNAVAILABLE"
        assert down_json["error"]["details"]["reason"] == "dns_resolution_failed"
        assert "DNS" in down_json["error"]["details"]["diagnostic_message"]
        assert state["rollbacks"] >= 1

        # Network/DNS recovers: subsequent /api/health returns 200 automatically.
        state["dns_ok"] = True
        res_up = client.get("/api/health")
        assert res_up.status_code == 200
        assert res_up.get_json()["data"]["status"] == "healthy"


def test_authenticated_me_returns_503_preserving_cookie_during_outage_and_recovers(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair

    login_res = client.get("/api/auth/google/login")
    params = parse_qs(urlparse(login_res.headers["Location"]).query)
    tok = sign_test_id_token(
        private_key,
        {
            "iss": "https://accounts.google.com",
            "aud": app.config["GOOGLE_CLIENT_ID"],
            "sub": "google-sub-customer-2",
            "email": "lokesh@securepay.test",
            "email_verified": True,
            "name": "Kamasani Lokesh Reddy",
            "nonce": params["nonce"][0],
            "iat": 1700000000,
            "exp": 9999999999,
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

    cb = client.get(f"/api/auth/google/callback?code=ok&state={params['state'][0]}")
    assert cb.status_code == 302
    assert client.get("/api/auth/me").status_code == 200

    # Simulate temporary DB timeout while user switches network.
    orig_query = stub.query

    def failing_query(model):
        raise OperationalError("SELECT", {}, TimeoutError("connection timeout expired"))

    monkeypatch.setattr(stub, "query", failing_query)
    outage_res = client.get("/api/auth/me")
    assert outage_res.status_code == 503
    outage_body = outage_res.get_json()
    assert outage_body["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert outage_body["error"]["details"]["reason"] == "connection_timeout"

    # Connectivity returns: preserved browser session cookie succeeds without re-login.
    monkeypatch.setattr(stub, "query", orig_query)
    recovered_res = client.get("/api/auth/me")
    assert recovered_res.status_code == 200
    assert recovered_res.get_json()["data"]["user"]["email"] == "lokesh@securepay.test"


def test_oauth_callback_recovers_automatically_from_stale_pool_disconnect(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair

    login_res = client.get("/api/auth/google/login")
    params = parse_qs(urlparse(login_res.headers["Location"]).query)
    tok = sign_test_id_token(
        private_key,
        {
            "iss": "https://accounts.google.com",
            "aud": app.config["GOOGLE_CLIENT_ID"],
            "sub": "google-sub-merchant-1",
            "email": "deva@securepay.test",
            "email_verified": True,
            "name": "Voluvoju Deva Chary",
            "nonce": params["nonce"][0],
            "iat": 1700000000,
            "exp": 9999999999,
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

    # Simulate stale pool detected during idempotent preflight SELECT 1 before write tx
    preflight_calls = {"count": 0}
    real_ensure = __import__(
        "app.services.db_resilience", fromlist=["ensure_db_connection_ready"]
    ).ensure_db_connection_ready

    def flaky_preflight(*, operation="db_preflight"):
        def probe():
            preflight_calls["count"] += 1
            if preflight_calls["count"] == 1:
                raise OperationalError(
                    "SELECT 1",
                    {},
                    RuntimeError("server closed the connection unexpectedly"),
                )
            return 1

        return run_with_db_retry(probe, operation=operation, max_attempts=2, base_delay_seconds=0.0)

    monkeypatch.setattr("app.routes.auth.ensure_db_connection_ready", flaky_preflight)

    cb = client.get(f"/api/auth/google/callback?code=ok&state={params['state'][0]}")
    assert cb.status_code == 302
    assert cb.headers["Location"] == "http://localhost:5173/auth/callback"
    assert preflight_calls["count"] == 2
    assert len(stub.sessions) == 1
    assert len([e for e in stub.login_history if e.event_type == "login_success"]) == 1
    assert client.get("/api/auth/me").status_code == 200
    assert callable(real_ensure)


def test_oauth_callback_does_not_blindly_retry_uncertain_commit_failure(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair

    login_res = client.get("/api/auth/google/login")
    params = parse_qs(urlparse(login_res.headers["Location"]).query)
    tok = sign_test_id_token(
        private_key,
        {
            "iss": "https://accounts.google.com",
            "aud": app.config["GOOGLE_CLIENT_ID"],
            "sub": "brand-new-sub-retry-99",
            "email": "retry.customer@securepay.test",
            "email_verified": True,
            "name": "Retry Customer",
            "nonce": params["nonce"][0],
            "iat": 1700000000,
            "exp": 9999999999,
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

    calls = {"commit": 0}
    pre_attempt_user_ids = set(stub.users.keys())

    def failing_commit():
        calls["commit"] += 1
        raise OperationalError(
            "COMMIT",
            {},
            RuntimeError("connection reset by peer"),
        )

    def rollback_cleanup():
        for uid in list(stub.users.keys()):
            if uid not in pre_attempt_user_ids:
                del stub.users[uid]
        stub.sessions.clear()
        stub.login_history = [
            e for e in stub.login_history if e.event_type != "login_success"
        ]

    monkeypatch.setattr(stub, "commit", failing_commit)
    monkeypatch.setattr(stub, "rollback", rollback_cleanup)

    cb = client.get(f"/api/auth/google/callback?code=ok&state={params['state'][0]}")
    assert cb.status_code == 302
    assert cb.headers["Location"] == "http://localhost:5173/login?error=database_unavailable"
    # Uncertain commit must run only once and roll back cleanly without duplicating writes.
    assert calls["commit"] == 1
    assert len(stub.sessions) == 0
    assert client.get("/api/auth/me").status_code == 401


def test_read_dashboard_recovers_after_stale_pool_disconnect_and_qr_replay_stays_enforced(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair

    # 1. Authenticate as Merchant -> generate signed QR
    r_m = client.get("/api/auth/google/login")
    p_m = parse_qs(urlparse(r_m.headers["Location"]).query)
    tok_m = sign_test_id_token(
        private_key,
        {
            "iss": "https://accounts.google.com",
            "aud": app.config["GOOGLE_CLIENT_ID"],
            "sub": "google-sub-merchant-1",
            "email": "deva@securepay.test",
            "email_verified": True,
            "name": "Voluvoju Deva Chary",
            "nonce": p_m["nonce"][0],
            "iat": 1700000000,
            "exp": 9999999999,
        },
    )
    monkeypatch.setattr(
        "app.services.google_oidc.http_session.post",
        lambda *_a, **_kw: SimpleNamespace(status_code=200, json=lambda: {"id_token": tok_m}),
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
    client.get(f"/api/auth/google/callback?code=m1&state={p_m['state'][0]}")
    csrf_m = client.get("/api/auth/me").get_json()["data"]["csrf_token"]
    qr_res = client.post(
        "/api/merchant/qr-requests",
        json={"amount": "150.00", "currency": "INR", "expiry_minutes": 5},
        headers={"X-CSRF-Token": csrf_m, "Origin": "http://localhost:5173"},
    )
    assert qr_res.status_code == 201
    qr_token = qr_res.get_json()["data"]["qr_token"]

    # Simulate transient stale socket on read endpoint /api/merchant/requests
    orig_paginated = __import__(
        "app.routes.merchant", fromlist=["list_transactions_paginated"]
    ).list_transactions_paginated
    read_attempts = {"n": 0}

    def flaky_requests(**kwargs):
        read_attempts["n"] += 1
        if read_attempts["n"] == 1:
            raise OperationalError("SELECT", {}, RuntimeError("EOF detected"))
        return orig_paginated(**kwargs)

    monkeypatch.setattr("app.routes.merchant.list_transactions_paginated", flaky_requests)
    req_list = client.get("/api/merchant/requests")
    assert req_list.status_code == 200
    assert read_attempts["n"] == 2
    assert len(req_list.get_json()["data"]["items"]) == 1

    # 2. Switch to Customer -> verify QR -> simulate pool reset -> verify replay still blocked
    c_client = app.test_client()
    r_c = c_client.get("/api/auth/google/login")
    p_c = parse_qs(urlparse(r_c.headers["Location"]).query)
    tok_c = sign_test_id_token(
        private_key,
        {
            "iss": "https://accounts.google.com",
            "aud": app.config["GOOGLE_CLIENT_ID"],
            "sub": "google-sub-customer-2",
            "email": "lokesh@securepay.test",
            "email_verified": True,
            "name": "Kamasani Lokesh Reddy",
            "nonce": p_c["nonce"][0],
            "iat": 1700000000,
            "exp": 9999999999,
        },
    )
    monkeypatch.setattr(
        "app.services.google_oidc.http_session.post",
        lambda *_a, **_kw: SimpleNamespace(status_code=200, json=lambda: {"id_token": tok_c}),
    )
    c_client.get(f"/api/auth/google/callback?code=c1&state={p_c['state'][0]}")
    csrf_c = c_client.get("/api/auth/me").get_json()["data"]["csrf_token"]

    v1 = c_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_token},
        headers={"X-CSRF-Token": csrf_c, "Origin": "http://localhost:5173"},
    )
    assert v1.status_code == 200
    assert v1.get_json()["data"]["verification_status"] == "verified"

    v_replay = c_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_token},
        headers={"X-CSRF-Token": csrf_c, "Origin": "http://localhost:5173"},
    )
    assert v_replay.status_code == 409
    assert v_replay.get_json()["error"]["code"] == "REPLAY_DETECTED"
    assert any(a.alert_type == "replay_attack" for a in stub.fraud_alerts.values())


def test_concurrent_db_retries_do_not_corrupt_shared_state(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(
        "app.services.db_resilience.reset_db_session_and_pool",
        lambda **_kw: None,
    )

    def worker(worker_id: int) -> int:
        state = {"attempt": 0}

        def op():
            state["attempt"] += 1
            if state["attempt"] == 1:
                raise OperationalError(
                    "SELECT 1",
                    {},
                    RuntimeError("server closed the connection unexpectedly"),
                )
            return worker_id * 10

        return run_with_db_retry(
            op,
            operation=f"concurrent_{worker_id}",
            max_attempts=2,
            base_delay_seconds=0.0,
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(worker, range(12)))

    assert results == [i * 10 for i in range(12)]

