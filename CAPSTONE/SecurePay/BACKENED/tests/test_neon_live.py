import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.extensions import db
from app.models.merchant import Merchant
from app.models.notification import NotificationOutbox
from app.models.transaction import Transaction
from app.models.used_nonce import UsedNonce
from app.models.user import User
from app.services.admin_service import get_admin_overview_stats

LIVE_NEON_URL = os.environ.get("TEST_DATABASE_URL", "").strip()


@pytest.mark.neon
@pytest.mark.skipif(
    not LIVE_NEON_URL,
    reason="Requires live Neon PostgreSQL TEST_DATABASE_URL environment variable.",
)
def test_live_neon_health_and_nonce_uniqueness():
    """Verify live Neon connectivity and PostgreSQL unique constraint on used_nonces."""
    app = create_app("testing")
    suffix = uuid4().hex[:10]

    with app.app_context():
        db.session.execute(text("SELECT 1"))

        client = app.test_client()
        health_res = client.get("/api/health")
        assert health_res.status_code == 200

        # Verify Admin overview aggregate query matches direct table counts on live Neon
        overview = get_admin_overview_stats()
        assert overview["users"]["total"] == db.session.execute(text("SELECT count(*) FROM users")).scalar()
        assert overview["users"]["active"] == db.session.execute(text("SELECT count(*) FROM users WHERE is_active = true")).scalar()
        assert overview["users"]["admins"] == db.session.execute(text("SELECT count(*) FROM users WHERE role = 'admin'")).scalar()
        assert overview["users"]["merchants"] == db.session.execute(text("SELECT count(*) FROM users WHERE role = 'merchant'")).scalar()
        assert overview["users"]["customers"] == db.session.execute(text("SELECT count(*) FROM users WHERE role = 'customer'")).scalar()
        assert overview["merchants_count"] == db.session.execute(text("SELECT count(*) FROM merchants")).scalar()
        assert overview["transactions_count"] == db.session.execute(text("SELECT count(*) FROM transactions")).scalar()
        assert overview["open_fraud_alerts_count"] == db.session.execute(text("SELECT count(*) FROM fraud_alerts WHERE status = 'open'")).scalar()
        assert overview["audit_logs_count"] == db.session.execute(text("SELECT count(*) FROM audit_logs")).scalar()

        user = User(
            google_sub=f"neon-sub-{suffix}",
            full_name="Neon Integration Merchant",
            email=f"neon-{suffix}@securepay.test",
            auth_provider="google",
            email_verified=True,
            role="merchant",
        )
        db.session.add(user)
        db.session.flush()

        merchant = Merchant(
            user_id=user.id,
            merchant_name="Neon Test Store",
            merchant_code=f"MRC-NEON-{suffix}",
        )
        db.session.add(merchant)
        db.session.flush()

        tx1 = Transaction(
            merchant_id=merchant.id,
            amount="49.99",
            currency="INR",
            nonce=f"nonce-{suffix}-1",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        tx2 = Transaction(
            merchant_id=merchant.id,
            amount="49.99",
            currency="INR",
            nonce=f"nonce-{suffix}-2",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        db.session.add_all([tx1, tx2])
        db.session.flush()

        shared_nonce = f"used-nonce-{suffix}"
        db.session.add(UsedNonce(nonce=shared_nonce, transaction_id=tx1.id))
        db.session.flush()

        db.session.add(UsedNonce(nonce=shared_nonce, transaction_id=tx2.id))
        with pytest.raises(IntegrityError):
            db.session.flush()

        db.session.rollback()


@pytest.mark.neon
@pytest.mark.skipif(
    not LIVE_NEON_URL,
    reason="Requires live Neon PostgreSQL TEST_DATABASE_URL environment variable with migration 0004 applied.",
)
def test_live_postgres_two_step_concurrency_and_outbox():
    """Verify real PostgreSQL conditional updates, row locking, and outbox isolation."""
    import threading
    from sqlalchemy import update
    from sqlalchemy.orm import Session

    app = create_app("testing")
    suffix = uuid4().hex[:10]

    with app.app_context():
        merch_user = User(
            google_sub=f"pg-merch-{suffix}",
            full_name="PG Concurrency Merchant",
            email=f"pg-merch-{suffix}@securepay.test",
            auth_provider="google",
            email_verified=True,
            role="merchant",
        )
        cust_user = User(
            google_sub=f"pg-cust-{suffix}",
            full_name="PG Concurrency Customer",
            email=f"pg-cust-{suffix}@securepay.test",
            auth_provider="google",
            email_verified=True,
            role="customer",
        )
        db.session.add_all([merch_user, cust_user])
        db.session.flush()

        merchant = Merchant(
            user_id=merch_user.id,
            merchant_name="PG Concurrency Store",
            merchant_code=f"MRC-PG-{suffix}",
        )
        db.session.add(merchant)
        db.session.flush()

        tx = Transaction(
            request_id=f"req-pg-{suffix}",
            merchant_id=merchant.id,
            customer_id=cust_user.id,
            amount="100.00",
            currency="INR",
            nonce=f"nonce-pg-{suffix}",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            status="verified",
        )
        db.session.add(tx)
        db.session.flush()

        # Capture immutable primitive scalars before commit/expiry so worker threads
        # never touch ORM instances bound to the setup session.
        tx_id = int(tx.id)
        tx_nonce = str(tx.nonce)
        merch_id = int(merchant.id)
        merch_user_id = int(merch_user.id)
        cust_id = int(cust_user.id)

        db.session.commit()
        db.session.remove()

        barrier = threading.Barrier(2)
        results_lock = threading.Lock()
        outcomes: list[tuple[str, str]] = []
        unexpected_errors: list[tuple[str, str]] = []

        def compete(
            target_status: str,
            target_tx_id: int,
            target_cust_id: int,
            target_merch_user_id: int,
            target_nonce: str,
        ) -> None:
            with app.app_context():
                worker_session = Session(db.engine)
                try:
                    barrier.wait(timeout=10)
                    res = worker_session.execute(
                        update(Transaction)
                        .where(
                            Transaction.id == target_tx_id,
                            Transaction.status == "verified",
                            Transaction.customer_id == target_cust_id,
                        )
                        .values(status=target_status)
                    )
                    if int(res.rowcount or 0) != 1:
                        worker_session.rollback()
                        with results_lock:
                            outcomes.append(("conflict", target_status))
                        return

                    worker_session.add(
                        UsedNonce(nonce=target_nonce, transaction_id=target_tx_id)
                    )
                    worker_session.add(
                        NotificationOutbox(
                            recipient_user_id=target_merch_user_id,
                            recipient_role="merchant",
                            event_type=(
                                "payment_received_merchant"
                                if target_status == "completed"
                                else "payment_cancelled_merchant"
                            ),
                            title=f"Concurrent {target_status}",
                            message=f"Outbox isolation check for {target_status}.",
                            transaction_id=target_tx_id,
                            dedupe_key=f"pg-concurrency:{target_tx_id}:{target_merch_user_id}",
                            status="pending",
                            attempts=0,
                        )
                    )
                    worker_session.commit()
                    with results_lock:
                        outcomes.append(("won", target_status))
                except IntegrityError:
                    worker_session.rollback()
                    with results_lock:
                        outcomes.append(("conflict", target_status))
                except Exception as exc:
                    try:
                        worker_session.rollback()
                    except Exception:
                        pass
                    with results_lock:
                        unexpected_errors.append(
                            (target_status, f"{type(exc).__name__}: {exc}")
                        )
                finally:
                    worker_session.close()

        try:
            t1 = threading.Thread(
                target=compete,
                args=("completed", tx_id, cust_id, merch_user_id, tx_nonce),
            )
            t2 = threading.Thread(
                target=compete,
                args=("cancelled", tx_id, cust_id, merch_user_id, tx_nonce),
            )
            t1.start()
            t2.start()
            t1.join(timeout=15)
            t2.join(timeout=15)

            assert not t1.is_alive() and not t2.is_alive(), "Worker thread hung."
            assert not unexpected_errors, f"Unexpected worker error(s): {unexpected_errors}"
            assert sorted(o[0] for o in outcomes) == ["conflict", "won"]

            winning_status = next(status for kind, status in outcomes if kind == "won")

            with Session(db.engine) as verify_session:
                final_tx = verify_session.get(Transaction, tx_id)
                assert final_tx is not None
                assert final_tx.status in {"completed", "cancelled"}
                assert final_tx.status == winning_status

                nonce_rows = (
                    verify_session.query(UsedNonce)
                    .filter(UsedNonce.transaction_id == tx_id)
                    .all()
                )
                assert len(nonce_rows) == 1
                assert nonce_rows[0].nonce == tx_nonce

                outbox_rows = (
                    verify_session.query(NotificationOutbox)
                    .filter(NotificationOutbox.transaction_id == tx_id)
                    .all()
                )
                assert len(outbox_rows) == 1
                expected_event = (
                    "payment_received_merchant"
                    if winning_status == "completed"
                    else "payment_cancelled_merchant"
                )
                assert outbox_rows[0].event_type == expected_event

                # Verify dedupe uniqueness rejects duplicate outbox staging without rolling back winner
                verify_session.add(
                    NotificationOutbox(
                        recipient_user_id=merch_user_id,
                        recipient_role="merchant",
                        event_type=expected_event,
                        title="Duplicate outbox attempt",
                        message="Should violate unique dedupe_key constraint.",
                        transaction_id=tx_id,
                        dedupe_key=f"pg-concurrency:{tx_id}:{merch_user_id}",
                        status="pending",
                        attempts=0,
                    )
                )
                with pytest.raises(IntegrityError):
                    verify_session.flush()
                verify_session.rollback()
        finally:
            with Session(db.engine) as cleanup_session:
                cleanup_session.query(NotificationOutbox).filter(
                    NotificationOutbox.transaction_id == tx_id
                ).delete()
                cleanup_session.query(UsedNonce).filter(
                    UsedNonce.transaction_id == tx_id
                ).delete()
                cleanup_session.query(Transaction).filter(
                    Transaction.id == tx_id
                ).delete()
                cleanup_session.query(Merchant).filter(
                    Merchant.id == merch_id
                ).delete()
                cleanup_session.query(User).filter(
                    User.id.in_([merch_user_id, cust_id])
                ).delete()
                cleanup_session.commit()
