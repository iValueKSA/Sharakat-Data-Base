"""Read-only dry run: likely cross-source duplicate pairs among available masters. Writes nothing.

  python scripts/find_cross_source_duplicates.py

The rules are in app/duplicate_candidate_finder.py. Lists each pair with its confidence and reason, marks pairs that
already have a candidate row, and shows the available count after merging the HIGH pairs and after all open pairs.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _session import open_session  # noqa: E402  (sets DATABASE_URL before any app import)

from app.duplicate_candidate_finder import find_pairs  # noqa: E402


def main() -> int:
    db = open_session()
    found = find_pairs(db)
    pairs = found["pairs"]
    print(f"available masters checked: {found['available']} (with area >= 10 m²: {found['usable']})")
    open_pairs = [p for p in pairs if p.existing != "REJECTED"]
    print(f"likely duplicate pairs (open): {len(open_pairs)}; previously rejected, not proposed: {len(found['rejected'])}")
    for pair in open_pairs:
        print(f"- [{pair.confidence}] {pair.left.id} ({pair.left.land_area_sqm:g} m²) <-> {pair.right.id} ({pair.right.land_area_sqm:g} m²); existing candidate: {pair.existing}")
        print(f"    {pair.reason}")
    available_ids = {p.left.id for p in pairs} | {p.right.id for p in pairs}
    def count_after(selected):
        par = {i: i for i in available_ids}
        def find(node):
            while par[node] != node:
                node = par[node]
            return node
        for pair in selected:
            par[find(pair.left.id)] = find(pair.right.id)
        return found["available"] - sum(1 for i in available_ids if find(i) != i)
    print(f"available now: {found['available']}")
    print(f"after merging the HIGH pairs only: {count_after([p for p in open_pairs if p.confidence == 'HIGH'])}")
    print(f"after merging all open pairs: {count_after(open_pairs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
