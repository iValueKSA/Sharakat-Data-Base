from __future__ import annotations
import asyncio, csv, io, os, json, logging, time, uuid
import hashlib, re
from urllib.parse import quote
from contextlib import asynccontextmanager
from datetime import datetime, timezone, date
from fastapi import FastAPI, Header, HTTPException, Query, Response, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, func, or_, and_, case, exists, text, cast, String, inspect as sa_inspect
from sqlalchemy.orm import selectinload
from .database import SessionLocal, engine
from .arabic_count import counted
from .schema_guard import verify_schema_revision
from .permissions import ADMIN_ROLE, ALL_PERMISSIONS, load_matrix, permission_for, role_keys, role_permissions, PERMISSIONS as PERMISSION_CATALOG, PERMISSION_HELP, save_matrix
from .models import Source, Opportunity, OpportunityDocument, SourceOpportunity, SourceObservation, OpportunityLocation, QualificationReview, ChangeHistory, SyncJob, SourceError, DuplicateCandidate, OpportunityConflict, FieldProvenance, SystemEvent, MergeAudit, LocationReview, TaxonomyMapping, SourceContentItem, SourceLimitation, ModonLocation, NcpProjectEvent, User, UserSession, AlertEvent, SystemSetting, AuditEvent, AssetFacilityType, OpportunityAssetFacilityType, SourceOpportunityDatasetMembership, GeographicReferenceDataset, GeographicReferenceUnit, SourceGeographicCoverage
from .service import seed_sources, sync_source, scheduler_loop
from .adapters import ADAPTERS, LOCATION_ACCEPTANCE_THRESHOLD
from .excel_export import build_opportunities_workbook, build_opportunities_workbook_write_only, export_timestamp
from .excel_export import export_city, export_sector, export_sub_activity, export_subsector, export_sources, export_booklet_price
from .export_storage import (ExportCapacityBusy, ExportFileTooLarge, ExportStorageUnavailable,
    LimitedFileWriter, TemporaryExportFileResponse, acquire_export_slot, create_export_directory,
    release_export_slot, remove_export_directory, MAX_XLSX_EXPORT_BYTES, MIN_FREE_DISK_BYTES)
from .merge import merge_candidate, undo_candidate
from . import strategy_structure
from .duplicate_review import compare_duplicate_candidate
from . import managed_settings
from .security import SESSION_COOKIE, SESSION_HOURS, allow_login_attempt, allow_rate, audit, hash_password, new_session, session_digest, user_for_session, utcnow, verify_password
from .filter_canonicalization import ACTIVITY_UNSPECIFIED_LABEL, MISSING_LABEL, SECTOR_UNSPECIFIED_LABEL, canonical_id, canonical_value, comparison_key, matching_values, option_labels, group_counts
from .standardization import OPPORTUNITY_TYPE_UNSPECIFIED_LABEL, INVESTMENT_MODEL_UNSPECIFIED_LABEL
from .authority_sector import AUTHORITY_SECTOR, authority_label_for
from .owner_entities import OWNER_ENTITY, canonical_owner_name
from .geography import AL_AHSA_GOVERNORATE, EASTERN_REGION, canonical_geography_identity, geography_identity_by_id, geography_key, resolve_master_geography
from .geographic_references import SCOPES as GEOGRAPHIC_SCOPES, evaluate_reference_readiness
from .geography_flags import geographic_feature_state
from .asset_display import display_asset_label
from .asset_facility_types import ASSET_FACILITY_TYPE_MISSING_ID, ASSET_FACILITY_TYPE_MISSING_LABEL
from .status_lifecycle import local_today
from .opportunity_kind import KIND_LABELS, KINDS, OPEN, OPEN_NO_DEADLINE_TEXT, TENDER, UNDATED_TEXT, UNVERIFIED_DEADLINE_TEXT, kind_condition, kind_for
from .archive_rule import ARCHIVE_VIEW_LABELS, archive_condition, resolve_archive_view
from .rcu_review_safety import rcu_conflict_source_value_is_promotable
from .availability import available_condition, is_available, review_condition
from .furas_duration import display_duration
from .status_filter import ADMIN_ONLY_GROUPS, AVAILABLE as STATUS_AVAILABLE, group_condition, is_group
from . import status_filter
from .models import OpportunityRelisting
from sqlalchemy import true as sql_true

def _available(today=None):
    return available_condition(today, archive=archive_condition)

def _deadline_range_conditions(after, before):
    """Inclusive deadline window over canonical YYYY-MM-DD values only.

    Same rule as deadline_distribution.deadline_bucket_key: a malformed stored value (e.g. 2026-13-01)
    never falls inside a window, so every dashboard bucket count equals the matching list count.
    """
    canonical = (Opportunity.submission_deadline.like("____-__-__")
                 & func.substr(Opportunity.submission_deadline, 6, 2).between("01", "12")
                 & func.substr(Opportunity.submission_deadline, 9, 2).between("01", "31"))
    conditions = []
    if after: conditions.append(canonical & (Opportunity.submission_deadline >= after))
    if before: conditions.append(canonical & (Opportunity.submission_deadline <= before))
    return conditions
from .deadline_distribution import ACTIVE_OPPORTUNITY_STATUSES, DEADLINE_BUCKETS, classify_deadline_population
from .source_links import best_first, export_link_text, opportunity_link, public_source_links, source_entry_link, resolve_preferred_source_link, resolve_source_link, scrub_internal_urls, scrub_internal_text, is_internal_url
from .documents import BOOKLET_FILTERS, document_json, investor_level_sql, not_superseded_sql, official_source_pages
from .booklet_price import FREE, PAID, NO_BOOKLET, UNKNOWN, PRICE_CLASS_LABELS_AR, price_by_master, public_price_for, public_rent_for
from .models import OpportunityDocumentVerification
from .models import DocumentCandidate, DocumentCollectionRun, DocumentVerificationEvent
from .document_collection.config import feature_flags as document_collection_feature_flags
from .link_status import dead_record_ids
from .document_collection.engine import approve_candidate as approve_staged_document_candidate, reject_candidate as reject_staged_document_candidate
from .document_collection.registry import capability_matrix as document_capability_matrix
from .review_lifecycle import reevaluate_open_conflicts
from .data_quality import evaluate_data_quality, latest_data_quality_run, data_quality_history
from contextvars import ContextVar
from datetime import timedelta
from pathlib import Path
from .paths import STATIC_DIR, INDEX_HTML

logger=logging.getLogger("app")
request_context: ContextVar[dict] = ContextVar("request_context", default={})
_request_count=0
_request_errors=0
_request_seconds=0.0

DATA_DIR=os.getenv("DATA_DIR","data")
PILOT_COHORT_PATH=Path(__file__).with_name("human_review_pilot_cohort.json")

class DocumentCandidateReviewPayload(BaseModel):
    model_config=ConfigDict(extra="forbid")
    reason:str=Field(min_length=8,max_length=1000)

def _load_human_review_pilot_cohort():
    try:
        payload=json.loads(PILOT_COHORT_PATH.read_text(encoding="utf-8"))
    except (OSError,ValueError) as exc:
        raise HTTPException(503,"تعذر تحميل عينة التجربة المجمدة.") from exc
    if not isinstance(payload,dict) or not isinstance(payload.get("cases"),list):
        raise HTTPException(503,"ملف عينة التجربة غير صالح.")
    return payload

def _validate_human_review_pilot_cohort(cohort:dict):
    """Validate the frozen cohort contract before the read endpoint builds navigation."""
    if not isinstance(cohort.get("pilot_id"),str) or not cohort["pilot_id"].strip() \
        or not isinstance(cohort.get("metrics_purpose"),str) or not cohort["metrics_purpose"].strip():
        raise HTTPException(503,"هوية عينة التجربة أو غرضها غير صالحة.")
    phase_counts=cohort.get("phase_counts")
    if not isinstance(phase_counts,dict) or any(
        not isinstance(phase_counts.get(phase),int) or isinstance(phase_counts.get(phase),bool) or phase_counts[phase]<0
        for phase in ("A","B")
    ):
        raise HTTPException(503,"عدادات مراحل عينة التجربة غير صالحة.")
    seen_keys=set();actual_counts={"A":0,"B":0}
    for index,item in enumerate(cohort["cases"]):
        if not isinstance(item,dict):
            raise HTTPException(503,f"عنصر التجربة رقم {index+1} غير صالح.")
        review_id=item.get("review_id");review_key=item.get("review_id_key")
        phase=item.get("phase");domain=item.get("type");sequence=item.get("pilot_sequence")
        if (not isinstance(review_id,int) or isinstance(review_id,bool) or review_id<1
            or not isinstance(review_key,str) or not review_key
            or not isinstance(domain,str) or not domain
            or review_key!=f"{domain}:{review_id}"
            or phase not in actual_counts
            or not isinstance(sequence,int) or isinstance(sequence,bool) or sequence<1
            or not isinstance(item.get("subtype"),str)):
            raise HTTPException(503,f"عقد عنصر التجربة رقم {index+1} غير مكتمل أو غير متسق.")
        if review_key in seen_keys:
            raise HTTPException(503,"تحتوي عينة التجربة على مرجع حالة مكرر.")
        seen_keys.add(review_key);actual_counts[phase]+=1
    if phase_counts!={"A":actual_counts["A"],"B":actual_counts["B"]}:
        raise HTTPException(503,"عدادات مراحل التجربة لا تطابق الحالات المجمدة.")
    return actual_counts

def _raw_dimension_values(db, column, dimension: str):
    """Distinct stored labels for one Master dimension; source rows are not read or changed."""
    return list(db.scalars(select(column).where(Opportunity.merged_into_id.is_(None)).distinct()).all())

def _area_groups(rows):
    """(authority sector, area) rows -> (sector, total area, master count), aggregated in Python."""
    groups={}
    for raw,area in rows:
        total,count=groups.get(raw,(0.0,0))
        groups[raw]=(total+float(area or 0),count+1)
    return [(raw,total,count) for raw,(total,count) in groups.items()]

def _count_pairs(values):
    """Count values in Python. Grouping by the authority-sector subquery is not valid SQL on PostgreSQL."""
    counts={}
    for value in values: counts[value]=counts.get(value,0)+1
    return list(counts.items())

OPTION_LAST_LABELS = ("غير محدد", "أخرى", "غير مصنف")

def _canonical_option_data(db, column, dimension: str, *, base=None):
    """Option labels, counts and ids over the displayed set (the default view), never 'قيمة مفقودة'.

    Each count is the number of displayed Masters that match that option alone, so selecting an option returns exactly
    that many Masters. Options with no displayed Master are dropped; the missing value is shown as 'غير محدد'.
    """
    condition=base if base is not None else _available()
    rows=_count_pairs(db.execute(select(column).where(Opportunity.merged_into_id.is_(None),condition)).scalars().all())
    count_by_id={};label_by_id={}
    for value,count in rows:
        identity=canonical_id(dimension,value);label=canonical_value(dimension,value)
        count_by_id[identity]=count_by_id.get(identity,0)+int(count);label_by_id[identity]=label
    counts={};option_ids={}
    for identity,label in label_by_id.items():
        shown="غير محدد" if label==MISSING_LABEL else label
        if count_by_id[identity]<=0: continue
        counts[shown]=counts.get(shown,0)+count_by_id[identity]
        option_ids.setdefault(shown,identity)
    # A filter whose only value is "غير محدد" has nothing to choose from, so it is hidden (empty list).
    if set(counts) <= {"غير محدد"}:
        counts={};option_ids={}
    labels=sorted(counts,key=lambda label:(label in OPTION_LAST_LABELS,-counts[label],comparison_key(label)))
    return labels,counts,option_ids

def _canonical_filter_condition(db, column, dimension: str, selected: str):
    values=matching_values(dimension,selected,_raw_dimension_values(db,column,dimension))
    predicates=[]
    if any(value is None for value in values): predicates.append(column.is_(None))
    present=[value for value in values if value is not None]
    if present: predicates.append(column.in_(present))
    if len(predicates)==1: return predicates[0]
    if predicates: return or_(*predicates)
    return column.in_([])

def _sector_values_filter_condition(db, encoded_values: str):
    """Filter a presentation group by its explicit canonical sector members."""
    if len(encoded_values) > 4000:
        raise HTTPException(422,"قائمة القطاعات المجمعة طويلة جدًا")
    try:
        values=json.loads(encoded_values)
    except (TypeError,ValueError):
        raise HTTPException(422,"قائمة القطاعات المجمعة غير صالحة")
    if not isinstance(values,list) or not values or len(values)>32 or any(not isinstance(value,str) or not value.strip() for value in values):
        raise HTTPException(422,"قائمة القطاعات المجمعة غير صالحة")
    predicates=[_canonical_filter_condition(db,AUTHORITY_SECTOR,"sector",value.strip()) for value in dict.fromkeys(values)]
    return or_(*predicates) if predicates else AUTHORITY_SECTOR.in_([])

def _sector_values_display_labels(db, encoded_values: str):
    try:
        selected=json.loads(encoded_values)
    except (TypeError,ValueError):
        return []
    raw_values=_raw_dimension_values(db,AUTHORITY_SECTOR,"sector")
    labels=[]
    for value in selected if isinstance(selected,list) else []:
        if not isinstance(value,str): continue
        for raw in matching_values("sector",value.strip(),raw_values):
            label=canonical_value("sector",raw)
            if label not in labels: labels.append(label)
    return labels


def _authority_sector_by_master(db, master_ids=None) -> dict:
    """Stored authority sector per Master (the list's sector). One query for a batch; all Masters when no ids are given."""
    from .models import OpportunityAuthoritySector
    statement = select(OpportunityAuthoritySector.opportunity_id, OpportunityAuthoritySector.sector)
    if master_ids is not None:
        if not master_ids: return {}
        statement = statement.where(OpportunityAuthoritySector.opportunity_id.in_(list(master_ids)))
    return {master: sector for master, sector in db.execute(statement).all()}

def _pending_location_reviews_by_master(db, master_ids=None):
    statement=(select(SourceOpportunity.master_opportunity_id,LocationReview.reason)
        .join(LocationReview,LocationReview.source_record_id==SourceOpportunity.id)
        .where(LocationReview.status=="PENDING",SourceOpportunity.master_opportunity_id.is_not(None),or_(
            LocationReview.reason.like("LOCATION_UNSPECIFIED:%"),
            LocationReview.reason.like("REGION_ONLY:%"),
            LocationReview.reason.like("COORDINATE_TEXT_CONFLICT:%"),
        )))
    if master_ids is not None:
        statement=statement.where(SourceOpportunity.master_opportunity_id.in_(master_ids or [-1]))
    pending={}
    for master_id,reason in db.execute(statement).all():
        pending.setdefault(master_id,reason or "")
    return pending


def _location_rows_for_hierarchy(db):
    rows=db.execute(select(Opportunity.id,Opportunity.city,Opportunity.district,Opportunity.location_confidence_score,Opportunity.manual_review_required)
        .where(Opportunity.merged_into_id.is_(None))).all()
    return rows,_pending_location_reviews_by_master(db,[row.id for row in rows])


def _source_location_values_by_master(db,master_ids=None):
    statement=(select(SourceOpportunity.master_opportunity_id,OpportunityLocation.location_name)
        .join(OpportunityLocation,OpportunityLocation.source_opportunity_id==SourceOpportunity.id)
        .where(SourceOpportunity.master_opportunity_id.is_not(None)))
    if master_ids is not None:
        statement=statement.where(SourceOpportunity.master_opportunity_id.in_(master_ids or [-1]))
    values={}
    for master_id,location_name in db.execute(statement).all():
        if location_name and location_name not in values.setdefault(master_id,[]):
            values[master_id].append(location_name)
    return values


def _location_identity_for_row(city, district):
    district_identity=canonical_geography_identity(district)
    if district_identity and district_identity["id"].startswith("al_ahsa_locality:"):
        return district_identity
    return canonical_geography_identity(city) or district_identity


def _location_filter_condition(db, selected):
    # The national platform population is defined by its current Master set,
    # not by the presence of a geography assignment.  All configured source
    # integrations are Saudi investment/public opportunity platforms; an
    # unknown location remains part of the national result.
    if str(selected).strip().casefold() in {"saudi_arabia", "sa"}:
        return Opportunity.merged_into_id.is_(None)
    # Keep the established Al-Ahsa quick-view slug, but make its result set
    # the same canonical set as the official governorate selector. Resolve
    # the external ID from the current public reference instead of baking an
    # administrative code into route validation.
    if str(selected).strip() == AL_AHSA_GOVERNORATE["id"]:
        dataset, readiness = _geographic_reference_readiness(db)
        if dataset is not None and readiness["ready"]:
            wanted = geography_key(AL_AHSA_GOVERNORATE["label"])
            parent_key = geography_key(EASTERN_REGION["label"])
            eastern_ids = set()
            for region in db.scalars(select(GeographicReferenceUnit).where(
                GeographicReferenceUnit.dataset_id == dataset.id,
                GeographicReferenceUnit.level == "region")):
                if any(geography_key(label) == parent_key for label in
                       [region.name_ar, region.name_en, *(region.aliases_json or [])] if label):
                    eastern_ids.add(region.external_id)
            matches = []
            for unit in db.scalars(select(GeographicReferenceUnit).where(
                GeographicReferenceUnit.dataset_id == dataset.id,
                GeographicReferenceUnit.level == "governorate",
                GeographicReferenceUnit.parent_external_id.in_(eastern_ids))):
                labels = [unit.name_ar, unit.name_en, *(unit.aliases_json or [])]
                if any(geography_key(label) == wanted for label in labels if label):
                    matches.append(unit)
            if len(matches) == 1:
                return _geographic_unit_filter_condition(db, "governorate", matches[0].external_id)
    selected_geo=geography_identity_by_id(selected) if selected in {AL_AHSA_GOVERNORATE["id"],EASTERN_REGION["id"],"saudi_arabia"} or str(selected).startswith("al_ahsa_locality:") else canonical_geography_identity(selected)
    if not selected_geo:
        location_value=func.coalesce(func.nullif(Opportunity.district,""),func.nullif(Opportunity.city,""),"غير محدد")
        condition=_canonical_filter_condition(db,location_value,"location",selected)
        eligible=and_(Opportunity.location_confidence_score>=LOCATION_ACCEPTANCE_THRESHOLD,Opportunity.manual_review_required.is_(False),~Opportunity.id.in_(select(SourceOpportunity.master_opportunity_id).join(LocationReview,LocationReview.source_record_id==SourceOpportunity.id).where(LocationReview.status=="PENDING",SourceOpportunity.master_opportunity_id.is_not(None))))
        return and_(condition,eligible)

    rows,pending=_location_rows_for_hierarchy(db)
    source_locations=_source_location_values_by_master(db,[row.id for row in rows])
    selected_full=geography_identity_by_id(selected_geo["id"])
    if not selected_full:
        return Opportunity.id.in_([])
    matches=[]
    for row in rows:
        if row.id in pending or row.manual_review_required or float(row.location_confidence_score or 0)<LOCATION_ACCEPTANCE_THRESHOLD:
            continue
        identity=_location_identity_for_row(row.city,row.district)
        full=geography_identity_by_id(identity["id"]) if identity else None
        match=False
        if full:
            if selected_full.get("locality_id"):
                match=full.get("locality_id")==selected_full.get("locality_id")
            elif selected_full.get("governorate_id"):
                match=full.get("governorate_id")==selected_full.get("governorate_id")
            elif selected_full.get("region_id") and selected_full.get("governorate_id") is None:
                match=full.get("region_id")==selected_full.get("region_id")
            elif selected_full.get("country_id") and selected_full.get("region_id") is None:
                match=full.get("country_id")==selected_full.get("country_id")
            else:
                match=identity["id"]==selected_geo["id"]
        if not match:
            for raw_location in source_locations.get(row.id,[]):
                source_identity=canonical_geography_identity(raw_location)
                source_full=geography_identity_by_id(source_identity["id"]) if source_identity else None
                if not source_full:
                    continue
                if selected_full.get("locality_id"):
                    match=source_full.get("locality_id")==selected_full.get("locality_id")
                elif selected_full.get("governorate_id"):
                    match=source_full.get("governorate_id")==selected_full.get("governorate_id")
                elif selected_full.get("region_id") and selected_full.get("governorate_id") is None:
                    match=source_full.get("region_id")==selected_full.get("region_id")
                elif selected_full.get("country_id") and selected_full.get("region_id") is None:
                    match=source_full.get("country_id")==selected_full.get("country_id")
                else:
                    match=source_identity["id"]==selected_geo["id"]
                if match:
                    break
        if match:
            matches.append(row.id)
    return Opportunity.id.in_(matches or [-1])


def _location_option_data(db):
    rows,pending=_location_rows_for_hierarchy(db)
    source_locations=_source_location_values_by_master(db,[row.id for row in rows])
    counts={};ids={};labels=set();hierarchy=[];governorate_masters=set();locality_masters={}
    for row in rows:
        if row.id in pending or row.manual_review_required or float(row.location_confidence_score or 0)<LOCATION_ACCEPTANCE_THRESHOLD:
            continue
        identity=_location_identity_for_row(row.city,row.district)
        full=geography_identity_by_id(identity["id"]) if identity else None
        if full and full.get("governorate_id"):
            governorate_masters.add(row.id)
            if full.get("locality_id"):
                label=identity["label"]
                labels.add(label);ids[label]=identity["id"];locality_masters.setdefault(label,set()).add(row.id)
        for raw_location in source_locations.get(row.id,[]):
            source_identity=canonical_geography_identity(raw_location)
            source_full=geography_identity_by_id(source_identity["id"]) if source_identity else None
            if source_full and source_full.get("governorate_id"):
                governorate_masters.add(row.id)
                if source_full.get("locality_id"):
                    label=source_identity["label"]
                    labels.add(label);ids[label]=source_identity["id"];locality_masters.setdefault(label,set()).add(row.id)
    counts.update({label:len(master_ids) for label,master_ids in locality_masters.items()})
    governorate_count=len(governorate_masters)
    parent_id=AL_AHSA_GOVERNORATE["id"];parent_label=AL_AHSA_GOVERNORATE["label"]
    counts[parent_label]=governorate_count;ids[parent_label]=parent_id;labels.add(parent_label)
    hierarchy.append({"id":"saudi_arabia","label":"المملكة العربية السعودية","parent_id":None,"level":"country"})
    hierarchy.append({"id":EASTERN_REGION["id"],"label":EASTERN_REGION["label"],"parent_id":"saudi_arabia","level":"region"})
    hierarchy.append({"id":parent_id,"label":parent_label,"parent_id":EASTERN_REGION["id"],"level":"governorate","count":governorate_count})
    for label in sorted(labels-{parent_label},key=comparison_key):
        identity=geography_identity_by_id(ids[label])
        if identity and identity.get("locality_id"):
            hierarchy.append({"id":identity["id"],"label":label,"parent_id":parent_id,"level":"locality","count":counts[label]})
    return sorted(labels,key=comparison_key),counts,ids,hierarchy


def _confirmed_location_master_ids(db):
    rows,pending=_location_rows_for_hierarchy(db)
    source_locations=_source_location_values_by_master(db,[row.id for row in rows])
    confirmed=[]
    for row in rows:
        if row.id in pending or row.manual_review_required or float(row.location_confidence_score or 0)<LOCATION_ACCEPTANCE_THRESHOLD:
            continue
        identity=_location_identity_for_row(row.city,row.district)
        full=geography_identity_by_id(identity["id"]) if identity else None
        source_in_governorate=any((identity:=canonical_geography_identity(place)) and (geography_identity_by_id(identity["id"]) or {}).get("governorate_id") for place in source_locations.get(row.id,[]))
        if (full and full.get("governorate_id")) or source_in_governorate:
            confirmed.append(row.id)
    return confirmed


def _export_geographic_reference_cache(db, opportunities_or_reference_ids):
    """Load the small reference subset used by an export in bounded queries."""
    values=list(opportunities_or_reference_ids)
    reference_ids={
        getattr(value,"geography_reference_unit_id",value)
        for value in values
        if getattr(value,"geography_reference_unit_id",value) is not None
    }
    if not reference_ids:
        return {},{}
    units={unit.id:unit for unit in db.scalars(select(GeographicReferenceUnit).where(
        GeographicReferenceUnit.id.in_(reference_ids))).all()}
    parent_ids={unit.parent_id for unit in units.values() if unit.parent_id}
    if parent_ids:
        units.update({unit.id:unit for unit in db.scalars(select(GeographicReferenceUnit).where(
            GeographicReferenceUnit.id.in_(parent_ids))).all()})
    dataset_ids={unit.dataset_id for unit in units.values()}
    datasets={dataset.id:dataset for dataset in db.scalars(select(GeographicReferenceDataset).where(
        GeographicReferenceDataset.id.in_(dataset_ids))).all()} if dataset_ids else {}
    return units,datasets


def _opportunity_geography(db,o,pending=None,source_locations_by_master=None,
                            reference_units=None,reference_datasets=None):
    pending=pending if pending is not None else _pending_location_reviews_by_master(db,[o.id])
    reason=pending.get(o.id)
    status=None
    if reason:
        status="REGION_ONLY" if reason.startswith("REGION_ONLY") else "LOCATION_UNSPECIFIED" if reason.startswith("LOCATION_UNSPECIFIED") else "LOCATION_REVIEW_REQUIRED"
    elif o.manual_review_required:
        status="LOCATION_REVIEW_REQUIRED";reason="الموقع محدد للمراجعة اليدوية في سجل الفرصة."
    elif float(o.location_confidence_score or 0)<LOCATION_ACCEPTANCE_THRESHOLD:
        status="LOCATION_REVIEW_REQUIRED";reason="درجة ثقة تحديد الموقع أقل من حد القبول الحالي."
    geo=resolve_master_geography(o.city,o.district,status=status,reason=reason)
    reference_unit=(reference_units.get(o.geography_reference_unit_id) if reference_units is not None
                    else db.get(GeographicReferenceUnit,o.geography_reference_unit_id)) if o.geography_reference_unit_id else None
    reference_dataset=(reference_datasets.get(reference_unit.dataset_id) if reference_datasets is not None
                       else db.get(GeographicReferenceDataset,reference_unit.dataset_id)) if reference_unit else None
    evidence=o.geography_evidence_json if isinstance(o.geography_evidence_json,dict) else {}
    evidence_matches=bool(
        not reason
        and not o.manual_review_required
        and float(o.location_confidence_score or 0)>=LOCATION_ACCEPTANCE_THRESHOLD
        and not geo.get("confirmed")
        and reference_unit
        and reference_unit.level=="governorate"
        and reference_dataset
        and reference_dataset.is_current
        and (reference_dataset.coverage_json or {}).get("governorate") is True
        and evidence.get("verification_method")=="EXACT_PARENT_SCOPED_ADMIN_LABEL"
        and evidence.get("reference_dataset_key")==reference_dataset.dataset_key
        and evidence.get("reference_version")==reference_dataset.version
        and evidence.get("reference_sha256")==reference_dataset.content_sha256
        and evidence.get("unit_level")==reference_unit.level
        and str(evidence.get("unit_external_id"))==reference_unit.external_id
        and evidence.get("parent_region_external_id")==reference_unit.parent_external_id
        and evidence.get("raw_source_location_preserved") is True
        and any(record.id==evidence.get("source_record_id")
                and record.source_opportunity_id==evidence.get("source_opportunity_id")
                and record.source.source_key==evidence.get("source_key")
                for record in o.source_records)
    )
    if evidence_matches:
        governorate_identity=canonical_geography_identity(reference_unit.name_ar)
        parent_unit=((reference_units.get(reference_unit.parent_id) if reference_units is not None
                      else db.get(GeographicReferenceUnit,reference_unit.parent_id)) if reference_unit.parent_id else None)
        region_identity=canonical_geography_identity(parent_unit.name_ar) if parent_unit else None
        governorate_id=governorate_identity["id"] if governorate_identity else reference_unit.external_id
        governorate_label=governorate_identity["label"] if governorate_identity else reference_unit.name_ar
        region_id=region_identity["id"] if region_identity else (parent_unit.external_id if parent_unit else None)
        region_label=region_identity["label"] if region_identity else (parent_unit.name_ar if parent_unit else None)
        geo.update({
            "status":"CONFIRMED","confirmed":True,"reason":None,
            "country_id":"saudi_arabia","country":"المملكة العربية السعودية","country_code":"SA",
            "region_id":region_id,"region":region_label,
            "governorate_id":governorate_id,"governorate":governorate_label,
            "locality_id":None,"locality":None,
        })
    source_locations=(source_locations_by_master if source_locations_by_master is not None else _source_location_values_by_master(db,[o.id])).get(o.id,[])
    geo["source_locations"]=source_locations
    source_geographies=[]
    for raw_location in source_locations:
        identity=canonical_geography_identity(raw_location)
        full=geography_identity_by_id(identity["id"]) if identity else None
        if identity and full:
            source_geographies.append({"raw":raw_location,**identity,"country_id":full.get("country_id"),"country":full.get("country"),"region_id":full.get("region_id"),"region":full.get("region"),"governorate_id":full.get("governorate_id"),"governorate":full.get("governorate"),"locality_id":full.get("locality_id"),"locality":full.get("locality")})
    geo["source_geographies"]=source_geographies
    if (not reason and not o.manual_review_required and float(o.location_confidence_score or 0)>=LOCATION_ACCEPTANCE_THRESHOLD
            and not geo.get("confirmed") and any(item.get("governorate_id")==AL_AHSA_GOVERNORATE["id"] for item in source_geographies)):
        parent=geography_identity_by_id(AL_AHSA_GOVERNORATE["id"])
        geo.update({key:parent.get(key) for key in ("country_id","country","country_code","region_id","region","governorate_id","governorate")})
        geo["confirmed"]=True;geo["status"]="CONFIRMED";geo["reason"]="مصدر رسمي يذكر الأحساء ضمن مواقع الفرصة المتعددة."
        geo["multi_location_scope"]="MULTI_LOCATION"
    if geo["status"]=="REGION_ONLY":
        geo["status"]="LOCATION_REVIEW_REQUIRED";geo["confirmed"]=False
    geo["review_required"]=not geo["confirmed"]
    geo["status_ar"]={"CONFIRMED":"موقع مؤكد","LOCATION_UNSPECIFIED":"الموقع غير محدد","LOCATION_REVIEW_REQUIRED":"الموقع قيد المراجعة"}.get(geo["status"],"الموقع غير محدد")
    if geo["confirmed"]:
        geo["display_location"]=geo.get("locality") or canonical_value("location",o.city) or geo.get("governorate")
    else:
        geo["display_location"]="غير محدد" if geo["status"]=="LOCATION_UNSPECIFIED" else "قيد المراجعة"
    geo["scope"]=o.geographic_scope
    geo["evidence"]=o.geography_evidence_json
    geo["coordinate_provenance"]=o.coordinate_provenance_json
    if geo["confirmed"] and not geo.get("locality"):
        city_label=canonical_value("location",o.city)
        if city_label and geography_key(city_label) not in {geography_key("غير محدد"),geography_key("غير معروف")}:
            geo["display_location"]=city_label
        else:
            geo["display_location"]=geo.get("governorate")
    geo["reference_unit"]=(
        {"level":reference_unit.level,"external_id":reference_unit.external_id,"name_ar":reference_unit.name_ar,
         "name_en":reference_unit.name_en,"dataset_id":reference_unit.dataset_id} if reference_unit else None)
    return geo


def _asset_facility_type_options(db):
    """Asset/facility-type options and counts over the displayed set (the default view), one count per Master."""
    displayed = and_(Opportunity.merged_into_id.is_(None), _available())
    total = db.scalar(select(func.count(Opportunity.id)).where(displayed)) or 0
    rows = db.execute(
        select(AssetFacilityType.canonical_id, AssetFacilityType.label_ar, func.count(func.distinct(OpportunityAssetFacilityType.opportunity_id)))
        .join(OpportunityAssetFacilityType, OpportunityAssetFacilityType.canonical_id == AssetFacilityType.canonical_id)
        .join(Opportunity, Opportunity.id == OpportunityAssetFacilityType.opportunity_id)
        .where(AssetFacilityType.active.is_(True), displayed)
        .group_by(AssetFacilityType.canonical_id, AssetFacilityType.label_ar)
        .order_by(AssetFacilityType.label_ar)
    ).all()
    labels = [label for _, label, count in rows if count]
    counts = {label: int(count) for _, label, count in rows}
    ids = {label: canonical_id for canonical_id, label, _ in rows}
    assigned = db.scalar(select(func.count(func.distinct(OpportunityAssetFacilityType.opportunity_id))).join(Opportunity, Opportunity.id == OpportunityAssetFacilityType.opportunity_id).where(displayed)) or 0
    missing = max(0, int(total) - int(assigned))
    if missing:
        labels.append(ASSET_FACILITY_TYPE_MISSING_LABEL)
        counts[ASSET_FACILITY_TYPE_MISSING_LABEL] = missing
        ids[ASSET_FACILITY_TYPE_MISSING_LABEL] = ASSET_FACILITY_TYPE_MISSING_ID
    return labels, counts, ids


def _asset_facility_type_filter_condition(db, selected: str):
    rows = db.execute(select(AssetFacilityType.canonical_id, AssetFacilityType.label_ar).where(AssetFacilityType.active.is_(True))).all()
    by_id = {identifier: label for identifier, label in rows}
    by_label = {label: identifier for identifier, label in rows}
    if selected in {ASSET_FACILITY_TYPE_MISSING_ID, ASSET_FACILITY_TYPE_MISSING_LABEL}:
        return ~exists(select(1).where(OpportunityAssetFacilityType.opportunity_id == Opportunity.id))
    canonical_id = selected if selected in by_id else by_label.get(selected)
    if not canonical_id:
        return Opportunity.id.in_([])
    return exists(select(1).where(OpportunityAssetFacilityType.opportunity_id == Opportunity.id, OpportunityAssetFacilityType.canonical_id == canonical_id))


_TECHNICAL_TAXONOMY_HISTORY_VALUES = {
    comparison_key(value) for value in (
        "PPP_PROJECT", "PPP_PROJECT_ANNOUNCEMENT", "LEASE_OPPORTUNITY",
        "COMMERCIAL_FACILITY_OPPORTUNITY", "INVESTMENT_OPPORTUNITY",
        "GENERAL_ANNOUNCEMENT", "INVESTMENT_ANNOUNCEMENT",
        "INVESTMENT_SECTOR_INFORMATION", "STRATEGIC_PROJECT",
        "WASTE_SECTOR_INVESTMENT", "TemporaryRental", "TempRental",
    )
}


def _business_history_value(value):
    """Avoid exposing source enum tokens from legacy audit values in business UI."""
    if value is not None and comparison_key(value) in _TECHNICAL_TAXONOMY_HISTORY_VALUES:
        return "قيمة غير معتمدة"
    return value

ACTIVE_STATUSES = list(ACTIVE_OPPORTUNITY_STATUSES)
ACTIVE_EXCLUDED_STATUSES = ["ملغاة", "ملغي", "منتهية", "منتهي", "تم الترسية", "أزيلت من المصدر", "REMOVED_FROM_SOURCE", "EXPIRED", "CANCELLED", "AWARDED", "DELETED_FROM_SOURCE", "حالة غير معروفة", "غير محددة", "قيد مراجعة الحالة"]
HISTORICAL_STATUSES = ["منتهية", "منتهي", "ملغاة", "ملغي", "تمت الترسية", "تم الترسية", "أزيلت من المصدر", "REMOVED_FROM_SOURCE", "EXPIRED", "CANCELLED", "AWARDED", "DELETED_FROM_SOURCE"]


def _geographic_reference_readiness(db):
    required_tables=("geographic_reference_datasets","geographic_reference_units")
    if not all(sa_inspect(db.connection()).has_table(name) for name in required_tables):
        return None, {"ready":False,"reasons":["reference_schema_missing"],
                      "counts_by_level":{"region":0,"governorate":0,"city":0}}
    datasets=db.scalars(select(GeographicReferenceDataset).where(
        GeographicReferenceDataset.is_current.is_(True))
        .order_by(GeographicReferenceDataset.imported_at.desc(),GeographicReferenceDataset.id.desc())).all()
    for dataset in datasets:
        provenance=dataset.provenance_json or {}
        units=db.scalars(select(GeographicReferenceUnit).where(
            GeographicReferenceUnit.dataset_id==dataset.id).order_by(GeographicReferenceUnit.level,
                                                                       GeographicReferenceUnit.external_id)).all()
        unit_rows=[]
        for unit in units:
            row={"level":unit.level,"external_id":unit.external_id,"parent_external_id":unit.parent_external_id,
                 "name_ar":unit.name_ar,"source_record":unit.source_record_json}
            if unit.name_en is not None: row["name_en"]=unit.name_en
            if unit.aliases_json: row["aliases"]=unit.aliases_json
            if unit.geometry_json is not None: row["geometry"]=unit.geometry_json
            unit_rows.append(row)
        metadata={
            "dataset_key":dataset.dataset_key,"version":dataset.version,"operator":dataset.operator,
            "source_url":dataset.source_url,
            "public_access_verified":provenance.get("public_access_verified") is True,
            "source_authority_verified":provenance.get("source_authority_verified") is True,
            "stable_external_ids":provenance.get("stable_external_ids_verified") is True,
            "parent_relationships_verified":provenance.get("parent_relationships_verified") is True,
            "completeness_verified":provenance.get("completeness_verified") is True,
            "effective_date":dataset.effective_date,"content_sha256":dataset.content_sha256,
            "coverage_by_level":dataset.coverage_json or {},"expected_counts":provenance.get("expected_counts") or {},
            "test_only":provenance.get("test_only") is True,
        }
        readiness=evaluate_reference_readiness(metadata,unit_rows,is_current=dataset.is_current)
        if readiness["ready"]:
            return dataset,readiness
        if provenance.get("test_only") is not True:
            return dataset,readiness
    return None, {"ready":False,"reasons":["no_verified_reference"],
                  "counts_by_level":{"region":0,"governorate":0,"city":0}}


def _geographic_feature_state(db):
    _,readiness=_geographic_reference_readiness(db)
    return readiness,geographic_feature_state(readiness["ready"])


def _geographic_unit_filter_condition(db, level:str, external_id:str):
    dataset,readiness=_geographic_reference_readiness(db)
    # Data filters and reference selectors are usable for API/export validation
    # while the user-facing national UI remains disabled.
    if dataset is None or not readiness["ready"]:
        raise HTTPException(422,"المرجع الجغرافي الوطني غير جاهز.")
    if level=="city" and not readiness["counts_by_level"].get("city"):
        raise HTTPException(422,"مرجع المدن غير متاح؛ يمكن استخدام مرشحات المنطقة والمحافظة.")
    if (dataset.coverage_json or {}).get(level) is not True:
        raise HTTPException(422,"المرجع الجغرافي لهذا المستوى غير مكتمل أو غير معتمد للاستخدام.")
    canonical_external_id = "SA" if level=="country" and str(external_id).strip().casefold() in {"sa", "saudi_arabia"} else external_id
    unit=db.scalar(select(GeographicReferenceUnit).where(GeographicReferenceUnit.dataset_id==dataset.id,
        GeographicReferenceUnit.level==level,GeographicReferenceUnit.external_id==canonical_external_id))
    if unit is None:
        raise HTTPException(422,"المعرّف الجغرافي غير موجود في الإصدار المعتمد.")
    if level=="country":
        return Opportunity.merged_into_id.is_(None)
    descendants={unit.id};frontier={unit.id}
    while frontier:
        children=set(db.scalars(select(GeographicReferenceUnit.id).where(
            GeographicReferenceUnit.dataset_id==dataset.id,GeographicReferenceUnit.parent_id.in_(frontier))).all())
        frontier=children-descendants;descendants.update(frontier)
    source_location_match=exists(select(1).select_from(OpportunityLocation).join(SourceOpportunity,
        SourceOpportunity.id==OpportunityLocation.source_opportunity_id).where(
        SourceOpportunity.master_opportunity_id==Opportunity.id,
        OpportunityLocation.geography_reference_unit_id.in_(descendants)))
    return and_(Opportunity.geographic_scope!="NATIONWIDE",
        or_(Opportunity.geography_reference_unit_id.in_(descendants),source_location_match))


def _geography_master_membership_counts(db, dataset_id:int, units:list[GeographicReferenceUnit]):
    """Count distinct current Masters at each canonical unit, including descendant memberships.

    This mirrors the Region/Governorate selector predicate without deriving locations from text,
    coordinates, or source ownership. The sets also prevent duplicate source locations from
    inflating option counts.
    """
    units_by_id={unit.id:unit for unit in units}
    region_members={};governorate_members={};city_members={}
    predicates=(Opportunity.merged_into_id.is_(None),Opportunity.geographic_scope!="NATIONWIDE")
    direct_rows=db.execute(select(Opportunity.id,Opportunity.geography_reference_unit_id).where(
        *predicates,Opportunity.geography_reference_unit_id.in_(units_by_id))).all()
    source_rows=db.execute(select(Opportunity.id,OpportunityLocation.geography_reference_unit_id)
        .join(SourceOpportunity,SourceOpportunity.id==OpportunityLocation.source_opportunity_id)
        .join(Opportunity,Opportunity.id==SourceOpportunity.master_opportunity_id)
        .where(*predicates,SourceOpportunity.master_opportunity_id.is_not(None),
               OpportunityLocation.geography_reference_unit_id.in_(units_by_id))).all()
    memberships=set(direct_rows)|set(source_rows)
    for master_id,unit_id in memberships:
        unit=units_by_id.get(unit_id)
        while unit is not None:
            if unit.level=="region": region_members.setdefault(unit.external_id,set()).add(master_id)
            elif unit.level=="governorate": governorate_members.setdefault(unit.external_id,set()).add(master_id)
            elif unit.level=="city": city_members.setdefault(unit.external_id,set()).add(master_id)
            unit=units_by_id.get(unit.parent_id)
    return {"region":{key:len(value) for key,value in region_members.items()},
            "governorate":{key:len(value) for key,value in governorate_members.items()},
            "city":{key:len(value) for key,value in city_members.items()}}


# Arabic search normalization, applied identically to the query (Python) and the columns (SQL):
# alef variants -> ا, ة -> ه, ى -> ي, tashkeel and tatweel removed, case-insensitive.
_SEARCH_FOLD=(("أ","ا"),("إ","ا"),("آ","ا"),("ٱ","ا"),("ة","ه"),("ى","ي"))
_SEARCH_STRIP=("ً","ٌ","ٍ","َ","ُ","ِ","ّ","ْ","ـ")
_SEARCH_TOKEN=re.compile(r"[\w؀-ۿ]+",re.UNICODE)


def normalize_search_text(value:str|None)->str:
    text=(value or "").casefold()
    for source,target in _SEARCH_FOLD: text=text.replace(source,target)
    for mark in _SEARCH_STRIP: text=text.replace(mark,"")
    return text


def search_tokens(q:str|None)->list[str]:
    """Meaningful tokens of a query: punctuation, brackets, quotes and ellipses are separators."""
    tokens=[token for token in _SEARCH_TOKEN.findall(normalize_search_text(q)) if len(token)>=2 or token.isdigit()]
    return list(dict.fromkeys(tokens))[:12]


def _normalized_column(column):
    expression=func.lower(func.coalesce(column,""))
    for source,target in _SEARCH_FOLD: expression=func.replace(expression,source,target)
    for mark in _SEARCH_STRIP: expression=func.replace(expression,mark,"")
    return expression


def _opportunity_search_condition(q):
    tokens=search_tokens(q)
    if not tokens:
        return None
    columns=[_normalized_column(column) for column in (Opportunity.title_ar,Opportunity.reference_number,
             Opportunity.location_description,Opportunity.opportunity_owner)]
    # Every meaningful token must appear in at least one searchable field (any order).
    return and_(*[or_(*[column.like(f"%{token}%") for column in columns]) for token in tokens])


def _archive_view():
    """Archive bucket for this request; public/viewer callers are always limited to current opportunities."""
    context=request_context.get()
    try:
        return resolve_archive_view((context.get("user") or {}).get("role"),context.get("archive"))
    except ValueError:
        raise HTTPException(422,"عرض الأرشيف غير مدعوم")


def _archive_visibility_condition():
    # The current view is the one definition of "available" (app/availability.py); archive views are unchanged.
    view=_archive_view()
    return _available() if view=="current" else archive_condition(view)


def _archive_basis():
    view=_archive_view()
    return {"archive_view":view,"count_basis":ARCHIVE_VIEW_LABELS[view]}


OPPORTUNITY_TYPE_NONE_PARAM = "__none__"   # reserved URL/API value for the opportunity type "غير محدد"

def _opportunity_filter_conditions(db, *, q="", sector="", activity="", sub_activity="", status="", owner="", source="", location="", opportunity_type="", investment_model="", asset_facility_type="", subsector="", lifecycle="", country_id="", region_id="", governorate_id="", city_id="", geographic_scope="", kind="", booklet="", price_class="", relisted="", status_scope_all=False):
    # status_scope_all: an admin/analyst status group (منتهية, أزيلت، ...) is listed across archive views.
    conditions=[Opportunity.merged_into_id.is_(None),(sql_true() if status_scope_all else _archive_visibility_condition())]
    if geographic_scope:
        normalized_scope={"LOCATION_UNSPECIFIED":"UNSPECIFIED",
                          "MULTIPLE_LOCATIONS":"MULTIPLE_VERIFIED_LOCATIONS"}.get(geographic_scope,geographic_scope)
        if normalized_scope not in GEOGRAPHIC_SCOPES:
            raise HTTPException(422,"نطاق الموقع الجغرافي غير صالح.")
        conditions.append(Opportunity.geographic_scope==normalized_scope)
    selected_locality=geography_identity_by_id(location) if str(location).startswith("al_ahsa_locality:") else None
    for level,identifier in (("country",country_id),("region",region_id),("governorate",governorate_id),("city",city_id)):
        if identifier:
            # The retained Al-Ahsa locality quick filter predates the national
            # reference assignments. Its canonical locality identity already
            # implies its Region/Governorate, while some existing Masters are
            # represented only in one of those two geographic layers.
            # Avoid intersecting those equivalent predicates against separate
            # assignment tables; still apply a parent filter when it conflicts.
            parent_label=(selected_locality or {}).get({"country":"country","region":"region","governorate":"governorate"}.get(level,""))
            if parent_label and level in {"country","region","governorate"}:
                dataset,readiness=_geographic_reference_readiness(db)
                unit=db.scalar(select(GeographicReferenceUnit).where(
                    GeographicReferenceUnit.dataset_id==dataset.id,
                    GeographicReferenceUnit.level==level,
                    GeographicReferenceUnit.external_id==identifier)) if dataset and readiness["ready"] else None
                labels=[unit.name_ar,unit.name_en,*(unit.aliases_json or [])] if unit else []
                if any(geography_key(label)==geography_key(parent_label) for label in labels if label):
                    continue
            conditions.append(_geographic_unit_filter_condition(db,level,identifier))
    search_condition=_opportunity_search_condition(q)
    if search_condition is not None:
        conditions.append(search_condition)
    if sector: conditions.append(_canonical_filter_condition(db,AUTHORITY_SECTOR,"sector",sector))
    if activity: conditions.append(_canonical_filter_condition(db,Opportunity.activity,"activity",activity))
    if sub_activity: conditions.append(_canonical_filter_condition(db,Opportunity.sub_activity,"sub_activity",sub_activity))
    if status: conditions.append(group_condition(db,status) if is_group(status) else _canonical_filter_condition(db,Opportunity.status,"status",status))
    if relisted: conditions.append(Opportunity.id.in_(select(OpportunityRelisting.new_master_id)))
    if source:
        conditions.append(Opportunity.id.in_(select(SourceOpportunity.master_opportunity_id).join(Source,Source.id==SourceOpportunity.source_id).where(Source.source_key==source,SourceOpportunity.master_opportunity_id.is_not(None))))
    if owner: conditions.append(_canonical_filter_condition(db,OWNER_ENTITY,"owner",owner))
    if subsector: conditions.append(_canonical_filter_condition(db,Opportunity.subsector,"subsector",subsector))
    if location:
        conditions.append(_location_filter_condition(db,location))
    # The reserved value __none__ selects the "غير محدد" (no type) group: the same identity the option list and the counts use.
    if opportunity_type == OPPORTUNITY_TYPE_NONE_PARAM: opportunity_type = "opportunity_type:missing"
    if opportunity_type: conditions.append(_canonical_filter_condition(db,Opportunity.opportunity_type,"opportunity_type",opportunity_type))
    if investment_model: conditions.append(_canonical_filter_condition(db,Opportunity.investment_model,"investment_model",investment_model))
    if asset_facility_type: conditions.append(_asset_facility_type_filter_condition(db,asset_facility_type))
    if lifecycle == "active": conditions.append(_available())
    elif lifecycle == "historical": conditions.append(Opportunity.status.in_(HISTORICAL_STATUSES))
    elif lifecycle: raise HTTPException(422,"نطاق الحالة غير مدعوم")
    if kind:
        if kind not in KINDS: raise HTTPException(422,"نوع الفرصة غير مدعوم")
        conditions.append(kind_condition(kind,Opportunity,SourceOpportunity,Source))
    if booklet:
        if booklet not in BOOKLET_FILTERS: raise HTTPException(422,"قيمة مرشح الكراسة غير صالحة")
        conditions.append(Opportunity.id.in_(_published_booklet_opportunities(BOOKLET_FILTERS[booklet])))
    if price_class:
        conditions.append(_price_class_condition(db, price_class))
    return conditions


def _deadline_status_conditions(db, deadline_status: str, *, today=None):
    """Return active Master predicates for the governed deadline drill-down."""
    if not deadline_status:
        return []
    if deadline_status != "without_reliable_deadline":
        raise HTTPException(422,"حالة الموعد غير مدعومة")
    as_of=today or local_today()
    rows=db.execute(select(Opportunity.id,Opportunity.submission_deadline).where(
        Opportunity.merged_into_id.is_(None),_available(as_of))).all()
    classified=classify_deadline_population(rows,as_of)
    reliable_ids={master_id for key,ids in classified.items() if key!="no_deadline" for master_id in ids}
    conditions=[_available(as_of)]
    if reliable_ids:
        conditions.append(Opportunity.id.not_in(reliable_ids))
    return conditions


def _period_start(period: str):
    if period not in {"", "all", "30d", "90d", "365d"}:
        raise HTTPException(422,"الفترة الزمنية غير مدعومة")
    return {"30d":datetime.now(timezone.utc)-timedelta(days=30),"90d":datetime.now(timezone.utc)-timedelta(days=90),"365d":datetime.now(timezone.utc)-timedelta(days=365)}.get(period)

def _geojson_contains(geometry: dict, longitude: float, latitude: float) -> bool:
    """Return whether a WGS84 point falls inside a GeoJSON Polygon or MultiPolygon."""
    if not isinstance(geometry, dict): return False
    polygons = [geometry.get("coordinates")] if geometry.get("type") == "Polygon" else geometry.get("coordinates", []) if geometry.get("type") == "MultiPolygon" else []
    def in_ring(ring):
        inside = False
        if not isinstance(ring, list) or len(ring) < 4: return False
        previous = ring[-1]
        for current in ring:
            try: x1, y1 = float(previous[0]), float(previous[1]); x2, y2 = float(current[0]), float(current[1])
            except (TypeError, ValueError, IndexError): previous = current; continue
            if ((y1 > latitude) != (y2 > latitude)) and longitude < (x2-x1)*(latitude-y1)/(y2-y1)+x1: inside = not inside
            previous = current
        return inside
    for polygon in polygons:
        if not polygon or not in_ring(polygon[0]): continue
        if not any(in_ring(hole) for hole in polygon[1:]): return True
    return False

def _alahsa_boundary_geometry():
    path=os.path.join(os.path.dirname(__file__),"static","geo","alahsa-governorate.geojson")
    try:
        with open(path,encoding="utf-8") as boundary_file: collection=json.load(boundary_file)
        return (collection.get("features") or [{}])[0].get("geometry") or {}
    except (OSError,ValueError,AttributeError):
        logger.exception("Unable to load the local Al-Ahsa boundary")
        return {}

def validate_forwarded_allow_ips(value: str) -> str:
    trusted=[item.strip() for item in value.split(",") if item.strip()]
    if not trusted or "*" in trusted:
        raise RuntimeError("Staging and production require explicit trusted proxy IPs or CIDRs in FORWARDED_ALLOW_IPS")
    return ",".join(trusted)

def spreadsheet_safe(value):
    # Every export cell (XLSX and CSV) passes here: an internal CMS/API address is removed from the cell (owner rule, 2026-12-17).
    if isinstance(value,str) and is_internal_url(value): value=scrub_internal_text(value)
    if isinstance(value,str) and value.lstrip(" \t\r\n").startswith(("=","+","-","@")):
        return "'"+value
    return value
@asynccontextmanager
async def lifespan(app:FastAPI):
    environment=os.getenv("ENVIRONMENT",os.getenv("ENV","development")).lower()
    production=environment=="production"
    protected=environment in ("production","staging")
    database_url=os.getenv("DATABASE_URL","")
    if protected and (not database_url.startswith(("postgresql://","postgresql+psycopg://")) or "sqlite" in database_url.lower()):
        raise RuntimeError("Staging and production require PostgreSQL via DATABASE_URL")
    if protected and not os.getenv("SECRET_KEY"):
        raise RuntimeError("Staging and production require an externally supplied SECRET_KEY")
    if environment=="local_user" and not os.getenv("SECRET_KEY"):
        # Without it, sessions would be signed with the public development constant.
        raise RuntimeError("local_user requires SECRET_KEY; run the platform installer to generate one")
    if protected and not os.getenv("REDIS_URL"):
        raise RuntimeError("Staging and production require Redis for jobs and distributed locks")
    if protected:
        validate_forwarded_allow_ips(os.getenv("FORWARDED_ALLOW_IPS", ""))
    if protected and not os.getenv("PUBLIC_BASE_URL","").startswith("https://"):
        raise RuntimeError("Staging and production PUBLIC_BASE_URL must use HTTPS")
    if protected and (not os.getenv("CORS_ORIGINS") or "*" in os.getenv("CORS_ORIGINS","")):
        raise RuntimeError("Staging and production CORS_ORIGINS must contain explicit origins")
    if protected and os.getenv("BOOTSTRAP_ADMIN_PASSWORD") and len(os.getenv("BOOTSTRAP_ADMIN_PASSWORD",""))<12:
        raise RuntimeError("Initial administrator password must contain at least 12 characters")
    # No implicit schema changes in any mode: the schema must already be at the code's
    # migration head (explicit, backup-gated `migrate`). Otherwise refuse to start.
    verify_schema_revision(engine)
    with SessionLocal() as db: seed_sources(db)
    task=None
    if not protected and os.getenv("SYNC_ON_STARTUP","false").lower()=="true": task=asyncio.create_task(scheduler_loop())
    bootstrap_password=os.getenv("BOOTSTRAP_ADMIN_PASSWORD")
    bootstrap_email=os.getenv("BOOTSTRAP_ADMIN_EMAIL")
    if bootstrap_password and bootstrap_email:
        with SessionLocal() as db:
            ensure_bootstrap_admin(db,bootstrap_email,bootstrap_password)
    # Self-healing at startup: a sync left RUNNING by a process that died or was suspended is abandoned now (database only).
    from .sync_guard import mark_stale_jobs
    try:
        await asyncio.to_thread(mark_stale_jobs)
    except Exception as error:  # noqa: BLE001 - startup must not fail on the sweep
        print(f'stale-job sweep at startup failed: {type(error).__name__}', flush=True)
    # The deployed version is recorded once, here at start (checkout files + Alembic revision). Never per request.
    from . import build_info, system_monitor
    try:
        with SessionLocal() as db:
            revisions = system_monitor._alembic_revisions(db)
        build_info.record_at_start(alembic_revisions=revisions)
    except Exception:  # noqa: BLE001 - startup must not fail on the version record; the page shows «غير معروف»
        build_info.record_at_start()
    # Published runtime only: make the managed settings equal app/managed/ before serving; busy sync is retried.
    if managed_settings.is_published():
        try:
            result = managed_settings.startup_sync(SessionLocal)
            print(f"managed settings at start: {result.get('status')}", flush=True)
            if result.get("status") == "busy":
                managed_settings.start_retry_thread(SessionLocal)
        except Exception as error:  # noqa: BLE001 - reported in the log; the page shows the mismatch
            print(f"managed settings sync failed: {type(error).__name__}", flush=True)
        # The release self-check runs by itself a few minutes after the start (read only; result in the logs folder).
        import threading as _threading, subprocess as _subprocess, sys as _sys
        def _auto_release_check():
            try:
                _subprocess.run([_sys.executable, "-m", "sharakat_runtime", "verify-release", "--auto"],
                                cwd=str(Path(__file__).resolve().parents[1]), timeout=3600,
                                stdout=_subprocess.DEVNULL, stderr=_subprocess.DEVNULL)
            except Exception:  # noqa: BLE001 - the check reports itself; a failure to start it is only logged
                print("release check could not start", flush=True)
        _threading.Timer(180, _auto_release_check).start()
    yield
    if task: task.cancel()

app=FastAPI(title="Al-Ahsa Investment Opportunities Intelligence Platform",version="0.1.0",lifespan=lifespan)
app.mount("/static",StaticFiles(directory=STATIC_DIR),name="static")
allowed_origins=[x.strip() for x in os.getenv("CORS_ORIGINS","").split(",") if x.strip()]
if allowed_origins: app.add_middleware(CORSMiddleware,allow_origins=allowed_origins,allow_credentials=True,allow_methods=["GET","POST","PATCH","PUT","DELETE"],allow_headers=["Content-Type","X-Request-ID"])

@app.middleware("http")
async def selfcheck_get_only(request:Request,call_next):
    # Release-check sessions (app/selfcheck.py) may only read: every other method is refused.
    from . import selfcheck
    if selfcheck.is_selfcheck(request.cookies.get(SESSION_COOKIE)) and request.method not in ("GET","HEAD","OPTIONS"):
        return JSONResponse({"detail":selfcheck.MESSAGE_GET_ONLY},status_code=403)
    return await call_next(request)

@app.get("/api/runtime-mode")
def runtime_mode_status():
    """Public and read only: whether this runtime is the published copy (managed settings are read only here)."""
    from . import managed_settings as _managed
    return {"published": _managed.is_published(), "mode": _managed.mode_label(),
            "message": _managed.READ_ONLY_MESSAGE if _managed.is_published() else ""}

@app.exception_handler(Exception)
async def safe_unhandled_error(request:Request,exc:Exception):
    logger.exception("Unhandled API error",extra={"request_id":request_context.get().get("correlation_id"),"path":request.url.path})
    protected=os.getenv("ENVIRONMENT",os.getenv("ENV","development")).lower() in ("production","staging")
    detail="Internal server error" if protected else str(exc)
    return JSONResponse({"detail":detail,"request_id":request_context.get().get("correlation_id")},status_code=500)

@app.exception_handler(RequestValidationError)
async def safe_validation_error(request:Request,exc:RequestValidationError):
    if request.url.path=="/api/auth/change-password":
        return JSONResponse({"detail":"بيانات تغيير كلمة المرور غير مكتملة أو غير صالحة"},status_code=422)
    return await request_validation_exception_handler(request,exc)

# Frontend revalidation, as the removed nginx did with `location / { expires -1; ... }`:
# nginx turns a negative `expires` into "Expires: <now - 1s>" plus "Cache-Control: no-cache",
# and only adds them to these response codes. Without them browsers may keep serving a
# previous UI from heuristic caching after a frontend-only update.
NGINX_EXPIRES_STATUSES=frozenset({200,201,204,206,301,302,303,304,307,308})
def is_frontend_path(path:str)->bool:
    return path=="/" or path=="/index.html" or path.startswith("/static/")
def frontend_no_cache_headers(now:datetime|None=None)->dict[str,str]:
    from email.utils import format_datetime
    moment=(now or datetime.now(timezone.utc))-timedelta(seconds=1)
    return {"Expires":format_datetime(moment.astimezone(timezone.utc),usegmt=True),"Cache-Control":"no-cache"}

@app.middleware("http")
async def _audit_origin_middleware(request:Request,call_next):
    """Tags every audit event written while this request runs with its route, method and client (editor or script)."""
    from .audit_origin import origin_from_request, origin_set
    with origin_set(origin_from_request(request)):
        return await call_next(request)

@app.middleware("http")
async def scrub_internal_addresses(request:Request,call_next):
    """Owner rule (2026-12-17): no response shows a CMS or API address (/backend/, /wp-json/, wp-admin). Backstop for every
    JSON response; the shared link rule (app/source_links.py) already keeps them out of the link fields."""
    response=await call_next(request)
    if "application/json" not in response.headers.get("content-type",""): return response
    body=b"".join([chunk async for chunk in response.body_iterator])
    lowered=body.lower()
    if not any(marker in lowered for marker in (b"/backend/",b"/wp-json/",b"wp-admin",b"/sectors-opportunities/")):
        return Response(content=body,status_code=response.status_code,headers={k:v for k,v in response.headers.items() if k.lower()!="content-length"},media_type=response.media_type)
    try: data=json.loads(body)
    except ValueError: return Response(content=body,status_code=response.status_code,media_type=response.media_type)
    cleaned=json.dumps(scrub_internal_urls(data),ensure_ascii=False).encode("utf-8")
    return Response(content=cleaned,status_code=response.status_code,headers={k:v for k,v in response.headers.items() if k.lower() not in ("content-length","content-type")},media_type=response.media_type)

@app.middleware("http")
async def security_and_correlation(request:Request,call_next):
    global _request_count,_request_errors,_request_seconds
    correlation_id=request.headers.get("X-Request-ID") or str(uuid.uuid4())
    identity=user_for_session(request.cookies.get(SESSION_COOKIE))
    context_token=request_context.set({"correlation_id":correlation_id,"user":identity,"path":request.url.path,"method":request.method,
                                       "archive":request.query_params.get("archive",""),"client_host":(request.client.host if request.client else "")})
    started=time.perf_counter();status=500
    try:
        body_limit=os.getenv("MAX_REQUEST_BODY_BYTES","")
        if body_limit.isdigit():
            # Same limit nginx enforced (client_max_body_size) when it fronted the API.
            try: declared=int(request.headers.get("content-length") or 0)
            except ValueError: declared=0
            if declared>int(body_limit):
                status=413
                return Response(content='{"detail":"Request body too large"}',media_type="application/json",status_code=413)
        protected=request.url.path.startswith("/api/admin/") and request.method in ("POST","PATCH","PUT","DELETE") or request.url.path.startswith("/api/export.")
        if protected:
            address=request.client.host if request.client else "unknown"
            # Signed-in users are counted per account, so several people (or QA roles) behind one address do not share a bucket.
            subject=f"user:{identity['id']}" if identity and identity.get("id") else f"ip:{address}"
            if not allow_rate(f"{subject}:{request.url.path}",120 if request.url.path.startswith("/api/export.") else 40,60):
                status=429
                return Response(content='{"detail":"Rate limit exceeded"}',media_type="application/json",status_code=429)
        response=await call_next(request);status=response.status_code
        response.headers["X-Request-ID"]=correlation_id
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Content-Security-Policy"]="default-src 'self'; img-src 'self' data: https:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
        if os.getenv("ENVIRONMENT",os.getenv("ENV","development")).lower() in ("production","staging"): response.headers["Strict-Transport-Security"]="max-age=31536000; includeSubDomains"
        if is_frontend_path(request.url.path) and status in NGINX_EXPIRES_STATUSES:
            response.headers.update(frontend_no_cache_headers())
        if request.url.path.startswith("/api/admin/") and request.method in ("POST","PATCH","PUT","DELETE") and status<400:
            try:
                with SessionLocal() as db:
                    user_id=(identity or {}).get("id")
                    audit(db,"ADMIN_ACTION",user_id,"http",request.url.path,after={"method":request.method,"status":status},metadata={"request_id":correlation_id,"ip":request.client.host if request.client else None})
                    db.commit()
            except Exception:
                logger.exception("Failed to persist administrative audit event")
        return response
    finally:
        elapsed=time.perf_counter()-started;_request_count+=1;_request_seconds+=elapsed
        if status>=400:_request_errors+=1
        logger.info(json.dumps({"timestamp":datetime.now(timezone.utc).isoformat(),"level":"INFO","service":"api","request_id":correlation_id,"user_id":(identity or {}).get("id"),"event":"http_request","method":request.method,"path":request.url.path,"status":status,"duration_seconds":round(elapsed,4)},ensure_ascii=False))
        request_context.reset(context_token)

def ensure_bootstrap_admin(db,email:str,password:str)->bool:
    """Create the initial administrator once. The role is explicit: accounts never default to a role.

    Returns True when an account was created, False when the email already exists (nothing is changed).
    """
    if db.scalar(select(User).where(User.email==email.lower())): return False
    db.add(User(email=email.lower(),display_name="Administrator",role="admin",password_hash=hash_password(password),
                is_active=True,created_at=utcnow()))
    db.commit()
    return True

def _current_matrix():
    """The stored role matrix, read once per request (a save takes effect on the next request)."""
    ctx=request_context.get()
    cached=ctx.get("_matrix") if "correlation_id" in ctx else None
    if cached is not None: return cached
    with SessionLocal() as db: matrix=load_matrix(db)
    if "correlation_id" in ctx: ctx["_matrix"]=matrix
    return matrix

def role_has(role:str|None,permission:str)->bool:
    """True when `role` holds `permission`. The locked admin holds every permission; admin_token is the configured token."""
    if role in (ADMIN_ROLE,"admin_token"): return True
    if not role: return False
    return permission in role_permissions(role,_current_matrix())

def requester_has(permission:str)->bool:
    user=request_context.get().get("user") or {}
    return bool(user) and role_has(user.get("role"),permission)

def admin_auth(token:str|None):
    identity=request_context.get().get("user")
    # local_user is the persistent operational install, not a trusted implicit
    # identity. Keep its session/RBAC boundary fail-closed while retaining the
    # development/test admin-token fallback.
    protected=os.getenv("ENVIRONMENT",os.getenv("ENV","development")).lower() in ("production","staging","local_user")
    path=request_context.get().get("path","")
    if identity:
        if identity.get("role")==ADMIN_ROLE: return identity
        ctx=request_context.get()
        needed=permission_for(ctx.get("method"),ctx.get("path"))
        if needed and role_has(identity.get("role"),needed): return identity
        raise HTTPException(403,"Insufficient permissions")
    if protected: raise HTTPException(401,"Authentication required")
    expected=os.getenv("ADMIN_TOKEN","")
    if expected:
        if token!=expected: raise HTTPException(401,"رمز الإدارة غير صحيح")
        return None
    # No session and no admin token: refuse unless the explicit local development fallback applies.
    if dev_auth_fallback_allowed(): return {"id":None,"role":"admin","actor":DEV_FALLBACK_ACTOR}
    raise HTTPException(401,"Authentication required")

DEV_FALLBACK_ACTOR="system:dev-fallback"
DEV_FALLBACK_OPT_IN="SHARAKAT_DEV_AUTH_FALLBACK"
LOOPBACK_HOSTS=("127.0.0.1","::1")

def dev_auth_fallback_allowed():
    """Anonymous admin access exists only for a local developer who opted in explicitly.

    All of these must hold: the explicit opt-in variable, a development/test environment
    (never production, staging or the native local_user runtime), no ADMIN_TOKEN, and a
    loopback client address.
    """
    if os.getenv(DEV_FALLBACK_OPT_IN,"")!="1": return False
    if os.getenv("ENVIRONMENT",os.getenv("ENV","development")).lower() not in ("development","test"): return False
    if os.getenv("ADMIN_TOKEN",""): return False
    client=request_context.get().get("client_host","")
    return client in LOOPBACK_HOSTS

def review_write_auth(token:str|None):
    """Require an authenticated reviewer or a configured admin token for decisions."""
    identity=admin_auth(token)
    if identity:
        if identity.get("role") not in ("admin","analyst"):
            raise HTTPException(403,"Insufficient permissions")
        return identity
    expected=os.getenv("ADMIN_TOKEN","")
    if not expected or token!=expected:
        raise HTTPException(401,"Authentication required for review decisions")
    return {"id":None,"role":"admin_token","display_name":"Configured admin token"}


def _candidate_access_level(candidate:DocumentCandidate):
    """Investor access level the candidate would have (same rule as the publication gate); None if unverified."""
    from .document_collection.access import derive_investor_access_level
    evidence=candidate.evidence_json if isinstance(candidate.evidence_json,dict) else {}
    return derive_investor_access_level(candidate,evidence)[0]

def _document_candidate_response(candidate:DocumentCandidate, source:Source|None=None, master:Opportunity|None=None):
    return {"id":candidate.id,"run_id":candidate.run_id,"source_id":candidate.source_id,
        "source_key":source.source_key if source else None,"source_name":source.source_name_ar if source else None,
        "source_opportunity_id":candidate.source_opportunity_id,"provider_opportunity_id":candidate.provider_opportunity_id,
        "opportunity_id":candidate.opportunity_id,"master_canonical_id":master.canonical_id if master else None,
        "master_title":master.title_ar if master else None,"created_at":dt(candidate.created_at),
        "investor_access_level":_candidate_access_level(candidate),
        "source_document_id":candidate.source_document_id,"document_version":candidate.document_version,
        "title":candidate.original_title,"document_type":candidate.document_type,
        "document_category":candidate.document_category,"document_scope":candidate.document_scope,
        "url":candidate.url,"source_opportunity_url":candidate.source_opportunity_url,
        "official_purchase_url":candidate.official_purchase_url,"purchase_url_verified":candidate.purchase_url_verified,
        "access_status":candidate.access_status,"rights_status":candidate.rights_status,
        "participation_requirement":candidate.participation_requirement,
        "authentication_required":candidate.authentication_required,
        "payment_required_for_document":candidate.payment_required_for_document,
        "link_verification_status":candidate.link_verification_status,
        "verification_status":candidate.verification_status,"review_status":candidate.review_status,
        "raw_amount":float(candidate.raw_amount) if candidate.raw_amount is not None else None,
        "raw_currency":candidate.raw_currency,
        "verified_amount":float(candidate.verified_amount) if candidate.verified_amount is not None else None,
        "verified_currency":candidate.verified_currency,"publicly_displayable_price":candidate.publicly_displayable_price,
        "evidence":candidate.evidence_json,"provenance":candidate.provenance_json,
        "missing_evidence":candidate.missing_evidence_json,"source_payload_sha256":candidate.source_payload_sha256,
        "parser_version":candidate.parser_version,"collector_version":candidate.collector_version,
        "last_verified_at":dt(candidate.last_verified_at),"last_seen_at":dt(candidate.last_seen_at),
        "failure_count":candidate.failure_count,
        "review_reason_codes":list(candidate.review_reason_codes or []),"auto_publish_status":candidate.auto_publish_status}


@app.get("/api/admin/document-collection/capabilities")
def document_collection_capabilities(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        keys=[value for (value,) in db.execute(select(Source.source_key).order_by(Source.source_key)).all()]
    flags=document_collection_feature_flags()
    return {"scheduling_configured":False,
        "flags":{"engine":flags.engine,"manual_collection":flags.manual_collection,
            "scheduled_collection":flags.scheduled_collection,"candidate_staging":flags.candidate_staging,
            "automatic_approval":flags.automatic_approval,"automatic_publication":flags.automatic_publication},
        "capabilities":document_capability_matrix(keys)}


@app.get("/api/admin/document-collection/candidates")
def document_collection_candidates(verification_status:str|None=None,review_status:str|None=None,
                                  source_key:str|None=None,reason_code:str|None=None,access_level:str|None=None,
                                  limit:int=Query(50,ge=1,le=200),
                                  offset:int=Query(0,ge=0),x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    if access_level and access_level not in {"DIRECT_DOWNLOAD","PURCHASE_REQUIRED","OFFICIAL_PAGE_ONLY","NONE"}:
        raise HTTPException(422,"Unsupported access level")
    allowed_verification={"DISCOVERED","EXTRACTED","IDENTITY_VERIFIED","ACCESS_VERIFIED","NEEDS_REVIEW",
        "READY_FOR_APPROVAL","RESTRICTED","TEMPORARILY_UNREACHABLE","CHANGED","WITHDRAWAL_PROPOSED"}
    if verification_status and verification_status not in allowed_verification:
        raise HTTPException(422,"Unsupported verification status")
    if review_status and review_status not in {"PENDING","APPROVED","REJECTED"}:
        raise HTTPException(422,"Unsupported review status")
    with SessionLocal() as db:
        query=select(DocumentCandidate).join(Source,Source.id==DocumentCandidate.source_id)
        if verification_status:query=query.where(DocumentCandidate.verification_status==verification_status)
        if review_status:query=query.where(DocumentCandidate.review_status==review_status)
        if source_key:query=query.where(Source.source_key==source_key)
        if reason_code:
            from .document_collection.publication import REASON_CODES
            if reason_code not in REASON_CODES:raise HTTPException(422,"Unsupported review reason code")
            # JSON array membership, portable across PostgreSQL and SQLite.
            query=query.where(func.coalesce(cast(DocumentCandidate.review_reason_codes,String),"").like(f'%"{reason_code}"%'))
        ordered=query.order_by(DocumentCandidate.updated_at.desc(),DocumentCandidate.id.desc())
        if access_level:
            # The access level is derived from evidence, not a column: filter in Python, then page.
            wanted=None if access_level=="NONE" else access_level
            matching=[c for c in db.scalars(ordered).all() if _candidate_access_level(c)==wanted]
            total=len(matching);candidates=matching[offset:offset+limit]
        else:
            total=db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
            candidates=db.scalars(ordered.offset(offset).limit(limit)).all()
        items=[_document_candidate_response(candidate,db.get(Source,candidate.source_id),
            db.get(Opportunity,candidate.opportunity_id) if candidate.opportunity_id else None) for candidate in candidates]
        return {"items":items,"total":total,"limit":limit,"offset":offset}


@app.get("/api/admin/document-collection/candidates/{candidate_id}/history")
def document_collection_candidate_history(candidate_id:int,x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        if db.get(DocumentCandidate,candidate_id) is None:raise HTTPException(404,"Document candidate not found")
        events=db.scalars(select(DocumentVerificationEvent).where(
            DocumentVerificationEvent.candidate_id==candidate_id).order_by(DocumentVerificationEvent.created_at,
                DocumentVerificationEvent.id)).all()
        return {"candidate_id":candidate_id,"events":[{"id":event.id,"run_id":event.run_id,
            "event_type":event.event_type,"outcome":event.outcome,"evidence":event.evidence_json,
            "before_sha256":event.before_sha256,"after_sha256":event.after_sha256,
            "parser_version":event.parser_version,"collector_version":event.collector_version,
            "created_at":dt(event.created_at)} for event in events]}


@app.get("/api/admin/document-collection/runs/{run_id}")
def document_collection_run(run_id:int,x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        run=db.get(DocumentCollectionRun,run_id)
        if run is None:raise HTTPException(404,"Document collection run not found")
        return {"run_id":run.id,"source_key":run.source_key,"scope":run.scope,"status":run.status,
            "requested":run.requested_count,"processed":run.processed_count,"discovered":run.discovered_count,
            "verified":run.verified_count,"ready_for_approval":run.ready_count,"review_required":run.review_count,
            "rejected":run.rejected_count,"duplicates_prevented":run.duplicate_count,
            "temporary_failures":run.temporary_failure_count,"checkpoint":run.checkpoint_json,
            "summary":run.summary_json,"error_summary":run.error_summary,
            "started_at":dt(run.started_at),"finished_at":dt(run.finished_at)}


@app.get("/api/admin/source-review-items")
def list_source_review_items(status:str="PENDING",limit:int=100,x_admin_token:str|None=Header(default=None)):
    """Review before publish: staged records of the new online sources (nothing here is public)."""
    review_write_auth(x_admin_token)
    from .models import SourceReviewItem
    from .new_sources import REVIEW_SOURCE_KEYS, auto_publish_enabled
    with SessionLocal() as db:
        rows=db.scalars(select(SourceReviewItem).where(SourceReviewItem.status==status.upper())
                        .order_by(SourceReviewItem.first_seen_at.desc()).limit(max(1,min(limit,500)))).all()
        return {"status":status.upper(),
            "auto_publish":{key:auto_publish_enabled(db,key) for key in REVIEW_SOURCE_KEYS},
            "items":[{"id":row.id,"source_key":row.source_key,"external_id":row.external_id,
            "title":row.title,"reason_code":row.reason_code,"status":row.status,"url":(row.payload_json or {}).get("url"),
            "owner":(row.payload_json or {}).get("owner"),"location":(row.payload_json or {}).get("location"),
            "deadline":(row.payload_json or {}).get("deadline"),
            # Why this item may already exist: collected when it was staged (app/new_sources.py duplicate_evidence).
            "duplicate_evidence":(row.payload_json or {}).get("duplicate_evidence") or [],
            "first_seen_at":row.first_seen_at.isoformat() if row.first_seen_at else None,"master_id":row.master_id} for row in rows]}

class SourceReviewApprovePayload(BaseModel):
    model_config=ConfigDict(extra="forbid")
    reason:str|None=Field(default=None,max_length=1000)

@app.post("/api/admin/source-review-items/{item_id}/approve")
def approve_source_review_item(item_id:int,payload:SourceReviewApprovePayload,x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    from .new_sources import approve_review_item
    with SessionLocal() as db:
        try:
            return approve_review_item(db,item_id,actor_id=(identity or {}).get("id"),
                actor_role=(identity or {}).get("role","admin_token"),reason=(payload.reason or None))
        except LookupError as exc:raise HTTPException(404,str(exc)) from exc
        except ValueError as exc:raise HTTPException(409,str(exc)) from exc

@app.post("/api/admin/source-review-items/{item_id}/reject")
def reject_source_review_item(item_id:int,payload:DocumentCandidateReviewPayload,x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    from .new_sources import reject_review_item
    with SessionLocal() as db:
        try:
            return reject_review_item(db,item_id,actor_id=(identity or {}).get("id"),
                actor_role=(identity or {}).get("role","admin_token"),reason=payload.reason or "")
        except LookupError as exc:raise HTTPException(404,str(exc)) from exc
        except ValueError as exc:raise HTTPException(409,str(exc)) from exc

@app.post("/api/admin/source-auto-publish/{source_key}")
def set_source_auto_publish(source_key:str,enabled:bool,x_admin_token:str|None=Header(default=None)):
    """The admin switch 'نشر تلقائي' per source. Off (default) keeps review before publish for new Masters."""
    review_write_auth(x_admin_token)
    from .new_sources import set_auto_publish
    with SessionLocal() as db:
        try:
            set_auto_publish(db,source_key,enabled)
        except ValueError as exc:raise HTTPException(400,str(exc)) from exc
    return {"source_key":source_key,"auto_publish":enabled}

@app.post("/api/admin/document-collection/candidates/{candidate_id}/approve")
def approve_document_collection_candidate(candidate_id:int,payload:DocumentCandidateReviewPayload,
                                           x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    try:
        return approve_staged_document_candidate(candidate_id,actor_id=(identity or {}).get("id"),
            actor_role=(identity or {}).get("role","admin_token"),reason=payload.reason)
    except LookupError as exc:raise HTTPException(404,str(exc)) from exc
    except ValueError as exc:raise HTTPException(409,str(exc)) from exc


@app.post("/api/admin/document-collection/candidates/{candidate_id}/reject")
def reject_document_collection_candidate(candidate_id:int,payload:DocumentCandidateReviewPayload,
                                         x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    try:
        return reject_staged_document_candidate(candidate_id,actor_id=(identity or {}).get("id"),
            actor_role=(identity or {}).get("role","admin_token"),reason=payload.reason)
    except LookupError as exc:raise HTTPException(404,str(exc)) from exc
    except ValueError as exc:raise HTTPException(409,str(exc)) from exc

@app.post("/api/admin/documents/{document_id}/unpublish")
def unpublish_opportunity_document(document_id:int,payload:DocumentCandidateReviewPayload,
                                   x_admin_token:str|None=Header(default=None)):
    """Reverse a publication (manual or automatic). Admin only; audited; never deletes."""
    identity=review_write_auth(x_admin_token)
    role=(identity or {}).get("role","admin_token")
    if not role_has(role,"publication_control"):raise HTTPException(403,"Insufficient permissions")
    from .document_collection.publication import unpublish_document
    try:
        return unpublish_document(document_id,actor_id=(identity or {}).get("id"),actor_role=role,reason=payload.reason,
                                  session_factory=SessionLocal)
    except PermissionError as exc:raise HTTPException(403,str(exc)) from exc
    except LookupError as exc:raise HTTPException(404,str(exc)) from exc
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc

def _review_audit(db, *, decision:str, entity_type:str, entity_id:int, note:str,
                  before:dict, after:dict, evidence:dict, identity:dict|None):
    actor=identity or {}
    audit_evidence=dict(evidence or {})
    source_record_ids=set(audit_evidence.get("source_record_ids") or [])
    if audit_evidence.get("source_record_id") is not None:source_record_ids.add(audit_evidence["source_record_id"])
    snapshots=[]
    for source_record_id in sorted(source_record_ids,key=lambda value:str(value)):
        try:source_record=db.get(SourceOpportunity,int(source_record_id))
        except (TypeError,ValueError):source_record=None
        if source_record:
            snapshots.append({"source_record_id":source_record.id,"content_hash":source_record.content_hash,
                "last_seen_at":dt(source_record.last_seen_at)})
    if snapshots:audit_evidence["source_snapshots"]=snapshots
    audit(db, f"REVIEW_{decision}", user_id=actor.get("id"), entity_type=entity_type,
          entity_id=str(entity_id), before=before,
          after={**after,"decision":decision,"reason":note,"evidence":audit_evidence},
          metadata={"actor":actor.get("display_name") or actor.get("role") or "configured_admin_token",
                    "actor_role":actor.get("role") or "admin_token",
                    "decision_kind":"HUMAN",
                    "request_id":request_context.get().get("correlation_id"),
                    "review_audit_version":"2"})

def _accept_inference_review(db, conflict:OpportunityConflict, master:Opportunity,
                             payload:"ReviewDecisionPayload", identity:dict|None):
    """Resolve a sector review only after a traceable medium inference was applied."""
    if conflict.field_name!="sector" or conflict.conflict_type!="TAXONOMY_CONFLICT":
        raise HTTPException(409,"لا يمكن قبول استدلال قطاعي لهذه المراجعة")
    if canonical_id("sector",master.sector)=="sector:unspecified":
        raise HTTPException(409,"لا يوجد قطاع مستنتج معتمد مرتبط بهذه المراجعة")
    events=db.scalars(select(SystemEvent).where(
        SystemEvent.event_type=="SECTOR_CONTROLLED_RELAXATION_APPLIED"
    ).order_by(SystemEvent.id.desc())).all()
    provenance=next((item for event in events for item in ((event.payload or {}).get("classifications") or [])
                     if item.get("master_id")==master.id and item.get("sector")==master.sector
                     and item.get("classification_origin")=="INFERRED_RULE_MEDIUM"
                     and item.get("rule_key") and item.get("positive_evidence")),None)
    if not provenance:
        raise HTTPException(409,"لا يوجد سجل استدلال متوسط الثقة موثق لهذه الفرصة")
    event=next(event for event in events if provenance in ((event.payload or {}).get("classifications") or []))
    before={"status":conflict.status,"master_id":master.id,"field":"sector","value":conflict.selected_value}
    conflict.status="RESOLVED_INFERENCE"
    db.flush()
    _review_audit(db,decision="SECTOR_INFERENCE_ACCEPTED",entity_type="opportunity_conflict",
        entity_id=conflict.id,note=payload.note.strip(),before=before,
        after={"status":conflict.status,"master_id":master.id,"field":"sector","value":master.sector},
        evidence={"system_event_id":event.id,"engine_version":provenance.get("engine_version"),
            "rule_key":provenance.get("rule_key"),"confidence":provenance.get("confidence"),
            "positive_evidence":provenance.get("positive_evidence"),"source_record_id":conflict.source_record_id},
        identity=identity)
    return {"ok":True,"status":conflict.status,"sector":master.sector}

class LoginPayload(BaseModel):
    model_config=ConfigDict(extra="forbid")
    email:str=Field(min_length=3,max_length=255)
    password:str=Field(min_length=1,max_length=256)

class ChangePasswordPayload(BaseModel):
    model_config=ConfigDict(extra="forbid")
    current_password:str=Field(min_length=1,max_length=256)
    new_password:str=Field(min_length=1,max_length=256)
    confirm_new_password:str=Field(min_length=1,max_length=256)

class ReviewDecisionPayload(BaseModel):
    model_config=ConfigDict(extra="forbid")
    note:str=Field(min_length=8,max_length=2000)
    version_token:str|None=Field(default=None,min_length=64,max_length=64)
    recommendation_override_reason:str|None=Field(default=None,max_length=300)
    recommendation_version:str|None=Field(default=None,min_length=64,max_length=64)
    analyst_note:str|None=Field(default=None,max_length=1800)

class ReviewReopenPayload(BaseModel):
    model_config=ConfigDict(extra="forbid")
    reason:str=Field(min_length=3,max_length=100)
    note:str|None=Field(default=None,max_length=1800)
    version_token:str=Field(min_length=64,max_length=64)

class ReviewBatchItem(BaseModel):
    model_config=ConfigDict(extra="forbid")
    domain:str=Field(pattern="^(field_conflict|taxonomy_conflict|duplicate|location|qualification)$")
    review_id:int=Field(gt=0)
    version_token:str=Field(min_length=64,max_length=64)
    recommendation_version:str|None=Field(default=None,min_length=64,max_length=64)

class ReviewBatchPayload(BaseModel):
    model_config=ConfigDict(extra="forbid")
    items:list[ReviewBatchItem]=Field(min_length=2,max_length=100)
    action:str=Field(pattern="^(keep|use_source|merge|reject|accept)$")
    reason:str=Field(min_length=8,max_length=300)
    batch_operation_id:str=Field(min_length=16,max_length=80)
    batch_signature:str|None=Field(default=None,min_length=64,max_length=64)
    override_reason:str|None=Field(default=None,max_length=300)
    confirm:bool=False

class HumanReviewPilotEventPayload(BaseModel):
    model_config=ConfigDict(extra="forbid")
    pilot_id:str=Field(min_length=1,max_length=80)
    event_kind:str=Field(pattern="^(PILOT_STARTED|PHASE_A_REVIEWED|CASE_OUTCOME|CASE_REOPENED)$")
    review_id_key:str|None=Field(default=None,max_length=120)
    phase:str|None=Field(default=None,pattern="^(A|B)$")
    outcome:str|None=Field(default=None,pattern="^(RESOLVED|KEPT_OPEN|SOURCE_RECHECK_REQUIRED|REOPENED_AFTER_DECISION)$")
    feedback:dict|None=None
    metrics:dict|None=None
    reason:str|None=Field(default=None,max_length=1000)

class UserCreatePayload(BaseModel):
    model_config=ConfigDict(extra="forbid")
    email:str=Field(min_length=5,max_length=255)
    display_name:str=Field(min_length=1,max_length=200)
    role:str=Field(pattern="^(investor|[a-z][a-z0-9_-]{1,39})$")  # any role key; validated against the matrix below
    password:str=Field(min_length=12,max_length=256)
    mobile:str|None=Field(default=None,max_length=30)
    organization:str|None=Field(default=None,max_length=300)
    consent_confirmed:bool=False

@app.get("/api/admin/users")
def list_users(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    from .models import InvestorAccount
    with SessionLocal() as db:
        from .models import InvestorDeletionRequest
        due_by_investor={r.investor_id:r.due_at for r in db.scalars(select(InvestorDeletionRequest).where(InvestorDeletionRequest.completed_at.is_(None))).all()}
        staff=[{"id":u.id,"email":u.email,"display_name":u.display_name,"role":u.role,"is_active":u.is_active,"last_login_at":dt(u.last_login_at),"kind":"staff"} for u in db.scalars(select(User).order_by(User.email)).all() if not _is_deleted_user(u)]
        investors=[{"id":a.id,"email":a.email,"display_name":a.display_name,"role":"investor","is_active":a.is_active and a.status=="ACTIVE","status":a.status,"last_login_at":dt(a.last_login_at),"kind":"investor",
                    "scheduled_for":(dt(due_by_investor[a.id]) if a.id in due_by_investor else None)} for a in db.scalars(select(InvestorAccount).order_by(InvestorAccount.email)).all()]
        return staff+(investors if requester_has("investors_personal") else [])

@app.post("/api/admin/users")
def create_user(payload:UserCreatePayload,x_admin_token:str|None=Header(default=None)):
    identity=admin_auth(x_admin_token)
    if payload.role!="investor" and payload.role not in role_keys(_current_matrix()): raise HTTPException(422,"الدور غير موجود في مصفوفة الصلاحيات")
    with SessionLocal() as db:
        email=payload.email.strip().lower()
        if db.scalar(select(User.id).where(User.email==email)):raise HTTPException(409,"User already exists")
        if payload.role=="investor":
            from .investors import accounts as investor_accounts
            if not payload.mobile: raise HTTPException(422,"رقم الجوال مطلوب لحساب المستثمر")
            account=investor_accounts.admin_create(db,(identity or {}).get("id"),name=payload.display_name,email=email,mobile=payload.mobile,organization=payload.organization,password=payload.password,consent_confirmed=payload.consent_confirmed)
            return {"id":account.id,"email":account.email,"role":"investor","kind":"investor"}
        from .investors.auth import email_taken as investor_email_taken
        if investor_email_taken(db,email):
            raise HTTPException(409,"هذا البريد مستخدم بالفعل.")
        user=User(email=email,display_name=payload.display_name.strip(),role=payload.role,password_hash=hash_password(payload.password),is_active=True,created_at=utcnow())
        db.add(user);db.flush()
        # Never a blank actor: a request without a session is attributed to the fallback actor it used.
        actor_id=(identity or {}).get("id")
        audit(db,"USER_CREATED",actor_id,"user",str(user.id),after={"email":email,"role":payload.role},
              metadata={"actor":(identity or {}).get("actor") or ("user:"+str(actor_id) if actor_id else DEV_FALLBACK_ACTOR)})
        db.commit()
        return {"id":user.id,"email":user.email,"role":user.role}

@app.post("/api/admin/users/{user_id}/display-name")
def change_user_display_name(user_id:int,payload:dict,x_admin_token:str|None=Header(default=None)):
    """Staff account display name («الاسم الظاهر»). Permission users_manage (path rule); audited with the old and new name."""
    identity=admin_auth(x_admin_token)
    name=str((payload or {}).get("display_name","")).strip()
    if not name or len(name)>200: raise HTTPException(422,"اكتب الاسم الظاهر (حتى 200 حرف)")
    with SessionLocal() as db:
        user=db.get(User,user_id)
        if user is None or _is_deleted_user(user): raise HTTPException(404,"User not found")
        if user.role==ADMIN_ROLE and (identity or {}).get("role")!=ADMIN_ROLE: raise HTTPException(403,"لا يملك إلا المشرف صلاحية تعديل حساب مشرف")
        before={"display_name":user.display_name}
        user.display_name=name
        audit(db,"USER_DISPLAY_NAME_CHANGED",(identity or {}).get("id"),"user",str(user.id),before=before,after={"display_name":name})
        db.commit()
        return {"ok":True,"display_name":name}

@app.post("/api/admin/users/{user_id}/role")
def change_user_role(user_id:int,payload:dict,x_admin_token:str|None=Header(default=None)):
    identity=admin_auth(x_admin_token)
    role=str((payload or {}).get("role",""))
    from .investors.accounts import refuse_role_conversion
    if role=="investor": refuse_role_conversion()
    if role not in role_keys(_current_matrix()): raise HTTPException(422,"الدور غير صالح")
    with SessionLocal() as db:
        user=db.get(User,user_id)
        if not user: raise HTTPException(404,"User not found")
        if user.role==ADMIN_ROLE and role!=ADMIN_ROLE and _active_admin_count(db)<=1: raise HTTPException(409,"لا يمكن إزالة آخر مشرف نشط")
        before={"role":user.role}
        user.role=role
        audit(db,"USER_ROLE_CHANGED",(identity or {}).get("id"),"user",str(user.id),before=before,after={"role":role});db.commit()
        return {"ok":True,"role":role}

def _active_admin_count(db) -> int:
    return db.scalar(select(func.count(User.id)).where(User.role==ADMIN_ROLE,User.is_active.is_(True))) or 0

def _user_role_counts(db) -> dict:
    return {role:count for role,count in db.execute(select(User.role,func.count(User.id)).group_by(User.role)).all()}

@app.get("/api/admin/roles")
def role_options(x_admin_token:str|None=Header(default=None)):
    """Role choices for the Users page (all roles in the matrix, investor excluded)."""
    admin_auth(x_admin_token)
    return [{"key":key,"label":value["label"]} for key,value in _current_matrix()["roles"].items() if key!="investor"]

@app.get("/api/admin/permissions")
def permissions_matrix(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    matrix=_current_matrix()
    with SessionLocal() as db: counts=_user_role_counts(db)
    return {"version":matrix["version"],
            "catalog":[{"key":key,"label":label,"group":group,"help":PERMISSION_HELP.get(key,"")} for key,label,group in PERMISSION_CATALOG],
            "roles":[{"key":key,"label":value["label"],"description":value["description"],"builtin":value["builtin"],
                      "locked":key==ADMIN_ROLE,"permissions":sorted(ALL_PERMISSIONS) if key==ADMIN_ROLE else sorted(value["permissions"]),
                      "user_count":counts.get(key,0)} for key,value in matrix["roles"].items()]}

@app.put("/api/admin/permissions")
def save_permissions(payload:dict,x_admin_token:str|None=Header(default=None)):
    managed_settings.assert_writable()
    """Saves the whole role matrix. Versioned (base_version must be current), validated, one audit event per save."""
    identity=admin_auth(x_admin_token)
    try:
        base_version=int((payload or {}).get("base_version"))
    except (TypeError,ValueError): raise HTTPException(422,"طلب غير صالح")
    roles=list((payload or {}).get("roles") or [])
    with SessionLocal() as db:
        try:
            matrix=save_matrix(db,identity,base_version,roles,_user_role_counts(db))
        except LookupError as exc:
            db.rollback(); raise HTTPException(409,str(exc))
        except ValueError as exc:
            db.rollback(); raise HTTPException(422,str(exc))
        db.commit()
    return {"ok":True,"version":matrix["version"]}

def _is_deleted_user(user) -> bool:
    """A deleted account keeps its row so that history links to it («مستخدم محذوف (#id)»); it cannot sign in or be listed."""
    return str(user.email or "").endswith(DELETED_EMAIL_SUFFIX)

def _actor_may_touch(db, actor: dict | None, target) -> None:
    """Shared safety rules for disable, enable and delete (owner, 2026-12-17)."""
    if target is None or _is_deleted_user(target): raise HTTPException(404,"User not found")
    if target.id == (actor or {}).get("id"): raise HTTPException(409,"لا يمكن تنفيذ هذا الإجراء على حسابك")
    if target.role == ADMIN_ROLE and actor is not None and actor.get("role") != ADMIN_ROLE:
        raise HTTPException(403,"لا يملك إلا المشرف صلاحية تعديل حساب مشرف")

@app.post("/api/admin/users/{user_id}/disable")
def disable_user(user_id:int,confirm:bool=Query(False),x_admin_token:str|None=Header(default=None)):
    identity=admin_auth(x_admin_token)
    with SessionLocal() as db:
        user=db.get(User,user_id)
        _actor_may_touch(db,identity,user)
        if not confirm:raise HTTPException(409,"Explicit confirmation is required")
        if user.role==ADMIN_ROLE and user.is_active and _active_admin_count(db)<=1: raise HTTPException(409,"لا يمكن تعطيل آخر مشرف نشط")
        before={"is_active":user.is_active,"role":user.role}
        user.is_active=False
        db.query(UserSession).filter(UserSession.user_id==user.id).delete(synchronize_session=False)
        audit(db,"USER_DISABLED",(identity or {}).get("id"),"user",str(user.id),before=before,after={"is_active":False,"role":user.role});db.commit()
        return {"ok":True,"is_active":False}

@app.post("/api/admin/users/{user_id}/enable")
def enable_user(user_id:int,confirm:bool=Query(False),x_admin_token:str|None=Header(default=None)):
    identity=admin_auth(x_admin_token)
    with SessionLocal() as db:
        user=db.get(User,user_id)
        _actor_may_touch(db,identity,user)
        if not confirm:raise HTTPException(409,"Explicit confirmation is required")
        before={"is_active":user.is_active,"role":user.role}
        user.is_active=True
        user.failed_login_count=0; user.locked_until=None
        audit(db,"USER_ENABLED",(identity or {}).get("id"),"user",str(user.id),before=before,after={"is_active":True,"role":user.role});db.commit()
        return {"ok":True,"is_active":True}

@app.post("/api/admin/users/{user_id}/delete")
async def delete_user(user_id:int,request:Request,x_admin_token:str|None=Header(default=None)):
    """Permanent removal. The account can no longer sign in, its sessions end, and its personal data is removed.
    Its history (audit events, reviews, approvals) stays and shows «مستخدم محذوف (#id)». The admin must type the email."""
    identity=admin_auth(x_admin_token)
    try:
        body=await request.json()
    except ValueError:
        body={}
    typed=str((body or {}).get("confirm_email","") if isinstance(body,dict) else "").strip().lower()
    with SessionLocal() as db:
        user=db.get(User,user_id)
        _actor_may_touch(db,identity,user)
        if not typed or typed!=str(user.email).lower(): raise HTTPException(422,"اكتب البريد الإلكتروني للحساب كما هو للتأكيد")
        if user.role==ADMIN_ROLE and user.is_active and _active_admin_count(db)<=1: raise HTTPException(409,"لا يمكن حذف آخر مشرف نشط")
        role=user.role
        db.query(UserSession).filter(UserSession.user_id==user.id).delete(synchronize_session=False)
        user.email=f"deleted-{user.id}{DELETED_EMAIL_SUFFIX}"
        user.display_name=f"مستخدم محذوف (#{user.id})"
        user.password_hash=""
        user.is_active=False
        user.failed_login_count=0; user.locked_until=None
        audit(db,"USER_DELETED",(identity or {}).get("id"),"user",str(user.id),before={"role":role,"is_active":True},
              after={"role":role,"is_active":False,"label":f"مستخدم محذوف (#{user.id})"})
        db.commit()
        return {"ok":True,"label":f"مستخدم محذوف (#{user.id})"}

@app.post("/api/auth/login")
def login(payload:LoginPayload,request:Request,response:Response):
    address=request.client.host if request.client else "unknown"
    if not allow_login_attempt(f"{address}:{payload.email.lower()}"): raise HTTPException(429,"محاولات كثيرة، حاول بعد دقائق.")
    with SessionLocal() as db:
        user=db.scalar(select(User).where(User.email==payload.email.lower()))
        if user is None:
            # Investors share this form. Same failure text and the same hash work whether the email is unknown,
            # is an investor with a wrong password, or is disabled (investor_auth.login_investor).
            from .investors import auth as investor_auth
            from .investors.settings import registration_enabled
            from .models import InvestorAccount
            account=db.scalar(select(InvestorAccount).where(InvestorAccount.email==payload.email.lower())) if registration_enabled() else None
            try:
                account=investor_auth.login_investor(db,account,payload.password)
            except HTTPException:
                db.commit()
                raise
            token=investor_auth.create_session(db,account)
            audit(db,"INVESTOR_LOGIN",None,"investor_account",str(account.id),metadata={"ip":address})
            db.commit()
            investor_auth.set_cookie(response,token)
            return {"user":{"id":account.id,"email":account.email,"display_name":account.display_name,"role":"investor","kind":"investor"}}
        now=utcnow()
        locked_until=user.locked_until if user else None
        if locked_until and locked_until.tzinfo is None:locked_until=locked_until.replace(tzinfo=timezone.utc)
        if not user or not user.is_active or (locked_until and locked_until>now) or not verify_password(payload.password,user.password_hash):
            if user:
                user.failed_login_count=(user.failed_login_count or 0)+1
                if user.failed_login_count>=10:user.locked_until=now+timedelta(minutes=15)
                audit(db,"LOGIN_FAILED",user.id,"user",str(user.id),metadata={"request_id":request_context.get().get("correlation_id"),"ip":address})
                db.commit()
            raise HTTPException(401,"Invalid credentials")
        user.failed_login_count=0;user.locked_until=None;user.last_login_at=now
        session_token=new_session(db,user)
        audit(db,"LOGIN",user.id,"user",str(user.id),metadata={"request_id":request_context.get().get("correlation_id"),"ip":address})
        db.commit()
        response.set_cookie(SESSION_COOKIE,session_token,httponly=True,secure=os.getenv("ENVIRONMENT",os.getenv("ENV","development")).lower() in ("production","staging"),samesite="lax",max_age=SESSION_HOURS*3600,path="/")
        return {"user":{"id":user.id,"email":user.email,"display_name":user.display_name,"role":user.role}}

@app.post("/api/auth/change-password")
def change_password(payload:ChangePasswordPayload,request:Request,response:Response):
    identity=request_context.get().get("user")
    if not identity:
        raise HTTPException(401,"يلزم تسجيل الدخول")
    address=request.client.host if request.client else "unknown"
    if not allow_login_attempt(f"{address}:change-password:{identity['id']}"):
        raise HTTPException(429,"محاولات كثيرة. يرجى الانتظار قليلًا ثم المحاولة مجددًا")
    if payload.new_password!=payload.confirm_new_password:
        raise HTTPException(400,"كلمتا المرور غير متطابقتين")
    if len(payload.new_password)<12 or len(payload.new_password)>256 or _obviously_weak_password(payload.new_password):
        raise HTTPException(400,"كلمة المرور الجديدة لا تستوفي متطلبات الأمان")
    if payload.new_password==payload.current_password:
        raise HTTPException(400,"اختر كلمة مرور جديدة تختلف عن الحالية")

    current_token=request.cookies.get(SESSION_COOKIE)
    if not current_token:
        raise HTTPException(401,"يلزم تسجيل الدخول")
    now=utcnow()
    with SessionLocal() as db:
        session=db.scalar(select(UserSession).where(
            UserSession.token_hash==session_digest(current_token),
            UserSession.user_id==identity["id"],
            UserSession.expires_at>now,
        ).with_for_update())
        user=db.scalar(select(User).where(User.id==identity["id"]).with_for_update())
        if not session or not user or not user.is_active:
            raise HTTPException(401,"انتهت الجلسة. سجّل الدخول مجددًا")
        locked_until=user.locked_until
        if locked_until and locked_until.tzinfo is None:
            locked_until=locked_until.replace(tzinfo=timezone.utc)
        if locked_until and locked_until>now:
            raise HTTPException(423,"الحساب مقفل مؤقتًا. يرجى المحاولة لاحقًا")
        if not verify_password(payload.current_password,user.password_hash):
            user.failed_login_count=(user.failed_login_count or 0)+1
            if user.failed_login_count>=10:
                user.locked_until=now+timedelta(minutes=15)
            audit(db,"PASSWORD_CHANGE_FAILED",user.id,"user",str(user.id),
                metadata={"request_id":request_context.get().get("correlation_id"),"ip":address})
            db.commit()
            raise HTTPException(401,"كلمة المرور الحالية غير صحيحة")
        if verify_password(payload.new_password,user.password_hash):
            raise HTTPException(400,"اختر كلمة مرور جديدة تختلف عن الحالية")

        user.password_hash=hash_password(payload.new_password)
        user.failed_login_count=0
        user.locked_until=None
        for active_session in db.scalars(select(UserSession).where(UserSession.user_id==user.id)).all():
            db.delete(active_session)
        db.flush()
        rotated_token=new_session(db,user)
        audit(db,"PASSWORD_CHANGED",user.id,"user",str(user.id),
            before={"credential_changed":False},
            after={"credential_changed":True,"current_session_rotated":True,"other_sessions_invalidated":True},
            metadata={"request_id":request_context.get().get("correlation_id"),"ip":address})
        db.commit()
    response.set_cookie(SESSION_COOKIE,rotated_token,httponly=True,
        secure=os.getenv("ENVIRONMENT",os.getenv("ENV","development")).lower() in ("production","staging"),
        samesite="lax",max_age=SESSION_HOURS*3600,path="/")
    return {"ok":True}

def _obviously_weak_password(password:str)->bool:
    normalized=password.strip().casefold()
    common={"password1234","password12345","qwerty123456","123456789012","1234567890123",
            "abcdefgh1234","letmein123456","welcome12345","admin1234567"}
    if normalized in common:
        return True
    if len(set(normalized))<=2:
        return True
    if normalized in ("abcdefghijklmnopqrstuvwxyz"[:len(normalized)],"0123456789"*3) or len(set(normalized))<=3:
        return True
    return False

@app.post("/api/auth/logout")
def logout(request:Request,response:Response):
    value=request.cookies.get(SESSION_COOKIE)
    if value:
        with SessionLocal() as db:
            session=db.scalar(select(UserSession).where(UserSession.token_hash==session_digest(value)))
            if session:
                user_id=session.user_id;db.delete(session);audit(db,"LOGOUT",user_id,"user",str(user_id),metadata={"request_id":request_context.get().get("correlation_id")});db.commit()
    response.delete_cookie(SESSION_COOKIE,path="/")
    return {"ok":True}

@app.get("/api/auth/me")
def auth_me():
    identity=request_context.get().get("user")
    if not identity:raise HTTPException(401,"Authentication required")
    matrix=_current_matrix(); role=identity.get("role")
    label=(matrix.get("roles",{}).get(role) or {}).get("label") or ("مستثمر" if role=="investor" else role)
    from . import themes, landing
    perms=role_permissions(role,matrix)
    is_admin=role==ADMIN_ROLE
    with SessionLocal() as db:
        theme=themes.theme_for_role(db, role)
        start=landing.resolve_landing(db, role, perms, is_admin=is_admin)
    return {"user":identity,"role_label":label,"permissions":sorted(perms),"theme":theme,"experience":theme,
            "landing":start,"pages":landing.visible_pages(perms, is_admin=is_admin)}

@app.get("/api/admin/role-themes")
def role_themes_get(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    from . import themes
    matrix=_current_matrix()
    with SessionLocal() as db: chosen=themes.role_theme_map(db)
    from . import landing
    with SessionLocal() as db: starts=landing.landing_map(db)
    roles=[]
    for key,value in matrix["roles"].items():
        perms=role_permissions(key,matrix)
        page=landing.pick_landing(starts.get(key), perms)
        roles.append({"key":key,"label":value["label"],"theme":chosen.get(key) if chosen.get(key) in themes.THEMES else themes.DEFAULT_THEME,
                      "landing":page,"pages":landing.visible_pages(perms)})
    return {"roles":roles,"themes":[{"key":k,"label":v["label"],"bg":v["bg"],"card":v["card"],"text":v["text"],"accent":v["accent"]} for k,v in themes.THEMES.items()],"contrast":themes.contrast_report()}

@app.put("/api/admin/role-themes")
async def role_themes_put(payload:dict,x_admin_token:str|None=Header(default=None)):
    managed_settings.assert_writable()
    identity=admin_auth(x_admin_token)
    from . import themes
    matrix=_current_matrix()
    valid=set(matrix["roles"])  # every role in the matrix, admin included (its experience and start page are editable)
    with SessionLocal() as db:
        actor=identity.get("id") if isinstance(identity,dict) else None
        try:
            themes.save_role_themes(db, (payload or {}).get("roles") or {}, valid, actor_id=actor)
            from . import landing
            perms_by_role={key:role_permissions(key,matrix) for key in valid}
            landing.save_landings(db, (payload or {}).get("landing") or {}, perms_by_role, actor_id=actor)
        except ValueError as error: raise HTTPException(422,str(error))
        db.commit()
    return {"ok":True}

@app.get("/")
def home(): return FileResponse(INDEX_HTML)

@app.get("/api/health")
def health(): return {"status":"ok","time":datetime.now(timezone.utc).isoformat()}

@app.get("/health/live")
@app.get("/health")
def health_live(): return {"status":"ok","service":"api"}

@app.get("/health/ready")
def health_ready():
    checks={"database":"ok","redis":"not_configured","worker":"not_configured"}
    try:
        with SessionLocal() as db: db.execute(select(1))
    except Exception: checks["database"]="error"
    if os.getenv("REDIS_URL"):
        try:
            import redis
            client=redis.Redis.from_url(os.environ["REDIS_URL"],socket_connect_timeout=2,socket_timeout=2)
            client.ping()
            checks["redis"]="ok"
            checks["worker"]="ok" if next(client.scan_iter(match="worker:heartbeat:*",count=1),None) else "error"
        except Exception: checks["redis"]="error"
    payload={}
    # The native runtime's dev mode (start --dev) runs no Celery worker on purpose and
    # says so through this variable. Report that explicitly instead of failing on the
    # missing heartbeat. Never honoured in staging/production, where a worker is required.
    environment=os.getenv("ENVIRONMENT",os.getenv("ENV","development")).lower()
    if os.getenv("SHARAKAT_WORKER_DISABLED")=="dev-mode" and environment not in ("production","staging"):
        checks["worker"]="disabled_dev_mode"
        payload["mode"]="dev"
        payload["note"]="Celery worker and scheduler are intentionally not running (dev mode)."
    ready=checks["database"]=="ok" and checks["redis"]!="error" and checks["worker"] not in ("error",)
    return Response(content=json.dumps({"status":"ready" if ready else "not_ready","checks":checks,**payload}),media_type="application/json",status_code=200 if ready else 503)

@app.get("/metrics")
def metrics(x_admin_token:str|None=Header(default=None)):
    """Process counters. Admin session or the configured ADMIN_TOKEN header only (scrapers send X-Admin-Token).

    Loopback is deliberately not trusted here: the API sits behind a reverse proxy, so proxied public
    requests can also arrive from a loopback address.
    """
    identity=request_context.get().get("user")
    if not (identity and identity.get("role")=="admin"):
        expected=os.getenv("ADMIN_TOKEN","")
        if not (expected and x_admin_token==expected):
            if identity: raise HTTPException(403,"Insufficient permissions")
            raise HTTPException(401,"Authentication required")
    lines=["# HELP api_requests_total Requests served by this API process.","# TYPE api_requests_total counter",f"api_requests_total {_request_count}","# HELP api_errors_total Error responses served by this API process.","# TYPE api_errors_total counter",f"api_errors_total {_request_errors}","# HELP api_request_duration_seconds_sum Total request duration in seconds.","# TYPE api_request_duration_seconds_sum counter",f"api_request_duration_seconds_sum {_request_seconds:.6f}"]
    return Response("\n".join(lines)+"\n",media_type="text/plain; version=0.0.4")

@app.get("/api/admin/source-health")
def source_health(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        return [{"key":s.source_key,"health":s.technical_health,"coverage":s.coverage_status,"last_attempt":dt(s.last_attempted_sync),"last_success":dt(s.last_successful_sync),"enabled":s.enabled} for s in db.scalars(select(Source).order_by(Source.priority)).all()]

@app.get("/api/admin/data-quality/latest")
def data_quality_latest(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        return latest_data_quality_run(db) or {"status":"NOT_RUN","counts":{"pass":0,"warning":0,"fail":0},"gates":[]}

@app.get("/api/admin/data-quality/history")
def data_quality_runs(x_admin_token:str|None=Header(default=None),limit:int=Query(30,ge=1,le=100)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        return data_quality_history(db,limit)

@app.post("/api/admin/data-quality/run")
def run_data_quality_now(scope:str="full",x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    if scope not in {"fast","full","weekly"}: raise HTTPException(422,"Unsupported DQ scope")
    with SessionLocal() as db:
        result=evaluate_data_quality(db,scope=scope,trigger="admin_manual",persist=True)
        db.commit()
        return result

@app.get("/api/admin/system-status")
def system_status(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    result={"api":"ok","database":"ok","redis":"not_configured","workers":"unknown","scheduler":"unknown","queue_depth":None,"database_size_bytes":None,"raw_observations":0,"sync_jobs":0,"attachments_size_bytes":0,"pool":engine.pool.status()}
    with SessionLocal() as db:
        result["raw_observations"]=db.scalar(select(func.count()).select_from(__import__("app.models",fromlist=["SourceObservation"]).SourceObservation)) or 0
        result["sync_jobs"]=db.scalar(select(func.count()).select_from(SyncJob)) or 0
        if engine.dialect.name=="postgresql":
            result["database_size_bytes"]=db.scalar(select(func.pg_database_size(func.current_database())))
    if os.getenv("REDIS_URL"):
        try:
            import redis
            client=redis.Redis.from_url(os.environ["REDIS_URL"],socket_connect_timeout=2,socket_timeout=2)
            result["redis"]="ok";result["queue_depth"]=sum(client.llen(f"{name}") for name in ("source_sync","maintenance","exports","notifications","document_processing"))
            last_tick=client.get("scheduler:last_tick")
            result["scheduler"]="ok" if last_tick else "unknown"
            result["workers"]="ok" if next(client.scan_iter(match="worker:heartbeat:*",count=1),None) else "stale"
        except Exception:result["redis"]="error"
    from .backups import default_backup_dir
    backups=default_backup_dir()
    attachments=os.getenv("ATTACHMENT_DIR","").strip()
    if not attachments:
        # Fail closed: never measure an implicit relative folder (it would be inside the repository).
        result["attachments_size_bytes"]=None;result["attachment_error"]="ATTACHMENT_DIR is not set"
    else:
        attachment_dir=__import__("pathlib").Path(attachments)
        if attachment_dir.exists():
            try:result["attachments_size_bytes"]=sum(item.stat().st_size for item in attachment_dir.rglob("*") if item.is_file())
            except OSError:result["attachments_size_bytes"]=None
    if not backups:
        # Fail closed: never look in an implicit relative folder.
        result["last_backup"]=None;result["backup_error"]="BACKUP_DIR is not set"
    else:
        try:
            from .backups import latest_backup
            result["last_backup"]=latest_backup(backups)
        except Exception:result["last_backup"]=None
    return result

def _utc_aware(value):
    """Naive values (SQLite) are UTC by convention; aware values are converted to UTC."""
    if value is None: return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)

@app.get("/api/admin/schedules")
def schedules(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        result=[];now=datetime.now(timezone.utc)
        for source in db.scalars(select(Source).order_by(Source.priority)).all():
            interval=max(15,source.polling_frequency_minutes or 60)
            latest=db.scalar(select(SyncJob).where(SyncJob.source_id==source.id).order_by(SyncJob.id.desc()).limit(1))
            # SQLite returns naive datetimes, PostgreSQL aware ones: compare only aware UTC values.
            success=_utc_aware(source.last_successful_sync)
            attempted=_utc_aware(source.last_attempted_sync)
            # Beat enqueues a source only when it is enabled AND on the schedule (app/tasks.py enqueue_due_sources).
            # Anything else has no next run and cannot go stale: showing a computed time for a disabled source is a
            # false promise that it will sync.
            from .source_scope import scheduled_in_scope
            scheduled=bool(source.enabled) and scheduled_in_scope(source.source_key or "")
            next_run=(attempted or now)+timedelta(minutes=interval) if scheduled else None
            stale=bool(scheduled and success and (now-success).total_seconds()>2*interval*60)
            result.append({"source_key":source.source_key,"enabled":source.enabled,"scheduled":scheduled,"interval_minutes":interval,"last_run":dt(attempted),"last_success":dt(success),"next_run":dt(next_run) if next_run else None,"current_job":latest.id if latest and latest.job_state in ("QUEUED","RUNNING","RETRYING") else None,"last_job_state":latest.job_state if latest else None,"health":"STALE" if stale else source.technical_health})
        paused=db.scalar(select(SystemSetting).where(SystemSetting.key=="pause_all_scheduled_syncs"))
        maintenance=db.scalar(select(SystemSetting).where(SystemSetting.key=="maintenance_mode"))
        return {"paused":bool(paused and paused.value=="true"),"maintenance_mode":bool(maintenance and maintenance.value=="true"),"sources":result}

def set_system_setting(db,key,value):
    setting=db.scalar(select(SystemSetting).where(SystemSetting.key==key))
    if setting is None:db.add(SystemSetting(key=key,value=value))
    else:setting.value=value

@app.post("/api/admin/operations/{action}")
def operational_control(action:str,x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    values={"pause-schedules":("pause_all_scheduled_syncs","true"),"resume-schedules":("pause_all_scheduled_syncs","false"),"maintenance-on":("maintenance_mode","true"),"maintenance-off":("maintenance_mode","false")}
    if action not in values:raise HTTPException(400,"Unsupported action")
    with SessionLocal() as db:
        key,value=values[action];before=db.scalar(select(SystemSetting).where(SystemSetting.key==key));old=before.value if before else None
        set_system_setting(db,key,value);audit(db,action.upper().replace("-","_"),entity_type="system_setting",entity_id=key,before={"value":old},after={"value":value},metadata={"request_id":request_context.get().get("correlation_id")});db.commit()
    return {"ok":True,"setting":key,"value":value}

@app.post("/api/admin/sources/{source_key}/pause")
def pause_source(source_key:str,confirm:bool=Query(False),x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    if not confirm:raise HTTPException(409,"Explicit confirmation is required")
    with SessionLocal() as db:
        source=db.scalar(select(Source).where(Source.source_key==source_key))
        if not source:raise HTTPException(404,"Source not found")
        source.enabled=False;source.sync_status="DISABLED";audit(db,"SOURCE_DISABLED",entity_type="source",entity_id=source_key,after={"enabled":False});db.commit()
        return {"ok":True,"enabled":False}

@app.post("/api/admin/sources/{source_key}/resume")
def resume_source(source_key:str,confirm:bool=Query(False),x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    if not confirm:raise HTTPException(409,"Explicit confirmation is required")
    with SessionLocal() as db:
        source=db.scalar(select(Source).where(Source.source_key==source_key))
        if not source:raise HTTPException(404,"Source not found")
        source.enabled=True;source.sync_status="READY";audit(db,"SOURCE_ENABLED",entity_type="source",entity_id=source_key,after={"enabled":True});db.commit()
        return {"ok":True,"enabled":True}

@app.post("/api/admin/jobs/{job_id}/cancel")
def cancel_queued_job(job_id:int,x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        job=db.scalar(select(SyncJob).where(SyncJob.id==job_id).with_for_update())
        if not job:raise HTTPException(404,"Job not found")
        if job.job_state!="QUEUED" or not job.celery_task_id:raise HTTPException(409,"Only queued jobs can be cancelled")
        from .celery_app import celery_app
        celery_app.control.revoke(job.celery_task_id,terminate=False)
        try:
            from .tasks import redis_client
            token=(job.metrics_json or {}).get("reservation_token")
            if token:
                client=redis_client()
                client.eval("if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end",1,f"source-sync-enqueued:{job.source_id}",token)
        except Exception:pass
        from .sync_lifecycle import transition_sync_job
        if not transition_sync_job(db,job,target_state="CANCELLED",target_status="CANCELLED",finished_at=utcnow(),
                allowed_from={"QUEUED"},values={"pagination_complete":False}):
            raise HTTPException(409,"Job is no longer queued")
        db.commit()
        return {"ok":True,"status":job.job_state}

@app.post("/api/admin/jobs/{job_id}/retry")
def retry_failed_job(job_id:int,x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        job=db.get(SyncJob,job_id)
        if not job:raise HTTPException(404,"Job not found")
        if job.job_state not in ("FAILED","ABANDONED","COMPLETED_WITH_WARNINGS"):raise HTTPException(409,"Job is not retryable")
        source=db.get(Source,job.source_id)
        if not source:raise HTTPException(404,"Source not found")
        source_key=source.source_key
    from .tasks import enqueue_source
    return enqueue_source(source_key,"retry",request_context.get().get("correlation_id"))

@app.get("/api/admin/deadline-conflicts")
def deadline_conflicts(x_admin_token:str|None=Header(default=None)):
    """Admin list, read-only. (1) Masters whose canonical deadline passed while the status still reads open and no
    enabled source says so: they are NOT available. (2) Masters with a deadline that is not a valid canonical date:
    they count as "الموعد غير محدد" and need an admin look."""
    admin_auth(x_admin_token)
    today=local_today()
    with SessionLocal() as db:
        base=[Opportunity.merged_into_id.is_(None)]
        passed=db.execute(select(Opportunity.id,Opportunity.canonical_id,Opportunity.title_ar,Opportunity.status,Opportunity.submission_deadline)
            .where(*base,Opportunity.submission_deadline.like("____-__-__%"),func.substr(Opportunity.submission_deadline,1,10)<today.isoformat(),
                   Opportunity.status.in_(ACTIVE_OPPORTUNITY_STATUSES),~available_condition(today))
            .order_by(Opportunity.submission_deadline,Opportunity.id).limit(500)).all()
        malformed=db.execute(select(Opportunity.id,Opportunity.canonical_id,Opportunity.title_ar,Opportunity.status,Opportunity.submission_deadline)
            .where(*base,Opportunity.submission_deadline.is_not(None),~Opportunity.submission_deadline.like("____-__-__%") | ~(func.substr(Opportunity.submission_deadline,6,2).between("01","12") & func.substr(Opportunity.submission_deadline,9,2).between("01","31")))
            .order_by(Opportunity.id).limit(500)).all()
        def row(r): return {"id":r.id,"canonical_id":r.canonical_id,"title":r.title_ar,"status":r.status,"deadline":r.submission_deadline}
        return {"as_of_date":today.isoformat(),"passed_deadline_open_status":{"count":len(passed),"items":[row(r) for r in passed],
                "rule":"الموعد انتهى والحالة ما زالت مفتوحة، ولا يوجد مصدر مفعّل يؤكد أنها متاحة: لا تُحسب ضمن الفرص المتاحة."},
                "malformed_deadline":{"count":len(malformed),"items":[row(r) for r in malformed],
                "rule":"الموعد ليس تاريخًا صالحًا بصيغة YYYY-MM-DD: يُعامل كـ«الموعد غير محدد»."}}

@app.get("/api/admin/alerts/summary")
def alerts_summary(x_admin_token:str|None=Header(default=None)):
    """Sidebar badge: open alerts that need attention (HIGH or CRITICAL). Read-only."""
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        count=db.scalar(select(func.count(AlertEvent.id)).where(AlertEvent.status=="OPEN",AlertEvent.severity.in_(("HIGH","CRITICAL")))) or 0
        return {"open_high_critical":int(count),"badge_severities":["HIGH","CRITICAL"]}

@app.get("/api/admin/alerts")
def alerts(x_admin_token:str|None=Header(default=None),status_filter:str=Query("OPEN",alias="status")):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        return [{"id":a.id,"type":a.event_type,"severity":a.severity,"source_id":a.source_id,"payload":a.payload,"status":a.status,"created_at":dt(a.created_at),"acknowledged_by":a.acknowledged_by,"resolved_at":dt(a.resolved_at)} for a in db.scalars(select(AlertEvent).where(AlertEvent.status==status_filter).order_by(AlertEvent.created_at.desc()).limit(200)).all()]

ALERT_SOUND_SEVERITIES_KEY="alert_sound_severities"
ALERT_SOUND_DEFAULT=("CRITICAL","HIGH")
ALERT_SEVERITIES=("CRITICAL","HIGH","WARNING","INFO")

def alert_sound_severities(db)->list[str]:
    """Which severities ring. Admin-configurable through the existing SystemSetting mechanism."""
    setting=db.scalar(select(SystemSetting).where(SystemSetting.key==ALERT_SOUND_SEVERITIES_KEY))
    if setting is None or not (setting.value or "").strip():
        return list(ALERT_SOUND_DEFAULT)
    chosen=[part.strip().upper() for part in setting.value.split(",") if part.strip()]
    return [severity for severity in ALERT_SEVERITIES if severity in chosen]

def internal_read_auth(token:str|None):
    """Admin or analyst. Viewers and visitors never reach the alert stream."""
    identity=request_context.get().get("user")
    if identity:
        if identity.get("role") not in INTERNAL_ROLES:
            raise HTTPException(403,"Insufficient permissions")
        return identity
    return admin_auth(token)

@app.get("/api/admin/alerts/stream")
def alerts_stream(since:str|None=None,x_admin_token:str|None=Header(default=None)):
    """Important alerts that BECAME open after `since`: for the admin notification sound.

    An occurrence of an alert that is already open is not new and never appears here: app/alerts.py leaves
    created_at alone while an alert stays open, and refreshes it only when a resolved alert reopens.
    """
    internal_read_auth(x_admin_token)
    cursor=None
    if since:
        try:
            # A "+00:00" offset that reached us as a space (an unencoded query value) still means UTC.
            cursor=datetime.fromisoformat(since.strip().replace("Z","+00:00").replace(" 00:00","+00:00"))
        except ValueError:
            raise HTTPException(422,"قيمة since غير صالحة")
        if cursor.tzinfo is None: cursor=cursor.replace(tzinfo=timezone.utc)
    now=datetime.now(timezone.utc)
    with SessionLocal() as db:
        severities=alert_sound_severities(db)
        rows=db.scalars(select(AlertEvent).where(AlertEvent.status=="OPEN",AlertEvent.severity.in_(severities))
                        .order_by(AlertEvent.created_at.desc(),AlertEvent.id.desc()).limit(50)).all()
        names=dict(db.execute(select(Source.id,Source.source_name_ar)).all())
        items=[]
        for row in rows:
            became_open=_utc_aware(row.created_at)
            if cursor is not None and (became_open is None or became_open<=cursor):
                continue
            payload=row.payload or {}
            items.append({"id":row.id,"type":row.event_type,"severity":row.severity,
                          "source_key":payload.get("source_key"),"source_name":names.get(row.source_id),
                          "status_detail":payload.get("status"),"occurrences":int(payload.get("occurrences") or 1),
                          "became_open_at":dt(became_open)})
        return {"now":dt(now),"severities":severities,"new_count":len(items),"items":items}

class AlertSoundPayload(BaseModel):
    model_config=ConfigDict(extra="forbid")
    severities:list[str]=Field(default_factory=list)

@app.get("/api/admin/alerts/sound-settings")
def get_alert_sound_settings(x_admin_token:str|None=Header(default=None)):
    internal_read_auth(x_admin_token)
    with SessionLocal() as db:
        return {"severities":alert_sound_severities(db),"available":list(ALERT_SEVERITIES),
                "default":list(ALERT_SOUND_DEFAULT)}

@app.post("/api/admin/alerts/sound-settings")
def set_alert_sound_settings(payload:AlertSoundPayload,x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    chosen=[value.strip().upper() for value in payload.severities if value and value.strip()]
    unknown=[value for value in chosen if value not in ALERT_SEVERITIES]
    if unknown: raise HTTPException(422,f"مستوى تنبيه غير معروف: {', '.join(unknown)}")
    with SessionLocal() as db:
        set_system_setting(db,ALERT_SOUND_SEVERITIES_KEY,",".join(severity for severity in ALERT_SEVERITIES if severity in chosen))
        db.commit()
        return {"severities":alert_sound_severities(db)}

@app.post("/api/admin/alerts/{alert_id}/{action}")
def update_alert(alert_id:int,action:str,x_admin_token:str|None=Header(default=None)):
    identity=admin_auth(x_admin_token)
    if action not in ("acknowledge","resolve"):raise HTTPException(400,"Unsupported action")
    with SessionLocal() as db:
        row=db.get(AlertEvent,alert_id)
        if not row:raise HTTPException(404,"Alert not found")
        now=utcnow()
        if action=="acknowledge":row.status="ACKNOWLEDGED";row.acknowledged_at=now;row.acknowledged_by=(identity or {}).get("id")
        else:row.status="RESOLVED";row.resolved_at=now
        db.commit();return {"ok":True,"status":row.status}

@app.get("/api/dashboard")
def dashboard():
    payload=scrub_internal_urls(_dashboard_payload())   # sync-job metrics name API endpoints: never shown (owner rule, 2026-12-17)
    if not requester_sees_internal_detail():
        # Visitors get only the public aggregates: no sync jobs, review backlog, source counts or data-quality counts.
        return {key:payload[key] for key in VISITOR_DASHBOARD_KEYS if key in payload}
    return payload

VISITOR_DASHBOARD_KEYS=("total","active","sectors","archive_view","count_basis")

def _dashboard_payload():
    with SessionLocal() as db:
        visible=[Opportunity.merged_into_id.is_(None),_archive_visibility_condition()]
        total=db.scalar(select(func.count(Opportunity.id)).where(*visible)) or 0
        active=db.scalar(select(func.count(Opportunity.id)).where(*visible,_available())) or 0
        recent=db.scalar(select(func.count(Opportunity.id)).where(*visible,Opportunity.first_seen_at>=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0))) or 0
        source_count=db.scalar(select(func.count(Source.id)).where(Source.enabled==True)) or 0
        pending=db.scalar(select(func.count(DuplicateCandidate.id)).where(DuplicateCandidate.status=="PENDING")) or 0
        pending_conflicts=db.scalar(select(func.count(OpportunityConflict.id)).where(OpportunityConflict.status=="OPEN")) or 0
        pending_qualifications=db.scalar(select(func.count(QualificationReview.id)).where(QualificationReview.status=="PENDING")) or 0
        source_listings=db.scalar(select(func.count(SourceOpportunity.id))) or 0
        multi_source_ids=select(SourceOpportunity.master_opportunity_id).where(SourceOpportunity.master_opportunity_id.is_not(None)).group_by(SourceOpportunity.master_opportunity_id).having(func.count(func.distinct(SourceOpportunity.source_id))>1).subquery()
        multi_source=db.scalar(select(func.count()).select_from(multi_source_ids)) or 0
        pending_locations=db.scalar(select(func.count(LocationReview.id)).where(LocationReview.status=="PENDING")) or 0
        pending_reviews=pending+pending_locations+pending_conflicts+pending_qualifications
        jobs=db.scalars(select(SyncJob).order_by(SyncJob.started_at.desc()).limit(5)).all()
        return {"total":total,"unique_master_opportunities":total,"source_listings_collected":source_listings,"multi_source_opportunities":multi_source,"active":active,"new_today":recent,"enabled_sources":source_count,"pending_duplicates":pending,"pending_location_reviews":pending_locations,"pending_conflicts":pending_conflicts,"pending_qualification_reviews":pending_qualifications,"pending_review_total":pending_reviews,
            # Full list (the overview shows the top 5 and an aggregate of the rest).
            "sectors":group_counts("sector",_count_pairs(db.execute(select(AUTHORITY_SECTOR).where(*visible)).scalars().all())),
            "deadline_months":deadline_months(db,visible),
            **_archive_basis(),
            "recent_jobs":[job_json(j) for j in jobs]}

def deadline_months(db,visible_conditions,limit=12):
    """Available opportunities with a not-yet-passed deadline, counted per month (grouped in Python: portable SQL)."""
    from collections import Counter
    today=local_today().isoformat()
    deadlines=db.scalars(select(Opportunity.submission_deadline).where(
        *visible_conditions,Opportunity.submission_deadline.like("____-__-__%"),
        func.substr(Opportunity.submission_deadline,1,10)>=today)).all()
    counts=Counter(value[:7] for value in deadlines)
    return [{"month":month,"count":counts[month]} for month in sorted(counts)[:limit]]

def latest_successful_sync(db):
    """The one 'آخر تحديث ناجح' value: the latest successful sync across enabled sources."""
    return db.scalar(select(func.max(Source.last_successful_sync)).where(Source.enabled.is_(True)))


@app.get("/api/status/last-update")
def last_update_status():
    """Public. Header and sources page both read this single value."""
    with SessionLocal() as db:
        value=latest_successful_sync(db)
        if value is not None and value.tzinfo is None:   # some drivers return naive UTC timestamps
            value=value.replace(tzinfo=timezone.utc)
        return {"last_successful_sync":value.isoformat() if value else None,"scope":"enabled_sources"}

@app.get("/api/data-dashboard")
def data_dashboard(q:str="",period:str="all",status:str="",sector:str="",activity:str="",sub_activity:str="",source:str="",owner:str="",location:str="",opportunity_type:str="",investment_model:str="",asset_facility_type:str="",subsector:str="",lifecycle:str="",kind:str="",booklet:str="",price_class:str="",country_id:str="",region_id:str="",governorate_id:str="",city_id:str="",geographic_scope:str=""):
    """Return SQL-aggregated executive analytics over non-merged Master Opportunities. Admin or analyst only."""
    require_staff_session()
    now=datetime.now(timezone.utc)
    period_start=_period_start(period)
    location_value=func.coalesce(func.nullif(Opportunity.district,""),func.nullif(Opportunity.city,""),"غير محدد")
    conditions=[Opportunity.merged_into_id.is_(None)]
    if period_start: conditions.append(Opportunity.first_seen_at>=period_start)
    today=local_today()
    today_iso=today.isoformat()
    with SessionLocal() as db:
        conditions.extend(_opportunity_filter_conditions(db,q=q,sector=sector,activity=activity,sub_activity=sub_activity,status=status,owner=owner,source=source,location=location,opportunity_type=opportunity_type,investment_model=investment_model,asset_facility_type=asset_facility_type,subsector=subsector,lifecycle=lifecycle,kind=kind,booklet=booklet,price_class=price_class,country_id=country_id,region_id=region_id,governorate_id=governorate_id,city_id=city_id,geographic_scope=geographic_scope)[1:])
        master_ids=select(Opportunity.id).where(*conditions)
        global_total=db.scalar(select(func.count(Opportunity.id)).where(Opportunity.merged_into_id.is_(None),_archive_visibility_condition())) or 0
        total=db.scalar(select(func.count(Opportunity.id)).where(*conditions)) or 0
        active=db.scalar(select(func.count(Opportunity.id)).where(*conditions,_available())) or 0
        # Historical = non-merged Masters in a historical status. The default current-view scope would hide them all,
        # so this count uses the same filters without that scope (the same definition as /api/filters historical_count).
        historical_conditions=[Opportunity.merged_into_id.is_(None),*_opportunity_filter_conditions(db,status_scope_all=True,q=q,sector=sector,activity=activity,sub_activity=sub_activity,status=status,owner=owner,source=source,location=location,opportunity_type=opportunity_type,investment_model=investment_model,asset_facility_type=asset_facility_type,subsector=subsector,lifecycle=lifecycle,kind=kind,booklet=booklet,price_class=price_class,country_id=country_id,region_id=region_id,governorate_id=governorate_id,city_id=city_id,geographic_scope=geographic_scope)[1:]]
        if period_start: historical_conditions.append(Opportunity.first_seen_at>=period_start)
        historical=db.scalar(select(func.count(Opportunity.id)).where(*historical_conditions,Opportunity.status.in_(HISTORICAL_STATUSES))) or 0
        recent_start=now-timedelta(days=30)
        new_30d=db.scalar(select(func.count(Opportunity.id)).where(*conditions,Opportunity.first_seen_at>=recent_start)) or 0
        source_count=db.scalar(select(func.count(func.distinct(SourceOpportunity.source_id))).join(Source,Source.id==SourceOpportunity.source_id).where(SourceOpportunity.master_opportunity_id.in_(master_ids))) or 0
        multis=select(SourceOpportunity.master_opportunity_id.label("master_id")).where(SourceOpportunity.master_opportunity_id.in_(master_ids)).group_by(SourceOpportunity.master_opportunity_id).having(func.count(func.distinct(SourceOpportunity.source_id))>1).subquery()
        multi_count=db.scalar(select(func.count()).select_from(multis)) or 0
        master_subquery=master_ids.subquery()
        by_sector=group_counts("sector",_count_pairs(db.execute(select(AUTHORITY_SECTOR).where(Opportunity.id.in_(select(master_subquery.c.id)))).scalars().all()))
        asset_type_rows=db.execute(select(AssetFacilityType.label_ar,func.count(func.distinct(OpportunityAssetFacilityType.opportunity_id)))
            .join(OpportunityAssetFacilityType,OpportunityAssetFacilityType.canonical_id==AssetFacilityType.canonical_id)
            .where(OpportunityAssetFacilityType.opportunity_id.in_(select(master_subquery.c.id)))
            .group_by(AssetFacilityType.label_ar)).all()
        by_asset_type=[{"name":display_asset_label(label),"canonical_id":f"asset_type:{label}","filter_value":label,"count":int(count)}
            for label,count in sorted(asset_type_rows,key=lambda row:(-row[1],row[0]))]
        by_status=group_counts("status",db.execute(select(Opportunity.status,func.count(Opportunity.id)).where(Opportunity.id.in_(select(master_subquery.c.id))).group_by(Opportunity.status)).all())
        by_activity=group_counts("activity",db.execute(select(Opportunity.activity,func.count(Opportunity.id)).where(Opportunity.id.in_(select(master_subquery.c.id))).group_by(Opportunity.activity)).all())
        by_sub_activity=group_counts("sub_activity",db.execute(select(Opportunity.sub_activity,func.count(Opportunity.id)).where(Opportunity.id.in_(select(master_subquery.c.id))).group_by(Opportunity.sub_activity)).all())
        by_type=group_counts("opportunity_type",db.execute(select(Opportunity.opportunity_type,func.count(Opportunity.id)).where(Opportunity.id.in_(select(master_subquery.c.id))).group_by(Opportunity.opportunity_type)).all())
        by_investment_model=group_counts("investment_model",db.execute(select(Opportunity.investment_model,func.count(Opportunity.id)).where(Opportunity.id.in_(select(master_subquery.c.id))).group_by(Opportunity.investment_model)).all())
        model_known=db.scalar(select(func.count(Opportunity.id)).where(Opportunity.id.in_(select(master_subquery.c.id)),Opportunity.investment_model.is_not(None),Opportunity.investment_model!="")) or 0
        model_review=db.scalar(select(func.count(func.distinct(OpportunityConflict.opportunity_id))).where(OpportunityConflict.field_name=="investment_model",OpportunityConflict.status=="OPEN",OpportunityConflict.opportunity_id.in_(select(master_subquery.c.id)))) or 0
        investment_model_coverage={"total":int(total),"canonical":int(model_known),"unspecified":int(total-model_known),"review":int(model_review),"canonical_percent":round(model_known*100/total,1) if total else 0}
        source_count_rows=db.execute(
            select(Source.source_key,Source.source_name_ar,func.count(func.distinct(SourceOpportunity.master_opportunity_id)))
            .select_from(Source)
            .outerjoin(SourceOpportunity,and_(SourceOpportunity.source_id==Source.id,SourceOpportunity.master_opportunity_id.in_(select(master_subquery.c.id))))
            .where(Source.enabled.is_(True)).group_by(Source.source_key,Source.source_name_ar,Source.priority)
            .order_by(func.count(func.distinct(SourceOpportunity.master_opportunity_id)).desc(),Source.priority)
        ).all()
        by_source=[{"key":key,"name":name,"count":int(count or 0),"share_percent":round((int(count or 0)*100/total),1) if total else 0} for key,name,count in source_count_rows]
        by_owner=group_counts("owner",db.execute(select(OWNER_ENTITY,func.count(Opportunity.id)).where(Opportunity.id.in_(select(master_subquery.c.id))).group_by(OWNER_ENTITY)).all())[:10]
        confirmed_geo_ids=_confirmed_location_master_ids(db)
        by_location=group_counts("location",db.execute(select(location_value,func.count(Opportunity.id)).where(Opportunity.id.in_(select(master_subquery.c.id)),Opportunity.id.in_(confirmed_geo_ids or [-1])).group_by(location_value)).all())[:12]
        # The request session can be rebound in tests or auxiliary contexts;
        # select SQL from the connection actually executing it.
        dialect=db.get_bind().dialect.name
        month_expr=func.to_char(Opportunity.first_seen_at,"YYYY-MM") if dialect=="postgresql" else func.strftime("%Y-%m",Opportunity.first_seen_at)
        timeline_start=period_start or now-timedelta(days=365)
        timeline_conditions=[*conditions,Opportunity.first_seen_at>=timeline_start]
        timeline=[]
        for month,count in db.execute(select(month_expr,func.count(Opportunity.id)).where(*timeline_conditions).group_by(month_expr).order_by(month_expr)).all():
            if not month: continue
            year,month_number=map(int,month.split("-"))
            next_month=date(year+(month_number==12),1 if month_number==12 else month_number+1,1)
            timeline.append({"month":month,"start_date":f"{month}-01","end_date":(next_month-timedelta(days=1)).isoformat(),"count":int(count)})
        deadline_scope=[*conditions,_available()]
        deadline_population=db.execute(select(Opportunity.id,Opportunity.submission_deadline).where(*deadline_scope)).all()
        deadline_ids=classify_deadline_population(deadline_population,today)
        deadline_rows=db.execute(select(Opportunity.id,Opportunity.title_ar,Opportunity.opportunity_owner,Opportunity.submission_deadline,Opportunity.primary_publication_platform).where(Opportunity.id.in_([master_id for key,ids in deadline_ids.items() if key!="no_deadline" for master_id in ids] or [-1])).order_by(Opportunity.submission_deadline,Opportunity.id).limit(8)).all()
        deadlines=[]
        for opportunity_id,title,organization,deadline,source_name in deadline_rows:
            try: days=(date.fromisoformat(deadline)-today).days
            except (TypeError,ValueError): continue
            deadlines.append({"id":opportunity_id,"title":title,"owner":organization,"deadline":deadline,"days_remaining":days,"source":source_name})
        deadline_base=[*deadline_scope,Opportunity.submission_deadline.is_not(None),Opportunity.submission_deadline.like("____-__-__"),Opportunity.submission_deadline>=today_iso]
        deadline_30d=db.scalar(select(func.count(Opportunity.id)).where(*deadline_base,Opportunity.submission_deadline<=(today+timedelta(days=30)).isoformat())) or 0
        deadline_buckets=[{"key":key,"label":label,"color":color,"count":len(deadline_ids[key])} for key,label,color,_,_ in DEADLINE_BUCKETS]
        deadline_trend_counts={}
        reliable_future_ids=[master_id for key,ids in deadline_ids.items() if key!="no_deadline" for master_id in ids]
        trend_rows=db.scalars(select(Opportunity.submission_deadline).where(Opportunity.id.in_(reliable_future_ids or [-1])).order_by(Opportunity.submission_deadline)).all()
        for raw_deadline in trend_rows:
            try: parsed_deadline=date.fromisoformat(raw_deadline)
            except (TypeError,ValueError): continue
            month=parsed_deadline.strftime("%Y-%m")
            deadline_trend_counts[month]=deadline_trend_counts.get(month,0)+1
        deadline_trend=[]
        for month,count in sorted(deadline_trend_counts.items()):
            year,month_number=map(int,month.split("-"))
            next_month=date(year+(month_number==12),1 if month_number==12 else month_number+1,1)
            deadline_trend.append({"month":month,"start_date":f"{month}-01","end_date":(next_month-timedelta(days=1)).isoformat(),"count":count})
        completeness_fields={
            "owner":and_(Opportunity.opportunity_owner.is_not(None),Opportunity.opportunity_owner!=""),
            "sector":and_(AUTHORITY_SECTOR.is_not(None),AUTHORITY_SECTOR!=""),
            "location":or_(and_(Opportunity.location_description.is_not(None),Opportunity.location_description!=""),and_(Opportunity.district.is_not(None),Opportunity.district!="")),
            "deadline":and_(Opportunity.submission_deadline.is_not(None),Opportunity.submission_deadline!=""),
            "reference":and_(Opportunity.reference_number.is_not(None),Opportunity.reference_number!=""),
            "area":Opportunity.land_area_sqm.is_not(None),
        }
        complete_counts={key:db.scalar(select(func.sum(case((condition,1),else_=0))).where(*conditions)) or 0 for key,condition in completeness_fields.items()}
        completeness=[{"key":key,"label":label,"count":int(complete_counts[key]),"total":int(total),"percent":round((complete_counts[key]/total)*100,1) if total else 0} for key,label in [("owner","الجهة المالكة"),("sector","القطاع"),("location","تفاصيل الموقع"),("deadline","الموعد النهائي"),("reference","الرقم المرجعي"),("area","المساحة")]]
        area_totals={}
        for raw,area,count in _area_groups(db.execute(select(AUTHORITY_SECTOR,Opportunity.land_area_sqm).where(Opportunity.id.in_(select(master_subquery.c.id)),Opportunity.land_area_sqm.is_not(None))).all()):
            label=canonical_value("sector",raw);aggregate=area_totals.setdefault(label,{"name":label,"area_sqm":0.0,"count":0})
            aggregate["area_sqm"]+=float(area or 0);aggregate["count"]+=int(count)
        area_by_sector=sorted(({**row,"area_sqm":round(row["area_sqm"],2)} for row in area_totals.values()),key=lambda row:(-row["area_sqm"],comparison_key(row["name"])))[:8]
        source_health=[{"status":key or "UNKNOWN","count":int(count)} for key,count in db.execute(select(Source.technical_health,func.count(Source.id)).where(Source.enabled.is_(True)).group_by(Source.technical_health).order_by(func.count(Source.id).desc())).all()]
        source_coverage=[{"status":key or "UNKNOWN_COVERAGE","count":int(count)} for key,count in db.execute(select(Source.coverage_status,func.count(Source.id)).where(Source.enabled.is_(True)).group_by(Source.coverage_status).order_by(func.count(Source.id).desc())).all()]
        source_rows=db.execute(select(Source.source_key,Source.source_name_ar,Source.technical_health,Source.coverage_status,Source.last_successful_sync).where(Source.enabled.is_(True)).order_by(Source.priority,Source.source_name_ar)).all()
        source_list=[{"key":key,"name":name,"health":health,"coverage":coverage,"last_successful_sync":last.isoformat() if last else None} for key,name,health,coverage,last in source_rows]
        pending_duplicates=db.scalar(select(func.count(DuplicateCandidate.id)).where(DuplicateCandidate.status=="PENDING")) or 0
        pending_locations=db.scalar(select(func.count(LocationReview.id)).where(LocationReview.status=="PENDING")) or 0
        open_taxonomy=db.scalar(select(func.count(OpportunityConflict.id)).where(OpportunityConflict.status=="OPEN",OpportunityConflict.conflict_type=="TAXONOMY_CONFLICT")) or 0
        open_fields=db.scalar(select(func.count(OpportunityConflict.id)).where(OpportunityConflict.status=="OPEN",OpportunityConflict.conflict_type=="FIELD_VALUE_CONFLICT")) or 0
        multi_examples=db.execute(
            select(Opportunity.id,Opportunity.title_ar,Opportunity.opportunity_owner)
            .where(Opportunity.id.in_(select(multis.c.master_id)))
            .order_by(Opportunity.last_updated_at.desc())
            .limit(4)
        ).all()
        recent_opportunities=db.execute(
            select(Opportunity.id,Opportunity.title_ar,Opportunity.opportunity_owner,AUTHORITY_SECTOR,Opportunity.status,Opportunity.submission_deadline)
            .where(*conditions).order_by(Opportunity.last_updated_at.desc(),Opportunity.id.desc()).limit(8)
        ).all()
        last_update=latest_successful_sync(db)
        sectors,_,sector_ids=_canonical_option_data(db,AUTHORITY_SECTOR,"sector")
        statuses,_,status_ids=_canonical_option_data(db,Opportunity.status,"status")
        owners,_,owner_ids=_canonical_option_data(db,OWNER_ENTITY,"owner")
        locations,location_counts,location_ids,location_hierarchy=_location_option_data(db)
        types,_,type_ids=_canonical_option_data(db,Opportunity.opportunity_type,"opportunity_type")
        activities,_,activity_ids=_canonical_option_data(db,Opportunity.activity,"activity")
        sub_activities,_,sub_activity_ids=_canonical_option_data(db,Opportunity.sub_activity,"sub_activity")
        investment_models,_,investment_model_ids=_canonical_option_data(db,Opportunity.investment_model,"investment_model")
        asset_facility_types,_,asset_facility_type_ids=_asset_facility_type_options(db)
        subsectors,_,subsector_ids=_canonical_option_data(db,Opportunity.subsector,"subsector")
        sources=[{"key":key,"name":name} for key,name in db.execute(select(Source.source_key,Source.source_name_ar).order_by(Source.priority)).all()]
        options={"sectors":sectors,"statuses":statuses,"sources":sources,"owners":owners,"locations":locations,"location_hierarchy":location_hierarchy,"types":types,"activities":activities,"sub_activities":sub_activities,"investment_models":investment_models,"asset_facility_types":asset_facility_types,"subsectors":subsectors}
        option_ids={"sectors":sector_ids,"statuses":status_ids,"owners":owner_ids,"locations":location_ids,"types":type_ids,"activities":activity_ids,"sub_activities":sub_activity_ids,"investment_models":investment_model_ids,"asset_facility_types":asset_facility_type_ids,"subsectors":subsector_ids,"sources":{source["name"]:source["key"] for source in sources}}
        return {"generated_at":now.isoformat(),"as_of_date":today_iso,"global_total":int(global_total),**_archive_basis(),"filters":{"q":q,"period":period,"status":status,"sector":sector,"activity":activity,"sub_activity":sub_activity,"source":source,"owner":owner,"location":location,"opportunity_type":opportunity_type,"investment_model":investment_model,"asset_facility_type":asset_facility_type,"subsector":subsector,"lifecycle":lifecycle,"country_id":country_id,"region_id":region_id,"governorate_id":governorate_id,"city_id":city_id,"geographic_scope":geographic_scope},"options":options,"option_ids":option_ids,
            "kpis":{"total":total,"active":active,"new_30d":new_30d,"historical":historical,"sources":source_count,"enabled_sources":len(source_list),"deadline_30d":int(deadline_30d),"deadline_distribution_total":int(active),"multi_source":multi_count,"multi_source_percent":round(multi_count*100/total,1) if total else 0},
            "by_sector":by_sector,"by_asset_type":by_asset_type,"by_status":by_status,"by_activity":by_activity,"by_sub_activity":by_sub_activity,"by_type":by_type,"by_investment_model":by_investment_model,"investment_model_coverage":investment_model_coverage,"by_source":by_source,"by_owner":by_owner,"by_location":by_location,"timeline":timeline,"deadlines":deadlines,"deadline_buckets":deadline_buckets,"deadline_trend":deadline_trend,
            "multi_source_examples":[{"id":item[0],"title":item[1],"owner":item[2]} for item in multi_examples],"recent_opportunities":[{"id":row[0],"title":row[1],"owner":row[2],"sector":canonical_value("sector",row[3]),"status":canonical_value("status",row[4]),"deadline":row[5]} for row in recent_opportunities],"source_health":source_health,"source_coverage":source_coverage,"sources":source_list,
            "data_quality":{"pending_duplicates":pending_duplicates,"pending_locations":pending_locations,"open_taxonomy_conflicts":open_taxonomy,"open_field_conflicts":open_fields},
            "completeness":completeness,"area_by_sector":area_by_sector,"latest_source_update":last_update.isoformat() if last_update else None}

@app.get("/api/opportunities")
def opportunities(q:str="",sector:str="",sector_values:str="",activity:str="",sub_activity:str="",status:str="",source:str="",owner:str="",location:str="",opportunity_type:str="",investment_model:str="",asset_facility_type:str="",subsector:str="",lifecycle:str="",kind:str="",country_id:str="",region_id:str="",governorate_id:str="",city_id:str="",geographic_scope:str="",period:str="all",created_after:str="",created_before:str="",deadline_after:str="",deadline_before:str="",deadline_status:str="",map_ids:str="",sort_by:str="",sort_order:str="desc",booklet:str="",price_class:str="",relisted:str="",limit:int=Query(50,ge=1,le=500),offset:int=Query(0,ge=0)):
    if booklet and booklet not in BOOKLET_FILTERS:
        raise HTTPException(422,"قيمة مرشح الكراسة غير صالحة")
    with SessionLocal() as db:
        query=select(Opportunity).where(Opportunity.merged_into_id.is_(None)).options(selectinload(Opportunity.source_records).selectinload(SourceOpportunity.source),selectinload(Opportunity.asset_facility_type_assignments).selectinload(OpportunityAssetFacilityType.asset_type))
        count_query=select(func.count(func.distinct(Opportunity.id))).select_from(Opportunity).where(Opportunity.merged_into_id.is_(None))
        _role=(request_context.get().get("user") or {}).get("role")
        _scope_all=bool(status) and status in ADMIN_ONLY_GROUPS and _role in ("admin","analyst")
        if relisted not in ("", "1"): raise HTTPException(422,"قيمة مرشح سبق طرحها غير صالحة")
        filters=_opportunity_filter_conditions(db,status_scope_all=_scope_all,relisted=relisted,q=q,sector=sector,activity=activity,sub_activity=sub_activity,status=status,owner=owner,source=source,location=location,opportunity_type=opportunity_type,investment_model=investment_model,asset_facility_type=asset_facility_type,subsector=subsector,lifecycle=lifecycle,kind=kind,booklet=booklet,price_class=price_class,country_id=country_id,region_id=region_id,governorate_id=governorate_id,city_id=city_id,geographic_scope=geographic_scope)
        if deadline_status: filters.extend(_deadline_status_conditions(db,deadline_status))
        if sector_values: filters.append(_sector_values_filter_condition(db,sector_values))
        period_start=_period_start(period)
        if period_start: filters.append(Opportunity.first_seen_at>=period_start)
        if map_ids:
            try: selected_map_ids=sorted({int(value) for value in map_ids.split(",") if value.strip()})
            except ValueError: raise HTTPException(422,"معرّفات الخريطة غير صالحة")
            if not selected_map_ids: raise HTTPException(422,"معرّفات الخريطة غير صالحة")
            filters.append(Opportunity.id.in_(selected_map_ids))
        for condition in filters[1:]: query=query.where(condition);count_query=count_query.where(condition)
        if created_after:
            try: boundary=datetime.fromisoformat(created_after).replace(tzinfo=timezone.utc)
            except ValueError: raise HTTPException(422,"تاريخ البداية غير صالح")
            query=query.where(Opportunity.first_seen_at>=boundary);count_query=count_query.where(Opportunity.first_seen_at>=boundary)
        if created_before:
            try: boundary=datetime.fromisoformat(created_before).replace(tzinfo=timezone.utc)+timedelta(days=1)
            except ValueError: raise HTTPException(422,"تاريخ النهاية غير صالح")
            query=query.where(Opportunity.first_seen_at<boundary);count_query=count_query.where(Opportunity.first_seen_at<boundary)
        for deadline_condition in _deadline_range_conditions(deadline_after, deadline_before):
            query=query.where(deadline_condition);count_query=count_query.where(deadline_condition)
        # last_updated_at is not unique (source synchronization can update many
        # Masters in the same transaction). The Master ID tie-breaker makes
        # offset pagination deterministic across adjacent requests.
        sort_columns={"title":Opportunity.title_ar,"owner":Opportunity.opportunity_owner,"sector":AUTHORITY_SECTOR,
            "activity":Opportunity.activity,"area":Opportunity.land_area_sqm,"deadline":Opportunity.submission_deadline,
            "status":Opportunity.status}
        sort_column=sort_columns.get(sort_by)
        if sort_column is not None:
            primary=sort_column.asc().nullslast() if sort_order=="asc" else sort_column.desc().nullslast()
            ordering=(primary,Opportunity.id.desc())
        else:
            ordering=(Opportunity.last_updated_at.desc(),Opportunity.id.desc())
        rows=db.scalars(query.order_by(*ordering).limit(limit).offset(offset)).unique().all()
        count=db.scalar(count_query) or 0
        row_ids=[row.id for row in rows]
        pending=_pending_location_reviews_by_master(db,row_ids)
        source_locations=_source_location_values_by_master(db,row_ids)
        booklets=_booklet_summary_by_master(db,row_ids)
        prices=_price_by_master(db,row_ids)
        relisted_ids=set(db.scalars(select(OpportunityRelisting.new_master_id).where(OpportunityRelisting.new_master_id.in_(row_ids))).all()) if row_ids else set()
        dead_ids=dead_record_ids(db)
        items=[]
        for row in rows:
            item=opp_json(row,_opportunity_geography(db,row,pending,source_locations),not_found_ids=dead_ids)
            item["booklet"]=booklets.get(row.id)
            item["booklet_price"]=_public_price_for(prices.get(row.id))
            item["rent_per_m2"]=public_rent_for(prices.get(row.id))
            item["previously_listed"]=row.id in relisted_ids
            items.append(item if requester_sees_internal_detail() else investor_opportunity(item))
        return {"items":items,"total":count,"limit":limit,"offset":offset,**_archive_basis()}

def _published_booklet_rows():
    """Published booklets bound to their exact source record and current Master (as the detail view requires)."""
    return (select(OpportunityDocument.opportunity_id.label("opportunity_id"), investor_level_sql().label("level"))
            .join(SourceOpportunity, and_(OpportunityDocument.source_opportunity_id==SourceOpportunity.id,
                                          OpportunityDocument.source_id==SourceOpportunity.source_id,
                                          SourceOpportunity.master_opportunity_id==OpportunityDocument.opportunity_id))
            .where(OpportunityDocument.publication_status=="APPROVED",
                   OpportunityDocument.document_category=="TERMS_AND_CONDITIONS_BOOKLET",
                   not_superseded_sql()))

def _published_booklet_opportunities(level:str|None):
    booklets=_published_booklet_rows().subquery()
    query=select(booklets.c.opportunity_id).where(booklets.c.level.is_not(None))
    return query.where(booklets.c.level==level) if level else query

PRICE_FILTERS = {"free": FREE, "paid": PAID, "no_booklet": NO_BOOKLET, "unknown": UNKNOWN}

def _price_by_master(db, master_ids=None) -> dict[int, dict]:
    return price_by_master(db, master_ids)

def _public_price_for(price: dict | None) -> dict | None:
    return public_price_for(price)

def _price_class_condition(db, price_class: str):
    if price_class not in PRICE_FILTERS: raise HTTPException(422,"قيمة مرشح قيمة الكراسة غير صالحة")
    prices = _price_by_master(db)
    if PRICE_FILTERS[price_class] == UNKNOWN:
        return Opportunity.id.not_in([mid for mid, p in prices.items() if p["class"] in (FREE, PAID, NO_BOOKLET)])
    return Opportunity.id.in_([mid for mid, p in prices.items() if p["class"] == PRICE_FILTERS[price_class]])

def _price_option_counts(db) -> dict:
    """Counts per price option over the displayed Masters, so each count equals its list total."""
    prices = _price_by_master(db)
    available = db.scalars(select(Opportunity.id).where(Opportunity.merged_into_id.is_(None), _available())).all()
    counts = {"free": 0, "paid": 0, "no_booklet": 0, "unknown": 0}
    for master_id in available:
        counts[{FREE: "free", PAID: "paid", NO_BOOKLET: "no_booklet"}.get(prices.get(master_id, {}).get("class"), "unknown")] += 1
    return counts

def _booklet_summary_by_master(db,master_ids:list[int])->dict[int,dict]:
    """Best investor-facing booklet level per Master, for the list badge."""
    if not master_ids: return {}
    from .document_collection.access import LEVEL_RANK
    summary={}
    for opportunity_id,level in db.execute(_published_booklet_rows().where(OpportunityDocument.opportunity_id.in_(master_ids))).all():
        if level is None: continue
        current=summary.get(opportunity_id)
        if current is None or LEVEL_RANK[level]>LEVEL_RANK[current["level"]]:
            summary[opportunity_id]={"level":level}
    return summary

@app.get("/api/data-dashboard/geography")
def data_dashboard_geography(q:str="",period:str="all",status:str="",sector:str="",activity:str="",sub_activity:str="",source:str="",owner:str="",location:str="",opportunity_type:str="",investment_model:str="",asset_facility_type:str="",subsector:str="",lifecycle:str="",kind:str="",booklet:str="",price_class:str="",country_id:str="",region_id:str="",governorate_id:str="",city_id:str="",geographic_scope:str=""):
    """Keep the existing local map unless an explicitly gated national map is ready."""
    period_start=_period_start(period)
    geometry=_alahsa_boundary_geometry()
    with SessionLocal() as db:
        conditions=_opportunity_filter_conditions(db,q=q,sector=sector,activity=activity,sub_activity=sub_activity,status=status,owner=owner,source=source,location=location,opportunity_type=opportunity_type,investment_model=investment_model,asset_facility_type=asset_facility_type,subsector=subsector,lifecycle=lifecycle,kind=kind,booklet=booklet,price_class=price_class,country_id=country_id,region_id=region_id,governorate_id=governorate_id,city_id=city_id,geographic_scope=geographic_scope)
        if period_start: conditions.append(Opportunity.first_seen_at>=period_start)
        dataset,readiness=_geographic_reference_readiness(db)
        _,features=_geographic_feature_state(db)
        if features["national_map_enabled"]:
            return _national_map_payload(db,conditions,{**readiness,"dataset_version":dataset.version})
        masters=db.scalars(select(Opportunity).where(*conditions).order_by(Opportunity.id).options(selectinload(Opportunity.source_records).selectinload(SourceOpportunity.source))).all()
        total=len(masters)
        by_id={item.id:item for item in masters}
        coordinate_count=sum(1 for item in masters if item.latitude is not None and item.longitude is not None)
        missing_count=total-coordinate_count
        furas_rows=db.execute(
            select(SourceOpportunity.master_opportunity_id,SourceOpportunity.raw_data_json)
            .join(Source,Source.id==SourceOpportunity.source_id)
            .where(Source.source_key=="furas",SourceOpportunity.master_opportunity_id.in_(by_id or [-1]))
        ).all()
        source_geometry={}
        for master_id,raw in furas_rows:
            raw=raw or {}; point=raw.get("geometry") or {}
            try: x=float(point["x"]); y=float(point["y"])
            except (KeyError,TypeError,ValueError): continue
            item=by_id.get(master_id)
            if item and item.latitude is not None and item.longitude is not None and abs(item.longitude-x)<1e-8 and abs(item.latitude-y)<1e-8:
                source_geometry[master_id]=(x,y)
        boundary_excluded=0
        unverified=coordinate_count-len(source_geometry)
        grouped={}
        review_points=[]
        for master_id,(longitude,latitude) in source_geometry.items():
            if not (-180<=longitude<=180 and -90<=latitude<=90):
                unverified+=1;continue
            if not _geojson_contains(geometry,longitude,latitude):
                boundary_excluded+=1
                outlier=by_id[master_id]
                review_points.append({"id":master_id,"reference":outlier.reference_number or outlier.canonical_id,
                    "source":sorted({link.source.source_key for link in outlier.source_records if link.source}),
                    "latitude":latitude,"longitude":longitude,"reason":"خارج حدود المحافظة"})
                continue
            key=(round(latitude,7),round(longitude,7))
            bucket=grouped.setdefault(key,[])
            bucket.append(by_id[master_id])
        points=[]
        for (latitude,longitude),items in grouped.items():
            item_kinds=[kind_for(item.submission_deadline,item.status,[link.source.source_key for link in item.source_records if link.source]) for item in items]
            points.append({
                "latitude":latitude,"longitude":longitude,"count":len(items),
                "active_count":sum(1 for item in items if is_available(item.status,expired=False)),
                "ids":[item.id for item in items],
                "title":items[0].title_ar if len(items)==1 else f"{counted(len(items), 'فرصة')} في الموقع نفسه",
                "location":canonical_value("location",items[0].district or items[0].city),
                "sector":authority_label_for(items[0]),
                "kinds":sorted(set(item_kinds)),
                "tender_count":sum(1 for kind in item_kinds if kind==TENDER),
                "promotional_count":sum(1 for kind in item_kinds if kind==OPEN),
            })
        mapped_count=sum(len(point["ids"]) for point in points)
        eligible_ids={master_id for point in points for master_id in point["ids"]}
        coordinate_metrics=_geographic_coordinate_metrics(masters,eligible_ids)
        payload={"map_scope":"AL_AHSA","boundary":{"name":"محافظة الأحساء","source":"geoBoundaries / OpenStreetMap","license":"CC BY-SA 2.0"},
            "counts":{"total":total,"coordinate_records":coordinate_count,"exact_mapped":mapped_count,"locality_mapped":0,"missing_coordinates":missing_count,"outside_boundary":boundary_excluded,"unverified_coordinates":unverified,"unmapped":total-mapped_count,**coordinate_metrics},
            "points":points,"coordinate_precision":"مصدرية مباشرة WGS84؛ تطابق هندسة سجل Furas الخام، 7 منازل عشرية في العرض"}
        # Review points (outside-boundary records with their source keys) are staff-only: the key is absent for everyone else.
        if requester_is_admin(): payload["review_points"]=review_points
        return payload

@app.get("/api/geography/catalog")
def geographic_reference_catalog():
    """Expose nationwide selectors only after readiness and feature-flag checks pass."""
    with SessionLocal() as db:
        dataset,readiness=_geographic_reference_readiness(db)
        _,features=_geographic_feature_state(db)
        levels=[]
        payload=[]
        if dataset and readiness["ready"]:
            coverage=dataset.coverage_json or {}
            levels=["region"]
            if coverage.get("governorate") is True: levels.append("governorate")
            if coverage.get("city") is True: levels.append("city")
            counts={level:int(db.scalar(select(func.count(GeographicReferenceUnit.id)).where(
                GeographicReferenceUnit.dataset_id==dataset.id,GeographicReferenceUnit.level==level)) or 0)
                for level in ("country","region","governorate","city")}
            payload=[{"dataset_key":dataset.dataset_key,"version":dataset.version,"effective_date":dataset.effective_date,
                "operator":dataset.operator,"source_url":dataset.source_url,"license_name":dataset.license_name,
                "content_sha256":dataset.content_sha256,"coverage_by_level":coverage,
                "counts_by_level":counts,"is_current":dataset.is_current}]
        status="READY" if readiness["ready"] else "NO_VERIFIED_REFERENCE"
        if readiness["ready"] and not features["national_ui_enabled"]: status="NATIONAL_UI_DISABLED"
        return {"enabled":features["national_ui_enabled"],"complete":bool(readiness["ready"]),
            "reference_ready":readiness["ready"],"readiness_reasons":readiness["reasons"],
            "available_selector_levels":levels if features["national_ui_enabled"] else [],
            "candidate_selector_levels":levels,"national_ui_enabled":features["national_ui_enabled"],
            "national_map_enabled":features["national_map_enabled"],
            "national_dashboard_enabled":features["national_dashboard_enabled"],
            "status":status,"datasets":payload}


@app.get("/api/geography/options")
def geographic_reference_options(level:str=Query(...),parent_id:str=""):
    if level not in {"region","governorate","city"}:
        raise HTTPException(422,"مستوى الموقع الجغرافي غير صالح.")
    with SessionLocal() as db:
        dataset,readiness=_geographic_reference_readiness(db)
        _,features=_geographic_feature_state(db)
        if not readiness["ready"]:
            raise HTTPException(422,"مرشحات الموقع الوطني غير متاحة.")
        coverage=dataset.coverage_json or {}
        if coverage.get(level) is not True:
            raise HTTPException(422,"هذا المستوى غير متوفر في المرجع المعتمد.")
        all_units=db.scalars(select(GeographicReferenceUnit).where(
            GeographicReferenceUnit.dataset_id==dataset.id)).all()
        query=select(GeographicReferenceUnit).where(
            GeographicReferenceUnit.dataset_id==dataset.id,GeographicReferenceUnit.level==level)
        if level in {"governorate","city"}:
            if not parent_id:
                raise HTTPException(422,"يلزم تحديد المستوى الأب.")
            parent_level="region" if level=="governorate" else "governorate"
            parent=db.scalar(select(GeographicReferenceUnit).where(
                GeographicReferenceUnit.dataset_id==dataset.id,GeographicReferenceUnit.level==parent_level,
                GeographicReferenceUnit.external_id==parent_id))
            if parent is None:
                raise HTTPException(422,"معرّف المستوى الأب غير موجود في الإصدار المعتمد.")
            query=query.where(GeographicReferenceUnit.parent_id==parent.id)
        rows=db.scalars(query.order_by(GeographicReferenceUnit.name_ar,GeographicReferenceUnit.external_id)).all()
        counts=_geography_master_membership_counts(db,dataset.id,all_units)
        return {"level":level,"parent_id":parent_id or None,"dataset_version":dataset.version,
                "items":[{"id":row.external_id,"name_ar":row.name_ar,"name_en":row.name_en,
                          "parent_id":row.parent_external_id,
                          "unique_masters":counts.get(level,{}).get(row.external_id,0)} for row in rows]}


@app.get("/api/geography/filter-options")
def geographic_filter_options():
    """Return the positive-coverage Region/Governorate list for the opportunity filter."""
    with SessionLocal() as db:
        dataset,readiness=_geographic_reference_readiness(db)
        if dataset is None or not readiness["ready"]:
            raise HTTPException(422,"مرشحات الموقع الجغرافي غير متاحة.")
        units=db.scalars(select(GeographicReferenceUnit).where(
            GeographicReferenceUnit.dataset_id==dataset.id).order_by(
                GeographicReferenceUnit.level,GeographicReferenceUnit.name_ar,
                GeographicReferenceUnit.external_id)).all()
        by_id={unit.id:unit for unit in units}
        counts=_geography_master_membership_counts(db,dataset.id,units)
        result={"regions":[],"governorates":[],"dataset_version":dataset.version}
        for unit in units:
            if unit.level not in {"region","governorate"}:
                continue
            arabic_alias=next((alias for alias in (unit.aliases_json or [])
                if any("\u0600"<=char<="\u06ff" for char in alias)
                and comparison_key(alias)==comparison_key(unit.name_ar)),None)
            item={"id":unit.external_id,"name_ar":unit.name_ar,
                "display_name_ar":arabic_alias or unit.name_ar,
                "unique_masters":counts[unit.level].get(unit.external_id,0)}
            if unit.level=="region":
                result["regions"].append(item)
            else:
                parent=by_id.get(unit.parent_id)
                item["parent_id"]=parent.external_id if parent else unit.parent_external_id
                result["governorates"].append(item)
        return result


def _verified_coordinate_points(opportunity):
    """Return only source-evidenced physical points; scope labels never create points."""
    provenance=opportunity.coordinate_provenance_json
    if not isinstance(provenance,dict):
        return []
    scope=opportunity.geographic_scope
    if scope in {"NATIONWIDE","REGION_WIDE","UNSPECIFIED"}:
        return []
    def valid_point(latitude,longitude,evidence):
        if not isinstance(evidence,dict):
            return None
        boundary=evidence.get("boundary_validation") or {}
        if (evidence.get("verified") is not True
                or evidence.get("verification_method")!="DIRECT_SOURCE_COORDINATE"
                or evidence.get("source_record_identity_matches") is not True
                or evidence.get("source_record_id") is None
                or not evidence.get("source_opportunity_id")
                or boundary.get("status")!="VERIFIED_IN_SAUDI"
                or boundary.get("method")!="POINT_IN_OFFICIAL_REGION_POLYGON"
                or not str(evidence.get("source_url") or "").startswith("https://")):
            return None
        try:
            lat=float(latitude);lon=float(longitude)
            source_lat=float(evidence.get("source_latitude"));source_lon=float(evidence.get("source_longitude"))
        except (TypeError,ValueError):
            return None
        if not (-90<=lat<=90 and -180<=lon<=180):
            return None
        if abs(lat-source_lat)>1e-7 or abs(lon-source_lon)>1e-7:
            return None
        return (round(lat,7),round(lon,7))
    if isinstance(provenance.get("locations"),list):
        return sorted({point for item in provenance["locations"] if isinstance(item,dict)
                       if (point:=valid_point(item.get("latitude"),item.get("longitude"),item)) is not None})
    point=valid_point(opportunity.latitude,opportunity.longitude,provenance)
    return [point] if point else []


def _national_map_payload(db,conditions,readiness):
    rows=db.scalars(select(Opportunity).where(*conditions).order_by(Opportunity.id)).all()
    grouped={}
    mapped_masters=set()
    for row in rows:
        for latitude,longitude in _verified_coordinate_points(row):
            mapped_masters.add(row.id)
            grouped.setdefault((latitude,longitude),[]).append(row)
    points=[]
    for (latitude,longitude),items in sorted(grouped.items()):
        ids=sorted({item.id for item in items})
        points.append({"latitude":latitude,"longitude":longitude,"count":len(ids),
            "active_count":sum(1 for item in items if item.id in ids and is_available(item.status,expired=False)),
            "ids":ids,"title":items[0].title_ar if len(ids)==1 else f"{counted(len(ids), 'فرصة')} في الموقع نفسه",
            "location":canonical_value("location",items[0].district or items[0].city),
            "sector":authority_label_for(items[0])})
    total=len(rows);mapped=len(mapped_masters)
    coordinate_metrics=_geographic_coordinate_metrics(rows,mapped_masters)
    return {"map_scope":"NATIONAL","boundary":None,
        "counts":{"total":total,"coordinate_records":mapped,"exact_mapped":mapped,
            "locality_mapped":0,"missing_coordinates":total-mapped,"outside_boundary":0,
            "unverified_coordinates":sum(1 for row in rows if (row.latitude is not None or row.longitude is not None)
                and not _verified_coordinate_points(row)),"unmapped":total-mapped,**coordinate_metrics},
        "points":points,"coordinate_precision":"Only verified source coordinates are returned; broad scopes and unknown locations have no marker.",
        "dataset_version":readiness.get("dataset_version")}


def _geographic_coordinate_metrics(rows,eligible_master_ids):
    """Calculate literal coordinate presence separately from map eligibility.

    ``rows`` is already restricted to current, non-merged Masters by the map
    endpoint's normal filter conditions. A pair is missing if either member
    is absent from both the Master coordinate columns and stored coordinate
    provenance/location pairs. Existing ``exact_mapped`` and ``unmapped``
    remain the compatible counts for eligible and ineligible records.
    """
    eligible_ids=set(eligible_master_ids)
    def pair_present(latitude,longitude):
        return all(value is not None and str(value).strip() for value in (latitude,longitude))
    def has_stored_pair(row):
        if pair_present(row.latitude,row.longitude):
            return True
        provenance=getattr(row,"coordinate_provenance_json",None)
        if not isinstance(provenance,dict):
            return False
        if pair_present(provenance.get("source_latitude"),provenance.get("source_longitude")):
            return True
        locations=provenance.get("locations")
        return isinstance(locations,list) and any(
            isinstance(location,dict) and pair_present(location.get("latitude"),location.get("longitude"))
            for location in locations
        )
    return {
        "truly_missing_coordinates":sum(
            1 for row in rows if not has_stored_pair(row)
        ),
        "coordinates_present_but_not_map_eligible":sum(
            1 for row in rows
            if has_stored_pair(row)
            and row.id not in eligible_ids
        ),
    }


@app.get("/api/data-dashboard/geography-summary")
def data_dashboard_geography_summary(request:Request):
    with SessionLocal() as db:
        dataset,readiness=_geographic_reference_readiness(db)
        features=geographic_feature_state(readiness["ready"])
        if not readiness["ready"] or not features["national_dashboard_enabled"]:
            raise HTTPException(404,"المؤشرات الجغرافية الوطنية غير مفعّلة.")
        allowed={"q","sector","activity","sub_activity","status","owner","source","location","opportunity_type",
            "investment_model","asset_facility_type","subsector","lifecycle","country_id","region_id",
            "governorate_id","city_id","geographic_scope"}
        query_values={key:request.query_params.get(key,"") for key in allowed}
        conditions=_opportunity_filter_conditions(db,**query_values)
        period_start=_period_start(request.query_params.get("period", "all"))
        if period_start: conditions.append(Opportunity.first_seen_at>=period_start)
        rows=db.scalars(select(Opportunity).where(*conditions).order_by(Opportunity.id)).all()
        units=db.scalars(select(GeographicReferenceUnit).where(
            GeographicReferenceUnit.dataset_id==dataset.id)).all()
        by_id={unit.id:unit for unit in units}
        master_units={row.id:set() for row in rows}
        for row in rows:
            if row.geography_reference_unit_id in by_id:
                master_units[row.id].add(row.geography_reference_unit_id)
        if rows:
            memberships=db.execute(select(SourceOpportunity.master_opportunity_id,
                GeographicReferenceUnit.id).join(
                OpportunityLocation,OpportunityLocation.geography_reference_unit_id==GeographicReferenceUnit.id)
                .join(SourceOpportunity,SourceOpportunity.id==OpportunityLocation.source_opportunity_id)
                .where(SourceOpportunity.master_opportunity_id.in_([row.id for row in rows]),
                       GeographicReferenceUnit.dataset_id==dataset.id).distinct()).all()
            for master_id,unit_id in memberships:
                master_units[master_id].add(unit_id)
        region_members={};governorate_members={}
        scope_counts={scope:0 for scope in sorted(GEOGRAPHIC_SCOPES)}
        mapped_unique=0
        for row in rows:
            scope=row.geographic_scope or "UNCLASSIFIED"
            scope_counts[scope]=scope_counts.get(scope,0)+1
            if _verified_coordinate_points(row): mapped_unique+=1
            for unit_id in master_units[row.id]:
                unit=by_id[unit_id]
                if unit.level=="region":
                    region_members.setdefault(unit.external_id,set()).add(row.id)
                elif unit.level=="governorate":
                    region=by_id.get(unit.parent_id)
                    governorate_members.setdefault(unit.external_id,set()).add(row.id)
                    if region: region_members.setdefault(region.external_id,set()).add(row.id)
                elif unit.level=="city":
                    governorate=by_id.get(unit.parent_id)
                    region=by_id.get(governorate.parent_id) if governorate else None
                    if governorate: governorate_members.setdefault(governorate.external_id,set()).add(row.id)
                    if region: region_members.setdefault(region.external_id,set()).add(row.id)
        regions=[{"id":unit.external_id,"name_ar":unit.name_ar,"unique_masters":len(region_members.get(unit.external_id,set()))}
                 for unit in units if unit.level=="region"]
        governorates=[{"id":unit.external_id,"name_ar":unit.name_ar,
            "region_id":unit.parent_external_id,"unique_masters":len(governorate_members.get(unit.external_id,set()))}
            for unit in units if unit.level=="governorate"]
        return {"dataset_version":dataset.version,"unique_master_total":len(rows),"by_region":regions,
            "by_governorate":governorates,"scope_counts":scope_counts,
            "mapped_unique_masters":mapped_unique,
            "unspecified_unique_masters":scope_counts.get("UNSPECIFIED",0),
            "membership_counts_are_non_additive":True}


@app.get("/api/source-geographic-coverage")
def source_geographic_coverage_matrix():
    with SessionLocal() as db:
        dataset,readiness=_geographic_reference_readiness(db)
        if not readiness["ready"] or not sa_inspect(db.connection()).has_table("source_geographic_coverage"):
            return {"status":"NOT_ASSESSED","dataset_version":dataset.version if dataset else None,"regions":[],"sources":[]}
        regions=db.scalars(select(GeographicReferenceUnit).where(
            GeographicReferenceUnit.dataset_id==dataset.id,GeographicReferenceUnit.level=="region")
            .order_by(GeographicReferenceUnit.name_ar,GeographicReferenceUnit.external_id)).all()
        sources=db.scalars(select(Source).where(Source.enabled.is_(True)).order_by(Source.priority,Source.source_key)).all()
        assessments=db.scalars(select(SourceGeographicCoverage).join(
            GeographicReferenceUnit,GeographicReferenceUnit.id==SourceGeographicCoverage.geographic_reference_unit_id)
            .where(GeographicReferenceUnit.dataset_id==dataset.id,
                   GeographicReferenceUnit.level=="region")).all()
        status_by_key={(row.source_id,row.geographic_reference_unit_id):row for row in assessments}
        return {"status":"ASSESSED_MATRIX_AVAILABLE","dataset_version":dataset.version,
            "regions":[{"id":region.external_id,"name_ar":region.name_ar,"name_en":region.name_en} for region in regions],
            "sources":[{"source_key":source.source_key,"technical_health":source.technical_health,
                "freshness":"KNOWN" if source.last_successful_sync else "NOT_ASSESSED",
                "public_coverage":source.coverage_status,
                "regions":[{"region_id":region.external_id,
                    "status":status_by_key[(source.id,region.id)].coverage_status
                        if (source.id,region.id) in status_by_key else "NOT_ASSESSED"}
                    for region in regions]} for source in sources]}

def _verified_opportunity_documents(db, opportunity):
    """Return reviewed documents only through their exact source publication."""
    rows = db.execute(
        select(OpportunityDocument, SourceOpportunity, Source)
        .join(SourceOpportunity, and_(
            OpportunityDocument.source_opportunity_id == SourceOpportunity.id,
            OpportunityDocument.source_id == SourceOpportunity.source_id,
        ))
        .join(Source, Source.id == SourceOpportunity.source_id)
        .where(
            OpportunityDocument.opportunity_id == opportunity.id,
            SourceOpportunity.master_opportunity_id == opportunity.id,
            OpportunityDocument.publication_status == "APPROVED",
            not_superseded_sql(),
        )
        .order_by(Source.source_key, SourceOpportunity.id, OpportunityDocument.deduplication_key,
                  OpportunityDocument.document_version.desc(), OpportunityDocument.id.desc())
    ).all()
    documents = []
    seen_document_identities = set()
    verifications = {row.document_id: row for row in db.scalars(select(OpportunityDocumentVerification).where(
        OpportunityDocumentVerification.document_id.in_([document.id for document, _so, _s in rows]))).all()} if rows else {}
    for document, source_opportunity, source in rows:
        identity = (source_opportunity.id, document.deduplication_key) if document.deduplication_key else ("row", document.id)
        if identity in seen_document_identities:
            continue
        seen_document_identities.add(identity)
        serialized = document_json(document, source_opportunity, source, verifications.get(document.id))
        if serialized:
            documents.append(serialized)
    return documents



@app.get("/api/opportunities/{opportunity_id}")
def opportunity_detail(opportunity_id:int):
    with SessionLocal() as db:
        item=db.scalar(select(Opportunity).where(Opportunity.id==opportunity_id).options(selectinload(Opportunity.source_records).selectinload(SourceOpportunity.source)))
        if not item: raise HTTPException(404,"الفرصة غير موجودة")
        changes=db.scalars(select(ChangeHistory).where(ChangeHistory.opportunity_id==item.id).order_by(ChangeHistory.detected_at.desc())).all()
        data=opp_json(item,_opportunity_geography(db,item),not_found_ids=dead_record_ids(db))
        data["documents"] = _verified_opportunity_documents(db, item)
        data["booklet_price"] = _public_price_for(_price_by_master(db, [item.id]).get(item.id))
        data["rent_per_m2"] = public_rent_for(_price_by_master(db, [item.id]).get(item.id))
        data["document_source_pages"] = official_source_pages(item.source_records)
        from .relisting import relisted_from
        data["relisted_from"] = relisted_from(db, item.id)
        data["changes"]=[{
            "field": "نوع الفرصة" if c.changed_field == "opportunity_type" else "نموذج الاستثمار" if c.changed_field == "investment_model" else c.changed_field,
            "before": ("قيمة غير معتمدة" if c.previous_value is not None else OPPORTUNITY_TYPE_UNSPECIFIED_LABEL)
                if c.changed_field == "opportunity_type" else canonical_value("investment_model", c.previous_value) if c.changed_field in {"investment_model", "investment_model_source_projection"} else _business_history_value(c.previous_value),
            "after": ("قيمة غير معتمدة" if c.new_value is not None else OPPORTUNITY_TYPE_UNSPECIFIED_LABEL)
                if c.changed_field == "opportunity_type" else canonical_value("investment_model", c.new_value) if c.changed_field in {"investment_model", "investment_model_source_projection"} else _business_history_value(c.new_value),
            "date": dt(c.detected_at),
        } for c in changes if c.changed_field != "investment_model_source_projection"]
        return data if requester_sees_internal_detail() else investor_opportunity(data)

@app.get("/api/staff/sources")
def staff_sources(request:Request, scope:str="al_ahsa"):
    """Staff only (admin, analyst): health, sync and visibility per source. scope=all lists every source; admins only."""
    require_staff_session()
    if scope not in ("al_ahsa","all"): raise HTTPException(422,"نطاق المصادر غير صالح")
    if scope=="all":
        identity=user_for_session(request.cookies.get(SESSION_COOKIE))
        if not identity: raise HTTPException(401,"Authentication required")
        if not role_has(identity.get("role"),"sources_manage"): raise HTTPException(403,"Insufficient permissions")
    from .source_scope import visibility
    from .new_source_adapters import PROBE_ONLY
    caller_is_admin=(user_for_session(request.cookies.get(SESSION_COOKIE)) or {}).get("role")=="admin"
    with SessionLocal() as db:
        multi_source_ids=select(SourceOpportunity.master_opportunity_id).where(SourceOpportunity.master_opportunity_id.is_not(None)).group_by(SourceOpportunity.master_opportunity_id).having(func.count(func.distinct(SourceOpportunity.source_id))>1).subquery()
        from .source_freshness import evaluate_source_jobs
        now=datetime.now(timezone.utc)
        all_jobs=db.scalars(select(SyncJob).order_by(SyncJob.started_at.desc())).all()
        jobs_by_source={}
        for job in all_jobs: jobs_by_source.setdefault(job.source_id,[]).append(job)
        result=[]
        visible=and_(Opportunity.merged_into_id.is_(None),_archive_visibility_condition())
        for source in db.scalars(select(Source).order_by(Source.priority)).all():
            count=db.scalar(select(func.count(SourceOpportunity.id)).where(SourceOpportunity.source_id==source.id)) or 0
            latest=jobs_by_source.get(source.id,[None])[0]
            matches=db.scalar(select(func.count(func.distinct(SourceOpportunity.master_opportunity_id))).where(SourceOpportunity.source_id==source.id,SourceOpportunity.master_opportunity_id.in_(select(multi_source_ids.c.master_opportunity_id)))) or 0
            content_change=db.scalar(select(func.max(ChangeHistory.detected_at)).where(ChangeHistory.source_id==source.id))
            freshness=evaluate_source_jobs(source,jobs_by_source.get(source.id,[]),now=now,last_content_change=content_change)
            ever=db.scalar(select(func.count(func.distinct(SourceOpportunity.master_opportunity_id))).where(
                SourceOpportunity.source_id==source.id,SourceOpportunity.master_opportunity_id.is_not(None))) or 0
            scope_info=visibility(source.source_key,ever)
            if source.source_key in PROBE_ONLY:
                # Probe-only sources ("بحاجة لإعداد") are for admins. Everyone else sees them only once they have a displayed opportunity.
                if caller_is_admin: scope_info={"visible":True,"reason":"بحاجة لإعداد (مرئي للمسؤول فقط)"}
                elif ever==0: continue
            if scope=="al_ahsa" and not scope_info["visible"]: continue
            item=source_json(source,count,latest,matches,freshness)
            item["al_ahsa_scope"]={**scope_info,"ever_masters":ever}
            # Opportunities from this source that the caller may see under the archive rule.
            item["available_count"]=db.scalar(select(func.count(func.distinct(Opportunity.id))).join(
                SourceOpportunity,SourceOpportunity.master_opportunity_id==Opportunity.id).where(
                SourceOpportunity.source_id==source.id,visible)) or 0
            item.update(_archive_basis())
            if caller_is_admin and source.source_key=="furas":
                from .furas_promotion import pending_promotion_count
                item["pending_promotion_count"]=pending_promotion_count(db,source)
            result.append(item)
        return result

# ---- Visitor pages (public, aggregates and public records only). Staff views are separate endpoints.
VISITOR_WHY_KEY = "visitor.why_alahsa"
VISITOR_WHY_MAX = 1200
VISITOR_WHY_TITLE_KEY = "visitor.why_alahsa_title"
VISITOR_WHY_TITLE_DEFAULT = "الأحساء... واحة الفرص"
VISITOR_WHY_TITLE_MAX = 80
VISITOR_WHY_TILES_KEY = "visitor.why_alahsa_tiles"
VISITOR_WHY_TILE_MAX = 40
VISITOR_WHY_TILE_COUNT = 4
VISITOR_WHY_TILE_DEFAULTS = ("تراث عالمي — اليونسكو", "من أكبر الواحات في العالم", "موقع استراتيجي في المنطقة الشرقية", "قطاعات استثمارية متنوعة")
DELETED_EMAIL_SUFFIX = "@deleted.invalid"
NON_SECTOR_LABELS = ("غير مصنف", "متعدد القطاعات")
VISITOR_PRIORITY_SECTORS = ("sector:tourism", "sector:agriculture", "sector:logistics", "sector:culture")

def _visitor_visible_conditions():
    return [Opportunity.merged_into_id.is_(None), _archive_visibility_condition(), _available()]

def _visitor_sector_rows(db):
    """Available Masters per sector, canonical ids and labels exactly as the staff dashboard counts them."""
    return group_counts("sector", _count_pairs(db.execute(select(AUTHORITY_SECTOR).where(*_visitor_visible_conditions())).scalars().all()))

def _visitor_type_split(db):
    """Investment / temporary rental / unspecified split of available Masters, canonical ids as the filters use them."""
    split = {"investment": 0, "temporary_rental": 0, "missing": 0}
    rows = group_counts("opportunity_type", _count_pairs(db.execute(select(Opportunity.opportunity_type)
                                                                   .where(*_visitor_visible_conditions())).scalars().all()))
    for row in rows:
        identity = row["canonical_id"]
        if identity == "opportunity_type:temporary_rental": split["temporary_rental"] += row["count"]
        elif identity == "opportunity_type:investment": split["investment"] += row["count"]
        else: split["missing"] += row["count"]
    return split

def _visitor_source_rows(db):
    """Sources a visitor may see: the Al-Ahsa scope rule, the four listed-without-opportunities sources, and never a
    probe-only source that has no Master. Returns (source, available_count) pairs in source priority order."""
    from .source_scope import visibility
    from .new_source_adapters import PROBE_ONLY
    visible = _visitor_visible_conditions()
    # One counting rule: each available opportunity counts once, under its primary publishing platform
    # (the source whose name is that platform). A master that other sources also list is not counted twice.
    primary_counts = {}
    for (platform,) in db.execute(select(Opportunity.primary_publication_platform).where(*visible)).all():
        key = (platform or "").strip()
        primary_counts[key] = primary_counts.get(key, 0) + 1
    rows = []
    for source in db.scalars(select(Source).order_by(Source.priority)).all():
        ever = db.scalar(select(func.count(func.distinct(SourceOpportunity.master_opportunity_id))).where(
            SourceOpportunity.source_id == source.id, SourceOpportunity.master_opportunity_id.is_not(None))) or 0
        if source.source_key in PROBE_ONLY and ever == 0: continue
        if not visibility(source.source_key, ever)["visible"]: continue
        rows.append((source, int(primary_counts.get((source.source_name_ar or "").strip(), 0))))
    return rows

def _visitor_publish_day(item):
    """The date a record counts as new: its publication date when stored, otherwise the first-seen day (Saudi calendar)."""
    day = _visitor_day(item.publication_date)
    if day is not None: return day
    first = item.first_seen_at
    if first is None: return None
    if first.tzinfo is None: first = first.replace(tzinfo=timezone.utc)
    return (first + timedelta(hours=3)).date()

def _visitor_day(value):
    try: return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError): return None

def visitor_slices(items, *, max_big=5, min_pct=3.0, other_label="أخرى", always=()):
    """Chart slices for visitors. At most max_big named slices plus one combined slice, so never more than max_big + 1
    (at most 6 with max_big=5). A named slice under min_pct percent, or beyond the top max_big, is merged into the
    combined slice. The slices add up to the total the chart belongs to. Keys in `always` stay as named slices even
    when their count is 0, so a legend keeps every kind with «0» on an empty database (never a missing entry)."""
    rows = [dict(item) for item in items if int(item.get("count") or 0) > 0 or item.get("key") in always]
    total = sum(int(row["count"]) for row in rows)
    rows.sort(key=lambda row: (-int(row["count"]), str(row["label"])))
    named, merged = [], []
    for index, row in enumerate(rows):
        share = row["count"] / total * 100 if total else 0
        keep = row.get("key") in always or (index < max_big and share >= min_pct)
        (named if keep else merged).append(row)
    pct_of = lambda count: round(count / total * 100, 1) if total else 0.0
    slices = [{"key": row["key"], "label": row["label"], "count": int(row["count"]),
               "pct": pct_of(int(row["count"])), "href_key": row.get("href_key", row["key"])} for row in named]
    if merged:
        count = sum(int(row["count"]) for row in merged)
        slices.append({"key": "other", "label": other_label, "count": count, "pct": pct_of(count),
                       "href_key": "", "members": [{"label": row["label"], "count": int(row["count"])} for row in merged]})
    return {"total": total, "slices": slices}

def _visitor_area_rule(db, visible_rows):
    """The public land-area counter (app/area_rules.py): once per opportunity, no areas under 10 m², none while sources disagree."""
    from .area_rules import area_rule
    raw_by_master, sources_by_master = {}, {}
    for master_id, raw, source_key in db.execute(
            select(SourceOpportunity.master_opportunity_id, SourceOpportunity.raw_area, Source.source_key)
            .join(Source, Source.id == SourceOpportunity.source_id)
            .where(SourceOpportunity.master_opportunity_id.is_not(None))).all():
        raw_by_master.setdefault(master_id, []).append(raw or "")
        sources_by_master.setdefault(master_id, set()).add(source_key)
    from .models import DuplicateCandidate
    rejected = {frozenset((left, right)) for left, right in db.execute(
        select(DuplicateCandidate.left_opportunity_id, DuplicateCandidate.right_opportunity_id)
        .where(DuplicateCandidate.status == "REJECTED")).all()}
    return area_rule([{"id": row.id, "title": row.title_ar, "land_area_sqm": row.land_area_sqm,
                       "raw_areas": raw_by_master.get(row.id, []),
                       "sources": sources_by_master.get(row.id, set())} for row in visible_rows],
                     rejected_pairs=rejected)

@app.get("/api/staff/area-review")
def staff_area_review(request: Request):
    """Staff only (admin, analyst): available opportunities whose sources disagree on the area by more than 10%.
    They are not counted on the public overview until a staff member reviews them."""
    require_staff_session()
    with SessionLocal() as db:
        visible_rows = db.scalars(select(Opportunity).where(*_visitor_visible_conditions())).all()
        result = _visitor_area_rule(db, visible_rows)
    return {"flagged": result["flagged_for_review"], "excluded_under_min": len(result["excluded_under_min"]),
            "counted_once_groups": result["counted_once_groups"], "total_sqm": result["total_sqm"]}

@app.get("/api/visitor/overview")
def visitor_overview():
    """Everything the visitor overview shows, from platform data only. No health, sync, review or export fields."""
    from .investors.settings import registration_enabled
    from .booklet_price import FREE, price_by_master
    today = (datetime.now(timezone.utc) + timedelta(hours=3)).date()  # Saudi calendar day, as the overview shows it
    thirty = today + timedelta(days=30)
    week_start = datetime.now(timezone.utc) - timedelta(days=7)
    with SessionLocal() as db:
        visible = _visitor_visible_conditions()
        visible_rows = db.scalars(select(Opportunity).where(*visible)).all()
        available = len(visible_rows)
        area_result = _visitor_area_rule(db, visible_rows)
        # Deadline buckets: every available opportunity falls into exactly one of closing / later / undated.
        closing_rows, later_rows, undated_rows = [], [], []
        for row in visible_rows:
            day = _visitor_day(row.submission_deadline)
            if day is None: undated_rows.append(row)
            elif day > thirty: later_rows.append(row)
            elif day >= today: closing_rows.append(row)
        closing_rows.sort(key=lambda row: (row.submission_deadline or "", row.id))
        # "New this week": the source publication date when one is stored, otherwise the first time the platform saw it.
        # On a fresh server every record is "first seen today", so the strip is hidden when more than half would count.
        fresh = []
        for item in visible_rows:
            day = _visitor_publish_day(item)
            if day is not None and day >= today - timedelta(days=7): fresh.append((day, item))
        fresh.sort(key=lambda pair: (pair[0], pair[1].id), reverse=True)
        new_week_count = len(fresh)
        new_week_visible = available > 0 and new_week_count / available <= 0.5
        booklet_master_ids = set(db.scalars(_published_booklet_opportunities(None)).all())
        available_ids = {row.id for row in visible_rows}
        booklet_available = available_ids & booklet_master_ids
        prices = price_by_master(db, list(booklet_available)) if booklet_available else {}
        booklets_free = sum(1 for master_id in booklet_available if prices.get(master_id, {}).get("class") == FREE)
        source_rows = _visitor_source_rows(db)
        official_total = len(source_rows)
        with_opportunities = sum(1 for _, count in source_rows if count > 0)
        sector_rows = _visitor_sector_rows(db)
        type_split = _visitor_type_split(db)
        platform_counts = {}
        for row in visible_rows:
            name = (row.primary_publication_platform or "").strip() or "غير محدد"
            platform_counts[name] = platform_counts.get(name, 0) + 1
        # Teaser: three samples from the priority sectors. Titles are always distinct; sectors are distinct when possible.
        priority_rows = []
        for opportunity, raw_sector in db.execute(select(Opportunity, AUTHORITY_SECTOR).where(*visible)
                                                  .order_by(Opportunity.first_seen_at.desc(), Opportunity.id.desc())).all():
            sector_id = canonical_id("sector", raw_sector)
            if sector_id in VISITOR_PRIORITY_SECTORS:
                priority_rows.append((opportunity, raw_sector, sector_id))
        teaser = []
        for need_new_sector in (True, False):
            for opportunity, raw_sector, sector_id in priority_rows:
                if len(teaser) == 3: break
                if any(item["title"] == opportunity.title_ar for item in teaser): continue
                if need_new_sector and any(item["sector_id"] == sector_id for item in teaser): continue
                teaser.append({"title": opportunity.title_ar, "sector": canonical_value("sector", raw_sector), "sector_id": sector_id,
                               "opportunity_type": opportunity.opportunity_type or ""})
        def closing_item(opportunity):
            day = _visitor_day(opportunity.submission_deadline)
            return {"id": opportunity.canonical_id, "title": opportunity.title_ar, "sector": opportunity.sector or "",
                    "deadline": opportunity.submission_deadline, "days_left": (day - today).days if day else None}
        # A missing stored value falls back to the managed file, read only: the section never disappears and nothing is written on GET.
        from . import managed_settings as _managed
        _files, _ = _managed.read_files()
        why = db.scalar(select(SystemSetting.value).where(SystemSetting.key == VISITOR_WHY_KEY)) or _files.get(VISITOR_WHY_KEY) or ""
        why_title = db.scalar(select(SystemSetting.value).where(SystemSetting.key == VISITOR_WHY_TITLE_KEY)) or _files.get(VISITOR_WHY_TITLE_KEY) or VISITOR_WHY_TITLE_DEFAULT
        stored_tiles = db.scalar(select(SystemSetting.value).where(SystemSetting.key == VISITOR_WHY_TILES_KEY))
        if stored_tiles is None and _files.get(VISITOR_WHY_TILES_KEY) is not None:
            stored_tiles = json.dumps(_files[VISITOR_WHY_TILES_KEY], ensure_ascii=False)
        why_tiles = list(VISITOR_WHY_TILE_DEFAULTS) if stored_tiles is None else _why_tiles_from(stored_tiles)
    priority = [{"canonical_id": cid, "name": next((row["name"] for row in sector_rows if row["canonical_id"] == cid), ""),
                 "count": next((row["count"] for row in sector_rows if row["canonical_id"] == cid), 0)} for cid in VISITOR_PRIORITY_SECTORS]
    other = [{"canonical_id": row["canonical_id"], "name": row["name"], "count": row["count"]} for row in sector_rows
             if row["canonical_id"] not in VISITOR_PRIORITY_SECTORS and not row["canonical_id"].endswith(":missing")]
    # Every available opportunity has a sector slice; the unclassified ones are shown as such (not clickable).
    sector_items = [{"key": row["canonical_id"], "label": row["name"] or "غير مصنف", "count": row["count"]} for row in sector_rows]
    type_items = [{"key": "investment", "label": "استثمار", "count": type_split["investment"]},
                  {"key": "temporary_rental", "label": "تأجير مؤقت", "count": type_split["temporary_rental"]},
                  {"key": "missing", "label": "غير محدد", "count": type_split["missing"]}]
    deadline_items = [{"key": "closing_30", "label": "تُغلق خلال 30 يومًا", "count": len(closing_rows)},
                      {"key": "later", "label": "أكثر من 30 يومًا", "count": len(later_rows)},
                      {"key": "undated", "label": "بدون موعد", "count": len(undated_rows)}]
    platform_items = [{"key": name, "label": name, "count": count} for name, count in platform_counts.items()]
    return {
        "available": available,
        "closing_30": len(closing_rows),
        "new_week": new_week_count,
        "new_week_visible": new_week_visible,
        "new_week_basis": "تاريخ النشر من المصدر إن وُجد، وإلا أول تاريخ رصدته المنصة",
        "area": {"known_count": area_result["counted_opportunities"], "total_sqm": area_result["total_sqm"],
                 "share_pct": round(area_result["counted_opportunities"] / available * 100, 1) if available else 0},
        "sources": {"with_opportunities": with_opportunities, "official_total": official_total},
        # The sector KPI counts real sectors only: "غير مصنف" and "متعدد القطاعات" are not sectors.
        "sectors_covered": sum(1 for row in sector_items if row["count"] > 0 and row["label"] not in NON_SECTOR_LABELS),
        "booklets": {"available": len(booklet_available), "free": booklets_free},
        "priority_sectors": priority,
        "other_sectors": other,
        "types": type_split,
        "sector_slices": visitor_slices(sector_items, max_big=5),
        "type_slices": visitor_slices(type_items, max_big=3, always=("investment", "temporary_rental", "missing")),
        "deadline_slices": visitor_slices(deadline_items, max_big=3),
        "platform_slices": visitor_slices(platform_items, max_big=2, other_label="مصادر أخرى"),
        "closing_soon": [closing_item(item) for item in closing_rows[:5]],
        "new_this_week": [{"id": item.canonical_id, "title": item.title_ar, "sector": item.sector or ""} for _, item in fresh[:5]] if new_week_visible else [],
        "teaser": teaser,
        "registration_enabled": bool(registration_enabled()),
        "why_text": why,
        "why_title": why_title,
        "why_tiles": why_tiles,
    }

@app.get("/api/sources")
@app.get("/api/visitor/sources")
def visitor_sources():
    """Official sources for visitors: name, official link and available opportunities. No health or sync fields."""
    with SessionLocal() as db:
        items = [{"name": source.source_name_ar, "url": source.opportunities_url or source.base_url, "available_count": count}
                 for source, count in _visitor_source_rows(db)]
        available_total = db.scalar(select(func.count(Opportunity.id)).where(*_visitor_visible_conditions())) or 0
    items.sort(key=lambda item: (-item["available_count"], item["name"]))
    return {"sources": items, "with_opportunities": sum(1 for item in items if item["available_count"] > 0),
            "official_total": len(items), "available_total": available_total}

def _why_tiles_from(raw) -> list[str]:
    """The four optional highlight labels, stored as a JSON list. Empty labels are dropped (the tile is hidden)."""
    import json
    try:
        values = json.loads(raw) if raw else []
    except ValueError:
        return []
    return [str(v).strip() for v in values if isinstance(v, str) and str(v).strip()][:VISITOR_WHY_TILE_COUNT]

def _validate_plain_label(value, limit: int, message: str) -> str:
    import re
    if not isinstance(value, str): raise HTTPException(422, message)
    text = value.strip()
    if len(text) > limit: raise HTTPException(422, f"{message}: أطول من {limit} حرف")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f<>]", text): raise HTTPException(422, f"{message}: نص عادي بدون وسوم أو رموز < و >")
    return text

def _strategy_identity(request: Request, permission: str) -> dict:
    """Server-side gate for the strategy endpoints: no session or a role without the permission is a 403 with no data."""
    identity = user_for_session(request.cookies.get(SESSION_COOKIE))
    if not identity or not role_has(identity.get("role"), permission): raise HTTPException(403, "Insufficient permissions")
    return identity

@app.get("/api/strategy")
def get_strategy(request: Request):
    """The two strategy houses, the sector mapping and the counts (strategy_view). Counts use the overview's available definition."""
    from . import strategy as strat
    identity = _strategy_identity(request, "strategy_view")
    with SessionLocal() as db:
        state = strat.page_state(db, _visitor_visible_conditions())
    state["can_manage"] = role_has(identity.get("role"), "strategy_manage")
    return state

@app.get("/api/executive-briefing")
def executive_briefing(request: Request):
    """«الإحاطة التنفيذية» (exec_view): three KPI cards and up to three decision points. Every figure is computed here."""
    from . import briefing
    _strategy_identity(request, "exec_view")  # the same server gate as the strategy pages: no session or no permission is a 403
    with SessionLocal() as db:
        return briefing.build(db, _visitor_visible_conditions(), datetime.now(timezone.utc))

@app.get("/api/operations-briefing")
def operations_briefing(request: Request):
    """«المتابعة التشغيلية» (ops_view): decisions, data quality, deadlines, investors, funnel and the week. Totals only."""
    from . import operations
    _strategy_identity(request, "ops_view")  # no session or no permission is a 403 with no data
    with SessionLocal() as db:
        return operations.build(db, _visitor_visible_conditions(), datetime.now(timezone.utc))

@app.get("/api/system-monitor")
def system_monitor(request: Request):
    """«مراقبة النظام» (system_monitor_view): status, versions, backups, sources, storage and the security log.
    Totals and plain sentences only; never a secret, a path or an address."""
    from . import system_monitor
    identity = _strategy_identity(request, "system_monitor_view")  # no session or no permission is a 403
    with SessionLocal() as db:
        data = system_monitor.build(db)
    data["can_export"] = identity.get("role") == ADMIN_ROLE  # the change-log export is for the admin only
    data["can_recheck"] = identity.get("role") == ADMIN_ROLE and not identity.get("selfcheck")
    return data

@app.post("/api/system-monitor/release-check")
def system_monitor_release_check(request: Request):
    """«إعادة الفحص» (admin only): starts the read-only release check in the background. Writes a result file only."""
    import subprocess, sys as _sys
    from . import release_check
    identity = _strategy_identity(request, "system_monitor_view")
    if identity.get("role") != ADMIN_ROLE or identity.get("selfcheck"):
        raise HTTPException(status_code=403, detail="إعادة الفحص للمشرف فقط")
    last = release_check.load_result() or {}
    if last.get("started_at") and time.time() - float(last.get("started_epoch") or 0) < 60:
        return {"started": False, "text": "الفحص يعمل الآن، انتظر دقيقة ثم أعد المحاولة"}
    root = str(Path(__file__).resolve().parents[1])
    subprocess.Popen([_sys.executable, "-m", "sharakat_runtime", "verify-release", "--auto"], cwd=root,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"started": True, "text": "بدأ الفحص. تحدّث الصفحة بعد دقيقتين."}

@app.get("/api/operations-weekly.pdf")
def operations_weekly_pdf(request: Request):
    """The one-page weekly operations PDF (ops_view), numbers equal to the page for the same week."""
    from . import operations, operations_pdf
    from .executive_pdf import render_pdf
    _strategy_identity(request, "ops_view")
    with SessionLocal() as db:
        data = operations.build(db, _visitor_visible_conditions(), datetime.now(timezone.utc))
    try:
        pdf = render_pdf(operations_pdf.build_html(data))
    except Exception:
        raise HTTPException(503, "تعذر إنشاء ملف PDF الآن. أعد المحاولة بعد قليل.")
    week_start = operations.week_window(datetime.now(timezone.utc))["start"].isoformat()
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="rasd-weekly-{week_start}.pdf"'})

@app.get("/api/nav-badges")
def nav_badges(request: Request):
    """Sidebar badges: the open review items (review_decide) and pending investor registrations (investors_approve).
    A count the user may not see is null, and the page then hides the badge."""
    from . import operations
    identity = user_for_session(request.cookies.get(SESSION_COOKIE))
    if not identity: raise HTTPException(403, "Insufficient permissions")
    role = identity.get("role")
    perms = {name for name in ("review_decide", "investors_approve") if role_has(role, name)}
    with SessionLocal() as db:
        return operations.nav_counts(db, perms)

@app.put("/api/strategy/content")
async def set_strategy_content(request: Request):
    managed_settings.assert_writable()
    from . import strategy as strat
    identity = _strategy_identity(request, "strategy_manage")
    try: body = await request.json()
    except ValueError: raise HTTPException(422, "الطلب غير صالح")
    with SessionLocal() as db:
        current = strat.read_envelope(db, strat.CONTENT_KEY)
        if current is None: raise HTTPException(409, "غير متاح بعد: لم تُزرع بيانات البيتين الاستراتيجيين.")
        result = strat.save_content(db, (body or {}).get("content") if isinstance(body, dict) else None, current["data"], actor_id=identity.get("id"))
        db.commit()
        return {"ok": True, "content_version": result["envelope"]["version"], "changed_fields": len(result["changed"])}

@app.post("/api/strategy/content/restore")
async def restore_strategy_field(request: Request):
    managed_settings.assert_writable()
    """Restores one text field to its seed value (strategy_manage). The field leaves the admin-edit record."""
    from . import strategy as strat
    identity = _strategy_identity(request, "strategy_manage")
    try: body = await request.json()
    except ValueError: raise HTTPException(422, "الطلب غير صالح")
    path = (body or {}).get("path") if isinstance(body, dict) else None
    with SessionLocal() as db:
        try: result = strat.restore_field(db, path, actor_id=identity.get("id"))
        except ValueError as error: raise HTTPException(422, str(error))
        except LookupError as error: raise HTTPException(409, str(error))
        db.commit()
        return {"ok": True, "content_version": result["envelope"]["version"], "restored_path": path, "value": result["value"]}

@app.get("/api/admin/strategy-audit.xlsx")
def strategy_audit_export(x_admin_token:str|None=Header(default=None)):
    """«سجل التغييرات» (Excel): strategy, permission and role-theme changes in plain Arabic. Admin only; read-only."""
    from fastapi.responses import Response
    from urllib.parse import quote
    from . import audit_export
    identity=admin_auth(x_admin_token)
    if (identity or {}).get("role")!=ADMIN_ROLE: raise HTTPException(403,"هذا التصدير للمشرف فقط")
    with SessionLocal() as db:
        content,filename=audit_export.export_bytes(db, safe=spreadsheet_safe)
    return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=\"audit-log.xlsx\"; filename*=UTF-8''{quote(filename)}"})

@app.put("/api/strategy/mapping")
async def set_strategy_mapping(request: Request):
    managed_settings.assert_writable()
    from . import strategy as strat
    identity = _strategy_identity(request, "strategy_manage")
    try: body = await request.json()
    except ValueError: raise HTTPException(422, "الطلب غير صالح")
    with SessionLocal() as db:
        content = strat.read_envelope(db, strat.CONTENT_KEY)
        if content is None: raise HTTPException(409, "غير متاح بعد: لم تُزرع بيانات البيتين الاستراتيجيين.")
        before_rows = ((strat.read_envelope(db, strat.MAPPING_KEY) or {}).get("data") or {}).get("rows") or []
        data = strat.validate_mapping(body if isinstance(body, dict) else None, content["data"])
        envelope = strat.write_envelope(db, strat.MAPPING_KEY, data, actor_id=identity.get("id"), event="STRATEGY_MAPPING_UPDATED")
        normalized = strat.normalize_content(content["data"])
        strat.record_versions(db, normalized, normalized, before_rows, data["rows"], actor_id=identity.get("id"),
                              summaries={house: "تعديل ربط القطاعات" for house in strat.HOUSES})
        db.commit()
        return {"ok": True, "mapping_version": envelope["version"]}


def _needs_response(error) -> JSONResponse:
    """409 answers for a structural change: a choice for mapped sectors, or a confirmation for an approved strategy."""
    if isinstance(error, strategy_structure.NeedsChoice):
        return JSONResponse({"detail": "هذا البند مرتبط بقطاعات. اختر ما يحدث لها", "needs_choice": error.payload}, status_code=409)
    return JSONResponse({"detail": "سيعود البيت إلى حالة بانتظار اعتماد الهيئة. متابعة؟", "needs_confirm": True}, status_code=409)


@app.post("/api/strategy/structure")
async def change_strategy_structure(request: Request):
    managed_settings.assert_writable()
    """Add, delete, reorder, icon or value change for one house (strategy_manage). Every change is a new version."""
    identity = _strategy_identity(request, "strategy_manage")
    try: body = await request.json()
    except ValueError: raise HTTPException(422, "الطلب غير صالح")
    if not isinstance(body, dict): raise HTTPException(422, "الطلب غير صالح")
    with SessionLocal() as db:
        try:
            result = strategy_structure.apply_structure(db, body.get("house"), body, actor_id=identity.get("id"),
                                                        confirm_reset=bool(body.get("confirm_reset")))
        except (strategy_structure.NeedsChoice, strategy_structure.NeedsConfirm) as error:
            db.rollback()
            return _needs_response(error)
        db.commit()
        return {"ok": True, **result}


@app.get("/api/strategy/versions")
def list_strategy_versions(request: Request, house: str = ""):
    """The saved versions of one house, newest first: date, user and a plain summary (strategy_manage)."""
    _strategy_identity(request, "strategy_manage")
    with SessionLocal() as db:
        return {"house": house, "versions": strategy_structure.version_list(db, house)}


@app.post("/api/strategy/versions/restore")
async def restore_strategy_version(request: Request):
    managed_settings.assert_writable()
    """Restores a whole house from an earlier version, as a NEW version (strategy_manage)."""
    identity = _strategy_identity(request, "strategy_manage")
    try: body = await request.json()
    except ValueError: raise HTTPException(422, "الطلب غير صالح")
    event_id = (body or {}).get("event_id") if isinstance(body, dict) else None
    if not isinstance(event_id, int): raise HTTPException(422, "اختر النسخة التي تريد استرجاعها")
    with SessionLocal() as db:
        try:
            result = strategy_structure.restore_version(db, event_id, actor_id=identity.get("id"),
                                                        confirm_reset=bool(body.get("confirm_reset")))
        except strategy_structure.NeedsConfirm as error:
            db.rollback()
            return _needs_response(error)
        db.commit()
        return {"ok": True, **result}

@app.put("/api/strategy/approval")
async def set_strategy_approval(request: Request):
    managed_settings.assert_writable()
    from . import strategy as strat
    identity = _strategy_identity(request, "strategy_manage")
    try: body = await request.json()
    except ValueError: raise HTTPException(422, "الطلب غير صالح")
    if not isinstance(body, dict) or not isinstance(body.get("approved"), bool): raise HTTPException(422, "قيمة الاعتماد يجب أن تكون صحيحًا أو خطأ")
    if body.get("house") not in strat.HOUSES: raise HTTPException(422, "اختر البيت الذي تريد اعتماده")
    with SessionLocal() as db:
        envelope = strat.set_approval(db, body["house"], body["approved"], actor_id=identity.get("id"))
        db.commit()
        return {"ok": True, "house": body["house"], "approved": body["approved"], "approval_version": envelope["version"]}

@app.put("/api/strategy/numbering")
async def set_strategy_numbering(request: Request):
    managed_settings.assert_writable()
    """Shows or hides the numbers (01, 1.1) of one house (strategy_manage). A display setting: no house version."""
    from . import strategy as strat
    identity = _strategy_identity(request, "strategy_manage")
    try: body = await request.json()
    except ValueError: raise HTTPException(422, "الطلب غير صالح")
    if not isinstance(body, dict) or body.get("house") not in strat.HOUSES or not isinstance(body.get("shown"), bool):
        raise HTTPException(422, "اختر البيت وحالة إظهار الترقيم")
    with SessionLocal() as db:
        envelope = strat.set_numbering(db, body["house"], body["shown"], actor_id=identity.get("id"))
        db.commit()
        return {"ok": True, "house": body["house"], "shown": body["shown"], "numbering_version": envelope["version"]}

@app.put("/api/admin/visitor-why")
async def set_visitor_why(request: Request):
    managed_settings.assert_writable()
    """Admin-only write of the "لماذا الأحساء؟" text. Plain text only (no markup), at most 1200 characters.
    Every change writes an audit event that stores the lengths and hashes, never the text itself."""
    import hashlib, re
    identity = user_for_session(request.cookies.get(SESSION_COOKIE))
    if not identity: raise HTTPException(401, "Authentication required")
    if not role_has(identity.get("role"), "edit_why_text"): raise HTTPException(403, "Insufficient permissions")
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(422, "الطلب غير صالح")
    raw = (body or {}).get("text", "") if isinstance(body, dict) else ""
    title_raw = (body or {}).get("title", None) if isinstance(body, dict) else None
    title = None
    if title_raw is not None:
        if not isinstance(title_raw, str): raise HTTPException(422, "العنوان يجب أن يكون نصًا عاديًا")
        title = title_raw.strip() or VISITOR_WHY_TITLE_DEFAULT
        if len(title) > VISITOR_WHY_TITLE_MAX: raise HTTPException(422, f"العنوان أطول من {VISITOR_WHY_TITLE_MAX} حرف")
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f<>]", title): raise HTTPException(422, "العنوان يقبل نصًا عاديًا بدون وسوم أو رموز < و >")
    if not isinstance(raw, str): raise HTTPException(422, "النص يجب أن يكون نصًا عاديًا")
    text = raw.strip()
    if len(text) > VISITOR_WHY_MAX: raise HTTPException(422, f"النص أطول من {VISITOR_WHY_MAX} حرف")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", text): raise HTTPException(422, "النص يحتوي على رموز غير مسموحة")
    if re.search(r"[<>]", text): raise HTTPException(422, "لا يُقبل النص إلا كنص عادي بدون وسوم أو رموز < و >")
    tiles = None
    if isinstance(body, dict) and "tiles" in body:
        raw_tiles = body.get("tiles")
        if not isinstance(raw_tiles, list) or len(raw_tiles) > VISITOR_WHY_TILE_COUNT: raise HTTPException(422, "الوسوم الأربعة يجب أن تكون قائمة من أربعة عناصر كحد أقصى")
        tiles = [_validate_plain_label(item or "", VISITOR_WHY_TILE_MAX, "الوسم") for item in raw_tiles]
    digest = lambda value: hashlib.sha256(value.encode("utf-8")).hexdigest()
    with SessionLocal() as db:
        setting = db.scalar(select(SystemSetting).where(SystemSetting.key == VISITOR_WHY_KEY))
        before = setting.value if setting is not None else ""
        if setting is None: db.add(SystemSetting(key=VISITOR_WHY_KEY, value=text))
        else: setting.value = text
        before_title = db.scalar(select(SystemSetting.value).where(SystemSetting.key == VISITOR_WHY_TITLE_KEY)) or VISITOR_WHY_TITLE_DEFAULT
        if tiles is not None:
            import json
            tiles_setting = db.scalar(select(SystemSetting).where(SystemSetting.key == VISITOR_WHY_TILES_KEY))
            payload_json = json.dumps([t for t in tiles if t], ensure_ascii=False)
            if tiles_setting is None: db.add(SystemSetting(key=VISITOR_WHY_TILES_KEY, value=payload_json))
            else: tiles_setting.value = payload_json
        if title is not None:
            title_setting = db.scalar(select(SystemSetting).where(SystemSetting.key == VISITOR_WHY_TITLE_KEY))
            if title_setting is None: db.add(SystemSetting(key=VISITOR_WHY_TITLE_KEY, value=title))
            else: title_setting.value = title
        db.add(AuditEvent(user_id=identity.get("id"), event_type="visitor_why.updated", entity_type="system_setting",
                          entity_id=VISITOR_WHY_KEY, before_json={"length": len(before), "sha256": digest(before), "title_length": len(before_title)},
                          after_json={"length": len(text), "sha256": digest(text), "title_length": len(title if title is not None else before_title)},
                          request_metadata={}, created_at=datetime.now(timezone.utc)))
        db.commit()
    return {"saved": True, "length": len(text)}

@app.get("/api/source-coverage")
def source_coverage():
    require_staff_session()
    """Read-only source coverage counters, separated from technical health and last-job counters."""
    removed_statuses=("أزيلت من المصدر","ازيلت من المصدر","REMOVED_FROM_SOURCE","DELETED_FROM_SOURCE")
    with SessionLocal() as db:
        result=[]
        for source in db.scalars(select(Source).order_by(Source.priority)):
            records=db.scalars(select(SourceOpportunity).where(SourceOpportunity.source_id==source.id)).all()
            if source.source_key=="invest-saudi":
                current_ids=set(db.scalars(select(SourceOpportunityDatasetMembership.source_opportunity_id)
                    .join(SourceOpportunity,SourceOpportunity.id==SourceOpportunityDatasetMembership.source_opportunity_id)
                    .where(SourceOpportunity.source_id==source.id,SourceOpportunityDatasetMembership.is_current.is_(True)).distinct()).all())
                current_records=[row for row in records if row.id in current_ids]
                historical_records=[row for row in records if row.id not in current_ids]
                count_basis="unique source identities with at least one current official dataset membership"
            else:
                current_records=[row for row in records if row.canonical_status not in removed_statuses]
                historical_records=[row for row in records if row.canonical_status in removed_statuses]
                count_basis="source lifecycle status"
            location_reviews=db.scalar(select(func.count(LocationReview.id)).where(
                LocationReview.source_id==source.id,LocationReview.status=="PENDING")) or 0
            qualification_reviews=db.scalar(select(func.count(QualificationReview.id)).where(
                QualificationReview.source_id==source.id,QualificationReview.status=="PENDING")) or 0
            open_conflicts=db.scalar(select(func.count(OpportunityConflict.id)).where(
                OpportunityConflict.source_id==source.id,OpportunityConflict.status=="OPEN")) or 0
            latest_success=db.scalar(select(SyncJob).where(SyncJob.source_id==source.id,
                SyncJob.job_state=="COMPLETED",SyncJob.status=="SUCCESS")
                .order_by(SyncJob.finished_at.desc(),SyncJob.id.desc()).limit(1))
            if source.source_key=="invest-saudi":
                threshold=max(1,int(source.missing_confirmation_threshold or 3))
                pending_absence_ids=db.scalars(select(SourceOpportunityDatasetMembership.source_opportunity_id)
                    .join(SourceOpportunity,SourceOpportunity.id==SourceOpportunityDatasetMembership.source_opportunity_id)
                    .where(SourceOpportunity.source_id==source.id,SourceOpportunityDatasetMembership.is_current.is_(True),
                        SourceOpportunityDatasetMembership.missing_successful_checks>0,
                        SourceOpportunityDatasetMembership.missing_successful_checks<threshold)
                    .distinct()).all()
                pending_absence=len(pending_absence_ids)
            else:
                pending_absence=sum(1 for row in current_records if 0<(row.missing_successful_checks or 0)<max(1,int(source.missing_confirmation_threshold or 3)))
            result.append({
                "source_key":source.source_key,
                "enabled":source.enabled,
                "technical_health":source.technical_health,
                "coverage_status":source.coverage_status,
                "source_record_total":len(records),
                "current_source_record_count":len(current_records),
                "historical_source_record_count":len(historical_records),
                "qualified_current_source_record_count":sum(1 for row in current_records if row.master_opportunity_id is not None),
                "unlinked_current_source_record_count":sum(1 for row in current_records if row.master_opportunity_id is None),
                "pending_location_review_count":location_reviews,
                "pending_qualification_review_count":qualification_reviews,
                "open_source_conflict_count":open_conflicts,
                "pending_review_count":location_reviews+qualification_reviews+open_conflicts,
                "pending_absence_confirmation_count":pending_absence,
                "count_basis":count_basis,
                "last_successful_scan":({
                    "job_id":latest_success.id,
                    "finished_at":dt(latest_success.finished_at),
                    "trigger_type":latest_success.trigger_type,
                    "pages_successful":latest_success.pages_successful,
                    "pages_requested":latest_success.pages_requested,
                    "enumerated_count":latest_success.unique_records,
                    "accepted_al_ahsa_count":latest_success.ahsa_count,
                    "active_count":latest_success.active_count,
                    "location_review_count":latest_success.location_review_count,
                } if latest_success else None),
            })
        return {"generated_at":datetime.now(timezone.utc).isoformat(),"sources":result}

@app.get("/api/source-limitations")
def source_limitations():
    with SessionLocal() as db:
        rows=db.scalars(select(SourceLimitation).order_by(SourceLimitation.source_id,SourceLimitation.limitation_type)).all()
        return [{"source_id":r.source_id,"source_key":db.get(Source,r.source_id).source_key,"type":r.limitation_type,"description":r.description,
            "evidence_url":r.evidence_url,"first_detected_at":dt(r.first_detected_at),"last_verified_at":dt(r.last_verified_at),
            "affects_completeness":r.affects_completeness,"resolution":r.resolution} for r in rows]

@app.get("/api/modon-locations")
def modon_locations():
    with SessionLocal() as db:
        return [{"official_name_ar":r.official_name_ar,"official_name_en":r.official_name_en,"location_type":r.location_type,
            "source_identifier":r.source_identifier,"region":r.region,"governorate":r.governorate,"latitude":r.latitude,
            "longitude":r.longitude,"active":r.active,"source_url":r.source_url,"verified_at":dt(r.verified_at)}
            for r in db.scalars(select(ModonLocation).order_by(ModonLocation.official_name_en)).all()]

@app.get("/api/ncp-project-events")
def ncp_project_events():
    with SessionLocal() as db:
        rows=db.scalars(select(NcpProjectEvent).order_by(NcpProjectEvent.event_date,NcpProjectEvent.id)).all()
        return [{"project_source_opportunity_id":r.project_source_opportunity_id,"event_type":r.event_type,"event_date":r.event_date,
            "source_url":r.source_url,"stage_before":r.stage_before,"stage_after":r.stage_after,"raw_title":r.raw_title,"raw_data":r.raw_data} for r in rows]

@app.post("/api/admin/sources/{source_key}/sync")
async def trigger_sync(source_key:str,x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    if os.getenv("ENVIRONMENT",os.getenv("ENV","development")).lower() in ("production","staging"):
        with SessionLocal() as db:
            maintenance=db.scalar(select(SystemSetting).where(SystemSetting.key=="maintenance_mode"))
            if maintenance and maintenance.value.lower()=="true":raise HTTPException(503,"Source writes are paused for maintenance")
        from .tasks import enqueue_source
        return enqueue_source(source_key,"manual",request_context.get().get("correlation_id"))
    return await sync_source(source_key)

@app.patch("/api/admin/sources/{source_key}")
def update_source(source_key:str,enabled:bool|None=None,interval_minutes:int|None=Query(None,ge=15,le=10080),confirm:bool=Query(False),x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        source=db.scalar(select(Source).where(Source.source_key==source_key))
        if not source: raise HTTPException(404,"المصدر غير موجود")
        if enabled is not None and enabled!=source.enabled and not confirm:raise HTTPException(409,"Explicit confirmation is required to enable or disable a source")
        if interval_minutes is not None and not (max(15,source.polling_frequency_minutes)//4 <= interval_minutes <= max(15,source.polling_frequency_minutes)*4) and not confirm:raise HTTPException(409,"Explicit confirmation is required for a large schedule change")
        if enabled is not None: source.enabled=enabled
        if interval_minutes is not None: source.polling_frequency_minutes=interval_minutes
        db.commit(); return source_json(source,db.scalar(select(func.count(SourceOpportunity.id)).where(SourceOpportunity.source_id==source.id)),db.scalar(select(SyncJob).where(SyncJob.source_id==source.id).order_by(SyncJob.started_at.desc()).limit(1)))

@app.get("/api/admin/jobs")
def jobs(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    from .source_scope import job_source_label
    with SessionLocal() as db:
        rows=db.scalars(select(SyncJob).order_by(SyncJob.started_at.desc()).limit(100)).all()
        # Labels come from every source row, not the scoped staff list: a job of an out-of-scope or disabled source keeps its name.
        sources={source.id:source for source in db.scalars(select(Source)).all()}
        out=[]
        for row in rows:
            source=sources.get(row.source_id)
            out.append({**job_json(row),**job_source_label(row.source_id,source.source_key if source else None,source.source_name_ar if source else None,bool(source.enabled) if source else False)})
        return out

@app.get("/api/admin/errors")
def errors(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        return [{"id":e.id,"source_id":e.source_id,"date":dt(e.occurred_at),"category":e.category,"message":e.message} for e in db.scalars(select(SourceError).order_by(SourceError.occurred_at.desc()).limit(100)).all()]

@app.get("/api/admin/validation-report")
def validation_report(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        masters=Opportunity.merged_into_id.is_(None)
        multi_source_ids=select(SourceOpportunity.master_opportunity_id).where(SourceOpportunity.master_opportunity_id.is_not(None)).group_by(SourceOpportunity.master_opportunity_id).having(func.count(func.distinct(SourceOpportunity.source_id))>1).subquery()
        today=local_today().isoformat()
        return {"generated_at":datetime.now(timezone.utc).isoformat(),"metrics":{
            "total_master_opportunities":db.scalar(select(func.count(Opportunity.id)).where(masters)) or 0,
            "total_source_records":db.scalar(select(func.count(SourceOpportunity.id))) or 0,
            "masters_with_multiple_sources":db.scalar(select(func.count()).select_from(multi_source_ids)) or 0,
            "duplicate_candidates_pending":db.scalar(select(func.count(DuplicateCandidate.id)).where(DuplicateCandidate.status=="PENDING")) or 0,
            "location_reviews_pending":db.scalar(select(func.count(LocationReview.id)).where(LocationReview.status=="PENDING")) or 0,
            "qualification_reviews_pending":db.scalar(select(func.count(QualificationReview.id)).where(QualificationReview.status=="PENDING")) or 0,
            "opportunity_locations":db.scalar(select(func.count(OpportunityLocation.id))) or 0,
            "missing_reference_number":db.scalar(select(func.count(Opportunity.id)).where(masters,or_(Opportunity.reference_number.is_(None),Opportunity.reference_number==""))) or 0,
            "missing_deadline":db.scalar(select(func.count(Opportunity.id)).where(masters,or_(Opportunity.submission_deadline.is_(None),Opportunity.submission_deadline==""))) or 0,
            "missing_area":db.scalar(select(func.count(Opportunity.id)).where(masters,Opportunity.land_area_sqm.is_(None))) or 0,
            "missing_owner":db.scalar(select(func.count(Opportunity.id)).where(masters,or_(Opportunity.opportunity_owner.is_(None),Opportunity.opportunity_owner==""))) or 0,
            "low_location_confidence":db.scalar(select(func.count(Opportunity.id)).where(masters,Opportunity.location_confidence_score<LOCATION_ACCEPTANCE_THRESHOLD)) or 0,
            "low_data_quality":db.scalar(select(func.count(Opportunity.id)).where(masters,Opportunity.data_quality_score<.60)) or 0,
            "open_conflicts":db.scalar(select(func.count(OpportunityConflict.id)).where(OpportunityConflict.status=="OPEN")) or 0,
            "taxonomy_conflicts":db.scalar(select(func.count(OpportunityConflict.id)).where(OpportunityConflict.status=="OPEN",OpportunityConflict.conflict_type=="TAXONOMY_CONFLICT")) or 0,
            "field_conflicts":db.scalar(select(func.count(OpportunityConflict.id)).where(OpportunityConflict.status=="OPEN",OpportunityConflict.conflict_type=="FIELD_VALUE_CONFLICT")) or 0,
            "taxonomy_mappings":db.scalar(select(func.count(TaxonomyMapping.id))) or 0,
            "discovered_content_items":db.scalar(select(func.count(SourceContentItem.id))) or 0,
            "expired_opportunities":db.scalar(select(func.count(Opportunity.id)).where(masters,Opportunity.status.in_(["منتهية","منتهي","expired","EXPIRED"]))) or 0,
            "cancelled_opportunities":db.scalar(select(func.count(Opportunity.id)).where(masters,Opportunity.status.in_(["ملغاة","ملغي","CANCELLED","CANCELED"]))) or 0,
            "possibly_removed_opportunities":db.scalar(select(func.count(Opportunity.id)).where(masters,Opportunity.status.in_(["أزيلت من المصدر","ازيلت من المصدر","REMOVED_FROM_SOURCE","DELETED_FROM_SOURCE"]))) or 0,
            "incomplete_sources":db.scalar(select(func.count(Source.id)).where(Source.enabled.is_(True),Source.technical_health!="HEALTHY")) or 0,
            "limited_coverage_sources":db.scalar(select(func.count(Source.id)).where(Source.enabled.is_(True),Source.coverage_status.in_(["PUBLIC_COVERAGE_LIMITED","PRIVATE_API_REQUIRED","AUTHENTICATED_SOURCE_REQUIRED","PARTIAL_OFFICIAL_COVERAGE"]))) or 0,
            "source_errors":db.scalar(select(func.count(SourceError.id))) or 0,
        }}

@app.get("/api/admin/raw-records")
def raw_records(x_admin_token:str|None=Header(default=None),limit:int=Query(100,ge=1,le=500)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        rows=db.scalars(select(SourceOpportunity).options(selectinload(SourceOpportunity.source)).order_by(SourceOpportunity.last_seen_at.desc()).limit(limit)).all()
        return [{"id":r.id,"source":r.source.source_name_ar,"source_key":r.source.source_key,"title":r.source_title,"url":r.source_url,"hash":r.content_hash,"source_sector":r.source_sector,"source_activity":r.source_activity,"source_sub_activity":r.source_sub_activity,"source_subsector":r.source_subsector,"normalized_sector":r.normalized_sector,"normalized_subsector":r.normalized_subsector,"raw":r.raw_data_json,"last_seen":dt(r.last_seen_at)} for r in rows]

@app.get("/api/admin/source-content")
def source_content(source:str="ahda",x_admin_token:str|None=Header(default=None),limit:int=Query(300,ge=1,le=1000)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        source_row=db.scalar(select(Source).where(Source.source_key==source))
        if not source_row:raise HTTPException(404,"المصدر غير موجود")
        from .models import SourceContentItem
        rows=db.scalars(select(SourceContentItem).where(SourceContentItem.source_id==source_row.id).order_by(SourceContentItem.extracted_at.desc()).limit(limit)).all()
        return [{"url":r.url,"title":r.title,"publication_date":r.publication_date,"content_type":r.content_type,"description":r.extracted_description,"attachments":r.attachments_json,"keywords":r.detected_keywords_json,"fingerprint":r.fingerprint,"extracted_at":dt(r.extracted_at),"material_change":r.material_change} for r in rows]

@app.get("/api/admin/duplicates")
def duplicates(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        return [{"id":d.id,"left_id":d.left_opportunity_id,"right_id":d.right_opportunity_id,"left_title":db.get(Opportunity,d.left_opportunity_id).title_ar,"right_title":db.get(Opportunity,d.right_opportunity_id).title_ar,"score":d.confidence_score,"status":d.status,"explanation":d.explanation_json or {}} for d in db.scalars(select(DuplicateCandidate).where(DuplicateCandidate.status=="PENDING")).all()]

@app.get("/api/admin/location-reviews")
def location_reviews(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        rows=db.scalars(select(LocationReview).where(LocationReview.status=="PENDING").order_by(LocationReview.confidence_score.desc())).all()
        return [{"id":r.id,"source":db.get(Source,r.source_id).source_name_ar,"title":r.title,"sector":r.sector,"location":r.source_location,"description":r.description,"latitude":r.latitude,"longitude":r.longitude,"evidence":r.evidence,"score":r.confidence_score,"reason":r.reason,"url":(db.get(SourceOpportunity,r.source_record_id).source_url if r.source_record_id else "")} for r in rows]

@app.get("/api/admin/qualification-reviews")
def qualification_reviews(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        rows=db.scalars(select(QualificationReview).where(QualificationReview.status=="PENDING").order_by(QualificationReview.created_at.desc())).all()
        return [{"id":r.id,"source":db.get(Source,r.source_id).source_name_ar,"title":r.title,"url":r.source_url,
            "proposed_type":r.proposed_type,"reason":r.reason,"status":r.status} for r in rows]

@app.get("/api/admin/review-queue")
def review_queue(x_admin_token:str|None=Header(default=None),domain:str=Query("all"),status_filter:str=Query("OPEN",alias="status"),limit:int=Query(500,ge=1,le=1000),
                 priority:str|None=None,source_filter:str|None=None,disposition:str|None=None,min_age:int|None=None,max_age:int|None=None,
                 exclude_source_recheck:bool=False,master_status:str|None=None,evidence_status:str|None=None):
    """Unified logical review inventory; status is canonical OPEN or RESOLVED."""
    admin_auth(x_admin_token)
    domains={"duplicate","location","qualification","field_conflict","taxonomy_conflict"}
    field_labels={"opportunity_owner":"الجهة المالكة","location_description":"الموقع التفصيلي","title_ar":"العنوان العربي",
        "land_area_sqm":"المساحة","normalized_title":"العنوان المعياري","sector":"القطاع","short_description":"الوصف المختصر",
        "full_description":"الوصف الكامل","activity":"النشاط","sub_activity":"النشاط الفرعي","opportunity_type":"نوع الفرصة",
        "investment_model":"نموذج الاستثمار","status":"الحالة","submission_deadline":"موعد التقديم","contract_duration_years":"مدة العقد","investment_value":"القيمة الاستثمارية"}
    if domain!="all" and domain not in domains:raise HTTPException(422,"Unsupported review domain")
    if status_filter not in ("OPEN","RESOLVED","ALL"):raise HTTPException(422,"Unsupported review status")
    def wanted(raw):return status_filter=="ALL" or (status_filter=="OPEN" and raw in ("PENDING","OPEN")) or (status_filter=="RESOLVED" and raw not in ("PENDING","OPEN"))
    def status_sql(column):
        """The status filter in SQL, applied before LIMIT so older open items are never cut off by newer resolved ones."""
        if status_filter=="OPEN":return column.in_(("PENDING","OPEN"))
        if status_filter=="RESOLVED":return column.not_in(("PENDING","OPEN"))
        return sql_true()
    now=utcnow();items=[]
    with SessionLocal() as db:
        if domain in ("all","duplicate"):
            for row in db.scalars(select(DuplicateCandidate).where(status_sql(DuplicateCandidate.status)).order_by(DuplicateCandidate.created_at.desc()).limit(limit)).all():
                if not wanted(row.status):continue
                a=db.get(Opportunity,row.left_opportunity_id);b=db.get(Opportunity,row.right_opportunity_id);created=row.created_at
                items.append({"id":row.id,"domain":"duplicate","status":"OPEN" if row.status=="PENDING" else "RESOLVED","source_status":row.status,
                    "created_at":dt(created),"master_ids":[row.left_opportunity_id,row.right_opportunity_id],"title":f"{a.title_ar if a else 'سجل غير متاح'} ↔ {b.title_ar if b else 'سجل غير متاح'}",
                    "reason_key":"DUPLICATE_IDENTITY_AMBIGUITY","reason":"candidate_match","reason_label":"هل هاتان الفرصتان في الأصل فرصة واحدة؟",
                    "evidence":{"confidence_score":row.confidence_score,"explanation":row.explanation_json or {}},"url":None})
        if domain in ("all","location"):
            for row in db.scalars(select(LocationReview).where(status_sql(LocationReview.status)).order_by(LocationReview.created_at.desc()).limit(limit)).all():
                if not wanted(row.status):continue
                source=db.get(Source,row.source_id);record=db.get(SourceOpportunity,row.source_record_id) if row.source_record_id else None;created=row.created_at
                items.append({"id":row.id,"domain":"location","status":"OPEN" if row.status=="PENDING" else "RESOLVED","source_status":row.status,
                    "created_at":dt(created),"master_ids":[record.master_opportunity_id] if record and record.master_opportunity_id else [],"title":row.title,
                    "reason_key":"LOCATION_EVIDENCE_AMBIGUITY","reason":row.reason or "location_review","reason_label":"هل تقع هذه الفرصة فعلًا في محافظة الأحساء؟",
                    "source":source.source_name_ar if source else None,"source_record_id":row.source_record_id,
                    "evidence":{"location":row.source_location,"evidence":row.evidence,"description":row.description,"score":row.confidence_score},"url":record.source_url if record else None})
        if domain in ("all","qualification"):
            for row in db.scalars(select(QualificationReview).where(status_sql(QualificationReview.status)).order_by(QualificationReview.created_at.desc()).limit(limit)).all():
                if not wanted(row.status):continue
                source=db.get(Source,row.source_id);record=db.get(SourceOpportunity,row.source_record_id) if row.source_record_id else None;created=row.created_at
                items.append({"id":row.id,"domain":"qualification","status":"OPEN" if row.status=="PENDING" else "RESOLVED","source_status":row.status,
                    "created_at":dt(created),"master_ids":[record.master_opportunity_id] if record and record.master_opportunity_id else [],"title":row.title,
                    "reason_key":"INVESTMENT_ELIGIBILITY_AMBIGUITY","reason":row.reason or "qualification_review","reason_label":"هل هذه الفرصة استثمارية ومؤهلة للعرض؟",
                    "source":source.source_name_ar if source else None,"source_record_id":row.source_record_id,
                    "evidence":{"proposed_type":row.proposed_type},"url":row.source_url})
        if domain in ("all","field_conflict","taxonomy_conflict"):
            query=select(OpportunityConflict).where(status_sql(OpportunityConflict.status))
            if domain=="taxonomy_conflict":query=query.where(OpportunityConflict.conflict_type=="TAXONOMY_CONFLICT")
            elif domain=="field_conflict":query=query.where(OpportunityConflict.conflict_type!="TAXONOMY_CONFLICT")
            query=query.order_by(OpportunityConflict.detected_at.desc()).limit(limit)
            for row in db.scalars(query).all():
                case_domain="taxonomy_conflict" if row.conflict_type=="TAXONOMY_CONFLICT" else "field_conflict"
                if domain not in ("all",case_domain) or not wanted(row.status):continue
                master=db.get(Opportunity,row.opportunity_id);source=db.get(Source,row.source_id);record=db.get(SourceOpportunity,row.source_record_id);created=row.detected_at
                reason_key={"contract_duration_years":"DURATION_UNIT_OR_SEMANTICS_UNVERIFIED","investment_value":"INVESTMENT_VALUE_ZERO_WITHOUT_UNIT_OR_MEANING"}.get(row.field_name,"STANDARDIZATION_EVIDENCE_REVIEW") if row.conflict_type=="STANDARDIZATION_REVIEW" else f"FIELD_CONFLICT:{row.field_name}"
                reason_label={"DURATION_UNIT_OR_SEMANTICS_UNVERIFIED":"مدة العقد في المصدر بلا وحدة واضحة (سنوات أم شهور؟)","INVESTMENT_VALUE_ZERO_WITHOUT_UNIT_OR_MEANING":"القيمة الاستثمارية في المصدر صفر وبلا عملة أو توضيح"}.get(reason_key,f"المصدران يذكران قيمتين مختلفتين لـ{field_labels.get(row.field_name,row.field_name)}")
                items.append({"id":row.id,"domain":case_domain,"status":"OPEN" if row.status=="OPEN" else "RESOLVED","source_status":row.status,
                    "created_at":dt(created),"master_ids":[row.opportunity_id],"title":master.title_ar if master else "فرصة غير متاحة",
                    "reason_key":reason_key,"reason":reason_key,
                    "reason_label":reason_label,"field":row.field_name,"source":source.source_name_ar if source else None,"source_record_id":row.source_record_id,
                    "evidence":{"selected":row.selected_value,"conflicting":row.conflicting_value,"source_url":record.source_url if record else None,
                        "mapping_rule":((((record.standardized_data_json or {}).get("fields") or {}).get(row.field_name) or {}).get("rule") if record else None),
                        "review_flags":((((record.standardized_data_json or {}).get("fields") or {}).get(row.field_name) or {}).get("review_flags",[]) if record else []),
                        "guarded_standardization":row.conflict_type=="STANDARDIZATION_REVIEW"},"url":record.source_url if record else None})
        items.sort(key=lambda item:(item["created_at"] or ""),reverse=True)
        master_ids={mid for item in items for mid in item["master_ids"]}
        master_rows={mid:db.get(Opportunity,mid) for mid in master_ids}
        enrichment_events=db.scalars(select(AuditEvent).where(AuditEvent.event_type.in_(("REVIEW_EVIDENCE_ENRICHED","REVIEW_SOURCE_RECHECK_REQUESTED")))
            .order_by(AuditEvent.id.desc()).limit(2000)).all()
        dispositions={}
        for event in enrichment_events:
            payload=event.after_json or {}
            if isinstance(payload,dict) and payload.get("review_id") is not None:
                key=(payload.get("review_type"),int(payload["review_id"]))
                roles={str(evidence.get("evidence_role") or "") for evidence in payload.get("evidence",[]) if isinstance(evidence,dict)}
                classification=payload.get("classification") or payload.get("disposition")
                dispositions.setdefault(key,"SOURCE_RECHECK_REQUIRED" if classification=="SOURCE_RECHECK_REQUIRED"
                    or "SOURCE_SCOPE_ONLY_NO_PROJECT_SITE" in roles else payload.get("disposition"))
        for item in items:
            event_type={"field_conflict":"OPPORTUNITY_CONFLICT","taxonomy_conflict":"OPPORTUNITY_CONFLICT",
                "location":"LOCATION_REVIEW","qualification":"QUALIFICATION_REVIEW"}.get(item["domain"])
            item["disposition"]=dispositions.get((event_type,item["id"]),"HUMAN_REVIEW_REQUIRED")
            source_record=db.get(SourceOpportunity,item.get("source_record_id")) if item.get("source_record_id") else None
            source_entity=db.get(Source,source_record.source_id) if source_record else None
            if item["disposition"]!="SOURCE_RECHECK_REQUIRED" and item["domain"] in ("field_conflict","taxonomy_conflict") and item.get("field")=="investment_value" and str(item.get("evidence",{}).get("conflicting"))=="0" and source_entity and source_entity.source_key=="invest-saudi":
                source_record=db.get(SourceOpportunity,item.get("source_record_id"));master=db.get(Opportunity,(item.get("master_ids") or [None])[0])
                raw=source_record.raw_data_json if source_record and isinstance(source_record.raw_data_json,dict) else {}
                if str(raw.get("investmentSize")).strip() in ("0","0.0") and (not master or not master.currency): item["disposition"]="SOURCE_RECHECK_REQUIRED"
            if item["disposition"]!="SOURCE_RECHECK_REQUIRED" and item["domain"]=="location":
                source_record=db.get(SourceOpportunity,item.get("source_record_id"));raw=source_record.raw_data_json if source_record and isinstance(source_record.raw_data_json,dict) else {}
                if (raw.get("source_scope")=="SOURCE_SCOPE_AL_AHSA" and not (raw.get("project_location") or raw.get("location"))): item["disposition"]="SOURCE_RECHECK_REQUIRED"
            item["evidence_status"]="SOURCE_RECHECK_REQUIRED" if item["disposition"]=="SOURCE_RECHECK_REQUIRED" else "EVIDENCE_AVAILABLE" if item.get("source_record_id") or item.get("evidence",{}).get("explanation") else "EVIDENCE_LIMITED"
            created=datetime.fromisoformat(item["created_at"].replace("Z","+00:00")) if item["created_at"] else now
            if created.tzinfo is None:created=created.replace(tzinfo=timezone.utc)
            item["age_days"]=max(0,(now-created).days)
            masters=[master_rows.get(mid) for mid in item["master_ids"]]
            published=any(master and master.status in ACTIVE_STATUSES for master in masters)
            deadlines=[]
            for master in masters:
                if master and master.submission_deadline:
                    try:deadlines.append((date.fromisoformat(master.submission_deadline)-local_today()).days)
                    except (ValueError,TypeError):pass
            item["priority"]="P1" if published and any(0<=days<=7 for days in deadlines) else "P2" if published else "P3" if item["domain"] in ("duplicate","field_conflict","taxonomy_conflict") else "P4"
            item["entity_state"]=[{"id":mid,"merged_into_id":master_rows[mid].merged_into_id if master_rows.get(mid) else None,
                                   "status":master_rows[mid].status if master_rows.get(mid) else None} for mid in item["master_ids"]]
        if exclude_source_recheck: items=[item for item in items if item["disposition"]!="SOURCE_RECHECK_REQUIRED"]
        if priority: items=[item for item in items if item.get("priority")==priority]
        if disposition=="ACTIONABLE": items=[item for item in items if item.get("disposition")!="SOURCE_RECHECK_REQUIRED"]
        elif disposition and disposition!="ALL": items=[item for item in items if item.get("disposition")==disposition]
        if source_filter: items=[item for item in items if item.get("source")==source_filter or any(source_filter==entry.get("source_key") for entry in item.get("sources",[]))]
        if min_age is not None: items=[item for item in items if item.get("age_days",0)>=min_age]
        if max_age is not None: items=[item for item in items if item.get("age_days",0)<=max_age]
        if master_status: items=[item for item in items if any(str(entity.get("status") or "")==master_status for entity in item.get("entity_state",[]))]
        if evidence_status: items=[item for item in items if item.get("evidence_status")==evidence_status]
        rank={"P1":1,"P2":2,"P3":3,"P4":4}
        items.sort(key=lambda item:(rank.get(item.get("priority"),9),-item.get("age_days",0),item.get("created_at") or ""))
        return items[:limit]

def _review_version_token(db, domain:str, review_id:int) -> str:
    """Fingerprint the review, evidence and linked Master state for optimistic locking."""
    payload={"domain":domain,"id":int(review_id)}
    if domain in ("field_conflict","taxonomy_conflict"):
        row=db.get(OpportunityConflict,review_id)
        if not row: raise HTTPException(404,"المراجعة غير موجودة")
        master=db.get(Opportunity,row.opportunity_id);source=db.get(SourceOpportunity,row.source_record_id)
        payload.update(status=row.status,field=row.field_name,selected=row.selected_value,conflicting=row.conflicting_value,
            detected_at=dt(row.detected_at),master_updated=dt(master.updated_at) if master else None,
            source_hash=source.content_hash if source else None,source_seen=dt(source.last_seen_at) if source else None)
    elif domain=="duplicate":
        row=db.get(DuplicateCandidate,review_id)
        if not row: raise HTTPException(404,"المراجعة غير موجودة")
        left=db.get(Opportunity,row.left_opportunity_id);right=db.get(Opportunity,row.right_opportunity_id)
        payload.update(status=row.status,created_at=dt(row.created_at),score=row.confidence_score,
            left_updated=dt(left.updated_at) if left else None,left_merged=left.merged_into_id if left else None,
            right_updated=dt(right.updated_at) if right else None,right_merged=right.merged_into_id if right else None)
    elif domain=="location":
        row=db.get(LocationReview,review_id)
        if not row: raise HTTPException(404,"المراجعة غير موجودة")
        source=db.get(SourceOpportunity,row.source_record_id) if row.source_record_id else None
        master=db.get(Opportunity,source.master_opportunity_id) if source and source.master_opportunity_id else None
        payload.update(status=row.status,created_at=dt(row.created_at),source_hash=source.content_hash if source else None,
            source_seen=dt(source.last_seen_at) if source else None,master_updated=dt(master.updated_at) if master else None)
    elif domain=="qualification":
        row=db.get(QualificationReview,review_id)
        if not row: raise HTTPException(404,"المراجعة غير موجودة")
        source=db.get(SourceOpportunity,row.source_record_id) if row.source_record_id else None
        payload.update(status=row.status,created_at=dt(row.created_at),source_hash=source.content_hash if source else None,
            source_seen=dt(source.last_seen_at) if source else None)
    else: raise HTTPException(422,"نوع المراجعة غير مدعوم")
    evidence_entity_type={"field_conflict":"OPPORTUNITY_CONFLICT","taxonomy_conflict":"OPPORTUNITY_CONFLICT",
        "location":"LOCATION_REVIEW","qualification":"QUALIFICATION_REVIEW"}.get(domain)
    if evidence_entity_type:
        evidence_event=db.scalar(select(AuditEvent).where(AuditEvent.event_type=="REVIEW_EVIDENCE_ENRICHED",
            AuditEvent.entity_type=="review_evidence",AuditEvent.entity_id==f"{evidence_entity_type}:{review_id}")
            .order_by(AuditEvent.id.desc()).limit(1))
        if evidence_event:
            evidence_payload=evidence_event.after_json if isinstance(evidence_event.after_json,dict) else {}
            evidence_encoded=json.dumps(evidence_payload,ensure_ascii=False,sort_keys=True,separators=(",",":"),default=str)
            payload["evidence_event_id"]=evidence_event.id
            payload["evidence_fingerprint"]=hashlib.sha256(evidence_encoded.encode("utf-8")).hexdigest()
    encoded=json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(",",":"),default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

def _require_review_version(db, domain:str, review_id:int, token:str|None):
    if not token:
        raise HTTPException(409,"تعذر التحقق من نسخة المراجعة؛ أعد تحميل الحالة ثم عاين القرار مجددًا.")
    if token!=_review_version_token(db,domain,review_id):
        raise HTTPException(409,"تم تحديث هذه الحالة منذ فتحها، يرجى مراجعة البيانات المحدثة.")

def _workbench_allowed_actions(item:dict, role:str):
    if item.get("status")!="OPEN" or not role_has(role,"review_decide"): return []
    if item.get("disposition")=="SOURCE_RECHECK_REQUIRED": return []
    domain=item.get("domain")
    if domain in ("field_conflict","taxonomy_conflict"):
        actions=[{"key":"keep","label":"الإبقاء على القيمة الحالية"},{"key":"use_source","label":"استخدام القيمة من المصدر"}]
        if item.get("evidence",{}).get("guarded_standardization"):
            actions=[{"key":"keep","label":"تأكيد بقاء القيمة الحالية"}]
        if domain=="taxonomy_conflict" and item.get("field")=="sector" and not _valid_canonical_sector(item.get("evidence",{}).get("conflicting")):
            actions=[action for action in actions if action["key"]!="use_source"]
        return actions
    if domain=="duplicate": return [{"key":"reject","label":"لا، فرصتان مختلفتان"},{"key":"merge","label":"نعم، ادمجهما في فرصة واحدة"}]
    if domain=="location": return [{"key":"accept","label":"نعم، الفرصة في الأحساء"},{"key":"reject","label":"لا، ليست في الأحساء"}]
    if domain=="qualification": return ([{"key":"accept","label":"نعم، فرصة استثمارية مؤهلة"},{"key":"reject","label":"لا، ليست مؤهلة"}] if role_has(role,"publication_control") else [])
    return []

def _valid_canonical_sector(value):
    from .standardization import canonical_id as standard_sector_id
    return bool(value and standard_sector_id("sector",value)!="sector:unspecified")

def _workbench_sources(db, master_ids:list[int], field:str|None, include_raw:bool=False, source_record_id:int|None=None):
    # Location and qualification reviews can be created before a SourceOpportunity
    # is attached to a Master. Keep that review's own record visible in the workbench.
    source_scope=SourceOpportunity.master_opportunity_id.in_(master_ids or [-1])
    if source_record_id is not None:
        source_scope=or_(source_scope,SourceOpportunity.id==int(source_record_id))
    records=db.scalars(select(SourceOpportunity).where(source_scope)
        .options(selectinload(SourceOpportunity.source)).order_by(SourceOpportunity.id)).all()
    result=[]
    for record in records:
        raw=record.raw_data_json if isinstance(record.raw_data_json,dict) else {}
        standardized=record.standardized_data_json if isinstance(record.standardized_data_json,dict) else {}
        fields=(standardized.get("fields") or {}) if isinstance(standardized,dict) else {}
        field_data=fields.get(field,{}) if field else {}
        excerpt={key:raw.get(key) for key in ("description","attributes","source_taxonomy","sector","activity","sub_activity","investmentSize","status") if key in raw}
        link=resolve_source_link(record,record.source)
        item={"source_id":record.source_id,"source":record.source.source_name_ar if record.source else "مصدر غير معروف",
            "publisher":record.source.organization_name if record.source else None,
            "source_key":record.source.source_key if record.source else None,"source_record_id":record.id,
            "master_id":record.master_opportunity_id,
            "source_opportunity_id":record.source_opportunity_id,"raw_title":record.source_title,
            "raw_field_value":(raw.get(field) if field and field in raw else getattr(record,{"opportunity_owner":"source_owner","status":"raw_status","location_description":"raw_location"}.get(field,"source_"+field),None) if field else None),
            "normalized_value":field_data.get("value") if isinstance(field_data,dict) else None,
            "mapping_rule":field_data.get("rule") if isinstance(field_data,dict) else None,
            "observed_at":dt(record.last_seen_at),"source_state":record.canonical_status,
            "source_url":link.get("url"),"source_link_status":link.get("link_health"),"evidence_note":field_data.get("review_flags",[]) if isinstance(field_data,dict) else [],
            "raw_excerpt":excerpt}
        if include_raw: item["raw_payload"]=raw
        result.append(item)
    return result

def _workbench_recommendation(db, item:dict) -> dict:
    """Small, deterministic recommendations only when source authority is provable."""
    none={"action":None,"confidence":"NONE","reason":"لا توجد توصية آلية موثوقة","supporting_evidence":[],
          "contradictory_evidence":[],"rule":None,"label":None,"confidence_levels_available":["HIGH","MEDIUM","NONE"]}
    if item.get("status")!="OPEN" or item.get("disposition")=="SOURCE_RECHECK_REQUIRED":
        return {**none,"reason":"لا توجد توصية آلية موثوقة قبل اكتمال تحقق المصدر."}
    domain=item.get("domain")
    if domain not in ("field_conflict","taxonomy_conflict") or not item.get("field"):
        return {**none,"reason":"هذه الحالة تحتاج حكمًا بشريًا ولا تنطبق عليها قاعدة توصية معتمدة."}
    field=item["field"]
    record=db.get(SourceOpportunity,item.get("source_record_id")) if item.get("source_record_id") else None
    conflict=db.get(OpportunityConflict,int(item["id"]))
    master=db.get(Opportunity,conflict.opportunity_id) if conflict else None
    if not record or not conflict or not master or master.merged_into_id is not None:
        return {**none,"reason":"لا تتوفر سلسلة أدلة مكتملة لإصدار توصية."}
    standardized=record.standardized_data_json if isinstance(record.standardized_data_json,dict) else {}
    field_data=((standardized.get("fields") or {}).get(field) or {})
    mapped=field_data.get("value")
    if mapped in (None,"") or str(mapped).strip()!=str(conflict.conflicting_value).strip():
        return {**none,"reason":"قيمة المصدر ليست مثبتة كقيمة معيارية مطابقة للتعارض."}
    source=db.get(Source,record.source_id)
    if not rcu_conflict_source_value_is_promotable(source,record,field,conflict.conflicting_value):
        return {**none,"reason":"دليل الحالة أو الموعد من مصدر RCU ما زال يتطلب مراجعة ولا يصلح للترقية إلى القيمة الموحدة."}
    source_priority=source.priority if source else None
    current_provenance=db.scalars(select(FieldProvenance).where(
        FieldProvenance.opportunity_id==master.id,FieldProvenance.field_name==field
    ).order_by(FieldProvenance.captured_at.desc()).limit(20)).all()
    current_priorities=[]
    current_values=[]
    for provenance in current_provenance:
        provenance_source=db.get(Source,provenance.source_id)
        if provenance_source:
            current_priorities.append((provenance_source.priority,provenance.source_id,provenance.selected_value))
            current_values.append(str(provenance.selected_value).strip())
    # Source.priority is the platform's accepted authority ordering (lower wins).
    # If current-value authority is absent or tied, keep the decision with the analyst.
    if source_priority is None or not current_priorities:
        return {**none,"reason":"ترتيب موثوقية المصدر لا يحسم التعارض بوضوح؛ يلزم تقييم المحلل."}
    if field_data.get("mapping_status")!="MAPPED" or not field_data.get("rule"):
        return {**none,"reason":"حالة توحيد القيمة لا تسمح بتوصية حتمية."}
    canonical_best=min(priority for priority,_,_ in current_priorities)
    current_value=str(getattr(master,field,None)).strip()
    current_evidence=[{"source_id":source_id,"source_priority":priority,"value":value}
        for priority,source_id,value in current_priorities]
    source_evidence={"source_id":record.source_id,"source_record_id":record.id,"source_priority":source_priority,
        "field":field,"value":mapped,"mapping_rule":field_data.get("rule"),"mapping_status":field_data.get("mapping_status"),
        "content_hash":record.content_hash}
    if source_priority < canonical_best:
        action="use_source";confidence="HIGH"
        reason="قيمة المصدر موحدة صراحةً، ومصدرها أعلى موثوقية من جميع مصادر توثيق القيمة الحالية."
        rule="AUTHORITATIVE_SOURCE_OUTRANKS_CANONICAL_PROVENANCE_V1"
        supporting=[source_evidence];contradictory=current_evidence
    elif canonical_best < source_priority <= canonical_best+1 and set(current_values)=={current_value}:
        action="keep";confidence="MEDIUM"
        reason="القيمة الحالية مدعومة بمصدر أعلى موثوقية، بينما المصدر المتعارض مباشر لكنه أقل بدرجة واحدة."
        rule="CANONICAL_PROVENANCE_OUTRANKS_SOURCE_V1"
        supporting=current_evidence;contradictory=[source_evidence]
    else:
        return {**none,"reason":"ترتيب موثوقية المصدر لا يحسم التعارض بوضوح؛ يلزم تقييم المحلل."}
    return {"action":action,"confidence":confidence,"label":"اعتماد قيمة المصدر" if action=="use_source" else "الإبقاء على القيمة الحالية",
        "reason":reason,
        "supporting_evidence":supporting,"contradictory_evidence":contradictory,"rule":rule,
        "basis":{"source_priority":source_priority,"canonical_priorities":sorted({p for p,_,_ in current_priorities})},
        "confidence_levels_available":["HIGH","MEDIUM","NONE"]}

def _workbench_timeline(db,item,entity_type:str,entity_id:int):
    events=db.scalars(select(AuditEvent).where(AuditEvent.entity_type==entity_type,AuditEvent.entity_id==str(entity_id))
        .order_by(AuditEvent.created_at.asc(),AuditEvent.id.asc()).limit(300)).all()
    event_types={
        "REVIEW_ASSIGNED":("ASSIGNED","إسناد المراجعة"),
        "REVIEW_EVIDENCE_ENRICHED":("EVIDENCE_ENRICHED","إثراء الأدلة"),
        "REVIEW_RECOMMENDATION_SHOWN":("RECOMMENDATION_SHOWN","عرض توصية النظام"),
        "REVIEW_DECISION_PREVIEWED":("DECISION_PREVIEWED","معاينة القرار"),
        "REVIEW_REOPENED":("REOPENED","إعادة فتح المراجعة"),
        "REVIEW_FIELD_KEEP":("RESOLVED","حسم: الإبقاء على القيمة"),
        "REVIEW_FIELD_USE_SOURCE":("RESOLVED","حسم: اعتماد قيمة المصدر"),
        "REVIEW_DUPLICATE_REJECTED":("RESOLVED","حسم: فرصتان مختلفتان"),
        "REVIEW_DUPLICATE_MERGED":("RESOLVED","حسم: دمج التكرار"),
        "REVIEW_DUPLICATE_UNDONE":("MERGE_UNDONE","التراجع عن دمج التكرار"),
        "REVIEW_LOCATION_ACCEPTED":("RESOLVED","حسم مراجعة الموقع: اعتماد"),
        "REVIEW_LOCATION_REJECTED":("RESOLVED","حسم مراجعة الموقع: رفض"),
        "REVIEW_AUTONOMOUS_SUPERSEDED":("SUPERSEDED","إغلاق آلي: مراجعة متجاوزة"),
        "REVIEW_QUALIFICATION_ACCEPTED":("RESOLVED","حسم مراجعة الأهلية: اعتماد"),
        "REVIEW_QUALIFICATION_REJECTED":("RESOLVED","حسم مراجعة الأهلية: رفض"),
        "REVIEW_SECTOR_INFERENCE_ACCEPTED":("RESOLVED","اعتماد استدلال القطاع"),
    }
    timeline=[]
    evidence_events=db.scalars(select(AuditEvent).where(AuditEvent.entity_type=="review_evidence",
        AuditEvent.entity_id==f"{entity_type}:{entity_id}").order_by(AuditEvent.created_at.asc(),AuditEvent.id.asc()).limit(100)).all()
    for event in sorted([*events,*evidence_events],key=lambda e:(dt(e.created_at) or "",e.id)):
        after=event.after_json if isinstance(event.after_json,dict) else {}
        before=event.before_json if isinstance(event.before_json,dict) else {}
        kind,label=event_types.get(event.event_type,(after.get("decision") or event.event_type,event.event_type))
        actor=(event.request_metadata or {}).get("actor")
        if actor is None and event.user_id is None:
            actor="غير متوفر في السجل التاريخي" if event.event_type.startswith("REVIEW_") else "النظام"
        timeline.append({"event_type":kind,"label":label,"actor":actor,"timestamp":dt(event.created_at),
            "description":after.get("reason") or after.get("reopen_reason") or after.get("description") or label,
            "previous_value":before.get("value",before.get("status")),"new_value":after.get("value",after.get("status")),
            "evidence_reference":(after.get("evidence") or {}).get("source_record_id") if isinstance(after.get("evidence"),dict) else None,
            "legacy_incomplete":False,"event_id":f"audit:{event.id}","_sort_kind":1,"_sort_id":event.id,"_sort_part":0})
        recommendation=((after.get("evidence") or {}).get("recommendation") if isinstance(after.get("evidence"),dict) else after)
        if event.event_type=="REVIEW_EVIDENCE_ENRICHED":
            classification=after.get("classification") or after.get("disposition")
            timeline[-1]["event_type"]="SOURCE_RECHECK_STATUS_CHANGED" if classification else "EVIDENCE_ENRICHED"
            timeline[-1]["label"]="تغير حالة تحقق المصدر" if classification else "إثراء الأدلة"
            timeline[-1]["description"]=classification or timeline[-1]["description"]
        if isinstance(recommendation,dict) and recommendation.get("disposition") in ("FOLLOWED_RECOMMENDATION","OVERRIDDEN_RECOMMENDATION"):
            followed=recommendation.get("disposition")=="FOLLOWED_RECOMMENDATION"
            timeline.append({"event_type":"RECOMMENDATION_FOLLOWED" if followed else "RECOMMENDATION_OVERRIDDEN",
                "label":"اتباع توصية النظام" if followed else "تجاوز توصية النظام","actor":actor,"timestamp":dt(event.created_at),
                "description":recommendation.get("override_reason") or recommendation.get("reason") or "",
                "previous_value":recommendation.get("action"),"new_value":after.get("decision"),"evidence_reference":None,"legacy_incomplete":False,
                "event_id":f"audit:{event.id}:recommendation","_sort_kind":1,"_sort_id":event.id,"_sort_part":1})
    system_events=db.scalars(select(SystemEvent).where(SystemEvent.event_type.like("REVIEW%"))
        .order_by(SystemEvent.created_at.asc(),SystemEvent.id.asc()).limit(2000)).all()
    for event in system_events:
        payload=event.payload if isinstance(event.payload,dict) else {}
        matches=(payload.get("review_id")==entity_id or payload.get("prior_review_id")==entity_id)
        if not matches:continue
        timeline.append({"event_type":"SYSTEM_REEVALUATION" if "REOPENED" not in event.event_type else "REOPENED",
            "label":"إعادة تقييم آلية" if "REOPENED" not in event.event_type else "إعادة فتح بعد دليل مصدر جديد",
            "actor":"النظام","timestamp":dt(event.created_at),"description":payload.get("reason") or event.event_type,
            "previous_value":None,"new_value":None,"evidence_reference":payload.get("source_record_id"),"legacy_incomplete":False,
            "event_id":f"system:{event.id}","_sort_kind":2,"_sort_id":event.id,"_sort_part":0})
    created=item.get("created_at")
    if created:
        timeline.append({"event_type":"CREATED","label":"إنشاء المراجعة","actor":None,"timestamp":created,
            "description":"أُنشئت حالة المراجعة.","previous_value":None,"new_value":"OPEN","evidence_reference":None,"legacy_incomplete":False,
            "event_id":f"created:{entity_id}","_sort_kind":0,"_sort_id":int(entity_id),"_sort_part":0})
    # Existing domain tables do not consistently retain a resolution timestamp. Do not infer it.
    if item.get("status")!="OPEN" and not any(event.event_type not in ("REVIEW_RECOMMENDATION_SHOWN","REVIEW_EVIDENCE_ENRICHED") for event in events):
        timeline.append({"event_type":"LEGACY_DECISION_INCOMPLETE","label":"قرار تاريخي — بعض بيانات التدقيق غير متوفرة",
            "actor":"غير متوفر","timestamp":None,"description":"لا تتوفر هوية المنفذ أو وقت القرار في السجل التاريخي.",
            "previous_value":None,"new_value":item.get("source_status"),"evidence_reference":None,"legacy_incomplete":True,
            "event_id":None,"_sort_kind":9,"_sort_id":0,"_sort_part":0})
    timeline.sort(key=lambda event:(event.get("timestamp") is None,event.get("timestamp") or "",
        event.get("_sort_kind",9),event.get("_sort_id",0),event.get("_sort_part",0)))
    for event in timeline:
        event["historical_unknown_time"]=event.get("timestamp") is None
        event["timeline_group"]="HISTORICAL_UNKNOWN_TIME" if event["historical_unknown_time"] else "CHRONOLOGICAL"
        event.pop("_sort_kind",None);event.pop("_sort_id",None);event.pop("_sort_part",None)
    return timeline

def _workbench_detail(db, item:dict, *, include_raw:bool=False):
    domain=item["domain"];rid=int(item["id"]);field=item.get("field")
    master_ids=[int(value) for value in item.get("master_ids",[]) if value is not None]
    sources=_workbench_sources(db,master_ids,field,include_raw=include_raw,source_record_id=item.get("source_record_id"))
    item={**item,"linked_source_count":len(sources),"sources":sources}
    masters=[]
    for master_id in master_ids:
        master=db.get(Opportunity,master_id)
        if master:
            masters.append({"id":master.id,"canonical_id":master.canonical_id,"title":master.title_ar,"status":master.status,
                "owner":canonical_owner_name(master.opportunity_owner),"owner_source":master.opportunity_owner,"publisher":None,"publication_platform":master.primary_publication_platform,"sector":authority_label_for(master),"source_sector":canonical_value("sector",master.sector),
                "activity":master.activity,"sub_activity":master.sub_activity,"location":master.location_description,
                "city":master.city,"district":master.district,"latitude":master.latitude,"longitude":master.longitude,
                "area":master.land_area_sqm,"area_unit":"m²" if master.land_area_sqm is not None else None,
                "investment_value":master.investment_value,"currency":master.currency,**display_duration(master),
               "deadline":master.submission_deadline,
                "updated_at":dt(master.updated_at)})
    item["masters"]=masters
    if domain=="duplicate":
        candidate=db.get(DuplicateCandidate,rid)
        item["duplicate_comparison"]=compare_duplicate_candidate(db,candidate) if candidate else None
    current=None;provenance=[];history=[]
    if domain in ("field_conflict","taxonomy_conflict"):
        conflict=db.get(OpportunityConflict,rid);master=db.get(Opportunity,conflict.opportunity_id) if conflict else None
        if conflict and master:
            current=getattr(master,conflict.field_name,None)
            p_rows=db.scalars(select(FieldProvenance).where(FieldProvenance.opportunity_id==master.id,FieldProvenance.field_name==field)
                .order_by(FieldProvenance.captured_at.desc()).limit(10).options(selectinload(FieldProvenance.source))).all()
            provenance=[{"value":p.selected_value,"source":p.source.source_name_ar if p.source else None,"source_id":p.source_id,
                "source_record_id":p.source_record_id,"captured_at":dt(p.captured_at),"confidence":p.confidence} for p in p_rows]
            changes=db.scalars(select(ChangeHistory).where(ChangeHistory.opportunity_id==master.id,ChangeHistory.changed_field==field)
                .order_by(ChangeHistory.detected_at.desc()).limit(20)).all()
            history=[{"value":c.new_value,"previous_value":c.previous_value,"source_id":c.source_id,"observed_at":dt(c.detected_at),"current":index==0 and getattr(master,field,None)==c.new_value} for index,c in enumerate(reversed(changes))]
            # Include source observation versions only for this source and field; they are ordered by time, never interpreted as authority.
            record=db.get(SourceOpportunity,conflict.source_record_id)
            if record:
                obs=db.scalars(select(SourceObservation).where(SourceObservation.source_opportunity_id==record.id)
                    .order_by(SourceObservation.last_seen_at.desc()).limit(20)).all()
                for observation in reversed(obs):
                    raw=observation.raw_data_json if isinstance(observation.raw_data_json,dict) else {}
                    raw_value=raw.get(field)
                    if raw_value is None and field=="opportunity_owner": raw_value=raw.get("owner")
                    if raw_value is None and field in ("sector","activity","sub_activity"): raw_value=(raw.get("source_taxonomy") or {}).get(field)
                    if raw_value is not None: history.append({"value":raw_value,"source_id":record.source_id,"source_record_id":record.id,"observed_at":dt(observation.last_seen_at),"observation_id":observation.id,"historical":True})
            history.sort(key=lambda row:row.get("observed_at") or "")
    competing=[]
    for source in sources:
        value=source.get("normalized_value")
        if value in (None,""): value=source.get("raw_field_value")
        competing.append({"value":value,"source":source.get("source"),"source_record_id":source.get("source_record_id"),"observed_at":source.get("observed_at")})
    present=[" ".join(str(row["value"]).split()).casefold() for row in competing if row.get("value") not in (None,"")]
    if len(present)>1: assessment="AGREEMENT" if len(set(present))==1 else "CONFLICT"
    elif present: assessment="MISSING_VALUE" if len(competing)>1 else "SINGLE_SOURCE"
    else: assessment="MISSING_VALUE"
    item["comparison"]={"current_value":current,"competing_values":competing,
        "assessment":assessment,"canonical_provenance":provenance}
    item["history"]=history
    entity_type={"duplicate":"duplicate_candidate","location":"location_review","qualification":"qualification_review","field_conflict":"opportunity_conflict","taxonomy_conflict":"opportunity_conflict"}.get(domain)
    item["timeline"]=_workbench_timeline(db,item,entity_type,rid) if entity_type else []
    item["version_token"]=_review_version_token(db,domain,rid)
    item["recommendation"]=_workbench_recommendation(db,item)
    item["recommendation_version"]=hashlib.sha256(json.dumps({"version_token":item["version_token"],
        "recommendation":item["recommendation"]},ensure_ascii=False,sort_keys=True,separators=(",",":"),default=str).encode("utf-8")).hexdigest()
    role=(request_context.get().get("user") or {}).get("role")
    item["allowed_actions"]=_workbench_allowed_actions(item,role or "admin_token")
    item["reopen_allowed"]=(item.get("status")=="RESOLVED" and role_has(role or "admin_token","review_decide")
        and item.get("source_status") in _review_closed_statuses(domain))
    # Preserve the queue's evidence disposition, particularly SOURCE_RECHECK_REQUIRED.
    # The queue has already computed it from the latest enrichment and source scope.
    item["disposition"]=item.get("disposition") or ("HUMAN_REVIEW_REQUIRED" if item.get("status")=="OPEN" else "RESOLVED")
    return item

def _require_actionable_review(token:str|None, domain:str, review_id:int):
    """Keep source-recheck cases out of all direct human decision endpoints."""
    rows=review_queue(token,domain,"OPEN",1000)
    item=next((row for row in rows if int(row["id"])==int(review_id)),None)
    if not item:
        raise HTTPException(409,"الحالة لم تعد مفتوحة؛ أعد تحميل الطابور.")
    if item.get("disposition")=="SOURCE_RECHECK_REQUIRED":
        raise HTTPException(409,"هذه الحالة تتطلب تحققًا من المصدر ولا تسمح بقرار حسم حاليًا.")
    return item

def _current_recommendation_snapshot(db,token,domain,review_id):
    rows=review_queue(token,domain,"OPEN",1000)
    item=next((row for row in rows if int(row["id"])==int(review_id)),None)
    if not item: raise HTTPException(409,"الحالة لم تعد مفتوحة؛ أعد تحميل الطابور.")
    detail=_workbench_detail(db,item)
    recommendation=detail["recommendation"]
    snapshot={key:recommendation.get(key) for key in ("action","confidence","reason","supporting_evidence","contradictory_evidence","rule")}
    snapshot["version"]=detail["recommendation_version"]
    return snapshot

def _decision_recommendation(db,token,domain,review_id,action,payload):
    snapshot=_current_recommendation_snapshot(db,token,domain,review_id)
    if payload.recommendation_version and payload.recommendation_version!=snapshot["version"]:
        raise HTTPException(409,"تغيرت التوصية أو أدلتها منذ عرضها؛ أعد تحميل الحالة وراجع التوصية مجددًا.")
    has_recommendation=bool(snapshot.get("action"))
    if has_recommendation and not payload.recommendation_version:
        raise HTTPException(409,"أعد تحميل توصية النظام قبل حفظ القرار.")
    follows=has_recommendation and action==snapshot["action"]
    reason=(payload.recommendation_override_reason or "").strip()
    valid_override_reasons={"مصدر أحدث وأكثر موثوقية","السياق لا تدعمه التوصية","تحقق يدوي إضافي","تعارض في الأدلة","سبب آخر"}
    if has_recommendation and not follows and not reason:
        raise HTTPException(422,"أدخل سبب تجاوز توصية النظام قبل حفظ القرار.")
    if has_recommendation and not follows and reason not in valid_override_reasons:
        raise HTTPException(422,"اختر سببًا معتمدًا لتجاوز توصية النظام.")
    if follows:
        snapshot["disposition"]="FOLLOWED_RECOMMENDATION"
    elif has_recommendation:
        snapshot["disposition"]="OVERRIDDEN_RECOMMENDATION"
        snapshot["override_reason"]=reason
        snapshot["analyst_note"]=(payload.analyst_note or "").strip() or None
    else:
        snapshot["disposition"]="NO_RECOMMENDATION"
    return snapshot

def _review_model(domain):
    return {"duplicate":DuplicateCandidate,"location":LocationReview,"qualification":QualificationReview,
            "field_conflict":OpportunityConflict,"taxonomy_conflict":OpportunityConflict}.get(domain)

def _review_open_status(domain):
    return "PENDING" if domain in ("duplicate","location","qualification") else "OPEN"

def _review_closed_statuses(domain):
    return {"duplicate":{"MERGED","REJECTED","SUPERSEDED"},"location":{"ACCEPTED","REJECTED","SUPERSEDED"},
        "qualification":{"ACCEPTED","REJECTED","SUPERSEDED"},"field_conflict":{"RESOLVED_SOURCE","RESOLVED_KEEP","SUPERSEDED"},
        "taxonomy_conflict":{"RESOLVED_SOURCE","RESOLVED_KEEP","RESOLVED_INFERENCE","SUPERSEDED"}}.get(domain,set())

def _review_audit_entity(domain):
    return {"duplicate":"duplicate_candidate","location":"location_review","qualification":"qualification_review",
        "field_conflict":"opportunity_conflict","taxonomy_conflict":"opportunity_conflict"}[domain]

@app.post("/api/admin/review-workbench/{domain}/{review_id}/recommendation-shown")
def review_workbench_recommendation_shown(domain:str,review_id:int,version_token:str=Query(...,min_length=64,max_length=64),x_admin_token:str|None=Header(default=None)):
    identity=request_context.get().get("user")
    if identity is None: identity=admin_auth(x_admin_token)
    if domain not in {"duplicate","location","qualification","field_conflict","taxonomy_conflict"}: raise HTTPException(422,"نوع المراجعة غير مدعوم")
    with SessionLocal() as db:
        _require_review_version(db,domain,review_id,version_token)
        rows=review_queue(x_admin_token,domain,"ALL",1000)
        item=next((row for row in rows if int(row["id"])==int(review_id)),None)
        if not item: raise HTTPException(404,"المراجعة غير موجودة")
        detail=_workbench_detail(db,item)
        recommendation=detail["recommendation"]
        sources=[{"source_record_id":s.get("source_record_id"),"observed_at":s.get("observed_at"),"content_hash":s.get("content_hash")} for s in detail.get("sources",[])]
        snapshot={**recommendation,"version":detail["recommendation_version"],"version_token":version_token}
        evidence_references=recommendation.get("supporting_evidence") or sources or [{"review_domain":domain,
            "review_id":review_id,"evidence_status":detail.get("evidence_status"),"basis":"NO_SUPPORTED_RULE"}]
        db.add(AuditEvent(user_id=(identity or {}).get("id"),event_type="REVIEW_RECOMMENDATION_SHOWN",
            entity_type=_review_audit_entity(domain),entity_id=str(review_id),before_json=None,
            after_json={**snapshot,"evidence_references":evidence_references,
                "review_domain":domain},request_metadata={"actor":(identity or {}).get("display_name") or (identity or {}).get("role") or "configured_admin_token",
                "actor_role":(identity or {}).get("role") or "admin_token","decision_kind":"SYSTEM_RECOMMENDATION"},created_at=utcnow()))
        db.commit()
        return {"ok":True,"recommendation_version":detail["recommendation_version"]}

@app.post("/api/admin/review-workbench/{domain}/{review_id}/reopen/preview")
def review_workbench_reopen_preview(domain:str,review_id:int,version_token:str=Query(...,min_length=64,max_length=64),x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    if domain not in {"duplicate","location","qualification","field_conflict","taxonomy_conflict"}: raise HTTPException(422,"نوع المراجعة غير مدعوم")
    with SessionLocal() as db:
        _require_review_version(db,domain,review_id,version_token)
        model=_review_model(domain); row=db.scalar(select(model).where(model.id==review_id).with_for_update())
        if not row: raise HTTPException(404,"المراجعة غير موجودة")
        if row.status not in _review_closed_statuses(domain): raise HTTPException(409,"حالة هذه المراجعة لا تسمح بإعادة الفتح")
        entity_type=_review_audit_entity(domain)
        prior=db.scalars(select(AuditEvent).where(AuditEvent.entity_type==entity_type,AuditEvent.entity_id==str(review_id))
            .order_by(AuditEvent.created_at.desc())).first()
        last_decision=next((e for e in db.scalars(select(AuditEvent).where(AuditEvent.entity_type==entity_type,AuditEvent.entity_id==str(review_id)).order_by(AuditEvent.created_at.desc())).all()
            if (e.after_json or {}).get("decision")),None)
        decision_metadata_incomplete=not last_decision or not (last_decision.after_json or {}).get("decision") or not (last_decision.request_metadata or {}).get("actor") or not last_decision.created_at or not (last_decision.after_json or {}).get("reason")
        previous_evidence=((last_decision.after_json or {}).get("evidence") or {}) if last_decision else {}
        previous_sources=previous_evidence.get("source_snapshots") if isinstance(previous_evidence,dict) else None
        evidence_comparison_available=bool(previous_sources)
        current_evidence_changes=[]
        for previous_source in previous_sources or []:
            if not isinstance(previous_source,dict) or previous_source.get("source_record_id") is None:continue
            current_source=db.get(SourceOpportunity,int(previous_source["source_record_id"]))
            if current_source and previous_source.get("content_hash")!=current_source.content_hash:
                current_evidence_changes.append({"source_record_id":current_source.id,
                    "previous_content_hash":previous_source.get("content_hash"),"current_content_hash":current_source.content_hash,
                    "current_last_seen_at":dt(current_source.last_seen_at)})
        return {"review_id":review_id,"domain":domain,"current_status":row.status,
            "original_decision":(last_decision.after_json or {}).get("decision") if last_decision else None,
            "original_actor":(last_decision.request_metadata or {}).get("actor") if last_decision else None,
            "original_timestamp":dt(last_decision.created_at) if last_decision else None,
            "original_reason":(last_decision.after_json or {}).get("reason") if last_decision else None,
            "historical_decision_incomplete":decision_metadata_incomplete,
            "historical_notice":"قرار تاريخي — بعض بيانات التدقيق غير متوفرة" if decision_metadata_incomplete else None,
            "current_evidence_changes":current_evidence_changes,"evidence_change_comparison_available":evidence_comparison_available,
            "version_token":version_token,"allowed":role_has(identity.get("role"),"review_decide")}

@app.post("/api/admin/review-workbench/{domain}/{review_id}/reopen")
def review_workbench_reopen(domain:str,review_id:int,payload:ReviewReopenPayload,x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    if domain not in {"duplicate","location","qualification","field_conflict","taxonomy_conflict"}: raise HTTPException(422,"نوع المراجعة غير مدعوم")
    if not payload.reason.strip(): raise HTTPException(422,"سبب إعادة الفتح مطلوب")
    valid_reopen_reasons={"ظهور دليل جديد","تغير بيانات المصدر","إعادة تقييم القرار السابق","تعارض جديد","سبب آخر"}
    if payload.reason.strip() not in valid_reopen_reasons: raise HTTPException(422,"اختر سببًا معتمدًا لإعادة الفتح.")
    with SessionLocal() as db:
        model=_review_model(domain); row=db.scalar(select(model).where(model.id==review_id).with_for_update())
        if not row: raise HTTPException(404,"المراجعة غير موجودة")
        _require_review_version(db,domain,review_id,payload.version_token)
        if row.status not in _review_closed_statuses(domain): raise HTTPException(409,"حالة هذه المراجعة لا تسمح بإعادة الفتح")
        previous_status=row.status; entity_type=_review_audit_entity(domain)
        previous_resolution=next((event for event in db.scalars(select(AuditEvent).where(
            AuditEvent.entity_type==entity_type,AuditEvent.entity_id==str(review_id)).order_by(AuditEvent.created_at.desc())).all()
            if (event.after_json or {}).get("decision")),None)
        source_rows=[]
        if domain in ("field_conflict","taxonomy_conflict"):
            source_rows=[db.get(SourceOpportunity,row.source_record_id)] if row.source_record_id else []
        elif domain in ("location","qualification"):
            source_rows=[db.get(SourceOpportunity,row.source_record_id)] if row.source_record_id else []
        evidence_version={"version_token":payload.version_token,"sources":[{"id":source.id,"content_hash":source.content_hash,
            "last_seen_at":dt(source.last_seen_at)} for source in source_rows if source]}
        row.status=_review_open_status(domain); db.flush();reopen_at=utcnow()
        db.add(AuditEvent(user_id=identity.get("id"),event_type="REVIEW_REOPENED",entity_type=entity_type,
            entity_id=str(review_id),before_json={"status":previous_status,"previous_resolution_event_id":previous_resolution.id if previous_resolution else None},
            after_json={"review_id":review_id,"previous_status":previous_status,"new_status":row.status,
                "status":row.status,"reopen_reason":payload.reason.strip(),"note":(payload.note or "").strip() or None,
                "review_version":payload.version_token,"evidence_version":evidence_version,
                "previous_resolution_reference":previous_resolution.id if previous_resolution else None,
                "previous_resolution_event_id":previous_resolution.id if previous_resolution else None,
                "actor":identity.get("display_name") or identity.get("role") or "configured_admin_token",
                "actor_role":identity.get("role") or "admin_token","timestamp":dt(reopen_at)},
            request_metadata={"actor":identity.get("display_name") or identity.get("role") or "configured_admin_token",
                "actor_role":identity.get("role") or "admin_token","decision_kind":"HUMAN_REOPEN","review_audit_version":"2"},created_at=reopen_at))
        db.commit()
        return {"ok":True,"review_id":review_id,"previous_status":previous_status,"status":row.status}

def _batch_item_state(db,token,item,action,*,lock=False,require_recommendation_version=False):
    if item.domain!="field_conflict" or action!="keep":
        return None,"تُتاح الدفعات حاليًا لقرار الإبقاء على القيمة في تعارضات الحقول فقط."
    conflict=None
    if lock:
        conflict=db.scalar(select(OpportunityConflict).where(OpportunityConflict.id==item.review_id).with_for_update().execution_options(populate_existing=True))
        if conflict:
            db.scalar(select(Opportunity).where(Opportunity.id==conflict.opportunity_id).with_for_update().execution_options(populate_existing=True))
            if conflict.source_record_id:
                db.scalar(select(SourceOpportunity).where(SourceOpportunity.id==conflict.source_record_id).with_for_update().execution_options(populate_existing=True))
    rows=review_queue(token,item.domain,"OPEN",1000)
    queued=next((row for row in rows if int(row["id"])==item.review_id),None)
    if not queued:return None,"الحالة ليست مفتوحة."
    if queued.get("disposition")=="SOURCE_RECHECK_REQUIRED":return None,"الحالة تتطلب تحققًا من المصدر."
    detail=_workbench_detail(db,queued)
    current_recommendation_version=detail.get("recommendation_version")
    if require_recommendation_version and not item.recommendation_version:return None,"نسخة توصية النظام غير موجودة؛ أعد معاينة الدفعة."
    if item.recommendation_version and item.recommendation_version!=current_recommendation_version:return None,"تغيرت التوصية أو أدلتها منذ معاينة الدفعة."
    if action not in {entry["key"] for entry in detail["allowed_actions"]}:return None,"الإجراء غير مسموح لهذا الدور أو الحالة."
    conflict=conflict or db.get(OpportunityConflict,item.review_id)
    master=db.get(Opportunity,conflict.opportunity_id) if conflict else None
    record=db.get(SourceOpportunity,conflict.source_record_id) if conflict else None
    source=db.get(Source,record.source_id) if record else None
    if not conflict or not master or not record or master.merged_into_id is not None:return None,"سلسلة الدليل أو الفرصة غير صالحة."
    _require_review_version(db,item.domain,item.review_id,item.version_token)
    standardized=record.standardized_data_json if isinstance(record.standardized_data_json,dict) else {}
    field_data=((standardized.get("fields") or {}).get(conflict.field_name) or {})
    canonical_sources=[]
    for p in db.scalars(select(FieldProvenance).where(FieldProvenance.opportunity_id==master.id,
            FieldProvenance.field_name==conflict.field_name).order_by(FieldProvenance.captured_at.desc()).limit(20)).all():
        authority=db.get(Source,p.source_id)
        canonical_sources.append({"source_id":p.source_id,"priority":authority.priority if authority else None,"value":p.selected_value})
    signature_data={"domain":item.domain,"review_type":conflict.conflict_type,"field":conflict.field_name,"action":action,
        "canonical_value":getattr(master,conflict.field_name,None),"selected_value":conflict.selected_value,
        "conflicting_value":conflict.conflicting_value,"evidence_pattern":{"mapping_status":field_data.get("mapping_status"),
        "mapping_rule":field_data.get("rule"),"source_priority":source.priority if source else None,
        "canonical_sources":sorted(canonical_sources,key=lambda row:(row["priority"] or 0,str(row["value"])))},
        "source_authority_condition":{"source_id":source.id if source else None,"source_priority":source.priority if source else None,
            "canonical_sources":sorted(canonical_sources,key=lambda row:(row["priority"] or 0,row["source_id"],str(row["value"])) )},
        "recommended_result":{"action":detail["recommendation"].get("action"),"confidence":detail["recommendation"].get("confidence"),
            "rule":detail["recommendation"].get("rule")},"business_data_impact":"STATUS_ONLY"}
    encoded=json.dumps(signature_data,ensure_ascii=False,sort_keys=True,separators=(",",":"),default=str)
    signature=hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    return {"item":item,"queued":queued,"conflict":conflict,"master":master,"record":record,
        "signature":signature,"signature_data":signature_data,"detail":detail,
        "recommendation_version":current_recommendation_version},None

@app.post("/api/admin/review-workbench/batch/preview")
def review_workbench_batch_preview(payload:ReviewBatchPayload,x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    if not payload.reason.strip():raise HTTPException(422,"سبب الإجراء الجماعي مطلوب.")
    if payload.action=="merge":raise HTTPException(422,"لا يمكن تنفيذ دمج الفرص ضمن الدفعات.")
    with SessionLocal() as db:
        eligible=[];excluded=[]
        seen=set()
        for item in payload.items:
            key=(item.domain,item.review_id)
            if key in seen:excluded.append({"domain":item.domain,"review_id":item.review_id,"reason":"تكرار العنصر المحدد."});continue
            seen.add(key)
            state,error=_batch_item_state(db,x_admin_token,item,payload.action)
            if error:excluded.append({"domain":item.domain,"review_id":item.review_id,"reason":error})
            else:eligible.append(state)
        signatures={row["signature"] for row in eligible}
        override_required=any(row["detail"].get("recommendation",{}).get("action") not in (None,payload.action) for row in eligible)
        valid_override_reasons={"مصدر أحدث وأكثر موثوقية","السياق لا تدعمه التوصية","تحقق يدوي إضافي","تعارض في الأدلة","سبب آخر"}
        override_reason_valid=not override_required or payload.override_reason in valid_override_reasons
        if len(eligible)<2: return {"eligible":False,"signature":None,"signature_count":len(signatures),
            "items":[{"domain":row["item"].domain,"review_id":row["item"].review_id} for row in eligible],"excluded":excluded,
            "action":payload.action,"reason":payload.reason,"batch_operation_id":payload.batch_operation_id,"impact":"لا تغيير في بيانات الفرص؛ تحديث حالة المراجعة وسجل تدقيق مستقل لكل حالة.","actor_role":identity.get("role")}
        same=len(signatures)==1
        return {"eligible":same and override_reason_valid,"signature":next(iter(signatures)) if same else None,"signature_count":len(signatures),
            "items":[{"domain":row["item"].domain,"review_id":row["item"].review_id,"version_token":row["item"].version_token,
                "recommendation_version":row["recommendation_version"]} for row in eligible],
            "excluded":excluded,"action":payload.action,"reason":payload.reason,"batch_operation_id":payload.batch_operation_id,
            "override_required":override_required,"override_reason_valid":override_reason_valid,
            "recommendation_snapshots":[{"review_id":row["item"].review_id,**row["detail"].get("recommendation",{}),"version":row["recommendation_version"]} for row in eligible],
            "eligibility_reason":None if override_reason_valid else "يلزم اختيار سبب معتمد لتجاوز توصية النظام.",
            "impact":"لا تغيير في بيانات الفرص؛ تحديث حالة المراجعة وسجل تدقيق مستقل لكل حالة.","duplicate_merge_enabled":False,
            "actor_role":identity.get("role")}

@app.post("/api/admin/review-workbench/batch/commit")
def review_workbench_batch_commit(payload:ReviewBatchPayload,x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    if not payload.reason.strip():raise HTTPException(422,"سبب الإجراء الجماعي مطلوب.")
    if not payload.confirm:raise HTTPException(422,"تأكيد تنفيذ الدفعة مطلوب.")
    if payload.action!="keep":raise HTTPException(422,"الإجراء الدفعي المسموح حاليًا هو الإبقاء على القيمة فقط.")
    if any(item.domain=="duplicate" for item in payload.items):raise HTTPException(422,"دمج الفرص مرفوض ضمن الدفعات.")
    if len({(item.domain,item.review_id) for item in payload.items})!=len(payload.items):raise HTTPException(422,"لا يجوز تكرار المراجعة ضمن الدفعة.")
    with SessionLocal() as db:
        if db.bind.dialect.name=="postgresql":
            lock_key=int.from_bytes(hashlib.sha256(payload.batch_operation_id.encode("utf-8")).digest()[:8],"big") & 0x7fffffffffffffff
            db.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"),{"lock_key":lock_key})
        prior=db.scalar(select(AuditEvent).where(AuditEvent.event_type=="REVIEW_BATCH_DECISION",
            AuditEvent.entity_type=="review_batch",AuditEvent.entity_id==payload.batch_operation_id).with_for_update())
        if prior:raise HTTPException(409,"معرّف عملية الدفعة استُخدم من قبل.")
        states=[]
        for item in sorted(payload.items,key=lambda value:(value.domain,value.review_id)):
            state,error=_batch_item_state(db,x_admin_token,item,payload.action,lock=True,require_recommendation_version=True)
            if error:raise HTTPException(409,f"تعذر تنفيذ الدفعة بالكامل: المراجعة {item.review_id}: {error}")
            states.append(state)
        signatures={row["signature"] for row in states}
        if len(states)<2 or len(signatures)!=1:raise HTTPException(409,"توقيع الحالات غير متطابق؛ أُلغيت الدفعة بالكامل.")
        current_signature=next(iter(signatures))
        if not payload.batch_signature or payload.batch_signature!=current_signature:raise HTTPException(409,"توقيع الدفعة تغير منذ المعاينة؛ أعد معاينتها.")
        override_required=any(row["detail"].get("recommendation",{}).get("action") not in (None,payload.action) for row in states)
        valid_override_reasons={"مصدر أحدث وأكثر موثوقية","السياق لا تدعمه التوصية","تحقق يدوي إضافي","تعارض في الأدلة","سبب آخر"}
        if override_required and payload.override_reason not in valid_override_reasons:raise HTTPException(422,"اختر سببًا معتمدًا لتجاوز توصية النظام.")
        operation_id=payload.batch_operation_id
        for state in states:
            conflict=state["conflict"]
            recommendation=state["detail"].get("recommendation") or {}
            recommendation={key:recommendation.get(key) for key in ("action","confidence","reason","supporting_evidence","contradictory_evidence","rule")}
            recommendation["version"]=state["detail"].get("recommendation_version")
            if recommendation.get("action")=="keep":recommendation["disposition"]="FOLLOWED_RECOMMENDATION"
            elif recommendation.get("action"):
                recommendation["disposition"]="OVERRIDDEN_RECOMMENDATION";recommendation["override_reason"]=payload.override_reason
            else:recommendation["disposition"]="NO_RECOMMENDATION"
            before={"status":conflict.status,"master_id":conflict.opportunity_id,"field":conflict.field_name,
                "value":getattr(state["master"],conflict.field_name,None)}
            conflict.status="RESOLVED_KEEP";db.flush()
            _review_audit(db,decision="FIELD_KEEP",entity_type="opportunity_conflict",entity_id=conflict.id,
                note=payload.reason.strip(),before=before,after={"status":conflict.status,"master_id":conflict.opportunity_id,
                "field":conflict.field_name,"value":getattr(state["master"],conflict.field_name)},
                evidence={"source_id":conflict.source_id,"source_record_id":state["record"].id,
                    "batch_operation_id":operation_id,"deterministic_signature":state["signature"],
                    "recommendation":recommendation},identity=identity)
        db.add(AuditEvent(user_id=identity.get("id"),event_type="REVIEW_BATCH_DECISION",entity_type="review_batch",
            entity_id=operation_id,before_json=None,after_json={"batch_operation_id":operation_id,"action":payload.action,
                "deterministic_signature":current_signature,"batch_signature":payload.batch_signature,"eligible":True,
                "review_ids":[s["item"].review_id for s in states],"override_reason":payload.override_reason,
                "recommendation_versions":[s["recommendation_version"] for s in states],
                "individual_audit_count":len(states)},request_metadata={"actor":identity.get("display_name") or identity.get("role"),
                "actor_role":identity.get("role"),"decision_kind":"HUMAN_BATCH"},created_at=utcnow()))
        db.commit()
        return {"ok":True,"batch_operation_id":operation_id,"policy":"ATOMIC_ALL_OR_NONE",
            "resolved_review_ids":[s["item"].review_id for s in states],"individual_audit_count":len(states)}

@app.get("/api/admin/review-workbench/{domain}/{review_id}")
def review_workbench_detail(domain:str,review_id:int,include_raw:bool=False,x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    if domain not in {"duplicate","location","qualification","field_conflict","taxonomy_conflict"}:raise HTTPException(422,"نوع المراجعة غير مدعوم")
    with SessionLocal() as db:
        rows=review_queue(x_admin_token,domain,"ALL",1000)
        item=next((row for row in rows if int(row["id"])==review_id),None)
        if not item:raise HTTPException(404,"المراجعة غير موجودة في الطابور")
        return _workbench_detail(db,item,include_raw=include_raw)

@app.post("/api/admin/review-workbench/{domain}/{review_id}/preview")
def review_workbench_preview(domain:str,review_id:int,action:str=Query(...),version_token:str=Query(...,min_length=64,max_length=64),x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    with SessionLocal() as db:
        _require_review_version(db,domain,review_id,version_token)
        rows=review_queue(x_admin_token,domain,"OPEN",1000)
        item=next((row for row in rows if int(row["id"])==review_id),None)
        if not item:raise HTTPException(409,"الحالة لم تعد مفتوحة")
        detail=_workbench_detail(db,item)
        allowed={entry["key"] for entry in detail["allowed_actions"]}
        if action not in allowed:raise HTTPException(422,"الإجراء غير مسموح لهذا النوع أو الدور")
        impacts=[]
        if action in ("keep","use_source"):
            impacts.append({"entity":"canonical_value","before":detail.get("comparison",{}).get("current_value"),"after":detail.get("evidence",{}).get("conflicting") if action=="use_source" else detail.get("comparison",{}).get("current_value")})
        elif action=="merge":
            masters=detail.get("masters",[]);survivor=masters[0] if masters else {};merged=masters[1] if len(masters)>1 else {}
            impacts.append({"entity":"merge","surviving_master":{"id":survivor.get("id"),"title":survivor.get("title")},
                "merged_master":{"id":merged.get("id"),"title":merged.get("title")},
                "source_records_to_relink":[{"source":row.get("source"),"source_record_id":row.get("source_record_id"),"from_master":row.get("master_id")} for row in detail.get("sources",[]) if row.get("master_id")==merged.get("id")],
                "canonical_values":{"survivor":{key:survivor.get(key) for key in ("owner","publisher","sector","activity","location","investment_value","currency","duration")},
                    "merged":{key:merged.get(key) for key in ("owner","publisher","sector","activity","location","investment_value","currency","duration")}},
                "note":"سيُسجل مسار الدمج مع حفظ روابط المصادر والتدقيق وإمكانية التراجع."})
        else: impacts.append({"entity":"review_status","before":"OPEN","after":"RESOLVED"})
        return {"review_id":review_id,"domain":domain,"action":action,"impacts":impacts,"audit_event":"will be created",
            "version_token":version_token,"actor_role":identity.get("role")}

@app.get("/api/admin/review-workbench/pilot")
def review_workbench_pilot(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    cohort=_load_human_review_pilot_cohort()
    phase_counts=_validate_human_review_pilot_cohort(cohort)
    try:
        cohort_hash=hashlib.sha256(PILOT_COHORT_PATH.read_bytes()).hexdigest()
    except OSError as exc:
        raise HTTPException(503,"تعذر بصم عينة التجربة المجمدة.") from exc
    current=review_queue(x_admin_token,"all","ALL",1000,disposition="ALL")
    by_key={f"{item.get('domain')}:{item.get('id')}":item for item in current}
    with SessionLocal() as db:
        events=[event.payload for event in db.scalars(select(SystemEvent).where(
            SystemEvent.event_type=="HUMAN_REVIEW_PILOT_EVENT").order_by(SystemEvent.created_at.asc(),SystemEvent.id.asc())).all()
            if isinstance(event.payload,dict) and event.payload.get("pilot_id")==cohort["pilot_id"]]
        start_event=next((event for event in events if event.get("event_kind")=="PILOT_STARTED"),None)
        start_baseline=(start_event or {}).get("baseline")
        natural_jobs_after_start=[]
        if start_baseline:
            jobs=db.execute(select(SyncJob,Source.source_key).join(Source,Source.id==SyncJob.source_id)
                .where(SyncJob.id>start_baseline.get("sync_jobs_max_id",0)).order_by(SyncJob.id.asc())).all()
            natural_jobs_after_start=[{"job_id":job.id,"source":source_key,"status":job.status,
                "scan_complete":bool(job.pagination_complete) if job.pagination_complete is not None else "UNKNOWN","job_state":job.job_state,
                "master_delta":"UNKNOWN","source_delta":"UNKNOWN",
                "observation_delta":"UNKNOWN","review_delta":"UNKNOWN"} for job,source_key in jobs]
    started=any(event.get("event_kind")=="PILOT_STARTED" for event in events)
    phase_a_reviewed=any(event.get("event_kind")=="PHASE_A_REVIEWED" for event in events)
    active_phase="B" if phase_a_reviewed else "A"
    outcomes=[event for event in events if event.get("event_kind") in ("CASE_OUTCOME","CASE_REOPENED")]
    completed_keys=sorted({event.get("review_id_key") for event in outcomes
        if event.get("event_kind")=="CASE_OUTCOME" and event.get("review_id_key")})
    completed_by_phase={phase:{event.get("review_id_key") for event in outcomes
        if event.get("event_kind")=="CASE_OUTCOME" and event.get("phase")==phase and event.get("review_id_key")}
        for phase in ("A","B")}
    source_recheck_count=sum(1 for frozen in cohort["cases"] if frozen.get("source_recheck_excluded") is True
        or (by_key.get(frozen.get("review_id_key")) or {}).get("disposition")=="SOURCE_RECHECK_REQUIRED")
    cases=[]
    active_sequence=0
    for frozen in cohort["cases"]:
        if frozen["phase"]!=active_phase:
            continue
        active_sequence+=1
        live=by_key.get(frozen["review_id_key"])
        cases.append({**frozen,"phase_sequence":active_sequence,"available":live is not None,"current":live})
    sample_size=len(cohort["cases"]);current_phase_count=phase_counts[active_phase]
    current_phase_completed_count=len(completed_by_phase[active_phase])
    case_references=[{"review_id":item["review_id"],"review_id_key":item["review_id_key"],
        "type":item["type"],"phase":item["phase"],"phase_sequence":item["phase_sequence"],
        "pilot_sequence":item["pilot_sequence"]} for item in cases]
    return {"pilot_id":cohort["pilot_id"],"metrics_purpose":cohort["metrics_purpose"],
        "pilot_sample_size":sample_size,"phase_a_count":phase_counts["A"],"phase_b_count":phase_counts["B"],
        "current_phase":active_phase,"completed_count":len(completed_keys),"remaining_count":max(0,sample_size-len(completed_keys)),
        "current_phase_count":current_phase_count,"current_phase_completed_count":current_phase_completed_count,
        "current_phase_remaining_count":max(0,current_phase_count-current_phase_completed_count),
        "pilot_duplicate_cases":sum(1 for item in cohort["cases"] if item["type"]=="duplicate"),
        "source_recheck_count":source_recheck_count,"frozen_cohort_version":f"sha256:{cohort_hash}",
        "frozen_cohort_hash":cohort_hash,"case_references":case_references,
        "phase_counts":phase_counts,"started":started,"phase_a_reviewed":phase_a_reviewed,
        "active_phase":active_phase,"cases":cases,"events":events,
        "start_baseline":start_baseline,"natural_jobs_after_start":natural_jobs_after_start,
        "outcomes":outcomes,"completed_case_keys":sorted({event.get("review_id_key") for event in outcomes
            if event.get("event_kind") in ("CASE_OUTCOME","CASE_REOPENED") and event.get("review_id_key")})}

@app.post("/api/admin/review-workbench/pilot/events")
def review_workbench_pilot_event(payload:HumanReviewPilotEventPayload,x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    cohort=_load_human_review_pilot_cohort()
    if payload.pilot_id!=cohort["pilot_id"]:raise HTTPException(404,"التجربة غير موجودة.")
    with SessionLocal() as db:
        prior=[event.payload for event in db.scalars(select(SystemEvent).where(
            SystemEvent.event_type=="HUMAN_REVIEW_PILOT_EVENT").order_by(SystemEvent.created_at.asc(),SystemEvent.id.asc())).all()
            if isinstance(event.payload,dict) and event.payload.get("pilot_id")==cohort["pilot_id"]]
        if payload.event_kind=="PILOT_STARTED":
            if not any(event.get("event_kind")=="PILOT_STARTED" for event in prior):
                queue=review_queue(x_admin_token,"all","ALL",1000,disposition="ALL")
                open_rows=[item for item in queue if item.get("status")=="OPEN"]
                actionable=[item for item in open_rows if item.get("disposition")!="SOURCE_RECHECK_REQUIRED"]
                jobs=db.execute(select(SyncJob,Source.source_key).join(Source,Source.id==SyncJob.source_id).order_by(SyncJob.id.asc())).all()
                active_jobs=[job for job,source_key in jobs if str(job.job_state).upper() in {"QUEUED","RUNNING","RETRYING"}]
                latest_invest_saudi=next((job.id for job,source_key in reversed(jobs) if source_key=="invest-saudi"),None)
                master_ids={master_id for item in open_rows for master_id in (item.get("master_ids") or [])}
                master_sources={}
                if master_ids:
                    for master_id,source_name in db.execute(select(SourceOpportunity.master_opportunity_id,Source.source_name_ar)
                        .join(Source,Source.id==SourceOpportunity.source_id)
                        .where(SourceOpportunity.master_opportunity_id.in_(master_ids)).distinct()).all():
                        master_sources.setdefault(master_id,set()).add(source_name or "UNKNOWN")
                subtype_counts={};source_counts={}
                for item in open_rows:
                    subtype=item.get("field") or item.get("reason_key") or "UNSPECIFIED"
                    subtype_counts[subtype]=subtype_counts.get(subtype,0)+1
                    names={item.get("source")} if item.get("source") else set()
                    if not names:
                        names=set().union(*(master_sources.get(master_id,set()) for master_id in (item.get("master_ids") or [])))
                    if not names:names={"UNKNOWN_SOURCE"}
                    for name in names:source_counts[name]=source_counts.get(name,0)+1
                start_baseline={"captured_at":dt(utcnow()),"open_reviews_total":len(open_rows),
                    "human_review_required":len(actionable),"source_recheck_required":len(open_rows)-len(actionable),
                    "open_by_priority":{priority:sum(item.get("priority")==priority for item in open_rows) for priority in ("P1","P2","P3","P4")},
                    "open_by_type":{kind:sum(item.get("domain")==kind for item in open_rows) for kind in sorted({item.get("domain") for item in open_rows})},
                    "open_by_subtype":subtype_counts,"open_by_source":source_counts,
                    "sync_jobs_total":len(jobs),"sync_jobs_max_id":max((job.id for job,source_key in jobs),default=0),
                    "active_sync_jobs":len(active_jobs),"latest_invest_saudi_job_id":latest_invest_saudi}
                db.add(SystemEvent(event_type="HUMAN_REVIEW_PILOT_EVENT",payload={"pilot_id":cohort["pilot_id"],
                    "event_kind":"PILOT_STARTED","started_at":dt(utcnow()),"metrics_purpose":"WORKFLOW_CALIBRATION_ONLY",
                    "baseline":start_baseline},created_at=utcnow()))
                db.commit()
            return {"ok":True,"active_phase":"B" if any(event.get("event_kind")=="PHASE_A_REVIEWED" for event in prior) else "A"}
        if not any(event.get("event_kind")=="PILOT_STARTED" for event in prior):
            raise HTTPException(409,"ابدأ التجربة قبل تسجيل نتائجها.")
        phase_a_reviewed=any(event.get("event_kind")=="PHASE_A_REVIEWED" for event in prior)
        if payload.event_kind=="PHASE_A_REVIEWED":
            completed={event.get("review_id_key") for event in prior if event.get("event_kind")=="CASE_OUTCOME" and event.get("phase")=="A"}
            expected={case["review_id_key"] for case in cohort["cases"] if case.get("phase")=="A"}
            if completed!=expected:raise HTTPException(409,"أكمل نتائج حالات المرحلة أ العشرين قبل اعتماد مراجعتها.")
            if not payload.reason or len(payload.reason.strip())<8:raise HTTPException(422,"سجّل خلاصة مراجعة المرحلة أ قبل الانتقال إلى المرحلة ب.")
            if not phase_a_reviewed:
                db.add(SystemEvent(event_type="HUMAN_REVIEW_PILOT_EVENT",payload={"pilot_id":cohort["pilot_id"],
                    "event_kind":"PHASE_A_REVIEWED","metrics_purpose":"WORKFLOW_CALIBRATION_ONLY",
                    "summary":payload.reason.strip()},created_at=utcnow()))
                db.commit()
            return {"ok":True,"active_phase":"B"}
        if not payload.review_id_key or not payload.phase or not payload.outcome:
            raise HTTPException(422,"بيانات حالة التجربة غير مكتملة.")
        frozen=next((case for case in cohort["cases"] if case["review_id_key"]==payload.review_id_key),None)
        if not frozen or frozen.get("phase")!=payload.phase:raise HTTPException(409,"الحالة ليست جزءًا من هذه المرحلة المجمدة.")
        if payload.phase=="B" and not phase_a_reviewed:raise HTTPException(409,"تبدأ المرحلة ب بعد مراجعة نتائج المرحلة أ.")
        existing=[event for event in prior if event.get("event_kind")=="CASE_OUTCOME" and event.get("review_id_key")==payload.review_id_key]
        if payload.event_kind=="CASE_OUTCOME" and existing:raise HTTPException(409,"نتيجة هذه الحالة مسجلة بالفعل.")
        domain,raw_id=payload.review_id_key.split(":",1)
        if domain not in {"duplicate","location","qualification","field_conflict","taxonomy_conflict"} or not raw_id.isdigit():
            raise HTTPException(422,"معرّف المراجعة غير صالح.")
        review_model=_review_model(domain); review=db.get(review_model,int(raw_id))
        if not review:raise HTTPException(404,"المراجعة غير متاحة.")
        entity_type=_review_audit_entity(domain); started_event=next((event for event in prior if event.get("event_kind")=="PILOT_STARTED"),None)
        started_at=started_event.get("created_at") if started_event else None
        if payload.event_kind=="CASE_REOPENED":
            latest_reopen=db.scalar(select(AuditEvent).where(AuditEvent.event_type=="REVIEW_REOPENED",
                AuditEvent.entity_type==entity_type,AuditEvent.entity_id==raw_id).order_by(AuditEvent.created_at.desc()))
            if review.status!=_review_open_status(domain) or not latest_reopen or (started_at and dt(latest_reopen.created_at)<started_at):
                raise HTTPException(409,"لا يوجد حدث إعادة فتح حديث مرتبط بهذه الحالة.")
            if payload.outcome!="REOPENED_AFTER_DECISION":raise HTTPException(422,"نوع نتيجة إعادة الفتح غير صحيح.")
        elif payload.event_kind=="CASE_REOPENED":
            pass
        elif payload.outcome=="RESOLVED":
            decisions=db.scalars(select(AuditEvent).where(AuditEvent.entity_type==entity_type,AuditEvent.entity_id==raw_id)
                .order_by(AuditEvent.created_at.desc())).all()
            human_decision=next((event for event in decisions if (event.after_json or {}).get("decision")
                and (event.request_metadata or {}).get("decision_kind")=="HUMAN"),None)
            if review.status not in _review_closed_statuses(domain) or not human_decision or (started_at and dt(human_decision.created_at)<started_at):
                raise HTTPException(409,"يجب أن يسبق تسجيل الحسم قرار بشري مدقق داخل التجربة.")
        elif payload.outcome in {"KEPT_OPEN","SOURCE_RECHECK_REQUIRED"}:
            if review.status!=_review_open_status(domain):raise HTTPException(409,"هذه الحالة لم تعد مفتوحة.")
            if payload.outcome=="SOURCE_RECHECK_REQUIRED":
                if not payload.reason or len(payload.reason.strip())<8:raise HTTPException(422,"سبب الإحالة إلى تحقق المصدر مطلوب.")
                db.add(AuditEvent(user_id=identity.get("id"),event_type="REVIEW_SOURCE_RECHECK_REQUESTED",
                    entity_type=entity_type,entity_id=raw_id,before_json={"status":review.status},
                    after_json={"review_type":{"duplicate":"DUPLICATE_CANDIDATE","location":"LOCATION_REVIEW",
                        "qualification":"QUALIFICATION_REVIEW","field_conflict":"OPPORTUNITY_CONFLICT",
                        "taxonomy_conflict":"OPPORTUNITY_CONFLICT"}[domain],"review_id":int(raw_id),"classification":"SOURCE_RECHECK_REQUIRED",
                        "disposition":"SOURCE_RECHECK_REQUIRED","reason":payload.reason.strip(),"decision":"SOURCE_RECHECK_REQUIRED"},
                    request_metadata={"actor":identity.get("display_name") or identity.get("role") or "configured_admin_token",
                        "actor_role":identity.get("role") or "admin_token","decision_kind":"HUMAN","metrics_purpose":"WORKFLOW_CALIBRATION_ONLY"},
                    created_at=utcnow()))
        else:raise HTTPException(422,"نتيجة التجربة غير مدعومة.")
        feedback=payload.feedback or {}
        allowed_feedback={"evidence_sufficiency":{"YES","PARTIAL","NO"},"decision_clarity":{"YES","NO"},
            "recommendation_helpfulness":{"YES","PARTIAL","NO","NONE"},"actions_appropriate":{"YES","NO"}}
        if payload.event_kind=="CASE_OUTCOME":
            if set(feedback)!=(set(allowed_feedback)|{"missing_evidence_note"}):raise HTTPException(422,"أكمل أسئلة ملاحظات التجربة الأربعة.")
            if any(feedback.get(key) not in options for key,options in allowed_feedback.items()):raise HTTPException(422,"إجابات التغذية الراجعة غير صالحة.")
        metrics=payload.metrics or {}; allowed_metrics={"review_opened_at","first_evidence_interaction_at","decision_preview_opened_at",
            "decision_submitted_at","handling_time_seconds","time_to_first_evidence_seconds","time_from_preview_to_submit_seconds",
            "recommendation_available","recommendation_confidence","recommendation_followed","recommendation_overridden","override_reason",
            "evidence_panel_expanded","observation_history_opened","raw_data_opened","source_cards_viewed_count","reopen_used",
            "source_link_opened","decision_preview_used"}
        if set(metrics)-allowed_metrics:raise HTTPException(422,"حقول القياس تتجاوز نطاق معايرة سير العمل.")
        db.add(SystemEvent(event_type="HUMAN_REVIEW_PILOT_EVENT",payload={"pilot_id":cohort["pilot_id"],
            "event_kind":payload.event_kind,"review_id_key":payload.review_id_key,"phase":payload.phase,
            "outcome":payload.outcome,"feedback":feedback,"metrics":metrics,"metrics_purpose":"WORKFLOW_CALIBRATION_ONLY"},created_at=utcnow()))
        db.commit()
        return {"ok":True,"outcome":payload.outcome,"recorded":True}

@app.get("/api/admin/review-workbench/metrics")
def review_workbench_metrics(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    decisions={"FIELD_KEEP","FIELD_USE_SOURCE","SECTOR_INFERENCE_ACCEPTED","DUPLICATE_MERGED","DUPLICATE_REJECTED","DUPLICATE_UNDONE","LOCATION_ACCEPTED","LOCATION_REJECTED","QUALIFICATION_ACCEPTED","QUALIFICATION_REJECTED"}
    with SessionLocal() as db:
        events=db.scalars(select(AuditEvent).where(AuditEvent.event_type.like("REVIEW_%"))
            .order_by(AuditEvent.created_at.desc()).limit(5000)).all()
        decision_events=[event for event in events if (event.after_json or {}).get("decision") in decisions
            and (event.request_metadata or {}).get("actor")!="SYSTEM"]
        by_day={};handling=[];accepted=0;overrides=0;recommendations=0
        for event in decision_events:
            key=(event.created_at.date().isoformat() if event.created_at else "unknown")
            by_day[key]=by_day.get(key,0)+1
            entity=(event.after_json or {}).get("evidence") or {}
            recommendation=entity.get("recommendation") if isinstance(entity,dict) else None
            if recommendation:
                recommendations+=1
                if recommendation.get("action")==((event.after_json or {}).get("decision")): accepted+=1
                else: overrides+=1
            entity_id=event.entity_id
            model={"opportunity_conflict":OpportunityConflict,"duplicate_candidate":DuplicateCandidate,"location_review":LocationReview,"qualification_review":QualificationReview}.get(event.entity_type)
            row=db.get(model,int(entity_id)) if model and entity_id and str(entity_id).isdigit() else None
            created=(getattr(row,"detected_at",None) or getattr(row,"created_at",None)) if row else None
            if created and event.created_at:
                handling.append(max(0,(event.created_at-created).total_seconds()))
        sorted_handling=sorted(handling)
        median=(sorted_handling[len(sorted_handling)//2] if len(sorted_handling)%2 else sum(sorted_handling[len(sorted_handling)//2-1:len(sorted_handling)//2+1])/2) if sorted_handling else None
        open_items=review_queue(x_admin_token,"all","OPEN",1000,exclude_source_recheck=True)
        backlog={level:sum(item.get("priority")==level for item in open_items) for level in ("P1","P2","P3","P4")}
        reopen_count=db.scalar(select(func.count(SystemEvent.id)).where(SystemEvent.event_type=="REVIEW_REOPENED")) or 0
        cutoff=(datetime.now(timezone.utc)-timedelta(days=30)).date().isoformat()
        return {"resolved_last_30_days":sum(count for day,count in by_day.items() if day>=cutoff),
            "resolved_by_day":by_day,"average_handling_seconds":sum(handling)/len(handling) if handling else None,
            "median_handling_seconds":median,"recommendation_acceptance_rate":accepted/recommendations if recommendations else None,
            "recommendation_override_rate":overrides/recommendations if recommendations else None,
            "reopened_reviews":reopen_count,"backlog_by_priority":backlog,"purpose":"مؤشرات تشغيلية لتحسين سير العمل فقط"}

@app.post("/api/admin/location-reviews/{review_id}/{action}")
def resolve_location_review(review_id:int,action:str,payload:ReviewDecisionPayload,x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    if action not in ("accept","reject"):raise HTTPException(400,"الإجراء غير مدعوم")
    with SessionLocal() as db:
        review=db.scalar(select(LocationReview).where(LocationReview.id==review_id).with_for_update())
        if not review:raise HTTPException(404,"طلب مراجعة الموقع غير موجود")
        if review.status!="PENDING":raise HTTPException(409,"حالة المراجعة تغيرت؛ أعد تحميل القائمة")
        _require_actionable_review(x_admin_token,"location",review_id)
        _require_review_version(db,"location",review_id,payload.version_token)
        recommendation_snapshot=_decision_recommendation(db,x_admin_token,"location",review_id,action,payload)
        source=db.get(Source,review.source_id);row=db.get(SourceOpportunity,review.source_record_id) if review.source_record_id else None
        if not source or not row:raise HTTPException(409,"سجل المصدر المرتبط بالمراجعة غير متاح")
        before={"status":review.status,"master_id":row.master_opportunity_id,"location":row.raw_location}
        evidence={"source_id":review.source_id,"source_record_id":row.id,"external_id":review.external_id,
                  "source_url":row.source_url,"evidence":review.evidence,"reason":review.reason,
                  "observations":db.scalar(select(func.count(SourceObservation.id)).where(SourceObservation.source_opportunity_id==row.id)) or 0,
                  "recommendation":recommendation_snapshot}
        if action=="accept":
            from .adapters import RawOpportunity
            raw_json=row.raw_data_json or {};raw_json_original=dict(raw_json);source_content_hash=row.content_hash;confidence=max(.85,review.confidence_score)
            raw=RawOpportunity(external_id=row.source_opportunity_id,title=row.source_title,url=row.source_url,owner=row.source_owner,location=row.raw_location,activity=(raw_json.get("normalized_taxonomy") or {}).get("sector") or review.sector,description=raw_json.get("description") or review.description,reference=row.source_reference_number,raw={**raw_json,"location_confidence_score":confidence,"location_detection_method":"ADMIN_LOCATION_REVIEW","location_evidence":review.evidence+" | Approved by reviewer","qualified_location":True},location_source_filtered=True)
            from .service import _safe_record
            counts={"raw_count":0,"ahsa_count":0,"new_count":0,"duplicate_count":0,"update_count":0,"rejected_count":0}
            _safe_record(db,source,raw,counts)
            # The review decision changes canonical qualification only. Restore the exact
            # source payload identity after projection; the derived review evidence stays
            # in standardized fields and the atomic audit event, never in raw provenance.
            row.raw_data_json=raw_json_original;row.content_hash=source_content_hash
        review.status="ACCEPTED" if action=="accept" else "REJECTED"
        db.flush()
        _review_audit(db,decision="LOCATION_ACCEPTED" if action=="accept" else "LOCATION_REJECTED",
            entity_type="location_review",entity_id=review.id,note=payload.note.strip(),before=before,
            after={"status":review.status,"master_id":row.master_opportunity_id},evidence=evidence,identity=identity)
        db.commit();return {"ok":True,"status":review.status}

@app.get("/api/admin/duplicates/merged")
def merged_duplicates(x_admin_token:str|None=Header(default=None)):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        rows=db.scalars(select(DuplicateCandidate).where(DuplicateCandidate.status=="MERGED")).all()
        return [{"id":d.id,"left_title":db.get(Opportunity,d.left_opportunity_id).title_ar,"right_title":db.get(Opportunity,d.right_opportunity_id).title_ar} for d in rows]

@app.get("/api/admin/conflicts")
def conflicts(x_admin_token:str|None=Header(default=None),conflict_type:str|None=None):
    admin_auth(x_admin_token)
    with SessionLocal() as db:
        query=select(OpportunityConflict).where(OpportunityConflict.status=="OPEN")
        if conflict_type=="FIELD_VALUE_CONFLICT": query=query.where(OpportunityConflict.conflict_type.in_(("FIELD_VALUE_CONFLICT","STANDARDIZATION_REVIEW")))
        elif conflict_type: query=query.where(OpportunityConflict.conflict_type==conflict_type)
        rows=db.scalars(query.order_by(OpportunityConflict.detected_at.desc()).limit(200)).all()
        return [{"id":c.id,"opportunity_id":c.opportunity_id,"title":db.get(Opportunity,c.opportunity_id).title_ar,"field":c.field_name,"conflict_type":c.conflict_type,"selected":c.selected_value,"conflicting":c.conflicting_value,"source":db.get(Source,c.source_id).source_name_ar,"date":dt(c.detected_at)} for c in rows]

@app.post("/api/admin/conflicts/{conflict_id}/{action}")
def resolve_conflict(conflict_id:int,action:str,payload:ReviewDecisionPayload,x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    if action not in ("keep","use_source","accept_inference"): raise HTTPException(400,"الإجراء غير مدعوم")
    with SessionLocal() as db:
        conflict=db.scalar(select(OpportunityConflict).where(OpportunityConflict.id==conflict_id).with_for_update())
        if not conflict: raise HTTPException(404,"التعارض غير موجود")
        if conflict.status!="OPEN":raise HTTPException(409,"حالة المراجعة تغيرت؛ أعد تحميل القائمة")
        review_domain="taxonomy_conflict" if conflict.conflict_type=="TAXONOMY_CONFLICT" else "field_conflict"
        _require_actionable_review(x_admin_token,review_domain,conflict_id)
        _require_review_version(db,review_domain,conflict_id,payload.version_token)
        recommendation_snapshot=_decision_recommendation(db,x_admin_token,review_domain,conflict_id,action,payload)
        if conflict.conflict_type=="STANDARDIZATION_REVIEW" and action=="use_source":
            raise HTTPException(409,"لا يمكن اعتماد قيمة المصدر حتى تُوثق وحدتها أو دلالتها")
        if conflict.conflict_type=="TAXONOMY_CONFLICT" and conflict.field_name=="sector" and action=="use_source" and not _valid_canonical_sector(conflict.conflicting_value):
            raise HTTPException(422,"قيمة القطاع الواردة ليست ضمن القطاعات المعيارية المعتمدة")
        master=db.get(Opportunity,conflict.opportunity_id)
        source_record=db.get(SourceOpportunity,conflict.source_record_id)
        if not master or not source_record or master.merged_into_id is not None:raise HTTPException(409,"المراجعة لا تشير إلى فرصة حالية ومصدر صالح")
        source=db.get(Source,source_record.source_id)
        if action=="use_source" and not rcu_conflict_source_value_is_promotable(source,source_record,conflict.field_name,conflict.conflicting_value):
            raise HTTPException(409,"دليل الحالة أو الموعد من مصدر RCU ما زال يتطلب مراجعة؛ لم تُغيّر القيمة الموحدة أو حالة المراجعة.")
        if action=="accept_inference":
            result=_accept_inference_review(db,conflict,master,payload,identity)
            db.commit();return result
        previous=getattr(master,conflict.field_name,None)
        if not hasattr(master,conflict.field_name):raise HTTPException(409,"حقل التعارض غير صالح")
        evidence={"source_id":conflict.source_id,"source_record_id":source_record.id,"source_url":source_record.source_url,
                  "selected_value":conflict.selected_value,"conflicting_value":conflict.conflicting_value,
                  "observation_count":db.scalar(select(func.count(SourceObservation.id)).where(SourceObservation.source_opportunity_id==source_record.id)) or 0,
                  "recommendation":recommendation_snapshot}
        if action=="use_source" and master:
            setattr(master,conflict.field_name,conflict.conflicting_value)
            db.add(ChangeHistory(opportunity_id=master.id,changed_field=conflict.field_name,previous_value=str(previous or ""),new_value=conflict.conflicting_value,source_id=conflict.source_id,detected_at=datetime.now(timezone.utc)))
            master.updated_at=datetime.now(timezone.utc);master.last_updated_at=master.updated_at
        if master and source_record:
            db.add(FieldProvenance(opportunity_id=master.id,field_name=conflict.field_name,selected_value=str(getattr(master,conflict.field_name)),source_id=conflict.source_id,source_record_id=source_record.id,captured_at=datetime.now(timezone.utc),confidence=.9))
        conflict.status="RESOLVED_SOURCE" if action=="use_source" else "RESOLVED_KEEP"
        db.flush()
        _review_audit(db,decision="FIELD_USE_SOURCE" if action=="use_source" else "FIELD_KEEP",
            entity_type="opportunity_conflict",entity_id=conflict.id,note=payload.note.strip(),
            before={"status":"OPEN","master_id":master.id,"field":conflict.field_name,"value":previous},
            after={"status":conflict.status,"master_id":master.id,"field":conflict.field_name,"value":getattr(master,conflict.field_name)},
            evidence=evidence,identity=identity)
        reevaluate_open_conflicts(db,master_id=master.id,field_names={conflict.field_name})
        db.commit();return {"ok":True,"status":conflict.status}

@app.post("/api/admin/duplicates/{candidate_id}/{action}")
def duplicate_action(candidate_id:int,action:str,payload:ReviewDecisionPayload,x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    if action not in ("merge","reject","undo"): raise HTTPException(400,"الإجراء غير مدعوم")
    with SessionLocal() as db:
        row=db.scalar(select(DuplicateCandidate).where(DuplicateCandidate.id==candidate_id).with_for_update())
        if not row: raise HTTPException(404,"حالة التكرار غير موجودة")
        expected="MERGED" if action=="undo" else "PENDING"
        if row.status!=expected:raise HTTPException(409,"حالة المراجعة تغيرت؛ أعد تحميل القائمة")
        if action in ("merge","reject"):_require_actionable_review(x_admin_token,"duplicate",candidate_id)
        _require_review_version(db,"duplicate",candidate_id,payload.version_token)
        recommendation_snapshot=_decision_recommendation(db,x_admin_token,"duplicate",candidate_id,action,payload) if action!="undo" else {"action":None,"confidence":"NONE","disposition":"NO_RECOMMENDATION"}
        left=db.get(Opportunity,row.left_opportunity_id);right=db.get(Opportunity,row.right_opportunity_id)
        before={"status":row.status,"left_master_id":row.left_opportunity_id,"right_master_id":row.right_opportunity_id,
                "left_merged_into_id":left.merged_into_id if left else None,"right_merged_into_id":right.merged_into_id if right else None}
        evidence={"explanation":row.explanation_json or {},"confidence_score":row.confidence_score,
                  "recommendation":recommendation_snapshot}
        try:
            if action=="undo":undo_candidate(db,row)
            elif action=="merge":merge_candidate(db,row,performed_by=identity.get("display_name") or identity.get("role") or "configured_admin_token")
            else:row.status="REJECTED"
        except ValueError as error: raise HTTPException(409,str(error)) from error
        db.flush()
        _review_audit(db,decision={"merge":"DUPLICATE_MERGED","reject":"DUPLICATE_REJECTED","undo":"DUPLICATE_UNDONE"}[action],
            entity_type="duplicate_candidate",entity_id=row.id,note=payload.note.strip(),before=before,
            after={"status":row.status,"left_merged_into_id":left.merged_into_id if left else None,
                   "right_merged_into_id":right.merged_into_id if right else None},evidence=evidence,identity=identity)
        db.commit(); return {"ok":True,"status":row.status}

@app.post("/api/admin/qualification-reviews/{review_id}/{action}")
def resolve_qualification_review(review_id:int,action:str,payload:ReviewDecisionPayload,x_admin_token:str|None=Header(default=None)):
    identity=review_write_auth(x_admin_token)
    if action not in ("accept","reject"):raise HTTPException(400,"الإجراء غير مدعوم")
    with SessionLocal() as db:
        review=db.scalar(select(QualificationReview).where(QualificationReview.id==review_id).with_for_update())
        if not review:raise HTTPException(404,"مراجعة التأهيل غير موجودة")
        if review.status!="PENDING":raise HTTPException(409,"حالة المراجعة تغيرت؛ أعد تحميل القائمة")
        _require_actionable_review(x_admin_token,"qualification",review_id)
        _require_review_version(db,"qualification",review_id,payload.version_token)
        recommendation_snapshot=_decision_recommendation(db,x_admin_token,"qualification",review_id,action,payload)
        record=db.get(SourceOpportunity,review.source_record_id) if review.source_record_id else None
        if not record:raise HTTPException(409,"سجل المصدر المرتبط بالمراجعة غير متاح")
        before={"status":review.status,"master_id":record.master_opportunity_id}
        evidence={"source_id":review.source_id,"source_record_id":record.id,"external_id":review.external_id,
                  "source_url":review.source_url,"reason":review.reason,
                  "observation_count":db.scalar(select(func.count(SourceObservation.id)).where(SourceObservation.source_opportunity_id==record.id)) or 0,
                  "recommendation":recommendation_snapshot}
        review.status="ACCEPTED" if action=="accept" else "REJECTED";db.flush()
        _review_audit(db,decision="QUALIFICATION_ACCEPTED" if action=="accept" else "QUALIFICATION_REJECTED",
            entity_type="qualification_review",entity_id=review.id,note=payload.note.strip(),before=before,
            after={"status":review.status,"master_id":record.master_opportunity_id},evidence=evidence,identity=identity)
        db.commit();return {"ok":True,"status":review.status}

@app.get("/api/export.csv")
def export_csv(q:str="",sector:str="",sector_values:str="",activity:str="",sub_activity:str="",status:str="",source:str="",owner:str="",location:str="",opportunity_type:str="",investment_model:str="",asset_facility_type:str="",subsector:str="",lifecycle:str="",kind:str="",booklet:str="",price_class:str="",country_id:str="",region_id:str="",governorate_id:str="",city_id:str="",geographic_scope:str="",period:str="all",created_after:str="",created_before:str="",deadline_after:str="",deadline_before:str="",deadline_status:str="",map_ids:str="",relisted:str=""):
    require_staff_session()
    if relisted not in ("", "1"): raise HTTPException(422,"قيمة مرشح سبق طرحها غير صالحة")
    headers=["اسم الفرصة","الجهة المالكة","القطاع","النشاط","النشاط الفرعي","القطاع الفرعي","نوع الفرصة","المدينة","الحي / الموقع","المواقع التفصيلية","مرحلة المشروع","نموذج الاستثمار","نوع الأصل أو الموقع","المساحة (م²)","القيمة الاستثمارية","العملة","مدة العقد","تاريخ النشر","آخر موعد للتقديم","الحالة","الرقم المرجعي الرسمي","معرّفات المصدر التقنية","المصدر الرئيسي","عدد المصادر","المصادر","رابط الفرصة","سعر الكراسة (ريال)","الدولة","المنطقة","المحافظة","المدينة / الموقع","الحي","حالة الموقع الجغرافي"]
    # Technical source ids are internal: only admin and analyst can reach this export (require_staff_session above), so the column is always included here (decided here, not in the lazy generator).
    internal=requester_sees_internal_detail()
    technical_column=headers.index("معرّفات المصدر التقنية")
    if not internal: headers=headers[:technical_column]+headers[technical_column+1:]
    def public_row(values):
        return values if internal else values[:technical_column]+values[technical_column+1:]
    def generate():
        with SessionLocal() as db:
            dead_ids=dead_record_ids(db)
            conditions=_opportunity_filter_conditions(db,q=q,sector=sector,activity=activity,sub_activity=sub_activity,status=status,source=source,owner=owner,location=location,opportunity_type=opportunity_type,investment_model=investment_model,asset_facility_type=asset_facility_type,subsector=subsector,lifecycle=lifecycle,kind=kind,booklet=booklet,price_class=price_class,country_id=country_id,region_id=region_id,governorate_id=governorate_id,city_id=city_id,geographic_scope=geographic_scope,relisted=relisted,status_scope_all=bool(status) and status in ADMIN_ONLY_GROUPS)
            if deadline_status: conditions.extend(_deadline_status_conditions(db,deadline_status))
            if sector_values: conditions.append(_sector_values_filter_condition(db,sector_values))
            if map_ids:
                try: selected_map_ids=sorted({int(value) for value in map_ids.split(",") if value.strip()})
                except ValueError: raise HTTPException(422,"معرّفات الخريطة غير صالحة")
                if not selected_map_ids: raise HTTPException(422,"معرّفات الخريطة غير صالحة")
                conditions.append(Opportunity.id.in_(selected_map_ids))
            period_start=_period_start(period)
            if period_start: conditions.append(Opportunity.first_seen_at>=period_start)
            if created_after:
                try: conditions.append(Opportunity.first_seen_at>=datetime.fromisoformat(created_after).replace(tzinfo=timezone.utc))
                except ValueError: raise HTTPException(422,"تاريخ البداية غير صالح")
            if created_before:
                try: conditions.append(Opportunity.first_seen_at<datetime.fromisoformat(created_before).replace(tzinfo=timezone.utc)+timedelta(days=1))
                except ValueError: raise HTTPException(422,"تاريخ النهاية غير صالح")
            conditions.extend(_deadline_range_conditions(deadline_after, deadline_before))
            export_rows=db.execute(select(Opportunity.id,Opportunity.geography_reference_unit_id).where(*conditions)).all()
            export_ids=[row.id for row in export_rows]
            pending=_pending_location_reviews_by_master(db,export_ids)
            source_locations=_source_location_values_by_master(db,export_ids)
            reference_units,reference_datasets=_export_geographic_reference_cache(
                db,[row.geography_reference_unit_id for row in export_rows])
            query=select(Opportunity).where(*conditions).options(
                selectinload(Opportunity.source_records).selectinload(SourceOpportunity.source),
                selectinload(Opportunity.source_records).selectinload(SourceOpportunity.opportunity_locations),
                selectinload(Opportunity.asset_facility_type_assignments).selectinload(OpportunityAssetFacilityType.asset_type),
            ).order_by(Opportunity.id).execution_options(yield_per=500)
            rows=db.scalars(query)
            stored_sectors=_authority_sector_by_master(db)
            prices_all=_price_by_master(db)
            first=io.StringIO();csv.writer(first).writerow(headers);yield "\ufeff"+first.getvalue()
            for o in rows:
                o._export_authority_sector=canonical_value("sector",stored_sectors.get(o.id) or o.sector)
                o._export_booklet_price=_public_price_for(prices_all.get(o.id))
                details=source_fact_summary(o);geo=_opportunity_geography(
                    db,o,pending,source_locations,reference_units,reference_datasets)
                safe_city=export_city(o,geo)
                safe_location=o.location_description if geo.get("confirmed") else None
                source_link=resolve_preferred_source_link(o.source_records,dead_ids)
                source_external_ids=" | ".join(r.source_opportunity_id if ":" in r.source_opportunity_id else f"{r.source.source_key}:{r.source_opportunity_id}" for r in o.source_records)
                values=[o.title_ar,canonical_value("owner",o.opportunity_owner),export_sector(o),canonical_value("activity",o.activity),export_sub_activity(o,canonical_value),export_subsector(o,canonical_value),canonical_value("opportunity_type",o.opportunity_type),safe_city,safe_location,details["locations"],details["stages"],canonical_value("investment_model",o.investment_model),asset_facility_type_display(o),o.land_area_sqm,o.investment_value,o.currency if o.investment_value is not None else None,display_duration(o)["duration_text"],o.publication_date,o.submission_deadline,canonical_value("status",o.status),o.reference_number,source_external_ids,canonical_value("publication_platform",o.primary_publication_platform),len(o.source_records),export_sources(o,dead_ids),export_link_text(source_link) or "",export_booklet_price(o._export_booklet_price),geo.get("country"),geo.get("region"),geo.get("governorate"),geo.get("display_location"),geo.get("district"),geo.get("status_ar")]
                chunk=io.StringIO();csv.writer(chunk).writerow([spreadsheet_safe(v) for v in public_row(values)]);yield chunk.getvalue()
    return StreamingResponse(generate(),media_type="text/csv; charset=utf-8",headers={"Content-Disposition":"attachment; filename=al-ahsa-opportunities.csv"})

@app.get("/api/executive")
def executive_summary_api(request:Request,sector:str="",owner:str="",kind:str=""):
    """Executive summary for the filters (any signed-in role). Numbers come from app/executive_summary.py."""
    identity=user_for_session(request.cookies.get(SESSION_COOKIE))
    if not identity: raise HTTPException(401,"Authentication required")
    from zoneinfo import ZoneInfo
    from .dashboard_workbook import gather
    from .executive_summary import summarize, ALL
    from .status_lifecycle import local_today
    riyadh=ZoneInfo("Asia/Riyadh")
    today=local_today()
    with SessionLocal() as db:
        rows=gather(db,today=today)
        last_sync=latest_successful_sync(db)
        type_split=_visitor_type_split(db)
    summary=summarize(rows,sector=sector or ALL,owner=owner or ALL,kind=kind or ALL)
    options={"sector":[ALL]+sorted({r["authority"] for r in rows if r["authority"]}),
             "owner":[ALL]+sorted({r["owner"] for r in rows if r["owner"]}),
             "kind":[ALL]+sorted({r["kind"] for r in rows if r["kind"]})}
    return {**summary,"types":type_split,"options":options,"as_of":today.isoformat(),
            "last_update":last_sync.isoformat() if last_sync else None,
            "last_update_display":last_sync.astimezone(riyadh).strftime("%Y/%m/%d %H:%M") if last_sync else "غير متوفر"}

@app.get("/api/admin/unknown-status-masters")
def unknown_status_masters(request:Request):
    """Admin-only review list ("تحتاج مراجعة"): current Masters whose status is UNKNOWN. They are not available."""
    identity=user_for_session(request.cookies.get(SESSION_COOKIE))
    if not identity: raise HTTPException(401,"Authentication required")
    if not role_has(identity.get("role"),"system_health"): raise HTTPException(403,"Insufficient permissions")
    with SessionLocal() as db:
        rows=db.scalars(select(Opportunity).where(Opportunity.merged_into_id.is_(None),review_condition()).order_by(Opportunity.id)).all()
        items=[{"id":r.id,"title":r.title_ar or "","status":r.status,"deadline":r.submission_deadline} for r in rows]
    return {"label":"تحتاج مراجعة","total":len(items),"items":items}

@app.get("/api/export/executive.pdf")
def export_executive_pdf(request:Request):
    """Interactive investment-dashboard PDF (one click from the staff overview). Admin or analyst only: anonymous 401, other roles 403.
    One render at a time; the last PDF is served from the cache while the data is unchanged."""
    require_staff_session()
    from .executive_pdf import (REQUEST_BUDGET_SECONDS, GATHER_TIMEOUT_SECONDS, ChromeUnavailable, DataTimeout, RenderBusy,
        RenderTimeout, document_for_database, produce, run_bounded)
    started=time.monotonic()
    def build():
        with SessionLocal() as db: return document_for_database(db)
    try:
        document,as_of,_last,key=run_bounded(build,timeout=GATHER_TIMEOUT_SECONDS)
    except DataTimeout as error:
        raise HTTPException(503,f"{error}. حاول بعد لحظات أو استخدم عرض الطباعة.")
    try:
        pdf,filename,hit=produce(document,key=key,as_of=as_of,deadline=started+REQUEST_BUDGET_SECONDS)
    except RenderBusy as error:
        raise HTTPException(429,str(error),headers={"Retry-After":"10"})
    except RenderTimeout as error:
        raise HTTPException(503,f"{error}. استخدم عرض الطباعة وحفظه كملف PDF.")
    except ChromeUnavailable as error:
        raise HTTPException(503,f"{error}. استخدم عرض الطباعة وحفظه كملف PDF.")
    return Response(content=pdf,media_type="application/pdf",
        headers={"Content-Disposition":f'attachment; filename="{filename}"',"Cache-Control":"no-store","X-PDF-Cache":"hit" if hit else "miss"})

@app.get("/api/export/executive-print.html")
def export_executive_print(request:Request):
    """Print view for servers without Chrome: open it and use the browser's Save as PDF. Admin or analyst only."""
    require_staff_session()
    from .executive_pdf import document_for_database
    with SessionLocal() as db:
        document,_as_of,_last,_key=document_for_database(db)
    return Response(content=document,media_type="text/html; charset=utf-8",headers={"Cache-Control":"no-store"})

@app.get("/api/export/data-appendix.xlsx")
@app.get("/api/export/dashboard.xlsx")
def export_data_appendix(request:Request):
    """Excel data appendix (ملحق البيانات). The old dashboard path stays as an alias. Admin or analyst only; anonymous gets 401."""
    require_staff_session()
    from zoneinfo import ZoneInfo
    from .data_appendix import build as build_appendix
    riyadh=ZoneInfo("Asia/Riyadh")
    with SessionLocal() as db:
        last_sync=latest_successful_sync(db)
        content=build_appendix(db)
    return Response(content=content,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition":"attachment; filename=ahda-data-appendix.xlsx","Cache-Control":"no-store"})

@app.get("/api/export.xlsx")
def export_xlsx(q:str="",sector:str="",sector_values:str="",activity:str="",sub_activity:str="",status:str="",source:str="",owner:str="",location:str="",opportunity_type:str="",investment_model:str="",asset_facility_type:str="",subsector:str="",lifecycle:str="",kind:str="",booklet:str="",price_class:str="",country_id:str="",region_id:str="",governorate_id:str="",city_id:str="",geographic_scope:str="",period:str="all",created_after:str="",created_before:str="",deadline_after:str="",deadline_before:str="",deadline_status:str="",map_ids:str="",relisted:str=""):
    require_staff_session()
    if relisted not in ("", "1"): raise HTTPException(422,"قيمة مرشح سبق طرحها غير صالحة")
    try:
        acquire_export_slot()
    except ExportCapacityBusy:
        raise HTTPException(429,"يوجد تصدير XLSX قيد المعالجة؛ أعد المحاولة بعد قليل.",headers={"Retry-After":"30"})

    slot_held=True
    export_directory=None
    output_fd=None
    response_created=False
    internal_export=requester_sees_internal_detail()
    try:
        with SessionLocal() as db:
            if db.get_bind().dialect.name == "postgresql":
                db.connection(execution_options={"isolation_level":"REPEATABLE READ"})
                db.execute(text("SET TRANSACTION READ ONLY"))
            dead_ids=dead_record_ids(db)
            conditions=_opportunity_filter_conditions(db,q=q,sector=sector,activity=activity,sub_activity=sub_activity,status=status,source=source,owner=owner,location=location,opportunity_type=opportunity_type,investment_model=investment_model,asset_facility_type=asset_facility_type,subsector=subsector,lifecycle=lifecycle,kind=kind,booklet=booklet,price_class=price_class,country_id=country_id,region_id=region_id,governorate_id=governorate_id,city_id=city_id,geographic_scope=geographic_scope,relisted=relisted,status_scope_all=bool(status) and status in ADMIN_ONLY_GROUPS)
            if deadline_status: conditions.extend(_deadline_status_conditions(db,deadline_status))
            if sector_values: conditions.append(_sector_values_filter_condition(db,sector_values))
            if map_ids:
                try: selected_map_ids=sorted({int(value) for value in map_ids.split(",") if value.strip()})
                except ValueError: raise HTTPException(422,"معرّفات الخريطة غير صالحة")
                if not selected_map_ids: raise HTTPException(422,"معرّفات الخريطة غير صالحة")
                conditions.append(Opportunity.id.in_(selected_map_ids))
            period_start=_period_start(period)
            if period_start: conditions.append(Opportunity.first_seen_at>=period_start)
            if created_after:
                try: conditions.append(Opportunity.first_seen_at>=datetime.fromisoformat(created_after).replace(tzinfo=timezone.utc))
                except ValueError: raise HTTPException(422,"تاريخ البداية غير صالح")
            if created_before:
                try: conditions.append(Opportunity.first_seen_at<datetime.fromisoformat(created_before).replace(tzinfo=timezone.utc)+timedelta(days=1))
                except ValueError: raise HTTPException(422,"تاريخ النهاية غير صالح")
            conditions.extend(_deadline_range_conditions(deadline_after, deadline_before))

            opportunity_count=int(db.scalar(select(func.count(Opportunity.id)).where(*conditions)) or 0)
            estimated_bytes=min(MAX_XLSX_EXPORT_BYTES,
                                max(MIN_FREE_DISK_BYTES,opportunity_count*16*1024))
            export_directory=create_export_directory(estimated_bytes)
            output_path=export_directory/"opportunities.xlsx"
            output_fd=os.open(output_path,os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600)
            generated_at=export_timestamp()
            applied=[("عبارة البحث",q),("الفترة",period if period not in {"", "all"} else ""),("نطاق الحالة", {"active":"نشطة","historical":"تاريخية"}.get(lifecycle,"")),("حالة الموعد", {"without_reliable_deadline":"بدون موعد محدد"}.get(deadline_status,"")),("القطاع",sector),("القطاعات المجمعة","، ".join(_sector_values_display_labels(db,sector_values)) if sector_values else ""),("النشاط",activity),("النشاط الفرعي",sub_activity),("القطاع الفرعي",subsector),("الحالة",status),("المصدر",source),("الجهة المالكة",owner),("الموقع",location),("نوع الفرصة",opportunity_type),("نموذج الاستثمار",investment_model),("نوع الأصل أو الموقع",asset_facility_type),("الموعد من",deadline_after),("الموعد حتى",deadline_before)]
            applied_text="؛ ".join(f"{label}: {value}" for label,value in applied if value)
            query=select(Opportunity).where(*conditions).options(
                selectinload(Opportunity.source_records).selectinload(SourceOpportunity.source),
                selectinload(Opportunity.source_records).selectinload(SourceOpportunity.opportunity_locations),
                selectinload(Opportunity.asset_facility_type_assignments).selectinload(OpportunityAssetFacilityType.asset_type),
            ).order_by(Opportunity.id).execution_options(yield_per=500)

            def export_rows():
                rows=db.scalars(query)
                for batch in rows.partitions(500):
                    row_ids=[row.id for row in batch]
                    pending=_pending_location_reviews_by_master(db,row_ids)
                    source_locations=_source_location_values_by_master(db,row_ids)
                    reference_units,reference_datasets=_export_geographic_reference_cache(
                        db,[row.geography_reference_unit_id for row in batch])
                    stored_sectors=_authority_sector_by_master(db,row_ids)
                    prices=_price_by_master(db,row_ids)
                    for row in batch:
                        row._export_authority_sector=canonical_value("sector",stored_sectors.get(row.id) or row.sector)
                        row._export_booklet_price=_public_price_for(prices.get(row.id))
                        row._xlsx_export_geography=_opportunity_geography(
                            db,row,pending,source_locations,reference_units,reference_datasets)
                        yield row

            with os.fdopen(output_fd,"w+b") as output_file:
                output_fd=None
                build_opportunities_workbook_write_only(
                    LimitedFileWriter(output_file),export_rows(),opportunity_count,
                    source_fact_summary,spreadsheet_safe,generated_at,canonicalize=canonical_value,
                    geography_for=lambda opportunity:getattr(opportunity,"_xlsx_export_geography",{}),
                    applied_filters_text=applied_text,scratch_directory=export_directory,
                    include_source_ids=internal_export,not_found_ids=dead_ids)

        filename=f"فرص_الأحساء_{generated_at.date().isoformat()}.xlsx"
        disposition=f"attachment; filename=al-ahsa-opportunities-{generated_at.date().isoformat()}.xlsx; filename*=UTF-8''{quote(filename)}"
        response=TemporaryExportFileResponse(
            output_path,export_directory,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition":disposition})
        response_created=True
        # The file is fully built; free the single export slot before the response is streamed.
        slot_held=False
        release_export_slot()
        return response
    except ExportFileTooLarge:
        raise HTTPException(507,"تعذر إنشاء ملف التصدير ضمن حد التخزين المؤقت المسموح.")
    except ExportStorageUnavailable:
        raise HTTPException(507,"مساحة التصدير المؤقت غير متاحة أو غير كافية.")
    except OSError:
        raise HTTPException(507,"تعذر كتابة ملف التصدير المؤقت.")
    finally:
        if not response_created:
            if output_fd is not None:
                try: os.close(output_fd)
                except OSError: pass
            if export_directory is not None:
                remove_export_directory(export_directory)
        if slot_held:
            release_export_slot()

@app.get("/api/filters")
def filters():
    with SessionLocal() as db:
        sectors,sector_counts,sector_ids=_canonical_option_data(db,AUTHORITY_SECTOR,"sector")
        owners,owner_counts,owner_ids=_canonical_option_data(db,OWNER_ENTITY,"owner")
        status_public=status_filter.option_counts(db,admin=False,available_condition=_available())
        status_admin=status_filter.option_counts(db,admin=True,available_condition=_available())
        status_counts={row["label"]:row["count"] for row in status_admin}
        statuses=[row["label"] for row in status_admin]
        status_ids={label:label for label in statuses}
        locations,location_counts,location_ids,location_hierarchy=_location_option_data(db)
        types,type_counts,type_ids=_canonical_option_data(db,Opportunity.opportunity_type,"opportunity_type")
        activities,activity_counts,activity_ids=_canonical_option_data(db,Opportunity.activity,"activity")
        sub_activities,sub_activity_counts,sub_activity_ids=_canonical_option_data(db,Opportunity.sub_activity,"sub_activity")
        investment_models,investment_model_counts,investment_model_ids=_canonical_option_data(db,Opportunity.investment_model,"investment_model")
        asset_facility_types,asset_facility_type_counts,asset_facility_type_ids=_asset_facility_type_options(db)
        subsectors,subsector_counts,subsector_ids=_canonical_option_data(db,Opportunity.subsector,"subsector")
        relisted_count=db.scalar(select(func.count(func.distinct(OpportunityRelisting.new_master_id)))
            .join(Opportunity,Opportunity.id==OpportunityRelisting.new_master_id)
            .where(Opportunity.merged_into_id.is_(None),_available())) or 0
        kind_counts={kind:int(db.scalar(select(func.count(Opportunity.id)).where(Opportunity.merged_into_id.is_(None),_available(),kind_condition(kind,Opportunity,SourceOpportunity,Source))) or 0) for kind in KINDS}
        price_counts=_price_option_counts(db)
        booklet_counts={}
        for _key,_level in BOOKLET_FILTERS.items():
            booklet_counts[_key]=int(db.scalar(select(func.count(Opportunity.id)).where(Opportunity.merged_into_id.is_(None),_available(),Opportunity.id.in_(_published_booklet_opportunities(_level)))) or 0)
        historical_count=db.scalar(select(func.count(Opportunity.id)).where(Opportunity.merged_into_id.is_(None),Opportunity.status.in_(HISTORICAL_STATUSES))) or 0
        archive_counts={view:int(db.scalar(select(func.count(Opportunity.id)).where(Opportunity.merged_into_id.is_(None),(_available() if view=="current" else archive_condition(view)))) or 0) for view in ("current","recent","archive")}
        displayed_ids=select(Opportunity.id).where(Opportunity.merged_into_id.is_(None),_available())
        source_counts={key:(db.scalar(select(func.count(func.distinct(SourceOpportunity.master_opportunity_id))).join(Source,Source.id==SourceOpportunity.source_id).where(Source.source_key==key,SourceOpportunity.master_opportunity_id.is_not(None),SourceOpportunity.master_opportunity_id.in_(displayed_ids))) or 0) for key,_ in db.execute(select(Source.source_key,Source.source_name_ar).order_by(Source.priority)).all()}
        sources=[{"key":key,"name":name} for key,name in db.execute(select(Source.source_key,Source.source_name_ar).order_by(Source.priority)).all() if source_counts.get(key,0)>0]
        source_counts={key:count for key,count in source_counts.items() if count>0}
        return {
            "sectors":sectors,"statuses":statuses,"status_options":{"public":status_public,"admin":status_admin},"relisted_count":relisted_count,"historical_count":historical_count,"archive_counts":archive_counts,"owners":owners,"sources":sources,"locations":locations,"location_hierarchy":location_hierarchy,"types":types,"activities":activities,"sub_activities":sub_activities,"investment_models":investment_models,"asset_facility_types":asset_facility_types,"subsectors":subsectors,
            "option_counts":{"kinds":kind_counts,"booklets":booklet_counts,"prices":price_counts,"sectors":sector_counts,"statuses":status_counts,"owners":owner_counts,"sources":source_counts,"locations":location_counts,"types":type_counts,"activities":activity_counts,"sub_activities":sub_activity_counts,"investment_models":investment_model_counts,"asset_facility_types":asset_facility_type_counts,"subsectors":subsector_counts},
            "option_ids":{
                "sectors":sector_ids,
                "statuses":status_ids,
                "owners":owner_ids,
                "locations":location_ids,
                "types":type_ids,
                "activities":activity_ids,
                "sub_activities":sub_activity_ids,
                "investment_models":investment_model_ids,
                "asset_facility_types":asset_facility_type_ids,
                "subsectors":subsector_ids,
                "sources":{source["name"]:source["key"] for source in sources},
            },
        }

def dt(value): return value.isoformat() if value else None
def asset_facility_type_display(opportunity):
    labels={assignment.asset_type.label_ar for assignment in getattr(opportunity,"asset_facility_type_assignments",[]) if assignment.asset_type and assignment.asset_type.active}
    return " | ".join(sorted(labels,key=comparison_key)) if labels else ASSET_FACILITY_TYPE_MISSING_LABEL

def source_fact_summary(o):
    locations=set();stages=set();models=set();scopes=set()
    for record in o.source_records:
        raw=record.raw_data_json or {}
        locations.update(str(x) for x in (raw.get("opportunity_locations") or []) if x)
        stages.add(str(raw.get("project_stage"))) if raw.get("project_stage") else None
        derived_model=((getattr(record, "standardized_data_json", None) or {}).get("fields") or {}).get("investment_model") or {}
        model_label=derived_model.get("canonical_label") if derived_model.get("mapping_status") == "MAPPED" else None
        models.add(canonical_value("investment_model", model_label)) if model_label else None
        scopes.add(str(raw.get("location_scope"))) if raw.get("location_scope") else None
        locations.update(place.location_name for place in record.opportunity_locations)
    return {"locations":" | ".join(sorted(locations)),"stages":" | ".join(sorted(stages)),
        "investment_models":" | ".join(sorted(models)),"location_scopes":" | ".join(sorted(scopes))}
def _probe_summary(job):
    """Plain-Arabic summary of the last probe of a probe-only source (its job metrics). None when there is no probe."""
    metrics=job.metrics_json if job is not None and isinstance(job.metrics_json,dict) else {}
    if "probe_status" not in metrics: return None
    if metrics.get("probe_status")=="NEEDS_SETUP": return "لم يُحدَّد رابط الدخول لهذا المصدر بعد، ولم يُجرَ أي اختبار."
    pages=metrics.get("pages") or []
    if not pages: return "لم يُجرَ اختبار للصفحات بعد."
    page=pages[0]
    if "error" in page: return "تعذّر الوصول إلى الصفحة الرسمية أثناء الاختبار (خطأ اتصال)."
    robots={"ALLOWED":"ملف التعليمات يسمح بالقراءة","DISALLOWED":"ملف التعليمات يمنع القراءة لهذه الصفحة",
            "NO_ROBOTS_FILE":"لا يوجد ملف تعليمات للزحف"}.get(page.get("robots_status"),"")
    code=page.get("http_status")
    reached="الصفحة ردّت بنجاح" if code==200 else f"الصفحة ردّت برمز {code}"
    return f"آخر اختبار: {reached}. {robots}. عدد الروابط في الصفحة: {page.get('links',0)}."

def source_json(s,count,last_job=None,multi_source_matches=0,freshness=None):
    freshness=freshness or {}
    expected=(s.last_attempted_sync+timedelta(minutes=max(15,s.polling_frequency_minutes or 60))) if s.last_attempted_sync else None
    return {"id":s.id,"key":s.source_key,"name":s.source_name_ar,"publication_platform":s.source_name_ar,"source_operator":s.organization_name,"url":s.opportunities_url,"source_type":s.source_type,"priority":s.priority,"enabled":s.enabled,"sync_supported":s.source_key in ADAPTERS,"interval":s.polling_frequency_minutes,"status":s.sync_status,"technical_health":s.technical_health,"coverage_status":s.coverage_status,"coverage_notes":s.coverage_notes,"last_probe":_probe_summary(last_job),"method":s.extraction_method,"last_attempt":dt(s.last_attempted_sync),"last_success":dt(s.last_successful_sync),"freshness_status":freshness.get("status","UNKNOWN"),"freshness_age_minutes":freshness.get("age_minutes"),"freshness_basis":freshness.get("freshness_basis"),"freshness_reason":freshness.get("reason"),"operational_type":freshness.get("operational_type"),"warning_threshold_minutes":freshness.get("warning_threshold_minutes"),"fail_threshold_minutes":freshness.get("fail_threshold_minutes"),"last_complete_scan":freshness.get("last_complete_scan"),"last_scope_verification":freshness.get("last_scope_verification"),"last_failure":freshness.get("last_failure"),"last_failure_reason":freshness.get("last_failure_reason"),"consecutive_failures":freshness.get("consecutive_failures",0),"next_expected_check":dt(expected),"record_count":last_job.unique_records if last_job and last_job.unique_records is not None else (s.last_record_count if s.last_attempted_sync else count),"retained_source_record_count":count,"source_total_reported":last_job.source_total_reported if last_job else s.last_source_total_reported,"collection_completeness_percent":last_job.collection_completeness_percent if last_job else s.last_collection_completeness_percent,"pagination_complete":last_job.pagination_complete if last_job else s.last_pagination_complete,"pages_requested":last_job.pages_requested if last_job else 0,"pages_successful":last_job.pages_successful if last_job else 0,"records_received":last_job.records_received if last_job else 0,"records_parsed":last_job.records_parsed if last_job else 0,"unique_records":last_job.unique_records if last_job else count,"ahsa_records":last_job.ahsa_count if last_job else 0,"active_count":last_job.active_count if last_job else 0,"new_records":last_job.new_count if last_job else 0,"updated_records":last_job.update_count if last_job else 0,"unchanged_records":last_job.unchanged_count if last_job else 0,"duplicate_candidates":last_job.duplicate_candidates_count if last_job else 0,"merged_records":last_job.merged_records_count if last_job else 0,"multi_source_matches":multi_source_matches,"rejected_records":last_job.rejected_count if last_job else 0,"removed_records":last_job.removed_records_count if last_job else 0,"location_review_count":last_job.location_review_count if last_job else 0,"metrics":last_job.metrics_json if last_job else {},"errors":((last_job.metrics_json or {}).get("error_pages",0)+(1 if last_job and last_job.error_message else 0)) if last_job else 0,"expired_count":last_job.expired_count if last_job else 0,"duplicate_items_between_pages":last_job.duplicate_items_between_pages if last_job else 0,"notes":s.notes}

def source_publishing_entity(record):
    """Return an item-level publisher only when the source payload names one."""
    raw=record.raw_data_json or {}
    direct=raw.get("publishing_entity") or raw.get("publisher")
    if record.source.source_key=="furas":
        direct=(raw.get("attributes") or {}).get("ENTITIESNAME") or direct
    return str(direct).strip() if direct not in (None,"") else None
def job_json(j): return {"id":j.id,"source_id":j.source_id,"started_at":dt(j.started_at),"queued_at":dt(j.queued_at),"finished_at":dt(j.finished_at),"status":j.status,"job_state":j.job_state,"trigger_type":j.trigger_type,"worker_id":j.worker_id,"correlation_id":j.correlation_id,"attempt_number":j.attempt_number,"heartbeat_at":dt(j.heartbeat_at),"pages_scanned":j.pages_scanned,"pages_requested":j.pages_requested,"pages_successful":j.pages_successful,"source_total_reported":j.source_total_reported,"records_received":j.records_received,"records_parsed":j.records_parsed,"unique_records":j.unique_records,"collection_completeness_percent":j.collection_completeness_percent,"pagination_complete":j.pagination_complete,"active_count":j.active_count,"expired_count":j.expired_count,"duplicate_items_between_pages":j.duplicate_items_between_pages,"raw_count":j.raw_count,"ahsa_count":j.ahsa_count,"new_count":j.new_count,"duplicate_count":j.duplicate_count,"duplicate_candidates_count":j.duplicate_candidates_count,"merged_records_count":j.merged_records_count,"update_count":j.update_count,"unchanged_count":j.unchanged_count,"rejected_count":j.rejected_count,"location_review_count":j.location_review_count,"removed_records_count":j.removed_records_count,"metrics":j.metrics_json or {},"error":j.error_message}
def _kind_fields(o):
    """Kind of a Master (see app/opportunity_kind.py); uses the already-loaded source links."""
    keys=[record.source.source_key if record.source is not None else None for record in o.source_records]
    kind=kind_for(o.submission_deadline,o.status,keys)
    return {"kind":kind,"kind_label":KIND_LABELS[kind],"deadline_label":deadline_label_for(kind,o.submission_deadline,o.status)}

def deadline_label_for(kind,deadline,status):
    """What the card shows where a deadline would be (None when a valid deadline exists)."""
    if deadline: return None
    if kind=="open": return OPEN_NO_DEADLINE_TEXT
    if status in ACTIVE_OPPORTUNITY_STATUSES and kind=="tender": return UNDATED_TEXT
    return UNVERIFIED_DEADLINE_TEXT

# ---- Investor-facing projection -------------------------------------------------
# Anonymous visitors and viewers get this projection from the server: no source record
# ids, provider references, raw source fields, change log, review or quality data.
# Admin and analyst payloads keep the full shape. Enforced here, not only in the UI.
INVESTOR_HIDDEN_OPPORTUNITY_FIELDS = {"owner_source","source_facts","confidence","changes","reason","review","evidence"}
INVESTOR_SOURCE_FIELDS = ("name","publication_platform","publishing_entity","source_operator","url","link_label","canonical_status","opportunity_locations")
INVESTOR_DOCUMENT_HIDDEN = {"source_id","source_key","source_opportunity_id","provider_opportunity_reference","master_opportunity_id"}
INVESTOR_PAGE_HIDDEN = {"source_id","source_key","source_opportunity_id","provider_opportunity_reference"}
INTERNAL_ROLES = ("admin","analyst")  # legacy name; access is decided by permissions (app/permissions.py)

def require_staff_session() -> dict:
    """Staff gate by permission (the route's permission, from app/permissions.py). Anonymous gets 401; no permission 403."""
    user = request_context.get().get("user") or {}
    if not user: raise HTTPException(401,"Authentication required")
    ctx = request_context.get()
    needed = permission_for(ctx.get("method"), ctx.get("path"))
    if needed and role_has(user.get("role"), needed): return user
    raise HTTPException(403,"Insufficient permissions")

def requester_is_admin() -> bool:
    """True when the requester holds data_geo_detail (detailed geography; admin only by default)."""
    return requester_has("data_geo_detail")

def requester_sees_internal_detail() -> bool:
    """True when the requester holds view_opportunities (internal fields are shown only to them)."""
    return requester_has("view_opportunities")

def investor_opportunity(data: dict) -> dict:
    """Investor projection of one Master payload (list item or detail)."""
    public = {key: value for key, value in data.items() if key not in INVESTOR_HIDDEN_OPPORTUNITY_FIELDS}
    public["sources"] = [{key: source.get(key) for key in INVESTOR_SOURCE_FIELDS} for source in data.get("sources", [])]
    geography = data.get("geography")
    if isinstance(geography, dict):
        public["geography"] = {key: value for key, value in geography.items() if key not in {"reason","evidence","review_reason","source_location_values"}}
    if "documents" in data:
        public["documents"] = [{key: value for key, value in doc.items() if key not in INVESTOR_DOCUMENT_HIDDEN} for doc in data["documents"]]
    if "document_source_pages" in data:
        public["document_source_pages"] = [{key: value for key, value in page.items() if key not in INVESTOR_PAGE_HIDDEN} for page in data["document_source_pages"]]
    return public

def opp_json(o, geography=None, not_found_ids=frozenset()):
    from .entity_resolution import lifecycle_status
    canonical_status=canonical_value("status",o.status)
    geography=geography or resolve_master_geography(o.city,o.district)
    asset_types=[{"id":item.asset_type.canonical_id,"label":item.asset_type.label_ar} for item in getattr(o,"asset_facility_type_assignments",[]) if item.asset_type and item.asset_type.active]
    unique_asset_types={item["id"]:item for item in asset_types}
    asset_types=sorted(unique_asset_types.values(),key=lambda item:(comparison_key(item["label"]),item["id"]))
    confirmed=bool(geography.get("confirmed"))
    location_status_ar={"CONFIRMED":"موقع مؤكد","LOCATION_UNSPECIFIED":"الموقع غير محدد","LOCATION_REVIEW_REQUIRED":"الموقع قيد المراجعة"}.get(geography.get("status"),"الموقع غير محدد")
    display_city=geography.get("display_location") or ((geography.get("locality") or geography.get("governorate")) if confirmed else "غير محدد")
    sources=[]
    for r,link in best_first(public_source_links(o.source_records,not_found_ids)):   # best link first (owner rule, 2026-12-17)
        entry_url,entry_label=source_entry_link(r,link)
        sources.append({"booklet_note":(r.raw_data_json.get("booklet_note") if isinstance(r.raw_data_json,dict) else None),"name":r.source.source_name_ar,"publication_platform":r.source.source_name_ar,"publishing_entity":source_publishing_entity(r),"source_operator":r.source.organization_name,"url":entry_url,"link_label":entry_label,"historical_url":link["historical_url"],"checked_url":link["checked_url"],"link_health":link["link_health"],"link_checked_at":link["checked_at"],"url_repaired":link["url_repaired"],"key":r.source.source_key,"source_external_id":r.source_opportunity_id,"title":r.source_title,"raw_location":r.raw_location,"raw_status":r.raw_status,"canonical_status":canonical_value("status",r.canonical_status),"status_review_flags":((((r.standardized_data_json or {}).get("fields") or {}).get("status") or {}).get("review_flags") or []),"project_stage":(r.raw_data_json or {}).get("project_stage"),"investment_model":((((r.standardized_data_json or {}).get("fields") or {}).get("investment_model") or {}).get("canonical_label") if (((r.standardized_data_json or {}).get("fields") or {}).get("investment_model") or {}).get("mapping_status") == "MAPPED" else None),"qualification_reason":(r.raw_data_json or {}).get("qualification_reason"),"location_scope":(r.raw_data_json or {}).get("location_scope"),"opportunity_locations":[x.location_name for x in r.opportunity_locations] or (r.raw_data_json or {}).get("opportunity_locations",[])})
    from .deadline_display import display_deadline
    shown_deadline=display_deadline(o.submission_deadline,[r for r in o.source_records if r.source is not None])
    kind_fields=_kind_fields(o)
    if shown_deadline!=o.submission_deadline:
        # Stale-only deadline: the card says "الموعد غير محدد"; kind and availability are unchanged.
        kind_fields["deadline_label"]=deadline_label_for(kind_fields["kind"],shown_deadline,o.status)
    return {**kind_fields,"opportunity_link":opportunity_link(o.source_records,not_found_ids),"id":o.id,"canonical_id":o.canonical_id,"title":o.title_ar,"owner":canonical_value("owner",canonical_owner_name(o.opportunity_owner)),"owner_source":o.opportunity_owner,"sector":authority_label_for(o),"source_sector":canonical_value("sector",o.sector),"activity":canonical_value("activity",o.activity),"sub_activity":canonical_value("sub_activity",o.sub_activity) if o.sub_activity else None,"subsector":canonical_value("subsector",o.subsector) if o.subsector else None,"type":canonical_value("opportunity_type",o.opportunity_type),"investment_model":canonical_value("investment_model",o.investment_model),"asset_facility_types":asset_types,"asset_facility_type":(" | ".join(item["label"] for item in asset_types) if asset_types else ASSET_FACILITY_TYPE_MISSING_LABEL),"city":display_city,"location":o.location_description if confirmed else None,"geography":{**geography,"status_ar":location_status_ar},"area":o.land_area_sqm,"area_unit":"m²" if o.land_area_sqm is not None else None,"investment_value":o.investment_value,"currency":o.currency if o.investment_value is not None else None,**display_duration(o),"deadline":shown_deadline,"status":canonical_status,"lifecycle_status":lifecycle_status(o.status),"reference":o.reference_number,"source_facts":source_fact_summary(o),"sources":sources,"source_count":len(o.source_records),"confidence":o.location_confidence_score,"first_seen":dt(o.first_seen_at),"updated_at":dt(o.last_updated_at)}

from .investor_routes import router as investor_router  # noqa: E402  (routes need the app's helpers; imported last)
app.include_router(investor_router)
