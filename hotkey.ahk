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

F9:: {
    ; Keep a tray tip so it is obvious something happened during a slow NR grab.
    TrayTip("DaVinciView", "Grabbing frame…", 1)
    cmd := 'python "' . SENDER . '" --out "' . OUT . '"'
    rc := RunWait(A_ComSpec . ' /c ' . cmd, , "Hide")
    if (rc = 0)
        TrayTip("DaVinciView", "Frame published", 1)
    else
        TrayTip("DaVinciView", "Send failed (exit " . rc . ")", 3)
}

; Shift+F9 forces the slower 16-bit single-frame render path.
+F9:: {
    TrayTip("DaVinciView", "Rendering 16-bit frame…", 1)
    cmd := 'python "' . SENDER . '" --out "' . OUT . '" --render-frame'
    rc := RunWait(A_ComSpec . ' /c ' . cmd, , "Hide")
    if (rc = 0)
        TrayTip("DaVinciView", "16-bit frame published", 1)
    else
        TrayTip("DaVinciView", "Render failed (exit " . rc . ")", 3)
}

; Ctrl+Shift+F9 publishes a dry-run test chart (no Resolve needed).
^+F9:: {
    cmd := 'python "' . SENDER . '" --out "' . OUT . '" --dry-run'
    rc := RunWait(A_ComSpec . ' /c ' . cmd, , "Hide")
    TrayTip("DaVinciView", rc = 0 ? "Test chart published" : "Test failed", 1)
}
