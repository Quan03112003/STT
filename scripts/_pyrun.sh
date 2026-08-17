#!/usr/bin/env bash
# Cross-platform Python launcher for AI log hooks.
# Tries python3 → python → py -3 on PATH, verifying each candidate actually
# runs (not just resolves) — Windows ships no-op "App execution alias" stubs
# named python.exe/python3.exe that satisfy `command -v` but fail at runtime.
# Falls back to common Python install locations, and to the repo's own
# .venv, because Git Bash launched by some hooks gets a stripped PATH that
# omits the Windows Python directory.
# Designed to be sourced or called as: bash scripts/_pyrun.sh <script> [args...]
#
# Exits 0 silently if no Python is found — hooks must never block the AI tool.
set -u

works() { "$1" --version >/dev/null 2>&1; }

PY=""
for cand in python3 python "py -3"; do
  name="${cand%% *}"
  if command -v "$name" >/dev/null 2>&1 && works $cand; then
    PY="$cand"
    break
  fi
done

if [ -z "$PY" ]; then
  # PATH lookup failed or only found broken stubs — probe known locations.
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  shopt -s nullglob 2>/dev/null || true
  for cand in \
    "$script_dir"/../.venv/Scripts/python.exe \
    "$script_dir"/../.venv/bin/python \
    /c/Users/*/AppData/Local/Programs/Python/Python*/python.exe \
    "/c/Program Files/Python"*/python.exe \
    "/c/Program Files (x86)/Python"*/python.exe \
    /c/Python*/python.exe; do
    if [ -x "$cand" ] && works "$cand"; then PY="$cand"; break; fi
  done
  shopt -u nullglob 2>/dev/null || true
  [ -n "$PY" ] || exit 0
fi

# shellcheck disable=SC2086
exec $PY "$@"
