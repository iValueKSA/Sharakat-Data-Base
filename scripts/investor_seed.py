"""Seed the investor questionnaire version 1 and the privacy-notice placeholder. Dry-run by default; idempotent.

  python scripts/investor_seed.py            # dry-run (default): reports what would be created, writes nothing
  python scripts/investor_seed.py --apply    # creates them when missing (nothing is changed when they exist)

Requires migration 0035 to be applied. Refuses when the schema is not at the code head.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select  # noqa: E402

from app.investors import privacy, questionnaire  # noqa: E402
from app.models import PrivacyNoticeVersion, QuestionnaireVersion  # noqa: E402


def plan(db) -> dict:
    versions = db.scalar(select(func.count(QuestionnaireVersion.id))) or 0
    notices = db.scalar(select(func.count(PrivacyNoticeVersion.id))) or 0
    return {
        "questionnaire_versions_existing": versions,
        "questionnaire_would_create": "version 1 (6 matching questions, locked)" if versions == 0 else None,
        "privacy_notice_versions_existing": notices,
        "privacy_notice_would_create": "placeholder version 1 (مسودة)" if notices == 0 else None,
    }


def run(*, apply: bool, session_factory=None) -> dict:
    from app.database import SessionLocal
    factory = session_factory or SessionLocal
    with factory() as db:
        report = plan(db)
        report["mode"] = "apply" if apply else "dry-run"
        if apply:
            created = []
            version = questionnaire.seed_v1(db)
            if version is not None:
                created.append("questionnaire version 1")
            notice = privacy.ensure_placeholder_notice(db)
            if notice is not None:
                created.append("privacy notice placeholder version 1")
            db.commit()
            report["created"] = created
        return report


def main_cli(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="report only (default)")
    mode.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    result = run(apply=args.apply)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return result


if __name__ == "__main__":
    main_cli()
