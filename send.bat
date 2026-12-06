@echo off
REM F9 target: grab the current Resolve frame into the shared folder.
REM The folder is also exposed as the SMB share "DaVinciView".
setlocal
if "%DVV_OUT%"=="" set "DVV_OUT=C:\Users\Shiva\davinciview-share"
python "%~dp0app\send_frame.py" --out "%DVV_OUT%" %*
if errorlevel 1 (
  echo DaVinciView send failed with code %errorlevel%
  timeout /t 4 >nul
)
endlocal
