"""Standing rule (2026-12-20): every sentence with a number and a counted noun uses correct Arabic agreement through
ONE shared helper (app/arabic_count.py, twin app/static/arabic-count.js). Tests the helper at 0, 1, 2, 3, 10, 11, 20,
100 and 101, the briefing sentences that use it, the JavaScript twin's forms, and that no hand-built count is left."""
import re
from pathlib import Path

import pytest

from app import arabic_count, briefing
from app.arabic_count import counted

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "app" / "static" / "arabic-count.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("n,expected", [
    (0, "0 فرصة"),
    (1, "فرصة واحدة"),
    (2, "فرصتان"),
    (3, "3 فرص"),
    (10, "10 فرص"),
    (11, "11 فرصة"),
    (20, "20 فرصة"),
    (100, "100 فرصة"),
    (101, "101 فرصة"),
])
def test_feminine_noun_agreement(n, expected):
    assert counted(n, "فرصة") == expected


@pytest.mark.parametrize("noun,values", [
    ("عنصر", {0: "0 عنصر", 1: "عنصر واحد", 2: "عنصران", 3: "3 عناصر", 11: "11 عنصراً", 20: "20 عنصراً", 101: "101 عنصراً"}),
    ("يوم", {0: "0 يوم", 1: "يوم واحد", 2: "يومان", 3: "3 أيام", 11: "11 يوماً", 100: "100 يوماً"}),
    ("قطاع", {1: "قطاع واحد", 2: "قطاعان", 5: "5 قطاعات", 12: "12 قطاعاً"}),
    ("مستخدم", {1: "مستخدم واحد", 2: "مستخدمان", 4: "4 مستخدمين", 15: "15 مستخدماً"}),
    ("مصدر", {1: "مصدر واحد", 2: "مصدران", 6: "6 مصادر", 21: "21 مصدراً"}),
    ("ركيزة", {1: "ركيزة واحدة", 2: "ركيزتان", 7: "7 ركائز", 30: "30 ركيزة"}),
    ("هدف", {1: "هدف واحد", 2: "هدفان", 8: "8 أهداف", 40: "40 هدفاً"}),
    ("ممكّن", {1: "ممكّن واحد", 2: "ممكّنان", 3: "3 ممكّنات", 11: "11 ممكّناً"}),
])
def test_other_counted_nouns(noun, values):
    for n, expected in values.items():
        assert counted(n, noun) == expected, (noun, n)


def test_adjective_agreement_follows_the_count():
    adj = ("متاحة", "متاحتان", "متاحة")
    assert counted(1, "فرصة", adj) == "فرصة واحدة متاحة"
    assert counted(2, "فرصة", adj) == "فرصتان متاحتان"
    assert counted(5, "فرصة", adj) == "5 فرص متاحة"
    assert counted(20, "فرصة", adj) == "20 فرصة متاحة"


def test_numeral_override_keeps_separators():
    assert counted(1234, "فرصة", numeral="1,234") == "1,234 فرصة"


def test_unknown_noun_is_refused():
    with pytest.raises(ValueError):
        counted(3, "شيء")


def test_briefing_closing_sentence_uses_the_helper():
    assert briefing.closing_sentence(1) == "فرصة واحدة تُغلق خلال أسبوعين"
    assert briefing.closing_sentence(2) == "فرصتان تُغلقان خلال أسبوعين"
    assert briefing.closing_sentence(3) == "3 فرص تُغلق خلال أسبوعين"
    assert briefing.closing_sentence(20) == "20 فرصة تُغلق خلال أسبوعين"


def test_briefing_waiting_sentence_uses_the_helper():
    assert briefing.waiting_sentence(1) == "عنصر واحد في انتظار قرار منذ أكثر من شهر"
    assert briefing.waiting_sentence(2) == "عنصران في انتظار قرار منذ أكثر من شهر"
    assert briefing.waiting_sentence(20) == "20 عنصراً في انتظار قرار منذ أكثر من شهر"


def test_briefing_kpi_sentence_uses_the_helper():
    facts = {"counts": {"available_total": 10, "ahda": {"objectives": {"o1": 1}}, "alahsa": {"items": {}}},
             "content": {"ahda": {"pillars": [{"id": "p", "title": "التمكين", "objectives": [{"id": "o1"}]}]},
                         "alahsa": {"pillars": []}}, "mapping_rows": []}
    ahda = briefing.kpis(facts)[1]
    assert ahda["sentence"] == "أكبر ركيزة في هيئة التطوير: «التمكين» · فرصة واحدة"
    facts["counts"]["ahda"]["objectives"]["o1"] = 20
    assert briefing.kpis(facts)[1]["sentence"] == "أكبر ركيزة في هيئة التطوير: «التمكين» · 20 فرصة"


def test_r1_names_use_the_helper_for_one_and_two_pillars():
    one = briefing.decision_points(ahda_zero=[], alahsa_zero=["الصحة"], decision_old=0, top_pillar=None,
                                   top_share_pct=0.0, closing_14=0)
    assert one[0]["text"] == "ركيزة «الصحة» بلا أي فرصة مطروحة حالياً"
    two = briefing.decision_points(ahda_zero=[], alahsa_zero=["أ", "ب"], decision_old=0, top_pillar=None,
                                   top_share_pct=0.0, closing_14=0)
    assert two[0]["text"] == "ركيزتا «أ» و«ب» بلا أي فرصة مطروحة حالياً"
    three = briefing.decision_points(ahda_zero=["أ", "ب", "ج"], alahsa_zero=[], decision_old=0, top_pillar=None,
                                     top_share_pct=0.0, closing_14=0)
    assert three[0]["text"] == "3 ركائز بلا أي فرصة مطروحة حالياً: «أ»، «ب»، «ج»"
    eleven = briefing.decision_points(ahda_zero=[str(i) for i in range(11)], alahsa_zero=[], decision_old=0,
                                      top_pillar=None, top_share_pct=0.0, closing_14=0)
    assert eleven[0]["text"].startswith("11 ركيزة بلا أي فرصة")


def test_js_twin_has_the_same_nouns_and_forms():
    py_forms = arabic_count.FORMS
    js_block = JS[JS.index("const FORMS"):JS.index("const SINGULAR")]
    js_forms = dict(re.findall(r'"([^"]+)": \[([^\]]+)\]', js_block))
    assert set(js_forms) == set(py_forms), "the same nouns in Python and JavaScript"
    for noun, forms in py_forms.items():
        assert [part.strip().strip('"') for part in js_forms[noun].split(",")] == list(forms), noun


def test_js_twin_is_exposed_and_loaded_before_the_pages():
    assert "window.countedNoun = countedNoun" in JS
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert html.index("arabic-count.js") < html.index("/static/app.js")


def test_no_hand_built_count_left_in_the_front_end():
    nouns = "فرصة|فرص|فرصتان|عنصر|عناصر|عنصراً|يوم|يوماً|يومًا|أيام|يومان|قطاع|قطاعات|قطاعاً|مستخدم|مستخدمين|مصدر|مصادر|ركيزة|ركائز|هدف|أهداف"
    pattern = re.compile(r"\$\{[^{}]+\}\s*(?:" + nouns + r")(?![\w\u0600-\u06FF])")
    for path in ["app/static/app.js", "app/static/strategy-houses.js", "app/static/investor.js", "app/static/data-dashboard.js",
                 "app/static/geo-map.js", "app/static/investor-map.js"]:
        text = (ROOT / path).read_text(encoding="utf-8")
        found = [m.group(0) for m in pattern.finditer(text)]
        assert not found, (path, found[:5])


def test_no_hand_built_count_left_in_the_python_sentences():
    nouns = "فرصة|فرص|عنصر|عناصر|يوم|أيام|قطاع|قطاعات|مستخدم|مستخدمين|مصدر|مصادر|ركيزة|ركائز|هدف|أهداف"
    pattern = re.compile(r"\{[^{}]+\}\s*(?:" + nouns + r")(?![\w\u0600-\u06FF])")
    for path in ["app/briefing.py", "app/main.py", "app/executive_pdf.py", "app/strategy_structure.py"]:
        text = (ROOT / path).read_text(encoding="utf-8")
        found = [m.group(0) for m in pattern.finditer(text)]
        assert not found, (path, found[:5])
