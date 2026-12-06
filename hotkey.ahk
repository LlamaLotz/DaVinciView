; DaVinciView - press F9 to publish the current Resolve frame to the Air.
;
; Requirements:
;   * AutoHotkey v2
;   * DaVinci Resolve running with External scripting = Local
;   * Python 3 on PATH
;
; Adjust ROOT if the project lives somewhere else.
;
; This file deliberately holds no non-ASCII characters: AutoHotkey reads a
; BOM-less script using the system codepage, so plain ASCII always parses.
;
; If nothing happens on F9, the script is not running - look for the tray icon.
; Ctrl+Alt+R reloads it, Ctrl+Alt+Q pauses or resumes it.

#Requires AutoHotkey v2.0
#SingleInstance Force

ROOT := "\\wsl.localhost\Ubuntu-24.04\home\shiva\projects\DaVinciView"
SENDER := ROOT . "\app\send_frame.py"
OUT := "C:\Users\Shiva\davinciview-share"
SENDER_LOG := OUT . "\sender.log"

; Everything below lives on the local disk, never the WSL share: Ctrl+Alt+Q has
; to work at any moment, including while the distro is asleep.
;
; Local, not Roaming, because watch-hotkey.ps1 reads %LOCALAPPDATA% too. It used
; to be Roaming here and Local there, so a quit was never honoured and the
; watchdog resurrected the listener about a minute later.
;
; EnvGet, because AutoHotkey has no A_LocalAppData built-in (it has A_AppData for
; Roaming only). Reading a non-existent built-in is a runtime error, not a parse
; error, so /validate passes and the script dies on its first line instead.
; The ternary is a fallback in case LOCALAPPDATA is ever stripped from the env.
STATE_DIR := EnvGet("LOCALAPPDATA")
if (STATE_DIR = "")
    STATE_DIR := StrReplace(A_AppData, "\Roaming", "\Local")
STATE_DIR := STATE_DIR . "\DaVinciView"
PAUSED_FLAG := STATE_DIR . "\hotkey.paused"
DISABLED_FLAG := STATE_DIR . "\hotkey.disabled"

; A tray icon is the only way to tell at a glance whether the hotkeys are live.
; Without one, a dead listener is completely silent, which is exactly how F9
; came to look like it "just did not work".
A_IconTip := "DaVinciView - F9 publishes the current frame"

MENU_TOGGLE := "Pause / resume hotkeys`tCtrl+Alt+Q"
MENU_STATUS := "Status: running"

; Replace the log at the start of every press, so it only ever describes the
; most recent attempt.
ResetLog(text) {
    global SENDER_LOG
    try {
        try FileDelete(SENDER_LOG)
        FileAppend(FormatTime(, "yyyy-MM-dd HH:mm:ss") . "  " . text . "`n", SENDER_LOG)
    }
}

AppendLog(text) {
    global SENDER_LOG
    try {
        FileAppend(FormatTime(, "yyyy-MM-dd HH:mm:ss") . "  " . text . "`n", SENDER_LOG)
    }
}

; Paused state is persisted so that a Reload (Ctrl+Alt+R) or a watchdog restart
; cannot quietly undo a deliberate pause. Pausing must survive a crash, the same
; way quitting does.
IsPaused() {
    global PAUSED_FLAG
    ; Fail safe. A path bug must never take the listener down or strand it in a
    ; half-paused state: no flag means "publishing", which is the harmless side
    ; (F9 works) rather than a toggle that throws on every press.
    if !IsSet(PAUSED_FLAG)
        return false
    return FileExist(PAUSED_FLAG) ? true : false
}

; Show the state in the tray tooltip, as a checked menu item, and in the menu's
; status line. A checkmark is used rather than renaming the item: Menu.Rename
; was unreliable here, and a stable label is easier to read anyway.
RefreshState() {
    global A_IconTip, MENU_TOGGLE, MENU_STATUS
    paused := IsPaused()

    ; Suspend leaves the #SuspendExempt hotkeys (Ctrl+Alt+Q) alive, so a paused
    ; listener can always be resumed with the same key that paused it.
    Suspend(paused)

    A_IconTip := paused
        ? "DaVinciView - PAUSED (Ctrl+Alt+Q resumes)"
        : "DaVinciView - F9 publishes the current frame"

    try {
        if paused
            A_TrayMenu.Check(MENU_TOGGLE)
        else
            A_TrayMenu.Uncheck(MENU_TOGGLE)
    }
    try {
        A_TrayMenu.Rename(MENU_STATUS,
            paused ? "Status: PAUSED - F9 does nothing" : "Status: running - F9 publishes")
        MENU_STATUS := paused
            ? "Status: PAUSED - F9 does nothing"
            : "Status: running - F9 publishes"
    }
}

; Ctrl+Alt+Q: flip between publishing and paused. Nothing exits, so the key
; always works in both directions - which is what a start/stop toggle needs.
TogglePause(*) {
    global PAUSED_FLAG
    ; Without a usable path the flag cannot be written or removed, so a toggle
    ; would flip nothing while still reporting success. Say so instead.
    if !IsSet(PAUSED_FLAG) {
        MsgBox("Pause state path is not set (PAUSED_FLAG is empty).`n"
            . "Hotkeys are still publishing.", "DaVinciView")
        return
    }
    if IsPaused() {
        try FileDelete(PAUSED_FLAG)
        TrayTip("Hotkeys resumed - F9 works again", "DaVinciView", 1)
    } else {
        try FileOpen(PAUSED_FLAG, "w").Close()
        TrayTip("Hotkeys paused - Ctrl+Alt+Q resumes", "DaVinciView", 1)
    }
    RefreshState()
}

; Run the sender and report the outcome in the tray.
; Visible := false keeps the console out of the way for normal presses.
; TrayTip takes the body first and the title second.
RunSender(args, tipWorking, tipDone, Visible := false) {
    global SENDER
    global OUT
    global SENDER_LOG

    TrayTip(tipWorking, "DaVinciView", 1)
    ResetLog("publish: python send_frame.py " . args)

    cmd := 'python "' . SENDER . '" --out "' . OUT . '" ' . args
    opts := Visible ? "" : "Hide"
    ; Capture both streams so a Resolve or python failure is diagnosable after
    ; the console has gone.
    shell := '"' . A_ComSpec . '" /c ' . cmd . ' >> "' . SENDER_LOG . '" 2>&1'
    rc := RunWait(shell, , opts)

    if (rc = 0) {
        TrayTip(tipDone, "DaVinciView", 1)
        AppendLog("ok")
    } else {
        TrayTip("Send failed (exit " . rc . ") - see the tray menu", "DaVinciView", 3)
        AppendLog("FAILED with exit " . rc)
    }
    return rc
}

PublishNow(*) {
    RunSender("", "Exporting current frame...", "Frame published")
}

ProbeNow(*) {
    RunSender("--probe", "Probing Resolve...", "Probe finished", true)
}

OpenShare(*) {
    global OUT
    try
        Run(OUT)
    catch as e
        MsgBox("Could not open " . OUT . "`n" . e.Message, "DaVinciView")
}

ShowLog(*) {
    global SENDER_LOG
    if FileExist(SENDER_LOG)
        Run('notepad.exe "' . SENDER_LOG . '"')
    else
        MsgBox("No log yet. Press F9 once.", "DaVinciView")
}

; A real exit, not a pause. The flag stops the watchdog from restarting a
; listener that was closed on purpose; run start-all.ps1 to come back.
; A pause is forgotten on exit: starting again should mean "working again".
QuitNow(*) {
    global DISABLED_FLAG, PAUSED_FLAG
    if IsSet(DISABLED_FLAG) {
        try FileOpen(DISABLED_FLAG, "w").Close()
    } else {
        ; Without the flag the watchdog would undo this exit within a minute.
        MsgBox("Could not write the quit flag (DISABLED_FLAG is empty).`n"
            . "The watchdog will restart the listener.", "DaVinciView")
    }
    if IsSet(PAUSED_FLAG)
        try FileDelete(PAUSED_FLAG)
    ExitApp()
}

; Give the tray icon a useful menu instead of just Open/Exit.
trayMenu := A_TrayMenu
trayMenu.Add("Publish current frame`tF9", PublishNow)
trayMenu.Add("Probe Resolve`tCtrl+F9", ProbeNow)
trayMenu.Add()
trayMenu.Add("Show last log", ShowLog)
trayMenu.Add("Open share folder", OpenShare)
trayMenu.Add()
trayMenu.Add("Reload hotkeys`tCtrl+Alt+R", (*) => Reload())
trayMenu.Add(MENU_STATUS, (*) => 0)
trayMenu.Add(MENU_TOGGLE, TogglePause)
trayMenu.Add()
trayMenu.Add("Exit", QuitNow)

; Re-apply a pause that was in effect before a reload or a watchdog restart.
RefreshState()

AppendLog("started; ROOT=" . ROOT . (IsPaused() ? " (paused)" : ""))

; F9: export the current frame with the full node tree, NR included.
; Resolve gives us a true 16-bit 4K TIFF, which we tag with sRGB.
F9:: RunSender("", "Exporting current frame...", "Frame published")

; Ctrl+F9: report what Resolve would export, without publishing anything.
; Left visible because the whole point is to read the numbers.
^F9:: RunSender("--probe", "Probing Resolve...", "Probe finished", true)

; Ctrl+Alt+F9: publish the synthetic test chart. Kept off Ctrl+Shift+F9 so an
; accidental press while grading cannot replace a real frame with a chart.
; Sized to the project resolution so it does not change scale on the Air.
^!F9:: RunSender("--dry-run --width 3840 --height 2160", "Building test chart...", "Test chart published")

; Ctrl+Alt+R: reload after editing this script; otherwise a stale copy stays
; resident silently.
^!R:: Reload()

; Ctrl+Alt+Q: pause / resume the publishing hotkeys. Exempt from Suspend on
; purpose, so the toggle is reachable while paused.
#SuspendExempt
^!Q:: TogglePause()
#SuspendExempt false