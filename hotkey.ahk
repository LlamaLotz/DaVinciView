; DaVinciView — press F9 to publish the current Resolve frame to the Air.
;
; Requirements:
;   * AutoHotkey v2
;   * DaVinci Resolve running with External scripting = Local
;   * Python 3 on PATH
;
; Adjust ROOT if the project lives somewhere else.

#Requires AutoHotkey v2.0
#SingleInstance Force

ROOT := "\\wsl.localhost\Ubuntu-24.04\home\shiva\projects\DaVinciView"
SENDER := ROOT . "\app\send_frame.py"
OUT := "C:\Users\Shiva\davinciview-share"

; Run the sender and report the outcome in the tray.
; Visible := false keeps the console out of the way for normal presses.
RunSender(args, tipWorking, tipDone, Visible := false) {
    TrayTip("DaVinciView", tipWorking, 1)
    cmd := 'python "' . SENDER . '" --out "' . OUT . '" ' . args
    opts := Visible ? "" : "Hide"
    rc := RunWait(A_ComSpec . ' /c ' . cmd, , opts)
    if (rc = 0)
        TrayTip("DaVinciView", tipDone, 1)
    else
        TrayTip("DaVinciView", "Send failed (exit " . rc . ") — run from a terminal to see why", 3)
    return rc
}

; F9: export the current frame with the full node tree, NR included.
; Resolve gives us a true 16-bit 4K TIFF, which we tag with sRGB.
F9:: RunSender("", "Exporting current frame…", "Frame published")

; Ctrl+F9: report what Resolve would export, without publishing anything.
; Left visible because the whole point is to read the numbers.
^F9:: RunSender("--probe", "Probing Resolve…", "Probe finished", true)

; Ctrl+Alt+F9: publish the synthetic test chart. Kept off Ctrl+Shift+F9 so an
; accidental press while grading cannot replace a real frame with a chart.
; Sized to the project resolution so it does not change scale on the Air.
^!F9:: RunSender("--dry-run --width 3840 --height 2160", "Building test chart…", "Test chart published")
