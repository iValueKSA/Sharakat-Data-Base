#!/usr/bin/env python3
"""repo_guard: refuse forbidden paths, large blobs and secrets before they reach GitHub.

Standard library only (runs in CI, in git hooks and on any developer machine).

Modes (exactly one):
  --staged         files staged in the index (pre-commit)
  --pre-push       the commits being pushed (git pre-push hook; reads the hook's stdin)
  --range A..B     the commits in A..B (CI: a pull request or a push)
  --all-history    every path/blob in every commit reachable from all refs

Rules (a finding fails the run, exit code 1):
  path:<category>  a forbidden path (database dumps, SQLite files, logs, env files,
                   caches, scratch/transfer folders, validation data exports,
                   downloaded bundles, release SQL, GeoJSON without approval,
                   Python bytecode)
  large_blob       a blob larger than 1 MB (1,000,000 bytes)
  secret:<kind>    a private key, cloud/GitHub/Slack token, URL with inline
                   credentials, or a literal password/secret/token/api_key assignment

Exceptions live in .repo-guard-allow.yml at the repository root (changes to it need
review): exact paths for large files and approved forbidden-path exceptions, and
path + line fingerprint (a hash of the line, never the value) for secret findings.

Output never contains a secret value: at most its first 4 characters and ***.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

MAX_BLOB_BYTES = 1_000_000
CONTENT_SCAN_LIMIT = 50_000_000          # larger blobs are reported by size only
ZERO_SHA = "0" * 40
ALLOWLIST_NAME = ".repo-guard-allow.yml"

# ------------------------------------------------------------------ path rules
PATH_RULES: list[tuple[str, re.Pattern]] = [
    ("path:dump_or_backup", re.compile(r"\.(dump|backup|bak)$", re.I)),
    ("path:sqlite_database", re.compile(r"\.(db|sqlite|sqlite3)(-wal|-shm|-journal)?$", re.I)),
    ("path:vendored_cache", re.compile(r"^\.(cache|local)/")),
    ("path:scratch_or_transfer", re.compile(r"^(tmp|transfer)/")),
    ("path:validation_export", re.compile(r"^docs/validation/.*\.(xlsx|csv|jsonl|log|sql)$", re.I)),
    ("path:root_artifact", re.compile(r"^(duplicate-[^/]*audit[^/]*\.json|ncpnews\.html)$")),
    ("path:downloaded_bundle", re.compile(r"(^|/)(modon-page\.js|investsaudi-index\.js|InvestmentOpportunities-[^/]*\.js)$")),
    ("path:release_sql", re.compile(r"^release/.*\.sql$", re.I)),
    ("path:log_file", re.compile(r"\.log$", re.I)),
    ("path:env_file", re.compile(r"(^|/)(\.env(\.[^/]*)?|[^/]*\.env|platform\.env)$")),
    ("path:credentials_file", re.compile(r"(^|/)Local Admin Credentials\.txt$", re.I)),
    ("path:geojson", re.compile(r"\.geojson$", re.I)),        # taadeen-*.geojson included
    ("path:python_bytecode", re.compile(r"(^|/)__pycache__/|\.py[cod]$")),
]


def path_findings(path: str) -> list[str]:
    rules = []
    for name, pattern in PATH_RULES:
        if name == "path:env_file" and path.endswith(".example"):
            continue                                            # name-only examples are allowed
        if pattern.search(path):
            rules.append(name)
    return rules


# ------------------------------------------------------------------ secret rules
_KEY_WORDS = r"password|passwd|pwd|secret|secret_key|client_secret|api_?key|apikey|access_?token|auth_?token|admin_?token|private_key|token"
_NOT_CREDENTIAL_KEYS = re.compile(
    r"(?i)version_?tokens?|plot_tokens|token_jaccard|tokens_captured|reservation_token|csrf|request-?token|"
    r"_found$|_visible$|_rejected$|_hash(es)?$|hashes|encryption|_target$|fields$|_tokens$|_policy|_length$|"
    r"_min$|_max$|_required$|_verified$|_changed$|_rotated$|_key_name$|_flags$|_assignment$|_env$|_file$|_path$")
_STATUS_WORDS = {"true", "false", "pass", "passed", "fail", "failed", "complete", "completed", "forbidden",
                 "none", "null", "yes", "no", "required", "optional", "unknown", "redacted", "changeme"}
_INTERPOLATION = re.compile(r"^[$%{<(\[]|^\*+$")
_CODE_VALUE = re.compile(r"^[A-Za-z_][\w.]*\(")

SECRET_RULES: list[tuple[str, re.Pattern]] = [
    ("secret:private_key", re.compile("-----BEGIN [A-Z ]*" + "PRIVATE KEY-----")),
    ("secret:aws_access_key", re.compile(r"(?<![A-Z0-9])(" + "AK" + r"IA[0-9A-Z]{16})(?![A-Z0-9])")),
    ("secret:github_token", re.compile(r"(" + "gh" + r"[pousr]_[A-Za-z0-9]{20,}|" + "github" + r"_pat_[A-Za-z0-9_]{20,})")),
    ("secret:slack_token", re.compile(r"(" + "xo" + r"x[abposr]-[A-Za-z0-9-]{10,})")),
    ("secret:url_credentials", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@\"'`]*:([^\s@\"'`/]+)@[^\s\"'`]")),
    ("secret:credential_assignment", re.compile(
        r"(?i)([\"']?[\w.-]*?(?:" + _KEY_WORDS + r")[\"']?)\s*[:=]\s*[\"']([^\"'\s]{6,})[\"']")),
    ("secret:env_credential_assignment", re.compile(
        r"^\s*(?:export\s+|set\s+)?([A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY|APIKEY)[A-Z0-9_]*)\s*=\s*([^\s#\"']{6,})")),
]


def _is_placeholder_value(value: str) -> bool:
    lowered = value.strip().strip("\"'").lower()
    return (not lowered or lowered in _STATUS_WORDS or bool(_INTERPOLATION.match(value))
            or bool(_CODE_VALUE.match(value)) or "getenv" in lowered or "environ" in lowered)


def redact(value: str) -> str:
    return (value[:4] + "***") if value else "***"


def fingerprint(rule: str, line: str) -> str:
    """Stable id for one line: a hash, never the value (independent of the line number)."""
    return hashlib.sha256(f"{rule}\0{line.strip()}".encode("utf-8", "replace")).hexdigest()[:16]


def secret_findings(text: str) -> list[tuple[str, int, str, str]]:
    """(rule, line_number, redacted_value, fingerprint) for each secret-looking match."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if len(line) > 5000:
            line = line[:5000]
        for rule, pattern in SECRET_RULES:
            for match in pattern.finditer(line):
                if rule in ("secret:credential_assignment", "secret:env_credential_assignment"):
                    key, value = match.group(1), match.group(2)
                    if _NOT_CREDENTIAL_KEYS.search(key.strip("\"'")) or _is_placeholder_value(value):
                        continue
                elif rule == "secret:url_credentials":
                    value = match.group(1)
                    if _is_placeholder_value(value):
                        continue
                elif rule == "secret:private_key":
                    value = ""
                else:
                    value = match.group(1)
                found.append((rule, number, "(private key block)" if rule == "secret:private_key" else redact(value),
                              fingerprint(rule, line)))
    return found


# ------------------------------------------------------------------ allowlist (small YAML subset)
@dataclass
class Allowlist:
    paths: dict[str, str]                       # forbidden-path exceptions: path -> reason
    large_files: dict[str, str]                 # path -> reason
    secrets: set[tuple[str, str]]               # (path, fingerprint)

    @classmethod
    def load(cls, path: Path) -> "Allowlist":
        sections: dict[str, list[dict]] = {"paths": [], "large_files": [], "secrets": []}
        if path.is_file():
            current, item = None, None
            for raw in path.read_text(encoding="utf-8").splitlines():
                line = raw.split(" #", 1)[0].rstrip() if not raw.lstrip().startswith("#") else ""
                if not line.strip():
                    continue
                if not line.startswith(" ") and line.endswith(":"):
                    current = line[:-1].strip()
                    if current not in sections:
                        raise SystemExit(f"{path.name}: unknown section {current!r}")
                    item = None
                    continue
                stripped = line.strip()
                if stripped.startswith("- "):
                    item = {}
                    sections[current].append(item)
                    stripped = stripped[2:]
                if item is None or ":" not in stripped:
                    raise SystemExit(f"{path.name}: cannot parse line: {raw!r}")
                key, value = stripped.split(":", 1)
                item[key.strip()] = value.strip().strip("\"'")
        for name, items in sections.items():
            for entry in items:
                required = {"path", "reason"} | ({"fingerprint"} if name == "secrets" else set())
                missing = required - set(entry)
                if missing or not entry.get("reason"):
                    raise SystemExit(f"{path.name}: every {name} entry needs {sorted(required)}; got {entry}")
        return cls(paths={e["path"]: e["reason"] for e in sections["paths"]},
                   large_files={e["path"]: e["reason"] for e in sections["large_files"]},
                   secrets={(e["path"], e["fingerprint"]) for e in sections["secrets"]})


# ------------------------------------------------------------------ git plumbing
def git(repo: Path, *args: str, check: bool = True, text: bool = False):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)
    if check and result.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout.decode("utf-8", "replace") if text else result.stdout


def _rev_exists(repo: Path, rev: str) -> bool:
    return subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{rev}^{{commit}}"],
                          capture_output=True).returncode == 0


def _tree_entries(repo: Path, commit: str) -> list[tuple[str, str, int]]:
    """(path, blob_sha, size) for every blob in a commit's tree."""
    entries = []
    for record in git(repo, "ls-tree", "-r", "-l", "-z", commit).split(b"\0"):
        if not record:
            continue
        meta, path = record.split(b"\t", 1)
        mode, kind, sha, size = meta.decode().split()
        if kind == "blob":
            entries.append((path.decode("utf-8", "replace"), sha, int(size) if size != "-" else 0))
    return entries


def _changed_entries(repo: Path, commit: str) -> list[tuple[str, str]]:
    """(path, new_blob_sha) added or modified by one commit (against every parent)."""
    out = git(repo, "diff-tree", "-r", "-z", "-m", "--root", "--no-renames", "--no-commit-id",
              "--diff-filter=AMCT", commit)
    parts = out.split(b"\0")
    entries, index = [], 0
    while index < len(parts) - 1:
        meta = parts[index].decode()
        if not meta.startswith(":"):
            index += 1
            continue
        fields = meta[1:].split()
        new_mode, new_sha = fields[1], fields[3]
        path = parts[index + 1].decode("utf-8", "replace")
        if new_mode != "160000":                                  # skip submodule pointers
            entries.append((path, new_sha))
        index += 2
    return entries


def _blob_sizes(repo: Path, shas: list[str]) -> dict[str, int]:
    if not shas:
        return {}
    out = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch-check=%(objectname) %(objectsize)"],
                         input=("\n".join(shas) + "\n").encode(), capture_output=True, check=True).stdout.decode()
    return {sha: int(size) for sha, size in (line.split() for line in out.splitlines() if line and "missing" not in line)}


def _blob_contents(repo: Path, shas: list[str]):
    """Yield (sha, bytes) via one `git cat-file --batch` (stdin fed from a thread: no pipe deadlock)."""
    if not shas:
        return
    proc = subprocess.Popen(["git", "-C", str(repo), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def feed():
        proc.stdin.write(("\n".join(shas) + "\n").encode())
        proc.stdin.close()

    threading.Thread(target=feed, daemon=True).start()
    for _ in shas:
        header = proc.stdout.readline().split()
        if len(header) < 3:
            continue
        size = int(header[2])
        data = proc.stdout.read(size)
        proc.stdout.read(1)
        yield header[0].decode(), data
    proc.wait()


# ------------------------------------------------------------------ input selection
def staged_entries(repo: Path) -> list[tuple[str, str]]:
    names = git(repo, "diff", "--cached", "--name-only", "-z", "--no-renames", "--diff-filter=AMCT").split(b"\0")
    wanted = {name.decode("utf-8", "replace") for name in names if name}
    entries = []
    for record in git(repo, "ls-files", "-s", "-z").split(b"\0"):
        if record:
            meta, path = record.split(b"\t", 1)
            path = path.decode("utf-8", "replace")
            if path in wanted:
                entries.append((path, meta.decode().split()[1]))
    return entries


def range_commits(repo: Path, spec: str) -> list[str]:
    if ".." not in spec:
        raise SystemExit("--range needs A..B")
    base, tip = spec.split("..", 1)
    if not tip or not _rev_exists(repo, tip):
        raise SystemExit(f"--range: unknown tip {tip!r}")
    if not base or set(base) == {"0"}:
        # A new branch: the commits no other remote branch has. Remote refs that already
        # point at the tip (CI's own checkout of the pushed branch) are not a baseline.
        tip_sha = git(repo, "rev-parse", f"{tip}^{{commit}}", text=True).strip()
        others = [ref for sha, ref in (line.split() for line in git(
            repo, "for-each-ref", "--format=%(objectname) %(refname)", "refs/remotes", text=True).splitlines())
            if sha != tip_sha and not ref.endswith("/HEAD")]
        args = [tip, "--not", *others] if others else [tip]
    elif _rev_exists(repo, base):
        args = [f"{base}..{tip}"]
    else:
        # e.g. after a force-push the old base no longer exists here: scan everything reachable.
        print(f"repo_guard: base {base[:12]} not found; scanning all history of {tip[:12]}", file=sys.stderr)
        args = [tip]
    return git(repo, "rev-list", *args, text=True).split()


def entries_for_commits(repo: Path, commits: list[str]) -> list[tuple[str, str]]:
    seen, entries = set(), []
    for commit in commits:
        for entry in _changed_entries(repo, commit):
            if entry not in seen:
                seen.add(entry)
                entries.append(entry)
    return entries


def all_history_entries(repo: Path) -> list[tuple[str, str]]:
    seen, entries = set(), []
    for commit in git(repo, "rev-list", "--all", text=True).split():
        for path, sha, _ in _tree_entries(repo, commit):
            if (path, sha) not in seen:
                seen.add((path, sha))
                entries.append((path, sha))
    return entries


def pre_push_entries(repo: Path, stdin_text: str) -> list[tuple[str, str]]:
    commits: list[str] = []
    for line in stdin_text.splitlines():
        fields = line.split()
        if len(fields) != 4:
            continue
        _local_ref, local_sha, _remote_ref, remote_sha = fields
        if local_sha == ZERO_SHA:
            continue                                                   # deleting a remote ref
        commits += range_commits(repo, f"{remote_sha}..{local_sha}")
    return entries_for_commits(repo, list(dict.fromkeys(commits)))


# ------------------------------------------------------------------ scan
@dataclass(frozen=True)
class Finding:
    path: str
    rule: str
    line: str
    detail: str

    def format(self) -> str:
        return f"{self.path}:{self.line}\t{self.rule}\t{self.detail}"


def scan(repo: Path, entries: list[tuple[str, str]], allow: Allowlist) -> list[Finding]:
    findings: set[Finding] = set()
    for path, _sha in entries:
        if path in allow.paths:
            continue
        for rule in path_findings(path):
            findings.add(Finding(path, rule, "-", "forbidden path"))
    unique = sorted({sha for _, sha in entries})
    sizes = _blob_sizes(repo, unique)
    paths_by_blob: dict[str, set[str]] = {}
    for path, sha in entries:
        paths_by_blob.setdefault(sha, set()).add(path)
        if sizes.get(sha, 0) > MAX_BLOB_BYTES and path not in allow.large_files:
            findings.add(Finding(path, "large_blob", "-", f"{sizes[sha]:,} bytes > {MAX_BLOB_BYTES:,}"))
    scannable = [sha for sha in unique if 0 < sizes.get(sha, 0) <= CONTENT_SCAN_LIMIT]
    for sha, data in _blob_contents(repo, scannable):
        if b"\0" in data[:8000]:
            continue                                                   # binary
        for rule, line, value, print_ in secret_findings(data.decode("utf-8", "replace")):
            for path in paths_by_blob[sha]:
                if (path, print_) not in allow.secrets:
                    findings.add(Finding(path, rule, str(line), f"{value}  fingerprint={print_}"))
    return sorted(findings, key=lambda f: (f.path, f.rule, f.line))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true", help="files staged in the index (pre-commit)")
    mode.add_argument("--pre-push", action="store_true", help="commits being pushed (reads the pre-push hook's stdin)")
    mode.add_argument("--range", metavar="A..B", help="commits in A..B (CI)")
    mode.add_argument("--all-history", action="store_true", help="every path/blob reachable from all refs")
    parser.add_argument("--repo", default=".", help="repository (default: current directory)")
    parser.add_argument("--allowlist", help=f"allowlist file (default: <repo>/{ALLOWLIST_NAME})")
    parser.add_argument("pre_push_args", nargs="*", help=argparse.SUPPRESS)   # <remote> <url> from git
    args = parser.parse_args(argv)
    repo = Path(git(Path(args.repo), "rev-parse", "--show-toplevel", text=True).strip())
    allow = Allowlist.load(Path(args.allowlist) if args.allowlist else repo / ALLOWLIST_NAME)
    if args.staged:
        entries, label = staged_entries(repo), "staged files"
    elif args.pre_push:
        entries, label = pre_push_entries(repo, sys.stdin.read()), "commits being pushed"
    elif args.range:
        entries, label = entries_for_commits(repo, range_commits(repo, args.range)), f"range {args.range}"
    else:
        entries, label = all_history_entries(repo), "all history"
    findings = scan(repo, entries, allow)
    for finding in findings:
        print(finding.format())
    print(f"repo_guard: {label}: {len(entries)} path/blob entries checked, {len(findings)} finding(s)",
          file=sys.stderr)
    if findings:
        print("repo_guard: FAILED. Remove the data, or (after review) add an exact entry to "
              f"{ALLOWLIST_NAME}. See docs/runbooks/deployment.md#repository-guard.", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
