"""Record persistent 404s for sibling records of multi-record Masters (2026-12-10). Dry-run by default.

A Master with two Furas records for one OBJECTID can have one dead page while the sibling works. The public
page must not show the dead link while a working sibling exists. This command checks each record's own page
(read-only GET) and, for a record answering 404 while a sibling of the same source answers 200, writes one
DOCUMENT_SOURCE_PAGE_NOT_FOUND AuditEvent. The public page then withholds that link (source_links.public_source_links).

Selection is BY CONDITION (see booklet_scope.sibling_404_plan). Idempotent: a record with an active recorded 404
is not listed again. Nothing is published, deleted or re-linked. Refuses while a sync or a document collection run
is RUNNING.

  python scripts/record_sibling_404s.py                 # dry-run (default): lists what would be recorded
  python scripts/record_sibling_404s.py --apply         # records the 404s
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.document_collection.booklet_scope import record_not_found, sibling_404_plan  # noqa: E402
from app.models import DocumentCollectionRun, SyncJob  # noqa: E402

SOURCE_KEY = "furas"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")
RUN_ID = "SIBLING_404_CHECK_2026-12-10"


class RunInProgress(RuntimeError):
    pass


def ensure_nothing_running(db) -> None:
    syncs = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    runs = db.scalars(select(DocumentCollectionRun.id).where(DocumentCollectionRun.status == "RUNNING")).all()
    if syncs or runs:
        raise RunInProgress(f"Refused: sync jobs {sorted(syncs)} or document collection runs {sorted(runs)} in progress.")


def run(*, apply: bool, session_factory=None, status_of=None) -> dict:
    from app.database import SessionLocal
    factory = session_factory or SessionLocal
    with factory() as db:
        ensure_nothing_running(db)
        plan = sibling_404_plan(db, SOURCE_KEY, status_of=status_of, now=datetime.now(timezone.utc))
        result = {"mode": "apply" if apply else "dry-run", "run_id": RUN_ID, "selected": len(plan), "items": plan,
                  "recorded": 0}
        if apply and plan:
            ensure_nothing_running(db)
            result["recorded"] = record_not_found(db, [item["source_opportunity_id"] for item in plan], run_id=RUN_ID)
            db.commit()
        else:
            db.rollback()
    return result


def main_cli(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="list only (default)")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--output", help="also write the full result as JSON to this path")
    args = parser.parse_args(argv)
    try:
        result = run(apply=args.apply)
    except RunInProgress as exc:
        raise SystemExit(str(exc))
    print(f"mode={result['mode']} selected={result['selected']} recorded={result['recorded']}")
    for item in result["items"]:
        print(f"  record {item['source_opportunity_id']} master {item['master_id']} 404; working sibling(s) {item['working_sibling_ids']}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
