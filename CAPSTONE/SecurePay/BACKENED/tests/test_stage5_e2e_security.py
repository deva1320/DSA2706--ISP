import json
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from app.services.qr_crypto_service import sign_qr_payload
from tests.conftest import sign_test_id_token


def _login(client, app, monkeypatch, rsa_keypair, *, sub, email, name):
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
    payload = me.get_json()["data"]
    return payload["csrf_token"], payload["user"]


def _create_qr(merchant_client, csrf, amount="150.00", description="Stage 5 E2E"):
    res = merchant_client.post(
        "/api/merchant/qr-requests",
        json={
            "amount": amount,
            "currency": "INR",
            "expiry_minutes": 5,
            "description": description,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert res.status_code == 201
    return res.get_json()["data"]


def test_e2e_01_02_10_verify_pay_cancel_audit_and_notifications(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    """Covers (1) Verify+Pay, (2) Customer cancel, and (10) Audit+Notification consistency."""
    app, stub = app_with_stub_db
    merch = app.test_client()
    cust = app.test_client()

    m_csrf, _ = _login(
        merch,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    c_csrf, _ = _login(
        cust,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    # (1) Successful verify + simulated payment completion
    qr_pay = _create_qr(merch, m_csrf, amount="215.50", description="Order Pay")
    v1 = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_pay["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert v1.status_code == 200
    v1_data = v1.get_json()["data"]
    assert v1_data["verification_status"] == "verified"
    assert len(stub.used_nonces) == 0

    p1 = cust.post(
        "/api/customer/payments/confirm",
        json={
            "request_id": qr_pay["request_id"],
            "confirmation_token": v1_data["confirmation_token"],
        },
        headers={"X-CSRF-Token": c_csrf},
    )
    assert p1.status_code == 200
    assert p1.get_json()["data"]["payment_status"] == "completed"
    assert stub.transactions[qr_pay["id"]].status == "completed"
    assert len(stub.used_nonces) == 1

    # (2) Verify + explicit customer cancellation
    qr_cancel = _create_qr(merch, m_csrf, amount="80.00", description="Order Cancel")
    v2 = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_cancel["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert v2.status_code == 200
    v2_data = v2.get_json()["data"]

    c2 = cust.post(
        "/api/customer/payments/cancel",
        json={
            "request_id": qr_cancel["request_id"],
            "confirmation_token": v2_data["confirmation_token"],
        },
        headers={"X-CSRF-Token": c_csrf},
    )
    assert c2.status_code == 200
    assert c2.get_json()["data"]["payment_status"] == "cancelled"
    assert stub.transactions[qr_cancel["id"]].status == "cancelled"
    assert len(stub.used_nonces) == 2

    # Late confirm after cancel must be rejected
    late_pay = cust.post(
        "/api/customer/payments/confirm",
        json={
            "request_id": qr_cancel["request_id"],
            "confirmation_token": v2_data["confirmation_token"],
        },
        headers={"X-CSRF-Token": c_csrf},
    )
    assert late_pay.status_code == 409
    assert late_pay.get_json()["error"]["code"] == "REQUEST_CANCELLED"

    # (10) Audit log + notification consistency without leaking sensitive key material
    audit_actions = [a.action for a in stub.audit_logs]
    assert audit_actions.count("merchant.qr_created") == 2
    assert audit_actions.count("customer.qr_verified") == 2
    assert audit_actions.count("customer.payment_completed") == 1
    assert audit_actions.count("customer.payment_cancelled") == 1

    c_notifs = cust.get("/api/notifications").get_json()["data"]["items"]
    m_notifs = merch.get("/api/notifications").get_json()["data"]["items"]
    assert {n["event_type"] for n in c_notifs} == {
        "payment_completed_customer",
        "payment_cancelled_customer",
    }
    assert {n["event_type"] for n in m_notifs} == {
        "payment_received_merchant",
        "payment_cancelled_merchant",
    }
    assert all(n["recipient_role"] == "customer" for n in c_notifs)
    assert all(n["recipient_role"] == "merchant" for n in m_notifs)
    assert all(ob.status == "delivered" for ob in stub.notification_outbox.values())


def test_e2e_03_04_invalid_tampered_expired_and_replay_detection(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    """Covers (3) invalid/tampered/expired QR rejection and (4) replay/duplicate prevention."""
    app, stub = app_with_stub_db
    merch = app.test_client()
    cust = app.test_client()

    m_csrf, _ = _login(
        merch,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    c_csrf, _ = _login(
        cust,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    # (3a) Malformed QR rejected + alert recorded
    bad_raw = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": "not-a-json-token"},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert bad_raw.status_code == 400
    assert bad_raw.get_json()["error"]["code"] == "MALFORMED_QR"

    # (3b) Tampered amount fails signature verification without consuming nonce
    qr = _create_qr(merch, m_csrf, amount="100.00", description="Tamper Target")
    envelope = json.loads(qr["qr_token"])
    envelope["p"]["amt"] = 1
    tampered = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": json.dumps(envelope)},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert tampered.status_code == 400
    assert tampered.get_json()["error"]["code"] == "INVALID_SIGNATURE"
    assert len(stub.used_nonces) == 0

    # (3c) Expired QR rejected with 410 EXPIRED_REQUEST and status updated to expired
    qr_exp = _create_qr(merch, m_csrf, amount="50.00", description="Expiring QR")
    exp_tx = stub.transactions[qr_exp["id"]]
    exp_env = json.loads(qr_exp["qr_token"])
    past_dt = datetime.now(timezone.utc) - timedelta(minutes=2)
    exp_payload = json.loads(json.dumps(exp_env["p"]))
    exp_payload["iat"] = int((past_dt - timedelta(minutes=5)).timestamp())
    exp_payload["exp"] = int(past_dt.timestamp())
    priv_key = app.config["QR_KEY_REGISTRY"]["private_key"]
    exp_token, exp_sig = sign_qr_payload(exp_payload, priv_key)
    exp_tx.expires_at = past_dt
    exp_tx.signature = exp_sig

    expired = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": exp_token},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert expired.status_code == 410
    assert expired.get_json()["error"]["code"] == "EXPIRED_REQUEST"
    assert exp_tx.status == "expired"

    # (4) Valid verify+pay succeeds once, duplicate pay is idempotent, and QR replay is blocked (409)
    ver = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert ver.status_code == 200
    tok = ver.get_json()["data"]["confirmation_token"]

    pay_once = cust.post(
        "/api/customer/payments/confirm",
        json={"request_id": qr["request_id"], "confirmation_token": tok},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert pay_once.status_code == 200
    assert pay_once.get_json()["data"]["idempotent"] is False

    pay_dup = cust.post(
        "/api/customer/payments/confirm",
        json={"request_id": qr["request_id"], "confirmation_token": tok},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert pay_dup.status_code == 200
    assert pay_dup.get_json()["data"]["idempotent"] is True

    replay = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert replay.status_code == 409
    assert replay.get_json()["error"]["code"] == "REPLAY_DETECTED"
    assert len(stub.used_nonces) == 1
    assert any(a.alert_type == "replay_attack" for a in stub.fraud_alerts.values())
    assert any(a.alert_type == "invalid_signature" for a in stub.fraud_alerts.values())


def test_e2e_05_simultaneous_pay_and_cancel_race(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    """Covers (5) simultaneous Pay and Cancel race on a single verified transaction."""
    app, stub = app_with_stub_db
    merch = app.test_client()
    c_a = app.test_client()
    c_b = app.test_client()

    m_csrf, _ = _login(
        merch,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    csrf_a, _ = _login(
        c_a,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    csrf_b, _ = _login(
        c_b,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    qr = _create_qr(merch, m_csrf, amount="310.00", description="Race Check")
    ver = c_a.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr["qr_token"]},
        headers={"X-CSRF-Token": csrf_a},
    )
    assert ver.status_code == 200
    tok = ver.get_json()["data"]["confirmation_token"]

    barrier = threading.Barrier(2)
    results = []
    lock = threading.Lock()

    def _run_action(cli, csrf_tok, endpoint):
        barrier.wait()
        resp = cli.post(
            endpoint,
            json={"request_id": qr["request_id"], "confirmation_token": tok},
            headers={"X-CSRF-Token": csrf_tok},
        )
        with lock:
            results.append((endpoint, resp.status_code, resp.get_json()))

    t_pay = threading.Thread(
        target=_run_action,
        args=(c_a, csrf_a, "/api/customer/payments/confirm"),
    )
    t_cancel = threading.Thread(
        target=_run_action,
        args=(c_b, csrf_b, "/api/customer/payments/cancel"),
    )
    t_pay.start()
    t_cancel.start()
    t_pay.join()
    t_cancel.join()

    statuses = sorted(r[1] for r in results)
    assert statuses == [200, 409]
    assert len(stub.used_nonces) == 1
    assert stub.transactions[qr["id"]].status in {"completed", "cancelled"}


def test_e2e_06_07_idor_customer_merchant_and_unauthorized_roles(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    """Covers (6) customer-to-customer and merchant-to-merchant IDOR and (7) role isolation."""
    app, _stub = app_with_stub_db
    merch1 = app.test_client()
    merch2 = app.test_client()
    cust1 = app.test_client()
    cust2 = app.test_client()
    admin = app.test_client()

    m1_csrf, _ = _login(
        merch1,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    c1_csrf, _ = _login(
        cust1,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    c2_csrf, _ = _login(
        cust2,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-other",
        email="custother@securepay.test",
        name="Customer Other",
    )
    _, merch2_user = _login(
        merch2,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-other",
        email="merchother@securepay.test",
        name="Merchant Other",
    )
    a_csrf, _ = _login(
        admin,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-admin-3",
        email="rakesh@securepay.test",
        name="Kathi Rakesh",
    )

    # Promote second merchant cleanly via Admin API (revokes old sessions), then re-login as merchant
    promo = admin.patch(
        f"/api/admin/users/{merch2_user['id']}/role",
        json={"role": "merchant", "reason": "Stage 5 IDOR verification"},
        headers={"X-CSRF-Token": a_csrf},
    )
    assert promo.status_code == 200
    assert merch2.get("/api/auth/me").status_code == 401
    m2_csrf, _ = _login(
        merch2,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-other",
        email="merchother@securepay.test",
        name="Merchant Other",
    )

    # Merchant 1 creates two QR requests: one pending, one completed by Customer 1
    qr_pending = _create_qr(merch1, m1_csrf, amount="60.00", description="M1 Pending")
    qr_done = _create_qr(merch1, m1_csrf, amount="90.00", description="M1 Done")

    ver_done = cust1.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_done["qr_token"]},
        headers={"X-CSRF-Token": c1_csrf},
    ).get_json()["data"]
    assert (
        cust1.post(
            "/api/customer/payments/confirm",
            json={
                "request_id": qr_done["request_id"],
                "confirmation_token": ver_done["confirmation_token"],
            },
            headers={"X-CSRF-Token": c1_csrf},
        ).status_code
        == 200
    )

    # (6a) Customer-to-Customer IDOR checks
    c1_tx_id = qr_done["id"]
    assert (
        cust2.post(
            f"/api/customer/payments/{c1_tx_id}/hide",
            headers={"X-CSRF-Token": c2_csrf},
        ).status_code
        == 404
    )
    assert cust2.get("/api/customer/payments").get_json()["data"]["items"] == []
    c1_notif_id = cust1.get("/api/notifications").get_json()["data"]["items"][0]["id"]
    assert (
        cust2.patch(
            f"/api/notifications/{c1_notif_id}/read",
            headers={"X-CSRF-Token": c2_csrf},
        ).status_code
        == 404
    )

    # (6b) Merchant-to-Merchant IDOR checks
    assert (
        merch2.post(
            f"/api/merchant/requests/{qr_pending['request_id']}/cancel",
            headers={"X-CSRF-Token": m2_csrf},
        ).status_code
        == 404
    )
    assert merch2.get("/api/merchant/requests").get_json()["data"]["items"] == []
    m1_notif_id = merch1.get("/api/notifications").get_json()["data"]["items"][0]["id"]
    assert (
        merch2.patch(
            f"/api/notifications/{m1_notif_id}/read",
            headers={"X-CSRF-Token": m2_csrf},
        ).status_code
        == 404
    )

    # (7) Cross-role & unauthenticated access blocked (403 / 401)
    assert cust1.get("/api/merchant/dashboard").status_code == 403
    assert cust1.get("/api/admin/overview").status_code == 403
    assert merch1.get("/api/customer/dashboard").status_code == 403
    assert merch1.get("/api/admin/overview").status_code == 403
    anon = app.test_client()
    assert anon.get("/api/customer/payments").status_code == 401
    assert anon.get("/api/merchant/requests").status_code == 401
    assert anon.get("/api/admin/users").status_code == 401


def test_e2e_08_09_csrf_origin_and_session_expiry_mid_transaction(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    """Covers (8) CSRF/Origin rejection and (9) session expiry between QR Verify and Pay."""
    app, stub = app_with_stub_db
    merch = app.test_client()
    cust = app.test_client()

    m_csrf, _ = _login(
        merch,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    c_csrf, c_user = _login(
        cust,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    qr = _create_qr(merch, m_csrf, amount="175.00", description="Session Expiry Check")

    # (8) Missing CSRF token and untrusted Origin must be rejected on state-changing requests
    assert cust.post("/api/customer/verify-qr", json={"qr_data": qr["qr_token"]}).status_code == 403
    assert (
        cust.post(
            "/api/customer/verify-qr",
            json={"qr_data": qr["qr_token"]},
            headers={"X-CSRF-Token": c_csrf, "Origin": "https://evil.example"},
        ).status_code
        == 403
    )

    # Customer verifies QR while authenticated
    ver = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr["qr_token"]},
        headers={"X-CSRF-Token": c_csrf, "Origin": "http://localhost:5173"},
    )
    assert ver.status_code == 200
    conf_token = ver.get_json()["data"]["confirmation_token"]
    assert stub.transactions[qr["id"]].status == "verified"

    # (9) Expire the customer's active server-side session before clicking Pay
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    for sess in stub.sessions.values():
        if sess.user_id == c_user["id"]:
            sess.expires_at = past

    # Attempting to confirm or cancel after session expiry must return 401 and leave transaction uncompleted
    expired_pay = cust.post(
        "/api/customer/payments/confirm",
        json={"request_id": qr["request_id"], "confirmation_token": conf_token},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert expired_pay.status_code == 401
    assert expired_pay.get_json()["error"]["code"] == "UNAUTHENTICATED"

    assert stub.transactions[qr["id"]].status == "verified"
    assert len(stub.used_nonces) == 0
    assert not any(a.action == "customer.payment_completed" for a in stub.audit_logs)
    assert len(stub.notifications) == 0
