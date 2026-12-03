"""Re-listing relation (إعادة طرح): a new Master points at the earlier Master it re-publishes.

Revision ID: 0032_opportunity_relisting
Revises: 0031_authority_sector

Additive only: a new table. No Master or source record is changed or merged by this migration.
"""
from alembic import op
import sqlalchemy as sa


revision = "0032_opportunity_relisting"
down_revision = "0031_authority_sector"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "opportunity_relisting",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("new_master_id", sa.Integer(), sa.ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("previous_master_id", sa.Integer(), sa.ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("previous_deadline", sa.String(40), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=False, server_default=""),
        sa.Column("decided_by", sa.String(120), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("new_master_id", "previous_master_id", name="uq_opportunity_relisting_pair"),
    )
    op.create_index("ix_opportunity_relisting_new_master_id", "opportunity_relisting", ["new_master_id"])
    op.create_index("ix_opportunity_relisting_previous_master_id", "opportunity_relisting", ["previous_master_id"])


def downgrade():
    op.drop_index("ix_opportunity_relisting_previous_master_id", table_name="opportunity_relisting")
    op.drop_index("ix_opportunity_relisting_new_master_id", table_name="opportunity_relisting")
    op.drop_table("opportunity_relisting")
