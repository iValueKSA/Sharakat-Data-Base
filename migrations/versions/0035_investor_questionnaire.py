"""Investor questionnaire (versioned), answers, privacy notice versions, consent and deletion requests.

Revision ID: 0035_investor_questionnaire
Revises: 0034_investor_accounts

Additive only: new tables. The questionnaire's first version is DATA (seeded by a repo command, dry-run first),
not part of this migration. Nothing existing is changed.
"""
from alembic import op
import sqlalchemy as sa


revision = "0035_investor_questionnaire"
down_revision = "0034_investor_accounts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "questionnaire_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("version_no", sa.Integer(), nullable=False, unique=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )

    op.create_table(
        "questionnaire_questions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("version_id", sa.Integer(), sa.ForeignKey("questionnaire_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("question_key", sa.String(80), nullable=False),
        sa.Column("label_ar", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("matching_dimension", sa.String(30), nullable=True),
        sa.Column("multi_select", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_locked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("version_id", "question_key", name="uq_questionnaire_question_key"),
    )

    op.create_table(
        "questionnaire_options",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("question_id", sa.Integer(), sa.ForeignKey("questionnaire_questions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("option_key", sa.String(80), nullable=False),
        sa.Column("label_ar", sa.Text(), nullable=False),
        sa.Column("maps_to", sa.String(120), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("question_id", "option_key", name="uq_questionnaire_option_key"),
    )

    op.create_table(
        "investor_profile_answers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("investor_id", sa.Integer(), sa.ForeignKey("investor_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_id", sa.Integer(), sa.ForeignKey("questionnaire_versions.id"), nullable=False),
        sa.Column("question_key", sa.String(80), nullable=False),
        sa.Column("option_key", sa.String(80), nullable=True),
        sa.Column("free_text", sa.Text(), nullable=True),
        sa.Column("label_snapshot", sa.Text(), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_investor_profile_answers_investor_version", "investor_profile_answers", ["investor_id", "version_id"])

    op.create_table(
        "privacy_notice_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("version_no", sa.Integer(), nullable=False, unique=True),
        sa.Column("body_ar", sa.Text(), nullable=False),
        sa.Column("is_placeholder", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )

    op.create_table(
        "investor_consents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("investor_id", sa.Integer(), sa.ForeignKey("investor_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("notice_version_id", sa.Integer(), sa.ForeignKey("privacy_notice_versions.id"), nullable=True),
        sa.Column("consent_type", sa.String(30), nullable=False),
        sa.Column("granted", sa.Boolean(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_investor_consents_investor_id", "investor_consents", ["investor_id"])

    # No foreign key: the account row may be removed when a deletion completes, and the request record stays.
    op.create_table(
        "investor_deletion_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("investor_id", sa.Integer(), nullable=False, index=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_table("investor_deletion_requests")
    op.drop_index("ix_investor_consents_investor_id", table_name="investor_consents")
    op.drop_table("investor_consents")
    op.drop_table("privacy_notice_versions")
    op.drop_index("ix_investor_profile_answers_investor_version", table_name="investor_profile_answers")
    op.drop_table("investor_profile_answers")
    op.drop_table("questionnaire_options")
    op.drop_table("questionnaire_questions")
    op.drop_table("questionnaire_versions")
