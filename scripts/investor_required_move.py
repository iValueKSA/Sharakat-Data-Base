"""Move the investor questionnaire's "required" flags from the old settings row onto the question rows.

  python scripts/investor_required_move.py            # dry-run (default): reports what would change, writes nothing
  python scripts/investor_required_move.py --apply    # sets is_required on the listed questions, then removes the old row

Rules:
  * Dry-run by default. Idempotent: a question already marked required is left as it is; a second --apply changes nothing.
  * Refuses while any source sync job is RUNNING or RETRYING.
  * Refuses to delete the old row when any listed question is missing from its version (nothing is changed then).
  * Writes one audit event when it applies a change.
Requires migration 0037 (questionnaire_questions.is_required) to be applied.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.models import QuestionnaireQuestion, QuestionnaireVersion, SyncJob, SystemSetting  # noqa: E402

OLD_SETTING = "investor_questionnaire_required"


def _old_map(db) -> dict:
    row = db.scalar(select(SystemSetting).where(SystemSetting.key == OLD_SETTING))
    if row is None or not row.value:
        return {}
    try:
        data = json.loads(row.value)
    except ValueError:
        return {}
    return {str(k): list(v) for k, v in data.items()} if isinstance(data, dict) else {}


def plan(db) -> dict:
    running = db.scalar(select(SyncJob.id).where(SyncJob.job_state.in_(["RUNNING", "RETRYING"])).limit(1))
    old = _old_map(db)
    items = []
    for version_no, keys in sorted(old.items(), key=lambda pair: int(pair[0]) if pair[0].isdigit() else 0):
        version = db.scalar(select(QuestionnaireVersion).where(QuestionnaireVersion.version_no == int(version_no))) \
            if version_no.isdigit() else None
        for key in keys:
            if version is None:
                items.append({"version_no": version_no, "key": key, "status": "missing_version"})
                continue
            row = db.scalar(select(QuestionnaireQuestion).where(QuestionnaireQuestion.version_id == version.id,
                                                                QuestionnaireQuestion.question_key == key))
            if row is None:
                items.append({"version_no": version_no, "key": key, "status": "missing_question"})
            elif row.is_required:
                items.append({"version_no": version_no, "key": key, "status": "already_required"})
            else:
                items.append({"version_no": version_no, "key": key, "status": "would_set_required"})
    return {"sync_running": running is not None, "old_row_present": bool(old) or db.scalar(
        select(SystemSetting.id).where(SystemSetting.key == OLD_SETTING)) is not None, "items": items}


def run(*, apply: bool, session_factory=None) -> dict:
    from app.database import SessionLocal
    from app.security import audit
    factory = session_factory or SessionLocal
    with factory() as db:
        report = plan(db)
        report["mode"] = "apply" if apply else "dry-run"
        blocking = [i for i in report["items"] if i["status"] in ("missing_version", "missing_question")]
        if report["sync_running"]:
            report["result"] = "refused: a source sync is RUNNING or RETRYING; nothing changed"
            return report
        if not apply:
            report["result"] = "dry-run: nothing written"
            return report
        if blocking:
            report["result"] = "refused: some listed questions do not exist; nothing changed"
            return report
        changed = 0
        for item in report["items"]:
            if item["status"] != "would_set_required":
                continue
            version = db.scalar(select(QuestionnaireVersion).where(QuestionnaireVersion.version_no == int(item["version_no"])))
            row = db.scalar(select(QuestionnaireQuestion).where(QuestionnaireQuestion.version_id == version.id,
                                                                QuestionnaireQuestion.question_key == item["key"]))
            row.is_required = True
            changed += 1
        old = db.scalar(select(SystemSetting).where(SystemSetting.key == OLD_SETTING))
        if old is not None:
            db.delete(old)
        audit(db, "INVESTOR_REQUIRED_FLAGS_MOVED", None, "questionnaire_questions", "required-flags",
              metadata={"questions_set_required": changed, "old_setting_removed": old is not None})
        db.commit()
        report["questions_set_required"] = changed
        report["old_setting_removed"] = old is not None
        report["result"] = "applied"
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
