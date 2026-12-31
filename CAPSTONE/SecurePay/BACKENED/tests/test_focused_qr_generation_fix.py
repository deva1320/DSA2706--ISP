import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.extensions import db
from app.models.audit_log import AuditLog
from app.models.merchant import Merchant
from app.models.transaction import Transaction
from app.models.user import User
from app.services.qr_crypto_service import parse_and_verify_qr_token
from app.services.schema_readiness import STAGE3_REVISION, STAGE4_TX_COLUMNS
from tests.conftest import sign_test_id_token


class _UndefinedColumnOrig(Exception):
    pgcode = "42703"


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


def _make_fake_pg_engine(executed_sql_log: list[str], *, fail_orm_stage4_columns: bool = False):
    class FakeCursor:
        rowcount = 1
        lastrowid = 1
        arraysize = 1

        def __init__(self):
            self._val = 1
            self._fetched = False
            self.description = [("id", 23, None, None, None, None, None)]

        def execute(self, stmt, params=None):
            self._fetched = False
            s = str(stmt)
            s_lower = s.lower()
            if "version()" in s_lower:
                self._val = "PostgreSQL 16.0"
                self.description = [("version", 25, None, None, None, None, None)]
            elif "current_schema" in s_lower:
                self._val = "public"
                self.description = [("current_schema", 25, None, None, None, None, None)]
            elif "standard_conforming_strings" in s_lower:
                self._val = "on"
                self.description = [("standard_conforming_strings", 25, None, None, None, None, None)]
            elif "show " in s_lower:
                self._val = "read committed"
                self.description = [("transaction_isolation", 25, None, None, None, None, None)]
            else:
                executed_sql_log.append(s)
                if fail_orm_stage4_columns and "insert into transactions" in s_lower:
                    for col in STAGE4_TX_COLUMNS:
                        if col in s_lower:
                            raise ProgrammingError(
                                s,
                                params,
                                _UndefinedColumnOrig(
                                    f'column "{col}" of relation "transactions" does not exist'
                                ),
                            )
                self._val = 42
                self.description = [("id", 23, None, None, None, None, None)]

        def executemany(self, stmt, params=None):
            pass

        def fetchone(self):
            if self._fetched:
                return None
            self._fetched = True
            return (self._val,)

        def fetchall(self):
            if self._fetched:
                return []
            self._fetched = True
            return [(self._val,)]

        def fetchmany(self, n=1):
            if self._fetched:
                return []
            self._fetched = True
            return [(self._val,)]

        def close(self):
            pass

    class FakeConn:
        autocommit = False
        isolation_level = None
        info = SimpleNamespace(
            server_version=160000,
            transaction_status=0,
            parameter_status=lambda _k: "UTF8",
        )

        def cursor(self, *a, **kw):
            return FakeCursor()

        def add_notice_handler(self, _fn):
            pass

        def adapters(self):
            pass

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    engine = create_engine("postgresql+psycopg://u:p@localhost/db", creator=lambda: FakeConn())
    engine.dialect._type_info_fetch = lambda *a, **kw: None
    return engine


def test_0003_qr_creation_avoids_stage4_columns_that_fail_orm_flush(
    app_with_stub_db, rsa_keypair, monkeypatch
):
    """Reproduces SQLSTATE 42703 UndefinedColumn from ORM flush vs fixed 0003 Core INSERT."""
    app, stub = app_with_stub_db
    app.config["SIMULATED_SCHEMA_REVISION"] = STAGE3_REVISION

    priv = ec.generate_private_key(ec.SECP256R1())
    app.config["QR_KEY_REGISTRY"] = {
        "ready": True,
        "key_id": "sp-ecdsa-p256-v1",
        "private_key": priv,
        "public_keys": {"sp-ecdsa-p256-v1": priv.public_key()},
        "error": None,
    }

    sql_log: list[str] = []
    engine = _make_fake_pg_engine(sql_log, fail_orm_stage4_columns=True)

    with app.app_context():
        merch_user = stub.query(User).filter(User.role == "merchant").first()
        merch_profile = stub.query(Merchant).filter(Merchant.user_id == merch_user.id).first()

        # Verify SQLAlchemy Core INSERT path at 0003 emits ZERO Stage 4 columns
        with Session(engine) as pg_sess, monkeypatch.context() as mp:
            mp.setattr("app.services.qr_service.db.session", pg_sess)
            from app.services.qr_service import create_signed_qr_request

            out = create_signed_qr_request(
                merchant_user=merch_user,
                raw_amount="1111",
                currency="INR",
                expiry_minutes=5,
                description="Focused Fix INR 1111",
                ip_address="127.0.0.1",
            )
            assert out["id"] == 42
            assert out["amount"] == "1111.00"
            assert out["currency"] == "INR"
            assert out["status"] == "pending"

            # Verify signed token is valid ECDSA P-256
            payload, _sig = parse_and_verify_qr_token(
                out["qr_token"],
                public_keys={"sp-ecdsa-p256-v1": priv.public_key()},
                supported_currencies=("INR",),
                max_amount_minor=10_000_000,
            )
            assert payload["amt"] == 111100
            assert payload["mid"] == merch_profile.merchant_code

        tx_inserts = [q for q in sql_log if "insert into transactions" in q.lower()]
        audit_inserts = [q for q in sql_log if "insert into audit_logs" in q.lower()]
        assert len(tx_inserts) == 1
        assert len(audit_inserts) == 1
        for col in STAGE4_TX_COLUMNS:
            assert col not in tx_inserts[0].lower()


def test_qr_creation_validation_rollback_atomicity_and_role_guards_at_0003(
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
    app.config["SIMULATED_SCHEMA_REVISION"] = STAGE3_REVISION

    # 1. Invalid inputs rejected with 400
    for bad_body in (
        {"amount": "0", "currency": "INR", "expiry_minutes": 5},
        {"amount": "-10", "currency": "INR", "expiry_minutes": 5},
        {"amount": "100000.01", "currency": "INR", "expiry_minutes": 5},
        {"amount": "10.123", "currency": "INR", "expiry_minutes": 5},
        {"amount": "1111", "currency": "USD", "expiry_minutes": 5},
        {"amount": "1111", "currency": "INR", "expiry_minutes": 31},
        {"amount": "1111", "currency": "INR", "expiry_minutes": 5, "description": "x" * 141},
    ):
        r = merch.post(
            "/api/merchant/qr-requests",
            json=bad_body,
            headers={"X-CSRF-Token": m_csrf},
        )
        assert r.status_code == 400

    # 2. Customer forbidden from merchant QR creation (403)
    forbidden = cust.post(
        "/api/merchant/qr-requests",
        json={"amount": "1111", "currency": "INR", "expiry_minutes": 5},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert forbidden.status_code == 403

    # 3. Valid INR 1111 creation succeeds and writes Transaction + AuditLog atomically
    tx_before = len(stub.transactions)
    aud_before = len(stub.audit_logs)
    ok = merch.post(
        "/api/merchant/qr-requests",
        json={"amount": "1111", "currency": "INR", "expiry_minutes": 5},
        headers={"X-CSRF-Token": m_csrf},
    )
    assert ok.status_code == 201
    assert ok.get_json()["data"]["amount"] == "1111.00"
    assert len(stub.transactions) == tx_before + 1
    assert len(stub.audit_logs) == aud_before + 1
    assert stub.audit_logs[-1].action == "merchant.qr_created"

    # 4. IntegrityError during flush/commit rolls back and returns 409 DUPLICATE_REQUEST
    tx_count_stable = len(stub.transactions)
    aud_count_stable = len(stub.audit_logs)
    with monkeypatch.context() as mp:
        mp.setattr(
            db.session,
            "commit",
            lambda: (_ for _ in ()).throw(
                IntegrityError("INSERT", {}, Exception("duplicate key value violates unique constraint"))
            ),
        )
        conflict = merch.post(
            "/api/merchant/qr-requests",
            json={"amount": "1111", "currency": "INR", "expiry_minutes": 5},
            headers={"X-CSRF-Token": m_csrf},
        )
        assert conflict.status_code == 409
        assert conflict.get_json()["error"]["code"] == "DUPLICATE_REQUEST"
    assert len(stub.transactions) == tx_count_stable
    assert len(stub.audit_logs) == aud_count_stable

    # 5. Transient OperationalError returns 503 DATABASE_UNAVAILABLE after rollback
    with monkeypatch.context() as mp:
        mp.setattr(
            db.session,
            "commit",
            lambda: (_ for _ in ()).throw(
                OperationalError("COMMIT", {}, TimeoutError("db timeout"))
            ),
        )
        outage = merch.post(
            "/api/merchant/qr-requests",
            json={"amount": "1111", "currency": "INR", "expiry_minutes": 5},
            headers={"X-CSRF-Token": m_csrf},
        )
        assert outage.status_code == 503
        assert outage.get_json()["error"]["code"] == "DATABASE_UNAVAILABLE"

    # 6. Stage 4 verify-qr remains safely gated at 0003
    gated = cust.post(
        "/api/customer/verify-qr",
        json={"qr_data": ok.get_json()["data"]["qr_token"]},
        headers={"X-CSRF-Token": c_csrf},
    )
    assert gated.status_code == 503
    assert gated.get_json()["error"]["code"] == "STAGE4_MIGRATION_REQUIRED"
