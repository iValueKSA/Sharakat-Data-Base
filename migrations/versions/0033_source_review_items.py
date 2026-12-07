"""Review before publish for new online sources: a staging table for records that would create a new Master.

Revision ID: 0033_source_review_items
Revises: 0032_opportunity_relisting

Additive only: a new table. No Master, source record or existing row is changed. Written on the feature branch;
it is NOT run on DEV. Run it only under the runbook (backup first), on the disposable verification copy or on the
Saudi server.
"""
from alembic import op
import sqlalchemy as sa


revision = "0033_source_review_items"
down_revision = "0032_opportunity_relisting"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "source_review_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_key", sa.String(80), nullable=False),
        sa.Column("external_id", sa.String(300), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("reason_code", sa.String(80), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.String(120), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("master_id", sa.Integer(), sa.ForeignKey("opportunities.id", ondelete="SET NULL"), nullable=True),
        sa.UniqueConstraint("source_id", "external_id", name="uq_source_review_item_external"),
    )
    op.create_index("ix_source_review_items_source_id", "source_review_items", ["source_id"])
    op.create_index("ix_source_review_items_status", "source_review_items", ["status"])


def downgrade():
    op.drop_index("ix_source_review_items_status", table_name="source_review_items")
    op.drop_index("ix_source_review_items_source_id", table_name="source_review_items")
    op.drop_table("source_review_items")
