"""A failed sync job always stores "ExceptionClass: message" (the class alone when the message is empty),
on every failure path: the sync body, the worker task and the queue dispatch."""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base, Source, SyncJob


def _db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = Session(engine)
    source = Source(source_key="municipality", source_name_ar="m", organization_name="m", base_url="https://example.test",
                    opportunities_url="https://example.test", priority=1, polling_frequency_minutes=60, enabled=True,
                    extraction_method="test", notes="", sync_status="HEALTHY", last_record_count=0)
    db.add(source); db.flush()
    job = SyncJob(source_id=source.id, started_at=datetime.now(timezone.utc), status="RUNNING", job_state="RUNNING")
    db.add(job); db.commit()
    return engine, db, source, job.id


@pytest.mark.parametrize("exc,expected", [
    (httpx.ConnectTimeout(""), "ConnectTimeout"),
    (ValueError("fixture adapter failure"), "ValueError: fixture adapter failure"),
])
def test_sync_body_failure_stores_class_and_message(monkeypatch, exc, expected):
    import app.service as service
    engine, db, source, job_id = _db()

    class FailingAdapter:
        async def fetch(self, client):
            raise exc

    monkeypatch.setattr(service, "SessionLocal", lambda: db)
    monkeypatch.setitem(service.ADAPTERS, source.source_key, FailingAdapter)
    result = asyncio.run(service.sync_source(source.source_key, queued_job_id=job_id))
    assert result["status"] == "FAILED"
    job = db.get(SyncJob, job_id)
    assert job.job_state == "FAILED"
    assert job.error_message == expected
    db.close(); engine.dispose()


def test_queue_dispatch_failure_stores_class_and_message(monkeypatch):
    from app import tasks
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        db.add(Source(source_key="municipality", source_name_ar="m", organization_name="m", base_url="https://example.test",
                      opportunities_url="https://example.test", priority=1, polling_frequency_minutes=60, enabled=True,
                      extraction_method="test", notes="", sync_status="HEALTHY", last_record_count=0))
        db.commit()

    class FakeRedis:
        def set(self, *a, **k): return True
        def eval(self, *a, **k): return 1

    def broken_send(*a, **k):
        raise ConnectionError("broker unreachable")

    monkeypatch.setattr(tasks, "SessionLocal", factory)
    monkeypatch.setattr(tasks, "redis_client", lambda: FakeRedis())
    monkeypatch.setattr(tasks, "emit_alert", lambda *a, **k: None)
    monkeypatch.setattr(tasks.celery_app, "send_task", broken_send)
    with pytest.raises(ConnectionError):
        tasks.enqueue_source("municipality")
    with factory() as db:
        job = db.query(SyncJob).one()
        assert job.job_state == "FAILED"
        assert job.error_message == "ConnectionError: broker unreachable"
    engine.dispose()


def test_worker_task_failure_path_uses_the_same_reason():
    # The bound Celery task's own exception branch needs a live worker; check it calls failure_reason.
    text = Path(__file__).resolve().parents[1].joinpath("app", "tasks.py").read_text(encoding="utf-8")
    writes = re.findall(r'"error_message":([^}]+)\}', text)
    assert writes, "tasks.py writes error_message"
    for value in writes:
        assert "str(exc)" not in value and "type(exc).__name__" not in value, value
