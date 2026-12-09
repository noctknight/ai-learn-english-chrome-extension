# 一键准备开发环境（Windows / PowerShell 7 或 5.1）
#
#   .\scripts\setup.ps1               完整准备（幂等，可重复跑）
#   .\scripts\setup.ps1 -NoInstall    只建 venv 和 .env，不装依赖
#
# 准备完用 .\scripts\dev.ps1 启动。
param(
    [switch]$NoInstall,
    [string]$Python = "",
    [switch]$WithAgent,
    [switch]$WithSubtitleAgent,
    [switch]$WithAgents
)

$ErrorActionPreference = "Stop"
Set-Location -Path (Join-Path $PSScriptRoot "..")

function Say($msg)  { Write-Host "==> $msg" -ForegroundColor Cyan }
function Warn($msg) { Write-Host "[!] $msg" -ForegroundColor Yellow }
function Die($msg)  { Write-Host "[x] $msg" -ForegroundColor Red; exit 1 }

# 1. 找 Python 3.12
$candidates = @()
if ($Python) { $candidates += $Python }
$candidates += @("py -3.12", "python3.12", "python")
$pyCmd = $null
foreach ($c in $candidates) {
    $parts = $c -split " "
    $exe = $parts[0]
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
    $verArgs = @()
    if ($parts.Length -gt 1) { $verArgs = $parts[1..($parts.Length - 1)] }
    try {
        $v = & $exe @verArgs -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
    } catch { continue }
    if ($v -eq "3.12") { $pyCmd = $c; break }
    if (-not $pyCmd -and $v -and ([version]$v -ge [version]"3.12")) { $pyCmd = $c }
}
if (-not $pyCmd) {
    Die "没找到 Python 3.12。安装：winget install Python.Python.3.12 ，或 https://www.python.org/downloads/ 勾选 Add python.exe to PATH"
}
Say "Python: $pyCmd"

# 2. 虚拟环境
$venvPy = ".\.venv\Scripts\python.exe"
if (Test-Path $venvPy) {
    Say "虚拟环境已存在：.venv"
} else {
    Say "创建虚拟环境 .venv"
    $parts = $pyCmd -split " "
    $exe = $parts[0]
    $verArgs = @()
    if ($parts.Length -gt 1) { $verArgs = $parts[1..($parts.Length - 1)] }
    & $exe @verArgs -m venv .venv
    if ($LASTEXITCODE -ne 0) { Die "创建虚拟环境失败" }
}

# 3. 依赖
if ($NoInstall) {
    Warn "跳过了依赖安装（-NoInstall）"
} else {
    Say "安装依赖（requirements.txt）"
    & $venvPy -m pip install --upgrade pip | Out-Null
    & $venvPy -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { Die "依赖安装失败，检查网络或换国内镜像：pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple" }
    # 本地语音识别（字幕音频校准默认引擎）：装不上不算失败，后端会退到方舟分块
    if (-not (& $venvPy -c "import faster_whisper" 2>$null)) {
        Say "安装 faster-whisper（本地转写，首次对齐下载约 75MB 模型）"
        & $venvPy -m pip install faster-whisper | Out-Null
        if ($LASTEXITCODE -ne 0) { Warn "faster-whisper 没装上，不影响学习：设 VOCAB_ASR_ENGINE=ark 用方舟" }
    }
}

# 4. .env
if (Test-Path ".env") {
    Say ".env 已存在，保留不动"
} else {
    Copy-Item ".env.example" ".env"
    Say "已从 .env.example 生成 .env"
}

# 5. 检查 API Key
$keyLine = Select-String -Path ".env" -Pattern "^VOCAB_LLM_API_KEY=" -ErrorAction SilentlyContinue
$key = ""
if ($keyLine) { $key = ($keyLine.Line -split "=", 2)[1] }
if (-not $key -or $key -match "替换成") {
    Warn "还差方舟 API Key：编辑 .env 里的 VOCAB_LLM_API_KEY=..."
    Warn "申请入口：https://console.volcengine.com/ark → API Key 管理"
    $pasted = Read-Host "现在粘贴 API Key（直接回车跳过）"
    if ($pasted) {
        $content = Get-Content ".env" -Raw
        $content = [regex]::Replace($content, "(?m)^VOCAB_LLM_API_KEY=.*$", "VOCAB_LLM_API_KEY=$pasted")
        # 无 BOM 写回，避免 dotenv 读不到第一行
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText((Resolve-Path ".env"), $content, $utf8)
        Say "已写入 .env"
    }
}

# 6. 数据目录
New-Item -ItemType Directory -Force -Path "data\events" | Out-Null
New-Item -ItemType Directory -Force -Path "subtitles" | Out-Null

# 7. 可选的 Managed Agents（读 .env 里的 Key，失败不阻断安装）
if ($WithAgent -or $WithAgents) {
    Say "创建教学教练 Agent（MA）"
    & $venvPy "scripts\create_agent.py"
    if ($LASTEXITCODE -ne 0) { Warn "教练 Agent 创建失败，可稍后手动重试" }
}
if ($WithSubtitleAgent -or $WithAgents) {
    Say "创建字幕侦察 Agent（MA）"
    & $venvPy "scripts\create_subtitle_agent.py"
    if ($LASTEXITCODE -ne 0) { Warn "字幕 Agent 创建失败，可稍后手动重试" }
}

# 预分配端口：首次启动随机挑一个 10000 以上的空闲端口，写进 %USERPROFILE%\.ai-english-coach\config.json
$portOut = & $venvPy -m app.serve --print-port 2>$null
$AppPort = if ($LASTEXITCODE -eq 0) { ($portOut | Select-Object -Last 1).Trim() } else { "" }
if ($AppPort) {
    Say "本地端口：$AppPort（已写入 $env:USERPROFILE\.ai-english-coach\config.json，插件会自动发现）"
}

Write-Host ""
Write-Host "准备完成。下一步：" -ForegroundColor Green
Write-Host "  .\scripts\dev.ps1                       # 启动后端（http://127.0.0.1:$AppPort）"
Write-Host "  start http://127.0.0.1:$AppPort/docs    # 打开接口文档"
Write-Host ""
Write-Host "  然后到浏览器的扩展管理页加载 extension 目录（开发者模式 → 加载已解压的扩展程序）："
Write-Host "    Chrome: chrome://extensions    Edge: edge://extensions"
Write-Host "  常驻：.\scripts\service.ps1 install"
Write-Host "详细步骤：docs/install.md"
