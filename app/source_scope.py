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
    "tbc-estithmar": "شركة تطوير للمباني: مسابقات استثمار أصول وزارة التعليم، تُصفّى على نطاق الأحساء",
    # 2026-12-08: these four stopped being "بحاجة لإعداد" and became heuristic listing sources
    # (app/heuristic_listing.py). They are read on every sync and filtered to the Al-Ahsa scope, so they belong on
    # the Al-Ahsa sources page from the first sync, before they have contributed a Master.
    "chamber-alahsa": "غرفة الأحساء",
    "chamber-eastern": "غرفة الشرقية: تُقرأ إعلاناتها وتُصفّى على نطاق الأحساء",
    "sar-railways": "الخطوط الحديدية السعودية: تُقرأ إعلاناتها وتُصفّى على نطاق الأحساء",
    "ncvc-alahsa": "المركز الوطني لتنمية الغطاء النباتي: تُقرأ إعلاناته وتُصفّى على نطاق الأحساء",
    # 2026-12-14 (owner): NHC is read by its adapter and filtered to the Al-Ahsa scope, like the other national sources.
    "nhc": "NHC: تُقرأ إعلاناته وتُصفّى على نطاق الأحساء",
}


# Owner decision 2026-12-08: these sources are DISABLED (enabled = false), not only hidden. seed_sources() never
# changes `enabled` on an existing row, so scripts/disable_out_of_scope_sources.py applies this list to each database
# (dry-run first, audited, idempotent). Their rows and records are kept.
REPO_DISABLED_SOURCES = ("rcjy-investment-opportunities", "rcu-investment-opportunities")


# Owner decision 2026-12-08: EVERY enabled opportunity source is on the Beat schedule, and no disabled source is.
# A source that is enabled but unscheduled is never synced and silently goes stale, so the two lists must not drift:
# tests/test_sync_fix.py asserts this tuple equals the repo's enabled source definitions
# (DEFAULT_SOURCES with an adapter, minus the bootstrap-gated and REPO_DISABLED ones). To stop scheduling a source,
# disable it (REPO_DISABLED_SOURCES) instead of removing it from here. The national sources below are filtered to
# the Al-Ahsa scope inside their adapters, so scheduling them adds no out-of-scope data.
SCHEDULED_SOURCE_KEYS = ("furas", "alahsa-opportunities", "ahda", "invest-saudi", "kfu", "ncp",
                         "zatca-elan", "umm-al-qura-watchlist", "tbc-estithmar",
                         "health-cluster-alahsa", "ksau-hs-alahsa", "national-guard-alahsa", "chamber-alahsa",
                         "chamber-eastern", "sar-railways", "ncvc-alahsa",
                         # national sources, filtered to Al-Ahsa by their adapters
                         "modon", "nhc", "pif", "mwan")


def scheduled_in_scope(source_key: str) -> bool:
    if source_key in REPO_DISABLED_SOURCES:
        return False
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


def job_source_label(source_id, source_key, source_name, enabled) -> dict:
    """{'source_key', 'source_label'} for a sync job row. Never just a generic word.

    * the real source name when the source row has one;
    * "مصدر موقوف: <key>" when the source is disabled and has no name;
    * the key itself when an enabled source has no name;
    * "مصدر غير مسجل (رقم N)" when the job's source row is gone.
    """
    if source_key is None:
        return {"source_key": None, "source_label": f"مصدر غير مسجل (رقم {source_id})"}
    name = (source_name or "").strip()
    if name:
        label = name
    elif not enabled:
        label = f"مصدر موقوف: {source_key}"
    else:
        label = source_key
    return {"source_key": source_key, "source_label": label}
