@echo off
REM Starts the viewer against the SMB share folder, then prints the URL.
setlocal
set "SHARE=C:\Users\Shiva\davinciview-share"
start "DaVinciView viewer" /min python "%~dp0app\view.py" --dir "%SHARE%" --port 8765
timeout /t 1 >nul
set "IP="
for /f "delims=" %%i in ('powershell -NoProfile -Command "(Get-NetIPAddress -AddressFamily IPv4 ^| Where-Object {$_.IPAddress -notmatch '^127\.'} ^| Select-Object -First 1).IPAddress"') do set "IP=%%i"
echo.
echo Viewer running. On the Air either:
echo   mount SMB:  smb://%IP%/DaVinciView
echo   or browser: http://%IP%:8765/
echo.
echo Keep this window open; close it to stop the viewer.
pause >nul
endlocal
