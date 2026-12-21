"""CI check: after a published start on a fresh database, the managed settings must equal app/managed/.

  python scripts/check_managed_settings.py        # reads DATABASE_URL from the environment (CI only)

Exit 0 when the database matches the files and the fingerprints are equal; exit 1 otherwise. Read only.
Run it after the published runtime has started (its start synchronises the managed settings).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    if os.environ.get("CI") != "true":
        print("REFUSED: this check is for GitHub Actions (CI=true).", file=sys.stderr)
        return 2
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app import managed_settings as ms
    with sessionmaker(bind=create_engine(os.environ["DATABASE_URL"]), expire_on_commit=False)() as db:
        state = ms.status(db)
    print(f"managed settings: {'equal' if state['matches_files'] else 'DIFFERENT'}; fingerprint {state['fingerprint']}")
    for line in ms.describe_differences(state["differences"]):
        print(line)
    for problem in state["problems"]:
        print("problem:", problem)
    if state["fingerprint"] != state["fingerprint_files"] or not state["matches_files"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
