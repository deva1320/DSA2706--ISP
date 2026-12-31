import json
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models.merchant import Merchant
from app.models.user import User
from app.services.qr_crypto_service import sign_qr_payload
from tests.conftest import sign_test_id_token


def _login_user(client, app, monkeypatch, rsa_keypair, *, sub, email, name):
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


def _create_qr(merchant_client, csrf, amount="250.50", currency="INR", expiry=5):
    res = merchant_client.post(
        "/api/merchant/qr-requests",
        json={
            "amount": amount,
            "currency": currency,
            "expiry_minutes": expiry,
            "description": "Campus test order",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert res.status_code == 201
    return res.get_json()["data"]


def test_m1_valid_signature_verifies_and_consumes_nonce(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch_client = app.test_client()
    cust_client = app.test_client()

    merch_csrf = _login_user(
        merch_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    qr_data = _create_qr(merch_client, merch_csrf, amount="250.50")
    assert qr_data["merchant_code"] == "MRC-DEVA-001"
    assert qr_data["amount_minor"] == 25050

    cust_csrf = _login_user(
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
        json={"qr_data": qr_data["qr_token"]},
        headers={"X-CSRF-Token": cust_csrf},
    )
    assert verify_res.status_code == 200
    body = verify_res.get_json()["data"]
    assert body["verification_status"] == "verified"
    assert body["confirmation_required"] is True
    assert body["confirmation_token"]
    assert body["transaction"]["amount"] == "250.50"
    assert body["transaction"]["merchant_code"] == "MRC-DEVA-001"
    # Verification alone does not consume nonce or mark payment completed
    assert len(stub.used_nonces) == 0

    confirm_res = cust_client.post(
        "/api/customer/payments/confirm",
        json={
            "request_id": qr_data["request_id"],
            "confirmation_token": body["confirmation_token"],
        },
        headers={"X-CSRF-Token": cust_csrf},
    )
    assert confirm_res.status_code == 200
    assert confirm_res.get_json()["data"]["payment_status"] == "completed"
    assert len(stub.used_nonces) == 1

    # Customer sees only their own completed payment history
    hist = cust_client.get("/api/customer/payments")
    assert hist.status_code == 200
    assert hist.get_json()["data"]["total"] == 1
    assert any(a.action == "customer.qr_verified" for a in stub.audit_logs)
    assert any(a.action == "customer.payment_completed" for a in stub.audit_logs)


def test_tampered_fields_and_invalid_signature_rejected_with_fraud_alerts(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch_client = app.test_client()
    cust_client = app.test_client()

    merch_csrf = _login_user(
        merch_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    qr_data = _create_qr(merch_client, merch_csrf, amount="100.00")
    envelope = json.loads(qr_data["qr_token"])

    cust_csrf = _login_user(
        cust_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    # 1. Modified amount
    tampered_amt = json.loads(json.dumps(envelope))
    tampered_amt["p"]["amt"] = 1
    r1 = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": json.dumps(tampered_amt)},
        headers={"X-CSRF-Token": cust_csrf},
    )
    assert r1.status_code == 400
    assert r1.get_json()["error"]["code"] == "INVALID_SIGNATURE"

    # 2. Modified currency
    tampered_cur = json.loads(json.dumps(envelope))
    tampered_cur["p"]["cur"] = "USD"
    r2 = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": json.dumps(tampered_cur)},
        headers={"X-CSRF-Token": cust_csrf},
    )
    assert r2.status_code == 400

    # 3. Modified merchant ID
    tampered_mid = json.loads(json.dumps(envelope))
    tampered_mid["p"]["mid"] = "MRC-SECOND-002"
    r3 = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": json.dumps(tampered_mid)},
        headers={"X-CSRF-Token": cust_csrf},
    )
    assert r3.status_code == 400

    # 4. Modified request ID
    tampered_rid = json.loads(json.dumps(envelope))
    tampered_rid["p"]["rid"] = "00000000000000000000000000000000"
    r4 = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": json.dumps(tampered_rid)},
        headers={"X-CSRF-Token": cust_csrf},
    )
    assert r4.status_code == 400

    # 5. Forged signature signed with wrong ECDSA private key
    rogue_key = ec.generate_private_key(ec.SECP256R1())
    forged_token, _ = sign_qr_payload(envelope["p"], rogue_key)
    r5 = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": forged_token},
        headers={"X-CSRF-Token": cust_csrf},
    )
    assert r5.status_code == 400
    assert r5.get_json()["error"]["code"] == "INVALID_SIGNATURE"

    # Fraud alerts logged + velocity escalation triggered on >= 5 failed attempts
    assert any(a.alert_type == "invalid_signature" for a in stub.fraud_alerts.values())
    assert any(
        a.alert_type == "repeated_failed_verifications"
        for a in stub.fraud_alerts.values()
    )


def test_expired_unknown_inactive_unsupported_and_malformed_qrs_rejected(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch_client = app.test_client()
    cust_client = app.test_client()

    merch_csrf = _login_user(
        merch_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    qr_data = _create_qr(merch_client, merch_csrf, amount="50.00")

    cust_csrf = _login_user(
        cust_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    # 1. Malformed & oversized payloads
    assert (
        cust_client.post(
            "/api/customer/verify-qr",
            json={"qr_data": "not-json"},
            headers={"X-CSRF-Token": cust_csrf},
        ).get_json()["error"]["code"]
        == "MALFORMED_QR"
    )
    assert (
        cust_client.post(
            "/api/customer/verify-qr",
            json={"qr_data": "x" * 5000},
            headers={"X-CSRF-Token": cust_csrf},
        ).get_json()["error"]["code"]
        == "MALFORMED_QR"
    )

    # 2. Unsupported payload version
    priv_key = app.config["QR_KEY_REGISTRY"]["private_key"]
    env = json.loads(qr_data["qr_token"])
    bad_ver = json.loads(json.dumps(env["p"]))
    bad_ver["ver"] = 99
    bad_ver_token, _ = sign_qr_payload(bad_ver, priv_key)
    r_ver = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": bad_ver_token},
        headers={"X-CSRF-Token": cust_csrf},
    )
    assert r_ver.status_code == 400
    assert r_ver.get_json()["error"]["code"] == "UNSUPPORTED_VERSION"

    # 3. Unknown merchant (valid signature, unknown mid)
    unknown_mid_p = json.loads(json.dumps(env["p"]))
    unknown_mid_p["mid"] = "MRC-GHOST-999"
    unknown_token, _ = sign_qr_payload(unknown_mid_p, priv_key)
    r_unk = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": unknown_token},
        headers={"X-CSRF-Token": cust_csrf},
    )
    assert r_unk.status_code == 404
    assert r_unk.get_json()["error"]["code"] == "UNKNOWN_MERCHANT"

    # 4. Expired QR request (valid signature whose exp & DB expires_at are in the past)
    tx = stub.transactions[qr_data["id"]]
    past_dt = datetime.now(timezone.utc) - timedelta(minutes=2)
    exp_payload = json.loads(json.dumps(env["p"]))
    exp_payload["iat"] = int((past_dt - timedelta(minutes=5)).timestamp())
    exp_payload["exp"] = int(past_dt.timestamp())
    exp_token, exp_sig = sign_qr_payload(exp_payload, priv_key)
    tx.expires_at = past_dt
    tx.signature = exp_sig
    r_exp = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": exp_token},
        headers={"X-CSRF-Token": cust_csrf},
    )
    assert r_exp.status_code == 410
    assert r_exp.get_json()["error"]["code"] == "EXPIRED_REQUEST"
    assert tx.status == "expired"

    # 5. Inactive merchant
    qr2 = _create_qr(merch_client, merch_csrf, amount="75.00")
    stub.users[1].is_active = False
    r_inact = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr2["qr_token"]},
        headers={"X-CSRF-Token": cust_csrf},
    )
    assert r_inact.status_code == 403
    assert r_inact.get_json()["error"]["code"] == "INACTIVE_MERCHANT"


def test_replay_detected_and_concurrent_verification_race_allows_only_one(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch_client = app.test_client()

    merch_csrf = _login_user(
        merch_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    qr_data = _create_qr(merch_client, merch_csrf, amount="300.00")

    # Authenticate two customer clients for concurrent submission
    c1 = app.test_client()
    c2 = app.test_client()
    csrf1 = _login_user(
        c1,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    csrf2 = _login_user(
        c2,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    barrier = threading.Barrier(2)
    results = []
    tokens = []

    def worker(cli, tok):
        barrier.wait()
        resp = cli.post(
            "/api/customer/verify-qr",
            json={"qr_data": qr_data["qr_token"]},
            headers={"X-CSRF-Token": tok},
        )
        results.append(resp.status_code)
        if resp.status_code == 200:
            tokens.append((cli, tok, resp.get_json()["data"]["confirmation_token"]))

    t1 = threading.Thread(target=worker, args=(c1, csrf1))
    t2 = threading.Thread(target=worker, args=(c2, csrf2))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    # Strictly one verify wins (200) and the concurrent scan is rejected (409)
    assert sorted(results) == [200, 409]
    assert any(a.alert_type == "replay_attack" for a in stub.fraud_alerts.values())

    # Winning customer completes payment once and burns UsedNonce
    win_cli, win_csrf, conf_tok = tokens[0]
    pay_res = win_cli.post(
        "/api/customer/payments/confirm",
        json={"request_id": qr_data["request_id"], "confirmation_token": conf_tok},
        headers={"X-CSRF-Token": win_csrf},
    )
    assert pay_res.status_code == 200
    assert len(stub.used_nonces) == 1

    # Sequential replay is also rejected cleanly with 409
    replay_again = c1.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_data["qr_token"]},
        headers={"X-CSRF-Token": csrf1},
    )
    assert replay_again.status_code == 409
    assert replay_again.get_json()["error"]["code"] == "REPLAY_DETECTED"


def test_role_isolation_merchant_customer_admin_fraud_alerts_and_rollback(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    m1_client = app.test_client()
    m2_client = app.test_client()
    cust_client = app.test_client()
    admin_client = app.test_client()

    m1_csrf = _login_user(
        m1_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    qr1 = _create_qr(m1_client, m1_csrf, amount="400.00")

    # Second merchant cannot view first merchant's requests
    _login_user(
        m2_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-6",
        email="merchant2@securepay.test",
        name="Second Merchant",
    )
    m2_reqs = m2_client.get("/api/merchant/requests")
    assert m2_reqs.status_code == 200
    assert m2_reqs.get_json()["data"]["total"] == 0

    # Customer cannot create QR requests or access admin fraud alerts
    cust_csrf = _login_user(
        cust_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    assert (
        cust_client.post(
            "/api/merchant/qr-requests",
            json={"amount": "10.00"},
            headers={"X-CSRF-Token": cust_csrf},
        ).status_code
        == 403
    )
    assert cust_client.get("/api/admin/fraud-alerts").status_code == 403

    # Trigger an invalid signature alert so Admin can review/resolve it
    cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": "bad-qr"},
        headers={"X-CSRF-Token": cust_csrf},
    )

    admin_csrf = _login_user(
        admin_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-admin-3",
        email="rakesh@securepay.test",
        name="Kathi Rakesh",
    )
    alerts_res = admin_client.get("/api/admin/fraud-alerts?status=open")
    assert alerts_res.status_code == 200
    alerts = alerts_res.get_json()["data"]["items"]
    assert len(alerts) >= 1

    alert_id = alerts[0]["id"]
    review_res = admin_client.patch(
        f"/api/admin/fraud-alerts/{alert_id}",
        json={"status": "reviewed", "note": "Investigated test alert"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert review_res.status_code == 200
    assert review_res.get_json()["data"]["alert"]["status"] == "reviewed"
    assert any(a.action == "admin.fraud_alert_updated" for a in stub.audit_logs)

    # Database failure during QR creation rolls back cleanly
    rollback_called = False

    def fail_commit():
        raise SQLAlchemyError("simulated failure")

    def mark_rollback():
        nonlocal rollback_called
        rollback_called = True

    monkeypatch.setattr(db.session, "commit", fail_commit)
    monkeypatch.setattr(db.session, "rollback", mark_rollback)
    # Use merchant client (re-login since session stub unaffected)
    try:
        m1_client.post(
            "/api/merchant/qr-requests",
            json={"amount": "99.00"},
            headers={"X-CSRF-Token": m1_csrf},
        )
    except SQLAlchemyError:
        pass
    assert rollback_called is True
    assert qr1["request_id"]

