@echo off
setlocal
cd /d "%~dp0"
"%~dp0runtime\python.exe" -I -B -m screentime.protection_check_windows
pause
