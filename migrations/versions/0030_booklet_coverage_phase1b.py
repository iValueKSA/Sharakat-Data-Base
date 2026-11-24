"""Booklet coverage phase 1b: supersession link for a verified direct-download upgrade.

Revision ID: 0030_booklet_coverage_phase1b
Revises: 0029_booklet_coverage_phase1

Additive only. The superseded row is never rewritten; the nullable link is set only on
the newer row created by an upgrade.
"""
from alembic import op
import sqlalchemy as sa


revision = "0030_booklet_coverage_phase1b"
down_revision = "0029_booklet_coverage_phase1"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("opportunity_documents")}
    if "supersedes_document_id" not in columns:
        op.add_column("opportunity_documents",
                      sa.Column("supersedes_document_id", sa.Integer(), sa.ForeignKey("opportunity_documents.id"), nullable=True))


def downgrade():
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("opportunity_documents")}
    if "supersedes_document_id" in columns:
        op.drop_column("opportunity_documents", "supersedes_document_id")
