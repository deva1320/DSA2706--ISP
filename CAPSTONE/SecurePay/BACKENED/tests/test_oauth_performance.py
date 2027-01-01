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


def test_jwks_valid_cache_hit_and_expired_cache_refresh(rsa_keypair, monkeypatch):
    from app.services import google_oidc

    _private_key, jwks = rsa_keypair
    google_oidc.clear_jwks_cache()
    fetch_calls = {"count": 0}

    def fake_get(*_args, **_kwargs):
        fetch_calls["count"] += 1
        return SimpleNamespace(
            status_code=200,
            headers={"Cache-Control": "public, max-age=600"},
            raise_for_status=lambda: None,
            json=lambda: jwks,
        )

    monkeypatch.setattr("app.services.google_oidc.http_session.get", fake_get)

    # 1. Missing cache refreshes once
    ks1 = google_oidc._fetch_google_jwks()
    assert ks1 is not None
    assert fetch_calls["count"] == 1
    m1 = google_oidc.get_last_oidc_metrics()
    assert m1["jwks_cache_hit"] is False

    # 2. Valid cache hit avoids unnecessary refresh
    ks2 = google_oidc._fetch_google_jwks()
    assert ks2 is ks1
    assert fetch_calls["count"] == 1
    m2 = google_oidc.get_last_oidc_metrics()
    assert m2["jwks_cache_hit"] is True

    # 3. Expired cache triggers a new refresh
    with google_oidc._JWKS_COND:
        google_oidc._JWKS_CACHE["expires_at"] = time.monotonic() - 1.0
    ks3 = google_oidc._fetch_google_jwks()
    assert ks3 is not None
    assert fetch_calls["count"] == 2
    assert google_oidc.get_last_oidc_metrics()["jwks_cache_hit"] is False


def test_jwks_concurrent_requests_single_flight_and_lock_not_held_during_http(
    rsa_keypair, monkeypatch
):
    import threading
    from app.services import google_oidc

    _private_key, jwks = rsa_keypair
    google_oidc.clear_jwks_cache()

    fetch_calls = {"count": 0}
    lock_free_during_http = {"ok": False}
    fetch_started = threading.Event()
    allow_fetch = threading.Event()

    def fake_get(*_args, **_kwargs):
        fetch_calls["count"] += 1
        # Verify _JWKS_COND internal lock is NOT held during external HTTP I/O
        acquired_nonblocking = google_oidc._JWKS_COND.acquire(blocking=False)
        lock_free_during_http["ok"] = acquired_nonblocking
        if acquired_nonblocking:
            google_oidc._JWKS_COND.release()
        fetch_started.set()
        assert allow_fetch.wait(timeout=5.0)
        return SimpleNamespace(
            status_code=200,
            headers={"Cache-Control": "public, max-age=1800"},
            raise_for_status=lambda: None,
            json=lambda: jwks,
        )

    monkeypatch.setattr("app.services.google_oidc.http_session.get", fake_get)

    results = []
    errors = []

    def _worker():
        try:
            ks = google_oidc._fetch_google_jwks()
            results.append((ks, google_oidc.get_last_oidc_metrics()))
        except Exception as exc:
            errors.append(exc)

    owner_thread = threading.Thread(target=_worker)
    owner_thread.start()
    assert fetch_started.wait(timeout=5.0)

    waiter_threads = [threading.Thread(target=_worker) for _ in range(3)]
    for t in waiter_threads:
        t.start()

    # Give waiters a brief moment to enter _JWKS_COND.wait() while owner is in HTTP I/O
    time.sleep(0.05)
    allow_fetch.set()

    owner_thread.join(timeout=5.0)
    for t in waiter_threads:
        t.join(timeout=5.0)

    assert not errors
    assert len(results) == 4
    assert fetch_calls["count"] == 1
    assert lock_free_during_http["ok"] is True
    # All threads see the exact same published KeySet object
    key_sets = {id(item[0]) for item in results}
    assert len(key_sets) == 1
    # Exactly 1 owner had jwks_cache_hit=False and 3 waiters had jwks_cache_hit=True
    cache_hits = [item[1]["jwks_cache_hit"] for item in results]
    assert cache_hits.count(False) == 1
    assert cache_hits.count(True) == 3


def test_jwks_refresh_exceptions_wake_waiters_and_allow_recovery(
    rsa_keypair, monkeypatch
):
    import threading
    import requests
    from app.services import google_oidc

    _private_key, jwks = rsa_keypair
    google_oidc.clear_jwks_cache()

    fetch_started = threading.Event()
    allow_fail = threading.Event()
    mode = {"step": "timeout_error"}

    def fake_get(*_args, **_kwargs):
        if mode["step"] == "timeout_error":
            fetch_started.set()
            assert allow_fail.wait(timeout=5.0)
            raise requests.ConnectTimeout("simulated connect timeout")
        return SimpleNamespace(
            status_code=200,
            headers={"Cache-Control": "public, max-age=1800"},
            raise_for_status=lambda: None,
            json=lambda: jwks,
        )

    monkeypatch.setattr("app.services.google_oidc.http_session.get", fake_get)

    caught = []

    def _failing_caller():
        try:
            google_oidc._fetch_google_jwks()
        except google_oidc.GoogleOIDCError as exc:
            caught.append(exc)

    t1 = threading.Thread(target=_failing_caller)
    t1.start()
    assert fetch_started.wait(timeout=5.0)

    t2 = threading.Thread(target=_failing_caller)
    t2.start()
    time.sleep(0.05)
    allow_fail.set()

    t1.join(timeout=5.0)
    t2.join(timeout=5.0)

    assert len(caught) == 2
    assert all(e.code == "OIDC_JWKS_UNAVAILABLE" for e in caught)
    assert all(e.detail_code == "jwks_fetch_ConnectTimeout" for e in caught)
    assert google_oidc._JWKS_REFRESH_STATE["refreshing"] is False

    # Import failure also releases waiters cleanly with distinct detail_code
    mode["step"] = "bad_import"
    monkeypatch.setattr(
        "app.services.google_oidc.JsonWebKey.import_key_set",
        lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("malformed jwk")),
    )
    try:
        google_oidc._fetch_google_jwks()
        assert False, "Expected GoogleOIDCError on bad JWK import"
    except google_oidc.GoogleOIDCError as exc:
        assert exc.code == "OIDC_JWKS_UNAVAILABLE"
        assert exc.detail_code == "jwks_import_ValueError"
    assert google_oidc._JWKS_REFRESH_STATE["refreshing"] is False

    # Later request recovers cleanly once JWKS endpoint & import succeed
    monkeypatch.undo()
    monkeypatch.setattr("app.services.google_oidc.http_session.get", fake_get)
    mode["step"] = "ok"
    recovered = google_oidc._fetch_google_jwks()
    assert recovered is not None


def test_jwks_stalled_refresh_times_out_waiter_and_lease_prevents_permanent_lock(
    rsa_keypair, monkeypatch
):
    import threading
    from app.services import google_oidc

    _private_key, jwks = rsa_keypair
    google_oidc.clear_jwks_cache()
    monkeypatch.setattr(google_oidc, "_JWKS_WAIT_TIMEOUT_SECONDS", 0.08)
    monkeypatch.setattr(google_oidc, "_JWKS_REFRESH_LEASE_SECONDS", 0.12)

    stalled_started = threading.Event()
    release_stalled = threading.Event()
    calls = {"count": 0}

    def fake_get(*_args, **_kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            stalled_started.set()
            assert release_stalled.wait(timeout=5.0)
            return SimpleNamespace(
                status_code=200,
                headers={"Cache-Control": "public, max-age=1800"},
                raise_for_status=lambda: None,
                json=lambda: {"keys": []},
            )
        return SimpleNamespace(
            status_code=200,
            headers={"Cache-Control": "public, max-age=1800"},
            raise_for_status=lambda: None,
            json=lambda: jwks,
        )

    monkeypatch.setattr("app.services.google_oidc.http_session.get", fake_get)

    stalled_thread = threading.Thread(target=lambda: google_oidc._fetch_google_jwks())
    stalled_thread.start()
    assert stalled_started.wait(timeout=5.0)

    # Waiter times out cleanly with distinct jwks_wait_timeout while owner is stalled
    try:
        google_oidc._fetch_google_jwks()
        assert False, "Expected jwks_wait_timeout"
    except google_oidc.GoogleOIDCError as exc:
        assert exc.code == "OIDC_JWKS_UNAVAILABLE"
        assert exc.detail_code == "jwks_wait_timeout"

    # Once lease expires, a subsequent request takes ownership and refreshes cleanly
    time.sleep(0.06)
    fresh_keys = google_oidc._fetch_google_jwks()
    assert fresh_keys is not None
    assert calls["count"] == 2
    gen_after_fresh = google_oidc._JWKS_CACHE["generation"]

    # When the old stalled thread finally finishes, its stale owner_token must NOT clobber cache
    release_stalled.set()
    stalled_thread.join(timeout=5.0)
    assert google_oidc._JWKS_CACHE["generation"] == gen_after_fresh
    assert google_oidc._JWKS_CACHE["keys"] is fresh_keys


def test_unknown_kid_triggers_single_controlled_refresh_and_security_checks_preserved(
    client, app_with_stub_db, rsa_keypair, monkeypatch, caplog
):
    from authlib.jose import JsonWebToken
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from app.services import google_oidc

    app, _stub = app_with_stub_db
    key1_priv, jwks1 = rsa_keypair
    key2_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    from authlib.jose import JsonWebKey

    key2_priv_pem = key2_priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    key2_pub_pem = key2_priv.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    jwk2 = JsonWebKey.import_key(key2_pub_pem, {"kty": "RSA"}).as_dict()
    jwk2["kid"] = "test-google-key-2"
    jwk2["use"] = "sig"
    jwk2["alg"] = "RS256"
    jwks2 = {"keys": [jwk2]}
    key2_rsa = JsonWebKey.import_key(key2_priv_pem, {"kty": "RSA", "kid": "test-google-key-2"})

    google_oidc.clear_jwks_cache()
    jwks_fetches = {"count": 0}
    active_jwks = {"payload": jwks1}

    def fake_get(*_args, **_kwargs):
        jwks_fetches["count"] += 1
        return SimpleNamespace(
            status_code=200,
            headers={"Cache-Control": "public, max-age=1800"},
            raise_for_status=lambda: None,
            json=lambda: active_jwks["payload"],
        )

    monkeypatch.setattr("app.services.google_oidc.http_session.get", fake_get)

    # Warm with jwks1 first
    google_oidc._fetch_google_jwks()
    assert jwks_fetches["count"] == 1

    # Rotate active JWKS to key2, sign token with kid=test-google-key-2 -> triggers 1 refresh and succeeds
    active_jwks["payload"] = jwks2
    now = int(time.time())
    rotated_tok = JsonWebToken(["RS256"]).encode(
        {"alg": "RS256", "kid": "test-google-key-2"},
        {
            "iss": "https://accounts.google.com",
            "aud": app.config["GOOGLE_CLIENT_ID"],
            "sub": "google-sub-customer-2",
            "email": "lokesh@securepay.test",
            "email_verified": True,
            "nonce": "nonce-rot-1",
            "iat": now,
            "exp": now + 300,
        },
        key2_priv.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ),
    ).decode("utf-8")

    claims = google_oidc.verify_google_id_token(
        id_token=rotated_tok,
        client_id=app.config["GOOGLE_CLIENT_ID"],
        expected_nonce="nonce-rot-1",
    )
    assert claims["email"] == "lokesh@securepay.test"
    assert google_oidc.get_last_oidc_metrics()["jwks_retry"] is True
    assert jwks_fetches["count"] == 2

    # Unknown kid still missing after 1 controlled refresh -> rejected cleanly (never loops)
    unknown_tok = sign_test_id_token(
        key1_priv,
        {
            "iss": "https://accounts.google.com",
            "aud": app.config["GOOGLE_CLIENT_ID"],
            "sub": "google-sub-customer-2",
            "email": "lokesh@securepay.test",
            "email_verified": True,
            "nonce": "nonce-unk-1",
            "iat": now,
            "exp": now + 300,
        },
        kid="unknown-kid-999",
    )
    try:
        google_oidc.verify_google_id_token(
            id_token=unknown_tok,
            client_id=app.config["GOOGLE_CLIENT_ID"],
            expected_nonce="nonce-unk-1",
        )
        assert False, "Expected INVALID_ID_TOKEN for persistent unknown kid"
    except google_oidc.GoogleOIDCError as exc:
        assert exc.code == "INVALID_ID_TOKEN"
        assert exc.status == 401
    assert jwks_fetches["count"] == 3

    # HS256 / wrong-algorithm token is strictly rejected
    hs_tok = JsonWebToken(["HS256"]).encode(
        {"alg": "HS256"},
        {
            "iss": "https://accounts.google.com",
            "aud": app.config["GOOGLE_CLIENT_ID"],
            "sub": "google-sub-customer-2",
            "email": "lokesh@securepay.test",
            "email_verified": True,
            "nonce": "nonce-hs-1",
            "iat": now,
            "exp": now + 300,
        },
        b"symmetric-attacker-secret-key-32b",
    ).decode("utf-8")
    try:
        google_oidc.verify_google_id_token(
            id_token=hs_tok,
            client_id=app.config["GOOGLE_CLIENT_ID"],
            expected_nonce="nonce-hs-1",
        )
        assert False, "Expected HS256 token rejection"
    except google_oidc.GoogleOIDCError as exc:
        assert exc.code == "INVALID_ID_TOKEN"

    # Tampered signature, wrong issuer, wrong audience, expired, wrong nonce rejected via callback too
    base_claims = {
        "iss": "https://accounts.google.com",
        "aud": app.config["GOOGLE_CLIENT_ID"],
        "sub": "google-sub-customer-2",
        "email": "lokesh@securepay.test",
        "email_verified": True,
        "nonce": "expected-nonce-cb",
        "iat": now,
        "exp": now + 300,
    }
    for bad_claims in (
        {**base_claims, "iss": "https://evil.example.com"},
        {**base_claims, "aud": "wrong-client-id"},
        {**base_claims, "exp": now - 60},
        {**base_claims, "nonce": "wrong-nonce"},
    ):
        bad_tok = sign_test_id_token(key2_rsa, bad_claims, kid="test-google-key-2")
        try:
            google_oidc.verify_google_id_token(
                id_token=bad_tok,
                client_id=app.config["GOOGLE_CLIENT_ID"],
                expected_nonce="expected-nonce-cb",
            )
            assert False, f"Expected rejection for {bad_claims}"
        except google_oidc.GoogleOIDCError as exc:
            assert exc.code in {"INVALID_ID_TOKEN", "INVALID_OAUTH_NONCE"}

    # Callback end-to-end with rotated key succeeds and never leaks secrets in logs
    login_res = client.get("/api/auth/google/login?cid=sp_rot_cb_01")
    params = parse_qs(urlparse(login_res.headers["Location"]).query)
    raw_state = params["state"][0]
    raw_nonce = params["nonce"][0]
    cb_tok = JsonWebToken(["RS256"]).encode(
        {"alg": "RS256", "kid": "test-google-key-2"},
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
        key2_priv.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ),
    ).decode("utf-8")
    raw_code = "secret_code_rot_01"
    monkeypatch.setattr(
        "app.services.google_oidc.http_session.post",
        lambda *_a, **_kw: SimpleNamespace(status_code=200, json=lambda: {"id_token": cb_tok}),
    )
    with caplog.at_level(logging.INFO):
        cb_res = client.get(f"/api/auth/google/callback?code={raw_code}&state={raw_state}")
    assert cb_res.status_code == 302
    assert cb_res.headers["Location"] == "http://localhost:5173/auth/callback"
    assert client.get("/api/auth/me").status_code == 200
    assert raw_code not in caplog.text
    assert cb_tok not in caplog.text
    assert raw_nonce not in caplog.text
    assert "lokesh@securepay.test" not in caplog.text

