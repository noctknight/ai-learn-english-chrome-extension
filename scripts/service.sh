#!/usr/bin/env bash
# 把本地后端注册成 macOS launchd 常驻服务：开机自启、崩溃自动拉起。
#
#   ./scripts/service.sh install    安装并立即启动
#   ./scripts/service.sh status     看服务状态 + 健康检查（端口来自配置文件）
#   ./scripts/service.sh stop       停止（改代码前用）
#   ./scripts/service.sh start      再启动
#   ./scripts/service.sh restart    重启（改完后用）
#   ./scripts/service.sh uninstall  卸载，恢复成手动启动
#
# 端口不写死：launchd 里跑 `python -m app.serve`，它读 ~/.ai-english-coach/config.json，
# 没有就随机挑一个 10000+ 的空闲端口并存下来。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="com.aienglish.coach"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PY="$ROOT/.venv/bin/python"
LOG="/tmp/ai-coach.log"
CONFIG="$HOME/.ai-english-coach/config.json"

if [[ ! -x "$PY" ]]; then
  echo "找不到 $PY，先建虚拟环境：python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi

# 端口：环境变量 PORT 可强制指定，否则问 app.serve（读配置 / 首次随机挑）
if [[ -n "${PORT:-}" ]]; then
  # 显式端口可能是「当前正在跑的那个」，先查会被自己的实例判成冲突，直接用，后面 free_port 再释放
  [[ "$PORT" =~ ^[0-9]+$ ]] || { echo "PORT 要是数字：$PORT" >&2; exit 1; }
else
  PORT="$("$PY" -m app.serve --print-port)"
fi

free_port() {
  local pids
  pids="$(lsof -ti "tcp:$PORT" || true)"
  if [[ -n "$pids" ]]; then
    echo "释放端口 ${PORT}（${pids}）"
    kill -9 $pids 2>/dev/null || true
    sleep 1
  fi
}

write_plist() {
  mkdir -p "$HOME/Library/LaunchAgents"
  cat >"$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PY</string>
    <string>-m</string><string>app.serve</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>3</integer>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PYTHONUNBUFFERED</key><string>1</string>
  </dict>
</dict>
</plist>
EOF
}

# launchctl bootstrap 在拿不到 GUI domain 的 shell 里会报 "Bootstrap failed: 5: Input/output error"，
# 这时退回老的 launchctl load（同一个 plist、同样开机自启），省得让用户自己开图形终端再跑一次
load_job() {
  if launchctl bootstrap "gui/$UID" "$PLIST" 2>/dev/null; then
    launchctl enable "gui/$UID/$LABEL" 2>/dev/null || true
    return 0
  fi
  echo "bootstrap 拿不到 GUI domain，改用 launchctl load"
  launchctl load -w "$PLIST"
}

health() {
  echo "端口：${PORT}（配置：${CONFIG}）"
  # 冷启动要加载 whisper / 播种词表，十几秒才 bind，别一上来就问一次就报「连不上」
  local i out
  for i in 1 2 3 4 5 6 7 8 9 10; do
    out="$(curl -s -m 3 "http://127.0.0.1:$PORT/health" || true)"
    if [[ -n "$out" ]]; then
      echo "$out"
      return 0
    fi
    sleep 2
  done
  echo "（连不上，看日志：$LOG）"
}

case "${1:-status}" in
  install)
    free_port
    write_plist
    launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
    load_job
    sleep 4
    echo "已安装并启动 $LABEL"
    health
    ;;
  start)
    launchctl kickstart "gui/$UID/$LABEL" 2>/dev/null || load_job
    sleep 3
    health
    ;;
  stop)
    launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
    free_port
    echo "已停止"
    ;;
  restart)
    launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
    free_port
    load_job
    sleep 3
    health
    ;;
  status)
    launchctl print "gui/$UID/$LABEL" 2>/dev/null | grep -E "state|pid|last exit" | head -5 || echo "未安装（$PLIST 不存在）"
    health
    ;;
  uninstall)
    launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    free_port
    echo "已卸载（配置文件保留：$CONFIG）"
    ;;
  *)
    echo "用法：$0 {install|status|start|stop|restart|uninstall}" >&2
    exit 1
    ;;
esac
