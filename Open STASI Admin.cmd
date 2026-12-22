@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0runtime\pythonw.exe" (
    echo Extract the complete Windows ZIP first, then open this file from the extracted folder.
    pause
    exit /b 1
)
start "" "%~dp0runtime\pythonw.exe" -I -B -m screentime.staging_panel
