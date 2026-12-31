"""Stage 3 schema additions for signed QR requests, customer history, and fraud alerts.

Revision ID: 0003_stage3_qr_security
Revises: 0002_google_only_auth
Create Date: 2026-12-29
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0003_stage3_qr_security"
down_revision = "0002_google_only_auth"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "transactions", sa.Column("request_id", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "transactions", sa.Column("customer_id", sa.Integer(), nullable=True)
    )
    op.add_column(
        "transactions", sa.Column("description", sa.String(length=140), nullable=True)
    )
    op.add_column(
        "transactions", sa.Column("key_id", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "transactions",
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_transactions_customer_id_users",
        "transactions",
        "users",
        ["customer_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_transactions_customer_id"),
        "transactions",
        ["customer_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_transactions_request_id"),
        "transactions",
        ["request_id"],
        unique=True,
    )
    op.create_index(
        "ix_transactions_merchant_created",
        "transactions",
        ["merchant_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_transactions_customer_verified",
        "transactions",
        ["customer_id", "verified_at"],
        unique=False,
    )

    op.add_column("fraud_alerts", sa.Column("user_id", sa.Integer(), nullable=True))
    op.add_column(
        "fraud_alerts", sa.Column("merchant_id", sa.Integer(), nullable=True)
    )
    op.add_column(
        "fraud_alerts", sa.Column("reviewed_by", sa.Integer(), nullable=True)
    )
    op.add_column(
        "fraud_alerts",
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_fraud_alerts_user_id_users",
        "fraud_alerts",
        "users",
        ["user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_fraud_alerts_merchant_id_merchants",
        "fraud_alerts",
        "merchants",
        ["merchant_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_fraud_alerts_reviewed_by_users",
        "fraud_alerts",
        "users",
        ["reviewed_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_fraud_alerts_user_id"), "fraud_alerts", ["user_id"], unique=False
    )
    op.create_index(
        op.f("ix_fraud_alerts_merchant_id"),
        "fraud_alerts",
        ["merchant_id"],
        unique=False,
    )
    op.create_index(
        "ix_fraud_alerts_status_created",
        "fraud_alerts",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_fraud_alerts_user_created",
        "fraud_alerts",
        ["user_id", "created_at"],
        unique=False,
    )

    op.drop_constraint("ck_fraud_alerts_valid_status", "fraud_alerts", type_="check")
    op.create_check_constraint(
        "ck_fraud_alerts_valid_status",
        "fraud_alerts",
        "status IN ('open', 'reviewed', 'investigating', 'resolved', 'dismissed')",
    )


def downgrade():
    op.drop_constraint("ck_fraud_alerts_valid_status", "fraud_alerts", type_="check")
    op.create_check_constraint(
        "ck_fraud_alerts_valid_status",
        "fraud_alerts",
        "status IN ('open', 'investigating', 'resolved', 'dismissed')",
    )

    op.drop_index("ix_fraud_alerts_user_created", table_name="fraud_alerts")
    op.drop_index("ix_fraud_alerts_status_created", table_name="fraud_alerts")
    op.drop_index(op.f("ix_fraud_alerts_merchant_id"), table_name="fraud_alerts")
    op.drop_index(op.f("ix_fraud_alerts_user_id"), table_name="fraud_alerts")
    op.drop_constraint("fk_fraud_alerts_reviewed_by_users", "fraud_alerts", type_="foreignkey")
    op.drop_constraint("fk_fraud_alerts_merchant_id_merchants", "fraud_alerts", type_="foreignkey")
    op.drop_constraint("fk_fraud_alerts_user_id_users", "fraud_alerts", type_="foreignkey")
    op.drop_column("fraud_alerts", "reviewed_at")
    op.drop_column("fraud_alerts", "reviewed_by")
    op.drop_column("fraud_alerts", "merchant_id")
    op.drop_column("fraud_alerts", "user_id")

    op.drop_index("ix_transactions_customer_verified", table_name="transactions")
    op.drop_index("ix_transactions_merchant_created", table_name="transactions")
    op.drop_index(op.f("ix_transactions_request_id"), table_name="transactions")
    op.drop_index(op.f("ix_transactions_customer_id"), table_name="transactions")
    op.drop_constraint("fk_transactions_customer_id_users", "transactions", type_="foreignkey")
    op.drop_column("transactions", "verified_at")
    op.drop_column("transactions", "key_id")
    op.drop_column("transactions", "description")
    op.drop_column("transactions", "customer_id")
    op.drop_column("transactions", "request_id")

