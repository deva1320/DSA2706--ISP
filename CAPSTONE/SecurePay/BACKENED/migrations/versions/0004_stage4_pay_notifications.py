"""Add two-step payment lifecycle columns, notifications, and durable outbox.

Revision ID: 0004_stage4_pay_notifications
Revises: 0003_stage3_qr_security
Create Date: 2026-12-31
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic (<= 32 chars for alembic_version.version_num).
revision = "0004_stage4_pay_notifications"
down_revision = "0003_stage3_qr_security"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "transactions",
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "transactions",
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "transactions",
        sa.Column("hidden_by_customer_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "transactions",
        sa.Column("challenge_token_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "transactions",
        sa.Column("challenge_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_transactions_customer_completed",
        "transactions",
        ["customer_id", "completed_at"],
        unique=False,
    )
    op.drop_constraint("ck_transactions_valid_status", "transactions", type_="check")
    op.create_check_constraint(
        "ck_transactions_valid_status",
        "transactions",
        "status IN ('pending', 'verified', 'completed', 'cancelled', 'expired', 'failed', 'flagged')",
    )

    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("recipient_user_id", sa.Integer(), nullable=False),
        sa.Column("recipient_role", sa.String(length=20), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=140), nullable=False),
        sa.Column("message", sa.String(length=400), nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=True),
        sa.Column("fraud_alert_id", sa.Integer(), nullable=True),
        sa.Column("dedupe_key", sa.String(length=160), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "recipient_role IN ('customer', 'merchant', 'admin')",
            name="ck_notifications_valid_role",
        ),
        sa.ForeignKeyConstraint(
            ["recipient_user_id"], ["users.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["transaction_id"], ["transactions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["fraud_alert_id"], ["fraud_alerts.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_notifications_recipient_user_id"),
        "notifications",
        ["recipient_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_event_type"),
        "notifications",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_transaction_id"),
        "notifications",
        ["transaction_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_fraud_alert_id"),
        "notifications",
        ["fraud_alert_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_dedupe_key"),
        "notifications",
        ["dedupe_key"],
        unique=True,
    )
    op.create_index(
        op.f("ix_notifications_created_at"),
        "notifications",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_notifications_recipient_role_created",
        "notifications",
        ["recipient_user_id", "recipient_role", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_notifications_recipient_read",
        "notifications",
        ["recipient_user_id", "recipient_role", "read_at"],
        unique=False,
    )

    op.create_table(
        "notification_outbox",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("recipient_user_id", sa.Integer(), nullable=False),
        sa.Column("recipient_role", sa.String(length=20), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=140), nullable=False),
        sa.Column("message", sa.String(length=400), nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=True),
        sa.Column("fraud_alert_id", sa.Integer(), nullable=True),
        sa.Column("dedupe_key", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "recipient_role IN ('customer', 'merchant', 'admin')",
            name="ck_notification_outbox_valid_role",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'delivered', 'failed')",
            name="ck_notification_outbox_valid_status",
        ),
        sa.ForeignKeyConstraint(
            ["recipient_user_id"], ["users.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["transaction_id"], ["transactions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["fraud_alert_id"], ["fraud_alerts.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_notification_outbox_recipient_user_id"),
        "notification_outbox",
        ["recipient_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notification_outbox_event_type"),
        "notification_outbox",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notification_outbox_transaction_id"),
        "notification_outbox",
        ["transaction_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notification_outbox_fraud_alert_id"),
        "notification_outbox",
        ["fraud_alert_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notification_outbox_dedupe_key"),
        "notification_outbox",
        ["dedupe_key"],
        unique=True,
    )
    op.create_index(
        op.f("ix_notification_outbox_status"),
        "notification_outbox",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notification_outbox_created_at"),
        "notification_outbox",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_notification_outbox_recipient_status",
        "notification_outbox",
        ["recipient_user_id", "recipient_role", "status"],
        unique=False,
    )
    op.create_index(
        "ix_notification_outbox_status_created",
        "notification_outbox",
        ["status", "created_at"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_notification_outbox_status_created", table_name="notification_outbox")
    op.drop_index("ix_notification_outbox_recipient_status", table_name="notification_outbox")
    op.drop_index(op.f("ix_notification_outbox_created_at"), table_name="notification_outbox")
    op.drop_index(op.f("ix_notification_outbox_status"), table_name="notification_outbox")
    op.drop_index(op.f("ix_notification_outbox_dedupe_key"), table_name="notification_outbox")
    op.drop_index(op.f("ix_notification_outbox_fraud_alert_id"), table_name="notification_outbox")
    op.drop_index(op.f("ix_notification_outbox_transaction_id"), table_name="notification_outbox")
    op.drop_index(op.f("ix_notification_outbox_event_type"), table_name="notification_outbox")
    op.drop_index(op.f("ix_notification_outbox_recipient_user_id"), table_name="notification_outbox")
    op.drop_table("notification_outbox")

    op.drop_index("ix_notifications_recipient_read", table_name="notifications")
    op.drop_index("ix_notifications_recipient_role_created", table_name="notifications")
    op.drop_index(op.f("ix_notifications_created_at"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_dedupe_key"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_fraud_alert_id"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_transaction_id"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_event_type"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_recipient_user_id"), table_name="notifications")
    op.drop_table("notifications")

    op.drop_constraint("ck_transactions_valid_status", "transactions", type_="check")
    op.create_check_constraint(
        "ck_transactions_valid_status",
        "transactions",
        "status IN ('pending', 'verified', 'completed', 'expired', 'failed', 'flagged')",
    )
    op.drop_index("ix_transactions_customer_completed", table_name="transactions")
    op.drop_column("transactions", "challenge_expires_at")
    op.drop_column("transactions", "challenge_token_hash")
    op.drop_column("transactions", "hidden_by_customer_at")
    op.drop_column("transactions", "cancelled_at")
    op.drop_column("transactions", "completed_at")

