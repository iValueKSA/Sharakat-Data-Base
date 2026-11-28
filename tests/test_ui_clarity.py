"""UI Clarity Package 1: one central Arabic label map, plain-language pages, no CSV buttons, hidden geo filters."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.service import DEFAULT_SOURCES

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"
LABELS_JS = (STATIC / "labels.js").read_text(encoding="utf-8")
APP_JS = (STATIC / "app.js").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
GEO_JS = (STATIC / "national-geography.js").read_text(encoding="utf-8")
LATIN = re.compile(r"[A-Za-z]")


def label_maps():
    block = LABELS_JS.split("/* AHDA_LABEL_MAPS_BEGIN */")[1].split("/* AHDA_LABEL_MAPS_END */")[0]
    return json.loads(block.strip().removeprefix("const AHDA_LABEL_MAPS =").strip().removesuffix(";"))


def _code_values(pattern, *files):
    found = set()
    for name in files:
        found |= set(re.findall(pattern, (ROOT / "app" / name).read_text(encoding="utf-8")))
    return found


# Values observed in the dev database (2026-11-28) plus every value the code can write.
JOB_STATUSES = {"ABANDONED", "BLOCKED", "FAILED", "INCOMPLETE_COLLECTION_WARNING", "PARSER_WARNING",
                "SKIPPED_ALREADY_RUNNING", "SUCCESS", "WARNING", "RETRYING", "RUNNING", "QUEUED", "CANCELLED",
                "RECONCILIATION_GUARD_WARNING", "DATASET_RECONCILIATION_WARNING", "RECONCILIATION_SCOPE_WARNING"}
KNOWN = {
    "job_status": JOB_STATUSES,
    "job_message": JOB_STATUSES,
    "job_state": {"ABANDONED", "COMPLETED", "COMPLETED_WITH_WARNINGS", "FAILED", "SKIPPED_ALREADY_RUNNING"},
    "trigger_type": {"manual", "retry", "scheduled"},
    "source_status": {"BLOCKED", "FAILED", "HEALTHY", "INCOMPLETE_COLLECTION_WARNING", "NEVER_SYNCED", "UNKNOWN",
                      "WARNING", "PARSER_BROKEN", "RECONCILIATION_GUARD_WARNING"},
    "coverage": {"COMPLETE_FOR_DEFINED_SCOPE", "COMPLETE_PUBLIC_SOURCE", "PUBLIC_COVERAGE_LIMITED", "PRIVATE_API_REQUIRED",
                 "AUTHENTICATED_SOURCE_REQUIRED", "PARTIAL_OFFICIAL_COVERAGE", "PUBLIC_COMPLETE_FOR_ENUMERATED_PIPELINE",
                 "UNKNOWN_COVERAGE"},
    "source_type": {source["source_type"] for source in DEFAULT_SOURCES} | {"official_public_mining_bid_catalog"},
    "operational_type": _code_values(r'"([A-H]\.[A-Z_]+)"', "source_freshness.py", "service.py", "data_quality.py", "tasks.py"),
    "freshness": {"FRESH", "AGING", "STALE", "UNKNOWN", "STATIC_OK", "LIMITED_SOURCE_OK", "MANUAL_REVIEW_DUE"},
    "freshness_explain": {"FRESH", "AGING", "STALE", "UNKNOWN", "STATIC_OK", "LIMITED_SOURCE_OK", "MANUAL_REVIEW_DUE"},
    "link_health": {"VALID", "REDIRECTED_VALID", "UNVERIFIED", "GENERIC_SOURCE_PAGE", "MISSING", "UNAVAILABLE_CONFIRMED",
                    "TEMPORARILY_UNVERIFIABLE", "INVALID"},
    "lifecycle_status": {"ACTIVE", "UNKNOWN"},
    "status_review_flag": {"STATUS_DEADLINE_CONFLICT"},
    "access_level": {"DIRECT_DOWNLOAD", "PURCHASE_REQUIRED", "OFFICIAL_PAGE_ONLY"},
    "owner": {"Municipality"},
    "location": {"Al Ahsa", "Municipality", "Sharqia", "Eastern province", "Eastren"},
    "opportunity_status": {"Announced", "متاحة", "منتهية", "ملغاة", "تمت الترسية", "أزيلت من المصدر", "EXPIRED",
                           "CANCELLED", "AWARDED", "REMOVED_FROM_SOURCE", "UNKNOWN"},
    "alert_status": {"OPEN", "ACKNOWLEDGED", "RESOLVED"},
}


def test_operational_types_were_collected_from_code():
    assert {"A.DYNAMIC_STRUCTURED_API", "F.LIMITED_PUBLIC_COVERAGE", "H.OTHER_EXPLICIT_MODEL"} <= KNOWN["operational_type"]


@pytest.mark.parametrize("kind", sorted(KNOWN))
def test_every_known_enum_value_has_an_arabic_label(kind):
    maps = label_maps()
    assert kind in maps, kind
    missing = sorted(value for value in KNOWN[kind] if value not in maps[kind])
    assert not missing, f"unmapped {kind} values: {missing}"


def test_every_label_is_plain_arabic_without_latin_codes():
    for kind, mapping in label_maps().items():
        for code, text in mapping.items():
            assert text and not LATIN.search(text), (kind, code, text)
            assert re.search(r"[؀-ۿ]", text), (kind, code, text)


def test_requested_wordings():
    maps = label_maps()
    assert maps["job_status"]["SUCCESS"] == "تمت بنجاح"
    assert maps["job_status"]["FAILED"] == "فشلت"
    assert maps["job_status"]["BLOCKED"] == "المصدر منع الوصول"
    assert maps["job_status"]["INCOMPLETE_COLLECTION_WARNING"] == "بيانات ناقصة"
    assert maps["job_status"]["RECONCILIATION_GUARD_WARNING"] == "تغيّر كبير بانتظار التأكيد"
    assert maps["source_status"]["NEVER_SYNCED"] == "لم تتم المزامنة بعد"
    assert maps["owner"]["Municipality"] == "أمانة / بلدية"


def test_unknown_codes_never_render_raw():
    # ahdaLabel: unmapped Latin values fall back to Arabic text; free Arabic text passes through.
    assert "if (!/[A-Za-z]/.test(text)) return text;" in LABELS_JS
    assert 'return fallback === null || fallback === undefined ? "غير محدد" : fallback;' in LABELS_JS
    for helper in ('function statusLabel(value) { return ahdaStatusLabel(value); }',
                   'const coverageLabel = value => ahdaLabel("coverage", value);',
                   'function sourceTypeLabel(value) { return ahdaLabel("source_type", value); }'):
        assert helper in APP_JS, helper
    assert HTML.index("/static/labels.js") < HTML.index("/static/app.js")


def test_sources_and_sync_log_no_longer_print_raw_codes_or_english_messages():
    for raw in ('safe(source.operational_type', 'source.freshness_reason', 'safe(source.method',
                'String(job.error)', 'title="${safe(job.job_state', 'title="${safe(job.error'):
        assert raw not in APP_JS, raw
    for plain in ('ahdaLabel("operational_type", source.operational_type)', 'ahdaLabel("freshness_explain"',
                  'ahdaLabel("job_message", outcome)', 'ahdaLabel("job_status", outcome)'):
        assert plain in APP_JS, plain
    head = re.search(r'<section class="page-view" id="view-activity">.*?</thead>', HTML, re.S).group(0)
    for old in ("سجلات خام", "تنبيه أو خطأ", "اكتمل في"):
        assert old not in head
    assert head.count('title="') >= 6


def test_overview_renames_and_removals():
    overview = re.search(r'<section class="page-view visible" id="view-overview">.*?</section>\s*<section class="page-view"', HTML, re.S).group(0)
    for removed in ("سجلات موحدة", "إعلانات المصادر", "فرص متعددة المصادر", "metricListings", "metricMultiSource"):
        assert removed not in overview, removed
    assert "الفرص الاستثمارية" in overview and "الفرص المتاحة" in overview
    assert "metricListings" not in APP_JS and "metricMultiSource" not in APP_JS


def test_dashboard_title_has_no_paragraph_or_last_sync_line():
    title = re.search(r'<div class="rd-title-group">.*?</div>', HTML, re.S).group(0)
    assert "<p>" not in title and "dataDashboardUpdated" not in title
    assert "dataDashboardUpdated" not in APP_JS
    # The last successful sync stays visible on the sources page.
    assert "آخر تحديث ناجح" in APP_JS


def test_csv_buttons_removed_but_xlsx_kept():
    assert "export.csv" not in HTML and "تصدير CSV" not in HTML and "dashExportCsv" not in APP_JS
    assert HTML.count('href="/api/export.xlsx"') == 2


def test_csv_endpoint_stays_available_as_api(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.models import Base
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    client = TestClient(main.app)
    try:
        response = client.get("/api/export.csv")
        assert response.status_code == 200 and "اسم الفرصة" in response.text
    finally:
        client.close()


def test_archive_toggle_is_admin_and_analyst_only():
    for element in ('id="archiveFilter" data-role="admin,analyst"', 'data-role="admin,analyst" title="الفرص المنتهية لا تظهر للعموم">العرض<select id="dashArchive"'):
        assert element in HTML, element
    for option in ("الفرص المتاحة", "منتهية حديثاً (حتى 30 يوماً)", "الأرشيف (أكثر من 30 يوماً)"):
        assert HTML.count(option) >= 2, option
    assert 'archive: $("archiveFilter").value' in APP_JS and '["archive", "dashArchive", "العرض"]' in APP_JS


# ------------------------------------------------------------------ B3 geography filters
def test_geography_panels_start_hidden_and_only_open_when_the_gate_is_ready():
    for panel in ("dashNationalGeoFilters", "tableNationalGeoFilters"):
        tag = re.search(rf'<section id="{panel}"[^>]*>', HTML).group(0)
        assert " hidden" in tag, panel
    not_ready = GEO_JS.index("catalog.reference_ready !== true")
    assert "panel.hidden = true" in GEO_JS[not_ready:not_ready + 120]
    assert GEO_JS.count("panel.hidden = false") == 1
    assert GEO_JS.index("panel.hidden = false") > not_ready          # only reachable after the gate passed
    catch = GEO_JS.index("} catch {")
    assert "panel.hidden = true" in GEO_JS[catch:catch + 80]


@pytest.mark.parametrize("ready", [False, True])
def test_geography_catalog_reports_the_existing_readiness_gate(monkeypatch, ready):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.models import Base
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    readiness = {"ready": ready, "reasons": [] if ready else ["no_verified_reference"],
                 "counts_by_level": {"region": 13 if ready else 0, "governorate": 0, "city": 0}}

    class Dataset:
        dataset_key, version, effective_date, operator, source_url = "fixture", "1", "2026-01-01", "fixture", "https://x.test"
        license_name, content_sha256, coverage_json, is_current, id = "fixture", "0" * 64, {"region": True}, True, 1

    monkeypatch.setattr(main, "_geographic_reference_readiness", lambda db: (Dataset() if ready else None, readiness))
    client = TestClient(main.app)
    try:
        body = client.get("/api/geography/catalog").json()
        assert body["reference_ready"] is ready
    finally:
        client.close()


def test_english_api_errors_are_shown_in_arabic():
    assert 'message = ahdaLabel("api_message", detail)' in APP_JS
    messages = label_maps()["api_message"]
    raised = set(re.findall(r'HTTPException\(\d+, *"([A-Za-z][^"]*)"', (ROOT / "app" / "main.py").read_text(encoding="utf-8")))
    assert raised and not sorted(raised - set(messages) - {
        "Unsupported review status", "Unsupported action", "Unsupported verification status",
        "Unsupported review reason code", "Unsupported review domain", "Unsupported access level", "Unsupported DQ scope"})
