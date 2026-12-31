import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from sqlalchemy.exc import OperationalError

from app.extensions import db
from app.services.qr_crypto_service import sign_qr_payload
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
    cb = client.get(f"/api/auth/google/callback?code=c&state={params['state'][0]}")
    assert cb.status_code == 302
    me = client.get("/api/auth/me")
    return me.get_json()["data"]["csrf_token"]


def test_end_to_end_reconciliation_and_ownership_protection(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch_client = app.test_client()
    cust_client = app.test_client()
    admin_client = app.test_client()

    m_csrf = _login(
        merch_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )

    # Client-supplied merchant_code / mid / customer_id cannot override authenticated session merchant
    create_res = merch_client.post(
        "/api/merchant/qr-requests",
        json={
            "amount": "125.75",
            "currency": "INR",
            "expiry_minutes": 5,
            "description": "Stage 4 Task 3 Check",
            "merchant_code": "MRC-SPOOFED-999",
            "merchant_id": 99999,
            "mid": "MRC-SPOOFED-999",
        },
        headers={"X-CSRF-Token": m_csrf},
    )
    assert create_res.status_code == 201
    created = create_res.get_json()["data"]
    assert created["merchant_code"] == "MRC-DEVA-001"
    assert created["key_id"] == "test-p256-v1"
    assert "BEGIN PRIVATE KEY" not in json.dumps(created)

    # Merchant cannot invoke Customer-only verification endpoint
    m_verify = merch_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": created["qr_token"]},
        headers={"X-CSRF-Token": m_csrf},
    )
    assert m_verify.status_code == 403
    assert stub.transactions[created["id"]].status == "pending"
    assert len(stub.used_nonces) == 0

    # Customer logs in and verifies
    c_csrf = _login(
        cust_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    verify_res = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": created["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert verify_res.status_code == 200
    v_data = verify_res.get_json()["data"]
    assert v_data["verification_status"] == "verified"
    v_tx = v_data["transaction"]
    assert v_tx["request_id"] == created["request_id"]
    assert v_tx["key_id"] == "test-p256-v1"
    assert v_tx["amount"] == "125.75"
    assert v_tx["currency"] == "INR"
    assert v_tx["merchant_code"] == "MRC-DEVA-001"
    assert v_tx["status"] == "verified"

    # Step 2: Confirm simulated payment -> completes transaction & consumes nonce
    pay_res = cust_client.post(
        "/api/customer/payments/confirm",
        json={
            "request_id": created["request_id"],
            "confirmation_token": v_data["confirmation_token"],
        },
        headers={"X-CSRF-Token": c_csrf},
    )
    assert pay_res.status_code == 200
    assert pay_res.get_json()["data"]["transaction"]["status"] == "completed"

    # Reconcile across Merchant Requests, Merchant Dashboard, Customer Payments, Customer Dashboard, and Admin Transactions
    m_dash = merch_client.get("/api/merchant/dashboard").get_json()["data"]
    m_reqs = merch_client.get("/api/merchant/requests").get_json()["data"]["items"]
    c_dash = cust_client.get("/api/customer/dashboard").get_json()["data"]
    c_hist = cust_client.get("/api/customer/payments").get_json()["data"]["items"]

    _login(
        admin_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-admin-3",
        email="rakesh@securepay.test",
        name="Kathi Rakesh",
    )
    a_txs = admin_client.get("/api/admin/transactions").get_json()["data"]["items"]

    assert m_dash["stats"]["verified_transactions"] == 1
    assert c_dash["stats"]["verified_payments_count"] == 1
    assert m_reqs[0]["request_id"] == created["request_id"]
    assert m_reqs[0]["status"] == "completed"
    assert m_reqs[0]["key_id"] == "test-p256-v1"
    assert m_reqs[0]["completed_at"] == c_hist[0]["completed_at"]
    assert c_hist[0]["request_id"] == created["request_id"]
    assert c_hist[0]["amount"] == "125.75"
    assert a_txs[0]["request_id"] == created["request_id"]
    assert a_txs[0]["status"] == "completed"
    assert any(
        a.action == "customer.qr_verified" and a.details.get("key_id") == "test-p256-v1"
        for a in stub.audit_logs
    )
    assert any(
        a.action == "customer.payment_completed" and a.details.get("key_id") == "test-p256-v1"
        for a in stub.audit_logs
    )


def test_adversarial_tampered_exp_nonce_unknown_kid_and_nonce_preserved_on_failed_verify(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch_client = app.test_client()
    cust_client = app.test_client()

    m_csrf = _login(
        merch_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    created = merch_client.post(
        "/api/merchant/qr-requests",
        json={"amount": "80.00", "currency": "INR", "expiry_minutes": 5},
        headers={"X-CSRF-Token": m_csrf},
    ).get_json()["data"]

    c_csrf = _login(
        cust_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    envelope = json.loads(created["qr_token"])
    priv_key = app.config["QR_KEY_REGISTRY"]["private_key"]

    # 1. Altered expiry timestamp fails signature validation without consuming valid nonce
    bad_exp = json.loads(json.dumps(envelope))
    bad_exp["p"]["exp"] += 600
    r_exp = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": json.dumps(bad_exp)},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert r_exp.status_code == 400
    assert r_exp.get_json()["error"]["code"] == "INVALID_SIGNATURE"

    # 2. Altered nonce fails signature validation without consuming valid nonce
    bad_nonce = json.loads(json.dumps(envelope))
    bad_nonce["p"]["non"] = "tampered-nonce-value-123456"
    r_non = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": json.dumps(bad_nonce)},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert r_non.status_code == 400
    assert r_non.get_json()["error"]["code"] == "INVALID_SIGNATURE"

    # 3. Unknown kid fails closed via customer verify endpoint
    unknown_kid_payload = json.loads(json.dumps(envelope["p"]))
    unknown_kid_payload["kid"] = "sp-ecdsa-p256-retired"
    unknown_kid_token, _ = sign_qr_payload(unknown_kid_payload, priv_key)
    r_kid = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": unknown_kid_token},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert r_kid.status_code == 400
    assert r_kid.get_json()["error"]["code"] == "INVALID_SIGNATURE"

    # Original valid nonce remains unconsumed after failed tampering attempts
    assert len(stub.used_nonces) == 0
    assert stub.transactions[created["id"]].status == "pending"

    # Submitting the real untampered QR verifies first, then payment confirms once and burns nonce
    ok_res = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": created["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert ok_res.status_code == 200
    assert len(stub.used_nonces) == 0
    pay_ok = cust_client.post(
        "/api/customer/payments/confirm",
        json={
            "request_id": created["request_id"],
            "confirmation_token": ok_res.get_json()["data"]["confirmation_token"],
        },
        headers={"X-CSRF-Token": c_csrf},
    )
    assert pay_ok.status_code == 200
    assert len(stub.used_nonces) == 1


def test_db_failure_during_qr_verification_commit_rolls_back_cleanly(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch_client = app.test_client()
    cust_client = app.test_client()

    m_csrf = _login(
        merch_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    created = merch_client.post(
        "/api/merchant/qr-requests",
        json={"amount": "60.00", "currency": "INR", "expiry_minutes": 5},
        headers={"X-CSRF-Token": m_csrf},
    ).get_json()["data"]

    c_csrf = _login(
        cust_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    tx = stub.transactions[created["id"]]
    rollback_called = False
    orig_rollback = db.session.rollback

    def fail_commit():
        raise OperationalError("COMMIT", {}, Exception("simulated DB commit failure"))

    def spy_rollback():
        nonlocal rollback_called
        rollback_called = True
        tx.status = "pending"
        tx.customer_id = None
        tx.verified_at = None
        stub.used_nonces.clear()
        orig_rollback()

    monkeypatch.setattr(db.session, "commit", fail_commit)
    monkeypatch.setattr(db.session, "rollback", spy_rollback)

    res = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": created["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert res.status_code == 503
    assert res.get_json()["error"]["code"] == "DATABASE_ERROR"
    assert rollback_called is True
    assert stub.transactions[created["id"]].status == "pending"
    assert len(stub.used_nonces) == 0


def test_merchant_status_filtering_customer_isolation_and_alert_transitions(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch_client = app.test_client()
    cust_client = app.test_client()
    other_cust_client = app.test_client()
    admin_client = app.test_client()

    m_csrf = _login(
        merch_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    qr_verified = merch_client.post(
        "/api/merchant/qr-requests",
        json={"amount": "110.00", "currency": "INR", "expiry_minutes": 5},
        headers={"X-CSRF-Token": m_csrf},
    ).get_json()["data"]
    qr_pending = merch_client.post(
        "/api/merchant/qr-requests",
        json={"amount": "220.00", "currency": "INR", "expiry_minutes": 5},
        headers={"X-CSRF-Token": m_csrf},
    ).get_json()["data"]

    # Merchant metadata clarifies platform-managed signing mode without generating fake merchant keys
    m_dash = merch_client.get("/api/merchant/dashboard").get_json()["data"]
    assert m_dash["merchant"]["signing_key_mode"] == "platform_managed"
    assert m_dash["merchant"]["has_merchant_public_key"] is False
    assert m_dash["qr_readiness"]["signing_available"] is True

    c_csrf = _login(
        cust_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    ver_1 = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_verified["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert ver_1.status_code == 200
    conf_1 = cust_client.post(
        "/api/customer/payments/confirm",
        json={
            "request_id": qr_verified["request_id"],
            "confirmation_token": ver_1.get_json()["data"]["confirmation_token"],
        },
        headers={"X-CSRF-Token": c_csrf},
    )
    assert conf_1.status_code == 200

    # Customer 2 cannot see Customer 1's completed payments
    _login(
        other_cust_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-4",
        email="cust2@securepay.test",
        name="Customer Two",
    )
    other_hist = other_cust_client.get("/api/customer/payments").get_json()["data"]
    assert other_hist["total"] == 0

    # Customer 1 sees only completed payments (count and rows match)
    cust_dash = cust_client.get("/api/customer/dashboard").get_json()["data"]
    cust_hist = cust_client.get("/api/customer/payments").get_json()["data"]
    assert cust_dash["stats"]["verified_payments_count"] == 1
    assert cust_hist["total"] == 1
    assert cust_hist["items"][0]["status"] == "completed"

    # Merchant status filters distinguish all QR requests vs completed vs pending
    all_reqs = merch_client.get("/api/merchant/requests").get_json()["data"]
    ver_reqs = merch_client.get("/api/merchant/requests?status=completed").get_json()[
        "data"
    ]
    pend_reqs = merch_client.get("/api/merchant/requests?status=pending").get_json()[
        "data"
    ]
    assert all_reqs["total"] == 2
    assert ver_reqs["total"] == 1
    assert ver_reqs["items"][0]["request_id"] == qr_verified["request_id"]
    assert pend_reqs["total"] == 1
    assert pend_reqs["items"][0]["request_id"] == qr_pending["request_id"]

    # Trigger replay fraud alert, test Admin filter + valid & invalid state transitions
    assert (
        cust_client.post(
            "/api/customer/verify-qr",
            json={"qr_data": qr_verified["qr_token"]},
            headers={"X-CSRF-Token": c_csrf},
        ).status_code
        == 409
    )

    a_csrf = _login(
        admin_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-admin-3",
        email="rakesh@securepay.test",
        name="Kathi Rakesh",
    )
    replay_alerts = admin_client.get(
        "/api/admin/fraud-alerts?status=open&severity=critical&alert_type=replay_attack"
    ).get_json()["data"]
    assert replay_alerts["total"] >= 1
    alert_id = replay_alerts["items"][0]["id"]

    # Valid transition: open -> resolved
    res_ok = admin_client.patch(
        f"/api/admin/fraud-alerts/{alert_id}",
        json={"status": "resolved", "note": "Verified replay alert"},
        headers={"X-CSRF-Token": a_csrf},
    )
    assert res_ok.status_code == 200
    assert res_ok.get_json()["data"]["alert"]["status"] == "resolved"

    # Terminal transition rejected: resolved -> open
    res_bad = admin_client.patch(
        f"/api/admin/fraud-alerts/{alert_id}",
        json={"status": "open"},
        headers={"X-CSRF-Token": a_csrf},
    )
    assert res_bad.status_code == 400
    assert res_bad.get_json()["error"]["code"] == "INVALID_ALERT_TRANSITION"


