"""Bot-challenge pages are blocked, never read as data. Detection only: nothing here solves or evades a challenge."""
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from app.adapters import ADAPTERS, ModonAdapter, SourceBlocked, challenge_guard_hooks, is_bot_challenge

FIX = Path(__file__).parent / "fixtures" / "bot_challenge"
TSPD = (FIX / "tspd_challenge.html").read_text(encoding="utf-8")
REJECTED = (FIX / "request_rejected.html").read_text(encoding="utf-8")
NORMAL = (FIX / "normal_page.html").read_text(encoding="utf-8")


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), event_hooks=challenge_guard_hooks(), follow_redirects=True)


def _html(body, status=200):
    return lambda request: httpx.Response(status, text=body, headers={"content-type": "text/html; charset=utf-8"})


def test_detector_recognises_tspd_and_rejected_pages_and_not_a_normal_page():
    assert is_bot_challenge(TSPD) is True
    assert is_bot_challenge(REJECTED) is True
    assert is_bot_challenge(NORMAL) is False
    assert is_bot_challenge("") is False and is_bot_challenge(None) is False


def test_a_tspd_page_served_with_http_200_raises_source_blocked():
    async def run():
        async with _client(_html(TSPD, 200)) as client:
            await client.get("https://example.test/listing")
    with pytest.raises(SourceBlocked, match="bot-challenge"):
        asyncio.run(run())


def test_a_request_rejected_page_with_http_403_raises_source_blocked():
    async def run():
        async with _client(_html(REJECTED, 403)) as client:
            await client.get("https://example.test/listing")
    with pytest.raises(SourceBlocked, match="bot-challenge"):
        asyncio.run(run())


def test_a_normal_page_passes_through_unchanged():
    async def run():
        async with _client(_html(NORMAL, 200)) as client:
            return (await client.get("https://example.test/listing")).text
    assert "فرص استثمارية" in asyncio.run(run())


def test_a_pdf_is_never_scanned_even_if_its_bytes_look_like_a_challenge():
    def handler(request):
        return httpx.Response(200, content=b"%PDF-1.4 /TSPD/ TSPD_101", headers={"content-type": "application/pdf"})
    async def run():
        async with _client(handler) as client:
            return (await client.get("https://example.test/booklet.pdf")).content
    assert asyncio.run(run()).startswith(b"%PDF")


def test_modon_with_a_challenge_on_its_first_page_is_blocked_not_a_generic_error():
    with pytest.raises(SourceBlocked, match="bot-challenge"):
        asyncio.run(ModonAdapter().fetch(_client(_html(TSPD, 200))))


def test_modon_bare_403_or_429_is_blocked_too():
    for status in (403, 429):
        with pytest.raises(SourceBlocked, match="blocked"):
            asyncio.run(ModonAdapter().fetch(_client(_html("", status))))


@pytest.mark.parametrize("key", sorted(ADAPTERS))
def test_every_registered_adapter_refuses_a_challenge_page(key):
    """Whatever an adapter fetches first, a challenge page must end as SourceBlocked, never as 0 records."""
    adapter = ADAPTERS[key]()
    async def run():
        async with _client(_html(TSPD, 200)) as client:
            return await adapter.fetch(client)
    with pytest.raises(SourceBlocked):
        asyncio.run(run())


# ---- the words alone never trigger a block: only a real challenge or short error page does ----------------------

ARTICLE_WITH_THE_WORDS = (
    "<!doctype html><html dir=\"rtl\"><head><title>أخبار الاستثمار</title></head><body><main>"
    "<h1>تحليل قضايا الوصول</h1>"
    "<p>في تقرير هذا الأسبوع ظهرت عبارة Access Denied في سجلات الخادم، وكتبت بعض المواقع رسالة Request Rejected "
    "عند انقطاع الاتصال، بينما تشرح المقالة كيف تُعالج هذه الحالات داخلياً.</p>"
    "<p>وتأتي هذه المعلومات ضمن ملف طويل عن فرص الاستثمار في منطقة الأحساء وعن مشاريع القطاع الخاص.</p>"
    + "<p>" + ("نص عام عن المشاريع والفرص الاستثمارية في المنطقة. " * 150) + "</p>"
    + "<p>وقد ورد في أحد التقارير أن the requested URL was rejected في سياق شرح الأخطاء.</p>"
    "</main></body></html>"
)


def test_a_normal_page_that_mentions_access_denied_and_request_rejected_is_not_blocked():
    assert is_bot_challenge(ARTICLE_WITH_THE_WORDS) is False


def test_a_short_paragraph_with_access_denied_text_is_not_blocked():
    body = "<html><head><title>المؤسسة</title></head><body><p>Access Denied</p><p>Request Rejected</p></body></html>"
    assert is_bot_challenge(body) is False


def test_a_long_article_quoting_the_reject_sentence_is_not_blocked():
    assert len(ARTICLE_WITH_THE_WORDS) > 5000 and "requested URL was rejected" in ARTICLE_WITH_THE_WORDS
    assert is_bot_challenge(ARTICLE_WITH_THE_WORDS) is False


def test_a_real_access_denied_error_title_is_blocked():
    body = "<html><head><title>Access Denied</title></head><body><h1>Access Denied</h1></body></html>"
    assert is_bot_challenge(body) is True


def test_a_real_short_reject_page_with_the_known_sentence_is_blocked():
    body = "<html><body><p>The requested URL was rejected. Please consult with your administrator.</p></body></html>"
    assert is_bot_challenge(body) is True


def test_a_normal_page_through_the_http_hook_is_not_blocked():
    async def run():
        async with _client(_html(ARTICLE_WITH_THE_WORDS, 200)) as client:
            return (await client.get("https://example.test/news")).status_code
    assert asyncio.run(run()) == 200
