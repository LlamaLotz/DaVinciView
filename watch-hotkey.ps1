# Restarts the F9 listener if it has exited.
#
# AutoHotkey has died silently more than once with no crash record, no reboot and
# no exit dialog: the process simply stops existing. Rather than keep guessing at
# the cause, this makes the listener self-healing. A scheduled task (registered
# by start-all.ps1) runs this every minute; if the process is gone, it comes back
# within about a minute instead of staying dead until the next login.
#
# Deliberately quiet: no windows, no dialogs, no tray icon. Only start-all.log
# records a restart, so it can be read after the fact.
#
# The tray menu's Exit writes hotkey.disabled and exits on purpose.
# This script honours that file, so quitting stays quit until start-all is run.
#
# A pause (Ctrl+Alt+Q, hotkey.paused) is different: the process must stay alive,
# because the same key has to resume it. The script re-applies its pause from
# that file when it starts, so a restart while paused comes back paused.

$ErrorActionPreference = 'SilentlyContinue'

$localDir    = Join-Path $env:LOCALAPPDATA 'DaVinciView'
$launchLog   = Join-Path $localDir 'start-all.log'
$localHotkey = Join-Path $localDir 'hotkey.ahk'
$disabled    = Join-Path $localDir 'hotkey.disabled'
$paused      = Join-Path $localDir 'hotkey.paused'

function Say([string]$text) {
    $line = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + "  [watch] " + $text
    try { Add-Content -Path $launchLog -Value $line -Encoding utf8 } catch { }
}

# Quit was deliberate: leave it alone.
if (Test-Path $disabled) { exit 0 }

if (Get-Process AutoHotkey64 -ErrorAction SilentlyContinue) { exit 0 }

# Nothing to restart if the script was never placed here (WSL never came up).
if (-not (Test-Path $localHotkey)) {
    Say "hotkey script missing at $localHotkey - not starting"
    exit 0
}

$ahk = Join-Path $env:LOCALAPPDATA 'Programs\AutoHotkey\v2\AutoHotkey64.exe'
if (-not (Test-Path $ahk)) {
    $ahk = Join-Path $env:ProgramFiles 'AutoHotkey\v2\AutoHotkey64.exe'
}
if (-not (Test-Path $ahk)) {
    Say 'AutoHotkey v2 not found - not starting'
    exit 0
}

# Same validation the launcher does. A script with a syntax error still leaves a
# process alive behind an error dialog, so a running process is not proof of a
# working listener.
$valErr = Join-Path $localDir 'validate.watch.err'
$proc = Start-Process -FilePath $ahk `
    -ArgumentList @('/ErrorStdOut', '/validate', $localHotkey) `
    -Wait -PassThru -WindowStyle Hidden `
    -RedirectStandardError $valErr

if ($proc.ExitCode -ne 0) {
    Say "hotkey script has errors (exit $($proc.ExitCode)) - not starting"
    Get-Content $valErr | Where-Object { $_ } | Select-Object -First 3 |
        ForEach-Object { Say "           $_" }
    exit 0
}

Start-Process -FilePath $ahk -ArgumentList @($localHotkey)
Start-Sleep -Seconds 2

if (Get-Process AutoHotkey64 -ErrorAction SilentlyContinue) {
    if (Test-Path $paused) {
        Say 'hotkey process had exited - restarted (paused)'
    } else {
        Say 'hotkey process had exited - restarted'
    }
} else {
    Say 'hotkey process had exited - restart FAILED'
}
