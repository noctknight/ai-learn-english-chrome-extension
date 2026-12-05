# 启动后端（Windows / PowerShell）。先释放端口，避免旧进程占着导致改了代码不生效。
#
#   .\scripts\dev.ps1            默认 8000
#   .\scripts\dev.ps1 -Port 8100
param([int]$Port = 8000)

$ErrorActionPreference = "Stop"
Set-Location -Path (Join-Path $PSScriptRoot "..")

$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "找不到 .venv，先跑 .\scripts\setup.ps1" -ForegroundColor Red
    exit 1
}

# 释放端口
$conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
foreach ($c in $conns) {
    Write-Host "释放端口 $Port（PID $($c.OwningProcess)）" -ForegroundColor Yellow
    Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Seconds 1

Write-Host "启动 http://127.0.0.1:$Port （Ctrl+C 停止）" -ForegroundColor Cyan
& $py -m uvicorn app.main:app --port $Port
