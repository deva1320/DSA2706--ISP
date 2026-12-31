import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.services.qr_crypto_service import (
    QRVerificationError,
    evaluate_qr_key_readiness,
    parse_and_verify_qr_token,
    sign_qr_payload,
)
from config import resolve_qr_signing_keys
from tests.conftest import sign_test_id_token


def _export_private_pem(private_key) -> str:
    return private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")


def _export_public_pem(public_key) -> str:
    return public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")


def _login_oidc_user(client, app, monkeypatch, rsa_keypair, *, sub, email, name):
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


def test_valid_p256_key_file_loads_derives_matching_public_key_and_supports_legacy_kid(
    tmp_path,
):
    active_key = ec.generate_private_key(ec.SECP256R1())
    legacy_key = ec.generate_private_key(ec.SECP256R1())
    key_file = tmp_path / "temp_qr_private.pem"
    key_file.write_text(_export_private_pem(active_key), encoding="utf-8")

    registry = resolve_qr_signing_keys(
        key_id="sp-ecdsa-p256-v2",
        private_pem_env="",
        key_path_env=str(key_file),
        legacy_public_keys_json=json.dumps(
            {"sp-ecdsa-p256-v1": _export_public_pem(legacy_key.public_key())}
        ),
        require_configured=True,
    )

    readiness = evaluate_qr_key_readiness(registry)
    assert readiness == {
        "signing_available": True,
        "verification_available": True,
        "active_key_id": "sp-ecdsa-p256-v2",
        "algorithm": "ECDSA-SHA256",
        "curve": "secp256r1",
        "status": "ready",
        "reason": None,
    }
    assert (
        registry["public_keys"]["sp-ecdsa-p256-v2"].public_numbers()
        == active_key.public_key().public_numbers()
    )

    # Current and legacy key IDs both verify, unknown kid is rejected, modified payload fails
    active_payload = {
        "ver": 1,
        "rid": "req-active-1",
        "mid": "MRC-TEST-01",
        "amt": 1500,
        "cur": "INR",
        "iat": 1700000000,
        "exp": 1700000300,
        "non": "nonce-active-123456",
        "kid": "sp-ecdsa-p256-v2",
        "desc": "Active key order",
    }
    active_token, _ = sign_qr_payload(active_payload, active_key)
    parsed_active, _ = parse_and_verify_qr_token(
        active_token,
        public_keys=registry["public_keys"],
        supported_currencies=("INR",),
    )
    assert parsed_active == active_payload

    legacy_payload = {**active_payload, "rid": "req-legacy-1", "kid": "sp-ecdsa-p256-v1"}
    legacy_token, _ = sign_qr_payload(legacy_payload, legacy_key)
    parsed_legacy, _ = parse_and_verify_qr_token(
        legacy_token,
        public_keys=registry["public_keys"],
        supported_currencies=("INR",),
    )
    assert parsed_legacy == legacy_payload

    unknown_kid_payload = {**active_payload, "kid": "sp-unknown-v99"}
    unknown_token, _ = sign_qr_payload(unknown_kid_payload, active_key)
    with pytest.raises(QRVerificationError, match="Unknown QR signing key identifier"):
        parse_and_verify_qr_token(
            unknown_token,
            public_keys=registry["public_keys"],
            supported_currencies=("INR",),
        )

    tampered = json.loads(active_token)
    tampered["p"]["amt"] = 1
    with pytest.raises(QRVerificationError, match="signature verification failed"):
        parse_and_verify_qr_token(
            json.dumps(tampered),
            public_keys=registry["public_keys"],
            supported_currencies=("INR",),
        )


def test_missing_invalid_and_mismatched_keys_report_unavailable_safely(tmp_path):
    missing_path = tmp_path / "does_not_exist.pem"
    missing_registry = resolve_qr_signing_keys(
        key_id="sp-ecdsa-p256-v1",
        private_pem_env="",
        key_path_env=str(missing_path),
        require_configured=False,
    )
    missing_readiness = evaluate_qr_key_readiness(missing_registry)
    assert missing_readiness["signing_available"] is False
    assert missing_readiness["verification_available"] is False
    assert missing_readiness["status"] == "unavailable"
    assert missing_readiness["reason"]
    assert "does_not_exist" not in missing_readiness["reason"]
    assert str(tmp_path) not in missing_readiness["reason"]

    # Wrong curve / invalid PEM reports signing unavailable cleanly in non-strict mode
    wrong_curve_key = ec.generate_private_key(ec.SECP384R1())
    invalid_registry = resolve_qr_signing_keys(
        key_id="sp-ecdsa-p256-v1",
        private_pem_env=_export_private_pem(wrong_curve_key),
        key_path_env="",
        require_configured=False,
    )
    invalid_readiness = evaluate_qr_key_readiness(invalid_registry)
    assert invalid_readiness["signing_available"] is False
    assert invalid_readiness["verification_available"] is False
    assert invalid_readiness["status"] == "unavailable"
    assert "BEGIN" not in (invalid_readiness["reason"] or "")

    # Mismatched private and public keys for active_key_id are rejected
    priv_a = ec.generate_private_key(ec.SECP256R1())
    priv_b = ec.generate_private_key(ec.SECP256R1())
    mismatch_readiness = evaluate_qr_key_readiness(
        {
            "ready": True,
            "key_id": "sp-ecdsa-p256-v1",
            "private_key": priv_a,
            "public_keys": {"sp-ecdsa-p256-v1": priv_b.public_key()},
            "error": None,
        }
    )
    assert mismatch_readiness["signing_available"] is False
    assert mismatch_readiness["verification_available"] is False
    assert mismatch_readiness["status"] == "unavailable"
    assert "do not match" in mismatch_readiness["reason"]


def test_merchant_and_customer_dashboards_share_authoritative_readiness_without_leaking_secrets(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    app, _stub = app_with_stub_db
    merch_client = app.test_client()
    cust_client = app.test_client()

    _login_oidc_user(
        merch_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-merchant-1",
        email="deva@securepay.test",
        name="Voluvoju Deva Chary",
    )
    _login_oidc_user(
        cust_client,
        app,
        monkeypatch,
        rsa_keypair,
        sub="google-sub-customer-2",
        email="lokesh@securepay.test",
        name="Kamasani Lokesh Reddy",
    )

    m_dash = merch_client.get("/api/merchant/dashboard")
    c_dash = cust_client.get("/api/customer/dashboard")
    assert m_dash.status_code == 200
    assert c_dash.status_code == 200

    m_data = m_dash.get_json()["data"]
    c_data = c_dash.get_json()["data"]

    assert m_data["qr_generation_enabled"] is True
    assert c_data["qr_verification_enabled"] is True
    assert m_data["qr_readiness"] == c_data["qr_readiness"]
    assert m_data["qr_readiness"]["status"] == "ready"
    assert m_data["qr_readiness"]["active_key_id"] == "test-p256-v1"

    for payload_text in (json.dumps(m_data), json.dumps(c_data)):
        assert "BEGIN PRIVATE KEY" not in payload_text
        assert "qr_private_key" not in payload_text
        assert "QR_SIGNING_KEY_PATH" not in payload_text
        assert "DATABASE_URL" not in payload_text

    # When keys become unavailable, both dashboards stay synchronized even though active_key_id exists
    app.config["QR_KEY_REGISTRY"] = {
        "ready": False,
        "key_id": "sp-ecdsa-p256-v1",
        "private_key": None,
        "public_keys": {},
        "error": "Failed loading C:\\secret\\keys\\qr_private_key.pem",
    }

    m_dash_down = merch_client.get("/api/merchant/dashboard").get_json()["data"]
    c_dash_down = cust_client.get("/api/customer/dashboard").get_json()["data"]
    assert m_dash_down["qr_generation_enabled"] is False
    assert c_dash_down["qr_verification_enabled"] is False
    assert m_dash_down["qr_readiness"] == c_dash_down["qr_readiness"]
    assert m_dash_down["qr_readiness"]["status"] == "unavailable"
    assert "qr_private_key.pem" not in (m_dash_down["qr_readiness"]["reason"] or "")
    assert "\\" not in (m_dash_down["qr_readiness"]["reason"] or "")

