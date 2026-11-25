"""scripts/repo_guard.py on synthetic temporary repositories.

Secret-looking test values are assembled at runtime from pieces so this file never
contains a literal the guard itself would flag.
"""
from __future__ import annotations

import importlib.util
import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("repo_guard", ROOT / "scripts" / "repo_guard.py")
guard = importlib.util.module_from_spec(_spec)
sys.modules["repo_guard"] = guard          # dataclasses resolve their module
_spec.loader.exec_module(guard)

GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

# Synthetic secrets (never real), built from parts.
AWS_KEY = "AK" + "IA" + "QWERTYUIOPASDFGH"
GH_TOKEN = "gh" + "p_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
SLACK_TOKEN = "xo" + "xb-" + "1234567890-abcdefghij"
URL_PASSWORD = "Sup3r" + "Secr3tValue"
URL = "postgresql://appuser:" + URL_PASSWORD + "@db.internal:5432/app"
ASSIGN_VALUE = "hunter2" + "hunter2"
PRIVATE_KEY = "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIabc\n-----END " + "RSA PRIVATE KEY-----\n"


def _git(repo: Path, *args: str, stdin: str | None = None) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True,
                          env=GIT_ENV, input=stdin).stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "core.autocrlf", "false")
    return repo


def _commit(repo: Path, files: dict[str, bytes | str], message: str = "c") -> str:
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode() if isinstance(content, str) else content)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _run(repo: Path, *mode: str, allowlist: str | None = None, capsys=None, stdin: str = "", monkeypatch=None):
    allow = repo.parent / "allow.yml"
    allow.write_text(allowlist or "", encoding="utf-8")
    if monkeypatch is not None:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    code = guard.main([*mode, "--repo", str(repo), "--allowlist", str(allow)])
    out = capsys.readouterr().out
    return code, [line.split("\t") for line in out.splitlines() if line.strip()]


# ---------------------------------------------------------------- path rules
FORBIDDEN = {
    "backups/platform.dump": "path:dump_or_backup",
    "old/settings.bak": "path:dump_or_backup",
    "data/al-ahsa-live.db": "path:sqlite_database",
    "data/x.sqlite3": "path:sqlite_database",
    ".cache/pip/x": "path:vendored_cache",
    ".local/lib/x.py": "path:vendored_cache",
    "tmp/scratch.txt": "path:scratch_or_transfer",
    "transfer/portable-package-1/x.txt": "path:scratch_or_transfer",
    "docs/validation/run/export.csv": "path:validation_export",
    "docs/validation/run/export.xlsx": "path:validation_export",
    "docs/validation/run/rows.jsonl": "path:validation_export",
    "duplicate-live-audit.json": "path:root_artifact",
    "ncpnews.html": "path:root_artifact",
    "modon-page.js": "path:downloaded_bundle",
    "data/reconciliation/investsaudi-index.js": "path:downloaded_bundle",
    "release/r1/seed.sql": "path:release_sql",
    "logs/app.log": "path:log_file",
    ".env": "path:env_file",
    "config/platform.env": "path:env_file",
    "Local Admin Credentials.txt": "path:credentials_file",
    "docs/x/taadeen-regions-20261102.geojson": "path:geojson",
    "maps/area.geojson": "path:geojson",
    "pkg/__pycache__/mod.cpython-312.pyc": "path:python_bytecode",
    "tests/__pycache__/notes.txt": "path:python_bytecode",
    "tools/legacy.pyc": "path:python_bytecode",
}


def test_every_forbidden_path_rule_triggers(tmp_path, capsys):
    repo = _repo(tmp_path)
    _commit(repo, {**{name: "x" for name in FORBIDDEN}, ".env.example": "KEY=\n", "docs/validation/report.md": "ok"})
    code, rows = _run(repo, "--all-history", capsys=capsys)
    assert code == 1
    found = {(row[0].rsplit(":", 1)[0], row[1]) for row in rows}
    for name, rule in FORBIDDEN.items():
        assert (name, rule) in found, (name, rule)
    flagged = {path for path, _ in found}
    assert ".env.example" not in flagged and "docs/validation/report.md" not in flagged


def test_allowlisted_path_passes(tmp_path, capsys):
    repo = _repo(tmp_path)
    _commit(repo, {"app/static/geo/area.geojson": "{}"})
    allow = "paths:\n  - path: app/static/geo/area.geojson\n    reason: approved boundary\n"
    assert _run(repo, "--all-history", allowlist=allow, capsys=capsys) == (0, [])


# ---------------------------------------------------------------- size rule
def test_large_blob_rule_and_allowlist(tmp_path, capsys):
    repo = _repo(tmp_path)
    _commit(repo, {"big.bin": b"\0" * (guard.MAX_BLOB_BYTES + 1), "edge.bin": b"\0" * guard.MAX_BLOB_BYTES})
    code, rows = _run(repo, "--all-history", capsys=capsys)
    assert code == 1 and [(r[0], r[1]) for r in rows] == [("big.bin:-", "large_blob")]
    allow = "large_files:\n  - path: big.bin\n    reason: approved asset\n"
    assert _run(repo, "--all-history", allowlist=allow, capsys=capsys) == (0, [])


# ---------------------------------------------------------------- secret rules
SECRET_FILES = {
    "keys/id_rsa.txt": (PRIVATE_KEY, "secret:private_key"),
    "conf/aws.txt": (f"key = {AWS_KEY}\n", "secret:aws_access_key"),
    "conf/gh.txt": (f"token {GH_TOKEN}\n", "secret:github_token"),
    "conf/slack.txt": (f"hook {SLACK_TOKEN}\n", "secret:slack_token"),
    "conf/db.txt": (f"url: {URL}\n", "secret:url_credentials"),
    "app/settings.py": (f'DB_PASSWORD = "{ASSIGN_VALUE}"\n', "secret:credential_assignment"),
    "deploy/run.sh": (f"export API_TOKEN={ASSIGN_VALUE}\n", "secret:env_credential_assignment"),
}


def test_every_secret_rule_triggers_and_values_are_redacted(tmp_path, capsys):
    repo = _repo(tmp_path)
    _commit(repo, {name: content for name, (content, _) in SECRET_FILES.items()})
    code, rows = _run(repo, "--all-history", capsys=capsys)
    assert code == 1
    found = {(row[0].rsplit(":", 1)[0], row[1]) for row in rows}
    for name, (_, rule) in SECRET_FILES.items():
        assert (name, rule) in found, (name, rule)
    output = "\n".join("\t".join(row) for row in rows)
    for value in (AWS_KEY, GH_TOKEN, SLACK_TOKEN, URL_PASSWORD, URL, ASSIGN_VALUE, "MIIabc"):
        assert value not in output                              # never the full value
    assert AWS_KEY[:4] + "***" in output and URL_PASSWORD[:4] + "***" in output


@pytest.mark.parametrize("line", [
    'password = "${DB_PASSWORD}"',                              # interpolation
    'url = "postgresql://user:***@db/app"',                     # already masked
    "DB_PASSWORD=$DB_PASSWORD",                                 # shell variable
    'secret_key = os.getenv("SECRET_KEY")',                     # code, not a literal
    'version_token = "abcdef123456"',                           # not a credential key
    "PLAINTEXT_PASSWORD_STORED=FALSE",                          # status flag
])
def test_placeholders_and_non_credentials_are_not_secrets(line):
    assert guard.secret_findings(line + "\n") == []


def test_secret_allowlist_uses_a_fingerprint_not_the_value(tmp_path, capsys):
    repo = _repo(tmp_path)
    line = f'DB_PASSWORD = "{ASSIGN_VALUE}"'
    _commit(repo, {"tests/fixture.py": line + "\n"})
    code, rows = _run(repo, "--all-history", capsys=capsys)
    assert code == 1
    printed = rows[0][2].split("fingerprint=")[1].strip()
    assert printed == guard.fingerprint("secret:credential_assignment", line) and ASSIGN_VALUE not in printed
    allow = f"secrets:\n  - path: tests/fixture.py\n    fingerprint: {printed}\n    reason: test fixture\n"
    assert _run(repo, "--all-history", allowlist=allow, capsys=capsys) == (0, [])
    other = f"secrets:\n  - path: other.py\n    fingerprint: {printed}\n    reason: wrong path\n"
    assert _run(repo, "--all-history", allowlist=other, capsys=capsys)[0] == 1   # path must match too


def test_allowlist_entries_need_a_reason(tmp_path):
    allow = tmp_path / "allow.yml"
    allow.write_text("large_files:\n  - path: big.bin\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="reason"):
        guard.Allowlist.load(allow)


# ---------------------------------------------------------------- modes
def test_all_history_finds_data_removed_in_a_later_commit(tmp_path, capsys):
    repo = _repo(tmp_path)
    _commit(repo, {"README.md": "ok", "data/live.db": "x"}, "add db")
    (repo / "data" / "live.db").unlink()
    _commit(repo, {"README.md": "ok 2"}, "remove db")
    _git(repo, "branch", "side")
    code, rows = _run(repo, "--all-history", capsys=capsys)
    assert code == 1 and ("data/live.db:-", "path:sqlite_database") in {(r[0], r[1]) for r in rows}


def test_range_checks_only_the_new_commits(tmp_path, capsys):
    repo = _repo(tmp_path)
    base = _commit(repo, {"old.log": "already in history"}, "old")
    tip = _commit(repo, {"README.md": "clean"}, "new")
    assert _run(repo, "--range", f"{base}..{tip}", capsys=capsys) == (0, [])
    bad = _commit(repo, {"new.log": "x"}, "bad")
    code, rows = _run(repo, "--range", f"{tip}..{bad}", capsys=capsys)
    assert code == 1 and [r[0] for r in rows] == ["new.log:-"]


def test_range_with_an_unknown_base_scans_everything(tmp_path, capsys):
    repo = _repo(tmp_path)
    _commit(repo, {"old.log": "x"}, "old")
    tip = _commit(repo, {"README.md": "clean"}, "new")
    code, rows = _run(repo, "--range", f"{'f' * 40}..{tip}", capsys=capsys)
    assert code == 1 and [r[0] for r in rows] == ["old.log:-"]


def test_staged_checks_the_index_only(tmp_path, capsys):
    repo = _repo(tmp_path)
    _commit(repo, {"README.md": "ok"})
    (repo / "dump.sql.bak").write_text("x", encoding="utf-8")
    (repo / "untracked.log").write_text("x", encoding="utf-8")
    _git(repo, "add", "dump.sql.bak")
    code, rows = _run(repo, "--staged", capsys=capsys)
    assert code == 1 and [r[0] for r in rows] == ["dump.sql.bak:-"]


def test_pre_push_reads_the_hook_stdin(tmp_path, capsys, monkeypatch):
    repo = _repo(tmp_path)
    base = _commit(repo, {"README.md": "ok"})
    tip = _commit(repo, {"conf/db.txt": f"url: {URL}\n"})
    stdin = f"refs/heads/main {tip} refs/heads/main {base}\n"
    code, rows = _run(repo, "--pre-push", "origin", "https://example.invalid/r.git",
                      stdin=stdin, capsys=capsys, monkeypatch=monkeypatch)
    assert code == 1 and rows[0][1] == "secret:url_credentials" and URL_PASSWORD not in rows[0][2]
    deletion = f"(delete) {'0' * 40} refs/heads/old {base}\n"
    assert _run(repo, "--pre-push", stdin=deletion, capsys=capsys, monkeypatch=monkeypatch) == (0, [])


def test_new_branch_push_is_compared_with_other_remote_branches(tmp_path, capsys, monkeypatch):
    repo = _repo(tmp_path)
    base = _commit(repo, {"old.log": "already on the remote"})
    _git(repo, "update-ref", "refs/remotes/origin/main", base)
    tip = _commit(repo, {"README.md": "clean"})
    stdin = f"refs/heads/feature {tip} refs/heads/feature {'0' * 40}\n"
    assert _run(repo, "--pre-push", stdin=stdin, capsys=capsys, monkeypatch=monkeypatch) == (0, [])


# ---------------------------------------------------------------- the real repository's files
def test_repository_allowlist_parses_and_every_entry_has_a_reason():
    allow = guard.Allowlist.load(ROOT / guard.ALLOWLIST_NAME)
    assert allow.large_files and allow.paths and allow.secrets
    text = (ROOT / guard.ALLOWLIST_NAME).read_text(encoding="utf-8")
    assert text.count("- path:") == text.count("reason:")


def test_pre_push_hook_is_executable_and_uses_the_guard():
    hook = (ROOT / ".githooks" / "pre-push").read_text(encoding="utf-8")
    assert "repo_guard.py" in hook and "--pre-push" in hook and "REPO_GUARD_PYTHON" in hook
    mode = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-s", ".githooks/pre-push"],
                          capture_output=True, text=True).stdout.split()
    assert mode and mode[0] == "100755"
