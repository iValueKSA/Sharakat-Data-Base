"""Furas description suffix: " - <activity> - <sub-activity> - <facility>" is ignored when comparing,
never removed from stored text. Fixture shapes follow the 2026-12-08 health-check conflicts."""
from app.entity_resolution import description_comparison_key, strip_furas_taxonomy_suffix, values_equivalent
from app.merge import _same

CURATED = "إنشاء وتشغيل وصيانة القطعة رقم60المخطط رقم 518    4 بتشاليح المطيوي بنشاط تشاليح سيارات بمدينة الهفوف"
FURAS = ("انشاء و تشغيل و صيانة القطعة رقم 60 المخطط رقم 518 4 بتشاليح المطيوي بنشاط تشاليح سيارات بمدينة الهفوف"
         " - أنشطة الصيانة والتصليح والتركيب - تشاليح سيارات - معمل")
CURATED_SLASH = "إنشاء وتشغيل وصيانة القطعة رقم 67/1 المخطط رقم 518    4 بتشاليح المطيوي بنشاط تشاليح سيارات بمدينة الهفوف"
FURAS_SLASH = ("انشاء و تشغيل و صيانة القطعة رقم 67 1 المخطط رقم 518 4 بتشاليح المطيوي بنشاط تشاليح سيارات بمدينة الهفوف"
               " - أنشطة الصيانة والتصليح والتركيب - تشاليح سيارات - معمل")


def test_suffix_starting_with_anshita_is_ignored_for_comparison():
    assert _same("full_description", CURATED, FURAS)
    assert _same("full_description", CURATED_SLASH, FURAS_SLASH)
    assert description_comparison_key(CURATED) == description_comparison_key(FURAS)
    assert description_comparison_key(CURATED_SLASH) == description_comparison_key(FURAS_SLASH)


def test_suffix_starting_with_al_anshita_still_ignored():
    text = "انشاء مركز تجاري بحي التعاون"
    assert strip_furas_taxonomy_suffix(text + " - الأنشطة التجارية - أنشطة التجارة العامة - عام") == text
    assert values_equivalent("full_description", text, text + " - الأنشطة التجارية - أنشطة التجارة العامة - عام")


def test_stored_text_is_not_altered():
    original = str(FURAS)
    strip_furas_taxonomy_suffix(FURAS)
    description_comparison_key(FURAS)
    assert FURAS == original
    # A hyphen inside the title that is not a taxonomy suffix is kept.
    titled = "تاجير مؤقت لموقع من نوع الحدائق بحي منتزه جبل الشعبة -منطقة G - موقع 68 عربة أطعمة"
    assert strip_furas_taxonomy_suffix(titled) == titled


def test_real_content_changes_stay_different_under_the_strict_key():
    site6 = "تاجير مؤقت لموقع من نوع الشواطئ والواجهات بحي العقير تأجير دبابات الموقع رقم 6 بين مدخل 3 ومدخل 4"
    site7 = "تاجير مؤقت لموقع من نوع الشواطئ والواجهات بحي العقير العقير موقع دبابات رقم 7 بين مدخل 4 ومدخل 5"
    assert description_comparison_key(site6) != description_comparison_key(site7)
    longer = "تاجير مؤقت لموقع من نوع الحدائق بحي منتزه جبل الشعبة -منطقة G - موقع 68 عربة أطعمة متنقلة"
    shorter = "تاجير مؤقت لموقع من نوع الحدائق بحي منتزه جبل الشعبة -منطقة G - موقع 68 عربة أطعمة"
    assert description_comparison_key(longer) != description_comparison_key(shorter), "a dropped word is a change"
