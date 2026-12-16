from datetime import datetime, timezone
from sqlalchemy import event, BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, validates

class Base(DeclarativeBase): pass

class Source(Base):
    __tablename__ = "sources"
    __table_args__ = (UniqueConstraint("id", "source_key", name="uq_source_id_key_namespace"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_key: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    source_name_ar: Mapped[str] = mapped_column(String(200))
    organization_name: Mapped[str] = mapped_column(String(200))
    base_url: Mapped[str] = mapped_column(String(500))
    opportunities_url: Mapped[str] = mapped_column(String(800))
    source_type: Mapped[str] = mapped_column(Text, default="official")
    priority: Mapped[int] = mapped_column(Integer, default=99)
    polling_frequency_minutes: Mapped[int] = mapped_column(Integer, default=360)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    extraction_method: Mapped[str] = mapped_column(Text, default="structured_html")
    notes: Mapped[str] = mapped_column(Text, default="")
    technical_health: Mapped[str] = mapped_column(String(30), default="UNKNOWN")
    coverage_status: Mapped[str] = mapped_column(String(40), default="UNKNOWN_COVERAGE")
    coverage_notes: Mapped[str] = mapped_column(Text, default="")
    sync_status: Mapped[str] = mapped_column(String(40), default="NEVER_SYNCED")
    last_attempted_sync: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_successful_sync: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_record_count: Mapped[int] = mapped_column(Integer, default=0)
    last_source_total_reported: Mapped[int | None] = mapped_column(Integer)
    last_collection_completeness_percent: Mapped[float | None] = mapped_column(Float)
    last_pagination_complete: Mapped[bool | None] = mapped_column(Boolean)
    missing_confirmation_threshold: Mapped[int] = mapped_column(Integer, default=3)

class Opportunity(Base):
    __tablename__ = "opportunities"
    __table_args__ = (CheckConstraint(
        "geographic_scope IS NULL OR geographic_scope IN ('SPECIFIC_LOCATION','MULTIPLE_VERIFIED_LOCATIONS','REGION_WIDE','NATIONWIDE','UNSPECIFIED')",
        name="ck_opportunity_geographic_scope"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    merged_into_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id"), nullable=True, index=True)
    canonical_id: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    title_ar: Mapped[str] = mapped_column(Text)
    title_en: Mapped[str | None] = mapped_column(Text)
    normalized_title: Mapped[str] = mapped_column(Text, index=True)
    reference_number: Mapped[str | None] = mapped_column(String(200), index=True)
    reference_number_normalized: Mapped[str | None] = mapped_column(String(200), index=True)
    opportunity_owner: Mapped[str | None] = mapped_column(String(300))
    primary_publication_platform: Mapped[str] = mapped_column(String(200))
    sector: Mapped[str | None] = mapped_column(String(200))
    activity: Mapped[str | None] = mapped_column(String(300))
    sub_activity: Mapped[str | None] = mapped_column(String(300))
    subsector: Mapped[str | None] = mapped_column(String(200))
    opportunity_type: Mapped[str | None] = mapped_column(String(200))
    investment_model: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(100), default="الأحساء")
    district: Mapped[str | None] = mapped_column(String(200))
    location_description: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    land_area_sqm: Mapped[float | None] = mapped_column(Float)
    plot_number: Mapped[str | None] = mapped_column(String(100))
    investment_value: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(10), nullable=True)
    contract_duration_years: Mapped[float | None] = mapped_column(Float)
    publication_date: Mapped[str | None] = mapped_column(String(40))
    submission_deadline: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(80), default="متاحة")
    short_description: Mapped[str | None] = mapped_column(Text)
    full_description: Mapped[str | None] = mapped_column(Text)
    location_confidence_score: Mapped[float] = mapped_column(Float, default=0)
    location_detection_method: Mapped[str] = mapped_column(String(100), default="")
    location_evidence: Mapped[str] = mapped_column(Text, default="")
    # Optional national-geography projection. Legacy Al-Ahsa records remain NULL
    # until their scope is explicitly verified against an approved reference.
    geographic_scope: Mapped[str | None] = mapped_column(String(40), nullable=True)
    geography_reference_unit_id: Mapped[int | None] = mapped_column(ForeignKey("geographic_reference_units.id"), nullable=True, index=True)
    geography_evidence_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    coordinate_provenance_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    data_quality_score: Mapped[float] = mapped_column(Float, default=0)
    manual_review_required: Mapped[bool] = mapped_column(Boolean, default=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_records: Mapped[list["SourceOpportunity"]] = relationship(back_populates="master")
    asset_facility_type_assignments: Mapped[list["OpportunityAssetFacilityType"]] = relationship(back_populates="opportunity", cascade="all, delete-orphan")

class AssetFacilityType(Base):
    """Reviewed business-facing asset/site-type registry."""
    __tablename__ = "asset_facility_types"
    canonical_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    label_ar: Mapped[str] = mapped_column(String(200), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

class AssetFacilityTypeAlias(Base):
    """Source and field scoped aliases; raw source values remain in payloads."""
    __tablename__ = "asset_facility_type_aliases"
    __table_args__ = (UniqueConstraint("source_key", "source_field", "source_value", name="uq_asset_type_alias_source_field_value"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_key: Mapped[str] = mapped_column(String(80), index=True)
    source_field: Mapped[str] = mapped_column(String(120))
    source_value: Mapped[str] = mapped_column(String(300))
    canonical_id: Mapped[str] = mapped_column(ForeignKey("asset_facility_types.canonical_id"), index=True)

class OpportunityAssetFacilityType(Base):
    """Many-to-many Master assignments retaining source-level evidence."""
    __tablename__ = "opportunity_asset_facility_types"
    __table_args__ = (UniqueConstraint("opportunity_id", "canonical_id", "source_record_id", name="uq_master_asset_type_source"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), index=True)
    canonical_id: Mapped[str] = mapped_column(ForeignKey("asset_facility_types.canonical_id"), index=True)
    source_record_id: Mapped[int] = mapped_column(ForeignKey("source_opportunities.id", ondelete="CASCADE"), index=True)
    raw_value: Mapped[str] = mapped_column(String(600))
    opportunity: Mapped[Opportunity] = relationship(back_populates="asset_facility_type_assignments")
    asset_type: Mapped[AssetFacilityType] = relationship()
    source_record: Mapped["SourceOpportunity"] = relationship()

class SourceOpportunity(Base):
    __tablename__ = "source_opportunities"
    __table_args__ = (
        UniqueConstraint("source_id", "source_opportunity_id", name="uq_source_external_id"),
        # Composite target key lets identity crosswalk rows enforce that their
        # SourceOpportunity belongs to the same source namespace as the alias.
        UniqueConstraint("id", "source_id", name="uq_source_opportunity_id_source_namespace"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    master_opportunity_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id"), index=True, nullable=True)
    source_opportunity_id: Mapped[str] = mapped_column(String(200))
    official_source_id_original: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    official_source_id_normalized: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    source_reference_number: Mapped[str | None] = mapped_column(String(200))
    source_reference_number_normalized: Mapped[str | None] = mapped_column(String(200), index=True)
    source_title: Mapped[str] = mapped_column(Text)
    normalized_source_title: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(String(1000))
    source_owner: Mapped[str | None] = mapped_column(String(300))
    source_sector: Mapped[str | None] = mapped_column(String(200))
    source_activity: Mapped[str | None] = mapped_column(String(300))
    source_sub_activity: Mapped[str | None] = mapped_column(String(300))
    source_subsector: Mapped[str | None] = mapped_column(String(200))
    normalized_sector: Mapped[str | None] = mapped_column(String(80))
    normalized_subsector: Mapped[str | None] = mapped_column(String(80))
    raw_location: Mapped[str | None] = mapped_column(Text)
    raw_area: Mapped[str | None] = mapped_column(String(100))
    raw_value: Mapped[str | None] = mapped_column(String(100))
    raw_dates: Mapped[dict] = mapped_column(JSON, default=dict)
    raw_status: Mapped[str | None] = mapped_column(String(100))
    canonical_status: Mapped[str] = mapped_column(String(80), default="غير محددة", index=True)
    raw_data_json: Mapped[dict] = mapped_column(JSON, default=dict)
    standardized_data_json: Mapped[dict] = mapped_column(JSON, default=dict)
    standardization_version: Mapped[str] = mapped_column(String(40), default="0")
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    content_hash: Mapped[str] = mapped_column(String(64))
    parser_version: Mapped[str] = mapped_column(String(40))
    missing_successful_checks: Mapped[int] = mapped_column(Integer, default=0)
    last_missing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Link status from the scheduled/manual link check (app/link_status.py). Written only by the check, never by sync.
    link_status: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    link_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    link_checked_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    link_final_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    link_strike_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    master: Mapped[Opportunity | None] = relationship(back_populates="source_records")
    source: Mapped[Source] = relationship()
    opportunity_locations: Mapped[list["OpportunityLocation"]] = relationship(back_populates="source_opportunity")


class SourceIdentityAlias(Base):
    """Approved alternate provider keys that preserve a canonical source row."""
    __tablename__ = "source_identity_aliases"
    __table_args__ = (
        UniqueConstraint("source_id", "alias_provider_id", name="uq_source_identity_alias_provider"),
        ForeignKeyConstraint(
            ["source_id", "source_namespace"], ["sources.id", "sources.source_key"],
            ondelete="RESTRICT", name="fk_source_identity_alias_namespace"),
        ForeignKeyConstraint(
            ["target_source_opportunity_id", "source_id"],
            ["source_opportunities.id", "source_opportunities.source_id"],
            ondelete="RESTRICT", name="fk_source_identity_alias_target_namespace"),
        CheckConstraint("alias_provider_id <> canonical_source_key", name="ck_source_identity_alias_not_canonical_key"),
        CheckConstraint("status IN ('ACTIVE','INACTIVE')", name="ck_source_identity_alias_status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="RESTRICT"), nullable=False, index=True)
    source_namespace: Mapped[str] = mapped_column(String(80), nullable=False)
    alias_provider_id: Mapped[str] = mapped_column(String(200), nullable=False)
    target_source_opportunity_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    canonical_source_key: Mapped[str] = mapped_column(String(200), nullable=False)
    expected_master_opportunity_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id", ondelete="RESTRICT"), nullable=True, index=True)
    evidence_reference_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    approval_artifact_reference: Mapped[str] = mapped_column(String(1200), nullable=False)
    approval_artifact_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    approval_decision_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    approval_method: Mapped[str] = mapped_column(String(100), nullable=False)
    approval_authority: Mapped[str] = mapped_column(String(120), nullable=False)
    approval_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    application_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    application_batch_id: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", index=True)
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deactivation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    audit_metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SourceIdentityAliasAudit(Base):
    """Append-only application/deactivation history for source identity aliases."""
    __tablename__ = "source_identity_alias_audits"
    __table_args__ = (
        UniqueConstraint("alias_id", "action", "application_batch_id", name="uq_source_identity_alias_audit_action_batch"),
        CheckConstraint("action IN ('APPLIED','ROLLED_BACK')", name="ck_source_identity_alias_audit_action"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    alias_id: Mapped[int] = mapped_column(ForeignKey("source_identity_aliases.id", ondelete="RESTRICT"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    application_batch_id: Mapped[str] = mapped_column(String(100), nullable=False)
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    before_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    after_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_reference: Mapped[str | None] = mapped_column(String(1200), nullable=True)

class OpportunityLocation(Base):
    """Source-preserved place names for projects covering one or several cities."""
    __tablename__ = "opportunity_locations"
    __table_args__ = (UniqueConstraint("source_opportunity_id", "location_name", name="uq_opportunity_location_source_name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_opportunity_id: Mapped[int] = mapped_column(ForeignKey("source_opportunities.id"), index=True)
    location_name: Mapped[str] = mapped_column(String(200))
    location_scope: Mapped[str] = mapped_column(String(40), default="SINGLE_LOCATION")
    is_al_ahsa: Mapped[bool] = mapped_column(Boolean, default=False)
    source_location_text: Mapped[str | None] = mapped_column(Text)
    geography_reference_unit_id: Mapped[int | None] = mapped_column(ForeignKey("geographic_reference_units.id"), nullable=True, index=True)
    source_evidence_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    source_opportunity: Mapped[SourceOpportunity] = relationship(back_populates="opportunity_locations")

class GeographicReferenceDataset(Base):
    """Versioned, provenance-bearing administrative reference import registry."""
    __tablename__ = "geographic_reference_datasets"
    __table_args__ = (UniqueConstraint("dataset_key", "version", name="uq_geography_dataset_version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_key: Mapped[str] = mapped_column(String(120), index=True)
    version: Mapped[str] = mapped_column(String(100))
    effective_date: Mapped[str | None] = mapped_column(String(40), nullable=True)
    operator: Mapped[str] = mapped_column(String(300))
    source_url: Mapped[str] = mapped_column(String(1200))
    license_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    license_url: Mapped[str | None] = mapped_column(String(1200), nullable=True)
    license_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    coverage_json: Mapped[dict] = mapped_column(JSON, default=dict)
    provenance_json: Mapped[dict] = mapped_column(JSON, default=dict)
    content_sha256: Mapped[str] = mapped_column(String(64))
    import_status: Mapped[str] = mapped_column(String(30), default="IMPORTED")
    is_current: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class GeographicReferenceUnit(Base):
    """Administrative unit identity within a single imported dataset version."""
    __tablename__ = "geographic_reference_units"
    __table_args__ = (UniqueConstraint("dataset_id", "level", "external_id", name="uq_geography_unit_dataset_level_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("geographic_reference_datasets.id", ondelete="CASCADE"), index=True)
    level: Mapped[str] = mapped_column(String(30), index=True)
    external_id: Mapped[str] = mapped_column(String(200))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("geographic_reference_units.id"), nullable=True, index=True)
    parent_external_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    name_ar: Mapped[str] = mapped_column(String(300))
    name_en: Mapped[str | None] = mapped_column(String(300), nullable=True)
    aliases_json: Mapped[list] = mapped_column(JSON, default=list)
    geometry_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    source_record_json: Mapped[dict] = mapped_column(JSON, default=dict)

class SourceGeographicCoverage(Base):
    """Explicit source coverage assessment for one verified region reference unit."""
    __tablename__ = "source_geographic_coverage"
    __table_args__ = (
        UniqueConstraint("source_id", "geographic_reference_unit_id", name="uq_source_geographic_coverage_unit"),
        CheckConstraint("coverage_status IN ('COVERED','NOT_COVERED','PARTIAL')", name="ck_source_geographic_coverage_status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    geographic_reference_unit_id: Mapped[int] = mapped_column(ForeignKey("geographic_reference_units.id", ondelete="CASCADE"), index=True)
    coverage_status: Mapped[str] = mapped_column(String(20))
    assessment_json: Mapped[dict] = mapped_column(JSON, default=dict)
    assessed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class QualificationReview(Base):
    """Human review queue for source content with unresolved investment eligibility."""
    __tablename__ = "qualification_reviews"
    __table_args__ = (UniqueConstraint("source_id", "external_id", name="uq_qualification_review_source_external"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    source_record_id: Mapped[int | None] = mapped_column(ForeignKey("source_opportunities.id"), nullable=True)
    external_id: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(String(1200))
    proposed_type: Mapped[str | None] = mapped_column(String(80))
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="PENDING")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

class SourceOpportunityDatasetMembership(Base):
    """Current and historical endpoint membership for a canonical source listing."""
    __tablename__ = "source_opportunity_dataset_memberships"
    __table_args__ = (UniqueConstraint("source_opportunity_id", "dataset_name", name="uq_source_dataset_membership"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_opportunity_id: Mapped[int] = mapped_column(ForeignKey("source_opportunities.id"), index=True)
    dataset_name: Mapped[str] = mapped_column(String(100))
    endpoint: Mapped[str] = mapped_column(String(600))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    missing_successful_checks: Mapped[int] = mapped_column(Integer, default=0)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    dataset_specific_metadata: Mapped[dict] = mapped_column(JSON, default=dict)

class SourceObservation(Base):
    """Immutable payload versions observed from a source endpoint."""
    __tablename__ = "source_observations"
    __table_args__ = (UniqueConstraint("source_opportunity_id", "endpoint", "content_hash", name="uq_source_observation_version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_opportunity_id: Mapped[int] = mapped_column(ForeignKey("source_opportunities.id"), index=True)
    dataset_name: Mapped[str] = mapped_column(String(100))
    endpoint: Mapped[str] = mapped_column(String(600))
    official_source_id_original: Mapped[str] = mapped_column(String(200))
    official_source_id_normalized: Mapped[str] = mapped_column(String(200), index=True)
    raw_data_json: Mapped[dict] = mapped_column(JSON)
    source_updated_at: Mapped[str | None] = mapped_column(String(80))
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

class SourceOpportunityTaxonomy(Base):
    """Dataset taxonomy memberships, independent of cross-source conflicts."""
    __tablename__ = "source_opportunity_taxonomies"
    __table_args__ = (UniqueConstraint("source_opportunity_id", "dataset_name", "source_taxonomy_value", name="uq_source_taxonomy_membership"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_opportunity_id: Mapped[int] = mapped_column(ForeignKey("source_opportunities.id"), index=True)
    dataset_name: Mapped[str] = mapped_column(String(100))
    source_taxonomy_value: Mapped[str] = mapped_column(String(200))
    normalized_taxonomy_value: Mapped[str] = mapped_column(String(80))
    mapping_rule: Mapped[str] = mapped_column(String(300))
    mapping_version: Mapped[str] = mapped_column(String(40), default="1")

class SourceContentItem(Base):
    """Discovered publisher pages retained independently from qualified opportunities."""
    __tablename__ = "source_content_items"
    __table_args__ = (UniqueConstraint("source_id", "external_key", name="uq_source_content_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    external_key: Mapped[str] = mapped_column(String(1000))
    url: Mapped[str] = mapped_column(String(1200))
    title: Mapped[str] = mapped_column(Text, default="")
    publication_date: Mapped[str | None] = mapped_column(String(40))
    content_type: Mapped[str] = mapped_column(String(60), default="NON_INVESTMENT_CONTENT")
    raw_text: Mapped[str] = mapped_column(Text, default="")
    extracted_description: Mapped[str] = mapped_column(Text, default="")
    attachments_json: Mapped[list] = mapped_column(JSON, default=list)
    detected_keywords_json: Mapped[list] = mapped_column(JSON, default=list)
    fingerprint: Mapped[str] = mapped_column(String(64))
    extracted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    parser_version: Mapped[str] = mapped_column(String(40))
    material_change: Mapped[bool] = mapped_column(Boolean, default=False)

class SourceLimitation(Base):
    __tablename__ = "source_limitations"
    __table_args__ = (UniqueConstraint("source_id", "limitation_type", "evidence_url", name="uq_source_limitation_evidence"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    limitation_type: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(Text)
    evidence_url: Mapped[str] = mapped_column(String(1200))
    first_detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    affects_completeness: Mapped[bool] = mapped_column(Boolean, default=True)
    resolution: Mapped[str | None] = mapped_column(Text)

class ModonLocation(Base):
    __tablename__ = "modon_locations"
    __table_args__ = (UniqueConstraint("source_identifier", name="uq_modon_location_source_identifier"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    official_name_ar: Mapped[str | None] = mapped_column(String(300))
    official_name_en: Mapped[str] = mapped_column(String(300))
    location_type: Mapped[str] = mapped_column(String(60))
    source_identifier: Mapped[str] = mapped_column(String(200))
    region: Mapped[str | None] = mapped_column(String(200))
    governorate: Mapped[str | None] = mapped_column(String(200))
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    source_url: Mapped[str] = mapped_column(String(1200))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

class NcpProjectEvent(Base):
    __tablename__ = "ncp_project_events"
    __table_args__ = (UniqueConstraint("project_source_opportunity_id", "source_url", "event_type", name="uq_ncp_project_event_source"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_source_opportunity_id: Mapped[int] = mapped_column(ForeignKey("source_opportunities.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(40))
    event_date: Mapped[str | None] = mapped_column(String(40))
    source_url: Mapped[str] = mapped_column(String(1200))
    stage_before: Mapped[str | None] = mapped_column(String(40))
    stage_after: Mapped[str] = mapped_column(String(40))
    raw_title: Mapped[str] = mapped_column(Text)
    raw_data: Mapped[dict] = mapped_column(JSON, default=dict)

class LocationReview(Base):
    __tablename__ = "location_reviews"
    __table_args__ = (UniqueConstraint("source_id", "external_id", name="uq_location_review_source_external"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(200))
    source_record_id: Mapped[int | None] = mapped_column(ForeignKey("source_opportunities.id"), nullable=True)
    title: Mapped[str] = mapped_column(Text)
    sector: Mapped[str | None] = mapped_column(String(200))
    source_location: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    evidence: Mapped[str] = mapped_column(Text, default="")
    confidence_score: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="PENDING")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

class TaxonomyMapping(Base):
    __tablename__ = "taxonomy_mappings"
    __table_args__ = (UniqueConstraint("source_key", "source_value", name="uq_taxonomy_source_value"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_key: Mapped[str] = mapped_column(String(80), index=True)
    source_value: Mapped[str] = mapped_column(String(200))
    normalized_value: Mapped[str] = mapped_column(String(80))
    mapping_rule: Mapped[str] = mapped_column(String(300))
    mapping_version: Mapped[str] = mapped_column(String(40), default="1")

class OrganizationAlias(Base):
    __tablename__ = "organization_aliases"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[str] = mapped_column(String(80), index=True)
    canonical_name_ar: Mapped[str] = mapped_column(String(300))
    canonical_name_en: Mapped[str] = mapped_column(String(300))
    alias: Mapped[str] = mapped_column(String(300), unique=True)
    source_key: Mapped[str | None] = mapped_column(String(80))

class ChangeHistory(Base):
    __tablename__ = "opportunity_change_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id"), index=True)
    changed_field: Mapped[str] = mapped_column(String(100))
    previous_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id"))
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

class SyncJob(Base):
    __tablename__ = "source_sync_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(40))
    pages_scanned: Mapped[int] = mapped_column(Integer, default=0)
    raw_count: Mapped[int] = mapped_column(Integer, default=0)
    ahsa_count: Mapped[int] = mapped_column(Integer, default=0)
    new_count: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0)
    update_count: Mapped[int] = mapped_column(Integer, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0)
    unchanged_count: Mapped[int] = mapped_column(Integer, default=0)
    source_total_reported: Mapped[int | None] = mapped_column(Integer)
    pages_requested: Mapped[int] = mapped_column(Integer, default=0)
    pages_successful: Mapped[int] = mapped_column(Integer, default=0)
    records_received: Mapped[int] = mapped_column(Integer, default=0)
    records_parsed: Mapped[int] = mapped_column(Integer, default=0)
    unique_records: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_candidates_count: Mapped[int] = mapped_column(Integer, default=0)
    merged_records_count: Mapped[int] = mapped_column(Integer, default=0)
    removed_records_count: Mapped[int] = mapped_column(Integer, default=0)
    active_count: Mapped[int] = mapped_column(Integer, default=0)
    expired_count: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_items_between_pages: Mapped[int] = mapped_column(Integer, default=0)
    collection_completeness_percent: Mapped[float | None] = mapped_column(Float)
    pagination_complete: Mapped[bool | None] = mapped_column(Boolean)
    location_review_count: Mapped[int] = mapped_column(Integer, default=0)
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text)
    job_state: Mapped[str] = mapped_column(String(40), default="RUNNING", index=True)
    trigger_type: Mapped[str] = mapped_column(String(20), default="manual")
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(200))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    correlation_id: Mapped[str | None] = mapped_column(String(100), index=True)
    attempt_number: Mapped[int] = mapped_column(Integer, default=1)
    celery_task_id: Mapped[str | None] = mapped_column(String(100), index=True)

class SourceError(Base):
    __tablename__ = "source_errors"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    category: Mapped[str] = mapped_column(String(80))
    message: Mapped[str] = mapped_column(Text)

class DuplicateCandidate(Base):
    __tablename__ = "duplicate_candidates"
    id: Mapped[int] = mapped_column(primary_key=True)
    left_opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id"), index=True)
    right_opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id"), index=True)
    confidence_score: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(30), default="PENDING")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    explanation_json: Mapped[dict | None] = mapped_column(JSON)

class FieldProvenance(Base):
    __tablename__ = "opportunity_field_provenance"
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id"), index=True)
    field_name: Mapped[str] = mapped_column(String(100))
    selected_value: Mapped[str | None] = mapped_column(Text)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    source_record_id: Mapped[int] = mapped_column(ForeignKey("source_opportunities.id"))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confidence: Mapped[float] = mapped_column(Float, default=1)
    source: Mapped[Source] = relationship()

class OpportunityDocument(Base):
    __tablename__ = "opportunity_documents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["source_opportunity_id", "source_id"],
            ["source_opportunities.id", "source_opportunities.source_id"],
            ondelete="RESTRICT", name="fk_opportunity_document_source_namespace"),
        ForeignKeyConstraint(
            ["supersedes_document_id"], ["opportunity_documents.id"],
            ondelete="RESTRICT", name="fk_opportunity_document_supersedes"),
        CheckConstraint("document_version >= 1", name="ck_opportunity_document_version_positive"),
        CheckConstraint("booklet_price_amount IS NULL OR booklet_price_amount >= 0", name="ck_opportunity_document_price_nonnegative"),
        CheckConstraint("publication_status IN ('DRAFT','APPROVED','REVOKED')", name="ck_opportunity_document_publication_status"),
        CheckConstraint("access_status IN ('PUBLIC_DIRECT_DOWNLOAD','PUBLIC_SOURCE_PAGE','LOGIN_REQUIRED','PAYMENT_REQUIRED_FOR_DOCUMENT','RESTRICTED','UNKNOWN','UNAVAILABLE')", name="ck_opportunity_document_access_status"),
        CheckConstraint("rights_status IN ('DIRECT_LINK_APPROVED','SOURCE_PAGE_LINK_ONLY','RESTRICTED','UNVERIFIED')", name="ck_opportunity_document_rights_status"),
        CheckConstraint("participation_requirement IN ('PURCHASE_REQUIRED_FOR_PARTICIPATION','PURCHASE_NOT_REQUIRED_CONFIRMED','UNKNOWN')", name="ck_opportunity_document_participation_status"),
        CheckConstraint("link_verification_status IN ('VERIFIED_PUBLIC','VERIFIED_SOURCE_PAGE','UNVERIFIED','UNAVAILABLE')", name="ck_opportunity_document_link_status"),
        CheckConstraint("document_category IS NULL OR document_category IN ('TERMS_AND_CONDITIONS_BOOKLET','TENDER_SPECIFICATIONS','DRAFT_CONTRACT','SITE_MAP','TECHNICAL_ATTACHMENT','INVESTMENT_BROCHURE','GENERAL_ATTACHMENT','UNKNOWN_DOCUMENT_TYPE')", name="ck_opportunity_document_category"),
        CheckConstraint("publication_status <> 'APPROVED' OR (source_opportunity_id IS NOT NULL AND source_opportunity_url IS NOT NULL AND rights_status IN ('DIRECT_LINK_APPROVED','SOURCE_PAGE_LINK_ONLY') AND access_status NOT IN ('RESTRICTED','UNAVAILABLE','UNKNOWN') AND (access_status <> 'LOGIN_REQUIRED' OR authentication_required IS TRUE) AND (access_status <> 'PAYMENT_REQUIRED_FOR_DOCUMENT' OR payment_required_for_document IS TRUE) AND ((rights_status = 'DIRECT_LINK_APPROVED' AND access_status = 'PUBLIC_DIRECT_DOWNLOAD' AND link_verification_status = 'VERIFIED_PUBLIC' AND authentication_required IS FALSE AND payment_required_for_document IS FALSE) OR (rights_status = 'SOURCE_PAGE_LINK_ONLY' AND link_verification_status = 'VERIFIED_SOURCE_PAGE')))", name="ck_opportunity_document_approved_gate"),
        CheckConstraint("booklet_price_amount IS NULL OR currency IS NOT NULL", name="ck_opportunity_document_price_currency_pair"),
        CheckConstraint("investor_access_level IS NULL OR investor_access_level IN ('DIRECT_DOWNLOAD','PURCHASE_REQUIRED','OFFICIAL_PAGE_ONLY')", name="ck_opportunity_document_investor_access_level"),
        CheckConstraint("file_size_bytes IS NULL OR file_size_bytes >= 0", name="ck_opportunity_document_file_size_nonnegative"),
        Index("uq_opportunity_document_source_dedupe_version", "source_opportunity_id", "deduplication_key", "document_version", unique=True,
              postgresql_where=text("source_opportunity_id IS NOT NULL AND deduplication_key IS NOT NULL"),
              sqlite_where=text("source_opportunity_id IS NOT NULL AND deduplication_key IS NOT NULL")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id"), index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    source_opportunity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    official_provider_document_id: Mapped[str | None] = mapped_column(String(500), nullable=True)
    official_purchase_url: Mapped[str | None] = mapped_column(String(1200), nullable=True)
    purchase_url_verified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    title: Mapped[str] = mapped_column(String(500))
    url: Mapped[str] = mapped_column(String(1200))
    document_type: Mapped[str | None] = mapped_column(String(100))
    document_category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_opportunity_url: Mapped[str | None] = mapped_column(String(1200), nullable=True)
    access_status: Mapped[str] = mapped_column(String(40), nullable=False, default="UNKNOWN")
    rights_status: Mapped[str] = mapped_column(String(40), nullable=False, default="UNVERIFIED")
    authentication_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    payment_required_for_document: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    participation_requirement: Mapped[str] = mapped_column(String(50), nullable=False, default="UNKNOWN")
    booklet_price_amount: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    link_verification_status: Mapped[str] = mapped_column(String(40), nullable=False, default="UNVERIFIED")
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_provenance_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    document_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    deduplication_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    supersedes_document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    publication_status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    # Booklet coverage phase 1 (migration 0029). Set once at publication; automation
    # never rewrites a published row (refresh state lives in OpportunityDocumentVerification).
    investor_access_level: Mapped[str | None] = mapped_column(String(30), nullable=True)
    file_content_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    published_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    source_candidate_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class OpportunityDocumentVerification(Base):
    """Refresh state for a published document, kept apart so re-verification never
    modifies the published row itself (no automatic overwrite or unpublish)."""
    __tablename__ = "opportunity_document_verifications"
    __table_args__ = (
        CheckConstraint("verification_state IN ('ACTIVE','CHANGED_PENDING_REVIEW','TEMPORARILY_UNREACHABLE','SUSPECTED_WITHDRAWN')", name="ck_document_verification_state"),
        CheckConstraint("definitive_failure_count >= 0", name="ck_document_verification_failures_nonnegative"),
    )
    document_id: Mapped[int] = mapped_column(ForeignKey("opportunity_documents.id", ondelete="RESTRICT"), primary_key=True)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_verification_result: Mapped[str | None] = mapped_column(String(50), nullable=True)
    verification_state: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")
    definitive_failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    first_definitive_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_observed_payload_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pending_review_candidate_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))

class DocumentCollectionRun(Base):
    """Durable, resumable execution record for the isolated document collector."""
    __tablename__ = "document_collection_runs"
    __table_args__ = (
        CheckConstraint("status IN ('RUNNING','COMPLETED','PARTIAL','FAILED','CANCELLED')", name="ck_doc_collection_run_status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    source_key: Mapped[str] = mapped_column(String(80), index=True)
    scope: Mapped[str] = mapped_column(String(40), default="ALLOWLIST")
    status: Mapped[str] = mapped_column(String(20), default="RUNNING", index=True)
    requested_count: Mapped[int] = mapped_column(Integer, default=0)
    processed_count: Mapped[int] = mapped_column(Integer, default=0)
    discovered_count: Mapped[int] = mapped_column(Integer, default=0)
    verified_count: Mapped[int] = mapped_column(Integer, default=0)
    ready_count: Mapped[int] = mapped_column(Integer, default=0)
    review_count: Mapped[int] = mapped_column(Integer, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0)
    temporary_failure_count: Mapped[int] = mapped_column(Integer, default=0)
    checkpoint_json: Mapped[dict] = mapped_column(JSON, default=dict)
    summary_json: Mapped[dict] = mapped_column(JSON, default=dict)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class DocumentCandidate(Base):
    """Private staging row; it is deliberately not part of public opportunity_documents."""
    __tablename__ = "document_collection_candidates"
    __table_args__ = (
        UniqueConstraint("source_opportunity_id", "identity_key", "document_version", name="uq_doc_candidate_source_identity_version"),
        CheckConstraint("verification_status IN ('DISCOVERED','EXTRACTED','IDENTITY_VERIFIED','ACCESS_VERIFIED','NEEDS_REVIEW','READY_FOR_APPROVAL','RESTRICTED','TEMPORARILY_UNREACHABLE','CHANGED','WITHDRAWAL_PROPOSED')", name="ck_doc_candidate_verification_status"),
        CheckConstraint("review_status IN ('PENDING','APPROVED','REJECTED')", name="ck_doc_candidate_review_status"),
        Index("ix_doc_candidate_review_status", "review_status", "verification_status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("document_collection_runs.id", ondelete="RESTRICT"), index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="RESTRICT"), index=True)
    source_opportunity_id: Mapped[int] = mapped_column(ForeignKey("source_opportunities.id", ondelete="RESTRICT"), index=True)
    opportunity_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id", ondelete="RESTRICT"), nullable=True, index=True)
    provider_opportunity_id: Mapped[str] = mapped_column(String(200), index=True)
    source_document_id: Mapped[str | None] = mapped_column(String(500), nullable=True)
    identity_key: Mapped[str] = mapped_column(String(64))
    document_version: Mapped[int] = mapped_column(Integer, default=1)
    original_title: Mapped[str] = mapped_column(String(500))
    document_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    document_category: Mapped[str] = mapped_column(String(50))
    document_scope: Mapped[str] = mapped_column(String(30), default="OPPORTUNITY")
    url: Mapped[str | None] = mapped_column(String(1200), nullable=True)
    source_opportunity_url: Mapped[str] = mapped_column(String(1200))
    official_purchase_url: Mapped[str | None] = mapped_column(String(1200), nullable=True)
    purchase_url_verified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    access_status: Mapped[str] = mapped_column(String(40), default="UNKNOWN")
    rights_status: Mapped[str] = mapped_column(String(40), default="UNVERIFIED")
    participation_requirement: Mapped[str] = mapped_column(String(50), default="UNKNOWN")
    authentication_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    payment_required_for_document: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    link_verification_status: Mapped[str] = mapped_column(String(40), default="UNVERIFIED")
    verification_status: Mapped[str] = mapped_column(String(40), default="DISCOVERED", index=True)
    review_status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    raw_amount: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    raw_currency: Mapped[str | None] = mapped_column(String(20), nullable=True)
    verified_amount: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    verified_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    publicly_displayable_price: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence_json: Mapped[dict] = mapped_column(JSON, default=dict)
    provenance_json: Mapped[dict] = mapped_column(JSON, default=dict)
    missing_evidence_json: Mapped[list] = mapped_column(JSON, default=list)
    source_payload_sha256: Mapped[str] = mapped_column(String(64))
    parser_version: Mapped[str] = mapped_column(String(80))
    collector_version: Mapped[str] = mapped_column(String(80))
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    # Booklet coverage phase 1 (migration 0029): machine-readable review routing.
    review_reason_codes: Mapped[list] = mapped_column(JSON, default=list)
    auto_publish_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

class DocumentVerificationEvent(Base):
    """Append-only application-level record of extraction, refresh and review evidence."""
    __tablename__ = "document_verification_events"
    __table_args__ = (
        Index("ix_doc_verification_candidate_created", "candidate_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("document_collection_runs.id", ondelete="RESTRICT"), nullable=True, index=True)
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("document_collection_candidates.id", ondelete="RESTRICT"), nullable=True, index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="RESTRICT"), index=True)
    source_opportunity_id: Mapped[int] = mapped_column(ForeignKey("source_opportunities.id", ondelete="RESTRICT"), index=True)
    event_type: Mapped[str] = mapped_column(String(50), index=True)
    outcome: Mapped[str] = mapped_column(String(50))
    evidence_json: Mapped[dict] = mapped_column(JSON, default=dict)
    before_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    after_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parser_version: Mapped[str] = mapped_column(String(80))
    collector_version: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)

class SystemEvent(Base):
    __tablename__ = "system_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_type: Mapped[str] = mapped_column(String(100), index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

class SystemSetting(Base):
    __tablename__ = "system_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(120), unique=True)
    value: Mapped[str] = mapped_column(Text)

class OpportunityConflict(Base):
    __tablename__ = "opportunity_data_conflicts"
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id"), index=True)
    field_name: Mapped[str] = mapped_column(String(100))
    conflict_type: Mapped[str] = mapped_column(String(40), default="FIELD_VALUE_CONFLICT")
    selected_value: Mapped[str] = mapped_column(Text)
    conflicting_value: Mapped[str] = mapped_column(Text)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    source_record_id: Mapped[int] = mapped_column(ForeignKey("source_opportunities.id"))
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(30), default="OPEN")

class MergeAudit(Base):
    __tablename__ = "opportunity_merge_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    merged_opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id"), index=True)
    target_opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id"), index=True)
    source_record_ids: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    merged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    merge_reason: Mapped[str | None] = mapped_column(Text)
    merge_evidence: Mapped[dict | None] = mapped_column(JSON)
    performed_by: Mapped[str | None] = mapped_column(String(200))
    target_before_json: Mapped[dict | None] = mapped_column(JSON)
    target_after_json: Mapped[dict | None] = mapped_column(JSON)
    source_history_ids: Mapped[list] = mapped_column(JSON, default=list)
    source_provenance_ids: Mapped[list] = mapped_column(JSON, default=list)
    source_conflict_ids: Mapped[list] = mapped_column(JSON, default=list)
    source_document_ids: Mapped[list] = mapped_column(JSON, default=list)
    merge_history_ids: Mapped[list] = mapped_column(JSON, default=list)

# Every account needs an explicit role from this list. There is deliberately no default: a missing role used to
# become "admin" silently (2026-12-10 security fix).
ALLOWED_USER_ROLES = ("admin", "analyst", "viewer")


USER_ROLE_KEY_PATTERN = __import__("re").compile(r"^[a-z][a-z0-9_-]{1,39}$")

def require_user_role(value):
    """A role is a key of the permissions matrix (app/permissions.py). The matrix decides which keys exist."""
    if not isinstance(value, str) or value == "investor" or not USER_ROLE_KEY_PATTERN.match(value):
        raise ValueError(f"user role must be one of the matrix role keys (lowercase), got {value!r}")
    return value


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(40))  # required, validated below (no default)
    password_hash: Mapped[str] = mapped_column(String(255), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    @validates("role")
    def _validate_role(self, key, value):
        return require_user_role(value)


@event.listens_for(User, "before_insert")
def _user_role_required_on_insert(mapper, connection, target):
    require_user_role(target.role)


class UserSession(Base):
    __tablename__ = "user_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(100), index=True)
    entity_type: Mapped[str | None] = mapped_column(String(100))
    entity_id: Mapped[str | None] = mapped_column(String(200))
    before_json: Mapped[dict | None] = mapped_column(JSON)
    after_json: Mapped[dict | None] = mapped_column(JSON)
    request_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

class AlertEvent(Base):
    __tablename__ = "alert_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    event_type: Mapped[str] = mapped_column(String(100), index=True)
    severity: Mapped[str] = mapped_column(String(20), index=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id"), nullable=True, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="OPEN", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    acknowledged_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notification_state: Mapped[str] = mapped_column(String(20), default="PENDING")
    notification_error: Mapped[str | None] = mapped_column(Text)


class OpportunityRelisting(Base):
    """A re-listing (إعادة طرح): the new Master is the same tender re-published after an earlier one.

    Stored as a relation only: nothing is merged. The new Master's detail shows the previous one
    (سبق طرحها (الموعد السابق: ...)). One row per (new, previous) pair.
    """
    __tablename__ = "opportunity_relisting"
    id: Mapped[int] = mapped_column(primary_key=True)
    new_master_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), index=True)
    previous_master_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), index=True)
    previous_deadline: Mapped[str | None] = mapped_column(String(40), nullable=True)
    evidence: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[str] = mapped_column(String(120))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("new_master_id", "previous_master_id", name="uq_opportunity_relisting_pair"),)


class OpportunityAuthoritySector(Base):
    """Authority sector (القطاع حسب تصنيف الهيئة), kept apart from the source sector: one row per Master.

    The source sector (Opportunity.sector) is never overwritten. `rule_id` is either a
    versioned classifier rule (R01...), a source-mapping id (SOURCE...), or an owner
    decision (OWNER-n) with `decided_by` naming the decision.
    """
    __tablename__ = "opportunity_authority_sector"
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), unique=True, index=True)
    sector: Mapped[str] = mapped_column(String(80))
    rule_id: Mapped[str] = mapped_column(String(40))
    decided_by: Mapped[str] = mapped_column(String(120))
    reason: Mapped[str] = mapped_column(Text, default="")
    classifier_version: Mapped[str] = mapped_column(String(40))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SourceReviewItem(Base):
    """Review before publish (new online sources): a record that would create a NEW Master waits here.

    Nothing public is created until an admin approves it. One row per (source, external id); the state moves in place.
    """
    __tablename__ = "source_review_items"
    __table_args__ = (UniqueConstraint("source_id", "external_id", name="uq_source_review_item_external"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    source_key: Mapped[str] = mapped_column(String(80))
    external_id: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    reason_code: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(String(500))
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None] = mapped_column(String(120))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    master_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id", ondelete="SET NULL"))


# ---- Investor accounts (migrations 0034 and 0035, approved 2026-12-10). Never stored in `users`. ----
class InvestorAccount(Base):
    __tablename__ = "investor_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    mobile: Mapped[str] = mapped_column(String(30))
    organization_name: Mapped[str | None] = mapped_column(String(300))
    password_hash: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(30), default="PENDING_VERIFICATION", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    last_visit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class InvestorSession(Base):
    __tablename__ = "investor_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    investor_id: Mapped[int] = mapped_column(ForeignKey("investor_accounts.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InvestorEmailToken(Base):
    __tablename__ = "investor_email_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    investor_id: Mapped[int] = mapped_column(ForeignKey("investor_accounts.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(20))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InvestorExportAudit(Base):
    __tablename__ = "investor_export_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    exported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    scope: Mapped[str] = mapped_column(String(40))
    export_format: Mapped[str] = mapped_column(String(10))
    filters_json: Mapped[dict] = mapped_column(JSON)
    row_count: Mapped[int] = mapped_column(Integer)


class QuestionnaireVersion(Base):
    __tablename__ = "questionnaire_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    version_no: Mapped[int] = mapped_column(Integer, unique=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class QuestionnaireQuestion(Base):
    __tablename__ = "questionnaire_questions"
    __table_args__ = (UniqueConstraint("version_id", "question_key", name="uq_questionnaire_question_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("questionnaire_versions.id", ondelete="CASCADE"), index=True)
    question_key: Mapped[str] = mapped_column(String(80))
    label_ar: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(12))
    matching_dimension: Mapped[str | None] = mapped_column(String(30))
    multi_select: Mapped[bool] = mapped_column(Boolean, default=False)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    position: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_required: Mapped[bool] = mapped_column(Boolean, default=False)


class QuestionnaireOption(Base):
    __tablename__ = "questionnaire_options"
    __table_args__ = (UniqueConstraint("question_id", "option_key", name="uq_questionnaire_option_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    question_id: Mapped[int] = mapped_column(ForeignKey("questionnaire_questions.id", ondelete="CASCADE"), index=True)
    option_key: Mapped[str] = mapped_column(String(80))
    label_ar: Mapped[str] = mapped_column(Text)
    maps_to: Mapped[str | None] = mapped_column(String(120))
    position: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class InvestorProfileAnswer(Base):
    __tablename__ = "investor_profile_answers"
    id: Mapped[int] = mapped_column(primary_key=True)
    investor_id: Mapped[int] = mapped_column(ForeignKey("investor_accounts.id", ondelete="CASCADE"))
    version_id: Mapped[int] = mapped_column(ForeignKey("questionnaire_versions.id"))
    question_key: Mapped[str] = mapped_column(String(80))
    option_key: Mapped[str | None] = mapped_column(String(80))
    free_text: Mapped[str | None] = mapped_column(Text)
    label_snapshot: Mapped[str | None] = mapped_column(Text)
    answered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PrivacyNoticeVersion(Base):
    __tablename__ = "privacy_notice_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    version_no: Mapped[int] = mapped_column(Integer, unique=True)
    body_ar: Mapped[str] = mapped_column(Text)
    is_placeholder: Mapped[bool] = mapped_column(Boolean, default=True)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class InvestorConsent(Base):
    __tablename__ = "investor_consents"
    id: Mapped[int] = mapped_column(primary_key=True)
    investor_id: Mapped[int] = mapped_column(ForeignKey("investor_accounts.id", ondelete="CASCADE"), index=True)
    notice_version_id: Mapped[int | None] = mapped_column(ForeignKey("privacy_notice_versions.id"))
    consent_type: Mapped[str] = mapped_column(String(30))
    granted: Mapped[bool] = mapped_column(Boolean)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InvestorDeletionRequest(Base):
    __tablename__ = "investor_deletion_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    investor_id: Mapped[int] = mapped_column(Integer, index=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InvestorFavourite(Base):
    """A saved opportunity in an investor's list ("قائمتي"). Only the owning investor can read or change it."""
    __tablename__ = "investor_favourites"
    __table_args__ = (UniqueConstraint("investor_id", "opportunity_id", name="uq_investor_favourite"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    investor_id: Mapped[int] = mapped_column(ForeignKey("investor_accounts.id", ondelete="CASCADE"), index=True)
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), index=True)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# Indexes that migrations 0014/0027/0035 create. They are declared here so that a fresh install
# (create_all from these models, see migrations/env.py) gets the same indexes as an upgraded database.
# Each name matches the migration exactly; the migrations guard their own creation by name.
Index("ix_opportunities_status_prod", Opportunity.__table__.c.status)
Index("ix_opportunities_sector_prod", Opportunity.__table__.c.sector)
Index("ix_opportunities_submission_deadline_prod", Opportunity.__table__.c.submission_deadline)
Index("ix_opportunities_created_at_prod", Opportunity.__table__.c.created_at)
Index("ix_opportunities_updated_at_prod", Opportunity.__table__.c.updated_at)
Index("ix_opportunities_title_trgm", Opportunity.__table__.c.normalized_title,
      postgresql_using="gin", postgresql_ops={"normalized_title": "gin_trgm_ops"})  # needs pg_trgm (see env.py)
Index("ix_source_opportunities_source_opportunity_id_prod", SourceOpportunity.__table__.c.source_opportunity_id)
Index("ix_opportunity_documents_source_opportunity_id", OpportunityDocument.__table__.c.source_opportunity_id)
Index("ix_opportunity_documents_publication_status", OpportunityDocument.__table__.c.publication_status)
Index("ix_investor_profile_answers_investor_version", InvestorProfileAnswer.__table__.c.investor_id,
      InvestorProfileAnswer.__table__.c.version_id)
