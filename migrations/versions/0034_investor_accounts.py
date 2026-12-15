"""Investor accounts, their sessions, email tokens and the export audit (approved 2026-12-10).

Revision ID: 0034_investor_accounts
Revises: 0033_source_review_items

Additive only: four new tables. No existing table, row or column is changed. Investors are NOT stored in `users`,
so no staff code path can see or act on an investor account.
"""
from alembic import op
import sqlalchemy as sa


revision = "0034_investor_accounts"
down_revision = "0033_source_review_items"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "investor_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False, unique=True),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("mobile", sa.String(30), nullable=False),
        sa.Column("organization_name", sa.String(300), nullable=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("status", sa.String(30), nullable=False, server_default="PENDING_VERIFICATION"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_login_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_investor_accounts_status", "investor_accounts", ["status"])

    op.create_table(
        "investor_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("investor_id", sa.Integer(), sa.ForeignKey("investor_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_investor_sessions_investor_id", "investor_sessions", ["investor_id"])
    op.create_index("ix_investor_sessions_expires_at", "investor_sessions", ["expires_at"])

    op.create_table(
        "investor_email_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("investor_id", sa.Integer(), sa.ForeignKey("investor_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("purpose", sa.String(20), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_investor_email_tokens_investor_id", "investor_email_tokens", ["investor_id"])

    op.create_table(
        "investor_export_audit",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("exported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scope", sa.String(40), nullable=False),
        sa.Column("export_format", sa.String(10), nullable=False),
        sa.Column("filters_json", sa.JSON(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
    )
    op.create_index("ix_investor_export_audit_exported_at", "investor_export_audit", ["exported_at"])


def downgrade():
    op.drop_index("ix_investor_export_audit_exported_at", table_name="investor_export_audit")
    op.drop_table("investor_export_audit")
    op.drop_index("ix_investor_email_tokens_investor_id", table_name="investor_email_tokens")
    op.drop_table("investor_email_tokens")
    op.drop_index("ix_investor_sessions_expires_at", table_name="investor_sessions")
    op.drop_index("ix_investor_sessions_investor_id", table_name="investor_sessions")
    op.drop_table("investor_sessions")
    op.drop_index("ix_investor_accounts_status", table_name="investor_accounts")
    op.drop_table("investor_accounts")
