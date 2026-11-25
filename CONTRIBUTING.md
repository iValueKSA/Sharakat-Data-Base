# Contributing

## Before your first push

```
git config core.hooksPath .githooks
```

This enables the pre-push guard (`scripts/repo_guard.py`). It refuses a push that contains a forbidden path (data
dumps, databases, logs, env files, validation exports, scratch or transfer folders, GeoJSON), a file over 1 MB, or
something that looks like a secret. It needs Python 3.9+. If none is found on `PATH` (common under Git for Windows),
point `REPO_GUARD_PYTHON` at a Python executable.

Run it yourself at any time:

```
python scripts/repo_guard.py --staged        # what you are about to commit
python scripts/repo_guard.py --all-history   # every branch, every commit
```

## When the guard blocks you

1. Data, logs, dumps and exports never belong in Git. Remove the file from the commit and keep it outside the
   repository.
2. A real secret: remove it, rotate it, and tell the owner. Never allowlist it.
3. A legitimate exception, such as an approved asset or a test fixture: add an exact entry with a one-line
   `reason` to `.repo-guard-allow.yml`. For secret patterns, use the `fingerprint` the guard printed. Allowlist
   changes go through review.

Never bypass the hook with `--no-verify`. CI runs the same checks, and GitHub secret scanning and push protection
stay enabled.

See [docs/runbooks/deployment.md](docs/runbooks/deployment.md#repository-guard) for details.
