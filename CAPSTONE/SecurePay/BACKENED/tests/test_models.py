from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models.transaction import Transaction
from app.models.user import User
from app.models.user_session import UserSession
from app.security.auth import hash_session_token
from app.services.user_service import promote_user_to_admin, provision_google_user


def test_user_has_no_password_fields_and_safe_serialization():
    user = User(
        google_sub="sub-123",
        full_name="Test Merchant",
        username="test_merchant",
        email="merchant@securepay.test",
        profile_picture="https://lh3.googleusercontent.com/avatar.png",
        auth_provider="google",
        email_verified=True,
        role="merchant",
    )
    assert not hasattr(user, "password_hash")
    assert not hasattr(user, "set_password")
    serialized = user.to_dict()
    assert serialized["email"] == "merchant@securepay.test"
    assert serialized["role"] == "merchant"
    assert serialized["email_verified"] is True
    assert "google_sub" not in serialized


def test_provision_google_user_creates_merchant_profile_without_password(app_with_stub_db):
    app, stub = app_with_stub_db
    with app.app_context():
        created = provision_google_user(
            full_name="New Merchant",
            email="NewMerchant@SecurePay.Test ",
            role="merchant",
            merchant_name="Campus Store",
            merchant_code="MRC-CAMPUS-01",
        )
        assert created.email == "newmerchant@securepay.test"
        assert created.role == "merchant"
        assert created.google_sub is None
        assert created.auth_provider == "google"
        assert any(m.merchant_code == "MRC-CAMPUS-01" for m in stub.merchants.values())


def test_provision_google_user_rejects_invalid_role(app_with_stub_db):
    app, _ = app_with_stub_db
    with app.app_context():
        with pytest.raises(ValueError, match="Role must be one of"):
            provision_google_user(
                full_name="Bad Role",
                email="badrole@securepay.test",
                role="superadmin",
            )


def test_user_session_stores_hash_only_and_validates_lifecycle():
    raw_token = "opaque-secret-session-token"
    now = datetime.now(timezone.utc)
    sess = UserSession(
        user_id=1,
        session_token_hash=hash_session_token(raw_token),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(hours=1),
    )
    assert sess.session_token_hash != raw_token
    assert len(sess.session_token_hash) == 64
    assert sess.is_valid(now=now) is True

    sess.revoked_at = now
    assert sess.is_valid(now=now) is False


def test_transaction_amount_validation_rejects_invalid_and_negative_values():
    now = datetime.now(timezone.utc)
    tx = Transaction(
        merchant_id=1,
        amount="125.50",
        currency="inr",
        nonce="nonce-abc-123",
        expires_at=now + timedelta(minutes=5),
    )
    assert tx.amount == Decimal("125.50")
    assert tx.currency == "INR"

    for invalid_amount in [0, -10, "-0.01", "not-a-number", None, True]:
        with pytest.raises(ValueError):
            Transaction(
                merchant_id=1,
                amount=invalid_amount,
                currency="INR",
                nonce="nonce-invalid",
                expires_at=now + timedelta(minutes=5),
            )


def test_promote_user_to_admin_preserves_google_sub_other_users_and_writes_audit_log(
    app_with_stub_db,
):
    app, stub = app_with_stub_db
    with app.app_context():
        original_id = stub.users[1].id
        original_sub = stub.users[1].google_sub
        original_customer_role = stub.users[2].role
        original_admin_role = stub.users[3].role

        user, previous_role = promote_user_to_admin(
            "DEVA@securepay.test ",
            reason="team_admin_promotion",
        )

        assert previous_role == "merchant"
        assert user.id == original_id
        assert user.google_sub == original_sub
        assert user.role == "admin"
        # Other team members' roles remain untouched.
        assert stub.users[2].role == original_customer_role
        assert stub.users[3].role == original_admin_role

        audit_entries = [
            a for a in stub.audit_logs if a.action == "user.role_promoted"
        ]
        assert len(audit_entries) == 1
        assert audit_entries[0].user_id == original_id
        assert audit_entries[0].details == {
            "previous_role": "merchant",
            "new_role": "admin",
            "google_sub_preserved": True,
            "reason": "team_admin_promotion",
        }


def test_promote_user_to_admin_rolls_back_on_commit_failure(app_with_stub_db, monkeypatch):
    app, stub = app_with_stub_db
    rollback_called = False

    def fail_commit():
        raise SQLAlchemyError("simulated commit failure")

    def track_rollback():
        nonlocal rollback_called
        rollback_called = True

    with app.app_context():
        monkeypatch.setattr(db.session, "commit", fail_commit)
        monkeypatch.setattr(db.session, "rollback", track_rollback)

        with pytest.raises(SQLAlchemyError):
            promote_user_to_admin("deva@securepay.test")

        assert rollback_called is True


def test_promote_user_to_admin_rejects_missing_inactive_or_existing_admin(
    app_with_stub_db,
):
    app, _ = app_with_stub_db
    with app.app_context():
        with pytest.raises(ValueError, match="No user found"):
            promote_user_to_admin("unknown@securepay.test")

        with pytest.raises(ValueError, match="inactive"):
            promote_user_to_admin("inactive@securepay.test")

        with pytest.raises(ValueError, match="already has role 'admin'"):
            promote_user_to_admin("rakesh@securepay.test")


def test_promote_admin_cli_command_updates_role_and_preserves_identity(
    app_with_stub_db,
):
    app, stub = app_with_stub_db
    runner = app.test_cli_runner()

    result = runner.invoke(
        args=[
            "promote-admin",
            "--email",
            "deva@securepay.test",
            "--reason",
            "approved_project_admin",
            "--yes",
        ]
    )

    assert result.exit_code == 0
    assert "Promoted deva@securepay.test" in result.output
    assert "from 'merchant' to 'admin'" in result.output
    assert stub.users[1].google_sub == "google-sub-merchant-1"
    assert stub.users[1].role == "admin"
    assert stub.users[2].role == "customer"
    assert any(a.action == "user.role_promoted" for a in stub.audit_logs)
