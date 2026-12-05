#!/usr/bin/env bash
# 把本地后端注册成 macOS launchd 常驻服务：开机自启、崩溃自动拉起，
# 插件那边就不用再操心"进程有没有在跑"。
#
#   ./scripts/service.sh install    安装并立即启动
#   ./scripts/service.sh status     看服务状态 + 健康检查
#   ./scripts/service.sh stop       停止（改代码前用）
#   ./scripts/service.sh start      再启动
#   ./scripts/service.sh restart    重启（改完后用）
#   ./scripts/service.sh uninstall  卸载，恢复成手动启动
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="com.aienglish.coach"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PORT="${PORT:-8000}"
PY="$ROOT/.venv/bin/python"
LOG="/tmp/ai-coach.log"

need_venv() {
  if [[ ! -x "$PY" ]]; then
    echo "找不到 $PY，先建虚拟环境：python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
    exit 1
  fi
}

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
    <string>-m</string><string>uvicorn</string>
    <string>app.main:app</string>
    <string>--host</string><string>127.0.0.1</string>
    <string>--port</string><string>$PORT</string>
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

health() {
  curl -s -m 3 "http://127.0.0.1:$PORT/health" || echo "（连不上）"
}

case "${1:-status}" in
  install)
    need_venv
    free_port
    write_plist
    launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
    launchctl bootstrap "gui/$UID" "$PLIST"
    launchctl enable "gui/$UID/$LABEL"
    sleep 4
    echo "已安装并启动 $LABEL"
    health
    echo
    ;;
  start)
    launchctl kickstart "gui/$UID/$LABEL" 2>/dev/null || launchctl bootstrap "gui/$UID" "$PLIST"
    sleep 3
    health
    echo
    ;;
  stop)
    launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
    free_port
    echo "已停止"
    ;;
  restart)
    launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
    free_port
    launchctl bootstrap "gui/$UID" "$PLIST"
    sleep 3
    health
    echo
    ;;
  status)
    launchctl print "gui/$UID/$LABEL" 2>/dev/null | grep -E "state|pid|last exit" | head -5 || echo "未安装（$PLIST 不存在）"
    health
    echo
    ;;
  uninstall)
    launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    free_port
    echo "已卸载"
    ;;
  *)
    echo "用法：$0 {install|status|start|stop|restart|uninstall}" >&2
    exit 1
    ;;
esac
