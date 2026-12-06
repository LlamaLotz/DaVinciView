@echo off
REM Double-click launcher for start-all.ps1 (no execution-policy prompts).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-all.ps1"
if errorlevel 1 pause
