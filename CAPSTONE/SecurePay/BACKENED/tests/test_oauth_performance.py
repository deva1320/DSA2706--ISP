import logging
import time
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from app.models.base import utc_now
from app.services.google_oidc import clear_jwks_cache
from tests.conftest import sign_test_id_token


def _mock_google_transport(
    monkeypatch,
    *,
    private_key,
    jwks,
    claims,
    jwks_calls_counter=None,
    token_delay_s=0.0,
    jwks_delay_s=0.0,
):
    def fake_post(*_args, **_kwargs):
        if token_delay_s > 0:
            time.sleep(token_delay_s)
        tok = sign_test_id_token(private_key, claims)
        return SimpleNamespace(status_code=200, json=lambda: {"id_token": tok})

    def fake_get(*_args, **_kwargs):
        if jwks_calls_counter is not None:
            jwks_calls_counter["count"] += 1
        if jwks_delay_s > 0:
            time.sleep(jwks_delay_s)
        return SimpleNamespace(
            status_code=200,
            headers={"Cache-Control": "public, max-age=1800"},
            raise_for_status=lambda: None,
            json=lambda: jwks,
        )

    monkeypatch.setattr("app.services.google_oidc.http_session.post", fake_post)
    monkeypatch.setattr("app.services.google_oidc.http_session.get", fake_get)


def _run_login_flow(
    client,
    app,
    monkeypatch,
    *,
    private_key,
    jwks,
    sub,
    email,
    name,
    cid,
    jwks_calls_counter=None,
    jwks_delay_s=0.0,
):
    t_login0 = time.perf_counter()
    login_res = client.get(f"/api/auth/google/login?cid={cid}")
    login_ms = (time.perf_counter() - t_login0) * 1000.0
    assert login_res.status_code == 302
    assert login_res.headers.get("X-Auth-Correlation-Id") == cid
    assert "oauth_init;dur=" in login_res.headers.get("Server-Timing", "")

    params = parse_qs(urlparse(login_res.headers["Location"]).query)
    now = int(time.time())
    _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks=jwks,
        jwks_calls_counter=jwks_calls_counter,
        jwks_delay_s=jwks_delay_s,
        claims={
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

    t_cb0 = time.perf_counter()
    cb_res = client.get(
        f"/api/auth/google/callback?code=auth_code_{cid}&state={params['state'][0]}"
    )
    cb_ms = (time.perf_counter() - t_cb0) * 1000.0
    assert cb_res.status_code == 302
    assert cb_res.headers["Location"] == "http://localhost:5173/auth/callback"

    t_me0 = time.perf_counter()
    me_res = client.get("/api/auth/me")
    me_ms = (time.perf_counter() - t_me0) * 1000.0
    assert me_res.status_code == 200
    assert me_res.headers.get("X-Auth-Correlation-Id") == cid
    assert "auth_me;dur=" in me_res.headers.get("Server-Timing", "")

    me_data = me_res.get_json()["data"]
    assert me_data["timing"]["cid"] == cid
    return {
        "login_ms": login_ms,
        "callback_ms": cb_ms,
        "me_ms": me_ms,
        "me_data": me_data,
    }


def test_cold_vs_warm_login_jwks_cache_correlation_and_zero_secret_logs(
    client, app_with_stub_db, rsa_keypair, monkeypatch, caplog
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    jwks_calls = {"count": 0}
    clear_jwks_cache()

    flush_calls = {"count": 0}
    orig_flush = stub.flush

    def tracked_flush():
        flush_calls["count"] += 1
        return orig_flush()

    monkeypatch.setattr(stub, "flush", tracked_flush)

    with caplog.at_level(logging.INFO):
        # 1. Cold start login (JWKS cache miss -> fetches JWKS once)
        cold = _run_login_flow(
            client,
            app,
            monkeypatch,
            private_key=private_key,
            jwks=jwks,
            sub="google-sub-customer-2",
            email="lokesh@securepay.test",
            name="Kamasani Lokesh Reddy",
            cid="sp_cold_001",
            jwks_calls_counter=jwks_calls,
            jwks_delay_s=0.05,
        )
        assert jwks_calls["count"] == 1
        # Existing user skips redundant pre-commit flush when commit=False
        assert flush_calls["count"] == 0

        # 2. Warm second login (JWKS cached -> 0 JWKS HTTP fetches)
        warm = _run_login_flow(
            client,
            app,
            monkeypatch,
            private_key=private_key,
            jwks=jwks,
            sub="google-sub-customer-2",
            email="lokesh@securepay.test",
            name="Kamasani Lokesh Reddy",
            cid="sp_warm_002",
            jwks_calls_counter=jwks_calls,
            jwks_delay_s=0.05,
        )
        assert jwks_calls["count"] == 1
        assert warm["callback_ms"] < cold["callback_ms"]
        assert flush_calls["count"] == 0

    log_text = caplog.text
    assert "cid=sp_cold_001 stage=callback_enter" in log_text
    assert "cid=sp_cold_001 stage=token_exchange status=ok" in log_text
    assert "cid=sp_cold_001 stage=id_token_verification status=ok" in log_text
    assert "cid=sp_cold_001 stage=db_preflight status=ok" in log_text
    assert "cid=sp_cold_001 stage=user_and_session status=ok" in log_text
    assert "jwks_hit=False" in log_text
    assert "cid=sp_warm_002 stage=callback_enter" in log_text
    assert "jwks_hit=True" in log_text
    assert "auth_code_" not in log_text
    assert "lokesh@securepay.test" not in log_text
    assert app.config["GOOGLE_CLIENT_SECRET"] not in log_text


def test_callback_stage_diagnostic_logging_correlation_unavailable_and_failure_isolation(
    client, app_with_stub_db, rsa_keypair, monkeypatch, caplog
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair

    # 1. Callback without session/cid emits cid=unavailable and rejects safely
    with caplog.at_level(logging.INFO):
        unavail_res = client.get("/api/auth/google/callback?code=no_cookie_code&state=no_cookie_state")
    assert unavail_res.status_code == 302
    assert "error=invalid_oauth_state" in unavail_res.headers["Location"]
    assert "cid=unavailable stage=callback_enter" in caplog.text
    assert "cid=unavailable stage=state_pkce_validation code=INVALID_OAUTH_STATE" in caplog.text
    assert "no_cookie_code" not in caplog.text
    assert "no_cookie_state" not in caplog.text

    caplog.clear()

    # 2. Failure after initiation preserves correlation ID while redacting secrets/tokens/PII
    login_res = client.get("/api/auth/google/login?cid=sp_fail_trace_01")
    assert login_res.status_code == 302
    params = parse_qs(urlparse(login_res.headers["Location"]).query)

    raw_code = "secret-callback-auth-code-007"
    with client.session_transaction() as sess:
        raw_verifier = sess.get("oauth_code_verifier", "")
    raw_state = params["state"][0]
    raw_nonce = params["nonce"][0]

    now = int(time.time())
    tok = sign_test_id_token(
        private_key,
        {
            "iss": "https://accounts.google.com",
            "aud": app.config["GOOGLE_CLIENT_ID"],
            "sub": "google-sub-customer-2",
            "email": "lokesh@securepay.test",
            "email_verified": True,
            "name": "Kamasani Lokesh Reddy",
            "nonce": raw_nonce,
            "iat": now,
            "exp": now + 300,
        },
    )
    _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks=jwks,
        claims={},
    )
    monkeypatch.setattr(
        "app.services.google_oidc.http_session.post",
        lambda *_a, **_kw: SimpleNamespace(status_code=200, json=lambda: {"id_token": tok}),
    )

    from sqlalchemy.exc import OperationalError

    monkeypatch.setattr(
        stub,
        "commit",
        lambda: (_ for _ in ()).throw(
            OperationalError("COMMIT", {}, TimeoutError("postgres://user:secretpw@db/host timeout"))
        ),
    )

    with caplog.at_level(logging.INFO):
        fail_res = client.get(
            f"/api/auth/google/callback?code={raw_code}&state={raw_state}"
        )

    assert fail_res.status_code == 302
    assert "error=database_unavailable" in fail_res.headers["Location"]
    assert client.get("/api/auth/me").status_code == 401

    logs = caplog.text
    assert "cid=sp_fail_trace_01 stage=callback_enter" in logs
    assert "cid=sp_fail_trace_01 stage=token_exchange status=ok" in logs
    assert "cid=sp_fail_trace_01 stage=id_token_verification status=ok" in logs
    assert "cid=sp_fail_trace_01 stage=db_preflight status=ok" in logs
    assert "cid=sp_fail_trace_01 stage=db_commit code=DATABASE_ERROR exc_type=OperationalError" in logs
    for forbidden in (
        raw_code,
        raw_verifier,
        raw_state,
        raw_nonce,
        tok,
        "lokesh@securepay.test",
        "secretpw",
        app.config["GOOGLE_CLIENT_SECRET"],
    ):
        assert forbidden and forbidden not in logs


def test_role_logins_new_onboarding_expired_session_and_failure_isolation(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair

    # Admin login
    admin_out = _run_login_flow(
        client,
        app,
        monkeypatch,
        private_key=private_key,
        jwks=jwks,
        sub="google-sub-admin-3",
        email="rakesh@securepay.test",
        name="Kathi Rakesh",
        cid="sp_admin_01",
    )
    assert admin_out["me_data"]["user"]["role"] == "admin"

    # Merchant login
    merchant_out = _run_login_flow(
        client,
        app,
        monkeypatch,
        private_key=private_key,
        jwks=jwks,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
        cid="sp_merch_01",
    )
    assert merchant_out["me_data"]["user"]["role"] == "merchant"
    assert merchant_out["me_data"]["user"]["merchant"]["merchant_code"] == "MRC-DEVA-001"

    # Customer login
    customer_out = _run_login_flow(
        client,
        app,
        monkeypatch,
        private_key=private_key,
        jwks=jwks,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
        cid="sp_cust_01",
    )
    assert customer_out["me_data"]["user"]["role"] == "customer"

    # New user automatic Customer onboarding
    new_user_out = _run_login_flow(
        client,
        app,
        monkeypatch,
        private_key=private_key,
        jwks=jwks,
        sub="google-sub-new-user-777",
        email="newcustomer777@securepay.test",
        name="New Customer",
        cid="sp_onboard_01",
    )
    assert new_user_out["me_data"]["user"]["role"] == "customer"

    # Expired server-side session returns 401 cleanly
    latest_session = list(stub.sessions.values())[-1]
    latest_session.expires_at = utc_now() - timedelta(minutes=1)
    expired_res = client.get("/api/auth/me")
    assert expired_res.status_code == 401

    # OAuth callback failure (e.g. bad state) rejects and establishes no session
    fail_cb = client.get("/api/auth/google/callback?code=bad&state=wrong-state")
    assert fail_cb.status_code == 302
    assert "error=invalid_oauth_state" in fail_cb.headers["Location"]
    assert client.get("/api/auth/me").status_code == 401


def test_callback_jwks_lock_timeout_and_import_error_handled_safely(
    client, app_with_stub_db, rsa_keypair, monkeypatch, caplog
):
    app, _stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    clear_jwks_cache()

    login_res = client.get("/api/auth/google/login?cid=sp_jwks_lock_01")
    params = parse_qs(urlparse(login_res.headers["Location"]).query)
    raw_state = params["state"][0]
    raw_nonce = params["nonce"][0]
    raw_code = "secret_code_lock_test"
    now = int(time.time())
    tok = sign_test_id_token(
        private_key,
        {
            "iss": "https://accounts.google.com",
            "aud": app.config["GOOGLE_CLIENT_ID"],
            "sub": "google-sub-customer-2",
            "email": "lokesh@securepay.test",
            "email_verified": True,
            "name": "Kamasani Lokesh Reddy",
            "nonce": raw_nonce,
            "iat": now,
            "exp": now + 300,
        },
    )
    _mock_google_transport(monkeypatch, private_key=private_key, jwks=jwks, claims={})
    monkeypatch.setattr(
        "app.services.google_oidc.http_session.post",
        lambda *_a, **_kw: SimpleNamespace(status_code=200, json=lambda: {"id_token": tok}),
    )

    # 1. Unexpected JsonWebKey.import_key_set crash maps cleanly to OIDC_JWKS_UNAVAILABLE
    monkeypatch.setattr(
        "app.services.google_oidc.JsonWebKey.import_key_set",
        lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("bad jwks payload")),
    )
    with caplog.at_level(logging.INFO):
        res1 = client.get(f"/api/auth/google/callback?code={raw_code}&state={raw_state}")
    assert res1.status_code == 302
    assert "error=google_verification_failed" in res1.headers["Location"]
    assert client.get("/api/auth/me").status_code == 401
    assert "stage=token_exchange status=start" in caplog.text
    assert "stage=id_token_verification status=start" in caplog.text
    assert "stage=id_token_verification code=OIDC_JWKS_UNAVAILABLE" in caplog.text
    assert "detail=import_ValueError" in caplog.text
    assert raw_code not in caplog.text
    assert tok not in caplog.text

    # 2. Bounded JWKS lock timeout never hangs indefinitely
    clear_jwks_cache()
    login_res2 = client.get("/api/auth/google/login?cid=sp_jwks_lock_02")
    params2 = parse_qs(urlparse(login_res2.headers["Location"]).query)

    class _BusyLock:
        def acquire(self, timeout=None):
            return False

        def release(self):
            pass

    monkeypatch.setattr("app.services.google_oidc._JWKS_LOCK", _BusyLock())
    with caplog.at_level(logging.WARNING):
        res2 = client.get(
            f"/api/auth/google/callback?code={raw_code}&state={params2['state'][0]}"
        )
    assert res2.status_code == 302
    assert "error=google_verification_failed" in res2.headers["Location"]
    assert "cid=sp_jwks_lock_02 stage=id_token_verification code=OIDC_JWKS_UNAVAILABLE" in caplog.text
    assert "detail=jwks_lock_timeout" in caplog.text


def test_callback_unexpected_exception_returns_controlled_redirect_and_logs_safely(
    client, app_with_stub_db, rsa_keypair, monkeypatch, caplog
):
    app, _stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    clear_jwks_cache()

    login_res = client.get("/api/auth/google/login?cid=sp_unexpected_01")
    params = parse_qs(urlparse(login_res.headers["Location"]).query)
    raw_state = params["state"][0]
    raw_nonce = params["nonce"][0]
    raw_code = "secret_code_unexpected_999"
    now = int(time.time())
    tok = sign_test_id_token(
        private_key,
        {
            "iss": "https://accounts.google.com",
            "aud": app.config["GOOGLE_CLIENT_ID"],
            "sub": "google-sub-customer-2",
            "email": "lokesh@securepay.test",
            "email_verified": True,
            "name": "Kamasani Lokesh Reddy",
            "nonce": raw_nonce,
            "iat": now,
            "exp": now + 300,
        },
    )
    _mock_google_transport(monkeypatch, private_key=private_key, jwks=jwks, claims={})
    monkeypatch.setattr(
        "app.services.google_oidc.http_session.post",
        lambda *_a, **_kw: SimpleNamespace(status_code=200, json=lambda: {"id_token": tok}),
    )
    monkeypatch.setattr(
        "app.routes.auth.verify_google_id_token",
        lambda **_kw: (_ for _ in ()).throw(RuntimeError("unexpected crypto engine fault")),
    )

    with caplog.at_level(logging.INFO):
        res = client.get(f"/api/auth/google/callback?code={raw_code}&state={raw_state}")

    assert res.status_code == 302
    assert "error=google_auth_failed" in res.headers["Location"]
    assert client.get("/api/auth/me").status_code == 401
    assert (
        "cid=sp_unexpected_01 stage=id_token_verification code=OAUTH_UNEXPECTED_ERROR exc_type=RuntimeError"
        in caplog.text
    )
    assert raw_code not in caplog.text
    assert tok not in caplog.text


def test_concurrent_oauth_callbacks_thread_safe_jwks_single_fetch(
    app_with_stub_db, rsa_keypair, monkeypatch, caplog
):
    import threading

    app, _stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    clear_jwks_cache()
    jwks_calls = {"count": 0}

    def fake_post(*_args, **_kwargs):
        # Extract code-mapped token queued per client below
        data = _kwargs.get("data") or {}
        return SimpleNamespace(
            status_code=200,
            json=lambda: {"id_token": token_by_code[data["code"]]},
        )

    def fake_get(*_args, **_kwargs):
        jwks_calls["count"] += 1
        time.sleep(0.05)
        return SimpleNamespace(
            status_code=200,
            headers={"Cache-Control": "public, max-age=1800"},
            raise_for_status=lambda: None,
            json=lambda: jwks,
        )

    monkeypatch.setattr("app.services.google_oidc.http_session.post", fake_post)
    monkeypatch.setattr("app.services.google_oidc.http_session.get", fake_get)

    token_by_code = {}
    prepared = []
    for idx, (sub, email, name) in enumerate(
        (
            ("google-sub-customer-2", "lokesh@securepay.test", "Kamasani Lokesh Reddy"),
            ("google-sub-merchant-1", "deva@securepay.test", "Voluvoju Deva Chary"),
        ),
        start=1,
    ):
        c = app.test_client()
        cid = f"sp_conc_{idx:02d}"
        login_res = c.get(f"/api/auth/google/login?cid={cid}")
        params = parse_qs(urlparse(login_res.headers["Location"]).query)
        code = f"code_conc_{idx}"
        now = int(time.time())
        token_by_code[code] = sign_test_id_token(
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
        prepared.append((c, code, params["state"][0]))

    barrier = threading.Barrier(2)
    results = []
    errors = []

    def _worker(item):
        c, code, st = item
        try:
            barrier.wait(timeout=5)
            cb = c.get(f"/api/auth/google/callback?code={code}&state={st}")
            me = c.get("/api/auth/me")
            results.append((cb.status_code, me.status_code))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(p,)) for p in prepared]
    with caplog.at_level(logging.INFO):
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

    assert not errors
    assert results == [(302, 200), (302, 200)]
    # Single-flight JWKS lock ensures only one outbound JWKS fetch under cold concurrency
    assert jwks_calls["count"] == 1
    assert "jwks_lock_ms=" in caplog.text
    assert "jwks_fetch_ms=" in caplog.text
    assert "jwks_import_ms=" in caplog.text
    assert "jwt_ms=" in caplog.text

