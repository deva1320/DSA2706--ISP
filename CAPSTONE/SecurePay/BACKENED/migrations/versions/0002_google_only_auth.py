"""Migrate authentication schema to Google Sign-In only with sessions and login history.

Revision ID: 0002_google_only_auth
Revises: 0001_initial_schema
Create Date: 2026-12-29
"""

from alembic import context, op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0002_google_only_auth"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def _assert_no_unmigrated_password_users() -> None:
    """Abort safely if legacy password-based user rows exist in the target database."""
    if context.is_offline_mode():
        return

    conn = op.get_bind()
    existing_count = conn.execute(
        sa.text("SELECT count(*) FROM users WHERE password_hash IS NOT NULL")
    ).scalar()
    if existing_count and int(existing_count) > 0:
        raise RuntimeError(
            f"Found {existing_count} existing password-based user row(s) in 'users'. "
            "Export/re-provision or link accounts explicitly before dropping password_hash."
        )


def upgrade():
    _assert_no_unmigrated_password_users()

    op.add_column("users", sa.Column("google_sub", sa.String(length=255), nullable=True))
    op.add_column("users", sa.Column("username", sa.String(length=64), nullable=True))
    op.add_column(
        "users", sa.Column("profile_picture", sa.String(length=512), nullable=True)
    )
    op.add_column(
        "users",
        sa.Column(
            "auth_provider",
            sa.String(length=20),
            server_default=sa.text("'google'"),
            nullable=False,
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "email_verified",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "users",
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column(
            "login_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.alter_column(
        "users",
        "full_name",
        existing_type=sa.String(length=120),
        nullable=True,
    )
    op.drop_column("users", "password_hash")

    op.create_index(op.f("ix_users_google_sub"), "users", ["google_sub"], unique=True)
    op.create_index(op.f("ix_users_username"), "users", ["username"], unique=True)
    op.create_check_constraint(
        "ck_users_google_provider", "users", "auth_provider = 'google'"
    )
    op.create_check_constraint(
        "ck_users_login_count_nonnegative", "users", "login_count >= 0"
    )
    op.create_check_constraint(
        "ck_users_google_sub_on_login",
        "users",
        "(last_login_at IS NULL) OR (google_sub IS NOT NULL)",
    )

    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("session_token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("logout_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_user_sessions_expires_at"),
        "user_sessions",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_user_sessions_revoked_at"),
        "user_sessions",
        ["revoked_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_user_sessions_session_token_hash"),
        "user_sessions",
        ["session_token_hash"],
        unique=True,
    )
    op.create_index(
        op.f("ix_user_sessions_user_id"), "user_sessions", ["user_id"], unique=False
    )

    op.create_table(
        "login_history",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column(
            "provider",
            sa.String(length=20),
            server_default=sa.text("'google'"),
            nullable=False,
        ),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.CheckConstraint(
            "event_type IN ('login_success', 'login_failure', 'logout', 'session_revoked')",
            name="ck_login_history_event_type",
        ),
        sa.CheckConstraint("provider = 'google'", name="ck_login_history_provider"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_login_history_event_type"),
        "login_history",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_login_history_occurred_at"),
        "login_history",
        ["occurred_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_login_history_user_id"), "login_history", ["user_id"], unique=False
    )
    op.create_index(
        "ix_login_history_user_occurred",
        "login_history",
        ["user_id", "occurred_at"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_login_history_user_occurred", table_name="login_history")
    op.drop_index(op.f("ix_login_history_user_id"), table_name="login_history")
    op.drop_index(op.f("ix_login_history_occurred_at"), table_name="login_history")
    op.drop_index(op.f("ix_login_history_event_type"), table_name="login_history")
    op.drop_table("login_history")

    op.drop_index(op.f("ix_user_sessions_user_id"), table_name="user_sessions")
    op.drop_index(
        op.f("ix_user_sessions_session_token_hash"), table_name="user_sessions"
    )
    op.drop_index(op.f("ix_user_sessions_revoked_at"), table_name="user_sessions")
    op.drop_index(op.f("ix_user_sessions_expires_at"), table_name="user_sessions")
    op.drop_table("user_sessions")

    op.drop_constraint("ck_users_google_sub_on_login", "users", type_="check")
    op.drop_constraint("ck_users_login_count_nonnegative", "users", type_="check")
    op.drop_constraint("ck_users_google_provider", "users", type_="check")
    op.drop_index(op.f("ix_users_username"), table_name="users")
    op.drop_index(op.f("ix_users_google_sub"), table_name="users")

    op.add_column(
        "users",
        sa.Column("password_hash", sa.String(length=255), nullable=True),
    )
    op.alter_column(
        "users",
        "full_name",
        existing_type=sa.String(length=120),
        nullable=False,
    )
    op.drop_column("users", "login_count")
    op.drop_column("users", "last_login_at")
    op.drop_column("users", "email_verified")
    op.drop_column("users", "auth_provider")
    op.drop_column("users", "profile_picture")
    op.drop_column("users", "username")
    op.drop_column("users", "google_sub")

