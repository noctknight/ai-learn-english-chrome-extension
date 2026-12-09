# 启动后端（Windows / PowerShell）。端口不写死：由 %USERPROFILE%\.ai-english-coach\config.json 决定
#（首次启动随机挑一个 10000 以上、当前空闲的端口并保存，之后固定复用）。
#
#   .\scripts\dev.ps1            用配置里的端口
#   .\scripts\dev.ps1 -Port 10020   临时指定端口（会写回配置）
param([int]$Port = 0)

$ErrorActionPreference = "Stop"
Set-Location -Path (Join-Path $PSScriptRoot "..")

$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "找不到 .venv，先跑 .\scripts\setup.ps1" -ForegroundColor Red
    exit 1
}

if ($Port -le 0) {
    # 显式端口不先问 app.serve：这个端口很可能正被上一个实例占着，先问会直接报「已被占用」
    $resolved = & $py -m app.serve --print-port
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $Port = [int]($resolved | Select-Object -Last 1)
}

$conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
foreach ($c in $conns) {
    Write-Host "释放端口 $Port（PID $($c.OwningProcess)）" -ForegroundColor Yellow
    Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Seconds 1

Write-Host "启动 http://127.0.0.1:$Port （Ctrl+C 停止；端口记在 %USERPROFILE%\.ai-english-coach\config.json）" -ForegroundColor Cyan
& $py -m app.serve --port $Port
