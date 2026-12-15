"""Mark existing NCP news-article records as NOT opportunities. Dry run by default. Marks; never deletes.

  python scripts/mark_ncp_news_not_opportunities.py            # dry run: counts and the rows it would mark
  python scripts/mark_ncp_news_not_opportunities.py --apply    # sets the record class and writes one audit event per row

The rule is app/record_class.py (an NCP record on a MediaCenter news page). A row already marked is skipped, so a
re-run changes nothing. Masters are not changed here: a master linked to a news record is reported for review.
Refuses while a sync is RUNNING or RETRYING.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _session import open_session  # noqa: E402

from sqlalchemy import select  # noqa: E402

from app.duplicate_review_admin import audit_event  # noqa: E402
from app.models import Opportunity, Source, SourceOpportunity  # noqa: E402
from app.record_class import NEWS_ARTICLE, classify_record  # noqa: E402
from app.stale_review_rules import SyncRunning, ensure_no_sync_running  # noqa: E402

ACTOR = "SYSTEM:mark_ncp_news_not_opportunities"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    db = open_session()
    try:
        ensure_no_sync_running(db)
    except SyncRunning as error:
        print(f"REFUSED: {error}")
        return 2
    ncp = db.scalar(select(Source).where(Source.source_key == "ncp"))
    rows = db.scalars(select(SourceOpportunity).where(SourceOpportunity.source_id == ncp.id).order_by(SourceOpportunity.id)).all()
    to_mark = [r for r in rows if classify_record("ncp", r.source_url) == NEWS_ARTICLE
               and (r.standardized_data_json or {}).get("record_class") != NEWS_ARTICLE]
    already = sum(1 for r in rows if (r.standardized_data_json or {}).get("record_class") == NEWS_ARTICLE)
    print(f"mode: {'APPLY' if args.apply else 'DRY RUN (nothing written)'}")
    print(f"ncp records: {len(rows)}; already marked: {already}; would mark now: {len(to_mark)}")
    linked = [(r.id, r.master_opportunity_id) for r in to_mark if r.master_opportunity_id]
    for master_id in sorted({m for _, m in linked}):
        master = db.get(Opportunity, master_id)
        print(f"  note: master {master_id} is linked to a news record (status {master.status}); not changed here")
    if args.apply:
        for r in to_mark:
            before = dict(r.standardized_data_json or {})
            r.standardized_data_json = {**before, "record_class": NEWS_ARTICLE, "not_opportunity": True}
            audit_event(db, "SOURCE_RECORD_CLASSIFIED", r.id, {"record_class": before.get("record_class")},
                        {"record_class": NEWS_ARTICLE, "reason": "NCP_MEDIACENTER_NEWS_ARTICLE"}, ACTOR, "NOT_AN_OPPORTUNITY")
        db.commit()
        print(f"marked: {len(to_mark)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
