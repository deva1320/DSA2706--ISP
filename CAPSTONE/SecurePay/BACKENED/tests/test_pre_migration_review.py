import importlib.util
import inspect
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from sqlalchemy import update
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError

from app.extensions import db
from app.models.notification import Notification, NotificationOutbox
from app.models.transaction import VALID_TRANSACTION_STATUSES, Transaction
from app.services import notification_service
from tests.conftest import sign_test_id_token


def _load_migration_module(filename: str):
    path = (
        Path(__file__).resolve().parent.parent
        / "migrations"
        / "versions"
        / filename
    )
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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


def _create_qr(merchant_client, csrf, amount="125.00", expiry=5):
    res = merchant_client.post(
        "/api/merchant/qr-requests",
        json={"amount": amount, "currency": "INR", "expiry_minutes": expiry},
        headers={"X-CSRF-Token": csrf},
    )
    assert res.status_code == 201
    return res.get_json()["data"]


def test_migration_0004_revision_chain_length_and_non_destructive_ddl():
    m3 = _load_migration_module("0003_stage3_qr_security.py")
    m4 = _load_migration_module("0004_stage4_pay_notifications.py")

    assert m4.down_revision == m3.revision == "0003_stage3_qr_security"
    # Critical: Alembic's default alembic_version.version_num is VARCHAR(32)
    assert len(m4.revision) <= 32
    assert m4.revision == "0004_stage4_pay_notifications"

    src = inspect.getsource(m4)
    # Zero destructive data deletes or truncations anywhere in upgrade or downgrade
    assert "DELETE FROM" not in src.upper()
    assert "TRUNCATE" not in src.upper()

    # Model parity checks
    tx_cols = {c.name for c in Transaction.__table__.columns}
    for required_col in (
        "completed_at",
        "cancelled_at",
        "hidden_by_customer_at",
        "challenge_token_hash",
        "challenge_expires_at",
    ):
        assert required_col in tx_cols
        assert required_col in src

    assert "cancelled" in VALID_TRANSACTION_STATUSES
    assert "'cancelled'" in src

    notif_cols = {c.name for c in Notification.__table__.columns}
    outbox_cols = {c.name for c in NotificationOutbox.__table__.columns}
    assert {"dedupe_key", "recipient_user_id", "recipient_role", "read_at"}.issubset(notif_cols)
    assert {"dedupe_key", "status", "attempts", "last_error", "delivered_at"}.issubset(outbox_cols)


def test_postgresql_conditional_update_sql_compiles_with_atomic_guards():
    now = datetime.now(timezone.utc)
    pg = postgresql.dialect()

    claim_stmt = (
        update(Transaction)
        .where(
            Transaction.id == 1,
            Transaction.status == "pending",
            Transaction.expires_at >= now,
        )
        .values(status="verified", customer_id=2)
    )
    claim_sql = str(claim_stmt.compile(dialect=pg))
    assert "UPDATE transactions" in claim_sql
    assert "transactions.status =" in claim_sql
    assert "transactions.expires_at >=" in claim_sql

    complete_stmt = (
        update(Transaction)
        .where(
            Transaction.id == 1,
            Transaction.status == "verified",
            Transaction.customer_id == 2,
            Transaction.expires_at >= now,
        )
        .values(status="completed", completed_at=now)
    )
    complete_sql = str(complete_stmt.compile(dialect=pg))
    assert "UPDATE transactions" in complete_sql
    assert "transactions.customer_id =" in complete_sql
    assert "transactions.status =" in complete_sql
    assert "transactions.expires_at >=" in complete_sql


def test_outbox_survives_post_commit_notification_failure_and_recovers_idempotently(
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
    qr = _create_qr(merch, m_csrf, amount="210.00")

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

    # Token security: hashed only, never leaked into audit logs or outbox
    raw_token = ver["confirmation_token"]
    assert len(raw_token) >= 32
    tx_obj = stub.transactions[qr["id"]]
    assert tx_obj.challenge_token_hash
    assert tx_obj.challenge_token_hash != raw_token
    assert len(tx_obj.challenge_token_hash) == 64

    # Simulate notification delivery failure AFTER payment transaction commits
    real_deliver = notification_service._deliver_single_outbox_item

    def failing_delivery(_item):
        raise OperationalError("INSERT notifications", {}, Exception("transient dispatch outage"))

    monkeypatch.setattr(
        notification_service, "_deliver_single_outbox_item", failing_delivery
    )

    pay_res = cust.post(
        "/api/customer/payments/confirm",
        json={"request_id": qr["request_id"], "confirmation_token": raw_token},
        headers={"X-CSRF-Token": c_csrf},
    )
    # Payment completion MUST succeed and stay committed even if delivery failed
    assert pay_res.status_code == 200
    assert stub.transactions[qr["id"]].status == "completed"
    assert len(stub.used_nonces) == 1
    assert len(stub.notification_outbox) == 2
    assert all(o.status == "pending" for o in stub.notification_outbox.values())
    assert len(stub.notifications) == 0

    # Restore delivery -> polling notifications delivers pending outbox once and marks delivered
    monkeypatch.setattr(
        notification_service, "_deliver_single_outbox_item", real_deliver
    )
    c_notifs = cust.get("/api/notifications").get_json()["data"]
    m_notifs = merch.get("/api/notifications").get_json()["data"]
    assert c_notifs["total"] == 1
    assert m_notifs["total"] == 1
    assert all(o.status == "delivered" for o in stub.notification_outbox.values())

    # Subsequent retry on Pay does NOT create duplicate notifications
    retry_res = cust.post(
        "/api/customer/payments/confirm",
        json={"request_id": qr["request_id"], "confirmation_token": raw_token},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert retry_res.status_code == 200
    assert len(stub.notifications) == 2
    assert all(raw_token not in n.message for n in stub.notifications.values())


def test_replay_after_expiry_of_completed_qr_and_concurrent_cancel_and_merchant_race(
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
    c_csrf = _login(
        cust,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    # 1. Completed QR replayed AFTER expires_at must still trigger 409 REPLAY_DETECTED (not 410)
    qr_done = _create_qr(merch, m_csrf, amount="50.00")
    ver_done = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_done["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    ).get_json()["data"]
    assert (
        cust.post(
            "/api/customer/payments/confirm",
            json={
                "request_id": qr_done["request_id"],
                "confirmation_token": ver_done["confirmation_token"],
            },
            headers={"X-CSRF-Token": c_csrf},
        ).status_code
        == 200
    )
    future_past_expiry = datetime.now(timezone.utc) + timedelta(minutes=10)
    with monkeypatch.context() as mp:
        mp.setattr("app.services.qr_service.utc_now", lambda: future_past_expiry)
        replay_expired = cust.post(
            "/api/customer/verify-qr",
            json={"qr_data": qr_done["qr_token"]},
            headers={"X-CSRF-Token": c_csrf},
        )
    assert replay_expired.status_code == 409
    assert replay_expired.get_json()["error"]["code"] == "REPLAY_DETECTED"

    # 2. Simultaneous Cancel vs Cancel allows single terminal transition & single notification set
    qr_cc = _create_qr(merch, m_csrf, amount="70.00")
    tok_cc = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_cc["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    ).get_json()["data"]["confirmation_token"]

    c_client2 = app.test_client()
    c_csrf2 = _login(
        c_client2,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    b1 = threading.Barrier(2)
    cc_codes = []

    t1 = threading.Thread(
        target=lambda: (
            b1.wait(),
            cc_codes.append(
                cust.post(
                    "/api/customer/payments/cancel",
                    json={"request_id": qr_cc["request_id"], "confirmation_token": tok_cc},
                    headers={"X-CSRF-Token": c_csrf},
                ).status_code
            ),
        )
    )
    t2 = threading.Thread(
        target=lambda: (
            b1.wait(),
            cc_codes.append(
                c_client2.post(
                    "/api/customer/payments/cancel",
                    json={"request_id": qr_cc["request_id"], "confirmation_token": tok_cc},
                    headers={"X-CSRF-Token": c_csrf2},
                ).status_code
            ),
        )
    )
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert all(code == 200 for code in cc_codes)
    assert stub.transactions[qr_cc["id"]].status == "cancelled"
    assert (
        len([a for a in stub.audit_logs if a.action == "customer.payment_cancelled" and a.details.get("transaction_id") == qr_cc["id"]])
        == 1
    )
    assert (
        len([n for n in stub.notifications.values() if n.transaction_id == qr_cc["id"]])
        == 2
    )

    # 3. Merchant Cancel racing with Customer Verify settles cleanly into one outcome
    qr_race = _create_qr(merch, m_csrf, amount="95.00")
    b2 = threading.Barrier(2)
    race_res = {}

    def merch_cancel():
        b2.wait()
        race_res["merchant"] = merch.post(
            f"/api/merchant/requests/{qr_race['request_id']}/cancel",
            headers={"X-CSRF-Token": m_csrf},
        ).status_code

    def cust_verify():
        b2.wait()
        race_res["customer"] = cust.post(
            "/api/customer/verify-qr",
            json={"qr_data": qr_race["qr_token"]},
            headers={"X-CSRF-Token": c_csrf},
        ).status_code

    tm = threading.Thread(target=merch_cancel)
    tc = threading.Thread(target=cust_verify)
    tm.start()
    tc.start()
    tm.join()
    tc.join()

    assert sorted(race_res.values()) == [200, 409]
    assert stub.transactions[qr_race["id"]].status in ("cancelled", "verified")
