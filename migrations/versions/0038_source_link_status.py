"""Link status per source record (owner decision, 2026-12-16).

Revision ID: 0038_source_link_status
Revises: 0037_investor_workspace

Additive only: five nullable columns on source_opportunities, written by the link check (scripts/check_opportunity_links.py
--apply and the weekly task). No existing value is changed; NULL means "not checked yet" (shown as UNCHECKED).
"""
from alembic import op
import sqlalchemy as sa


revision = "0038_source_link_status"
down_revision = "0037_investor_workspace"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("source_opportunities", sa.Column("link_status", sa.String(length=20), nullable=True))
    op.add_column("source_opportunities", sa.Column("link_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("source_opportunities", sa.Column("link_checked_url", sa.String(length=1000), nullable=True))
    op.add_column("source_opportunities", sa.Column("link_final_url", sa.String(length=1000), nullable=True))
    op.add_column("source_opportunities", sa.Column("link_strike_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_source_opportunities_link_status", "source_opportunities", ["link_status"])


def downgrade():
    op.drop_index("ix_source_opportunities_link_status", table_name="source_opportunities")
    for column in ("link_strike_at", "link_final_url", "link_checked_url", "link_checked_at", "link_status"):
        op.drop_column("source_opportunities", column)
