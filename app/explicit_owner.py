"""Explicit owner statements inside an opportunity's own text (owner rule, 2026-12-16).

The owner (الجهة المالكة) is set only when the opportunity itself explicitly states it. Accepted forms, with the
entity as the subject of the sentence:
  - "تُعلن <entity> عن طرح" / "تعلن <entity> عن طرح"
  - "تطرح <entity>"
  - "مقدمة من <entity>" / "مقدم من <entity>"
  - "لصالح <entity>"
  - labelled: "الجهة المالكة: <entity>"

Guards:
  - the captured entity must contain an organisation word (شركة، وزارة، أمانة، هيئة، بلدية، جامعة، صندوق، مركز، غرفة،
    مؤسسة، تجمع، برنامج حكومي). "لصالح المستثمر" or "لصالح المجتمع" therefore never produce an owner.
  - "تحت إشراف X" is not a pattern, so a supervising entity is never the owner.
  - a structured owner from the source always wins (see choose_owner).

Source values are never changed: this only fills the Master owner when the source states no owner.
"""
from __future__ import annotations

import re

RULE_VERSION = "explicit-owner-text-2026-12-16"
RULE = "explicit_owner_text_v1"

ORG_WORDS = ("شركة", "وزارة", "أمانة", "امانة", "هيئة", "بلدية", "جامعة", "صندوق", "مركز", "غرفة", "مؤسسة", "تجمع",
             "برنامج حكومي")

# Words that end an entity phrase (the entity is what comes before them).
_STOP = (r"عن\s+طرح|عن\s+|في\s+|فرصة|فرص|مشروع|مشاريع|مزايدة|منافسة|لتطوير|لإنشاء|لانشاء|لإدارة|لادارة|لتشغيل|"
         r"لاستثمار|بموجب|وذلك|والذي|التي|الذي|لمشروع|لمدة|بمساحة|في\s+مدينة|بمدينة|بالأحساء|بالاحساء|"
         r"للمستثمر(?:ين)?|للمتقدمين|للمستفيدين|للراغبين|للمواطنين")
_ENTITY = rf"(?P<e>[^\n\r.،,;:()\[\]«»\"]+?)(?=\s+(?:{_STOP})|\s*[.،,;:()\n\r]|$)"

_PATTERNS = (
    re.compile(rf"ت[ُّ]?عل[ُّ]?ن\s+{_ENTITY}\s+عن\s+طرح"),          # تُعلن شركة ... عن طرح
    re.compile(rf"تطرح\s+{_ENTITY}"),                              # تطرح شركة ...
    re.compile(rf"مقدم[ةه]?\s+من\s+{_ENTITY}"),                    # مقدمة من شركة ...
    re.compile(rf"لصالح\s+{_ENTITY}"),                             # لصالح شركة ... (guarded)
    re.compile(rf"الجهة المالكة\s*[:：]\s*{_ENTITY}"),              # الجهة المالكة: ...
)


def _clean(entity: str) -> str:
    entity = re.sub(r"\s+", " ", entity or "").strip(" -–—:،,.")
    return entity


def _has_org_word(entity: str) -> bool:
    return any(word in entity for word in ORG_WORDS)


def explicit_owner_from_text(text: str | None) -> tuple[str, str] | None:
    """Return (owner, evidence_phrase) for the first explicit, guarded statement in `text`, else None."""
    if not text:
        return None
    for pattern in _PATTERNS:
        for match in pattern.finditer(text):
            entity = _clean(match.group("e"))
            if not entity or len(entity.split()) > 10 or not _has_org_word(entity):
                continue
            return entity, _clean(match.group(0))
    return None


def explicit_owner_from_texts(texts) -> tuple[str, str] | None:
    """First explicit owner over several text fields (title, description, raw text), in the given order."""
    for text in texts:
        found = explicit_owner_from_text(text if isinstance(text, str) else None)
        if found:
            return found
    return None


def choose_owner(structured_owner: str | None, texts) -> tuple[str | None, str | None]:
    """A structured source owner always wins. Text is used only when the source states no owner.
    Returns (owner, evidence_phrase); evidence is None when the owner came from the structured field or nowhere."""
    if (structured_owner or "").strip():
        return structured_owner.strip(), None
    found = explicit_owner_from_texts(texts)
    return (found[0], found[1]) if found else (None, None)
