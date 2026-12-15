"""Type filter: every option's label, value and count match the /api/filters facets.

Health check 2026-12-08: the UI mapped every type it did not know to "غير محدد", so "تأجير مؤقت"
showed as "غير محدد (143)" while filtering temporary rentals (454), and the real "غير محدد" was
dropped as a duplicate label.
"""
import re
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.models import Base, Opportunity

APP_JS = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")


def _label(value):
    """Python mirror of opportunityTypeLabel in app.js (kept in step by test_type_label_helper_source)."""
    text = str(value if value is not None else "").strip()
    if not text:
        return "غير محدد"
    known = {"غير محدد": "غير محدد", "أخرى": "أخرى"}
    return known.get(text) or ("غير محدد" if re.match(r"[A-Za-z]", text) else text)


def _option_rows(values, counts, option_ids):
    """Python mirror of optionRows + the typeFilter fillSelect call."""
    seen, rows = set(), []
    for item in values:
        label, value = _label(item).strip(), option_ids.get(item, item)
        if not label or label == "قيمة مفقودة" or label in seen:
            continue
        count = counts.get(str(item))
        if count is not None and count <= 0:
            continue
        seen.add(label)
        rows.append({"label": label, "value": value, "count": count, "raw": item})
    return rows


def test_type_label_helper_source():
    helper = APP_JS[APP_JS.index("const opportunityTypeLabel"):]
    helper = helper[:helper.index("\n")]
    assert '|| "غير محدد";' not in helper, "unknown Arabic labels must not collapse to غير محدد"
    assert "/^[A-Za-z]/.test(text)" in helper and "return opportunityTypeNames[text] ||" in helper
    call = APP_JS[APP_JS.index('fillSelect("typeFilter"'):]
    call = call[:call.index("\n")]
    # Counts are looked up by the raw API value, not by the display label.
    assert call.rstrip().endswith("counts.types, value => value);")


def test_type_options_match_api_facets(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(main, "engine", engine)
    now = datetime.now(timezone.utc)
    common = dict(primary_publication_platform="fixture", opportunity_owner="جهة", city="الأحساء", status="متاحة",
                  location_confidence_score=.9, location_detection_method="fixture", location_evidence="fixture",
                  data_quality_score=.8, manual_review_required=False, first_seen_at=now, last_seen_at=now,
                  last_updated_at=now, created_at=now, updated_at=now)
    kinds = ["تأجير مؤقت"] * 3 + [None] * 2
    with factory() as db:
        db.add_all([Opportunity(canonical_id=f"TYPE-{i}", title_ar=f"فرصة {i}", normalized_title=f"فرصة {i}",
                                opportunity_type=kind, **common) for i, kind in enumerate(kinds)])
        db.commit()
    client = TestClient(main.app)
    filters = client.get("/api/filters").json()
    counts, ids = filters["option_counts"]["types"], filters["option_ids"]["types"]
    assert set(filters["types"]) == {"تأجير مؤقت", "غير محدد"}
    rows = _option_rows(filters["types"], counts, ids)
    by_label = {row["label"]: row for row in rows}
    assert set(by_label) == {"تأجير مؤقت", "غير محدد"}, "both options are shown, neither is dropped"
    assert by_label["تأجير مؤقت"]["count"] == 3 and by_label["غير محدد"]["count"] == 2
    for row in rows:
        # The label is the API value, and filtering by the option's value returns exactly its count.
        assert row["label"] == row["raw"]
        total = client.get("/api/opportunities", params={"opportunity_type": row["value"]}).json()["total"]
        assert total == row["count"], row
    assert sum(row["count"] for row in rows) == len(kinds)
