#!/usr/bin/env bash

# Cross-platform Python launcher for AI log hooks.
#
# Priority:
# 1. Windows project virtualenv: .venv/Scripts/python.exe
# 2. Linux/macOS virtualenv:    .venv/bin/python
# 3. python3
# 4. python
# 5. Windows py -3
# 6. Common Windows Python install locations
#
# Called as:
# bash scripts/_pyrun.sh scripts/submit_log.py [args...]
#
# If no Python is found, exit 0 so AI hooks never block git/tool usage.

set -u

# ---------------------------------------------------------
# 1. Project virtualenv on Windows
# ---------------------------------------------------------

if [ -x ".venv/Scripts/python.exe" ]; then
    exec ".venv/Scripts/python.exe" "$@"
fi

# ---------------------------------------------------------
# 2. Project virtualenv on Linux / macOS
# ---------------------------------------------------------

if [ -x ".venv/bin/python" ]; then
    exec ".venv/bin/python" "$@"
fi

# ---------------------------------------------------------
# 3. python3
# ---------------------------------------------------------

if command -v python3 >/dev/null 2>&1; then
    exec python3 "$@"
fi

# ---------------------------------------------------------
# 4. python
# ---------------------------------------------------------

if command -v python >/dev/null 2>&1; then
    exec python "$@"
fi

# ---------------------------------------------------------
# 5. Windows Python launcher
# ---------------------------------------------------------

if command -v py >/dev/null 2>&1; then
    exec py -3 "$@"
fi

# ---------------------------------------------------------
# 6. Probe common Windows Python install locations
# ---------------------------------------------------------

shopt -s nullglob 2>/dev/null || true

for cand in \
    /c/Users/*/AppData/Local/Programs/Python/Python*/python.exe \
    "/c/Program Files/Python"*/python.exe \
    "/c/Program Files (x86)/Python"*/python.exe \
    /c/Python*/python.exe
do
    if [ -x "$cand" ]; then
        exec "$cand" "$@"
    fi
done

shopt -u nullglob 2>/dev/null || true

# No Python found.
exit 0