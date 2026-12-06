# Starts everything DaVinciView needs: the F9 listener and the viewer.
# Idempotent: running it twice will not start duplicates.

$ErrorActionPreference = 'Stop'
$root  = Split-Path -Parent $MyInvocation.MyCommand.Path
$share = 'C:\Users\Shiva\davinciview-share'

# --- viewer ---------------------------------------------------------------
$listening = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
if ($listening) {
    Write-Host 'viewer   : already running on 8765'
} else {
    Start-Process -FilePath 'python' `
        -ArgumentList @((Join-Path $root 'app\view.py'), '--dir', $share, '--port', '8765') `
        -WindowStyle Hidden
    Write-Host 'viewer   : started on 8765'
}

# --- hotkeys --------------------------------------------------------------
$ahk = Join-Path $env:LOCALAPPDATA 'Programs\AutoHotkey\v2\AutoHotkey64.exe'
if (-not (Test-Path $ahk)) {
    $ahk = Join-Path $env:ProgramFiles 'AutoHotkey\v2\AutoHotkey64.exe'
}
if (-not (Test-Path $ahk)) {
    Write-Warning 'AutoHotkey v2 not found: winget install --id AutoHotkey.AutoHotkey -e'
} elseif (Get-Process AutoHotkey64 -ErrorAction SilentlyContinue) {
    Write-Host 'hotkeys  : already running'
} else {
    Start-Process -FilePath $ahk -ArgumentList @(Join-Path $root 'hotkey.ahk')
    Write-Host 'hotkeys  : started (F9 / Ctrl+F9 / Ctrl+Alt+F9)'
}
