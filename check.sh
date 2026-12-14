#!/bin/bash
# Fast checks for every change. Exits non-zero on the first failure.
set -euo pipefail
cd "$(dirname "$0")"

# Same flags as frontend/build.sh, without the slow optimized build.
swiftc -typecheck -swift-version 5 -parse-as-library -target arm64-apple-macos14.4 frontend/Sources/*.swift
# The icon generator is a script (top-level code), so it is checked on its own.
swiftc -typecheck -swift-version 5 frontend/tools/make-icon.swift

# One file per bash -n: with several files, bash checks only the first and passes the rest as arguments.
for f in frontend/build.sh setup.sh check.sh; do
  bash -n "$f"
done

# Backend lint and tests on the Python minor version in backend/.python-version, which the app's copy runs too.
command -v uv >/dev/null || { echo "uv is required (brew install uv)"; exit 1; }
uv run --directory backend ruff check .
uv run --directory backend pytest

echo "All checks passed"
