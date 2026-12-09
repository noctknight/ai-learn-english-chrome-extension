#!/usr/bin/env bash
# 一键准备开发环境：检查 Python、建虚拟环境、装依赖、生成 .env
#
#   ./scripts/setup.sh                     完整准备（幂等，可重复跑）
#   ./scripts/setup.sh --no-install        只建 venv 和 .env，不装依赖
#   ./scripts/setup.sh --with-agent        顺带创建教学教练 Agent（MA）
#   ./scripts/setup.sh --with-subtitle-agent  顺带创建字幕侦察 Agent（MA）
#   ./scripts/setup.sh --with-agents       两个 Agent 都创建
#   PYTHON=python3.12 ./scripts/setup.sh
#
# 准备完用 ./scripts/dev.sh 启动。
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3.12}"
DO_INSTALL=1
WITH_COACH=0
WITH_SUBTITLE=0
for arg in "$@"; do
  case "$arg" in
    --no-install) DO_INSTALL=0 ;;
    --with-agent) WITH_COACH=1 ;;
    --with-subtitle-agent) WITH_SUBTITLE=1 ;;
    --with-agents) WITH_COACH=1; WITH_SUBTITLE=1 ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "未知参数：$arg（试试 --help）" >&2; exit 2 ;;
  esac
done

say() { printf '\033[36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[!]\033[0m %s\n' "$*"; }
die() { printf '\033[31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

# 1. Python
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  if command -v python3.12 >/dev/null 2>&1; then
    PYTHON=python3.12
  elif command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3,12) else 1)'; then
    PYTHON=python3
  else
    die "没找到 Python 3.12。macOS: brew install python@3.12 ；或从 https://www.python.org/downloads/ 安装"
  fi
fi
say "Python: $("$PYTHON" -V 2>&1) ($(command -v "$PYTHON"))"

# 2. 虚拟环境
if [ -x .venv/bin/python ]; then
  say "虚拟环境已存在：.venv"
else
  say "创建虚拟环境 .venv"
  "$PYTHON" -m venv .venv
fi

# 3. 依赖
if [ "$DO_INSTALL" = "1" ]; then
  say "安装依赖（requirements.txt）"
  ./.venv/bin/python -m pip install --upgrade pip >/dev/null
  ./.venv/bin/python -m pip install -r requirements.txt
  # 本地语音识别（字幕音频校准的默认引擎）：装不上不算失败，后端会自动退到方舟分块 / 火山
  if ./.venv/bin/python -c "import faster_whisper" >/dev/null 2>&1; then
    say "faster-whisper 已安装（字幕对齐走本地 whisper）"
  else
    say "安装 faster-whisper（本地转写，首次对齐会下载约 75MB 的 tiny.en 模型）"
    ./.venv/bin/python -m pip install faster-whisper >/dev/null 2>&1 \
      && say "faster-whisper 装好了" \
      || warn "faster-whisper 没装上，不影响学习：设 VOCAB_ASR_ENGINE=ark 用方舟，或稍后 pip install faster-whisper"
  fi
else
  warn "跳过了依赖安装（--no-install）"
fi

# 3.5 ffmpeg（可选，字幕音频校准的转码）
if command -v ffmpeg >/dev/null 2>&1; then
  say "ffmpeg: $(command -v ffmpeg)"
elif [ -x /opt/homebrew/bin/ffmpeg ] || [ -x /usr/local/bin/ffmpeg ]; then
  say "ffmpeg 已安装（不在当前 PATH，后端会自己找到）"
else
  warn "没装 ffmpeg：字幕音频校准会退回 imageio-ffmpeg 自带二进制；想要完整功能装一个：brew install ffmpeg"
fi

# 4. .env
if [ -f .env ]; then
  say ".env 已存在，保留不动"
else
  cp .env.example .env
  say "已从 .env.example 生成 .env"
fi

# 5. 检查 API Key
KEY="$(grep -E '^VOCAB_LLM_API_KEY=' .env | cut -d= -f2- || true)"
if [ -z "$KEY" ] || printf '%s' "$KEY" | grep -q '替换成'; then
  warn "还差方舟 API Key：编辑 .env 里的 VOCAB_LLM_API_KEY=..."
  warn "申请入口：https://console.volcengine.com/ark → API Key 管理"
  if [ -t 0 ]; then
    printf '现在粘贴 API Key（回车跳过）：'
    read -r NEWKEY || true
    if [ -n "${NEWKEY:-}" ]; then
      "$PYTHON" - "$NEWKEY" <<'PY'
import pathlib, re, sys
key = sys.argv[1].strip()
p = pathlib.Path(".env")
s = p.read_text(encoding="utf-8")
s = re.sub(r"(?m)^VOCAB_LLM_API_KEY=.*$", "VOCAB_LLM_API_KEY=" + key, s)
p.write_text(s, encoding="utf-8")
print("已写入 .env")
PY
    fi
  fi
fi

# 6. 数据目录
mkdir -p data/events subtitles

# 7. 可选的 Managed Agents（读 .env 里的 Key，失败不阻断安装）
if [ "$WITH_COACH" = "1" ]; then
  say "创建教学教练 Agent（MA）"
  ./.venv/bin/python scripts/create_agent.py || warn "教练 Agent 创建失败，可稍后手动重试"
fi
if [ "$WITH_SUBTITLE" = "1" ]; then
  say "创建字幕侦察 Agent（MA）"
  ./.venv/bin/python scripts/create_subtitle_agent.py || warn "字幕 Agent 创建失败，可稍后手动重试"
fi

# 预分配端口：首次启动随机挑一个 10000 以上的空闲端口，写进 ~/.ai-english-coach/config.json
PORT="$(./.venv/bin/python -m app.serve --print-port 2>/dev/null || echo "")"
if [ -n "$PORT" ]; then
  say "本地端口：$PORT（已写入 ~/.ai-english-coach/config.json，插件会自动发现）"
else
  warn "端口分配失败，启动时再看报错"
fi

cat <<EOF

准备完成。下一步：

  ./scripts/dev.sh          # 启动后端（http://127.0.0.1:${PORT:-?}，会先释放端口）
  open http://127.0.0.1:${PORT:-8000}/docs

  然后到浏览器的扩展管理页加载 extension/ 目录：
    Chrome: chrome://extensions    Edge: edge://extensions

常驻（macOS）：./scripts/service.sh install
常驻（Windows）：.\\scripts\\service.ps1 install
详细步骤：docs/install.md
EOF
