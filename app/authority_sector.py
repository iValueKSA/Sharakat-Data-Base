"""Authority sector (القطاع حسب تصنيف الهيئة): explicit, deterministic, versioned.

The source sector on Opportunity is never changed. The authority sector lives in
opportunity_authority_sector (one row per Master) with the rule id that set it.

Policy (owner-approved):
- A rule moves only a generic source sector (تجاري، أخرى، غير محدد). A specific source
  sector is kept as it is.
- Title keywords match whole normalized tokens (no fuzzy or similarity matching).
- Rental-template titles ("تاجير مؤقت لموقع من نوع ...") are classified by asset type
  only, because the place names in those titles contain ordinary words.
- A title that matches two different sectors is never moved automatically.
- Owner decisions (OWNER-n) are explicit records for individual Masters and win over rules.
- The source value "أخرى" maps to "غير مصنف" when no rule applies.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import object_session

from .models import AssetFacilityType, Opportunity, OpportunityAssetFacilityType, OpportunityAuthoritySector
from .normalization import normalize_arabic
from .security import audit
from .standardization import canonical_id, canonical_value

CLASSIFIER_VERSION = "authority-sector-v1"
ACTOR = "system:authority-sector"
TEMPLATE_MARK = "تاجير مؤقت"
GENERIC_IDS = {"sector:commercial", "sector:other", "sector:unspecified"}
UNCLASSIFIED = "غير مصنف"
MULTI_SECTOR = "متعدد القطاعات"
PRIORITY_SECTORS = ("السياحة", "الزراعة", "الخدمات اللوجستية", "الثقافة")


@dataclass(frozen=True)
class Rule:
    rule_id: str
    field: str                # "title" (whole tokens) or "asset_type" (exact asset label)
    patterns: tuple[str, ...]
    target: str
    note: str
    keyword_rule: bool        # True: skipped for rental-template titles


RULES: tuple[Rule, ...] = (
    Rule("R01", "title", ("سياحية", "ecotourism", "منتجع", "فندق", "شاليه", "ترفيهي", "ترفيه", "ملاهي", "قطار"),
         "السياحة", "كلمات سياحية أو ترفيهية في العنوان", True),
    Rule("R02", "asset_type", ("الشواطئ والواجهات",), "السياحة", "تأجير الشواطئ والواجهات", False),
    Rule("R03", "asset_type", ("الحدائق",), "السياحة", "تأجير الحدائق والمتنزهات (قرار المالك)", False),
    Rule("R04", "title", ("منتزه", "متنزه", "حديقه"), "السياحة", "منتزه أو حديقة في العنوان", True),
    Rule("R05", "title", ("مزرعه", "زراعي", "زراعيه", "نخيل", "مشتل"), "الزراعة", "كلمات زراعية (المشاتل)", True),
    Rule("R06", "title", ("مستودع", "مستودعات", "distripark", "مخازن", "لوجستي", "لوجستيه"),
         "الخدمات اللوجستية", "مستودعات ومراكز لوجستية", True),
    Rule("R07", "title", ("bus", "حافله", "حافلات"), "الخدمات اللوجستية", "النقل العام (قرار المالك)", True),
    Rule("R08", "title", ("مصنع", "صناعات", "industrial"), "صناعي", "كلمات صناعية", True),
    Rule("R09", "title", ("reservoir", "water", "مياه", "خزان", "wastes", "waste"), "البيئة", "المياه والنفايات", True),
    Rule("R10", "title", ("schools", "مدرسه", "مدارس", "روضه"), "التعليم", "كلمات تعليمية", True),
    Rule("R11", "title", ("متحف", "مسرح", "مكتبه", "ثقافي", "ثقافيه", "تراث"), "الثقافة", "كلمات ثقافية", True),
    Rule("R12", "title", ("صحيه", "صحي", "مستشفي", "عياده", "صيدليه"), "الرعاية الصحية", "كلمات صحية", True),
    Rule("R13", "title", ("تجاري", "تجاريه"), "تجاري", "كلمات تجارية (لا تغيير)", True),
)

# Owner decisions (D3): explicit per-Master records, identified by Master id.
OWNER_DECISIONS: dict[int, dict[str, str]] = {
    587: {"sector": "السياحة", "rule_id": "OWNER-1", "reason": "قرار المالك: مجمع ترفيهي تجاري يصنّف سياحيًا"},
    605: {"sector": "السياحة", "rule_id": "OWNER-2", "reason": "قرار المالك: مجمع ترفيهي تجاري يصنّف سياحيًا"},
    691: {"sector": "الزراعة", "rule_id": "OWNER-3", "reason": "قرار المالك: حديقة وتطوير مشتل يصنّف زراعيًا"},
    595: {"sector": MULTI_SECTOR, "rule_id": "OWNER-4", "reason": "قرار المالك: عنوان يجمع السياحة والتجارة والرعاية الصحية"},
    611: {"sector": MULTI_SECTOR, "rule_id": "OWNER-5", "reason": "قرار المالك: عنوان يجمع السياحة والتجارة والرعاية الصحية"},
}


def _norm(text: str) -> str:
    return normalize_arabic(text or "").lower().replace("ة", "ه")   # ة -> ه


def _tokens(text: str) -> set[str]:
    out: set[str] = set()
    for word in re.findall(r"[a-z]+|[؀-ۿ]+", _norm(text)):
        out.add(word)
        if word.startswith("و") and len(word) > 3:   # conjunction prefix: وتجارية -> تجارية
            out.add(word[1:])
    return out


def _is_template(title: str) -> bool:
    return TEMPLATE_MARK in (title or "")


def rule_hits(title: str, asset_labels) -> list[tuple[Rule, str]]:
    """Every rule that matches, with its target. Keyword rules are skipped for template titles."""
    hits = []
    tokens = _tokens(title)
    assets = {_norm(label) for label in asset_labels}
    for rule in RULES:
        if rule.field == "title":
            if rule.keyword_rule and _is_template(title):
                continue
            if any(_norm(pattern) in tokens for pattern in rule.patterns):
                hits.append((rule, rule.target))
        else:
            if any(_norm(pattern) in assets for pattern in rule.patterns):
                hits.append((rule, rule.target))
    return hits


def classify(master_id: int, title: str, source_sector: str | None, asset_labels) -> dict[str, str]:
    """Pure, deterministic. Returns {sector, rule_id, decided_by, reason}."""
    owner = OWNER_DECISIONS.get(master_id)
    if owner:
        return {"sector": owner["sector"], "rule_id": owner["rule_id"], "decided_by": "owner", "reason": owner["reason"]}
    source_id = canonical_id("sector", source_sector) if source_sector else "sector:unspecified"
    source_label = canonical_value("sector", source_sector) if source_sector else "غير محدد"
    if source_id not in GENERIC_IDS:
        return {"sector": source_label, "rule_id": "SOURCE", "decided_by": "source", "reason": "القطاع محدد في المصدر"}
    hits = rule_hits(title, asset_labels)
    targets = {target for _rule, target in hits}
    if len(targets) == 1:
        rule = hits[0][0]
        return {"sector": rule.target, "rule_id": rule.rule_id, "decided_by": "rule", "reason": rule.note}
    fallback_reason = "عنوان يطابق أكثر من قطاع دون قرار المالك" if len(targets) > 1 else "لا توجد قاعدة واضحة"
    if source_id == "sector:other":
        return {"sector": UNCLASSIFIED, "rule_id": "SOURCE-OTHER", "decided_by": "source", "reason": fallback_reason + "؛ أخرى من المصدر"}
    if source_id == "sector:unspecified":
        return {"sector": "غير محدد", "rule_id": "SOURCE-UNSPECIFIED", "decided_by": "source", "reason": fallback_reason}
    return {"sector": source_label, "rule_id": "SOURCE", "decided_by": "source", "reason": fallback_reason}


def authority_sector_column():
    """SQL expression: the authority sector, falling back to the source sector for a Master without a row."""
    stored = (select(OpportunityAuthoritySector.sector)
              .where(OpportunityAuthoritySector.opportunity_id == Opportunity.id)
              .correlate(Opportunity).scalar_subquery())
    return func.coalesce(stored, Opportunity.sector)


AUTHORITY_SECTOR = authority_sector_column()


def authority_label_for(opportunity) -> str:
    """Authority sector label for one ORM Master (one indexed lookup)."""
    session = object_session(opportunity)
    stored = None
    if session is not None and opportunity.id is not None:
        stored = session.scalar(select(OpportunityAuthoritySector.sector).where(
            OpportunityAuthoritySector.opportunity_id == opportunity.id))
    # Always the canonical display label: a stored raw key (e.g. "real_estate") must never reach an export or list.
    return canonical_value("sector", stored or opportunity.sector)


def classify_all(db, *, now: datetime | None = None, actor: str = ACTOR) -> dict:
    """Classify every Master (merged or not) and store the result. Idempotent: unchanged rows are not rewritten."""
    now = now or datetime.now(timezone.utc)
    masters = db.execute(select(Opportunity.id, Opportunity.title_ar, Opportunity.sector)).all()
    assets: dict[int, list[str]] = {}
    for oid, label in db.execute(select(OpportunityAssetFacilityType.opportunity_id, AssetFacilityType.label_ar).join(
            AssetFacilityType, AssetFacilityType.canonical_id == OpportunityAssetFacilityType.canonical_id)).all():
        assets.setdefault(oid, []).append(label)
    existing = {row.opportunity_id: row for row in db.scalars(select(OpportunityAuthoritySector)).all()}
    counts = {"masters": len(masters), "created": 0, "updated": 0, "unchanged": 0}
    for master_id, title, source_sector in masters:
        result = classify(master_id, title or "", source_sector, assets.get(master_id, []))
        row = existing.get(master_id)
        if row is None:
            db.add(OpportunityAuthoritySector(opportunity_id=master_id, sector=result["sector"], rule_id=result["rule_id"],
                                              decided_by=result["decided_by"], reason=result["reason"],
                                              classifier_version=CLASSIFIER_VERSION, decided_at=now))
            audit(db, "AUTHORITY_SECTOR_SET", None, "opportunity", str(master_id), before=None,
                  after={"sector": result["sector"], "rule_id": result["rule_id"]},
                  metadata={"actor": actor, "classifier_version": CLASSIFIER_VERSION, "reason": result["reason"]})
            counts["created"] += 1
        elif (row.sector, row.rule_id) != (result["sector"], result["rule_id"]):
            before = {"sector": row.sector, "rule_id": row.rule_id}
            row.sector, row.rule_id = result["sector"], result["rule_id"]
            row.decided_by, row.reason = result["decided_by"], result["reason"]
            row.classifier_version, row.decided_at = CLASSIFIER_VERSION, now
            audit(db, "AUTHORITY_SECTOR_SET", None, "opportunity", str(master_id), before=before,
                  after={"sector": result["sector"], "rule_id": result["rule_id"]},
                  metadata={"actor": actor, "classifier_version": CLASSIFIER_VERSION, "reason": result["reason"]})
            counts["updated"] += 1
        else:
            counts["unchanged"] += 1
    db.flush()
    return counts
