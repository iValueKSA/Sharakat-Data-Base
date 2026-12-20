"""Seed the role features: the strategy houses (content, sector mapping, approval flag) and the two strategy permissions'
default roles. Dry-run by default; --apply writes. Idempotent; never overwrites an existing value (an admin edit survives).

  python -m scripts.seed_role_features            # dry-run (default): prints the plan and the sector mapping table
  python -m scripts.seed_role_features --apply    # writes what is missing; nothing else

Refuses while a sync job is RUNNING or RETRYING (exit code 3). Writes one audit event per change. Reads only app/seed/*.json.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXIT_REFUSED_SYNC = 3
EXIT_PENDING = 4
EXIT_REFUSED_CI = 5


def _canonical(sector_id: str) -> str:
    from app.standardization import canonical_value
    return canonical_value("sector", sector_id.split(":", 1)[1])


def mapping_table(content: dict, mapping: dict, counts: dict | None) -> list[dict]:
    """One row per mapped sector: id, label, Al-Ahsa item, AHDA objective, and the DEV count when counts are given."""
    items = {i["id"]: i["title"] for i in content["alahsa"]["pillars"] + content["alahsa"]["enablers"]}
    objectives = {o["id"]: f'{o["id"]} {o["text"][:60]}' for p in content["ahda"]["pillars"] + content["ahda"]["enablers"] for o in p["objectives"]}
    counted = {s["sector_id"]: s["count"] for s in counts["sectors"]} if counts else {}
    rows = []
    for row in mapping["rows"]:
        # The label shown is always the canonical label of the id, never the stored text.
        rows.append({"sector_id": row["sector_id"], "sector_label": _canonical(row["sector_id"]),
                     "alahsa": items.get(row["alahsa_item"], "غير مرتبط") if row["alahsa_item"] else "لا ركيزة مباشرة",
                     "ahda": objectives.get(row["ahda_objective"], "غير مرتبط") if row["ahda_objective"] else "غير مرتبط",
                     "available": counted.get(row["sector_id"], 0) if counts else None})
    return rows


def run(*, apply: bool, session_factory=None, actor_id: int | None = None) -> dict:
    # app imports happen here, not at module level: the command line sets DATABASE_URL first (scripts/_session.py).
    from app import strategy
    from app.database import SessionLocal
    from app.permissions import load_matrix
    from app.main import _visitor_visible_conditions
    factory = session_factory or SessionLocal
    report: dict = {"mode": "apply" if apply else "dry-run"}
    with factory() as db:
        running = strategy.sync_running(db)
        if running:
            report.update({"refused": True, "reason": f"{running} sync job(s) RUNNING or RETRYING: nothing is written", "exit_code": EXIT_REFUSED_SYNC})
            return report
        plan = strategy.seed_plan(db, load_matrix)
        report["plan"] = plan["items"]
        seed_content = strategy.load_seed("strategy.json")
        existing = strategy.page_state(db, _visitor_visible_conditions()) if strategy.read_envelope(db, strategy.CONTENT_KEY) else None
        content = existing["content"] if existing else seed_content["content"]
        mapping = existing and {"rows": existing["mapping"]["rows"]} or seed_content["mapping"]
        counts = existing["counts"] if existing else None
        if counts is None:
            counts = strategy.compute_counts(db, _visitor_visible_conditions(), content, mapping)
        report["sector_mapping"] = mapping_table(content, mapping, counts)
        report["unmatched_sectors"] = [s for s in counts["sectors"] if not s["mapped"]]
        report["available_total"] = counts["available_total"]
        report["ahda_sum_incl_unlinked"] = counts["ahda"]["sum"]
        report["alahsa_sum_incl_unlinked"] = counts["alahsa"]["sum"]
        if apply:
            result = strategy.seed_apply(db, actor_id=actor_id)
            db.commit()
            report["written"] = result["written"]
            report["grants"] = result["grants"]
    return report


def main_cli(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="report only (default)")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--fail-if-pending", action="store_true",
                        help="exit 4 when the run still has something to add, fill or change (use after --apply)")
    parser.add_argument("--database-from-env", action="store_true",
                        help="CI only: use DATABASE_URL from the environment; the default reads the runtime configuration")
    args = parser.parse_args(argv)
    if args.database_from_env and os.environ.get("CI") != "true":
        print("REFUSED: --database-from-env is for GitHub Actions only (it needs CI=true in the environment). "
              "On DEV and on any machine that runs the platform, run without this flag.", file=sys.stderr)
        sys.exit(EXIT_REFUSED_CI)
    if not args.database_from_env:
        scripts_dir = str(Path(__file__).resolve().parent)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import _session  # noqa: F401  (sets DATABASE_URL from the runtime configuration; prints no values)
    result = run(apply=args.apply)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    if result.get("refused"):
        sys.exit(result["exit_code"])
    pending = [item for item in result.get("plan", []) if item["action"] in {"add", "fill", "change", "migrate", "error"}]
    if args.fail_if_pending and pending:
        print(f"PENDING: {len(pending)} item(s) still to add, fill, change or fix", file=sys.stderr)
        sys.exit(EXIT_PENDING)
    return result


if __name__ == "__main__":
    main_cli()
