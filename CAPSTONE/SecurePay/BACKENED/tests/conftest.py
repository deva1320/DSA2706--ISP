import threading

import pytest
from authlib.jose import JsonWebKey, JsonWebToken
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.extensions import db
from app.models.audit_log import AuditLog
from app.models.fraud_alert import FraudAlert
from app.models.login_history import LoginHistory
from app.models.merchant import Merchant
from app.models.notification import Notification, NotificationOutbox
from app.models.transaction import Transaction
from app.models.used_nonce import UsedNonce
from app.models.user import User
from app.models.user_session import UserSession
from app.security.auth import roles_required
from app.security.rate_limit import oauth_rate_limiter
from app.services.google_oidc import clear_jwks_cache
from app.utils.responses import success_response


def _matches_criterion(obj, crit) -> bool:
    """Evaluate SQLAlchemy filter expressions against in-memory model objects."""
    clauses = getattr(crit, "clauses", None)
    if clauses is not None:
        op_name = getattr(getattr(crit, "operator", None), "__name__", "")
        if "or" in op_name:
            return any(_matches_criterion(obj, c) for c in clauses)
        return all(_matches_criterion(obj, c) for c in clauses)

    left = getattr(crit, "left", None)
    right = getattr(crit, "right", None)
    col_name = getattr(left, "key", None)
    if not col_name:
        return True

    op_obj = getattr(crit, "operator", None)
    op_name = getattr(op_obj, "__name__", "") or str(getattr(op_obj, "opstring", ""))
    right_type = type(right).__name__
    if right_type == "True_":
        val = True
    elif right_type == "False_":
        val = False
    elif right_type == "Null":
        val = None
    else:
        val = getattr(right, "value", getattr(right, "effective_value", None))
    actual = getattr(obj, col_name, None)

    if op_name in {"is_", "is"}:
        return actual is val
    if op_name in {"is_not", "isnot"}:
        return actual is not val
    if "in_op" in op_name:
        return actual in (val or ())
    if "ilike" in op_name:
        needle = str(val or "").strip("%").lower()
        return needle in str(actual or "").lower()
    if op_name in {"ge", "__ge__"}:
        return actual is not None and actual >= val
    if op_name in {"le", "__le__"}:
        return actual is not None and actual <= val
    return actual == val


class InMemorySessionStub:
    """Thread-safe in-memory SQLAlchemy session substitute without SQLite."""

    def __init__(self, users: list[User] | None = None) -> None:
        self._lock = threading.RLock()
        self.users: dict[int, User] = {}
        self.merchants: dict[int, Merchant] = {}
        self.sessions: dict[int, UserSession] = {}
        self.transactions: dict[int, Transaction] = {}
        self.used_nonces: dict[str, UsedNonce] = {}
        self.used_tx_ids: set[int] = set()
        self.fraud_alerts: dict[int, FraudAlert] = {}
        self.notifications: dict[int, Notification] = {}
        self.notification_dedupe_keys: set[str] = set()
        self.notification_outbox: dict[int, NotificationOutbox] = {}
        self.outbox_dedupe_keys: set[str] = set()
        self._pending_outbox_ids: list[int] = []
        self._pending_nonce_keys: list[tuple[str, int]] = []
        self._pending_tx_ids: list[int] = []
        self._pending_audit_ids: list[int] = []
        self.login_history: list[LoginHistory] = []
        self.audit_logs: list[AuditLog] = []
        self._next_id = 1
        for user in users or []:
            self.seed_user(user)

    def seed_user(self, user: User) -> User:
        if user.id is None:
            user.id = self._next_id
            self._next_id += 1
        else:
            self._next_id = max(self._next_id, user.id + 1)
        if user.login_count is None:
            user.login_count = 0
        self.users[user.id] = user
        return user

    def add(self, obj) -> None:
        with self._lock:
            if isinstance(obj, User):
                self.seed_user(obj)
            elif isinstance(obj, Merchant):
                if obj.id is None:
                    obj.id = self._next_id
                    self._next_id += 1
                self.merchants[obj.id] = obj
                owner = self.users.get(obj.user_id)
                if owner is not None:
                    owner.merchant_profile = obj
            elif isinstance(obj, UserSession):
                if obj.id is None:
                    obj.id = self._next_id
                    self._next_id += 1
                self.sessions[obj.id] = obj
            elif isinstance(obj, Transaction):
                if obj.id is None:
                    obj.id = self._next_id
                    self._next_id += 1
                self.transactions[obj.id] = obj
                self._pending_tx_ids.append(obj.id)
            elif isinstance(obj, UsedNonce):
                if obj.nonce in self.used_nonces or obj.transaction_id in self.used_tx_ids:
                    raise IntegrityError(
                        "INSERT INTO used_nonces",
                        {},
                        Exception("duplicate key violates unique constraint"),
                    )
                if obj.id is None:
                    obj.id = self._next_id
                    self._next_id += 1
                self.used_nonces[obj.nonce] = obj
                self.used_tx_ids.add(obj.transaction_id)
                self._pending_nonce_keys.append((obj.nonce, obj.transaction_id))
            elif isinstance(obj, FraudAlert):
                if obj.id is None:
                    obj.id = self._next_id
                    self._next_id += 1
                self.fraud_alerts[obj.id] = obj
            elif isinstance(obj, Notification):
                if obj.dedupe_key in self.notification_dedupe_keys:
                    raise IntegrityError(
                        "INSERT INTO notifications",
                        {},
                        Exception("duplicate key violates unique dedupe_key constraint"),
                    )
                if obj.id is None:
                    obj.id = self._next_id
                    self._next_id += 1
                self.notification_dedupe_keys.add(obj.dedupe_key)
                self.notifications[obj.id] = obj
            elif isinstance(obj, NotificationOutbox):
                if obj.dedupe_key in self.outbox_dedupe_keys:
                    raise IntegrityError(
                        "INSERT INTO notification_outbox",
                        {},
                        Exception("duplicate key violates unique dedupe_key constraint"),
                    )
                if obj.id is None:
                    obj.id = self._next_id
                    self._next_id += 1
                self.outbox_dedupe_keys.add(obj.dedupe_key)
                self.notification_outbox[obj.id] = obj
                self._pending_outbox_ids.append(obj.id)
            elif isinstance(obj, LoginHistory):
                if obj.id is None:
                    obj.id = self._next_id
                    self._next_id += 1
                self.login_history.append(obj)
            elif isinstance(obj, AuditLog):
                if obj.id is None:
                    obj.id = self._next_id
                    self._next_id += 1
                self.audit_logs.append(obj)
                self._pending_audit_ids.append(obj.id)

    def flush(self) -> None:
        return None

    def commit(self) -> None:
        self._pending_outbox_ids.clear()
        self._pending_nonce_keys.clear()
        self._pending_tx_ids.clear()
        self._pending_audit_ids.clear()

    def rollback(self) -> None:
        for oid in self._pending_outbox_ids:
            rec = self.notification_outbox.pop(oid, None)
            if rec is not None:
                self.outbox_dedupe_keys.discard(rec.dedupe_key)
        self._pending_outbox_ids.clear()
        for nonce_val, tx_id in self._pending_nonce_keys:
            self.used_nonces.pop(nonce_val, None)
            self.used_tx_ids.discard(tx_id)
        self._pending_nonce_keys.clear()
        for tid in self._pending_tx_ids:
            self.transactions.pop(tid, None)
        self._pending_tx_ids.clear()
        if self._pending_audit_ids:
            pending_set = set(self._pending_audit_ids)
            self.audit_logs = [a for a in self.audit_logs if a.id not in pending_set]
            self._pending_audit_ids.clear()

    def remove(self) -> None:
        return None

    def get(self, model, ident):
        if model is User:
            return self.users.get(ident)
        if model is Merchant:
            return self.merchants.get(ident)
        if model is UserSession:
            return self.sessions.get(ident)
        if model is FraudAlert:
            return self.fraud_alerts.get(ident)
        if model is Notification:
            return self.notifications.get(ident)
        if model is NotificationOutbox:
            return self.notification_outbox.get(ident)
        if model is Transaction:
            return self.transactions.get(ident)
        return None

    def query(self, model):
        with self._lock:
            if model is User:
                pool = list(self.users.values())
            elif model is UserSession:
                pool = list(self.sessions.values())
            elif model is Merchant:
                pool = list(self.merchants.values())
            elif model is Transaction:
                pool = list(self.transactions.values())
            elif model is UsedNonce:
                pool = list(self.used_nonces.values())
            elif model is FraudAlert:
                pool = list(self.fraud_alerts.values())
            elif model is Notification:
                pool = list(self.notifications.values())
            elif model is NotificationOutbox:
                pool = list(self.notification_outbox.values())
            elif model is AuditLog:
                pool = list(self.audit_logs)
            elif model is LoginHistory:
                pool = list(self.login_history)
            else:
                pool = []

        class _Query:
            def __init__(self, items):
                self._items = items

            def options(self, *_args):
                return self

            def filter(self, *criteria):
                filtered = [
                    item
                    for item in self._items
                    if all(_matches_criterion(item, c) for c in criteria)
                ]
                return _Query(filtered)

            def order_by(self, *_args):
                ordered = sorted(
                    self._items,
                    key=lambda x: getattr(x, "id", 0) or 0,
                    reverse=True,
                )
                return _Query(ordered)

            def offset(self, n: int):
                return _Query(self._items[n:])

            def limit(self, n: int):
                return _Query(self._items[:n])

            def count(self) -> int:
                return len(self._items)

            def first(self):
                return self._items[0] if self._items else None

            def all(self):
                return list(self._items)

        return _Query(pool)


@pytest.fixture()
def rsa_keypair():
    """Generate a fresh RSA keypair and public JWKS payload for OIDC JWT tests."""
    private_key = JsonWebKey.generate_key("RSA", 2048, is_private=True)
    pub_jwk = private_key.as_dict(is_private=False)
    pub_jwk["kid"] = "test-google-key-1"
    pub_jwk["use"] = "sig"
    pub_jwk["alg"] = "RS256"
    return private_key, {"keys": [pub_jwk]}


def sign_test_id_token(private_key, claims: dict, kid: str = "test-google-key-1") -> str:
    jwt = JsonWebToken(["RS256"])
    header = {"alg": "RS256", "kid": kid}
    return jwt.encode(header, claims, private_key).decode("utf-8")


@pytest.fixture()
def app_with_stub_db(monkeypatch):
    """Create a Flask test app with Google-only auth, ephemeral P-256 test keys, and stub DB."""
    clear_jwks_cache()
    oauth_rate_limiter.reset()
    app = create_app("testing")

    test_ec_key = ec.generate_private_key(ec.SECP256R1())
    app.config["QR_KEY_REGISTRY"] = {
        "ready": True,
        "key_id": "test-p256-v1",
        "private_key": test_ec_key,
        "public_keys": {"test-p256-v1": test_ec_key.public_key()},
        "error": None,
    }

    @app.get("/api/test/admin-only")
    @roles_required("admin")
    def _admin_only():
        return success_response(data={"scope": "admin"})

    @app.get("/api/test/merchant-or-admin")
    @roles_required("merchant", "admin")
    def _merchant_or_admin():
        return success_response(data={"scope": "merchant_or_admin"})

    merchant_user = User(
        id=1,
        google_sub="google-sub-merchant-1",
        full_name="Voluvoju Deva Chary",
        username="voluvoju_deva_chary",
        email="deva@securepay.test",
        auth_provider="google",
        email_verified=True,
        role="merchant",
        is_active=True,
        login_count=1,
    )
    merchant_profile = Merchant(
        id=10,
        user_id=1,
        merchant_name="Deva Store",
        merchant_code="MRC-DEVA-001",
    )
    merchant_profile.user = merchant_user
    merchant_user.merchant_profile = merchant_profile

    customer_user = User(
        id=2,
        google_sub="google-sub-customer-2",
        full_name="Kamasani Lokesh Reddy",
        username="kamasani_lokesh",
        email="lokesh@securepay.test",
        auth_provider="google",
        email_verified=True,
        role="customer",
        is_active=True,
        login_count=1,
    )

    admin_user = User(
        id=3,
        google_sub="google-sub-admin-3",
        full_name="Kathi Rakesh",
        username="kathi_rakesh",
        email="rakesh@securepay.test",
        auth_provider="google",
        email_verified=True,
        role="admin",
        is_active=True,
        login_count=1,
    )

    inactive_user = User(
        id=4,
        google_sub="google-sub-inactive-4",
        full_name="Disabled User",
        username="disabled_user",
        email="inactive@securepay.test",
        auth_provider="google",
        email_verified=True,
        role="customer",
        is_active=False,
        login_count=1,
    )

    pre_provisioned_user = User(
        id=5,
        google_sub=None,
        full_name="Preprovisioned Customer",
        email="pending@securepay.test",
        auth_provider="google",
        email_verified=False,
        role="customer",
        is_active=True,
        login_count=0,
    )

    second_merchant_user = User(
        id=6,
        google_sub="google-sub-merchant-6",
        full_name="Second Merchant",
        username="second_merchant",
        email="merchant2@securepay.test",
        auth_provider="google",
        email_verified=True,
        role="merchant",
        is_active=True,
        login_count=1,
    )
    second_merchant_profile = Merchant(
        id=11,
        user_id=6,
        merchant_name="Second Store",
        merchant_code="MRC-SECOND-002",
    )
    second_merchant_profile.user = second_merchant_user
    second_merchant_user.merchant_profile = second_merchant_profile

    stub = InMemorySessionStub(
        [
            merchant_user,
            customer_user,
            admin_user,
            inactive_user,
            pre_provisioned_user,
            second_merchant_user,
        ]
    )
    stub.merchants[10] = merchant_profile
    stub.merchants[11] = second_merchant_profile

    with app.app_context():
        monkeypatch.setattr(db, "session", stub)
        yield app, stub


@pytest.fixture()
def client(app_with_stub_db):
    app, _ = app_with_stub_db
    return app.test_client()
