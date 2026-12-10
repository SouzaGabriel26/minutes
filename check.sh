#!/bin/bash
# Fast checks for every change. Exits non-zero on the first failure.
set -euo pipefail
cd "$(dirname "$0")"

# Same flags as frontend/build.sh, without the slow optimized build.
swiftc -typecheck -swift-version 5 -parse-as-library -target arm64-apple-macos14.4 frontend/Sources/*.swift
# The icon generator is a script (top-level code), so it is checked on its own.
swiftc -typecheck -swift-version 5 frontend/tools/make-icon.swift

# One file per bash -n: with several files, bash checks only the first and passes the rest as arguments.
for f in scripts/*.sh frontend/build.sh setup.sh check.sh; do
  bash -n "$f"
done

# Runs each script's module body (imports, definitions, annotations) on the Python the app uses,
# skipping its __main__ block. Catches 3.9 runtime errors such as `int | None` that a parse would miss.
/usr/bin/python3 -I -c "import runpy, sys; [runpy.run_path(f, run_name='check') for f in sys.argv[1:]]" scripts/*.py

# The app runs bundled copies of the scripts, so each one must be on frontend/build.sh's cp line.
# CLAUDE.md and its AGENTS.md symlink are agent docs, not scripts.
for f in scripts/*; do
  case "$(basename "$f")" in CLAUDE.md|AGENTS.md) continue ;; esac
  grep -q "scripts/$(basename "$f")" frontend/build.sh || { echo "$f is not copied into the app by frontend/build.sh"; exit 1; }
done

# Backend lint and tests in the uv-managed Python 3.12+ environment.
command -v uv >/dev/null || { echo "uv is required (brew install uv)"; exit 1; }
uv run --directory backend ruff check .
uv run --directory backend pytest

echo "All checks passed"
