"""One shared helper for every sentence that counts things in Arabic (standing rule, 2026-12-20).

Rules (Arabic agreement of a counted noun with its number):
  0      → «0 فرصة» (the bare number with the singular noun)
  1      → «فرصة واحدة»
  2      → «فرصتان»
  3–10   → «N فرص»
  11+    → «N فرصة» (singular accusative, for any N from 11 up, e.g. 20, 100, 101)

Adjectives that follow the noun can be passed as (one, two, plural) — for example ("متاحة", "متاحتان", "متاحة")
for «فرصة متاحة». A sentence that needs a verb must not use this helper alone; it must choose its verb by count
(see app/briefing.py: closing_sentence).

The JavaScript twin is app/static/arabic-count.js (window.countedNoun). Keep both in step: the same forms and rules.
"""
from __future__ import annotations

# noun → (one, two, few 3–10, many 11+) as the bare noun forms
FORMS: dict[str, tuple[str, str, str, str]] = {
    "فرصة": ("فرصة واحدة", "فرصتان", "فرص", "فرصة"),
    "عنصر": ("عنصر واحد", "عنصران", "عناصر", "عنصراً"),
    "يوم": ("يوم واحد", "يومان", "أيام", "يوماً"),
    "قطاع": ("قطاع واحد", "قطاعان", "قطاعات", "قطاعاً"),
    "مستخدم": ("مستخدم واحد", "مستخدمان", "مستخدمين", "مستخدماً"),
    "مصدر": ("مصدر واحد", "مصدران", "مصادر", "مصدراً"),
    "ركيزة": ("ركيزة واحدة", "ركيزتان", "ركائز", "ركيزة"),
    "هدف": ("هدف واحد", "هدفان", "أهداف", "هدفاً"),
    "ممكّن": ("ممكّن واحد", "ممكّنان", "ممكّنات", "ممكّناً"),
    "مرة": ("مرة واحدة", "مرتان", "مرات", "مرة"),
    "محاولة": ("محاولة واحدة", "محاولتان", "محاولات", "محاولة"),
    "بند": ("بند واحد", "بندان", "بنود", "بنداً"),
    "دور": ("دور واحد", "دوران", "أدوار", "دوراً"),
    "دقيقة": ("دقيقة واحدة", "دقيقتان", "دقائق", "دقيقة"),
    "ثانية": ("ثانية واحدة", "ثانيتان", "ثوانٍ", "ثانية"),
    "ساعة": ("ساعة واحدة", "ساعتان", "ساعات", "ساعة"),
}
# the noun's singular form (used for 0 and for the bare word)
SINGULAR: dict[str, str] = {"فرصة": "فرصة", "عنصر": "عنصر", "يوم": "يوم", "قطاع": "قطاع", "مستخدم": "مستخدم",
                            "مصدر": "مصدر", "ركيزة": "ركيزة", "هدف": "هدف", "ممكّن": "ممكّن",
                            "مرة": "مرة", "محاولة": "محاولة", "بند": "بند", "دور": "دور",
                            "دقيقة": "دقيقة", "ثانية": "ثانية", "ساعة": "ساعة"}


def _adj(adj, index: int) -> str:
    return f" {adj[index]}" if adj and adj[index] else ""


def counted(n: int, noun: str, adj: tuple[str | None, str | None, str | None] | None = None, numeral: str | None = None) -> str:
    """The number and the noun in correct Arabic. `numeral` replaces the digits (for example a thousands separator)."""
    if noun not in FORMS:
        raise ValueError(f"unknown counted noun: {noun}")
    n = int(n)
    one, two, few, many = FORMS[noun]
    if n == 0:
        return f"{numeral or 0} {SINGULAR[noun]}{_adj(adj, 2)}"
    if n == 1:
        return f"{one}{_adj(adj, 0)}"
    if n == 2:
        return f"{two}{_adj(adj, 1)}"
    text = numeral or str(n)
    if 3 <= n <= 10:
        return f"{text} {few}{_adj(adj, 2)}"
    return f"{text} {many}{_adj(adj, 2)}"
