@echo off
REM Starts the F9 hotkey listener. Keep it running while you grade.
setlocal
set "AHK=%LOCALAPPDATA%\Programs\AutoHotkey\v2\AutoHotkey64.exe"
if not exist "%AHK%" set "AHK=%ProgramFiles%\AutoHotkey\v2\AutoHotkey64.exe"
if not exist "%AHK%" (
  echo AutoHotkey v2 not found. Install it with:
  echo   winget install --id AutoHotkey.AutoHotkey -e
  pause
  exit /b 1
)
start "" "%AHK%" "%~dp0hotkey.ahk"
echo DaVinciView hotkeys started:
echo   F9            export the current frame and publish it
echo   Ctrl+F9       probe Resolve without publishing
echo   Ctrl+Alt+F9   publish the test chart
echo   Ctrl+Alt+Q    pause / resume
echo   Ctrl+Alt+R    reload
endlocal
