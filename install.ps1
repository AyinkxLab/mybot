# One-time setup: install dependencies, put `mybot` on PATH, add profile shortcut.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

python -m pip install -r "$root\requirements.txt"
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
$parts = @($userPath -split ";" | Where-Object { $_ })
if ($parts -notcontains $root) {
    [Environment]::SetEnvironmentVariable("Path", (($parts + $root) -join ";"), "User")
    $env:Path = "$env:Path;$root"
    Write-Host "Added $root to your user PATH."
}

if (-not (Test-Path $PROFILE)) { New-Item -ItemType File -Path $PROFILE -Force | Out-Null }
if (-not (Select-String -Path $PROFILE -SimpleMatch "mybot.cmd" -Quiet)) {
    Add-Content $PROFILE "`nfunction mybot { & `"$root\mybot.cmd`" @args }"
    Write-Host "Added the mybot shortcut to $PROFILE."
}

Write-Host "Done. Open a new terminal and type: mybot"
