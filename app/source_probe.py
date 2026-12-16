"""Read-only source probe (2026-12-08): fetch and parse each enabled source exactly as the sync does, write nothing.

    python -m sharakat_runtime probe-sources [--source KEY ...] --out <dir>

For each source it reports the HTTP status, the final URL, the network / TLS error class, the records parsed and
kept in Al-Ahsa scope, parser warnings and up to three sample records, and classifies the source:

  OK              records parsed and kept, no error
  BLOCKED_OR_GEO  403/401/407/429/451/503, timeout, connect or TLS failure, or a "suspended" / WAF page
  PARSER_BROKEN   the page loaded (or the adapter ran) but 0 records came out, or the adapter raised while parsing
  CONFIG_ERROR    no adapter for the key, or a source URL that is not http(s)
  PROBE_ONLY      a reachability-only source ("بحاجة لإعداد"): by design it never returns records

The probe never calls the sync, never opens a write session and never touches the lifecycle, so it cannot change
any row. Sources run one at a time with a short pause between them.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import ssl
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import httpx

BLOCKED_STATUS = {401, 403, 407, 429, 451, 503}
BLOCK_MARKERS = ("suspendedpage", "suspended", "access denied", "request rejected", "request blocked",
                 "attention required", "cloudflare")
POLITE_PAUSE_SECONDS = 1.5
SAMPLE_BUDGET_BYTES = 2_000_000   # per source, for --save-samples
_ACTIVE: dict = {"recorder": None}
CLASSES = ("OK", "BLOCKED_OR_GEO", "PARSER_BROKEN", "CONFIG_ERROR", "PROBE_ONLY", "NO_IN_SCOPE")
# Adapter counters for items that were parsed and then filtered out (not Al-Ahsa, expired, no investment term).
FILTERED_METRICS = {"not_ahsa", "watchlist_not_ahsa", "no_investment_term", "expired_skipped"}


@dataclass
class ProbeResult:
    source_key: str
    classification: str = "PARSER_BROKEN"
    reason: str = ""
    configured_url: str = ""
    final_url: str = ""
    http_status: int | None = None
    error_class: str | None = None
    pages_fetched: int = 0
    records_parsed: int = 0
    records_in_scope: int = 0
    rejected_records: int = 0
    location_reviews: int = 0
    warnings: list = field(default_factory=list)
    samples: list = field(default_factory=list)
    duration_seconds: float = 0.0
    metrics: dict = field(default_factory=dict)


class SampleRecorder:
    """Keeps the raw responses of one source (first ones, up to SAMPLE_BUDGET_BYTES) for a live parser check.

    Only the body is kept, as received, plus the URL, status, content type and SHA-256. No request or response
    headers and no cookies are written. The manifest carries the probe result next to the saved files.
    """

    def __init__(self, directory: Path, source_key: str, budget: int = SAMPLE_BUDGET_BYTES):
        self.dir = directory / source_key
        self.budget = budget
        self.used = 0
        self.entries: list[dict] = []

    def _save(self, url, status, content_type, body: bytes, kind: str) -> None:
        index = len(self.entries) + 1
        if self.used >= self.budget:
            self.entries.append({"url": url, "status": status, "kind": kind, "skipped": "budget reached"})
            return
        chunk = body[: self.budget - self.used]
        ctype = (content_type or "").lower()
        ext = ".json" if "json" in ctype else ".html" if ("html" in ctype or kind == "browser") else ".bin"
        self.dir.mkdir(parents=True, exist_ok=True)
        name = f"{index:02d}{ext}"
        (self.dir / name).write_bytes(chunk)
        self.used += len(chunk)
        self.entries.append({"file": name, "url": url, "status": status, "content_type": content_type,
                             "kind": kind, "bytes": len(body), "saved_bytes": len(chunk),
                             "truncated": len(chunk) < len(body), "sha256": hashlib.sha256(body).hexdigest()})

    async def hook(self, response) -> None:
        await response.aread()
        self._save(str(response.request.url), response.status_code, response.headers.get("content-type", ""),
                   response.content, "http")

    def browser(self, url: str, html: str) -> None:
        self._save(url, None, "text/html", html.encode("utf-8"), "browser")

    def write_manifest(self, result) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        payload = {"result": result.__dict__, "requests": self.entries, "saved_bytes": self.used}
        (self.dir / "manifest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def classify_error(error: BaseException) -> tuple[str, int | None]:
    """Map an exception raised while fetching to (error_class, http_status). Pure: used by the tests."""
    if type(error).__name__ == "SourceBlocked":
        # 2026-12-08: adapters raise SourceBlocked for a 401/403/429 or a robots.txt disallow: an access restriction,
        # not a parser failure.
        return "BLOCKED_SOURCE", None
    if isinstance(error, httpx.HTTPStatusError):
        return "HTTP_STATUS", error.response.status_code
    if isinstance(error, httpx.TimeoutException):
        return "TIMEOUT", None
    if isinstance(error, ssl.SSLError) or (isinstance(error, httpx.ConnectError) and "ssl" in str(error).lower()):
        return "TLS", None
    if isinstance(error, httpx.ConnectError):
        return "CONNECT", None
    if isinstance(error, httpx.HTTPError):
        return type(error).__name__, None
    message = str(error)
    match = re.search(r"\b([1-5]\d\d) (?:Forbidden|Unauthorized|Too Many|Unavailable|Not Found|Internal|Bad|Gone|"
                      r"Service|Proxy|Request|Method|Client|Server|Payment|Locked|Gateway|Precondition|Length|Range)", message)
    if match or "Client error" in message or "Server error" in message:
        code = re.search(r"\b([1-5]\d\d)\b", message)
        return "HTTP_STATUS", int(code.group(1)) if code else None
    return "ADAPTER_EXCEPTION", None


def normalize_page_error(name: str | None) -> str | None:
    """Map a page-level error name recorded by a probe-only adapter onto the same classes as a raised error."""
    if not name:
        return None
    if "Timeout" in name:
        return "TIMEOUT"
    if name in ("ConnectError", "ConnectTimeout"):
        return "CONNECT"
    if "SSL" in name or "Certificate" in name:
        return "TLS"
    return name


def is_blocked_page(final_url: str, body_sample: str) -> bool:
    lowered = (final_url or "").lower()
    if any(marker in lowered for marker in BLOCK_MARKERS):
        return True
    return any(marker in (body_sample or "").lower() for marker in BLOCK_MARKERS)


def classify(*, configured_url: str, has_adapter: bool, probe_only: bool, error_class: str | None,
             http_status: int | None, records_parsed: int, blocked_page: bool, reason_hint: str = "",
             filtered_out: int = 0, coverage_limited: bool = False) -> tuple[str, str]:
    """Pure classification rule (order matters). Returns (class, reason)."""
    if not has_adapter:
        return "CONFIG_ERROR", "no adapter is registered for this source key"
    parsed = urlparse(configured_url or "")
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return "CONFIG_ERROR", "the configured source URL is missing or is not http(s)"
    if error_class in ("TIMEOUT", "CONNECT", "TLS", "BLOCKED_SOURCE"):
        return "BLOCKED_OR_GEO", f"network {error_class} failure (blocked, geo-restricted or unreachable from this network)"
    if http_status in BLOCKED_STATUS:
        return "BLOCKED_OR_GEO", f"HTTP {http_status} (access restricted)"
    if blocked_page:
        return "BLOCKED_OR_GEO", "the page is a suspended / WAF / access-denied page"
    if probe_only:
        if error_class is None and (http_status in (None, 200)):
            return "PROBE_ONLY", "reachability only: this source has no opportunity parser yet"
        return "PROBE_ONLY", reason_hint or f"reachability only; HTTP {http_status}"
    if error_class == "ADAPTER_EXCEPTION":
        return "PARSER_BROKEN", reason_hint or "the adapter raised while fetching or parsing"
    if error_class == "HTTP_STATUS":
        return "BLOCKED_OR_GEO", f"HTTP {http_status} from the source"
    if records_parsed == 0 and coverage_limited:
        return "PROBE_ONLY", "the public page has no itemized opportunity listing (coverage limited)"
    if records_parsed == 0 and filtered_out > 0:
        return "NO_IN_SCOPE", f"the listing parsed; {filtered_out} item(s) were all outside Al-Ahsa scope, expired or not investment"
    if records_parsed == 0:
        return "PARSER_BROKEN", reason_hint or "the source responded but 0 records were parsed"
    return "OK", "records parsed"


def _sample(raw) -> dict:
    return {"title": (getattr(raw, "title", "") or "")[:120], "reference": getattr(raw, "reference", None),
            "location": getattr(raw, "location", None)}


async def probe_source(source_key: str, configured_url: str, *, timeout, verify_ctx_for, recorder=None) -> ProbeResult:
    from . import adapters as _adapters
    started = time.monotonic()
    result = ProbeResult(source_key=source_key, configured_url=configured_url or "")
    adapter_cls = _adapters.ADAPTERS.get(source_key)
    probe_only = bool(adapter_cls and getattr(adapter_cls, "__mro__", None)
                      and any(base.__name__ == "ProbeOnlyAdapter" for base in adapter_cls.__mro__))
    if adapter_cls is None:
        result.classification, result.reason = classify(configured_url=configured_url, has_adapter=False,
            probe_only=False, error_class=None, http_status=None, records_parsed=0, blocked_page=False)
        result.duration_seconds = round(time.monotonic() - started, 2)
        return result
    adapter = adapter_cls()
    error_class = http_status = None
    records, pages = [], 0
    peeks: list[tuple[int | None, str]] = []      # first responses: status and text head, for block detection

    async def peek(response) -> None:
        await response.aread()
        if len(peeks) < 5:
            peeks.append((response.status_code, response.content[:4000].decode("utf-8", "replace")))
    try:
        _ACTIVE["recorder"] = recorder
        from .adapters import challenge_guard_hooks
        hooks = {"response": challenge_guard_hooks()["response"] + [peek] + ([recorder.hook] if recorder else [])}
        async with httpx.AsyncClient(timeout=timeout, verify=verify_ctx_for(source_key), follow_redirects=True,
                                     limits=httpx.Limits(max_connections=4), event_hooks=hooks) as client:
            records, pages = await adapter.fetch(client)
    except Exception as error:  # noqa: BLE001 - the probe reports every failure class
        error_class, http_status = classify_error(error)
        result.reason = f"{type(error).__name__}: {str(error)[:200]}"
    finally:
        _ACTIVE["recorder"] = None
    metrics = getattr(adapter, "metrics", {}) or {}
    result.pages_fetched = int(pages or 0)
    result.records_parsed = len(records or [])
    result.records_in_scope = len(records or [])
    result.rejected_records = int(metrics.get("rejected_records") or 0)
    result.location_reviews = len(getattr(adapter, "location_reviews", []) or [])
    result.samples = [_sample(raw) for raw in (records or [])[:3]]
    for page in metrics.get("pages", []) if isinstance(metrics.get("pages"), list) else []:
        if page.get("http_status") and http_status is None:
            http_status = page.get("http_status")
        if page.get("error") and error_class is None:
            error_class = normalize_page_error(page.get("error"))
    result.metrics = {k: v for k, v in metrics.items() if k != "pages"}
    if "source_total_reported" in metrics:
        result.warnings.append(f"reported total {metrics.get('source_total_reported')}")
    result.final_url = str(metrics.get("final_url") or (metrics.get("pages") or [{}])[0].get("url") or configured_url)
    result.http_status = http_status
    result.error_class = error_class
    # Only the primary (first) response decides a block: later detail-page 403s do not make the source blocked.
    first_status, first_text = peeks[0] if peeks else (None, "")
    blocked = is_blocked_page(result.final_url, first_text)
    if http_status is None and first_status in BLOCKED_STATUS:
        http_status = first_status                 # the primary response itself was refused
        result.http_status = http_status
    filtered = sum(int(v) for k, v in metrics.items()
                   if str(k).lower() in FILTERED_METRICS and isinstance(v, (int, float)))
    coverage_limited = str(metrics.get("coverage_status", "")).upper() == "PUBLIC_COVERAGE_LIMITED"
    result.classification, reason = classify(configured_url=configured_url, has_adapter=True, probe_only=probe_only,
        error_class=error_class, http_status=http_status, records_parsed=result.records_parsed,
        blocked_page=blocked, reason_hint=result.reason, filtered_out=filtered, coverage_limited=coverage_limited)
    result.reason = reason if not result.reason or result.classification == "OK" else f"{reason}; {result.reason}"
    result.duration_seconds = round(time.monotonic() - started, 2)
    if recorder is not None:
        recorder.write_manifest(result)
    return result


def _source_urls() -> dict[str, str]:
    from .database import SessionLocal
    from .models import Source
    from sqlalchemy import select
    with SessionLocal() as db:
        return {s.source_key: (s.opportunities_url or s.base_url or "") for s in db.scalars(
            select(Source).where(Source.enabled.is_(True)).order_by(Source.priority)).all()}


async def probe_all(keys: list[str] | None = None, save_samples: Path | None = None) -> list[ProbeResult]:
    from .http_timeouts import SOURCE_HTTP_TIMEOUT
    from .tls import create_source_ssl_context
    from . import adapters as _adapters  # import order: adapters first (it imports new_source_adapters)
    from . import new_source_adapters as nsa
    urls = _source_urls()
    chosen = [k for k in urls if not keys or k in keys]
    original_dom = getattr(nsa, "chrome_dump_dom", None)
    if save_samples is not None and original_dom is not None:
        def recording_dom(url: str) -> str:
            html = original_dom(url)
            if _ACTIVE["recorder"] is not None:
                _ACTIVE["recorder"].browser(url, html)
            return html
        nsa.chrome_dump_dom = recording_dom          # browser-rendered list pages are recorded too
    results = []
    try:
        for index, key in enumerate(chosen):
            if index:
                await asyncio.sleep(POLITE_PAUSE_SECONDS)
            recorder = SampleRecorder(save_samples, key) if save_samples is not None else None
            results.append(await probe_source(key, urls[key], timeout=SOURCE_HTTP_TIMEOUT,
                                              verify_ctx_for=create_source_ssl_context, recorder=recorder))
    finally:
        if original_dom is not None:
            nsa.chrome_dump_dom = original_dom
    return results


def write_outputs(results: list[ProbeResult], out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    payload = {"generated_by": "probe-sources (read-only)", "results": [r.__dict__ for r in results]}
    (out / "probe.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    sheet.title = "probe"
    sheet.sheet_view.rightToLeft = True
    headers = ["source", "class", "reason", "http", "error", "pages", "records", "in scope", "rejected", "location reviews",
               "final url", "seconds", "sample 1", "sample 2", "sample 3"]
    sheet.append(headers)
    for r in results:
        samples = [f"{s['title']} | {s['reference']} | {s['location']}" for s in r.samples] + [""] * 3
        sheet.append([r.source_key, r.classification, r.reason, r.http_status, r.error_class, r.pages_fetched,
                      r.records_parsed, r.records_in_scope, r.rejected_records, r.location_reviews, r.final_url,
                      r.duration_seconds, samples[0], samples[1], samples[2]])
    book.save(out / "probe.xlsx")
    counts = {c: sum(1 for r in results if r.classification == c) for c in CLASSES}
    return {"out": str(out), "counts": counts, "json": str(out / "probe.json"), "xlsx": str(out / "probe.xlsx")}


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="probe-sources", description="Read-only source probe; writes nothing to the DB.")
    parser.add_argument("--source", action="append", default=[], help="source key (repeatable); default all enabled")
    parser.add_argument("--out", required=True, help="output directory outside the repository")
    parser.add_argument("--save-samples", help="also save each source's raw responses (<=2 MB each) and manifest here")
    args = parser.parse_args(argv)
    samples = Path(args.save_samples) if args.save_samples else None
    results = asyncio.run(probe_all(args.source or None, save_samples=samples))
    summary = write_outputs(results, Path(args.out))
    if samples is not None:
        summary["samples"] = str(samples)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
