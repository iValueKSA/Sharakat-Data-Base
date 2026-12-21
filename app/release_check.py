"""The last release-check result (written by `python -m sharakat_runtime verify-release`), read by «مراقبة النظام».

The file lives in the platform's logs folder, outside the repository. Reading it writes nothing.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path


def result_file() -> Path:
    try:
        from sharakat_runtime.home import layout
        return layout().logs_dir / "release-check.json"
    except Exception:  # noqa: BLE001 - the page still works without the runtime layout
        return Path(tempfile.gettempdir()) / "sharakat-release-check.json"


def load_result() -> dict | None:
    path = result_file()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def summary() -> dict:
    """Plain Arabic summary for the monitor page."""
    data = load_result()
    if not data:
        return {"ok": None, "text": "فحص النشر: لم يُجرَ بعد", "tone": "info", "at": None, "failures": []}
    failures = [str(item) for item in data.get("failures", [])]
    if data.get("ok"):
        text, tone = "فحص النشر: ناجح", "success"
    else:
        from .arabic_count import counted
        text, tone = f"فحص النشر: فشل في {counted(len(failures), 'بند')}", "warning"
    return {"ok": bool(data.get("ok")), "text": text, "tone": tone, "at": data.get("at"), "failures": failures[:20],
            "skipped": [str(item) for item in data.get("skipped", [])][:20]}
