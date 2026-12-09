#!/usr/bin/env bash
# 本地启动后端。端口不写死：由 ~/.ai-english-coach/config.json 决定
#（首次启动随机挑一个 10000 以上、当前空闲的端口并保存，之后固定复用）。
#
#   ./scripts/dev.sh           用配置里的端口
#   ./scripts/dev.sh 10020     临时指定端口（会写回配置）
set -euo pipefail
cd "$(dirname "$0")/.."

PY="./.venv/bin/python"
if [[ ! -x "$PY" ]]; then
  echo "找不到 .venv，先跑 ./scripts/setup.sh" >&2
  exit 1
fi

EXPLICIT="${1:-}"
if [[ -n "$EXPLICIT" ]]; then
  # 显式端口不先问 app.serve：这个端口很可能正被上一个实例占着，先问会直接报「已被占用」。
  # 下面 kill 掉旧进程，再让 serve 在启动时校验并写回配置。
  if ! [[ "$EXPLICIT" =~ ^[0-9]+$ ]]; then
    echo "端口要是数字：$EXPLICIT" >&2
    exit 1
  fi
  PORT="$EXPLICIT"
else
  PORT="$($PY -m app.serve --print-port)"
fi

PIDS="$(lsof -ti "tcp:${PORT}" 2>/dev/null || true)"
if [ -n "${PIDS}" ]; then
  echo "释放端口 ${PORT}：${PIDS}"
  # shellcheck disable=SC2086
  kill -9 ${PIDS} 2>/dev/null || true
  sleep 1
fi

echo "启动 http://127.0.0.1:${PORT} （Ctrl+C 停止；端口记在 ~/.ai-english-coach/config.json）"
exec "$PY" -m app.serve --port "${PORT}"
