"""Export the managed settings from the DEV database to app/managed/ (plain Arabic output).

  python -m scripts.export_managed_settings            # dry-run (default): lists what differs, writes nothing
  python -m scripts.export_managed_settings --apply    # writes the differing files in app/managed/ only
  python -m scripts.export_managed_settings --check    # exit 0 when identical to the files, 1 when they differ

Reads the database only (SELECT). Never writes to the database. Output files are stable UTF-8 JSON (sorted keys,
one file per setting) so that git diffs stay readable.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXIT_DIFFERENT = 1


def run(*, apply: bool, check: bool, session=None) -> tuple[int, list[str]]:
    """Returns (exit code, lines to print). `session` is injected by tests; the command opens the DEV database."""
    if session is None:
        from scripts import _session  # noqa: F401 - sets DATABASE_URL before any app import
        session = _session.open_session()
    from app import managed_settings as ms
    try:
        db_values = ms.canonical_values(session)
    finally:
        session.rollback()
        session.close()
    file_values, problems = ms.read_files()
    items = ms.differences(db_values, file_values)
    lines = [f"النسخة الحالية: {ms.mode_label()}", f"بصمة الإعدادات في قاعدة البيانات: {ms.fingerprint(db_values)}",
             f"بصمة ملفات app/managed: {ms.fingerprint(file_values)}", ""]
    lines.extend(ms.describe_differences(items))
    if problems:
        lines.append("")
        lines.extend(f"تنبيه: {p}" for p in problems)
    if apply:
        if items or problems:
            written = ms.export_files(db_values)
            lines.append("")
            lines.append("تم كتابة الملفات: " + (", ".join(written) if written else "لا شيء"))
            lines.append("لم تُكتب أي قيمة في قاعدة البيانات.")
        else:
            lines.append("")
            lines.append("لا حاجة للكتابة: الملفات مطابقة.")
        return 0, lines
    if check:
        return (EXIT_DIFFERENT if items or problems else 0), lines
    lines.append("")
    lines.append("وضع المعاينة: لم يُكتب شيء. للكتابة في الملفات استخدم --apply بعد الموافقة.")
    return 0, lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--apply", action="store_true", help="write the files in app/managed/")
    group.add_argument("--check", action="store_true", help="exit 1 when the files differ from the database")
    args = parser.parse_args(argv)
    code, lines = run(apply=args.apply, check=args.check)
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
