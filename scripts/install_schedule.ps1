<#
.SYNOPSIS
    MyLifeOS M2 + M3-Vault Windows 定时静默刷新与 Dream 门控安装助手 (零硬编码)
.DESCRIPTION
    默认处于 -DryRun 只读预览模式，动态解析当前仓库路径与 Python 解释器并输出将注册的任务计划；
    仅当显式传入 -Install 时才向 Windows Task Scheduler 注册两项低干扰后台任务：
      1) MyLifeOS-M2-DailyIncremental : 每日静默真增量刷新 (<10s, 不弹窗、不重建索引风暴)
      2) MyLifeOS-M2-WeeklyDreamGate  : 每周静默触发 Dream Stage 4A 证据门控抽取 ($0 成本)
    显式传入 -Uninstall 可一键卸载上述任务。
#>
param(
    [switch]$Install,
    [switch]$Uninstall,
    [string]$DailyTime = "04:30",
    [string]$WeeklyTime = "05:00",
    [string]$PublishTo = ""
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RefreshScript = Join-Path $PSScriptRoot "refresh_all.py"
$DreamScript = Join-Path $PSScriptRoot "dream_extract.py"

function Resolve-PythonExe {
    $uvRoot = Join-Path $env:USERPROFILE "AppData\Roaming\uv\python"
    if (Test-Path $uvRoot) {
        $cand12 = Get-ChildItem $uvRoot -Recurse -Filter "python.exe" -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "3\.12" } |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
        if ($cand12) { return $cand12 }
        $cand = Get-ChildItem $uvRoot -Recurse -Filter "python.exe" -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
        if ($cand) { return $cand }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    throw "Python 3.12+ executable not found."
}

$PyExe = Resolve-PythonExe
$TaskDaily = "MyLifeOS-M2-DailyIncremental"
$TaskDream = "MyLifeOS-M2-WeeklyDreamGate"

$DailyArgs = "-u -X utf8 `"$RefreshScript`" --incremental"
if ($PublishTo) {
    $DailyArgs += " --publish-to `"$PublishTo`""
}
$DreamArgs = "-u -X utf8 `"$DreamScript`""

if ($Uninstall) {
    foreach ($tn in @($TaskDaily, $TaskDream)) {
        if (Get-ScheduledTask -TaskName $tn -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $tn -Confirm:$false
            Write-Output "REMOVED: $tn"
        } else {
            Write-Output "NOT_FOUND: $tn"
        }
    }
    exit 0
}

Write-Output "=== MyLifeOS Scheduled Tasks Plan ==="
Write-Output "RepoRoot  : $RepoRoot"
Write-Output "Python    : $PyExe"
Write-Output "Task 1    : $TaskDaily @ Daily $DailyTime"
Write-Output "  Command : `"$PyExe`" $DailyArgs"
Write-Output "Task 2    : $TaskDream @ Weekly Sunday $WeeklyTime"
Write-Output "  Command : `"$PyExe`" $DreamArgs"

if (-not $Install) {
    Write-Output ""
    Write-Output "[DRY-RUN] No scheduled tasks were created. Pass -Install to register them."
    exit 0
}

$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 20)

$Act1 = New-ScheduledTaskAction -Execute $PyExe -Argument $DailyArgs -WorkingDirectory $RepoRoot
$Trig1 = New-ScheduledTaskTrigger -Daily -At $DailyTime
Register-ScheduledTask -TaskName $TaskDaily -Action $Act1 -Trigger $Trig1 -Settings $Settings -Description "MyLifeOS M2 + M3-Vault daily incremental refresh" -Force | Out-Null
Write-Output "INSTALLED: $TaskDaily"

$Act2 = New-ScheduledTaskAction -Execute $PyExe -Argument $DreamArgs -WorkingDirectory $RepoRoot
$Trig2 = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At $WeeklyTime
Register-ScheduledTask -TaskName $TaskDream -Action $Act2 -Trigger $Trig2 -Settings $Settings -Description "MyLifeOS Stage 4A Dream evidence extraction (24h+5-session gated)" -Force | Out-Null
Write-Output "INSTALLED: $TaskDream"
