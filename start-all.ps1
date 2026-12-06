# Starts everything DaVinciView needs: the viewer and the F9 listener.
# Idempotent: running it twice will not start duplicates.
#
# Safe to run before WSL is ready: it wakes the distro and waits for the share
# instead of silently skipping, which is what made F9 look broken at login.

$ErrorActionPreference = 'Stop'

$root        = Split-Path -Parent $MyInvocation.MyCommand.Path
$share       = 'C:\Users\Shiva\davinciview-share'
$distro      = 'Ubuntu-24.04'
$localDir    = Join-Path $env:LOCALAPPDATA 'DaVinciView'
$launchLog   = Join-Path $localDir 'start-all.log'
$hotkeySrc   = Join-Path $root 'hotkey.ahk'
$localHotkey = Join-Path $localDir 'hotkey.ahk'

New-Item -ItemType Directory -Force -Path $localDir | Out-Null

function Say([string]$text) {
    $line = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + "  " + $text
    Write-Host $text
    try { Add-Content -Path $launchLog -Value $line -Encoding utf8 } catch { }
}

# Keep the launcher log small; it only needs to describe recent logins.
try {
    if ((Test-Path $launchLog) -and (Get-Item $launchLog).Length -gt 256KB) {
        Remove-Item $launchLog -Force
    }
} catch { }

Say "--- start-all from $root"

# --- wait for the WSL share ------------------------------------------------
# The scripts live on the WSL filesystem, so nothing can start until the distro
# is up. At login it usually is not, and that race is why the hotkeys went
# missing while the viewer looked fine.
function Wait-ForShare([int]$timeoutSeconds = 120) {
    $deadline = (Get-Date).AddSeconds($timeoutSeconds)
    $woke = $false
    while ((Get-Date) -lt $deadline) {
        if (Test-Path $hotkeySrc) { return $true }

        # Nudge the distro awake rather than waiting for something else to.
        if (-not $woke) {
            Say "waking WSL distro $distro"
            try { & wsl.exe -d $distro -- true | Out-Null } catch { }
            $woke = $true
        }
        Start-Sleep -Milliseconds 1500
    }
    return (Test-Path $hotkeySrc)
}

if (-not (Wait-ForShare)) {
    Say "FATAL: WSL share unreachable after 120s ($hotkeySrc)"
    Say "       run 'wsl -d $distro' once, then start DaVinciView again"
    exit 1
}
Say "share reachable"

# --- viewer ---------------------------------------------------------------
$viewerPy = Join-Path $root 'app\view.py'
$listening = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
if ($listening) {
    Say 'viewer   : already running on 8765'
} else {
    Start-Process -FilePath 'python' `
        -ArgumentList @($viewerPy, '--dir', $share, '--port', '8765') `
        -WindowStyle Hidden
    Say 'viewer   : started on 8765'
}

# --- hotkeys --------------------------------------------------------------
$ahk = Join-Path $env:LOCALAPPDATA 'Programs\AutoHotkey\v2\AutoHotkey64.exe'
if (-not (Test-Path $ahk)) {
    $ahk = Join-Path $env:ProgramFiles 'AutoHotkey\v2\AutoHotkey64.exe'
}

if (-not (Test-Path $ahk)) {
    Say 'hotkeys  : AutoHotkey v2 not found: winget install --id AutoHotkey.AutoHotkey -e'
} elseif (Get-Process AutoHotkey64 -ErrorAction SilentlyContinue) {
    Say 'hotkeys  : already running'
} else {
    # AutoHotkey parses the script from disk, so a script on the WSL share only
    # loads if the distro is awake at that instant. Run a local copy instead; it
    # still calls the sender on the share, by which point WSL is up.
    Copy-Item $hotkeySrc $localHotkey -Force

    # Validate before launching. A script with a syntax error still leaves the
    # process alive behind an error dialog, so checking for the process alone
    # would report success while F9 stayed dead.
    # Use a process object: $LASTEXITCODE comes back empty here, and comparing
    # $null against 0 wrongly reports a good script as broken.
    $valOut = Join-Path $localDir 'validate.out'
    $valErr = Join-Path $localDir 'validate.err'
    $proc = Start-Process -FilePath $ahk `
        -ArgumentList @('/ErrorStdOut', '/validate', $localHotkey) `
        -Wait -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $valOut -RedirectStandardError $valErr
    $verdict = @()
    foreach ($f in @($valErr, $valOut)) {
        if (Test-Path $f) { $verdict += (Get-Content $f -ErrorAction SilentlyContinue) }
    }

    if ($proc.ExitCode -ne 0) {
        Say "hotkeys  : SCRIPT HAS ERRORS - not starting (exit $($proc.ExitCode))"
        $verdict | Where-Object { $_ } | Select-Object -First 5 | ForEach-Object { Say "           $_" }
    } else {
        Start-Process -FilePath $ahk -ArgumentList @($localHotkey)
        Start-Sleep -Seconds 2
        if (Get-Process AutoHotkey64 -ErrorAction SilentlyContinue) {
            Say 'hotkeys  : started (F9 / Ctrl+F9 / Ctrl+Alt+F9)'
        } else {
            Say 'hotkeys  : FAILED to stay running'
        }
    }
}

Say "--- done"
