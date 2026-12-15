"""Investor workspace: saved opportunities (favourites with notes) and the investor's last visit.

Revision ID: 0037_investor_workspace
Revises: 0035_investor_questionnaire

Additive only: one nullable column on investor_accounts, one boolean column on questionnaire_questions (default false,
so every existing question stays optional until the owner-approved data step sets it), and one new table.
Revision 0036 was never created; the chain goes 0035 -> 0037 by design (owner-approved 2026-12-12).
"""
from alembic import op
import sqlalchemy as sa


revision = "0037_investor_workspace"
down_revision = "0035_investor_questionnaire"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("investor_accounts", sa.Column("last_visit_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("questionnaire_questions", sa.Column("is_required", sa.Boolean(), nullable=False,
                                                       server_default=sa.false()))
    op.create_table(
        "investor_favourites",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("investor_id", sa.Integer(), sa.ForeignKey("investor_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("opportunity_id", sa.Integer(), sa.ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("investor_id", "opportunity_id", name="uq_investor_favourite"),
    )
    op.create_index("ix_investor_favourites_investor_id", "investor_favourites", ["investor_id"])
    op.create_index("ix_investor_favourites_opportunity_id", "investor_favourites", ["opportunity_id"])


def downgrade():
    op.drop_index("ix_investor_favourites_opportunity_id", table_name="investor_favourites")
    op.drop_index("ix_investor_favourites_investor_id", table_name="investor_favourites")
    op.drop_table("investor_favourites")
    op.drop_column("questionnaire_questions", "is_required")
    op.drop_column("investor_accounts", "last_visit_at")
