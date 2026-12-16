"""tbc-estithmar parser and adapter, from the saved listing sample (no network)."""
import asyncio
import re
from pathlib import Path

import pytest

from app.adapters import SourceBlocked
from app.tbc_estithmar import (TBC_KEY, TBC_LIST_URL, TbcEstithmarAdapter, in_scope, parse_area, parse_coordinate,
                               parse_date, parse_listing, title_for, to_raw)

SAMPLE = Path(__file__).parent / "fixtures" / "tbc_estithmar" / "listing_sample.html"
HTML = SAMPLE.read_text(encoding="utf-8")


def _cards():
    return parse_listing(HTML)


def _with_city(html: str, index: int, city: str) -> str:
    """A test-only copy of the sample where one card's city tag is replaced (the sample has no Al-Ahsa card)."""
    pattern = re.compile(rf'(id="ContentPlaceHolder1_repeaterCards_Label2_{index}">)[^<]*(</span>)')
    out, count = pattern.subn(rf"\g<1>{city}\g<2>", html)
    assert count == 1
    return out


class _Response:
    def __init__(self, status, text=""):
        self.status_code = status
        self.text = text


class _Client:
    """Answers robots.txt with 404 (no rules) and the listing with the given response."""

    def __init__(self, listing):
        self.listing = listing

    async def get(self, url, **_kwargs):
        if url.endswith("/robots.txt"):
            return _Response(404)
        return self.listing


def _run(client):
    return asyncio.run(TbcEstithmarAdapter().fetch(client))


# ---------------------------------------------------------------- every field of the listing

def test_the_sample_has_48_cards_with_unique_asset_codes():
    cards = _cards()
    assert len(cards) == 48
    assert len({c["asset_code"] for c in cards}) == 48


def test_card_0_fields_match_the_booklet_sample():
    card = _cards()[0]
    assert card["asset_code"] == "BSH-L-(2025-INVT-K-007)-1"
    assert card["city"] == "بيشة"
    assert card["category"] == "أرض فضاء"
    assert card["asset_type"] == "أرض تعليمية"
    assert card["district"] == "مخطط جنوب المدينة"
    assert card["usage"] == "تعليمي"
    assert card["area_m2"] == 17400
    assert card["open_date"] == "2026-12-01"
    assert card["close_date"] == "2026-12-31"
    assert card["source_asset_id"] == "2313"
    assert card["latitude"] == pytest.approx(19.974302)
    assert card["longitude"] == pytest.approx(42.594465)


def test_the_booklet_is_a_postback_target_never_a_url():
    card = _cards()[0]
    assert card["booklet_postback"] == "ctl00$ContentPlaceHolder1$repeaterCards$ctl00$lnkDownload"
    record = to_raw(card)
    assert record.url == TBC_LIST_URL
    assert "http" not in str(record.raw["booklet_postback"])


def test_the_countdown_text_is_kept_in_raw_only_and_never_as_a_description():
    record = to_raw(_cards()[0])
    assert record.raw["duration_text"] == "سوف تنتهي في غضون 15 يوماً"
    assert record.description is None


def test_title_is_built_from_the_card_words_only():
    assert title_for(_cards()[0]) == "أرض فضاء - أرض تعليمية - مخطط جنوب المدينة"


# ---------------------------------------------------------------- parsing helpers

@pytest.mark.parametrize("raw,expected", [("31-12-2026", "2026-12-31"), ("01-12-2026", "2026-12-01"),
                                          ("31-02-2026", None), ("2026-12-31", None), ("", None)])
def test_dates_are_parsed_as_day_month_year_and_invalid_dates_are_not_guessed(raw, expected):
    assert parse_date(raw) == expected


def test_area_keeps_the_square_metres_as_a_number():
    assert parse_area("17400") == 17400
    assert parse_area("") is None


def test_coordinates_outside_saudi_arabia_are_refused():
    assert parse_coordinate("19.974302", "lat") == pytest.approx(19.974302)
    assert parse_coordinate("42.594465", "lat") is None      # swapped pair
    assert parse_coordinate("", "lon") is None


def test_the_card_with_no_coordinates_has_none_and_still_parses():
    cards = _cards()
    missing = [c for c in cards if c["latitude"] is None]
    assert len(missing) == 1
    assert missing[0]["asset_code"]


# ---------------------------------------------------------------- Al-Ahsa scope

def test_a_dammam_card_is_excluded():
    cards = _cards()
    dammam = [c for c in cards if c["city"] == "الدمام"]
    assert dammam, "the sample has a Dammam card"
    assert in_scope(dammam[0]) == (False, "outside_scope")


def test_an_al_ahsa_card_is_kept_by_its_city_tag():
    html = _with_city(HTML, 0, "الهفوف")
    cards = parse_listing(html)
    assert in_scope(cards[0]) == (True, "ahsa_city")


def test_the_real_sample_has_no_al_ahsa_card_so_nothing_is_kept():
    results = [in_scope(c)[0] for c in _cards()]
    assert not any(results)


def test_a_card_with_no_asset_code_is_never_stored():
    card = dict(_cards()[0], asset_code="")
    assert in_scope(card) == (False, "missing_asset_code")


# ---------------------------------------------------------------- stable id and mapping

def test_the_asset_code_is_the_stable_external_id():
    first = [to_raw(c).external_id for c in parse_listing(HTML)]
    second = [to_raw(c).external_id for c in parse_listing(HTML)]
    assert first == second
    assert first[0] == "BSH-L-(2025-INVT-K-007)-1"


def test_mapping_of_an_in_scope_record():
    record = to_raw(parse_listing(_with_city(HTML, 0, "الهفوف"))[0])
    assert record.external_id == "BSH-L-(2025-INVT-K-007)-1"
    assert record.location == "الهفوف"
    assert record.area_text == "17400 م2"
    assert record.deadline == "2026-12-31"
    assert record.latitude == pytest.approx(19.974302)
    assert record.longitude == pytest.approx(42.594465)
    assert record.location_source_filtered is True
    assert record.raw["open_date"] == "2026-12-01"


# ---------------------------------------------------------------- owner and price

def test_no_owner_is_set_from_the_ministry_logo_on_the_listing():
    assert "وزارة التعليم" in HTML, "the sample carries the Ministry logo text"
    for record in (to_raw(c) for c in _cards()):
        assert record.owner is None


def test_no_price_is_stored_from_the_listing():
    record = to_raw(_cards()[0])
    assert not any("price" in key or "سعر" in key for key in record.raw)


# ---------------------------------------------------------------- adapter behaviour

def test_a_sync_with_zero_in_scope_entries_returns_normally_and_reports_zero():
    records, pages = _run(_Client(_Response(200, HTML)))
    assert records == []
    assert pages == 1
    adapter = TbcEstithmarAdapter()
    asyncio.run(adapter.fetch(_Client(_Response(200, HTML))))
    assert adapter.metrics["cards_read"] == 48
    assert adapter.metrics["in_scope"] == 0


def test_a_sync_keeps_only_the_al_ahsa_card():
    records, _pages = _run(_Client(_Response(200, _with_city(HTML, 0, "الأحساء"))))
    assert [r.external_id for r in records] == ["BSH-L-(2025-INVT-K-007)-1"]
    assert records[0].location == "الأحساء"


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_refused_listing_is_blocked_not_an_empty_snapshot(status):
    with pytest.raises(SourceBlocked):
        _run(_Client(_Response(status)))


def test_the_adapter_is_registered_under_its_source_key():
    from app.adapters import ADAPTERS
    assert ADAPTERS[TBC_KEY] is TbcEstithmarAdapter


# ---------------------------------------------------------------- booklet (كراسة بيانات الأصل)

from app import tbc_estithmar as tbc  # noqa: E402
from app.tbc_booklet import extract_fields, read_pdf_text  # noqa: E402

BOOKLET = Path(__file__).parent / "fixtures" / "tbc_estithmar" / "booklet_sample.pdf"
PDF_BYTES = BOOKLET.read_bytes()


@pytest.fixture(scope="module")
def booklet_fields():
    return extract_fields(read_pdf_text(PDF_BYTES))


class _FullResponse:
    def __init__(self, status, text="", content=b"", headers=None):
        self.status_code = status
        self.text = text
        self.content = content
        self.headers = headers or {}


class _BookletClient:
    """Listing and robots, plus the booklet postback. Records every POST for the assertions."""

    def __init__(self, listing_html, pdf=PDF_BYTES):
        self.listing_html = listing_html
        self.pdf = pdf
        self.posts = []

    async def get(self, url, **_kwargs):
        if url.endswith("/robots.txt"):
            return _FullResponse(404)
        return _FullResponse(200, self.listing_html)

    async def post(self, url, data=None, **_kwargs):
        self.posts.append(dict(data or {}))
        if self.pdf is None:
            return _FullResponse(200, "<html>session expired</html>", b"<html>", {"content-type": "text/html"})
        return _FullResponse(200, "", self.pdf, {"content-type": "application/pdf"})


@pytest.fixture
def cache_env(tmp_path, monkeypatch):
    monkeypatch.setenv("TBC_BOOKLET_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(tbc, "BOOKLET_DELAY_SECONDS", 0)
    return tmp_path / "cache"


def _run_client(client):
    adapter = TbcEstithmarAdapter()
    records, _ = asyncio.run(adapter.fetch(client))
    return records, adapter.metrics


def test_booklet_fields_are_read_from_the_real_booklet(booklet_fields):
    assert booklet_fields["owner"] == "وزارة التعليم"
    assert booklet_fields["owner_evidence"] == "وزارة التعليم (المالك)"
    assert booklet_fields["duration_text"] == "25 سنة"
    assert booklet_fields["min_bid_sar"] == 206885
    assert booklet_fields["grace_text"] == "سنتينونصف"
    assert booklet_fields["latitude"] == pytest.approx(19.974302)
    assert booklet_fields["longitude"] == pytest.approx(42.594465)
    assert booklet_fields["deadline"] == "2026-12-31"
    assert booklet_fields["area_m2"] == 17400


def test_booklet_coordinates_match_the_card_and_deadline_matches_the_card(booklet_fields):
    card = _cards()[0]
    assert booklet_fields["latitude"] == card["latitude"]
    assert booklet_fields["longitude"] == card["longitude"]
    record = to_raw(card, booklet_fields)
    assert record.deadline == "2026-12-31"
    assert record.raw["deadline_mismatch"] is False
    assert record.raw["coordinate_mismatch"] is False


def test_the_owner_comes_only_from_the_explicit_phrase_and_tbc_is_never_the_owner(booklet_fields):
    record = to_raw(_cards()[0], booklet_fields)
    assert record.owner == "وزارة التعليم"
    assert record.raw["owner_source"] == "explicit booklet phrase"
    assert record.owner != "شركة تطوير للمباني"
    # A booklet that names only the lessor (TBC) gives no owner.
    assert tbc.to_raw(_cards()[0], {"owner": None}).owner is None


def test_a_publisher_phrase_is_not_an_owner():
    assert extract_fields("يحق لشركة تطوير للمباني (المالك) بيع الأصل")["owner"] is None


def test_duration_price_and_deadline_are_mapped_from_the_booklet(booklet_fields):
    record = to_raw(_cards()[0], booklet_fields)
    assert record.contract_text == "25 سنة"
    assert record.raw["min_bid_sar"] == 206885
    assert record.raw["grace_text"] == "سنتينونصف"
    assert "price" not in str(record.raw.keys())


def test_a_sync_reads_the_booklet_of_the_in_scope_card_once_and_caches_it(cache_env):
    html = _with_city(HTML, 0, "الهفوف")
    client = _BookletClient(html)
    records, metrics = _run_client(client)
    assert len(client.posts) == 1
    assert metrics["booklet_downloaded"] == 1
    assert records[0].owner == "وزارة التعليم"
    assert records[0].contract_text == "25 سنة"
    cached = cache_env / tbc.BOOKLET_CACHE_SUBDIR
    assert any(p.suffix == ".json" for p in cached.iterdir()) and any(p.suffix == ".pdf" for p in cached.iterdir())
    # Same listing again: the cache answers, no second download.
    client2 = _BookletClient(html)
    _records2, metrics2 = _run_client(client2)
    assert client2.posts == []
    assert metrics2["booklet_cached"] == 1


def test_a_changed_card_is_downloaded_again(cache_env):
    html = _with_city(HTML, 0, "الهفوف")
    _run_client(_BookletClient(html))
    changed = html.replace("31-12-2026", "30-12-2026", 1)
    client = _BookletClient(changed)
    _run_client(client)
    assert len(client.posts) == 1


def test_only_in_scope_cards_are_ever_downloaded(cache_env):
    client = _BookletClient(HTML)                      # the sample has no Al-Ahsa card
    _records, metrics = _run_client(client)
    assert client.posts == []
    assert metrics["in_scope"] == 0


def test_the_postback_carries_the_card_control_and_the_listing_state_only(cache_env):
    html = _with_city(HTML, 0, "الهفوف")
    client = _BookletClient(html)
    _run_client(client)
    post = client.posts[0]
    assert post["__EVENTTARGET"] == "ctl00$ContentPlaceHolder1$repeaterCards$ctl00$lnkDownload"
    assert "__VIEWSTATE" in post and "__VIEWSTATEGENERATOR" in post   # this listing has no __EVENTVALIDATION
    assert not any("repeaterCards" in key and key != "__EVENTTARGET" for key in post)


def test_no_cache_folder_means_no_download_at_all(monkeypatch):
    monkeypatch.delenv("TBC_BOOKLET_CACHE_DIR", raising=False)
    monkeypatch.delenv("ATTACHMENT_DIR", raising=False)
    client = _BookletClient(_with_city(HTML, 0, "الهفوف"))
    records, metrics = _run_client(client)
    assert client.posts == []
    assert metrics["booklet_cache_not_configured"] == 1
    assert records[0].owner is None


def test_a_failed_postback_keeps_the_card_and_sets_no_owner(cache_env):
    client = _BookletClient(_with_city(HTML, 0, "الهفوف"), pdf=None)
    records, metrics = _run_client(client)
    assert metrics["booklet_failed"] == 1
    assert len(records) == 1
    assert records[0].owner is None
    assert records[0].raw["booklet_read"] is False


def test_the_review_gate_includes_the_source():
    from app.new_sources import REVIEW_SOURCE_KEYS
    assert "tbc-estithmar" in REVIEW_SOURCE_KEYS


# ---------------------------------------------------------------- link-only booklet rule (owner, 2026-12-16)

def test_the_booklet_note_is_text_only_and_set_only_when_a_booklet_was_read(booklet_fields):
    assert to_raw(_cards()[0], booklet_fields).raw["booklet_note"] == tbc.BOOKLET_NOTE == "الكراسة متاحة على موقع المصدر"
    assert to_raw(_cards()[0], None).raw["booklet_note"] is None
    assert "http" not in tbc.BOOKLET_NOTE


def test_the_booklet_price_stays_unknown_because_the_booklet_states_no_price(booklet_fields):
    from app.booklet_price import derive_price
    raw = to_raw(_cards()[0], booklet_fields).raw
    assert derive_price("tbc-estithmar", [raw]) == {"class": "UNKNOWN", "amount": None}


def test_the_cache_lives_only_under_the_attachments_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("TBC_BOOKLET_CACHE_DIR", raising=False)
    monkeypatch.setenv("ATTACHMENT_DIR", str(tmp_path / "attachments"))
    cache = tbc.booklet_cache_dir()
    assert cache == tmp_path / "attachments" / tbc.BOOKLET_CACHE_SUBDIR


def test_no_route_or_static_mount_serves_the_cached_booklets(monkeypatch, tmp_path):
    from fastapi.routing import APIRoute
    from starlette.routing import Mount
    from app.main import app
    attachments = (tmp_path / "attachments").resolve()
    monkeypatch.setenv("ATTACHMENT_DIR", str(attachments))
    cache = tbc.booklet_cache_dir().resolve()
    for route in app.routes:
        if isinstance(route, Mount):
            directory = getattr(getattr(route, "app", None), "directory", None)
            if directory:
                served = Path(directory).resolve()
                assert served != attachments and attachments not in served.parents and served not in attachments.parents, route.path
                assert cache not in served.parents and served != cache, route.path
        if isinstance(route, APIRoute):
            assert "tbc" not in route.path.lower(), route.path
            assert "booklet" not in route.path.lower() and "attachment" not in route.path.lower(), route.path
