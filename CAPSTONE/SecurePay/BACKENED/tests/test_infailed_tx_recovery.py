import pytest
from sqlalchemy.exc import IntegrityError, InternalError, OperationalError, ProgrammingError

from app.extensions import db
from app.models import User, UserSession
from app.services.db_resilience import classify_db_exception, run_with_db_retry
from app.services.notification_service import (
    count_unread_notifications,
    list_user_notifications_paginated,
)


class _UndefinedTableOrig(Exception):
    pgcode = "42P01"


class _InFailedSqlTransactionOrig(Exception):
    pgcode = "25P02"


def test_classify_infailed_sql_transaction_is_non_transient_and_not_retried():
    exc = InternalError(
        "SELECT count(notifications.id)",
        {},
        _InFailedSqlTransactionOrig(
            "current transaction is aborted, commands ignored until end of transaction block"
        ),
    )
    diag = classify_db_exception(exc)
    assert diag.category == "database_query_failure"
    assert diag.safe_code == "DB_QUERY_FAILED"
    assert diag.is_transient is False
    assert diag.should_retry is False


def test_run_with_db_retry_does_not_retry_non_transient_sql_errors(monkeypatch):
    calls = {"attempts": 0, "resets": 0}

    monkeypatch.setattr(
        "app.services.db_resilience.reset_db_session_and_pool",
        lambda dispose_pool=False: calls.__setitem__("resets", calls["resets"] + 1),
    )

    for exc_factory in (
        lambda: ProgrammingError("SELECT * FROM missing_tbl", {}, _UndefinedTableOrig("relation missing_tbl does not exist")),
        lambda: IntegrityError("INSERT INTO t", {}, Exception("duplicate key")),
        lambda: InternalError("SELECT 1", {}, _InFailedSqlTransactionOrig("current transaction is aborted")),
    ):
        calls["attempts"] = 0
        calls["resets"] = 0

        def failing_op():
            calls["attempts"] += 1
            raise exc_factory()

        with pytest.raises(type(exc_factory())):
            run_with_db_retry(failing_op, operation="test_non_transient", max_attempts=3)

        assert calls["attempts"] == 1
        assert calls["resets"] == 1


def test_failed_outbox_query_rolls_back_before_unread_count_and_auth_me(
    app_with_stub_db, monkeypatch
):
    """Simulate PostgreSQL pre-0004 missing notification_outbox table (42P01).

    Verifies that flush_notification_outbox rolls back the aborted transaction
    before count_unread_notifications or subsequent queries run, preventing
    PostgreSQL 25P02 InFailedSqlTransaction on /api/auth/me.
    """
    from datetime import timedelta
    from app.models.base import utc_now

    app, stub = app_with_stub_db
    client = app.test_client()
    now = utc_now()
    with app.app_context():
        user = User(
            google_sub="google-sub-infailed-test",
            email="infailed@example.com",
            full_name="InFailed Tester",
            role="customer",
            is_active=True,
        )
        db.session.add(user)
        db.session.flush()
        sess = UserSession(
            user_id=user.id,
            session_token_hash="tok_hash_infailed_123",
            created_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(hours=12),
        )
        db.session.add(sess)
        db.session.commit()
        user_id = user.id

    with client.session_transaction() as flask_sess:
        flask_sess["user_id"] = user_id
        flask_sess["session_token"] = "raw_session_token_unused"
        flask_sess["csrf_token"] = "csrf_infailed_123"

    # Patch session token lookup to match our seeded session
    monkeypatch.setattr(
        "app.security.auth.hash_session_token",
        lambda raw: "tok_hash_infailed_123",
    )

    state = {"aborted": False, "rollbacks": 0}
    orig_rollback = db.session.rollback
    orig_query = db.session.query

    def guarded_rollback():
        state["aborted"] = False
        state["rollbacks"] += 1
        return orig_rollback()

    def outbox_missing_query(*entities, **kwargs):
        if state["aborted"]:
            raise InternalError(
                "SELECT notifications",
                {},
                _InFailedSqlTransactionOrig("current transaction is aborted"),
            )
        first_entity = entities[0] if entities else None
        if getattr(first_entity, "__name__", "") == "NotificationOutbox":
            state["aborted"] = True
            raise ProgrammingError(
                "SELECT * FROM notification_outbox",
                {},
                _UndefinedTableOrig('relation "notification_outbox" does not exist'),
            )
        if getattr(first_entity, "__name__", "") == "Notification":
            state["aborted"] = True
            raise ProgrammingError(
                "SELECT * FROM notifications",
                {},
                _UndefinedTableOrig('relation "notifications" does not exist'),
            )
        return orig_query(*entities, **kwargs)

    def outbox_missing_execute(stmt, *args, **kwargs):
        if state["aborted"]:
            raise InternalError(
                "SELECT count(notifications.id)",
                {},
                _InFailedSqlTransactionOrig("current transaction is aborted"),
            )
        if "notifications" in str(stmt):
            state["aborted"] = True
            raise ProgrammingError(
                str(stmt),
                {},
                _UndefinedTableOrig('relation "notifications" does not exist'),
            )
        return []

    monkeypatch.setattr(db.session, "rollback", guarded_rollback)
    monkeypatch.setattr(db.session, "query", outbox_missing_query)
    monkeypatch.setattr(db.session, "execute", outbox_missing_execute, raising=False)

    resp = client.get("/api/auth/me")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["user"]["email"] == "infailed@example.com"
    assert data["user"]["unread_notifications_count"] == 0
    assert state["aborted"] is False
    assert state["rollbacks"] >= 2

    with app.app_context():
        assert count_unread_notifications(user_id, "customer") == 0
        listing = list_user_notifications_paginated(user_id=user_id, role="customer")
        assert listing["items"] == []
        assert listing["unread_count"] == 0
        assert state["aborted"] is False


def test_auth_me_returns_503_database_unavailable_when_auth_lookup_fails(
    app_with_stub_db, monkeypatch
):
    app, _stub = app_with_stub_db
    client = app.test_client()
    with client.session_transaction() as flask_sess:
        flask_sess["user_id"] = 999
        flask_sess["session_token"] = "some_token"

    monkeypatch.setattr(
        "app.security.auth.db.session.query",
        lambda *a, **kw: (_ for _ in ()).throw(
            OperationalError("SELECT * FROM user_sessions", {}, TimeoutError("db down"))
        ),
    )

    resp = client.get("/api/auth/me")
    assert resp.status_code == 503
    payload = resp.get_json()
    assert payload["error"]["code"] == "DATABASE_UNAVAILABLE"


def test_health_check_rolls_back_aborted_transaction_before_probe(app_with_stub_db, monkeypatch):
    app, _stub = app_with_stub_db
    client = app.test_client()
    events = {"rolled_back": False}
    orig_rollback = db.session.rollback

    def tracking_rollback():
        events["rolled_back"] = True
        return orig_rollback()

    def abort_if_not_rolled_back(stmt, *args, **kwargs):
        if not events["rolled_back"]:
            raise InternalError(
                "SELECT 1",
                {},
                _InFailedSqlTransactionOrig("current transaction is aborted"),
            )
        return 1

    monkeypatch.setattr(db.session, "rollback", tracking_rollback)
    monkeypatch.setattr(db.session, "execute", abort_if_not_rolled_back, raising=False)

    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert events["rolled_back"] is True
    assert resp.get_json()["data"]["database"] == "connected"


def test_teardown_request_rolls_back_and_removes_session_on_exception(
    app_with_stub_db, monkeypatch
):
    app, _stub = app_with_stub_db
    client = app.test_client()
    events = {"rollbacks": 0, "removes": 0}
    orig_rollback = db.session.rollback
    orig_remove = db.session.remove

    def tracking_rollback():
        events["rollbacks"] += 1
        return orig_rollback()

    def tracking_remove():
        events["removes"] += 1
        return orig_remove()

    monkeypatch.setattr(db.session, "rollback", tracking_rollback)
    monkeypatch.setattr(db.session, "remove", tracking_remove)

    @app.route("/api/_test_boom")
    def _boom():
        raise RuntimeError("simulated handler exception")

    app.config["PROPAGATE_EXCEPTIONS"] = False
    resp = client.get("/api/_test_boom")
    assert resp.status_code == 500
    assert events["rollbacks"] >= 1
    assert events["removes"] >= 1
