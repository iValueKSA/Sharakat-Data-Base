"""Al-Ahsa source scope (owner decision). Hidden sources are never deleted or disabled.

A source is shown on the public sources page, its KPI, its notes and the exports when:
- it is never hidden by name (RCJY and rcu are not related to Al-Ahsa), and
- it is Al-Ahsa-scoped by design, or it has EVER contributed at least one Master.
Admins see every source, including the hidden ones, under إعدادات المنصة.
"""
from __future__ import annotations

ALWAYS_HIDDEN = {
    "rcjy-investment-opportunities": "فرص الهيئة الملكية للجبيل وينبع: غير مرتبطة بمحافظة الأحساء (قرار المالك)",
    "rcu-investment-opportunities": "فرص الهيئة الملكية لمحافظة العلا: غير مرتبطة بمحافظة الأحساء (قرار المالك)",
}
SCOPED_BY_DESIGN = {
    "furas": "نطاق فرص الأحساء (مجموعة CITY_ID المعتمدة)",
    "alahsa-opportunities": "منصة الفرص الاستثمارية بالأحساء",
    "ahda": "هيئة تطوير الأحساء",
    "kfu": "جامعة الملك فيصل (الأحساء)",
    "invest-saudi": "مصدر وطني يُصفّى على نطاق الأحساء",
    "zatca-elan": "منافسات هيئة الزكاة والضريبة والجمارك في منافذ الأحساء",
    "umm-al-qura-watchlist": "إعلانات أم القرى لجهات مختارة تخص الأحساء",
}


# Scheduled syncs run only for the in-scope sources (owner decision). One place: change this tuple to change the
# schedule. Other sources stay in the database, with their data and their history; they are just not scheduled.
SCHEDULED_SOURCE_KEYS = ("furas", "alahsa-opportunities", "ahda", "invest-saudi", "kfu", "ncp",
                         "zatca-elan", "umm-al-qura-watchlist",
                         "health-cluster-alahsa", "ksau-hs-alahsa", "national-guard-alahsa", "chamber-alahsa",
                         "chamber-eastern", "sar-railways", "ncvc-alahsa")


def scheduled_in_scope(source_key: str) -> bool:
    return source_key in SCHEDULED_SOURCE_KEYS


def visibility(source_key: str, ever_masters: int) -> dict:
    """{'visible': bool, 'reason': str}. Pure: the same inputs always give the same answer."""
    if source_key in ALWAYS_HIDDEN:
        return {"visible": False, "reason": ALWAYS_HIDDEN[source_key]}
    if source_key in SCOPED_BY_DESIGN:
        return {"visible": True, "reason": SCOPED_BY_DESIGN[source_key]}
    if ever_masters > 0:
        return {"visible": True, "reason": "ساهم في فرص من الأحساء"}
    return {"visible": False, "reason": "لم تساهم في أي فرصة من الأحساء حتى الآن"}
