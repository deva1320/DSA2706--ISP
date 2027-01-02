import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.transaction import Transaction
from app.security.rate_limit import SlidingWindowRateLimiter
from app.services.qr_service import _atomic_transition_verified_tx
from app.services.schema_readiness import STAGE4_REVISION
from tests.conftest import sign_test_id_token


def _login_user(client, app, monkeypatch, rsa_keypair, *, sub, email, name):
    private_key, jwks = rsa_keypair
    login_res = client.get("/api/auth/google/login")
    assert login_res.status_code == 302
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
    assert me.status_code == 200
    return me.get_json()["data"]["csrf_token"], params["state"][0]


def test_rate_limiter_is_thread_safe_and_evicts_excess_keys():
    limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=60, max_keys=4)
    allowed_count = 0
    lock = threading.Lock()
    barrier = threading.Barrier(12)

    def _worker():
        nonlocal allowed_count
        barrier.wait()
        if limiter.allow("shared-client"):
            with lock:
                allowed_count += 1

    threads = [threading.Thread(target=_worker) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert allowed_count == 5

    for idx in range(10):
        assert limiter.allow(f"ip-{idx}") is True
    assert len(limiter._hits) <= 4


def test_atomic_transition_verified_tx_rejects_expired_challenge(
    app_with_stub_db, monkeypatch, rsa_keypair
):
    app, _stub = app_with_stub_db
    app.config["SIMULATED_SCHEMA_REVISION"] = STAGE4_REVISION
    merch = app.test_client()
    cust = app.test_client()

    m_csrf, _ = _login_user(
        merch,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    _login_user(
        cust,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    qr = merch.post(
        "/api/merchant/qr-requests",
        json={"amount": "25.00", "currency": "INR", "expiry_minutes": 5},
        headers={"X-CSRF-Token": m_csrf},
    )
    assert qr.status_code == 201
    qr_data = qr.get_json()["data"]

    ver = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_data["qr_token"]},
        headers={"X-CSRF-Token": cust.get("/api/auth/csrf").get_json()["data"]["csrf_token"]},
    )
    assert ver.status_code == 200

    now = datetime.now(timezone.utc)
    with app.app_context():
        tx = (
            db.session.query(Transaction)
            .filter(Transaction.request_id == qr_data["request_id"])
            .first()
        )
        assert tx is not None
        tx.expires_at = now + timedelta(minutes=5)
        tx.challenge_expires_at = now - timedelta(seconds=1)
        db.session.flush()
        with pytest.raises(IntegrityError):
            _atomic_transition_verified_tx(
                tx,
                customer_id=tx.customer_id,
                new_status="completed",
                now=now,
            )


def test_security_headers_present_without_breaking_cors(client, app_with_stub_db):
    app, _stub = app_with_stub_db
    origin = app.config["FRONTEND_ORIGIN"]
    res = client.get("/api/auth/csrf", headers={"Origin": origin})
    assert res.status_code == 200
    assert res.headers.get("X-Content-Type-Options") == "nosniff"
    assert res.headers.get("X-Frame-Options") == "DENY"
    assert res.headers.get("Referrer-Policy") == "no-referrer"
    assert res.headers.get("Cache-Control") == "no-store"
    assert res.headers.get("Access-Control-Allow-Origin") == origin
    assert res.headers.get("Access-Control-Allow-Credentials") == "true"


def test_csrf_untrusted_origin_and_oidc_state_replay_rejected(
    client, app_with_stub_db, monkeypatch, rsa_keypair
):
    app, _stub = app_with_stub_db
    csrf_token, used_state = _login_user(
        client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="sub-sec-1",
        email="secuser@example.com",
        name="Security Tester",
    )

    # Missing CSRF token must fail on POST.
    no_csrf = client.post("/api/customer/verify-qr", json={"token": "bad"})
    assert no_csrf.status_code == 403

    # Untrusted Origin must fail even when a valid CSRF token is supplied.
    bad_origin = client.post(
        "/api/customer/verify-qr",
        json={"token": "bad"},
        headers={
            "X-CSRF-Token": csrf_token,
            "Origin": "https://evil.example",
        },
    )
    assert bad_origin.status_code == 403

    # Replaying an already-consumed OAuth state must fail and not authenticate.
    client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_token})
    replay_cb = client.get(f"/api/auth/google/callback?code=c&state={used_state}")
    assert replay_cb.status_code == 302
    assert "error=invalid_oauth_state" in replay_cb.headers["Location"]
    assert client.get("/api/auth/me").status_code == 401
