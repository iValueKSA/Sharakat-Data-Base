"""«مراقبة النظام» source states (2026-12-22): one test group per owner item.

A. A run that read the site and matched no Al-Ahsa item is a success («يعمل — لا توجد فرص في الأحساء حالياً»).
B. A run that read nothing needs a person («يحتاج مراجعة»); the TBC listing parser reads its saved fixture.
C. A failed run shows its plain reason; technical details only for the sync-log viewers; no message text, no paths.
D. The latest run note lives on the run; the description is never appended to; old repeats are cleaned by a dry run first.
E. Source descriptions shown on the monitor are plain Arabic (TBC's outdated English note is replaced).
F. Durations are written through the counted-noun helper.
Plus: problems first, the top strip counts only «متأخر» and «يفشل», the back-off, the deploy strip at the top,
the DEV-edit notice only on pages with editors, the sidebar counts, and a manual backup in «آخر نسخة احتياطية».
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import source_backoff, source_notes, source_status, system_monitor
from app.arabic_count import counted
from app.models import AlertEvent, Base, Source, SyncJob

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
STATIC = ROOT / "app" / "static"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _factory():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _source(db, key, name="اسم المصدر", polling=60, enabled=True, notes=""):
    source = Source(source_key=key, source_name_ar=name, organization_name=name, base_url="https://example.test/",
                    opportunities_url="https://example.test/o", priority=3, polling_frequency_minutes=polling,
                    enabled=enabled, extraction_method="test", notes=notes, missing_confirmation_threshold=3)
    db.add(source)
    db.flush()
    return source


def _run(db, source, when, job_state, status, *, read=0, matched=0, metrics=None, error=None, stage=None):
    metrics = dict(metrics or {})
    if stage:
        metrics["failure_stage"] = stage
    job = SyncJob(source_id=source.id, started_at=when, finished_at=when + timedelta(seconds=91), status=status,
                  job_state=job_state, raw_count=read, ahsa_count=matched, metrics_json=metrics, error_message=error)
    db.add(job)
    db.flush()
    return job


def _row(db, key, now=NOW, **kwargs):
    rows = {row["key"]: row for row in system_monitor._sources(db, now, **kwargs)}
    return rows[key]


# ---------- A: a correct read with no Al-Ahsa item is a success; the state follows the runs, not the stored field

def test_a_run_that_read_the_site_with_no_alahsa_match_is_a_success_with_a_plain_note():
    factory = _factory()
    with factory() as db:
        source = _source(db, "tbc-estithmar", polling=1440)
        _run(db, source, NOW - timedelta(minutes=20), "COMPLETED_WITH_WARNINGS", "WARNING",
             read=48, matched=0, metrics={"cards_read": 48, "in_scope": 0})
        db.commit()
    with factory() as db:
        row = _row(db, "tbc-estithmar")
    assert row["state"] == "يعمل"
    assert row["note"] == "لا توجد فرص في الأحساء حالياً"
    assert row["read_text"] == "قُرئ من الموقع 48 · منها في الأحساء 0"
    assert row["successes"] == 1 and row["total"] == 1


def test_the_state_is_not_late_when_the_stored_success_field_is_empty_but_the_runs_succeeded():
    # Before: last_successful_sync is only written on a full SUCCESS, so runs that ended with warnings looked late
    # while the success rate counted them. The state now comes from the runs themselves.
    factory = _factory()
    with factory() as db:
        source = _source(db, "kfu", polling=60)
        source.last_successful_sync = None
        for minutes in (20, 80, 140):
            _run(db, source, NOW - timedelta(minutes=minutes), "COMPLETED_WITH_WARNINGS", "WARNING",
                 read=12, matched=4)
        db.commit()
    with factory() as db:
        row = _row(db, "kfu")
    assert row["state"] == "يعمل"
    assert row["late"] is False
    assert row["success_value"] == "100% (3 من 3)"


def test_a_stale_success_is_late_and_shows_the_last_success_and_last_attempt():
    factory = _factory()
    with factory() as db:
        source = _source(db, "ahda", polling=60)
        _run(db, source, NOW - timedelta(hours=5), "COMPLETED", "SUCCESS", read=3, matched=3)
        db.commit()
    with factory() as db:
        row = _row(db, "ahda")
    assert row["state"] == "متأخر"
    assert row["late"] is True
    assert row["last_success"] != "لا يوجد نجاح خلال 30 يوماً"
    assert row["last_run"] != "لا توجد محاولة خلال 30 يوماً"


def test_a_source_with_runs_inside_the_window_is_on_time_even_if_its_last_run_was_twenty_minutes_ago():
    factory = _factory()
    with factory() as db:
        source = _source(db, "alahsa-opportunities", polling=60)
        _run(db, source, NOW - timedelta(minutes=20), "COMPLETED", "SUCCESS", read=9, matched=9)
        db.commit()
    with factory() as db:
        assert _row(db, "alahsa-opportunities")["state"] == "يعمل"


# ---------- B: a read of nothing needs a person; the TBC parser reads its saved fixture

def test_b_nothing_read_from_the_site_needs_review_not_success():
    factory = _factory()
    with factory() as db:
        source = _source(db, "tbc-estithmar", polling=1440)
        _run(db, source, NOW - timedelta(minutes=5), "COMPLETED_WITH_WARNINGS", "WARNING", read=0, matched=0)
        db.commit()
    with factory() as db:
        row = _row(db, "tbc-estithmar")
    assert row["state"] == "يحتاج مراجعة"
    assert row["reason"] == source_status.NEEDS_REVIEW_REASON
    assert row["successes"] == 0


def test_b_a_parser_warning_needs_review_even_with_cards_read():
    factory = _factory()
    with factory() as db:
        source = _source(db, "ahda")
        _run(db, source, NOW - timedelta(minutes=5), "COMPLETED_WITH_WARNINGS", "PARSER_WARNING", read=10, matched=2)
        db.commit()
    with factory() as db:
        assert _row(db, "ahda")["state"] == "يحتاج مراجعة"


def test_b_the_tbc_parser_reads_the_saved_listing_and_finds_no_alahsa_card():
    import app.adapters  # noqa: F401 - the adapters module must load first (it registers the TBC adapter)
    from app.tbc_estithmar import in_scope, parse_listing
    html = _read(ROOT / "tests" / "fixtures" / "tbc_estithmar" / "listing_sample.html")
    cards = parse_listing(html)
    assert len(cards) == 48, "the parser must read every card of the saved listing"
    assert sum(1 for card in cards if in_scope(card)[0]) == 0, "the saved listing has no Al-Ahsa card"


# ---------- C: plain failure reasons; technical details only for the sync-log viewers

@pytest.mark.parametrize("error,reason", [
    ("HTTPStatusError: HTTP 403 for https://site.test/x", "الموقع رفض الطلب"),
    ("HTTPStatusError: HTTP 429", "الموقع رفض الطلب"),
    ("ReadTimeout: timed out", "الموقع لا يستجيب"),
    ("HTTPStatusError: HTTP 503", "الموقع لا يستجيب"),
    ("ConnectError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed", "شهادة الأمان"),
    ("ConnectError: [Errno -2] Name or service not known", "العنوان غير موجود"),
    ("KeyError: 'table'", "تغيّر شكل الصفحة"),
    ("RuntimeError: something unexpected", source_status.FALLBACK_REASON),
])
def test_c_each_failure_gets_its_plain_reason(error, reason):
    factory = _factory()
    with factory() as db:
        source = _source(db, "zatca-elan")
        _run(db, source, NOW - timedelta(minutes=10), "FAILED", "FAILED", error=error)
        db.commit()
    with factory() as db:
        row = _row(db, "zatca-elan")
    assert row["state"] == "يفشل"
    assert row["reason"] == reason
    assert row["failing"] is True


def test_c_the_raw_message_and_paths_never_reach_the_page_rows():
    factory = _factory()
    with factory() as db:
        source = _source(db, "zatca-elan")
        _run(db, source, NOW - timedelta(minutes=10), "FAILED", "FAILED",
             error="ReadTimeout: https://site.test/path?session=abc C:\\Users\\MCC\\x", stage="HTTP_REQUEST")
        db.commit()
    with factory() as db:
        row = _row(db, "zatca-elan")
        text = json.dumps(row, ensure_ascii=False)
    assert "session=" not in text and "C:\\" not in text


def test_c_technical_details_are_for_sync_log_viewers_only():
    factory = _factory()
    with factory() as db:
        source = _source(db, "zatca-elan")
        _run(db, source, NOW - timedelta(minutes=10), "FAILED", "FAILED",
             error="HTTPStatusError: HTTP 403 at step", stage="HTTP_REQUEST")
        db.commit()
    with factory() as db:
        hidden = _row(db, "zatca-elan", show_details=False)
        shown = _row(db, "zatca-elan", show_details=True)
    assert "technical" not in hidden
    assert shown["technical"] == {"http_status": 403, "error_type": "HTTPStatusError", "failing_step": "HTTP_REQUEST",
                                  "job_state": "FAILED", "latest_run_note": None}


def test_c_the_page_wires_the_detail_flag_to_the_sync_log_permission():
    main_py = _read(ROOT / "app" / "main.py")
    assert 'show_details=role_has(identity.get("role"), "sync_log_view")' in main_py
    js = _read(STATIC / "system-monitor-page.js")
    assert "تفاصيل للفريق التقني" in js and "الخطوة المتعثرة" in js


# ---------- D: the latest note is stored on the run; the description is never appended; cleanup is dry-run first

def test_d_the_sync_no_longer_appends_run_notes_to_the_description():
    service = _read(ROOT / "app" / "service.py")
    assert "source.notes=(source.notes+" not in service
    assert 'adapter_metrics["latest_run_note"]' in service


def test_d_cleanup_removes_repeats_and_keeps_the_description_once():
    once = "وصف المصدر الأصلي"
    repeated = f"{once}\n{source_notes.RUN_NOTE_MARKER} سبب 1\n{source_notes.RUN_NOTE_MARKER} سبب 2"
    assert source_notes.cleaned_notes("ahda", repeated) == once
    assert source_notes.cleaned_notes("ahda", once) == once


def test_d_dry_run_changes_nothing_and_apply_writes_the_cleaned_text(monkeypatch):
    factory = _factory()
    with factory() as db:
        _source(db, "ahda", notes=f"وصف\n{source_notes.RUN_NOTE_MARKER} تكرار")
        db.commit()
    import app.database as database
    monkeypatch.setattr(database, "SessionLocal", factory)
    dry = source_notes.run(apply=False)
    assert dry["applied"] is False and dry["sources_to_change"] == 1
    with factory() as db:
        assert source_notes.RUN_NOTE_MARKER in db.query(Source).one().notes
    applied = source_notes.run(apply=True)
    assert applied["applied"] is True and applied["sources_to_change"] == 1
    with factory() as db:
        assert db.query(Source).one().notes == "وصف"


def test_d_the_latest_run_note_is_shown_only_to_the_technical_team_not_in_the_description():
    # The page reads the latest run's own note; it is never part of the plain row text.
    factory = _factory()
    with factory() as db:
        source = _source(db, "ahda", notes="وصف")
        _run(db, source, NOW - timedelta(minutes=5), "COMPLETED_WITH_WARNINGS", "WARNING", read=0,
             metrics={"latest_run_note": "آخر فحص لم ينتج سجلات؛ لم تُحذف البيانات. ReadTimeout"})
        db.commit()
    with factory() as db:
        row = _row(db, "ahda")
    assert "آخر فحص" not in json.dumps(row, ensure_ascii=False), "the run note never appears in the plain row"
    assert "latest_run_note" not in row


# ---------- E: plain Arabic descriptions

def test_e_the_tbc_description_on_the_monitor_is_plain_arabic():
    from app.source_scope import SCOPED_BY_DESIGN
    for key in ("tbc-estithmar",):
        text = SCOPED_BY_DESIGN[key]
        assert not re.search(r"[A-Za-z]", text), text


def test_e_the_seeded_tbc_note_is_arabic_and_the_outdated_english_text_is_gone():
    from app.service import DEFAULT_SOURCES
    tbc = next(item for item in DEFAULT_SOURCES if item["source_key"] == "tbc-estithmar")
    assert not re.search(r"[A-Za-z]", tbc["notes"]), tbc["notes"]
    assert "not read" not in tbc["notes"]
    assert source_notes.cleaned_notes("tbc-estithmar", source_notes.OLD_TBC_NOTE) == source_notes.NEW_TBC_NOTE


# ---------- F: durations through the counted-noun helper

def test_f_run_duration_reads_in_words():
    job = SyncJob(source_id=1, started_at=NOW, finished_at=NOW + timedelta(seconds=91), status="SUCCESS",
                  job_state="COMPLETED")
    assert system_monitor.run_duration_text(job) == "دقيقة واحدة و31 ثانية"
    job.finished_at = NOW + timedelta(seconds=45)
    assert system_monitor.run_duration_text(job) == "45 ثانية"
    job.finished_at = NOW + timedelta(seconds=180)
    assert system_monitor.run_duration_text(job) == "3 دقائق"
    assert counted(31, "ثانية") == "31 ثانية"
    assert counted(1, "دقيقة") == "دقيقة واحدة"


def test_f_the_sync_log_uses_the_duration_helper_in_both_scripts():
    app_js = _read(STATIC / "app.js")
    assert "durationText(elapsed)" in app_js
    assert "د ${elapsed % 60} ث" not in app_js
    twin = _read(STATIC / "arabic-count.js")
    assert "function durationText" in twin and "window.durationText = durationText" in twin


# ---------- states, problems first, the strip counts only متأخر and يفشل

def test_problems_come_first_and_disabled_sources_are_never_late():
    factory = _factory()
    with factory() as db:
        ok = _source(db, "ahda", name="أ")
        _run(db, ok, NOW - timedelta(minutes=5), "COMPLETED", "SUCCESS", read=1, matched=1)
        late = _source(db, "kfu", name="ب")
        _source(db, "modon", name="ج", enabled=False)
        failing = _source(db, "ncp", name="د")
        _run(db, failing, NOW - timedelta(minutes=5), "FAILED", "FAILED", error="ReadTimeout")
        db.commit()
    with factory() as db:
        rows = system_monitor._sources(db, NOW)
    states = [row["state"] for row in rows]
    assert states[0] == "يفشل", "a failing source comes first"
    assert states.index("متأخر") < states.index("يعمل")
    disabled = next(row for row in rows if row["key"] == "modon")
    assert disabled["state"] == "غير مفعّل" and disabled["late"] is False and disabled["failing"] is False
    assert next(row for row in rows if row["key"] == "kfu")["late"] is True
    assert late is not None


def test_the_top_strip_counts_only_late_and_failing_sources():
    strip = system_monitor.strip_status({"database_ok": True, "worker_running": True, "late_sources": ["أ"],
                                         "failing_sources": ["ب", "ج"], "disk_free_percent": 50.0,
                                         "backup_age_hours": 1.0})
    assert strip["ok"] is False
    assert "مصادر متأخرة: 1" in strip["reasons"] and "مصادر تفشل: 2" in strip["reasons"]
    assert not any("يعمل" in reason or "محجوب" in reason for reason in strip["reasons"])


def test_the_state_strings_are_the_owner_list():
    assert set(source_status.STATES) == {"يفشل", "متأخر", "يحتاج مراجعة", "بانتظار المراجعة", "قيد التشغيل", "يعمل",
                                         "غير مفعّل"}


def test_the_window_is_the_source_schedule_plus_margin():
    assert source_status.window_minutes(60) == 120
    assert source_status.window_minutes(1440) == 2880
    assert source_status.window_minutes(10) == 60


# ---------- back-off

def test_backoff_keeps_the_normal_rhythm_before_three_failures():
    assert source_backoff.gap_minutes(60, 0, None) == 60
    assert source_backoff.gap_minutes(60, 2, "FAILED") == 60


def test_backoff_doubles_from_the_third_failure_and_stops_at_one_day():
    assert [source_backoff.gap_minutes(60, n, "FAILED") for n in (3, 4, 5, 6, 7, 8)] == [120, 240, 480, 960, 1440, 1440]


def test_a_refused_source_waits_one_day():
    assert source_backoff.gap_minutes(60, 1, "BLOCKED") == 1440


def test_scheduler_skips_a_source_inside_its_gap_and_asks_again_after_it(monkeypatch):
    factory = _factory()
    with factory() as db:
        source = _source(db, "alahsa-opportunities", polling=60)
        last = NOW - timedelta(minutes=90)
        source.last_attempted_sync = last
        for minutes in (100, 160, 220):
            _run(db, source, NOW - timedelta(minutes=minutes), "FAILED", "FAILED", error="ReadTimeout")
        db.commit()
        jobs = db.query(SyncJob).order_by(SyncJob.started_at.desc()).all()
        assert source_backoff.is_due(last, 60, jobs, NOW) is False, "3 failures → 2 hours: 90 minutes is not enough"
        assert source_backoff.is_due(NOW - timedelta(hours=2, minutes=1), 60, jobs, NOW) is True


def test_one_success_resets_the_backoff():
    factory = _factory()
    with factory() as db:
        source = _source(db, "ahda", polling=60)
        _run(db, source, NOW - timedelta(minutes=300), "FAILED", "FAILED", error="ReadTimeout")
        _run(db, source, NOW - timedelta(minutes=240), "FAILED", "FAILED", error="ReadTimeout")
        _run(db, source, NOW - timedelta(minutes=180), "FAILED", "FAILED", error="ReadTimeout")
        _run(db, source, NOW - timedelta(minutes=120), "COMPLETED", "SUCCESS", read=1, matched=1)
        db.commit()
        jobs = db.query(SyncJob).order_by(SyncJob.started_at.desc()).all()
    assert source_backoff.describe(60, jobs)["consecutive_failures"] == 0


def test_the_scheduler_uses_the_backoff_and_celery_retries_are_unchanged():
    tasks = _read(ROOT / "app" / "tasks.py")
    assert "source_backoff.is_due(" in tasks
    assert "schedule=(60,300,900,3600)" in tasks
    assert "max_retries=4" in tasks


# ---------- page layout and notices

def test_the_deploy_check_strip_comes_right_after_the_top_strip():
    js = _read(STATIC / "system-monitor-page.js")
    assert js.index("root.append(strip(data));") < js.index("root.append(releaseBox(data));") < js.index("root.append(cards(data));")


def test_the_dev_edit_notice_is_gone_from_the_published_page():
    # Superseded (2026-12-22, owner): the sentence appears on no page at all. See tests/test_managed_no_banner_2026_12_22.py.
    js = _read(STATIC / "managed-readonly.js")
    assert "createElement" not in js and "function hasEditors()" not in js


# ---------- sidebar counts

def test_the_alert_count_comes_from_the_signed_in_badge_endpoint_not_the_admin_token_route():
    app_js = _read(STATIC / "app.js")
    assert "/api/admin/alerts/summary" not in app_js
    assert 'setNavBadge("alertCount", counts.alerts)' in app_js
    assert 'listTotal("").then(total => setNavBadge("navCount", total))' in app_js


def test_nav_counts_count_open_high_and_critical_alerts_for_alert_viewers():
    from app.operations import nav_counts
    factory = _factory()
    with factory() as db:
        for number, severity in enumerate(("HIGH", "CRITICAL", "LOW")):
            db.add(AlertEvent(fingerprint=f"fp-{number}", event_type="SOURCE_FAILED", severity=severity, status="OPEN",
                              payload={}, created_at=NOW))
        db.commit()
        assert nav_counts(db, {"alerts_technical"})["alerts"] == 2
        assert nav_counts(db, {"alerts_business"})["alerts"] == 2
        assert nav_counts(db, set())["alerts"] is None


# ---------- manual backup

def test_a_manual_backup_record_is_listed_as_the_last_backup(tmp_path):
    from app.backups import MANUAL_ORIGIN, backup_record, list_backup_records
    completed = NOW - timedelta(minutes=3)
    record = backup_record(backup_id="20261222T115700Z-abcd1234", started_at=(completed - timedelta(seconds=40)).isoformat(),
                           completed_at=completed.isoformat(), size_bytes=2048, storage_location=str(tmp_path / "x.dump"),
                           sha256="0" * 64, origin=MANUAL_ORIGIN)
    (tmp_path / "20261222T115700Z-abcd1234.json").write_text(json.dumps(record), encoding="utf-8")
    assert list_backup_records(tmp_path)[0]["origin"] == MANUAL_ORIGIN
    factory = _factory()
    with factory() as db:
        data = system_monitor.build(db, NOW, redis_facts={}, disk_free=50.0, backup_dir=str(tmp_path), task_entries={})
    assert data["cards"]["backup"]["when"] != "لا توجد نسخة مسجلة"
    assert data["cards"]["backup"]["size"] != "—"


def test_the_manual_backup_command_labels_its_record_as_manual():
    from sharakat_runtime import services
    command = " ".join(services.backup_command())
    assert "MANUAL_ORIGIN" in command and "origin=MANUAL_ORIGIN" in command
