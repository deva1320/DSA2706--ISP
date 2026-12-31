import json
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from sqlalchemy.exc import OperationalError

from app.extensions import db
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


def _create_qr(merchant_client, csrf, amount="199.00", expiry=5, description="Cafe order"):
    res = merchant_client.post(
        "/api/merchant/qr-requests",
        json={
            "amount": amount,
            "currency": "INR",
            "expiry_minutes": expiry,
            "description": description,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert res.status_code == 201
    return res.get_json()["data"]


def test_verification_stops_before_completion_and_pay_completes_once_with_notifications(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch = app.test_client()
    cust = app.test_client()

    m_csrf = _login(
        merch,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    qr = _create_qr(merch, m_csrf, amount="349.50")

    c_csrf = _login(
        cust,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    # Step 1: Verify only -> awaiting confirmation, NOT completed, NO nonce consumed, NO merchant notification
    ver = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert ver.status_code == 200
    v_data = ver.get_json()["data"]
    assert v_data["verification_status"] == "verified"
    assert v_data["confirmation_required"] is True
    assert v_data["confirmation_token"]
    assert stub.transactions[qr["id"]].status == "verified"
    assert len(stub.used_nonces) == 0
    assert len(stub.notifications) == 0
    assert merch.get("/api/merchant/dashboard").get_json()["data"]["stats"]["completed_transactions"] == 0
    assert cust.get("/api/customer/dashboard").get_json()["data"]["stats"]["completed_payments_count"] == 0

    # Merchant cannot confirm or receive premature notification
    assert merch.get("/api/notifications").get_json()["data"]["total"] == 0

    # Step 2: Explicit Pay -> completed + UsedNonce + AuditLog + customer & merchant notifications
    pay = cust.post(
        "/api/customer/payments/confirm",
        json={
            "request_id": qr["request_id"],
            "confirmation_token": v_data["confirmation_token"],
        },
        headers={"X-CSRF-Token": c_csrf},
    )
    assert pay.status_code == 200
    p_data = pay.get_json()["data"]
    assert p_data["payment_status"] == "completed"
    assert p_data["idempotent"] is False
    assert p_data["transaction"]["status"] == "completed"
    assert p_data["transaction"]["completed_at"] is not None
    assert len(stub.used_nonces) == 1

    # Duplicate retry on Pay with same token returns idempotent 200 with zero duplicate writes/notifications
    pay_retry = cust.post(
        "/api/customer/payments/confirm",
        json={
            "request_id": qr["request_id"],
            "confirmation_token": v_data["confirmation_token"],
        },
        headers={"X-CSRF-Token": c_csrf},
    )
    assert pay_retry.status_code == 200
    assert pay_retry.get_json()["data"]["idempotent"] is True

    completed_audits = [
        a for a in stub.audit_logs if a.action == "customer.payment_completed"
    ]
    assert len(completed_audits) == 1

    c_notifs = cust.get("/api/notifications").get_json()["data"]
    m_notifs = merch.get("/api/notifications").get_json()["data"]
    assert c_notifs["total"] == 1
    assert c_notifs["unread_count"] == 1
    assert c_notifs["items"][0]["event_type"] == "payment_completed_customer"
    assert qr["qr_token"] not in c_notifs["items"][0]["message"]

    assert m_notifs["total"] == 1
    assert m_notifs["unread_count"] == 1
    assert m_notifs["items"][0]["event_type"] == "payment_received_merchant"
    assert "349.50" in m_notifs["items"][0]["message"]

    # Re-scanning completed QR fails closed with 409 REPLAY_DETECTED
    replay = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert replay.status_code == 409
    assert replay.get_json()["error"]["code"] == "REPLAY_DETECTED"


def test_cancel_flow_consumes_nonce_blocks_later_pay_and_notifies_safely(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch = app.test_client()
    cust = app.test_client()

    m_csrf = _login(
        merch,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    qr = _create_qr(merch, m_csrf, amount="120.00")

    c_csrf = _login(
        cust,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    ver = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    ).get_json()["data"]

    # Customer clicks Cancel
    cancel_res = cust.post(
        "/api/customer/payments/cancel",
        json={
            "request_id": qr["request_id"],
            "confirmation_token": ver["confirmation_token"],
        },
        headers={"X-CSRF-Token": c_csrf},
    )
    assert cancel_res.status_code == 200
    c_data = cancel_res.get_json()["data"]
    assert c_data["payment_status"] == "cancelled"
    assert c_data["transaction"]["status"] == "cancelled"
    assert c_data["transaction"]["cancelled_at"] is not None
    assert len(stub.used_nonces) == 1

    # Duplicate Cancel retry is idempotent and does not duplicate notifications
    cancel_retry = cust.post(
        "/api/customer/payments/cancel",
        json={
            "request_id": qr["request_id"],
            "confirmation_token": ver["confirmation_token"],
        },
        headers={"X-CSRF-Token": c_csrf},
    )
    assert cancel_retry.status_code == 200
    assert cancel_retry.get_json()["data"]["idempotent"] is True

    # Cancelled request can never later be paid or re-scanned
    pay_after_cancel = cust.post(
        "/api/customer/payments/confirm",
        json={
            "request_id": qr["request_id"],
            "confirmation_token": ver["confirmation_token"],
        },
        headers={"X-CSRF-Token": c_csrf},
    )
    assert pay_after_cancel.status_code == 409
    assert pay_after_cancel.get_json()["error"]["code"] == "REQUEST_CANCELLED"

    rescan_after_cancel = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert rescan_after_cancel.status_code == 409

    # Merchant received cancellation notification, NEVER payment_received_merchant
    m_notifs = merch.get("/api/notifications").get_json()["data"]["items"]
    c_notifs = cust.get("/api/notifications").get_json()["data"]["items"]
    assert len(m_notifs) == 1
    assert m_notifs[0]["event_type"] == "payment_cancelled_merchant"
    assert len(c_notifs) == 1
    assert c_notifs[0]["event_type"] == "payment_cancelled_customer"
    assert merch.get("/api/merchant/dashboard").get_json()["data"]["stats"]["completed_transactions"] == 0


def test_wrong_customer_tampered_challenge_and_expired_challenge_rejected(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch = app.test_client()
    cust1 = app.test_client()
    cust2 = app.test_client()

    m_csrf = _login(
        merch,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    qr = _create_qr(merch, m_csrf, amount="75.00")

    c1_csrf = _login(
        cust1,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    c2_csrf = _login(
        cust2,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-99",
        email="othercust@securepay.test",
        name="Other Customer",
    )

    ver = cust1.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr["qr_token"]},
        headers={"X-CSRF-Token": c1_csrf},
    ).get_json()["data"]

    # Wrong customer cannot pay or cancel Customer 1's challenge
    r_wrong_pay = cust2.post(
        "/api/customer/payments/confirm",
        json={
            "request_id": qr["request_id"],
            "confirmation_token": ver["confirmation_token"],
        },
        headers={"X-CSRF-Token": c2_csrf},
    )
    assert r_wrong_pay.status_code == 403
    assert r_wrong_pay.get_json()["error"]["code"] == "CHALLENGE_CUSTOMER_MISMATCH"

    r_wrong_cancel = cust2.post(
        "/api/customer/payments/cancel",
        json={
            "request_id": qr["request_id"],
            "confirmation_token": ver["confirmation_token"],
        },
        headers={"X-CSRF-Token": c2_csrf},
    )
    assert r_wrong_cancel.status_code == 403

    # Tampered confirmation token rejected
    r_bad_tok = cust1.post(
        "/api/customer/payments/confirm",
        json={"request_id": qr["request_id"], "confirmation_token": "forged-token"},
        headers={"X-CSRF-Token": c1_csrf},
    )
    assert r_bad_tok.status_code == 403
    assert r_bad_tok.get_json()["error"]["code"] == "INVALID_CONFIRMATION_TOKEN"
    assert stub.transactions[qr["id"]].status == "verified"

    # Expired challenge/QR cannot be paid
    stub.transactions[qr["id"]].expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    r_exp = cust1.post(
        "/api/customer/payments/confirm",
        json={
            "request_id": qr["request_id"],
            "confirmation_token": ver["confirmation_token"],
        },
        headers={"X-CSRF-Token": c1_csrf},
    )
    assert r_exp.status_code == 410
    assert r_exp.get_json()["error"]["code"] == "EXPIRED_REQUEST"
    assert stub.transactions[qr["id"]].status == "expired"


def test_concurrent_pay_vs_pay_and_pay_vs_cancel_races(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch = app.test_client()
    m_csrf = _login(
        merch,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )

    # Case A: Concurrent Pay vs Pay produces strictly 1 completion, 1 UsedNonce, 1 audit, 1 merchant notification
    qr1 = _create_qr(merch, m_csrf, amount="500.00")
    c_a = app.test_client()
    c_b = app.test_client()
    csrf_a = _login(
        c_a,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    csrf_b = _login(
        c_b,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    tok1 = c_a.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr1["qr_token"]},
        headers={"X-CSRF-Token": csrf_a},
    ).get_json()["data"]["confirmation_token"]

    barrier1 = threading.Barrier(2)
    pay_statuses = []

    def pay_worker(cli, csrf_tok):
        barrier1.wait()
        r = cli.post(
            "/api/customer/payments/confirm",
            json={"request_id": qr1["request_id"], "confirmation_token": tok1},
            headers={"X-CSRF-Token": csrf_tok},
        )
        pay_statuses.append(r.status_code)

    t1 = threading.Thread(target=pay_worker, args=(c_a, csrf_a))
    t2 = threading.Thread(target=pay_worker, args=(c_b, csrf_b))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert all(s == 200 for s in pay_statuses)
    assert stub.transactions[qr1["id"]].status == "completed"
    assert len([a for a in stub.audit_logs if a.action == "customer.payment_completed"]) == 1
    assert len(stub.used_nonces) == 1
    assert (
        len(
            [
                n
                for n in stub.notifications.values()
                if n.transaction_id == qr1["id"]
                and n.event_type == "payment_received_merchant"
            ]
        )
        == 1
    )

    # Case B: Concurrent Pay vs Cancel settles into strictly ONE terminal outcome ('completed' OR 'cancelled')
    qr2 = _create_qr(merch, m_csrf, amount="600.00")
    tok2 = c_a.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr2["qr_token"]},
        headers={"X-CSRF-Token": csrf_a},
    ).get_json()["data"]["confirmation_token"]

    barrier2 = threading.Barrier(2)
    race_outcomes = {}

    def race_pay():
        barrier2.wait()
        r = c_a.post(
            "/api/customer/payments/confirm",
            json={"request_id": qr2["request_id"], "confirmation_token": tok2},
            headers={"X-CSRF-Token": csrf_a},
        )
        race_outcomes["pay"] = r.status_code

    def race_cancel():
        barrier2.wait()
        r = c_b.post(
            "/api/customer/payments/cancel",
            json={"request_id": qr2["request_id"], "confirmation_token": tok2},
            headers={"X-CSRF-Token": csrf_b},
        )
        race_outcomes["cancel"] = r.status_code

    tp = threading.Thread(target=race_pay)
    tc = threading.Thread(target=race_cancel)
    tp.start()
    tc.start()
    tp.join()
    tc.join()

    assert sorted(race_outcomes.values()) == [200, 409]
    final_tx = stub.transactions[qr2["id"]]
    assert final_tx.status in ("completed", "cancelled")
    tx_notifs = [n for n in stub.notifications.values() if n.transaction_id == qr2["id"]]
    if final_tx.status == "completed":
        assert any(n.event_type == "payment_received_merchant" for n in tx_notifs)
        assert not any(n.event_type == "payment_cancelled_merchant" for n in tx_notifs)
    else:
        assert any(n.event_type == "payment_cancelled_merchant" for n in tx_notifs)
        assert not any(n.event_type == "payment_received_merchant" for n in tx_notifs)


def test_db_failure_during_pay_commit_rolls_back_without_phantom_notifications(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch = app.test_client()
    cust = app.test_client()

    m_csrf = _login(
        merch,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    qr = _create_qr(merch, m_csrf, amount="85.00")
    c_csrf = _login(
        cust,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    tok = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    ).get_json()["data"]["confirmation_token"]

    orig_rollback = db.session.rollback

    def fail_commit():
        raise OperationalError("COMMIT", {}, Exception("simulated disconnect"))

    def clean_rollback():
        stub.used_nonces.clear()
        stub.used_tx_ids.clear()
        stub.transactions[qr["id"]].status = "verified"
        stub.transactions[qr["id"]].completed_at = None
        orig_rollback()

    monkeypatch.setattr(db.session, "commit", fail_commit)
    monkeypatch.setattr(db.session, "rollback", clean_rollback)

    r = cust.post(
        "/api/customer/payments/confirm",
        json={"request_id": qr["request_id"], "confirmation_token": tok},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert r.status_code == 503
    assert len(stub.notifications) == 0
    assert stub.transactions[qr["id"]].status == "verified"


def test_notifications_scoping_admin_fraud_alerts_safe_records_and_merchant_cancel(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch = app.test_client()
    merch2 = app.test_client()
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
    _login(
        merch2,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-6",
        email="merchant2@securepay.test",
        name="Second Merchant",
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
        email="rakesh@securepay.test",
        name="Kathi Rakesh",
    )

    # 1. Merchant cancels pending QR -> consumes nonce & cannot cancel other merchant's request
    qr_pending = _create_qr(merch, m_csrf, amount="42.00")
    assert (
        merch2.post(
            f"/api/merchant/requests/{qr_pending['request_id']}/cancel",
            headers={"X-CSRF-Token": merch2.get("/api/auth/me").get_json()["data"]["csrf_token"]},
        ).status_code
        == 404
    )
    mc_res = merch.post(
        f"/api/merchant/requests/{qr_pending['request_id']}/cancel",
        headers={"X-CSRF-Token": m_csrf},
    )
    assert mc_res.status_code == 200
    assert stub.transactions[qr_pending["id"]].status == "cancelled"
    assert cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_pending["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    ).status_code == 409

    # 2. Complete a real payment and verify presentation-only Customer Hide preserves Merchant/Admin records
    qr_paid = _create_qr(merch, m_csrf, amount="150.00")
    tok = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_paid["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    ).get_json()["data"]["confirmation_token"]
    assert (
        cust.post(
            "/api/customer/payments/confirm",
            json={"request_id": qr_paid["request_id"], "confirmation_token": tok},
            headers={"X-CSRF-Token": c_csrf},
        ).status_code
        == 200
    )

    # Customer notifications vs Merchant notifications isolation
    c_notifs = cust.get("/api/notifications").get_json()["data"]
    m_notifs = merch.get("/api/notifications").get_json()["data"]
    assert c_notifs["total"] >= 1
    assert m_notifs["total"] >= 1
    merch_notif_id = m_notifs["items"][0]["id"]
    # Customer cannot mark Merchant's notification as read
    assert (
        cust.patch(
            f"/api/notifications/{merch_notif_id}/read",
            headers={"X-CSRF-Token": c_csrf},
        ).status_code
        == 404
    )
    # Merchant marks all read
    assert (
        merch.post("/api/notifications/read-all", headers={"X-CSRF-Token": m_csrf}).status_code
        == 200
    )
    assert merch.get("/api/notifications").get_json()["data"]["unread_count"] == 0

    # Admin receives security fraud notification from replay above
    a_notifs = admin.get("/api/notifications").get_json()["data"]
    assert any(n["event_type"] == "security_fraud_alert" for n in a_notifs["items"])

    # CSRF check enforced on confirm/cancel/notifications
    assert (
        cust.post(
            "/api/customer/payments/confirm",
            json={"request_id": qr_paid["request_id"], "confirmation_token": tok},
        ).status_code
        == 403
    )

    # Presentation-only hide excludes from Customer default history, NEVER deletes Merchant/Admin/Audit records
    hide_res = cust.post(
        f"/api/customer/payments/{qr_paid['id']}/hide",
        headers={"X-CSRF-Token": c_csrf},
    )
    assert hide_res.status_code == 200
    assert cust.get("/api/customer/payments").get_json()["data"]["total"] == 0
    assert cust.get("/api/customer/payments?include_hidden=true").get_json()["data"]["total"] == 1
    assert merch.get("/api/merchant/requests?status=completed").get_json()["data"]["total"] == 1
    assert (
        admin.get(f"/api/admin/transactions?q={qr_paid['request_id']}").get_json()["data"]["total"]
        == 1
    )
    assert any(a.action == "customer.payment_hidden_from_view" for a in stub.audit_logs)

    # Destructive DELETE endpoints do NOT exist on financial or audit records
    for path in (
        f"/api/customer/payments/{qr_paid['id']}",
        f"/api/merchant/requests/{qr_paid['request_id']}",
        "/api/admin/transactions",
        "/api/admin/audit-logs",
    ):
        del_res = admin.delete(path, headers={"X-CSRF-Token": a_csrf})
        assert del_res.status_code in (404, 405)

    # Filtered audit log & default reset leaves audit log count intact
    before_audit_count = len(stub.audit_logs)
    filtered_logs = admin.get("/api/admin/audit-logs?action=customer.payment_completed").get_json()["data"]
    assert filtered_logs["total"] == 1
    all_logs = admin.get("/api/admin/audit-logs").get_json()["data"]
    assert all_logs["total"] == before_audit_count

