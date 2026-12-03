"""Review page: trial wording, dark filter contrast (WCAG AA) and the split bar on the overview."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"
INDEX = (STATIC / "index.html").read_text(encoding="utf-8")
APP_JS = (STATIC / "app.js").read_text(encoding="utf-8")
UI_THEME = (STATIC / "ui-theme.css").read_text(encoding="utf-8")
MAIN_PY = (ROOT / "app" / "main.py").read_text(encoding="utf-8")


def _luminance(hex_color):
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a, b):
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_no_leftover_pilot_wording_in_ui_or_user_messages():
    # "طيار" was a literal translation of "pilot"; the trial is named "تجربة المراجعة" everywhere.
    for text in (INDEX, APP_JS, MAIN_PY):
        assert "طيار" not in text
        assert "الطيار" not in text


def test_trial_block_title_status_and_button_text():
    assert "تجربة المراجعة — عينة ثابتة من 40 حالة" in INDEX
    assert 'id="pilotStartButton">بدء التجربة — المرحلة الأولى<' in INDEX
    assert '"لم تبدأ"' in APP_JS and '"جارية"' in APP_JS and '"مكتملة"' in APP_JS


def test_review_filter_labels_are_plain_and_the_age_range_is_one_field():
    assert "عمر الحالة من/إلى (بالأيام)" in INDEX
    assert "حالة الدليل" not in INDEX
    assert 'id="reviewEvidenceStatus"' in INDEX and "توفر الدليل" in INDEX
    assert 'id="reviewAgeMin"' in INDEX and 'id="reviewAgeMax"' in INDEX  # JS ids unchanged


def test_review_filter_controls_meet_aa_contrast_on_the_dark_theme():
    field_bg, text, muted = "#0b0d15", "#f8fafc", "#a1aab9"
    panel_bg = "#1b1f2e"
    assert _contrast(text, field_bg) >= 4.5          # control values
    assert _contrast(muted, field_bg) >= 4.5         # placeholders and helper text
    assert _contrast(muted, panel_bg) >= 4.5         # labels on the filter panel
    assert "#view-review .review-filters select" in UI_THEME and "background: #0b0d15" in UI_THEME
    assert "color: var(--ui-text)" in UI_THEME


def test_split_bar_has_two_equal_clickable_legend_items_and_one_track():
    begin = APP_JS.index("const share = available")
    block = APP_JS[begin:APP_JS.index("\n}\n", begin)]
    assert 'legendItem("tender"' in block and 'legendItem("open"' in block   # both legend items, same helper
    assert "kind=tender" in block and "kind=open" in block
    assert "ov-legend-link" not in block                       # no bordered box on one item only
    assert "Math.max(4, share)" in block                         # minimum width comes from the large segment
    assert ".ov-split { display: flex" in UI_THEME and "overflow: hidden" in UI_THEME
