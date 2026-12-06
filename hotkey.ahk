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
; Ctrl+Alt+R reloads it, Ctrl+Alt+Q exits it deliberately.

#Requires AutoHotkey v2.0
#SingleInstance Force

ROOT := "\\wsl.localhost\Ubuntu-24.04\home\shiva\projects\DaVinciView"
SENDER := ROOT . "\app\send_frame.py"
OUT := "C:\Users\Shiva\davinciview-share"
SENDER_LOG := OUT . "\sender.log"
; The watchdog (watch-hotkey.ps1) restarts this script within about a minute if
; the process disappears. This flag is how a deliberate quit stays quit.
DISABLED_FLAG := A_AppData . "\DaVinciView\hotkey.disabled"

; A tray icon is the only way to tell at a glance whether the hotkeys are live.
; Without one, a dead listener is completely silent, which is exactly how F9
; came to look like it "just did not work".
A_IconTip := "DaVinciView - F9 publishes the current frame"

; Replace the log at the start of every press, so it only ever describes the
; most recent attempt.
ResetLog(text) {
    global SENDER_LOG
    try {
        FileDelete(SENDER_LOG)
        FileAppend(FormatTime(, "yyyy-MM-dd HH:mm:ss") . "  " . text . "`n", SENDER_LOG)
    }
}

AppendLog(text) {
    global SENDER_LOG
    try {
        FileAppend(FormatTime(, "yyyy-MM-dd HH:mm:ss") . "  " . text . "`n", SENDER_LOG)
    }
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

; Leaving a flag behind is what stops the watchdog from restarting a listener you
; closed on purpose. Run start-all.ps1 (or delete the flag) to come back.
QuitNow(*) {
    global DISABLED_FLAG
    try FileAppend("", DISABLED_FLAG)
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
trayMenu.Add("Exit", QuitNow)

AppendLog("started; ROOT=" . ROOT)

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

; Ctrl+Alt+Q: quit on purpose. Leaves the disabled flag so the watchdog does not
; immediately undo it; run start-all.ps1 to bring the listener back.
^!Q:: QuitNow()
