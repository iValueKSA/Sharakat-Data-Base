"""Read-only source probe (app/source_probe.py): classification rules, error mapping, and zero DB writes."""
from __future__ import annotations

import ssl
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import adapters as adapters_mod
from app import source_probe as sp
from app.adapters import RawOpportunity
from app.models import Base, Opportunity, Source, SourceOpportunity, SyncJob

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)


def _response(status: int, url: str = "https://src.test/") -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("GET", url))


# ----------------------------------------------------------------- error mapping

@pytest.mark.parametrize("error,expected", [
    (httpx.HTTPStatusError("x", request=httpx.Request("GET", "https://a.test"), response=_response(403)), ("HTTP_STATUS", 403)),
    (httpx.ReadTimeout("slow"), ("TIMEOUT", None)),
    (httpx.ConnectTimeout("slow"), ("TIMEOUT", None)),
    (httpx.ConnectError("refused"), ("CONNECT", None)),
    (httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] ssl error"), ("TLS", None)),
    (ssl.SSLError("bad cert"), ("TLS", None)),
    (RuntimeError("Al-Ahsa source request failed after retries: Client error '403 Forbidden' for url 'https://a.test'"),
     ("HTTP_STATUS", 403)),
    (ValueError("unexpected layout"), ("ADAPTER_EXCEPTION", None)),
])
def test_classify_error(error, expected):
    assert sp.classify_error(error) == expected


class SourceBlocked(RuntimeError):
    """Same name as app.adapters.SourceBlocked: the probe matches by name so it does not import the adapters."""


def test_source_blocked_is_an_access_restriction_not_a_parser_failure():
    error = SourceBlocked("AHDA sitemap returned HTTP 403")
    assert sp.classify_error(error) == ("BLOCKED_SOURCE", None)
    assert _classify(error_class="BLOCKED_SOURCE", http_status=None, records_parsed=0) == "BLOCKED_OR_GEO"


def test_save_samples_records_bodies_budget_and_no_headers(tmp_path):
    import asyncio as _asyncio
    recorder = sp.SampleRecorder(tmp_path, "fixture-ok", budget=10)

    class _Req:
        url = "https://src.test/list?page=1"

    class _Resp:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8", "set-cookie": "sid=secret"}
        request = _Req()
        content = b"<html>abcdefghij</html>"

        async def aread(self):
            return None

    _asyncio.run(recorder.hook(_Resp()))
    recorder.write_manifest(sp.ProbeResult(source_key="fixture-ok", classification="OK"))
    saved = (tmp_path / "fixture-ok" / "01.html").read_bytes()
    assert saved == b"<html>abcd"                     # cut at the 10-byte budget
    manifest = (tmp_path / "fixture-ok" / "manifest.json").read_text(encoding="utf-8")
    assert "secret" not in manifest and "set-cookie" not in manifest
    assert '"truncated": true' in manifest and '"classification": "OK"' in manifest


def test_page_error_names_are_normalized():
    assert sp.normalize_page_error("ReadTimeout") == "TIMEOUT"
    assert sp.normalize_page_error("ConnectError") == "CONNECT"
    assert sp.normalize_page_error(None) is None


# ----------------------------------------------------------------- classification rules

def _classify(**overrides):
    base = dict(configured_url="https://src.test/list", has_adapter=True, probe_only=False, error_class=None,
                http_status=200, records_parsed=5, blocked_page=False)
    base.update(overrides)
    return sp.classify(**base)[0]


@pytest.mark.parametrize("overrides,expected", [
    ({"has_adapter": False}, "CONFIG_ERROR"),
    ({"configured_url": "ftp://x.test"}, "CONFIG_ERROR"),
    ({"configured_url": ""}, "CONFIG_ERROR"),
    ({"error_class": "TIMEOUT", "http_status": None, "records_parsed": 0}, "BLOCKED_OR_GEO"),
    ({"error_class": "TLS", "http_status": None, "records_parsed": 0}, "BLOCKED_OR_GEO"),
    ({"http_status": 403, "records_parsed": 0}, "BLOCKED_OR_GEO"),
    ({"http_status": 451, "records_parsed": 0}, "BLOCKED_OR_GEO"),
    ({"http_status": 200, "blocked_page": True, "records_parsed": 0}, "BLOCKED_OR_GEO"),
    ({"probe_only": True, "records_parsed": 0}, "PROBE_ONLY"),
    ({"probe_only": True, "http_status": 403, "records_parsed": 0}, "BLOCKED_OR_GEO"),
    ({"error_class": "ADAPTER_EXCEPTION", "http_status": None, "records_parsed": 0}, "PARSER_BROKEN"),
    ({"http_status": 200, "records_parsed": 0}, "PARSER_BROKEN"),
    ({"http_status": 200, "records_parsed": 3}, "OK"),
    ({"http_status": 200, "records_parsed": 0, "filtered_out": 4}, "NO_IN_SCOPE"),
    ({"http_status": 200, "records_parsed": 0, "coverage_limited": True}, "PROBE_ONLY"),
    ({"http_status": 200, "records_parsed": 0, "filtered_out": 4, "blocked_page": True}, "BLOCKED_OR_GEO"),
])
def test_classification_rules(overrides, expected):
    assert _classify(**overrides) == expected


def test_suspended_and_waf_pages_are_detected():
    assert sp.is_blocked_page("https://alahsa-opportunities.com/cgi-sys/suspendedpage.cgi", "")
    assert sp.is_blocked_page("https://x.test/", "<title>Access Denied</title>")
    assert sp.is_blocked_page("https://x.test/", "Attention Required! | Cloudflare")
    assert not sp.is_blocked_page("https://x.test/list", "<h1>Opportunities</h1>")


# ----------------------------------------------------------------- probe run: fixtures, zero DB writes

class _Okay(adapters_mod.BaseSourceAdapter if hasattr(adapters_mod, "BaseSourceAdapter") else object):
    key = "fixture-ok"

    def __init__(self):
        self.metrics = {"rejected_records": 1}
        self.location_reviews = []

    async def fetch(self, client):
        return [RawOpportunity(external_id="F-1", title="تأجير موقع حديقة", url="https://src.test/1",
                               location="الأحساء", reference="R-1"),
                RawOpportunity(external_id="F-2", title="مستودع لوجستي", url="https://src.test/2", location="الهفوف")], 1


class _Blocked:
    key = "fixture-blocked"
    metrics = {}

    async def fetch(self, client):
        raise httpx.ConnectTimeout("no route from this network")


class _Broken:
    key = "fixture-broken"
    metrics = {}

    async def fetch(self, client):
        return [], 1


class _Crashing:
    key = "fixture-crash"
    metrics = {}

    async def fetch(self, client):
        raise KeyError("layout changed")


def _probe_only_class():
    from app.new_source_adapters import ProbeOnlyAdapter
    return type("ProbeFixture", (ProbeOnlyAdapter,), {"key": "fixture-probe", "entry_urls": ()})


@pytest.fixture
def db_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as db:
        for key in ("fixture-ok", "fixture-blocked", "fixture-broken", "fixture-crash", "fixture-probe", "fixture-missing"):
            db.add(Source(source_key=key, source_name_ar=key, organization_name=key, base_url="https://src.test",
                          opportunities_url="https://src.test/list" if key != "fixture-missing" else "ftp://bad",
                          enabled=True, polling_frequency_minutes=360, missing_confirmation_threshold=3))
    yield factory
    engine.dispose()


def _row_counts(factory) -> dict:
    with factory() as db:
        return {model.__tablename__: db.scalar(select(func.count()).select_from(model.__table__))
                for model in (Source, Opportunity, SourceOpportunity, SyncJob)}


def test_probe_writes_nothing_and_classifies_fixtures(db_factory, monkeypatch, tmp_path):
    monkeypatch.setattr(sp, "POLITE_PAUSE_SECONDS", 0)
    monkeypatch.setattr("app.database.SessionLocal", db_factory)
    fixtures = {"fixture-ok": _Okay, "fixture-blocked": _Blocked, "fixture-broken": _Broken,
                "fixture-crash": _Crashing, "fixture-probe": _probe_only_class()}
    monkeypatch.setattr(adapters_mod, "ADAPTERS", {**adapters_mod.ADAPTERS, **fixtures})
    before = _row_counts(db_factory)

    results = {r.source_key: r for r in __import__("asyncio").run(sp.probe_all())}

    assert _row_counts(db_factory) == before, "the probe must not write to any table"
    assert results["fixture-ok"].classification == "OK" and results["fixture-ok"].records_parsed == 2
    assert results["fixture-ok"].records_in_scope == 2 and results["fixture-ok"].rejected_records == 1
    assert results["fixture-ok"].samples[0]["reference"] == "R-1"
    assert results["fixture-blocked"].classification == "BLOCKED_OR_GEO"
    assert results["fixture-broken"].classification == "PARSER_BROKEN"
    assert results["fixture-crash"].classification == "PARSER_BROKEN"
    assert results["fixture-probe"].classification == "PROBE_ONLY"
    assert results["fixture-missing"].classification == "CONFIG_ERROR"

    summary = sp.write_outputs(list(results.values()), tmp_path / "probe-out")
    assert summary["counts"]["OK"] == 1 and summary["counts"]["BLOCKED_OR_GEO"] == 1
    assert (tmp_path / "probe-out" / "probe.json").exists() and (tmp_path / "probe-out" / "probe.xlsx").exists()
