import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from authlib.jose import JsonWebKey

from app.services.user_service import deactivate_user_account
from tests.conftest import sign_test_id_token


def _mock_google_transport(monkeypatch, *, private_key, jwks_payload, claims, token_status=200):
    """Mock only HTTP calls to Google token/JWKS endpoints; Authlib crypto runs for real."""
    id_token = sign_test_id_token(private_key, claims)

    def fake_post(url, data=None, timeout=10):
        assert url == "https://oauth2.googleapis.com/token"
        assert data["grant_type"] == "authorization_code"
        assert data["code_verifier"]
        return SimpleNamespace(
            status_code=token_status,
            json=lambda: {
                "id_token": id_token,
                "access_token": "google-access-token-must-never-be-stored",
            },
        )

    def fake_get(url, timeout=10):
        assert url == "https://www.googleapis.com/oauth2/v3/certs"
        return SimpleNamespace(
            status_code=200,
            headers={"Cache-Control": "public, max-age=1800"},
            raise_for_status=lambda: None,
            json=lambda: jwks_payload,
        )

    monkeypatch.setattr("app.services.google_oidc.http_session.post", fake_post)
    monkeypatch.setattr("app.services.google_oidc.http_session.get", fake_get)
    return id_token


def _initiate_google_login(client):
    res = client.get("/api/auth/google/login")
    assert res.status_code == 302
    parsed = urlparse(res.headers["Location"])
    params = parse_qs(parsed.query)
    return parsed, params


def _valid_claims(app, *, sub="google-sub-customer-2", email="lokesh@securepay.test", nonce="n", **overrides):
    now = int(time.time())
    base = {
        "iss": "https://accounts.google.com",
        "aud": app.config["GOOGLE_CLIENT_ID"],
        "sub": sub,
        "email": email,
        "email_verified": True,
        "name": "Kamasani Lokesh Reddy",
        "picture": "https://lh3.googleusercontent.com/lokesh.png",
        "nonce": nonce,
        "iat": now,
        "exp": now + 300,
    }
    base.update(overrides)
    return base


def test_password_login_endpoint_removed(client):
    res = client.post("/api/auth/login", json={"email": "deva@securepay.test", "password": "any"})
    assert res.status_code in (404, 405)


def test_google_login_redirects_with_oidc_state_nonce_pkce(client, app_with_stub_db):
    app, _ = app_with_stub_db
    parsed, params = _initiate_google_login(client)

    assert parsed.scheme == "https"
    assert parsed.netloc == "accounts.google.com"
    assert parsed.path == "/o/oauth2/v2/auth"
    assert params["client_id"] == [app.config["GOOGLE_CLIENT_ID"]]
    assert params["redirect_uri"] == [app.config["GOOGLE_REDIRECT_URI"]]
    assert params["response_type"] == ["code"]
    assert params["code_challenge_method"] == ["S256"]
    assert len(params["state"][0]) >= 20
    assert len(params["nonce"][0]) >= 20
    assert len(params["code_challenge"][0]) >= 20


def test_google_login_fails_safely_when_oauth_unconfigured(client, app_with_stub_db):
    app, _ = app_with_stub_db
    app.config["GOOGLE_CLIENT_ID"] = "your-google-oauth-client-id"

    res = client.get("/api/auth/google/login")
    assert res.status_code == 503
    assert res.get_json()["error"]["code"] == "OAUTH_NOT_CONFIGURED"


def test_callback_rejects_missing_or_mismatched_state(client, app_with_stub_db):
    _, stub = app_with_stub_db
    _initiate_google_login(client)

    res = client.get("/api/auth/google/callback?code=auth-code&state=wrong-state")
    assert res.status_code == 302
    assert "error=invalid_oauth_state" in res.headers["Location"]
    assert client.get("/api/auth/me").status_code == 401
    assert any(
        e.event_type == "login_failure" and e.failure_code == "INVALID_OAUTH_STATE"
        for e in stub.login_history
    )


def test_callback_rejects_wrong_nonce(client, app_with_stub_db, rsa_keypair, monkeypatch):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    _, params = _initiate_google_login(client)

    claims = _valid_claims(app, nonce="different-nonce")
    _mock_google_transport(monkeypatch, private_key=private_key, jwks_payload=jwks, claims=claims)

    res = client.get(f"/api/auth/google/callback?code=code123&state={params['state'][0]}")
    assert res.status_code == 302
    assert "error=invalid_oauth_state" in res.headers["Location"]
    assert client.get("/api/auth/me").status_code == 401
    assert any(e.failure_code == "INVALID_OAUTH_NONCE" for e in stub.login_history)


def test_callback_rejects_invalid_signature_issuer_audience_expired_and_unverified_email(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, _ = app_with_stub_db
    private_key, jwks = rsa_keypair
    other_private = JsonWebKey.generate_key("RSA", 2048, is_private=True)

    # 1. Invalid signature (signed with untrusted key)
    _, params = _initiate_google_login(client)
    _mock_google_transport(
        monkeypatch,
        private_key=other_private,
        jwks_payload=jwks,
        claims=_valid_claims(app, nonce=params["nonce"][0]),
    )
    r1 = client.get(f"/api/auth/google/callback?code=c1&state={params['state'][0]}")
    assert "error=google_verification_failed" in r1.headers["Location"]

    # 2. Wrong issuer
    _, params = _initiate_google_login(client)
    _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks_payload=jwks,
        claims=_valid_claims(app, nonce=params["nonce"][0], iss="https://evil.example"),
    )
    r2 = client.get(f"/api/auth/google/callback?code=c2&state={params['state'][0]}")
    assert "error=google_verification_failed" in r2.headers["Location"]

    # 3. Wrong audience
    _, params = _initiate_google_login(client)
    _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks_payload=jwks,
        claims=_valid_claims(app, nonce=params["nonce"][0], aud="other-client-id"),
    )
    r3 = client.get(f"/api/auth/google/callback?code=c3&state={params['state'][0]}")
    assert "error=google_verification_failed" in r3.headers["Location"]

    # 4. Expired ID token
    _, params = _initiate_google_login(client)
    _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks_payload=jwks,
        claims=_valid_claims(app, nonce=params["nonce"][0], exp=int(time.time()) - 600),
    )
    r4 = client.get(f"/api/auth/google/callback?code=c4&state={params['state'][0]}")
    assert "error=google_verification_failed" in r4.headers["Location"]

    # 5. Unverified email
    _, params = _initiate_google_login(client)
    _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks_payload=jwks,
        claims=_valid_claims(app, nonce=params["nonce"][0], email_verified=False),
    )
    r5 = client.get(f"/api/auth/google/callback?code=c5&state={params['state'][0]}")
    assert "error=email_not_verified" in r5.headers["Location"]
    assert client.get("/api/auth/me").status_code == 401


def test_valid_google_login_updates_profile_creates_session_and_writes_login_history(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    _, params = _initiate_google_login(client)

    raw_code = "secret-google-auth-code-xyz"
    raw_id_token = _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks_payload=jwks,
        claims=_valid_claims(
            app,
            sub="google-sub-merchant-1",
            email="deva@securepay.test",
            name="Voluvoju Deva Chary",
            picture="https://lh3.googleusercontent.com/deva.png",
            nonce=params["nonce"][0],
        ),
    )

    res = client.get(f"/api/auth/google/callback?code={raw_code}&state={params['state'][0]}")
    assert res.status_code == 302
    assert res.headers["Location"] == "http://localhost:5173/auth/callback"
    assert "token=" not in res.headers["Location"]
    assert raw_code not in res.headers["Location"]
    assert raw_id_token not in res.headers["Location"]

    set_cookie = res.headers.get("Set-Cookie", "")
    assert "securepay_session=" in set_cookie
    assert "HttpOnly" in set_cookie

    # Verify DB state updated
    merchant_user = stub.users[1]
    assert merchant_user.login_count == 2
    assert merchant_user.last_login_at is not None
    assert merchant_user.profile_picture == "https://lh3.googleusercontent.com/deva.png"
    assert len(stub.sessions) == 1
    assert any(
        e.event_type == "login_success" and e.user_id == 1 and e.provider == "google"
        for e in stub.login_history
    )

    # Verify /api/auth/me returns safe user fields only
    me_res = client.get("/api/auth/me")
    assert me_res.status_code == 200
    me_data = me_res.get_json()["data"]
    assert me_data["user"]["role"] == "merchant"
    assert me_data["user"]["email"] == "deva@securepay.test"
    assert me_data["user"]["merchant"]["merchant_code"] == "MRC-DEVA-001"
    assert "google_sub" not in me_data["user"]
    assert "password_hash" not in me_data["user"]


def test_pre_provisioned_user_links_google_sub_on_first_verified_login(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    _, params = _initiate_google_login(client)

    _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks_payload=jwks,
        claims=_valid_claims(
            app,
            sub="brand-new-google-sub-555",
            email="pending@securepay.test",
            name="Pending Customer",
            nonce=params["nonce"][0],
        ),
    )
    res = client.get(f"/api/auth/google/callback?code=c555&state={params['state'][0]}")
    assert res.status_code == 302
    assert res.headers["Location"] == "http://localhost:5173/auth/callback"
    assert stub.users[5].google_sub == "brand-new-google-sub-555"
    assert stub.users[5].email_verified is True


def test_email_collision_with_different_google_sub_is_rejected(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    _, params = _initiate_google_login(client)

    # deva@securepay.test is already bound to google-sub-merchant-1
    _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks_payload=jwks,
        claims=_valid_claims(
            app,
            sub="attacker-different-sub-999",
            email="deva@securepay.test",
            nonce=params["nonce"][0],
        ),
    )
    res = client.get(f"/api/auth/google/callback?code=c999&state={params['state'][0]}")
    assert res.status_code == 302
    assert "error=account_conflict" in res.headers["Location"]
    assert stub.users[1].google_sub == "google-sub-merchant-1"
    assert client.get("/api/auth/me").status_code == 401


def test_new_google_user_auto_onboards_as_customer_and_cannot_escalate_role(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    _, params = _initiate_google_login(client)

    _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks_payload=jwks,
        claims=_valid_claims(
            app,
            sub="new-google-user-sub-777",
            email="newuser@gmail.com",
            name="New Google User",
            nonce=params["nonce"][0],
        ),
    )
    # Even if attacker passes role=admin in query string, new users receive 'customer' only.
    res = client.get(
        f"/api/auth/google/callback?code=c777&state={params['state'][0]}&role=admin"
    )
    assert res.status_code == 302
    assert res.headers["Location"] == "http://localhost:5173/auth/callback"

    me_res = client.get("/api/auth/me")
    assert me_res.status_code == 200
    assert me_res.get_json()["data"]["user"]["role"] == "customer"
    assert client.get("/api/customer/dashboard").status_code == 200
    assert client.get("/api/merchant/dashboard").status_code == 403
    assert client.get("/api/admin/users").status_code == 403
    assert any(a.action == "user.auto_onboarded_customer" for a in stub.audit_logs)


def test_inactive_account_denied_access_to_dashboards(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    _, params = _initiate_google_login(client)

    _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks_payload=jwks,
        claims=_valid_claims(
            app,
            sub="google-sub-inactive-4",
            email="inactive@securepay.test",
            nonce=params["nonce"][0],
        ),
    )
    res = client.get(f"/api/auth/google/callback?code=c4&state={params['state'][0]}")
    assert res.status_code == 302
    assert "error=account_inactive" in res.headers["Location"]
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/customer/dashboard").status_code == 401
    assert any(e.failure_code == "ACCOUNT_INACTIVE" for e in stub.login_history)


def test_logout_revokes_server_session_and_enforces_csrf(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    _, params = _initiate_google_login(client)
    _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks_payload=jwks,
        claims=_valid_claims(
            app,
            sub="google-sub-admin-3",
            email="rakesh@securepay.test",
            nonce=params["nonce"][0],
        ),
    )
    client.get(f"/api/auth/google/callback?code=cadmin&state={params['state'][0]}")
    csrf_token = client.get("/api/auth/me").get_json()["data"]["csrf_token"]

    # Missing CSRF token -> 403
    assert client.post("/api/auth/logout").status_code == 403

    # Disallowed Origin header -> 403
    assert (
        client.post(
            "/api/auth/logout",
            headers={"X-CSRF-Token": csrf_token, "Origin": "https://evil.example"},
        ).status_code
        == 403
    )

    # Valid CSRF token + allowed Origin -> 200 and server session revoked
    logout_res = client.post(
        "/api/auth/logout",
        headers={"X-CSRF-Token": csrf_token, "Origin": "http://localhost:5173"},
    )
    assert logout_res.status_code == 200
    saved_session = next(iter(stub.sessions.values()))
    assert saved_session.revoked_at is not None
    assert saved_session.logout_at is not None
    assert client.get("/api/auth/me").status_code == 401


def test_role_authorization_and_account_deactivation_revokes_sessions(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    _, params = _initiate_google_login(client)
    _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks_payload=jwks,
        claims=_valid_claims(
            app,
            sub="google-sub-customer-2",
            email="lokesh@securepay.test",
            nonce=params["nonce"][0],
        ),
    )
    client.get(f"/api/auth/google/callback?code=ccust&state={params['state'][0]}")

    assert client.get("/api/test/admin-only").status_code == 403
    assert (
        client.get("/api/test/admin-only", headers={"X-User-Role": "admin"}).status_code
        == 403
    )
    assert client.get("/api/auth/me").status_code == 200

    # Deactivating account revokes server sessions and invalidates subsequent calls.
    with app.app_context():
        _, revoked = deactivate_user_account("lokesh@securepay.test")
        assert revoked == 1

    assert client.get("/api/auth/me").status_code == 401
    assert any(e.event_type == "session_revoked" for e in stub.login_history)


def test_google_login_does_not_query_database_and_jwks_respects_cache(
    client, app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair

    def fail_db(*_a, **_kw):
        raise AssertionError("OAuth initiation must not query PostgreSQL.")

    with monkeypatch.context() as scoped:
        scoped.setattr(stub, "query", fail_db)
        scoped.setattr(stub, "get", fail_db)
        parsed, params = _initiate_google_login(client)
        assert parsed.netloc == "accounts.google.com"

    jwks_calls = 0

    def counting_get(url, timeout=10):
        nonlocal jwks_calls
        jwks_calls += 1
        return SimpleNamespace(
            status_code=200,
            headers={"Cache-Control": "public, max-age=1800"},
            raise_for_status=lambda: None,
            json=lambda: jwks,
        )

    for sub, email, expected_role in [
        ("google-sub-admin-3", "rakesh@securepay.test", "admin"),
        ("google-sub-merchant-1", "deva@securepay.test", "merchant"),
    ]:
        _, p = _initiate_google_login(client)
        tok = sign_test_id_token(
            private_key,
            _valid_claims(app, sub=sub, email=email, nonce=p["nonce"][0]),
        )
        monkeypatch.setattr(
            "app.services.google_oidc.http_session.post",
            lambda *_a, _t=tok, **_kw: SimpleNamespace(
                status_code=200, json=lambda: {"id_token": _t}
            ),
        )
        monkeypatch.setattr("app.services.google_oidc.http_session.get", counting_get)
        cb = client.get(f"/api/auth/google/callback?code=ok&state={p['state'][0]}")
        assert cb.status_code == 302
        me = client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.get_json()["data"]["user"]["role"] == expected_role

    # JWKS fetched only once across both logins thanks to Cache-Control caching
    assert jwks_calls == 1


def test_callback_logs_stage_and_clears_session_on_database_error_without_leaking_secrets(
    client, app_with_stub_db, rsa_keypair, monkeypatch, caplog
):
    from sqlalchemy.exc import OperationalError

    app, stub = app_with_stub_db
    private_key, jwks = rsa_keypair
    _, params = _initiate_google_login(client)

    raw_code = "secret-auth-code-never-logged"
    raw_id_token = _mock_google_transport(
        monkeypatch,
        private_key=private_key,
        jwks_payload=jwks,
        claims=_valid_claims(
            app,
            sub="google-sub-merchant-1",
            email="deva@securepay.test",
            nonce=params["nonce"][0],
        ),
    )

    def fail_commit():
        raise OperationalError(
            "SELECT 1",
            {},
            RuntimeError("postgresql://secret_user:secret_pass@neon.tech/db connection timeout"),
        )

    monkeypatch.setattr(stub, "commit", fail_commit)

    with caplog.at_level("WARNING"):
        res = client.get(f"/api/auth/google/callback?code={raw_code}&state={params['state'][0]}")

    assert res.status_code == 302
    assert res.headers["Location"] == "http://localhost:5173/login?error=database_unavailable"
    assert client.get("/api/auth/me").status_code == 401

    log_text = caplog.text
    assert "stage=db_commit" in log_text
    assert "code=DATABASE_ERROR" in log_text
    assert "exc_type=OperationalError" in log_text
    assert "orig_type=RuntimeError" in log_text
    assert raw_code not in log_text
    assert raw_id_token not in log_text
    assert app.config["GOOGLE_CLIENT_SECRET"] not in log_text
    assert "secret_pass" not in log_text


def test_callback_logs_sanitized_token_exchange_error_without_secrets(
    client, app_with_stub_db, monkeypatch, caplog
):
    app, _ = app_with_stub_db
    _, params = _initiate_google_login(client)

    raw_code = "sensitive-oauth-code-999"

    def fail_token_post(url, data=None, timeout=10):
        return SimpleNamespace(
            status_code=400,
            json=lambda: {
                "error": "invalid_grant",
                "error_description": f"Bad code {raw_code}",
            },
        )

    monkeypatch.setattr("app.services.google_oidc.http_session.post", fail_token_post)

    with caplog.at_level("WARNING"):
        res = client.get(f"/api/auth/google/callback?code={raw_code}&state={params['state'][0]}")

    assert res.status_code == 302
    assert res.headers["Location"] == "http://localhost:5173/login?error=google_auth_failed"
    assert client.get("/api/auth/me").status_code == 401

    log_text = caplog.text
    assert "stage=token_exchange" in log_text
    assert "code=OAUTH_TOKEN_EXCHANGE_FAILED" in log_text
    assert "detail=http_400:invalid_grant" in log_text
    assert raw_code not in log_text
    assert app.config["GOOGLE_CLIENT_SECRET"] not in log_text

