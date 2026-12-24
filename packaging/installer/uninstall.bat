@echo off
chcp 65001 >nul
setlocal
echo Affinity Plugin - uninstalling...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1" %*
echo.
pause