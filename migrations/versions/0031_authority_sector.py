"""Authority sector: a separate per-Master classification (القطاع حسب تصنيف الهيئة).

Revision ID: 0031_authority_sector
Revises: 0030_booklet_coverage_phase1b

Additive only. The source sector on Opportunity is never changed by this migration or
by the classifier. One row per Master; rule_id and decided_by record how it was set.
"""
from alembic import op
import sqlalchemy as sa


revision = "0031_authority_sector"
down_revision = "0030_booklet_coverage_phase1b"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "opportunity_authority_sector",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("opportunity_id", sa.Integer(), sa.ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sector", sa.String(80), nullable=False),
        sa.Column("rule_id", sa.String(40), nullable=False),
        sa.Column("decided_by", sa.String(120), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("classifier_version", sa.String(40), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_opportunity_authority_sector_opportunity_id", "opportunity_authority_sector",
                    ["opportunity_id"], unique=True)


def downgrade():
    op.drop_index("ix_opportunity_authority_sector_opportunity_id", table_name="opportunity_authority_sector")
    op.drop_table("opportunity_authority_sector")
