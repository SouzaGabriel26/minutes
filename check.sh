#!/bin/bash
# Fast checks for every change (there is no test suite). Exits non-zero on the first failure.
set -euo pipefail
cd "$(dirname "$0")"

# Same flags as build.sh, without the slow optimized build.
swiftc -typecheck -swift-version 5 -parse-as-library -target arm64-apple-macos14.4 Sources/*.swift
# The icon generator is a script (top-level code), so it is checked on its own.
swiftc -typecheck -swift-version 5 tools/make-icon.swift

# One file per bash -n: with several files, bash checks only the first and passes the rest as arguments.
for f in scripts/*.sh build.sh setup.sh check.sh; do
  bash -n "$f"
done

# Runs each script's module body (imports, definitions, annotations) on the Python the app uses,
# skipping its __main__ block. Catches 3.9 runtime errors such as `int | None` that a parse would miss.
/usr/bin/python3 -I -c "import runpy, sys; [runpy.run_path(f, run_name='check') for f in sys.argv[1:]]" scripts/*.py

# The app runs bundled copies of the scripts, so each one must be on build.sh's cp line.
for f in scripts/*; do
  grep -q "scripts/$(basename "$f")" build.sh || { echo "$f is not copied into the app by build.sh"; exit 1; }
done

echo "All checks passed"
