# 把本地后端注册成 Windows 常驻服务（登录自启，隐藏窗口）。
#
#   .\scripts\service.ps1 install    安装到「启动」文件夹并立即启动
#   .\scripts\service.ps1 status     看进程 + 健康检查（端口来自配置文件）
#   .\scripts\service.ps1 stop       停止（改代码前用）
#   .\scripts\service.ps1 start      再启动
#   .\scripts\service.ps1 restart    重启（改完后用）
#   .\scripts\service.ps1 uninstall  移除自启并停止
#
# 端口不写死：跑 `python -m app.serve`，它读 %USERPROFILE%\.ai-english-coach\config.json。
# 用「启动」文件夹 + VBS 隐藏启动，不需要管理员权限，也不需要计划任务。
param([ValidateSet("install", "status", "start", "stop", "restart", "uninstall")]
      [string]$Action = "status")

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root

$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Host "找不到 .venv，先跑 .\scripts\setup.ps1" -ForegroundColor Red
    exit 1
}
$Pyw = Join-Path $Root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $Pyw)) { $Pyw = $Py }

$ConfigDir = Join-Path $env:USERPROFILE ".ai-english-coach"
$Config = Join-Path $ConfigDir "config.json"
$Log = Join-Path $ConfigDir "server.log"
$Startup = [Environment]::GetFolderPath("Startup")
$Shortcut = Join-Path $Startup "AIEnglishCoach.vbs"

function Get-Port {
    $out = & $Py -m app.serve --print-port
    if ($LASTEXITCODE -ne 0) { throw "拿不到端口（看上面的报错）" }
    return [int]($out | Select-Object -Last 1)
}

function Get-ServerPid($port) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($conns) { return $conns[0].OwningProcess }
    return 0
}

function Stop-Server($port) {
    $serverPid = Get-ServerPid $port
    if ($serverPid) {
        Write-Host "停止后端（PID $serverPid，端口 $port）" -ForegroundColor Yellow
        Stop-Process -Id $serverPid -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 1
    } else {
        Write-Host "端口 $port 上没有在跑的后端" -ForegroundColor DarkGray
    }
}

function Start-Server {
    New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
    Start-Process -FilePath $Pyw -ArgumentList "-m app.serve" -WorkingDirectory $Root `
        -WindowStyle Hidden -RedirectStandardOutput $Log -RedirectStandardError "$Log.err"
    Start-Sleep -Seconds 4
    $port = Get-Port
    try {
        $h = Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 5
        Write-Host "已启动 http://127.0.0.1:$port（service=$($h.service)）" -ForegroundColor Green
    } catch {
        Write-Host "进程起了但健康检查失败，看日志：$Log" -ForegroundColor Red
    }
}

$port = $null
if ($Action -ne "uninstall") { $port = Get-Port }

switch ($Action) {
    "install" {
        $vbs = @"
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "$Root"
sh.Run """$Pyw"" -m app.serve", 0, False
"@
        New-Item -ItemType Directory -Force -Path $Startup | Out-Null
        Set-Content -Path $Shortcut -Value $vbs -Encoding ASCII
        Write-Host "已写入登录自启：$Shortcut"
        Stop-Server $port
        Start-Server
    }
    "start" {
        if (Get-ServerPid $port) {
            Write-Host "已经在跑：http://127.0.0.1:$port" -ForegroundColor DarkGray
        } else {
            Start-Server
        }
    }
    "stop" {
        Stop-Server $port
    }
    "restart" {
        Stop-Server $port
        Start-Server
    }
    "status" {
        $serverPid = Get-ServerPid $port
        Write-Host "端口：$port（配置：$Config）"
        Write-Host "自启：$(if (Test-Path $Shortcut) { $Shortcut } else { '未安装' })"
        if (-not $serverPid) {
            Write-Host "状态：没在跑" -ForegroundColor Yellow
            exit 0
        }
        Write-Host "进程：PID $serverPid"
        try {
            $h = Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 5
            Write-Host "健康：ok  chat=$($h.chat_model)  audio=$($h.audio_model)" -ForegroundColor Green
        } catch {
            Write-Host "健康：连不上（进程在但没响应，看 $Log）" -ForegroundColor Red
        }
    }
    "uninstall" {
        if (Test-Path $Shortcut) {
            Remove-Item $Shortcut -Force
            Write-Host "已移除登录自启：$Shortcut"
        }
        if ($port) { Stop-Server $port }
        Write-Host "配置文件保留：$Config" -ForegroundColor DarkGray
    }
}
