"""Booklet coverage phase 1: investor access level, auto-publication provenance,
review reason codes, and a separate refresh-state table for published documents.

Revision ID: 0029_booklet_coverage_phase1
Revises: 0028_document_collection_engine

Additive only. No existing row is rewritten: new columns are nullable (or JSON
defaulting to an empty list) and the refresh-state table starts empty.
"""
from alembic import op
import sqlalchemy as sa


revision = "0029_booklet_coverage_phase1"
down_revision = "0028_document_collection_engine"
branch_labels = None
depends_on = None

_DOCUMENT_COLUMNS = (
    ("investor_access_level", lambda: sa.Column("investor_access_level", sa.String(30), nullable=True)),
    ("file_content_type", lambda: sa.Column("file_content_type", sa.String(100), nullable=True)),
    ("file_size_bytes", lambda: sa.Column("file_size_bytes", sa.BigInteger(), nullable=True)),
    ("published_by", lambda: sa.Column("published_by", sa.String(80), nullable=True)),
    ("source_candidate_id", lambda: sa.Column("source_candidate_id", sa.Integer(), nullable=True)),
    ("revoked_at", lambda: sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True)),
    ("revoked_reason", lambda: sa.Column("revoked_reason", sa.Text(), nullable=True)),
)
_CANDIDATE_COLUMNS = (
    ("review_reason_codes", lambda: sa.Column("review_reason_codes", sa.JSON(), nullable=True)),
    ("auto_publish_status", lambda: sa.Column("auto_publish_status", sa.String(30), nullable=True)),
)


def upgrade():
    inspector = sa.inspect(op.get_bind())
    # A clean install builds the current schema first (migrations/env.py); every
    # step is guarded so this revision is a no-op there.
    document_columns = {column["name"] for column in inspector.get_columns("opportunity_documents")}
    for name, factory in _DOCUMENT_COLUMNS:
        if name not in document_columns:
            op.add_column("opportunity_documents", factory())
    sqlite = op.get_bind().dialect.name == "sqlite"   # SQLite cannot ALTER in a CHECK; ORM metadata carries it there
    checks = set() if sqlite else {check["name"] for check in inspector.get_check_constraints("opportunity_documents")}
    if not sqlite and "ck_opportunity_document_investor_access_level" not in checks:
        op.create_check_constraint(
            "ck_opportunity_document_investor_access_level", "opportunity_documents",
            "investor_access_level IS NULL OR investor_access_level IN ('DIRECT_DOWNLOAD','PURCHASE_REQUIRED','OFFICIAL_PAGE_ONLY')")
    if not sqlite and "ck_opportunity_document_file_size_nonnegative" not in checks:
        op.create_check_constraint(
            "ck_opportunity_document_file_size_nonnegative", "opportunity_documents",
            "file_size_bytes IS NULL OR file_size_bytes >= 0")

    candidate_columns = {column["name"] for column in inspector.get_columns("document_collection_candidates")}
    for name, factory in _CANDIDATE_COLUMNS:
        if name not in candidate_columns:
            op.add_column("document_collection_candidates", factory())

    if not inspector.has_table("opportunity_document_verifications"):
        op.create_table(
            "opportunity_document_verifications",
            sa.Column("document_id", sa.Integer(), sa.ForeignKey("opportunity_documents.id", ondelete="RESTRICT"), primary_key=True),
            sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_verification_result", sa.String(50), nullable=True),
            sa.Column("verification_state", sa.String(30), nullable=False, server_default="ACTIVE"),
            sa.Column("definitive_failure_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("first_definitive_failure_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_observed_payload_sha256", sa.String(64), nullable=True),
            sa.Column("pending_review_candidate_id", sa.Integer(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("verification_state IN ('ACTIVE','CHANGED_PENDING_REVIEW','TEMPORARILY_UNREACHABLE','SUSPECTED_WITHDRAWN')",
                               name="ck_document_verification_state"),
            sa.CheckConstraint("definitive_failure_count >= 0", name="ck_document_verification_failures_nonnegative"),
        )


def downgrade():
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("opportunity_document_verifications"):
        op.drop_table("opportunity_document_verifications")
    candidate_columns = {column["name"] for column in inspector.get_columns("document_collection_candidates")}
    for name, _factory in reversed(_CANDIDATE_COLUMNS):
        if name in candidate_columns:
            op.drop_column("document_collection_candidates", name)
    checks = {check["name"] for check in inspector.get_check_constraints("opportunity_documents")}
    for name in ("ck_opportunity_document_file_size_nonnegative", "ck_opportunity_document_investor_access_level"):
        if name in checks:
            op.drop_constraint(name, "opportunity_documents", type_="check")
    document_columns = {column["name"] for column in inspector.get_columns("opportunity_documents")}
    for name, _factory in reversed(_DOCUMENT_COLUMNS):
        if name in document_columns:
            op.drop_column("opportunity_documents", name)
