"""Publish the questionnaire version whose location question offers the five towns on the map.

  python scripts/investor_questionnaire_towns.py            # dry-run (default): reports the plan, writes nothing
  python scripts/investor_questionnaire_towns.py --apply    # creates the next version, then audits the change

Rules:
  * Dry-run by default. Idempotent: when the current version already offers the towns, nothing is created.
  * Refuses while any source sync job is RUNNING or RETRYING.
  * Creates a new version through the questionnaire copy path (no row is edited by hand). Old answers keep their version.
  * Take a DEV/live backup first (python -m sharakat_runtime backup).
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

from app.models import SyncJob  # noqa: E402


def run(*, apply: bool, actor_user_id: int | None = None, session_factory=None) -> dict:
    from app.database import SessionLocal
    from app.investors import questionnaire
    from app.security import audit
    factory = session_factory or SessionLocal
    with factory() as db:
        running = db.scalar(select(SyncJob.id).where(SyncJob.job_state.in_(["RUNNING", "RETRYING"])).limit(1))
        plan = questionnaire.town_location_plan(db)
        report = {"mode": "apply" if apply else "dry-run", "sync_running": running is not None, "plan": plan}
        if running is not None:
            report["result"] = "refused: a source sync is RUNNING or RETRYING; nothing changed"
            return report
        if not apply:
            report["result"] = "dry-run: nothing written"
            return report
        if plan["status"] != "would_publish":
            report["result"] = f"nothing to do ({plan['status']})"
            return report
        outcome = questionnaire.publish_town_locations(db, actor_user_id)
        audit(db, "INVESTOR_QUESTIONNAIRE_TOWNS_PUBLISHED", actor_user_id, "questionnaire_versions",
              str(outcome.get("version_no")), metadata={"from_version": outcome.get("from_version")})
        db.commit()
        report["result"] = "applied"
        report["outcome"] = outcome
        return report


def main_cli(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="report only (default)")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--actor-user-id", type=int, default=None, help="staff user recorded on the new version")
    args = parser.parse_args(argv)
    result = run(apply=args.apply, actor_user_id=args.actor_user_id)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
    return result


if __name__ == "__main__":
    main_cli()
