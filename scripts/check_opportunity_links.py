"""Link check for available opportunities (owner decision, 2026-12-16).

Every linked source record of every available Master gets one rate-limited GET. The result is classified as
OK, REDIRECTED, BLOCKED_HERE, GENERIC, DEAD (404/410) or MISSING (no URL). A DEAD result counts as a first strike
only; it becomes DEAD on a later check at least 24 hours after the first (app/link_status.py).

  python scripts/check_opportunity_links.py                       # report only: XLSX in the temp folder, nothing stored
  python scripts/check_opportunity_links.py --apply               # also store the statuses and write one audit summary
  python scripts/check_opportunity_links.py --source invest-saudi # one source
  python scripts/check_opportunity_links.py --limit 20

--apply refuses while a sync job is RUNNING or RETRYING. Running it again with the same results changes nothing.
Requests identify this tool only; no personal data is sent. A block (403, timeout) is reported as BLOCKED_HERE, never DEAD.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _session  # noqa: E402,F401  sets DATABASE_URL from the runtime config before app imports; prints nothing


def _progress(result: dict) -> None:
    print(f"[{result['source_key']}] {result['status']} {result.get('http_status') or result.get('error') or ''}", flush=True)


def write_xlsx(results, summary, changes, path) -> None:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "summary"
    ws.append(["source", "status", "count"])
    for source, counts in summary["by_source"].items():
        for status, count in sorted(counts.items()):
            ws.append([source, status, count])
    ws.append([])
    for key, value in summary["totals"].items():
        ws.append([key, value])
    links = wb.create_sheet("links")
    links.append(["master id", "title", "source", "source record id", "status", "http status", "url", "final url", "error"])
    for r in results:
        links.append([r["master_id"], r["title"], r["source_key"], r["source_record_id"], r["status"], r.get("http_status"),
                      r["url"], r.get("final_url"), r.get("error")])
    shown = wb.create_sheet("display changes")
    shown.append(["master id", "title", "before (url)", "before (label)", "after (url)", "after (label)"])
    for row in changes:
        shown.append(row)
    wb.save(path)


def summarise(results) -> dict:
    by_source = defaultdict(Counter)
    for r in results:
        by_source[r["source_key"]][r["status"]] += 1
    masters = {r["master_id"] for r in results}
    return {"by_source": {k: dict(v) for k, v in by_source.items()},
            "totals": {"links checked": len(results), "masters with at least one link": len(masters)}}


def main_cli(argv=None) -> dict:
    # The summary uses Arabic labels; the Windows console may be cp1252, so print as UTF-8.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from app.database import SessionLocal
    from app.link_status import (SyncRunning, apply_results, collect_targets, display_links, ensure_no_sync_running,
                                 run_checks)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="store the statuses (default: report only)")
    parser.add_argument("--source", help="only this source key")
    parser.add_argument("--limit", type=int, help="check at most this many links")
    parser.add_argument("--output", help="XLSX report path (default: temp folder)")
    args = parser.parse_args(argv)

    with SessionLocal() as db:
        items = collect_targets(db, source_key=args.source, limit=args.limit)
        before = display_links(db, {i["master_id"] for i in items})
        if args.apply:
            ensure_no_sync_running(db)
    print(f"links to check: {len(items)}", flush=True)
    results = run_checks(items, progress=_progress)
    summary = summarise(results)
    apply_summary = None
    if args.apply:
        try:
            with SessionLocal() as db:
                apply_summary = apply_results(db, results, now=datetime.now(timezone.utc), run_mode="manual")
                after = display_links(db, {i["master_id"] for i in items})
                db.commit()
        except SyncRunning as exc:
            raise SystemExit(str(exc))
    else:
        with SessionLocal() as db:
            after = display_links(db, {i["master_id"] for i in items})
    changes = []
    for master_id in sorted(before):
        b, a = before[master_id], after.get(master_id, {})
        if (b.get("url"), b.get("label")) != (a.get("url"), a.get("label")):
            title = next((i["title"] for i in items if i["master_id"] == master_id), "")
            changes.append([master_id, title, b.get("url"), b.get("label"), a.get("url"), a.get("label")])
    source_page = sorted(m for m, a in after.items() if a.get("label") == "صفحة المصدر")
    summary["totals"].update({"opportunities whose displayed link changes": len(changes),
                              "opportunities showing صفحة المصدر after": len(source_page)})
    path = args.output or os.path.join(tempfile.gettempdir(), f"rasd_audit_links_{datetime.now():%Y%m%d_%H%M%S}.xlsx")
    write_xlsx(results, summary, changes, path)
    for source, counts in summary["by_source"].items():
        print(f"  {source}: {counts}")
    print(f"mode={'apply' if args.apply else 'report-only'}")
    if apply_summary:
        print(f"records changed: {apply_summary['changed_records']}")
    for key, value in summary["totals"].items():
        print(f"{key}: {value}")
    print(f"masters showing صفحة المصدر: {source_page}")
    print(f"Report: {path}")
    return {"summary": summary, "applied": apply_summary, "changes": changes, "source_page_masters": source_page}


if __name__ == "__main__":
    main_cli()
