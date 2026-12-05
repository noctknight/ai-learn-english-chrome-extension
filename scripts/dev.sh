#!/usr/bin/env bash
# 本地启动后端：先释放端口，避免旧进程占着导致新代码不生效
set -euo pipefail
PORT="${1:-8000}"
cd "$(dirname "$0")/.."

PIDS="$(lsof -ti "tcp:${PORT}" 2>/dev/null || true)"
if [ -n "${PIDS}" ]; then
  echo "释放端口 ${PORT}：${PIDS}"
  # shellcheck disable=SC2086
  kill -9 ${PIDS} 2>/dev/null || true
  sleep 1
fi

echo "启动 http://127.0.0.1:${PORT} （Ctrl+C 停止）"
exec ./.venv/bin/python -m uvicorn app.main:app --port "${PORT}"
