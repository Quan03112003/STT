#!/usr/bin/env bash
# Chạy backend (8000) + frontend (3000) cùng lúc, Ctrl+C để tắt cả hai.
set -e

cd "$(dirname "$0")"

if [ -f .venv/bin/activate ]; then
  source .venv/bin/activate
fi

cleanup() {
  echo ""
  echo "Đang tắt backend + frontend..."
  kill 0
}
trap cleanup EXIT INT TERM

echo "Backend  -> http://localhost:8000/docs"
uvicorn src.main:app --reload --host 0.0.0.0 --port 8000 &

echo "Frontend -> http://localhost:3000"
(cd frontend && npm run dev) &

wait
