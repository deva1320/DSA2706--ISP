import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from sqlalchemy.exc import OperationalError

from app.extensions import db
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


def test_merchant_can_update_business_name_with_audit_and_qr_reflection(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch_client = app.test_client()
    cust_client = app.test_client()
    admin_client = app.test_client()

    m_csrf = _login_user(
        merch_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )

    # Update business name with extra spaces -> normalized + audited
    res = merch_client.patch(
        "/api/merchant/profile",
        json={"merchant_name": "  Campus   Print & Cafe  "},
        headers={"X-CSRF-Token": m_csrf},
    )
    assert res.status_code == 200
    body = res.get_json()["data"]
    assert body["changed"] is True
    assert body["previous_merchant_name"] == "Deva Store"
    assert body["merchant"]["merchant_name"] == "Campus Print & Cafe"
    assert body["merchant"]["merchant_code"] == "MRC-DEVA-001"
    assert stub.merchants[10].merchant_name == "Campus Print & Cafe"

    profile_audits = [
        a for a in stub.audit_logs if a.action == "merchant.profile_updated"
    ]
    assert len(profile_audits) == 1
    assert profile_audits[0].details == {
        "merchant_id": 10,
        "merchant_code": "MRC-DEVA-001",
        "changed_fields": ["merchant_name"],
        "previous_merchant_name": "Deva Store",
        "new_merchant_name": "Campus Print & Cafe",
    }

    # Identical name update is idempotent without extra audit rows
    noop = merch_client.patch(
        "/api/merchant/profile",
        json={"merchant_name": "Campus Print & Cafe"},
        headers={"X-CSRF-Token": m_csrf},
    )
    assert noop.status_code == 200
    assert noop.get_json()["data"]["changed"] is False
    assert (
        len([a for a in stub.audit_logs if a.action == "merchant.profile_updated"])
        == 1
    )

    # Newly generated QR reflects updated merchant_name and server merchant_code
    qr_res = merch_client.post(
        "/api/merchant/qr-requests",
        json={"amount": "45.00", "currency": "INR", "expiry_minutes": 5},
        headers={"X-CSRF-Token": m_csrf},
    )
    assert qr_res.status_code == 201
    qr_data = qr_res.get_json()["data"]
    assert qr_data["merchant_name"] == "Campus Print & Cafe"
    assert qr_data["merchant_code"] == "MRC-DEVA-001"

    # Customer verification & Admin users reflect updated merchant_name dynamically
    c_csrf = _login_user(
        cust_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    ver_res = cust_client.post(
        "/api/customer/verify-qr",
        json={"qr_data": qr_data["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert ver_res.status_code == 200
    assert ver_res.get_json()["data"]["transaction"]["merchant_name"] == "Campus Print & Cafe"

    _login_user(
        admin_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-admin-3",
        email="rakesh@securepay.test",
        name="Kathi Rakesh",
    )
    admin_merch = admin_client.get("/api/admin/users?role=merchant").get_json()["data"]["items"]
    assert any(
        item.get("merchant", {}).get("merchant_name") == "Campus Print & Cafe"
        for item in admin_merch
    )


def test_merchant_profile_rejects_immutable_fields_cross_tenant_xss_and_unauthorized_roles(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, stub = app_with_stub_db
    merch1 = app.test_client()
    merch2 = app.test_client()
    cust = app.test_client()

    m1_csrf = _login_user(
        merch1,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    _login_user(
        merch2,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-6",
        email="merchant2@securepay.test",
        name="Merchant Two",
    )

    # Cannot change merchant_code or supply another merchant_id
    r_code = merch1.patch(
        "/api/merchant/profile",
        json={"merchant_name": "Valid Name", "merchant_code": "MRC-HACK-999"},
        headers={"X-CSRF-Token": m1_csrf},
    )
    assert r_code.status_code == 400
    assert stub.merchants[10].merchant_code == "MRC-DEVA-001"

    r_other = merch1.patch(
        "/api/merchant/profile",
        json={"merchant_name": "Hijack Name", "merchant_id": 11},
        headers={"X-CSRF-Token": m1_csrf},
    )
    assert r_other.status_code == 400
    assert stub.merchants[11].merchant_name == "Second Store"

    # Rejects blank, too-short, too-long, and angle-bracket XSS names
    for bad_name in ("   ", "A", "X" * 151, "<script>alert(1)</script>"):
        r_bad = merch1.patch(
            "/api/merchant/profile",
            json={"merchant_name": bad_name},
            headers={"X-CSRF-Token": m1_csrf},
        )
        assert r_bad.status_code == 400

    # Customer cannot update merchant profile (403)
    c_csrf = _login_user(
        cust,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )
    assert (
        cust.patch(
            "/api/merchant/profile",
            json={"merchant_name": "Customer Spoof"},
            headers={"X-CSRF-Token": c_csrf},
        ).status_code
        == 403
    )

    # Missing CSRF rejected (403)
    assert (
        merch1.patch(
            "/api/merchant/profile",
            json={"merchant_name": "Missing CSRF Store"},
        ).status_code
        == 403
    )

    # Database error rolls back cleanly
    rollback_called = False
    orig_rollback = db.session.rollback

    def fail_commit():
        raise OperationalError("COMMIT", {}, Exception("db down"))

    def spy_rollback():
        nonlocal rollback_called
        rollback_called = True
        stub.merchants[10].merchant_name = "Deva Store"
        orig_rollback()

    monkeypatch.setattr(db.session, "commit", fail_commit)
    monkeypatch.setattr(db.session, "rollback", spy_rollback)

    r_db = merch1.patch(
        "/api/merchant/profile",
        json={"merchant_name": "Rolled Back Store"},
        headers={"X-CSRF-Token": m1_csrf},
    )
    assert r_db.status_code == 503
    assert rollback_called is True
    assert stub.merchants[10].merchant_name == "Deva Store"
