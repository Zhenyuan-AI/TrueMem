param(
    [int]$Port = 8765,
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"
$RepoDir = Split-Path -Parent $PSScriptRoot
$UiScript = Join-Path $RepoDir "scripts\truemem_ui.py"

$PyExe = Get-ChildItem -Path (Join-Path $env:USERPROFILE "AppData\Roaming\uv\python") -Filter "python.exe" -Recurse -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -match "3\.12" } |
    Select-Object -First 1 -ExpandProperty FullName

if (-not $PyExe) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $PyExe = $cmd.Source }
}

if (-not $PyExe -or -not (Test-Path $PyExe)) {
    Write-Host "[TrueMem] Python 3.12+ not found on this machine." -ForegroundColor Red
    exit 1
}

if (-not (Test-Path $UiScript)) {
    Write-Host "[TrueMem] Missing script: $UiScript" -ForegroundColor Red
    exit 1
}

Write-Host "[TrueMem] Runtime ready (Port $Port)"
if ($CheckOnly) {
    Write-Host "CHECK_OK"
    exit 0
}

Write-Host "[TrueMem] Keep this window minimized for overnight autonomous Sleep Daemon."
& $PyExe -u -X utf8 $UiScript --port $Port --open-browser
