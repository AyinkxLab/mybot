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

$startup = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startup "mybot daemon.lnk"
if (-not (Test-Path $shortcutPath)) {
    $python = (Get-Command python).Source
    $pythonw = Join-Path (Split-Path $python) "pythonw.exe"
    if (-not (Test-Path $pythonw)) { $pythonw = "pythonw.exe" }
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $pythonw
    $shortcut.Arguments = "`"$root\daemon.py`""
    $shortcut.WorkingDirectory = $root
    $shortcut.Save()
    Write-Host "Added the background daemon to Windows startup (runs scheduled jobs silently)."
}
