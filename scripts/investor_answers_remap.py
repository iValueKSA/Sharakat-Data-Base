"""Move investors' retired questionnaire answers to the current version's equivalent options.

  python scripts/investor_answers_remap.py            # dry-run (default): reports the plan, writes nothing
  python scripts/investor_answers_remap.py --apply    # copies the answers into the current version, then audits

Rules:
  * Dry-run by default. Idempotent: an investor is moved only while one of their answers is retired in the current
    version; after an apply that investor is on the current version and is skipped.
  * A retired pick moves to the current option with the same meaning (same question, same maps_to, e.g. the legacy
    city العمران goes to the town العمران). A pick with no equivalent is dropped; every drop is listed in the report
    and in the audit row of that investor. Nothing is deleted: the old version's rows stay as they are.
  * Refuses while any source sync job is RUNNING or RETRYING.
  * Take a DEV/live backup first (python -m sharakat_runtime backup).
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
    factory = session_factory or SessionLocal
    with factory() as db:
        running = db.scalar(select(SyncJob.id).where(SyncJob.job_state.in_(["RUNNING", "RETRYING"])).limit(1))
        report, work = questionnaire.remap_work(db)
        report = {"mode": "apply" if apply else "dry-run", "sync_running": running is not None, "plan": report}
        if running is not None:
            report["result"] = "refused: a source sync is RUNNING or RETRYING; nothing changed"
            return report
        if not apply:
            report["result"] = "dry-run: nothing written"
            return report
        if not work:
            report["result"] = "nothing to do"
            return report
        current = questionnaire.current_version(db)
        moved = questionnaire.remap_apply(db, actor_user_id, work, current.id)
        db.commit()
        report["result"] = "applied"
        report["investors_moved"] = moved
        return report


def main_cli(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="report only (default)")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--actor-user-id", type=int, default=None, help="staff user recorded in the audit rows")
    args = parser.parse_args(argv)
    result = run(apply=args.apply, actor_user_id=args.actor_user_id)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
    return result


if __name__ == "__main__":
    main_cli()
