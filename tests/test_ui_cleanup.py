"""Investor-facing UI clean-up: role visibility, filter auto-select fix, sector folding rule."""
import re
from pathlib import Path


STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
APP_JS = (STATIC / "app.js").read_text(encoding="utf-8")
DASH_JS = (STATIC / "data-dashboard.js").read_text(encoding="utf-8")
SECTOR_JS = (STATIC / "sector-rows.js").read_text(encoding="utf-8")
INDEX = (STATIC / "index.html").read_text(encoding="utf-8")


# --- role visibility -------------------------------------------------------

def test_public_detail_shows_location_and_original_link_only_and_technical_block_is_admin_only():
    # The technical section is rendered only for the admin; the public block carries no publication/change-log text.
    assert 'const admin = hasPerm("view_opportunities");' in APP_JS
    assert "${admin ? technical : publicBlock}" in APP_JS
    public_block = APP_JS[APP_JS.index("const publicBlock"):APP_JS.index("const technical")]
    assert "sourceLinkMarkup(best, true)" in public_block and "الموقع:" in public_block
    assert "مصادر أخرى" in public_block and 'rel="noopener noreferrer"' in APP_JS
    for banned in ("النشر حسب المصدر", "سجل التغييرات", "معرّف المصدر التقني", "جهة النشر"):
        assert banned not in public_block


def test_explanatory_analysis_sentences_are_admin_only_in_the_page():
    # Every analysis-page <p> explanation sits behind a permission gate (data-perm); the map attribution is behind an ⓘ popover.
    analysis = INDEX[INDEX.index('id="view-data-dashboard"'):]
    admin_paragraphs = re.findall(r'<p[^>]*data-perm="[a-z_,]+"[^>]*>', analysis)
    assert len(admin_paragraphs) >= 3
    info = re.search(r'<details[^>]*id="rdMapInfo"[^>]*>', analysis)
    assert info and "hidden" not in info.group(0)
    assert 'id="rdMapAttribution"' in analysis


def test_admin_only_detail_block_uses_body_user_role_not_data_role():
    # The detail block is gated by data_geo_detail, not by a role name in the page body.
    assert 'document.body.dataset.role' not in APP_JS
    assert 'hasPerm("data_geo_detail")' in DASH_JS and "dataset.userRole" not in DASH_JS


# --- filter auto-select bug ------------------------------------------------

def test_unspecified_asset_row_is_static_not_a_filter_link():
    # The overview row for the unspecified bucket used to link to asset_facility_type=<id>, which the URL restore then
    # selected (showing "غير محدد (N)" as a chip). The row must stay static.
    block = APP_JS[APP_JS.index("function renderOverviewAssets"):]
    block = block[:block.index("\n}\n")]
    assert "const unspecified" in block
    assert "!unspecified" in block


def test_active_filter_chips_strip_option_counts():
    # Chip text is the option label without the trailing "(N)" count.
    assert r'.replace(/\s*\([\d,.\s]+\)\s*$/, "")' in APP_JS


# --- sector folding rule ---------------------------------------------------

def test_sector_rows_keep_priority_sectors_and_fold_unclassified_into_one_bar():
    for sector in ("tourism", "agriculture", "logistics", "culture"):
        assert f'"sector:{sector}"' in SECTOR_JS
    assert "gap: count === 0" in SECTOR_JS  # a zero priority sector is marked, never dropped
    assert "قطاعات أخرى" in SECTOR_JS
    assert "sector:unclassified" in SECTOR_JS and "sector:other" in SECTOR_JS
