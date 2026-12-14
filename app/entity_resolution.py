from __future__ import annotations

import difflib
import math
import re

from .asset_facility_types import source_asset_type_candidates
from .normalization import comparison_title, normalize_arabic, normalize_reference, parse_number
from .lot_numbers import lot_numbers_conflict


IDENTITY_MATCHING_POLICY_VERSION = 2

# Only the platform fields reviewed as true opportunity references participate in
# deterministic cross-source matching. Other adapters may expose a database key,
# article slug, or numeric API id in a similarly named field.
OFFICIAL_REFERENCE_SOURCE_FIELDS = {"furas", "invest-saudi"}


def _trusted_official_reference(record, source_key: str) -> str | None:
    """Return a source-verified official reference, never a technical listing ID."""
    raw = getattr(record, "raw_data_json", None) or {}
    if not isinstance(raw, dict):
        return None
    if source_key == "furas":
        value = (raw.get("attributes") or {}).get("OPPORTUNITYID")
    elif source_key == "invest-saudi" and raw.get("source_record_family") == "project":
        value = (raw.get("modalData") or {}).get("opportunityNumber")
    else:
        return None
    value = normalize_reference(str(value or ""))
    record_value = normalize_reference(str(getattr(record, "source_reference_number", None) or ""))
    return value if value and value == record_value else None


def normalize_owner(value: str | None) -> str:
    """Normalize agency aliases without conflating the source platform with the asset owner."""
    text = normalize_arabic(value)
    text = re.sub(r"\b(امان[هة]|محافظ[هة]|بلدي[هة])\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def lifecycle_status(status: str | None, master_status: str | None = None) -> str:
    """Return a canonical lifecycle label while leaving source status text untouched."""
    value = normalize_arabic(status or master_status)
    if value in {"announced", "منشورة", "published", "متاحة", "available", "active"}:
        return "ACTIVE"
    if value in {"منتهية", "منتهي", "expired", "expired opportunity"}:
        return "EXPIRED"
    if value in {"deleted", "removed from source", "removed_from_source", "أزيلت من المصدر"}:
        return "REMOVED_FROM_SOURCE"
    if value in {"ملغاة", "ملغي", "cancelled", "canceled", "cancel"}:
        return "CANCELLED"
    if value in {"تم الترسية", "مرسى", "awarded", "award"}:
        return "AWARDED"
    if value in {"غير محددة", "unspecified", ""}:
        return "UNSPECIFIED"
    return "UNKNOWN"


# Furas OPPORTUNITYDESCRIPTION ends with " - <activity> - <sub-activity> - <facility>", where the
# activity is "الأنشطة ..." or "أنشطة ..." (e.g. "- أنشطة الصيانة والتصليح والتركيب - تشاليح سيارات - معمل").
# Comparison only: stored text is never changed. The earlier pattern matched "الأنشطة" only.
FURAS_TAXONOMY_SUFFIX = re.compile(r"\s+-\s*(?:ال)?أنشطة(?=\s|$)")


def strip_furas_taxonomy_suffix(text) -> str:
    """The description without a trailing Furas taxonomy suffix (for comparison only)."""
    return FURAS_TAXONOMY_SUFFIX.split(str(text), maxsplit=1)[0]


def description_comparison_key(text) -> str:
    """Strict comparison form: suffix stripped, Arabic normalized, spaces and punctuation removed.

    Two descriptions with the same key differ only in formatting (hamza, spacing, "67/1" vs "67 1").
    A dropped or changed word gives a different key, unlike the fuzzy similarity in values_equivalent.
    """
    return re.sub(r"[\W_]+", "", normalize_arabic(strip_furas_taxonomy_suffix(text)))


def values_equivalent(field: str, left, right) -> bool:
    """Compare canonical values without treating source formatting as a factual conflict."""
    if left == right:
        return True
    if left is None or right is None:
        return False
    if field == "opportunity_owner":
        return normalize_owner(str(left)) == normalize_owner(str(right))
    if field == "status":
        left_status=lifecycle_status(str(left));right_status=lifecycle_status(str(right))
        # An unspecified source value is an absence of evidence, not a competing
        # lifecycle assertion. Unknown evidence remains distinct for review.
        return left_status == right_status or "UNSPECIFIED" in (left_status,right_status)
    if field in {"title_ar", "normalized_title", "short_description", "full_description"}:
        a = strip_furas_taxonomy_suffix(left)
        b = strip_furas_taxonomy_suffix(right)
        return _title_similarity(a, b) >= .92
    if field == "reference_number":
        return normalize_reference(str(left)) == normalize_reference(str(right))
    if field in {"land_area_sqm", "latitude", "longitude", "contract_duration_years", "investment_value"}:
        try:
            return abs(float(left) - float(right)) < 1e-6
        except (TypeError, ValueError):
            return False
    return False


def _source_facts(row) -> dict:
    raw = row.raw_data_json or {}
    attrs = raw.get("attributes", {}) if isinstance(raw, dict) else {}
    details = raw.get("details", {}) if isinstance(raw, dict) else {}
    geometry = raw.get("geometry", {}) if isinstance(raw, dict) else {}
    reference = row.source_reference_number
    title = row.source_title or ""
    # The Furas taxonomy suffix ("- أنشطة ..." / "- الأنشطة ...") is not part of the opportunity's title.
    core_title = strip_furas_taxonomy_suffix(title).strip()
    location = " ".join(x for x in (
        row.raw_location,
        str(attrs.get("CITYNAME") or "").strip(),
        str(attrs.get("DISTRICT") or "").strip(),
        str(attrs.get("STREET") or "").strip(),
        str(attrs.get("SUBMUNICIPALITYARNAME") or "").strip(),
    ) if x)
    area = parse_number(row.raw_area)
    # User decision D1 (app/furas_duration.py): only an Investment's DURATION is months; a temporary
    # rental's is not stated by the source and is never converted or compared.
    from .furas_duration import MONTHS, decide as furas_duration_decision
    furas_decision = furas_duration_decision(attrs)
    furas_months = furas_decision["months"] if furas_decision and furas_decision["status"] == MONTHS else None
    duration_years = (furas_months / 12) if furas_months is not None else parse_number(details.get("مدة العقد"))
    deadline = (row.raw_dates or {}).get("deadline")
    published = raw.get("publication_date")
    owner = row.source_owner
    if attrs.get("AMANA"):
        owner = attrs.get("AMANA")
    plot_context = re.search(r"(?:القطع|القطعة|قطعة|للقطع|للقطعة|plot)\s*(?:رقم)?\s*(.*?)(?=\s+(?:لنشاط|بالمخطط|بمدينة|في نشاط)|$)", core_title, re.I)
    plot_text = plot_context.group(0) if plot_context else ""
    plot_tokens = tuple(re.findall(r"\d+\s*(?:/\s*[ء-ي\w]+)?", plot_context.group(1))) if plot_context else ()
    plot_tokens = tuple(re.sub(r"[^0-9ء-ي]", "", normalize_arabic(token)) for token in plot_tokens)
    plan_context = re.search(r"(?:المخطط|مخطط)\s*\(?\s*(?:رقم\s*)?(.*?)(?=\s+(?:بمدينة|بصناعية|لنشاط|في نشاط)|$)", core_title)
    plan_id = "".join(re.findall(r"\d+", plan_context.group(1))) if plan_context else None
    source_key = row.source.source_key if row.source else ""
    asset_values, _ = source_asset_type_candidates(source_key, raw)
    return {
        "source_key": source_key,
        "source_opportunity_id": row.source_opportunity_id,
        "reference": reference,
        "normalized_reference": normalize_reference(reference),
        "title": title,
        "core_title": core_title,
        "location": location,
        "location_norm": normalize_arabic(location),
        "owner": owner or "",
        "owner_norm": normalize_owner(owner),
        "area_sqm": area,
        "duration_years": duration_years,
        "deadline": deadline,
        "publication_date": published,
        "status": row.raw_status,
        "lifecycle_status": lifecycle_status(row.raw_status),
        "activity": details.get("نوع النشاط") or attrs.get("ACTIVITYTYPE") or "",
        "asset_type": " | ".join(asset_values),
        "plot_text": plot_text,
        "plot_tokens": plot_tokens,
        "plan_id": plan_id,
        "latitude": geometry.get("y"),
        "longitude": geometry.get("x"),
        "source_url": row.source_url,
        "raw": raw,
    }


def _title_similarity(a: str, b: str) -> float:
    a = re.split(r"\s+-\s*الأنشطة\b", a, maxsplit=1)[0]
    b = re.split(r"\s+-\s*الأنشطة\b", b, maxsplit=1)[0]
    at = set(comparison_title(a).split())
    bt = set(comparison_title(b).split())
    token = len(at & bt) / len(at | bt) if at and bt else 0.0
    sequence = difflib.SequenceMatcher(None, normalize_arabic(a), normalize_arabic(b)).ratio()
    return round(max(token, sequence), 4)


def _location_similarity(a: dict, b: dict) -> tuple[float, list[str]]:
    an, bn = a["location_norm"], b["location_norm"]
    evidence = []
    if an and bn and an == bn:
        return 1.0, ["same normalized location"]
    # Prefer locality/site names that appear in the other source's title or structured GIS location.
    a_tokens = {t for t in an.split() if t not in {"الاحساء", "احساء", "المنطقه", "الشرقيه"}}
    b_tokens = {t for t in bn.split() if t not in {"الاحساء", "احساء", "المنطقه", "الشرقيه"}}
    at = normalize_arabic(a["title"])
    bt = normalize_arabic(b["title"])
    shared = a_tokens & b_tokens
    if shared:
        evidence.append("shared locality/site tokens: " + ", ".join(sorted(shared)))
    if a_tokens and all(tok in bt for tok in a_tokens):
        return .92, evidence + ["source A locality appears in source B title"]
    if b_tokens and all(tok in at for tok in b_tokens):
        return .92, evidence + ["source B locality appears in source A title"]
    if shared:
        return min(.9, .45 + .45 * len(shared) / max(1, min(len(a_tokens), len(b_tokens)))), evidence
    try:
        if all(a.get(k) is not None and b.get(k) is not None for k in ("latitude", "longitude")):
            lat1, lon1 = math.radians(float(a["latitude"])), math.radians(float(a["longitude"]))
            lat2, lon2 = math.radians(float(b["latitude"])), math.radians(float(b["longitude"]))
            dlat, dlon = lat2-lat1, lon2-lon1
            h = math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
            meters = 6_371_000 * 2 * math.asin(math.sqrt(h))
            return (1.0 if meters <= 250 else .85 if meters <= 1000 else .5 if meters <= 5000 else .1), [f"coordinates are {meters:.0f} m apart"]
    except (TypeError, ValueError):
        pass
    return 0.0, []


def compare_source_records(left, right) -> dict:
    """Explain a pair without merging it. Missing evidence is left unknown, not treated as a match."""
    a, b = _source_facts(left), _source_facts(right)
    semantic_a=(a["raw"].get("record_semantic_type") or "").strip().upper() if isinstance(a["raw"],dict) else ""
    semantic_b=(b["raw"].get("record_semantic_type") or "").strip().upper() if isinstance(b["raw"],dict) else ""
    semantic_compatible=not semantic_a or not semantic_b or semantic_a==semantic_b
    title = _title_similarity(a["core_title"], b["core_title"])
    location, location_reasons = _location_similarity(a, b)
    # A missing location on one side is unknown, not a contradiction: it leaves the location term out of the score.
    location_unknown = (not a["location_norm"] or not b["location_norm"]) and not location_reasons
    if a["area_sqm"] is not None and b["area_sqm"] is not None and max(a["area_sqm"], b["area_sqm"]) > 0:
        area_diff = abs(a["area_sqm"] - b["area_sqm"])
        area_diff_pct = area_diff / max(a["area_sqm"], b["area_sqm"]) * 100
        area_similarity = round(max(0, 1 - area_diff_pct / 100), 4)
    else:
        area_diff = area_diff_pct = area_similarity = None
    exact_ref = bool(a["normalized_reference"] and a["normalized_reference"] == b["normalized_reference"])
    source_a = a["source_key"]
    source_b = b["source_key"]
    trusted_ref_a = _trusted_official_reference(left, source_a)
    trusted_ref_b = _trusted_official_reference(right, source_b)
    trusted_ref_match = bool(exact_ref and source_a != source_b and trusted_ref_a and trusted_ref_b)
    a_plot_numbers = tuple(re.findall(r"\d+", " ".join(a["plot_tokens"])))
    b_plot_numbers = tuple(re.findall(r"\d+", " ".join(b["plot_tokens"])))
    plot_match = bool(a_plot_numbers and b_plot_numbers and a_plot_numbers == b_plot_numbers)
    plan_match = bool(a["plan_id"] and b["plan_id"] and a["plan_id"] == b["plan_id"])
    plot_conflict = bool(a_plot_numbers and b_plot_numbers and a_plot_numbers != b_plot_numbers)
    owner_match = bool(a["owner_norm"] and b["owner_norm"] and a["owner_norm"] == b["owner_norm"])
    duration_match = bool(a["duration_years"] is not None and b["duration_years"] is not None and abs(a["duration_years"]-b["duration_years"]) <= .1)
    deadline_match = bool(a["deadline"] and b["deadline"] and a["deadline"] == b["deadline"])
    title_proxy = title  # Neither current source exposes a distinct, full narrative description.
    weights = {"title_similarity": .35, "location_similarity": .25, "area_similarity": .2,
               "owner_match": .08, "duration_match": .05, "deadline_match": .04, "plot_match": .03}
    values = {"title_similarity": title, "location_similarity": None if location_unknown else location,
              "area_similarity": area_similarity, "owner_match": float(owner_match),
              "duration_match": float(duration_match), "deadline_match": float(deadline_match),
              "plot_match": float(plot_match or plan_match)}
    used = [(weights[k], float(v)) for k, v in values.items() if v is not None]
    score = sum(w*v for w, v in used) / sum(w for w, _ in used)
    if trusted_ref_match:
        score = max(score, .99)
    # Neutral location: a candidate only when the areas are equal within 1% and the titles match (>= .95). Never auto-merged.
    neutral_gate = bool(location_unknown and area_diff_pct is not None and area_diff_pct <= 1 and title >= .95)
    if location_unknown and not neutral_gate and not trusted_ref_match:
        score = min(score, .5)
    # Different lot, plot or unit numbers in the titles: different opportunities, whatever else matches.
    lot_conflict = lot_numbers_conflict(a["core_title"], b["core_title"])
    if lot_conflict:
        score = 0.0
    positives = []
    contradictions = []
    if trusted_ref_match: positives.append("same source-verified normalized official reference")
    elif exact_ref: positives.append("same normalized reference string; source semantics require review")
    if title >= .8: positives.append(f"strong title similarity ({title:.0%})")
    positives.extend(location_reasons)
    if plot_match: positives.append("matching parcel/plot wording")
    if plan_match: positives.append("matching subdivision plan number")
    if area_diff_pct is not None and area_diff_pct <= 2: positives.append(f"area differs by {area_diff_pct:.2f}%")
    elif area_diff_pct is not None and area_diff_pct > 10: contradictions.append(f"area differs by {area_diff_pct:.1f}%")
    if owner_match: positives.append("same normalized owner/municipality")
    if duration_match: positives.append("same contract duration")
    if deadline_match: positives.append("same submission deadline")
    if a["normalized_reference"] and b["normalized_reference"] and a["normalized_reference"] != b["normalized_reference"]:
        # Different platform IDs are not a contradiction when one platform has no propagated reference.
        contradictions.append("source identifiers differ; each belongs to its own platform")
    if plot_conflict:
        contradictions.append("conflicting parcel/plot identifiers")
    if lot_conflict:
        contradictions.append("different lot, plot or unit numbers in the titles")
    owner_conflict = bool(a["owner_norm"] and b["owner_norm"] and a["owner_norm"] != b["owner_norm"])
    if owner_conflict:
        contradictions.append("owner/municipality values differ after normalization")
    if a["area_sqm"] is not None and b["area_sqm"] is not None and area_diff_pct is not None and area_diff_pct <= 2:
        area_compatible = True
    else:
        area_compatible = a["area_sqm"] is None or b["area_sqm"] is None
    # A locality label such as "العيون" is too broad to establish the same site.
    # Require a parcel/plan identity; title plus city/area is not enough.
    strong_site = bool(plot_match or plan_match)
    strong_composite_match = (
        title >= .92 and owner_match and strong_site and not plot_conflict and not owner_conflict and area_compatible
        and (a["duration_years"] is None or b["duration_years"] is None or duration_match)
    )
    reference_conflict = bool(trusted_ref_a and trusted_ref_b and trusted_ref_a != trusted_ref_b)
    auto_merge_safe = bool(
        source_a != source_b
        and semantic_compatible
        and not location_unknown
        and not lot_conflict
        and not plot_conflict
        and not owner_conflict
        and not reference_conflict
        and (
            trusted_ref_match
            or (strong_composite_match and score >= .90 and not reference_conflict)
        )
    )
    if not semantic_compatible:
        # Different business entities (for example, a destination and an actual
        # investment offer) must not become fuzzy duplicate candidates.
        score=0.0;auto_merge_safe=False;strong_composite_match=False
    return {
        "source_a": a, "source_b": b,
        "semantic_type_a":semantic_a or None,"semantic_type_b":semantic_b or None,
        "semantic_compatible":semantic_compatible,
        "exact_identifier_match": exact_ref,
        "same_normalized_reference": exact_ref,
        "trusted_official_reference_match": trusted_ref_match,
        "official_reference_conflict": reference_conflict,
        "title_similarity": title,
        "location_similarity": location,
        "location_unknown": location_unknown,
        "neutral_location_gate": neutral_gate,
        "lot_conflict": lot_conflict,
        "location_evidence": location_reasons,
        "area_similarity": area_similarity,
        "area_difference_sqm": area_diff,
        "area_difference_percentage": area_diff_pct,
        "description_similarity": title_proxy,
        "description_similarity_basis": "title proxy; no separate full description exposed",
        "owner_match": owner_match,
        "plot_match": plot_match,
        "plan_match": plan_match,
        "plot_conflict": plot_conflict,
        "duration_match": duration_match,
        "deadline_match": deadline_match,
        "current_duplicate_score": round(score, 4),
        "positive_evidence": positives,
        "contradicting_evidence": contradictions,
        "strong_composite_match": strong_composite_match,
        "auto_merge_safe": auto_merge_safe,
    }
