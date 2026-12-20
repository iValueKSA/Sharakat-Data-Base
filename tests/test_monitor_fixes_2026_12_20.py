"""Phase 4D review fixes (owner, 2026-12-20).

1. The version is recorded once when the platform starts (checkout git files + Alembic revision). The monitor reads it
   from memory; the endpoint never calls git or reads the checkout. Unknown → «غير معروف».
2. The source line shows the rate and the counts only; no attempt in 30 days → a plain sentence.
3. Next run: shown only when the schedule makes it computable (a calendar schedule); a fixed interval → «غير محدد».
4. The seed no longer moves IT's start page; the owner sets it in «مظهر الأدوار».
"""
from datetime import datetime, timedelta, timezone

import pytest
from celery.schedules import crontab
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import build_info, landing, main, security, system_monitor
from app.models import Base, User

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
SHA = "0aca5a3c1f0e9b8d7a6c5b4a39281706f5e4d3c2"


@pytest.fixture(autouse=True)
def fresh_build_record():
    saved = dict(build_info.BUILD)
    yield
    build_info.BUILD.clear()
    build_info.BUILD.update(saved)


def _checkout(tmp_path, head: str, loose_sha: str | None = None, packed: str | None = None):
    git = tmp_path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text(head + "\n", encoding="utf-8")
    if loose_sha:
        (git / "refs" / "heads" / "main").write_text(loose_sha + "\n", encoding="utf-8")
    if packed:
        (git / "packed-refs").write_text(packed, encoding="utf-8")
    return tmp_path


# ---- 1. version recorded at start

def test_commit_is_read_from_the_checkout_files_at_start(tmp_path):
    root = _checkout(tmp_path, "ref: refs/heads/main", loose_sha=SHA)
    record = build_info.record_at_start(root, alembic_revisions=["0038_source_link_status"])
    assert record["commit"] == SHA[:7] and record["source"] == "git"
    assert record["alembic"] == "0038_source_link_status"
    assert build_info.recorded()["commit"] == "0aca5a3"


def test_packed_refs_and_detached_head_are_understood(tmp_path):
    packed_root = _checkout(tmp_path / "packed", "ref: refs/heads/main",
                            packed=f"# pack-refs\n{SHA} refs/heads/main\n")
    assert build_info.record_at_start(packed_root)["commit"] == "0aca5a3"
    detached_root = _checkout(tmp_path / "detached", SHA)
    assert build_info.record_at_start(detached_root)["commit"] == "0aca5a3"


def test_unknown_when_nothing_can_be_read(tmp_path):
    record = build_info.record_at_start(tmp_path)  # no .git, no version file
    assert record["commit"] is None and record["source"] is None


def test_a_version_file_written_by_the_deploy_step_is_the_fallback(tmp_path):
    (tmp_path / "version.json").write_text('{"commit": "abc1234"}', encoding="utf-8")
    assert build_info.record_at_start(tmp_path)["commit"] == "abc1234"
    (tmp_path / "version.json").write_text('{"commit": "not-a-commit"}', encoding="utf-8")
    assert build_info.record_at_start(tmp_path)["commit"] is None


def test_the_page_shows_unknown_when_nothing_was_recorded(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        build_info.record_at_start(tmp_path)
        data = system_monitor.build(db, NOW, redis_facts={}, disk_free=50.0, backup_dir=None, task_entries={})
    assert data["cards"]["version"]["commit"] == "غير معروف"
    assert data["cards"]["version"]["revision"] == "غير معروف"
    assert data["cards"]["version"]["recorded_at"] != "غير معروف", "the recording time is still shown"


def test_the_endpoint_never_reads_the_checkout_or_calls_git(tmp_path, monkeypatch):
    root = _checkout(tmp_path, "ref: refs/heads/main", loose_sha=SHA)
    build_info.record_at_start(root, alembic_revisions=["0038_source_link_status"])

    def forbidden(*args, **kwargs):
        raise AssertionError("the page must not read the checkout or run a command")

    import subprocess
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(build_info, "commit_from_git", forbidden)
    monkeypatch.setattr(build_info, "commit_from_version_file", forbidden)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        first = system_monitor.build(db, NOW, redis_facts={}, disk_free=50.0, backup_dir=None, task_entries={})
        second = system_monitor.build(db, NOW, redis_facts={}, disk_free=50.0, backup_dir=None, task_entries={})
    assert first["cards"]["version"]["commit"] == "0aca5a3" == second["cards"]["version"]["commit"]
    assert first["cards"]["version"]["revision"] == "0038_source_link_status"


def test_the_version_is_recorded_by_the_application_startup_not_per_request():
    source = open(main.__file__, encoding="utf-8").read()
    start = source.index("async def lifespan(app:FastAPI):")
    yield_at = source.index("    yield", start)
    assert "build_info.record_at_start" in source[start:yield_at], "recorded before the app starts serving"
    assert source.count("record_at_start(") == 2, "one recording at start (with the revision) and one fallback"
    assert "record_at_start" not in source[source.index("def system_status"):source.index("def system_status") + 200]


def test_no_request_path_calls_the_recorder():
    source = open(system_monitor.__file__, encoding="utf-8").read()
    assert "record_at_start" not in source, "the monitor only reads the recorded values"


# ---- 2. the source line

def test_zero_attempts_read_as_a_plain_sentence():
    assert system_monitor.success_line(0, 0) == "لا توجد محاولات خلال 30 يوماً"


def test_the_percentage_rounds_half_up_and_shows_only_numbers():
    assert system_monitor.success_line(31, 35) == "نسبة النجاح 89% (31 من 35)"
    line = system_monitor.success_line(1, 3)
    assert line == "نسبة النجاح 33% (1 من 3)"
    assert not any(ch.isalpha() and ch.isascii() for ch in line)


# ---- 3. next run

def test_a_calendar_schedule_gets_its_next_run_time():
    entries = {"daily-postgres-backup": {"task": "x", "schedule": crontab(hour=3, minute=0)}}
    rows = system_monitor.scheduled_tasks(entries, NOW)
    assert rows[0]["label"] == "النسخة الاحتياطية اليومية"
    # 03:00 UTC is 06:00 in Riyadh; NOW is 09:00 UTC, so the next 03:00 is the next day
    assert rows[0]["next_run"] == "2026/12/21 · 06:00"


def test_a_fixed_interval_is_not_guessed():
    entries = {"enqueue-due-sources-every-minute": {"task": "x", "schedule": 60.0},
               "daily-deadline-check": {"task": "y", "schedule": 86400.0},
               "unlisted-task": {"task": "z", "schedule": 300.0}}
    rows = system_monitor.scheduled_tasks(entries, NOW)
    assert {row["next_run"] for row in rows} == {"غير محدد"}
    assert [row["label"] for row in rows][2] == "مهمة مجدولة", "an unlisted task shows no technical name"


def test_the_real_schedule_shows_not_set_for_every_task():
    from app.celery_app import celery_app
    rows = system_monitor.scheduled_tasks(dict(celery_app.conf.beat_schedule), NOW)
    assert rows and all(row["next_run"] == "غير محدد" for row in rows)
    assert all(not any(ch.isascii() and ch.isalpha() for ch in row["label"]) for row in rows)


# ---- 4. the seed does not move IT's start page

def test_it_start_page_is_not_a_seed_move():
    assert all(move["role"] != "it" for move in landing.LANDING_MOVES)


def test_the_seed_plan_never_changes_it_start_page(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        from app.strategy import write_envelope
        write_envelope(db, landing.LANDING_KEY, {"roles": {"it": {"page": "admin", "fallback": None}}},
                       actor_id=None, event="TEST_LANDING")
        db.commit()
    with factory() as db:
        items = [i for i in landing.seed_landing_plan(db) if i["target"] == "role_landing:it"]
    assert all(item["action"] in ("skip",) for item in items), "the stored choice is kept, never moved by the seed"
